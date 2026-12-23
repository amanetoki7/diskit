import asyncio
import json
from types import SimpleNamespace

import httpx

from diskit import AgentConfig, Client, Message, OpenAICompatibleClient, ResponseAgent
from diskit.agent import config as agent_config
from diskit.agent.llm import LLMError


def run(coro):
    return asyncio.run(coro)


def test_build_config_defaults_to_google_ai_gemma():
    env = {'DISCORD_CHANNEL_ID': '123', 'GOOGLE_API_KEY': 'secret'}
    config = agent_config.build_config([], env=env)
    assert config.channel_id == '123'
    assert config.api_key == 'secret'
    assert config.model == 'gemma-4-26b-a4b-it'
    assert config.base_url == (
        'https://generativelanguage.googleapis.com/v1beta/openai')
    assert config.stream is False
    assert config.max_tokens is None and config.temperature is None

    env['RESPONSE_AGENT_STREAM'] = 'true'
    env['RESPONSE_AGENT_MODEL'] = 'gemma-4-26b-a4b-it'
    config = agent_config.build_config(['--no-stream', '--temperature', '0.2'], env=env)
    assert config.stream is False and config.temperature == 0.2

    config = agent_config.build_config(['--stream'], env=env)
    assert config.stream is True


def test_openai_compatible_client_non_stream_and_sse_stream():
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append((request, body))
        if body['stream']:
            chunks = [
                {'choices': [{'delta': {'role': 'assistant'}}]},
                {'choices': [{'delta': {'content': 'Hel'}}]},
                {'choices': [{'delta': {'content': 'lo'}}]},
            ]
            data = ''.join(f'data: {json.dumps(c)}\n\n' for c in chunks)
            data += 'data: [DONE]\n\n'
            return httpx.Response(200, headers={'content-type': 'text/event-stream'},
                                  content=data.encode())
        return httpx.Response(200, json={
            'choices': [{'message': {'role': 'assistant', 'content': 'hello'}}]})

    client = OpenAICompatibleClient('secret', transport=httpx.MockTransport(handler))
    try:
        messages = [{'role': 'user', 'content': 'hi'}]
        assert run(client.complete(messages)) == 'hello'
        req, body = seen[0]
        assert str(req.url) == (
            'https://generativelanguage.googleapis.com/v1beta/openai/chat/completions')
        assert req.headers['authorization'] == 'Bearer secret'
        assert body == {'model': 'gemma-4-26b-a4b-it', 'messages': messages, 'stream': False}

        async def collect():
            return [token async for token in client.stream(messages)]

        assert run(collect()) == ['Hel', 'lo']
        req, body = seen[1]
        assert body == {'model': 'gemma-4-26b-a4b-it', 'messages': messages, 'stream': True}
        assert req.headers['accept'] == 'text/event-stream'
    finally:
        run(client.aclose())


def test_openai_compatible_client_raises_on_error():
    client = OpenAICompatibleClient(
        'k', transport=httpx.MockTransport(
            lambda request: httpx.Response(429, text='rate limited')))
    try:
        async def go():
            async for _ in client.stream([{'role': 'user', 'content': 'x'}]):
                pass

        try:
            run(go())
        except LLMError as exc:
            assert '429' in str(exc) and 'rate limited' in str(exc)
        else:
            raise AssertionError('LLMError was not raised')
    finally:
        run(client.aclose())


class FakeLLM:
    def __init__(self, answer='hello', delay=0.0, tokens=None, events=None):
        self.answer = answer
        self.delay = delay
        self.tokens = tokens or []
        self.events = events if events is not None else []
        self.calls = []

    async def complete(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        self.events.append(('llm', messages[-1]['content']))
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.answer

    async def stream(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        for token in self.tokens:
            self.events.append(('token', token))
            yield token
            await asyncio.sleep(0)

    async def aclose(self):
        return None


class FakeClient:
    def __init__(self, events=None):
        self.typings = []
        self.sent = []
        self.edits = []
        self.events = events if events is not None else []
        self._next_id = 0

    async def trigger_typing(self, channel_id):
        self.typings.append(channel_id)
        self.events.append(('typing', channel_id))
        return {'message_send_cooldown_ms': 0}

    async def send_message(self, channel_id, content=None, **kwargs):
        self._next_id += 1
        message = SimpleNamespace(id=str(self._next_id), channel_id=channel_id,
                                  content=content)
        self.sent.append((content, kwargs, message))
        self.events.append(('send', content, kwargs.get('reply_to') is not None))
        return message

    async def edit_message(self, channel_id, message_id, content=None, **kwargs):
        self.edits.append((message_id, content))
        self.events.append(('edit', message_id, content))
        return SimpleNamespace(id=message_id, channel_id=channel_id, content=content)


def make_target(channel_id='123', message_id='10', author_id='2', content='ping'):
    return Message(SimpleNamespace(), {
        'id': message_id, 'channel_id': channel_id, 'content': content,
        'author': {'id': author_id, 'username': 'someone', 'discriminator': '0'},
    })


def test_agent_non_stream_sends_typing_before_llm_then_replies():
    events = []
    llm = FakeLLM(answer='hello there', events=events)
    discord = FakeClient(events=events)
    config = AgentConfig(channel_id='123', api_key='k', typing_interval=60)
    agent = ResponseAgent(discord, config, llm=llm)
    target = make_target()

    sent = run(agent.handle_message(target, self_id='1'))
    assert sent is not None and sent.content == 'hello there'
    assert events[0] == ('typing', '123')
    assert events[1] == ('llm', 'ping')
    assert events[2] == ('send', 'hello there', True)
    assert llm.calls[0][0] == [{'role': 'user', 'content': 'ping'}]
    assert llm.calls[0][1] == {}
    assert discord.sent[0][1]['reply_to'] is target
    assert discord.sent[0][1]['mention_author'] is True


def test_agent_ignores_other_channels_self_and_bots():
    discord = FakeClient()
    config = AgentConfig(channel_id='123', api_key='k')
    agent = ResponseAgent(discord, config, llm=FakeLLM())
    assert run(agent.handle_message(make_target(channel_id='999'), self_id='1')) is None
    assert run(agent.handle_message(make_target(author_id='1'), self_id='1')) is None
    bot = make_target()
    bot.author.bot = True
    assert run(agent.handle_message(bot, self_id='1')) is None
    assert discord.typings == [] and discord.sent == []


def test_agent_keeps_typing_alive_while_generating():
    llm = FakeLLM(answer='done', delay=0.12)
    discord = FakeClient()
    config = AgentConfig(channel_id='123', api_key='k', typing_interval=0.02)
    agent = ResponseAgent(discord, config, llm=llm)
    run(agent.handle_message(make_target(), self_id='1'))
    assert len(discord.typings) >= 2
    assert discord.sent[0][0] == 'done'


def test_agent_stream_mode_sends_first_token_and_edits():
    events = []
    tokens = ['Hel', 'lo', ' ', 'world']
    llm = FakeLLM(tokens=tokens, events=events)
    discord = FakeClient(events=events)
    config = AgentConfig(channel_id='123', api_key='k', stream=True, edit_interval=0.0)
    agent = ResponseAgent(discord, config, llm=llm)
    target = make_target()

    sent = run(agent.handle_message(target, self_id='1'))
    assert sent is not None and sent.content == 'Hello world'
    assert discord.sent[0][0] == 'Hel'
    assert len(discord.sent) == 1
    assert discord.sent[0][1]['reply_to'] is target
    assert [content for _, content in discord.edits] == [
        'Hello', 'Hello ', 'Hello world']
    # The reply goes out on the first token, before the second is consumed.
    assert events[:3] == [('typing', '123'), ('token', 'Hel'),
                          ('send', 'Hel', True)]
    assert events[3] == ('token', 'lo')


def test_agent_stream_throttles_edits_but_flushes_final_text():
    tokens = ['a', 'b', 'c', 'd']
    llm = FakeLLM(tokens=tokens)
    discord = FakeClient()
    config = AgentConfig(channel_id='123', api_key='k', stream=True,
                         edit_interval=60.0)
    agent = ResponseAgent(discord, config, llm=llm)
    run(agent.handle_message(make_target(), self_id='1'))
    assert [content for content, _, _ in discord.sent] == ['a']
    assert [content for _, content in discord.edits] == ['abcd']


def test_agent_stream_splits_long_content_across_messages():
    llm = FakeLLM(tokens=['123', '4567'])
    discord = FakeClient()
    config = AgentConfig(channel_id='123', api_key='k', stream=True,
                         edit_interval=0.0, max_message_length=5)
    agent = ResponseAgent(discord, config, llm=llm)
    target = make_target()
    run(agent.handle_message(target, self_id='1'))
    assert [(content, kwargs.get('reply_to') is target)
            for content, kwargs, _ in discord.sent] == [
        ('123', True), ('67', False)]
    assert discord.edits == [('1', '12345')]


def test_agent_config_with_real_client_posts_reply():
    events = []
    seen_bodies = []

    def handler(request):
        events.append((request.method, request.url.path))
        if request.url.path.endswith('/typing'):
            return httpx.Response(200, json={'message_send_cooldown_ms': 0})
        body = json.loads(request.content)
        seen_bodies.append(body)
        return httpx.Response(200, json={
            'id': '42', 'channel_id': '123', 'content': body['content'],
            'author': {'id': '1', 'username': 'me', 'discriminator': '0'},
        })

    class InlineLLM(FakeLLM):
        async def complete(self, messages, **kwargs):
            events.append(('llm', messages))
            return 'answer'

    client = Client('ja', token='t', transport=httpx.MockTransport(handler))
    config = AgentConfig(channel_id='123', api_key='k', typing_interval=60)
    agent = ResponseAgent(client, config, llm=InlineLLM())
    try:
        run(agent.handle_message(make_target(), self_id='1'))
    finally:
        run(client.close())
    assert [e[0] for e in events[:2]] == ['POST', 'llm']
    assert events[0][1].endswith('/channels/123/typing')
    assert seen_bodies[0]['content'] == 'answer'
    assert seen_bodies[0]['message_reference'] == {'channel_id': '123', 'message_id': '10'}
