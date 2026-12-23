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
    assert config.channel_id == '123' and config.channel_ids == ['123']
    assert config.api_key == 'secret'
    assert config.model == 'gemma-4-26b-a4b-it'
    assert config.base_url == (
        'https://generativelanguage.googleapis.com/v1beta/openai')
    assert config.stream is False
    assert config.max_tokens is None and config.temperature is None

    env = {'DISCORD_CHANNEL_ID': '123, 456\n789', 'GOOGLE_API_KEY': 'secret'}
    config = agent_config.build_config([], env=env)
    assert config.channel_id == '123'
    assert config.channel_ids == ['123', '456', '789']

    cli = agent_config.build_config(
        ['--channel-id', '111', '222', '--channel-id', '333,444'],
        env={'GOOGLE_API_KEY': 'secret'})
    assert cli.channel_ids == ['111', '222', '333', '444']

    config = agent_config.build_config(['--no-stream', '--temperature', '0.2'],
                                       env={'DISCORD_CHANNEL_ID': '123',
                                            'GOOGLE_API_KEY': 'secret'})
    assert config.stream is False and config.temperature == 0.2

    config = agent_config.build_config(
        ['--stream'], env={'DISCORD_CHANNEL_ID': '123', 'GOOGLE_API_KEY': 'secret'})
    assert config.stream is True


def test_build_config_prefers_openai_when_both_keys_exist():
    env = {
        'DISCORD_CHANNEL_ID': '123',
        'OPENAI_API_KEY': 'sk-test',
        'GOOGLE_API_KEY': 'google-test',
        'GEMINI_API_KEY': 'gemini-test',
    }
    config = agent_config.build_config([], env=env)
    assert config.provider == 'openai'
    assert config.api_key == 'sk-test'
    assert config.model == 'gpt-6.2-sol'
    assert config.base_url == 'https://api.openai.com/v1'

    # Only a Google key -> Google AI fallback.
    google_env = {'DISCORD_CHANNEL_ID': '123', 'GOOGLE_API_KEY': 'google-test'}
    config = agent_config.build_config([], env=google_env)
    assert config.provider == 'google'
    assert config.api_key == 'google-test'
    assert config.model == 'gemma-4-26b-a4b-it'
    assert config.base_url == (
        'https://generativelanguage.googleapis.com/v1beta/openai')

    # An old shared env file with Google URL/model still uses OpenAI
    # defaults once OPENAI_API_KEY is added.
    mixed_env = {
        'DISCORD_CHANNEL_ID': '123',
        'OPENAI_API_KEY': 'sk-test',
        'RESPONSE_AGENT_BASE_URL': 'https://generativelanguage.googleapis.com/v1beta/openai',
        'RESPONSE_AGENT_MODEL': 'gemma-4-26b-a4b-it',
    }
    config = agent_config.build_config([], env=mixed_env)
    assert config.provider == 'openai'
    assert config.base_url == 'https://api.openai.com/v1'
    assert config.model == 'gpt-6.2-sol'

    # Provider-specific overrides work and an explicit provider wins.
    override_env = {
        'DISCORD_CHANNEL_ID': '123',
        'OPENAI_API_KEY': 'sk-test',
        'GOOGLE_API_KEY': 'google-test',
        'OPENAI_MODEL': 'gpt-custom',
        'OPENAI_BASE_URL': 'https://proxy.example/v1',
    }
    config = agent_config.build_config([], env=override_env)
    assert config.model == 'gpt-custom'
    assert config.base_url == 'https://proxy.example/v1'
    config = agent_config.build_config(['--provider', 'google'], env=override_env)
    assert config.provider == 'google' and config.api_key == 'google-test'
    assert config.model == 'gemma-4-26b-a4b-it'

    direct = AgentConfig(channel_id='1', api_key='sk', provider='openai')
    assert direct.model == 'gpt-6.2-sol'
    assert direct.base_url == 'https://api.openai.com/v1'


def test_thought_filter_strips_blocks_and_spans_chunks():
    from diskit.agent import ThoughtFilter, strip_thoughts

    assert strip_thoughts('<thought>secret</thought>Hello') == 'Hello'
    assert strip_thoughts('a<thought>x</thought>b<thought>y</thought>c') == 'abc'
    assert strip_thoughts('<thought>cut off') == ''
    assert strip_thoughts('</thought>visible') == 'visible'

    filter_ = ThoughtFilter()
    out = ''
    for chunk in ['<tho', 'ught>hid', 'den</tho', 'ught>', '\n\nHel', 'lo']:
        out += filter_.feed(chunk)
    assert filter_.thinking is False
    assert out == '\n\nHello'
    assert (out + filter_.flush()) == '\n\nHello'


def test_thought_filter_sets_thinking_state_while_inside_block():
    from diskit.agent import ThoughtFilter

    filter_ = ThoughtFilter()
    assert filter_.feed('<thought>') == ''
    assert filter_.thinking is True
    assert filter_.feed('still thinking') == ''
    assert filter_.thinking is True
    assert filter_.feed('</thought>') == ''
    assert filter_.thinking is False
    assert filter_.feed('Answer') == 'Answer'


def test_agent_non_stream_and_stream_hide_thoughts():
    llm = FakeLLM(answer='<thought>hidden</thought>Visible')
    discord = FakeClient()
    config = AgentConfig(channel_id='123', api_key='k', typing_interval=60)
    agent = ResponseAgent(discord, config, llm=llm)
    run(agent.handle_message(make_target(), self_id='1'))
    assert [content for content, _, _ in discord.sent] == ['Visible']

    events = []
    stream_llm = FakeLLM(
        tokens=['<tho', 'ught>secret ', 'plan</tho', 'ught>', '\n\nHel', 'lo'],
        events=events)
    discord = FakeClient(events=events)
    config = AgentConfig(channel_id='123', api_key='k', stream=True,
                         edit_interval=0.0, typing_interval=60)
    agent = ResponseAgent(discord, config, llm=stream_llm)
    target = make_target()
    run(agent.handle_message(target, self_id='1'))
    assert discord.sent[0][0] == 'Hel'
    assert discord.sent[0][1]['reply_to'] is target
    assert [content for _, content in discord.edits] == ['Hello']
    assert all('thought' not in content and 'secret' not in content
               for content, _, _ in discord.sent)
    assert all('thought' not in content and 'secret' not in content
               for _, content in discord.edits)
    first_send = next(i for i, event in enumerate(events) if event[0] == 'send')
    assert events[first_send] == ('send', 'Hel', True)


def test_agent_keeps_typing_during_thought_block():
    class ThinkingLLM(FakeLLM):
        async def stream(self, messages, **kwargs):
            self.events.append(('token', '<thought>'))
            yield '<thought>'
            for token in ['think', 'ing', ' more']:
                await asyncio.sleep(0.03)
                self.events.append(('token', token))
                yield token
            await asyncio.sleep(0.03)
            self.events.append(('token', '</thought>'))
            yield '</thought>'
            self.events.append(('token', 'Answer'))
            yield 'Answer'

    events = []
    llm = ThinkingLLM(events=events)
    discord = FakeClient(events=events)
    config = AgentConfig(channel_id='123', api_key='k', stream=True,
                         typing_interval=0.02, edit_interval=0.0)
    agent = ResponseAgent(discord, config, llm=llm)
    run(agent.handle_message(make_target(), self_id='1'))
    send_index = next(i for i, event in enumerate(events)
                      if event[0] == 'send' and event[1] == 'Answer')
    typing_during_thought = [
        event for event in events[:send_index] if event == ('typing', '123')]
    assert len(typing_during_thought) >= 2
    assert discord.sent[0][0] == 'Answer'


def test_client_normalizes_copied_tokens(monkeypatch):
    assert Client('ja', token='  "Bearer abc.def.ghi"\r\n').token == 'abc.def.ghi'
    assert Client('ja', token="export DISCORD_TOKEN='abc.def.ghi'").token == 'abc.def.ghi'
    assert Client('ja', token='Authorization: Bearer abc.def.ghi').token == 'abc.def.ghi'
    monkeypatch.setenv('DISCORD_TOKEN', '  abc.def.ghi\r\n')
    assert Client('ja').token == 'abc.def.ghi'
    client = Client('ja', token='x')
    client.set_token(' Bearer "new.token.value" ')
    assert client.token == 'new.token.value'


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


def test_agent_config_with_real_client_posts_reply(tmp_path):
    events = []
    seen_bodies = []

    def handler(request):
        events.append((request.method, request.url.path))
        if request.url.path.endswith('/typing'):
            return httpx.Response(200, json={'message_send_cooldown_ms': 0})
        if request.method == 'GET' and request.url.path.endswith('/messages'):
            return httpx.Response(200, json=[])
        if request.method == 'GET' and request.url.path.endswith('/profile'):
            return httpx.Response(200, json={'user': {'id': '2', 'username': 'someone'}})
        body = json.loads(request.content)
        seen_bodies.append(body)
        return httpx.Response(200, json={
            'id': '42', 'channel_id': '123', 'content': body['content'],
            'author': {'id': '1', 'username': 'me', 'discriminator': '0'},
        })

    class InlineLLM(FakeLLM):
        async def complete(self, messages, **kwargs):
            events.append(('llm', messages))
            if messages and messages[0].get('role') == 'system' and \
                    'persistent memory profile' in messages[0].get('content', ''):
                return '{"user_profile": "test"}'
            return 'answer'

    client = Client('ja', token='t', transport=httpx.MockTransport(handler))
    config = AgentConfig(channel_id='123', api_key='k', typing_interval=60,
                         data_dir=str(tmp_path))
    agent = ResponseAgent(client, config, llm=InlineLLM())
    try:
        run(agent.handle_message(make_target(), self_id='1'))
    finally:
        run(client.close())
    assert events[0][0] == 'POST' and events[0][1].endswith('/channels/123/typing')
    assert events[1][0] == 'GET' and events[1][1].endswith('/messages')
    assert events[2][0] == 'llm'
    assert events[3][0] == 'GET' and events[3][1].endswith('/profile')
    assert events[4][0] == 'llm'
    assert seen_bodies[0]['content'] == 'answer'
    assert seen_bodies[0]['message_reference'] == {'channel_id': '123', 'message_id': '10'}


def make_history_message(message_id, author_id, content, when):
    return Message(SimpleNamespace(), {
        'id': message_id, 'channel_id': '123', 'content': content,
        'timestamp': when.isoformat(),
        'author': {'id': author_id, 'username': f'user{author_id}',
                   'discriminator': '0'},
    })


class HistoryFakeClient(FakeClient):
    def __init__(self, history):
        super().__init__()
        self.history = history
        self.history_calls = []

    async def get_messages(self, channel_id, limit=50, before=None, after=None, around=None):
        self.history_calls.append({
            'channel_id': channel_id, 'limit': limit,
            'before': before, 'after': after, 'around': around,
        })
        return list(self.history)


class ContextLLM(FakeLLM):
    def __init__(self, summary, reply='reply text'):
        super().__init__(answer=reply)
        self.summary = summary
        self.reply = reply
        self.context_calls = []

    async def complete(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if messages and messages[0].get('role') == 'system' and \
                'persistent memory profile' in messages[0].get('content', ''):
            self.context_calls.append(messages)
            return self.summary
        return self.reply


def test_agent_first_message_structures_7_day_history_and_saves_context(tmp_path):
    from datetime import datetime, timedelta, timezone
    from diskit.agent import ContextStore

    now = datetime.now(timezone.utc)
    history = [
        make_history_message('1', '2', 'old topic from three days ago',
                             now - timedelta(days=3)),
        make_history_message('2', '1', 'assistant reply two hours ago',
                             now - timedelta(hours=2)),
        make_history_message('3', '2', 'recent user message',
                             now - timedelta(hours=1)),
    ]
    target = make_history_message('10', '2', 'hello now', now)
    llm = ContextLLM(
        '<thought>plan</thought>```json\n'
        '{"user_profile": "likes tea", "assistant_tone": "friendly", '
        '"topics": ["tea"]}\n```', reply='Hi!')
    discord = HistoryFakeClient(history)
    config = AgentConfig(
        channel_id='123', api_key='k', typing_interval=60,
        data_dir=str(tmp_path), system_prompt='BASE SYSTEM PROMPT',
        history_days=7, turn_days=1)
    agent = ResponseAgent(discord, config, llm=llm)

    sent = run(agent.handle_message(target, self_id='1'))
    assert sent is not None and sent.content == 'Hi!'
    assert len(discord.history_calls) == 1
    assert len(llm.calls) == 2 and len(llm.context_calls) == 1

    summary_prompt = '\n'.join(m['content'] for m in llm.context_calls[0])
    assert 'old topic from three days ago' in summary_prompt
    assert 'recent user message' in summary_prompt
    assert 'hello now' in summary_prompt
    assert '7 days' in summary_prompt

    store = ContextStore(tmp_path)
    saved = store.load('2')
    assert saved == {'user_profile': 'likes tea', 'assistant_tone': 'friendly',
                     'topics': ['tea']}
    record = store.load_record('2')
    assert record['channel_id'] == '123'

    chat_messages = llm.calls[1][0]
    assert chat_messages[0]['role'] == 'system'
    system = chat_messages[0]['content']
    assert 'BASE SYSTEM PROMPT' in system and 'likes tea' in system
    turns = chat_messages[1:]
    assert {'role': 'assistant', 'content': 'assistant reply two hours ago'} in turns
    assert {'role': 'user', 'content': 'recent user message'} in turns
    assert {'role': 'user', 'content': 'hello now'} in turns
    # Older than one day: used for context creation, not the chat turns.
    assert all('old topic' not in turn['content'] for turn in turns)


def test_multiple_channels_and_context_are_individual_per_channel(tmp_path):
    from diskit.agent import ContextStore

    class SequenceContextLLM(FakeLLM):
        def __init__(self, summaries):
            super().__init__(answer='reply')
            self.summaries = list(summaries)
            self.context_calls = []

        async def complete(self, messages, **kwargs):
            self.calls.append((messages, kwargs))
            if messages and messages[0].get('role') == 'system' and \
                    'persistent memory profile' in messages[0].get('content', ''):
                self.context_calls.append(messages)
                return self.summaries[len(self.context_calls) - 1]
            return 'reply'

    class EmptyHistoryClient(FakeClient):
        async def get_messages(self, channel_id, limit=50, *args, **kwargs):
            return []

    llm = SequenceContextLLM([
        '{"user_profile": "profile for channel 111"}',
        '{"user_profile": "profile for channel 222"}',
    ])
    discord = EmptyHistoryClient()
    config = AgentConfig(
        channel_ids=['111', '222'], api_key='k', typing_interval=60,
        data_dir=str(tmp_path), system_prompt='SYS')
    agent = ResponseAgent(discord, config, llm=llm)
    assert agent.channel_ids == {'111', '222'}

    first = run(agent.handle_message(
        make_target(channel_id='111', message_id='10', author_id='2', content='one'),
        self_id='1'))
    second = run(agent.handle_message(
        make_target(channel_id='222', message_id='11', author_id='2', content='two'),
        self_id='1'))
    assert first is not None and second is not None
    assert len(llm.context_calls) == 2
    assert len(llm.calls) == 4
    # Same peer id, different channel -> context is initialized and stored separately.
    assert llm.calls[1][0][0]['content'].count('profile for channel 111') == 1
    assert 'profile for channel 222' not in llm.calls[1][0][0]['content']
    assert llm.calls[3][0][0]['content'].count('profile for channel 222') == 1
    assert 'profile for channel 111' not in llm.calls[3][0][0]['content']

    store = ContextStore(tmp_path)
    assert store.load_for('111', '2') == {'user_profile': 'profile for channel 111'}
    assert store.load_for('222', '2') == {'user_profile': 'profile for channel 222'}
    assert len(list(tmp_path.glob('*.json'))) == 2

    # Unlisted channels are ignored completely.
    ignored = run(agent.handle_message(
        make_target(channel_id='333', message_id='12', author_id='2', content='ignore'),
        self_id='1'))
    assert ignored is None
    assert len(llm.calls) == 4


def test_agent_next_message_uses_saved_context_and_last_day_turns(tmp_path):
    from datetime import datetime, timedelta, timezone
    from diskit.agent import ContextStore

    ContextStore(tmp_path).save('2', {
        'user_profile': 'saved profile about the user',
        'user_tone': 'casual',
    }, channel_id='123')
    now = datetime.now(timezone.utc)
    history = [
        make_history_message('5', '2', 'earlier today', now - timedelta(hours=3)),
        make_history_message('6', '1', 'my last reply', now - timedelta(hours=2)),
        make_history_message('10', '2', 'new question', now),
    ]
    llm = ContextLLM('should not be called', reply='Updated reply')
    discord = HistoryFakeClient(history)
    config = AgentConfig(
        channel_id='123', api_key='k', typing_interval=60,
        data_dir=str(tmp_path), system_prompt='BASE SYSTEM PROMPT',
        history_days=7, turn_days=1)
    agent = ResponseAgent(discord, config, llm=llm)

    sent = run(agent.handle_message(history[-1], self_id='1'))
    assert sent is not None and sent.content == 'Updated reply'
    assert llm.context_calls == []
    assert len(llm.calls) == 1
    messages = llm.calls[0][0]
    assert messages[0]['role'] == 'system'
    assert 'BASE SYSTEM PROMPT' in messages[0]['content']
    assert 'saved profile about the user' in messages[0]['content']
    assert messages[1:] == [
        {'role': 'user', 'content': 'earlier today'},
        {'role': 'assistant', 'content': 'my last reply'},
        {'role': 'user', 'content': 'new question'},
    ]
    assert len(discord.history_calls) == 1
    assert discord.history_calls[0]['limit'] == 100


def test_client_is_friend_detects_404_code_10013_flag():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path.endswith('/profile'):
            return httpx.Response(404, json={'message': 'Unknown User', 'code': 10013})
        return httpx.Response(200, json={})

    client = Client('ja', token='t', transport=httpx.MockTransport(handler))
    try:
        assert run(client.is_friend('2')) is False
    finally:
        run(client.close())
    assert calls[0][0] == 'GET'
    assert calls[0][1] == '/api/v9/users/2/profile'
    assert calls[0][2] == {'with_mutual_guilds': 'false',
                           'with_mutual_friends': 'false',
                           'with_mutual_friends_count': 'false'}

    def visible_handler(request):
        return httpx.Response(200, json={'user': {'id': '2', 'username': 'ok'}})

    client = Client('ja', token='t', transport=httpx.MockTransport(visible_handler))
    try:
        assert run(client.is_friend('2')) is True
    finally:
        run(client.close())


class FriendshipFakeClient(FakeClient):
    def __init__(self, *, friend=False, fail_send=False, events=None):
        super().__init__(events=events)
        self.friend = friend
        self.fail_send = fail_send
        self.friend_checks = []
        self.friend_requests = []

    async def is_friend(self, user_id):
        self.friend_checks.append(user_id)
        return self.friend

    async def add_friend(self, user_id):
        self.friend_requests.append(user_id)

    async def send_message(self, channel_id, content=None, **kwargs):
        if self.fail_send:
            from diskit.errors import CannotSendToUser
            raise CannotSendToUser('not friends', code=50007)
        return await super().send_message(channel_id, content, **kwargs)


def test_agent_non_friend_reserves_reply_and_requests_friend(tmp_path):
    from diskit.agent import ReservationStore

    llm = ContextLLM('{"unused": true}', reply='<thought>plan</thought>Hello')
    discord = FriendshipFakeClient(friend=False)
    config = AgentConfig(channel_id='123', api_key='k', typing_interval=60,
                         data_dir=str(tmp_path))
    agent = ResponseAgent(discord, config, llm=llm)
    target = make_target(message_id='10', author_id='2')

    sent = run(agent.handle_message(target, self_id='1'))
    assert sent is None
    assert discord.sent == [] and discord.typings == ['123']
    assert discord.friend_requests == ['2']
    records = ReservationStore(tmp_path).all()
    assert records == [{
        'id': records[0]['id'],
        'channel_id': '123',
        'user_id': '2',
        'reply_to_message_id': '10',
        'content': 'Hello',
        'reason': 'not_friend',
        'created_at': records[0]['created_at'],
    }]

    # A second message does not spam another request while the first is
    # still pending, and adds another reservation.
    run(agent.handle_message(make_target(message_id='11', author_id='2'), self_id='1'))
    assert discord.friend_requests == ['2']
    assert len(ReservationStore(tmp_path).all()) == 2


def test_agent_send_failure_due_to_non_friend_is_reserved(tmp_path):
    from diskit.agent import ReservationStore

    llm = ContextLLM('{"unused": true}', reply='Visible answer')
    discord = FriendshipFakeClient(friend=True, fail_send=True)
    config = AgentConfig(channel_id='123', api_key='k', typing_interval=60,
                         data_dir=str(tmp_path))
    agent = ResponseAgent(discord, config, llm=llm)
    sent = run(agent.handle_message(make_target(message_id='10', author_id='2'), self_id='1'))
    assert sent is None
    assert discord.sent == [] and discord.friend_requests == ['2']
    assert ReservationStore(tmp_path).all()[0]['content'] == 'Visible answer'


def test_agent_stream_non_friend_reserves_full_answer(tmp_path):
    from diskit.agent import ReservationStore

    llm = ContextLLM('{"unused": true}')
    llm.stream = lambda messages, **kwargs: _async_tokens(
        ['<thought>hmm</thought>', 'Stream', 'ed'])
    discord = FriendshipFakeClient(friend=False)
    config = AgentConfig(channel_id='123', api_key='k', stream=True,
                         edit_interval=0.0, typing_interval=60,
                         data_dir=str(tmp_path))
    agent = ResponseAgent(discord, config, llm=llm)
    sent = run(agent.handle_message(make_target(message_id='10', author_id='2'), self_id='1'))
    assert sent is None and discord.sent == [] and discord.edits == []
    assert ReservationStore(tmp_path).all()[0]['content'] == 'Streamed'


async def _async_tokens(tokens):
    for token in tokens:
        yield token
        await asyncio.sleep(0)


def test_monitored_relationship_events_request_friend_and_deliver_reservations(tmp_path):
    from types import SimpleNamespace
    from diskit.agent import ReservationStore
    from diskit.gateway import GatewayEvent

    store = ReservationStore(tmp_path)
    store.add('123', '2', 'queued reply', reply_to_message_id='10', reason='not_friend')
    discord = FriendshipFakeClient(friend=True)
    config = AgentConfig(channel_id='123', api_key='k', typing_interval=60,
                         data_dir=str(tmp_path))
    agent = ResponseAgent(discord, config, llm=FakeLLM())
    agent._track_user('123', '2')

    delivered_event = GatewayEvent(
        'RELATIONSHIP_ADD', {'id': '2', 'type': 1},
        SimpleNamespace(id='2', type=1, is_friend=True))
    run(agent._handle_relationship_event(delivered_event))
    assert [content for content, _, _ in discord.sent] == ['queued reply']
    assert discord.sent[0][1]['reply_to'] == '10'
    assert store.all() == []

    removed_event = GatewayEvent(
        'RELATIONSHIP_REMOVE', {'id': '2', 'type': 1},
        SimpleNamespace(id='2', type=1, is_friend=False))
    run(agent._handle_relationship_event(removed_event))
    assert discord.friend_requests == ['2']

    # An unmonitored user's relationship events do nothing.
    agent._monitored_users.clear()
    discord.friend_requests.clear()
    run(agent._handle_relationship_event(removed_event))
    assert discord.friend_requests == []


def test_context_helpers_parse_fences_and_format_history():
    from datetime import datetime, timezone
    from diskit.agent import format_history, parse_context_json
    from diskit.agent.context import default_data_dir

    assert parse_context_json('```json\n{"topics": ["a"]}\n```') == {'topics': ['a']}
    assert parse_context_json('not json') == {'summary': 'not json'}
    assert parse_context_json('prefix {"x": 1} suffix') == {'x': 1}
    assert default_data_dir({'RESPONSE_AGENT_DATA_DIR': '/tmp/ctx'}) == '/tmp/ctx'
    assert 'user (user2)' in format_history([make_history_message(
        '1', '2', 'hello', datetime.now(timezone.utc))], None)

