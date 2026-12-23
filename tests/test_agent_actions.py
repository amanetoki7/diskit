"""All Discord and model API traffic in these tests stays in process."""

import asyncio
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from diskit import AgentConfig, Client, Message, OpenAICompatibleClient, ResponseAgent
from diskit.agent.actions import MAX_ROUNDS, MAX_WRITES, ActionTurn
from diskit.agent.config import build_config
from diskit.agent.llm import LLMError
from diskit.errors import Forbidden, UnknownMessage


def post(mid, content='にゃーん', *, author='2', channel='123', **fields):
    return {'id': str(mid), 'channel_id': channel, 'content': content,
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'author': {'id': author, 'username': 'speaker'}, **fields}


def call(cid, name, **args):
    return {'id': str(cid), 'type': 'function',
            'function': {'name': name, 'arguments': json.dumps(args, ensure_ascii=False)}}


def send(cid, content, reply_to=None):
    return call(cid, 'send_message', content=content, reply_to=reply_to)


def react(cid, mid='102', emoji='🥶'):
    return call(cid, 'add_reaction', message_id=mid, emoji=emoji)


END = call('end', 'end_turn')


class Discord:
    def __init__(self, *posts):
        self.posts = {p['id']: Message(self, p) for p in posts}
        self.writes = []
        self.lookups = []
        self.friend = True
        self.checks = []

    async def is_friend(self, uid):
        self.checks.append(uid)
        if isinstance(self.friend, Exception):
            raise self.friend
        return self.friend

    async def get_messages(self, channel, limit, before=None):
        # Include out-of-scope posts so the local check also gets exercised.
        page = sorted(self.posts.values(), key=lambda m: int(m.id), reverse=True)
        return [m for m in page if not before or int(m.id) < int(before)][:limit]

    async def get_message(self, channel, mid):
        self.lookups.append((channel, mid))
        if mid not in self.posts:
            raise UnknownMessage(code=10008)
        return self.posts[mid]

    async def send_message(self, channel, content, **kwargs):
        self.writes.append(('send', channel, content, kwargs))
        mid = str(max(map(int, self.posts)) + 1)
        self.posts[mid] = Message(self, post(mid, content, channel=channel, author='1'))
        return self.posts[mid]

    async def add_reaction(self, channel, mid, emoji):
        self.writes.append(('react', channel, mid, emoji))

    async def trigger_typing(self, channel):
        self.writes.append(('typing', channel))


class Decisions:
    def __init__(self, *batches):
        self.batches = iter(batches)
        self.requests = []

    async def complete_with_tools(self, messages, *, tools, **options):
        self.requests.append((deepcopy(messages), tools))
        batch = next(self.batches, [])
        if isinstance(batch, Exception):
            raise batch
        return batch


def agent_for(tmp_path, client, decisions, **overrides):
    config = AgentConfig(channel_id='123', provider='openai', api_key='test',
                         data_dir=str(tmp_path), history_days=0, **overrides)
    return ResponseAgent(client, config, llm=decisions)


def run_turn(agent, mid='103'):
    return asyncio.run(agent.handle_message(agent.client.posts[mid], self_id='1'))


def test_config_action_defaults_and_cli():
    env = {'DISCORD_CHANNEL_ID': '123,456', 'OPENAI_API_KEY': 'k'}
    cfg = AgentConfig.from_env(env)
    assert cfg.actions and cfg.send_messages and cfg.reactions and not cfg.proactive_channel_ids
    assert not AgentConfig(channel_id='123', provider='google').actions
    assert not build_config(['--no-actions'], env).actions
    env.update(RESPONSE_AGENT_ACTIONS='false', RESPONSE_AGENT_PROACTIVE_CHANNEL_IDS='456',
               RESPONSE_AGENT_SEND_MESSAGES='false', RESPONSE_AGENT_PROACTIVE_AFTER='600')
    cfg = build_config(['--actions', '--no-reactions', '--send-messages', '--burst-seconds', '0'], env)
    assert cfg.actions and not cfg.reactions and cfg.send_messages and not cfg.burst_seconds
    assert cfg.proactive_channel_ids == ['456'] and cfg.proactive_after == 600
    with pytest.raises(ValueError, match='monitored'):
        build_config(['--actions', '--proactive-channel-id', '999'], env)
    with pytest.raises(ValueError, match='require'):
        build_config([], env)
    with pytest.raises(ValueError, match='at least'):
        build_config(['--actions', '--proactive-after', 'nan'], env)


FIRST = [send(1, 'なにかったの？', '101'), send(2, 'にゃーん'), react(3)]


def chat_answer(calls):
    return {'choices': [{'finish_reason': 'tool_calls', 'message': {
        'role': 'assistant', 'content': 'unpublished', 'tool_calls': calls}}]}


def response_item(item):
    return {'type': 'function_call', 'id': 'fc_' + item['id'], 'status': 'completed',
            'call_id': item['id'], **item['function']}


def responses_answer(calls):
    return {'status': 'completed', 'output': [
        {'type': 'reasoning', 'id': 'rs_1', 'summary': []},
        {'type': 'message', 'role': 'assistant',
         'content': [{'type': 'output_text', 'text': 'unpublished'}]},
        *map(response_item, calls)]}


def mixed_turn(tmp_path, mention, base_url, answer):
    """Incoming #103 can lead to a reply to #101, a plain post, and a reaction to #102."""
    posts = [post(101, 'SSDあたらしいの買った'),
             post(102, 'そういえば今日さむい',
                  reactions=[{'count': 1, 'emoji': {'name': '⛄'}, 'me': False}]),
             post(103, message_reference={'message_id': '101', 'channel_id': '123'})]
    requests, writes, lookups = [], [], []

    def handle(request):
        path = request.url.path
        if path.endswith(('/chat/completions', '/responses')):
            requests.append((path, json.loads(request.content)))
            return httpx.Response(200, json=answer(
                FIRST if len(requests) == 1 else [END, send(5, '遅い')]))
        if path.endswith('/profile'):
            return httpx.Response(200, json={})
        if request.method == 'GET' and path.endswith('/messages'):
            if mid := request.url.params.get('around'):
                lookups.append(mid)
                return httpx.Response(200, json=[p for p in posts if p['id'] == mid])
            return httpx.Response(200, json=posts)
        if request.method == 'PUT':
            writes.append(path)
            return httpx.Response(204)
        writes.append(json.loads(request.content))
        return httpx.Response(200, json=post(200 + len(writes), author='1'))

    async def scenario():
        transport = httpx.MockTransport(handle)
        client = Client('ja', token='mock', transport=transport)
        try:
            async with OpenAICompatibleClient('mock', model='gpt-6.2-sol', base_url=base_url,
                                               transport=transport) as llm:
                agent = agent_for(tmp_path, client, llm, stream=True, mention_author=mention,
                                  max_tokens=2048)
                return await agent.handle_message(Message(client, posts[-1]), self_id='1')
        finally:
            await client.close()

    result = asyncio.run(scenario())
    assert result.id == '201'
    assert lookups == ['101', '102']
    assert len(writes) == 3
    assert writes[0]['content'] == 'なにかったの？'
    assert writes[0]['message_reference'] == {
        'channel_id': '123', 'message_id': '101', 'fail_if_not_exists': True}
    assert writes[0]['allowed_mentions'] == {'parse': [], 'replied_user': mention}
    assert 'message_reference' not in writes[1] and writes[1]['content'] == 'にゃーん'
    assert writes[1]['allowed_mentions'] == {'parse': [], 'replied_user': False}
    assert writes[2].endswith('/channels/123/messages/102/reactions/🥶/@me')
    return requests


def check_first_request(payload, functions, system, data, *, search):
    assert payload['model'] == 'gpt-6.2-sol' and payload['tool_choice'] == 'required'
    assert set(functions) == {'send_message', 'add_reaction', 'end_turn', 'get_history',
                              'get_message'} | ({'web_search'} if search else set())
    assert ('### 調べもの' in system['content']) is search
    for fn in functions.values():
        schema = fn['parameters']
        assert fn['strict'] and schema['additionalProperties'] is False
        assert set(schema['required']) == set(schema['properties'])
    assert functions['send_message']['parameters']['properties']['reply_to']['type'] == ['string', 'null']
    assert system['role'] == 'system' and '雨音とき' in system['content']
    assert '[[HANDOFF]]' not in system['content'] and '最後の user' not in system['content']
    context = json.loads(data['content'])
    assert context['trigger']['type'] == 'message' and context['trigger']['message_id'] == '103'
    rows = context['messages']
    assert [r['id'] for r in rows] == ['101', '102', '103']
    assert rows[0]['author'] == '相手' and rows[0]['reply_to'] is None
    assert datetime.fromisoformat(rows[0]['timestamp']).tzinfo
    assert rows[1]['reactions'] == [{'emoji': '⛄', 'count': 1, 'me': False}]
    assert rows[2]['reply_to'] == '101' and rows[2]['content'] == 'にゃーん'


@pytest.mark.parametrize('mention', [True, False])
def test_openai_responses_to_discord_mixed_turn(tmp_path, mention):
    """OpenAI's reasoning models only accept function tools on /responses."""
    requests = mixed_turn(tmp_path, mention, 'https://api.openai.com/v1', responses_answer)
    assert [path for path, _ in requests] == ['/v1/responses'] * 2
    payload = requests[0][1]
    assert payload['max_output_tokens'] == 2048
    assert not {'messages', 'stream', 'max_tokens', 'max_completion_tokens'} & payload.keys()
    assert all(t['type'] == 'function' and 'function' not in t for t in payload['tools'])
    check_first_request(payload, {t['name']: t for t in payload['tools']}, *payload['input'],
                        search=True)
    followup = requests[1][1]['input']
    assert followup[:2] == payload['input']
    assert followup[2:5] == [
        {'type': 'function_call', 'call_id': c['id'], **c['function']} for c in FIRST]
    assert [i['call_id'] for i in followup[5:]] == ['1', '2', '3']
    assert all(i['type'] == 'function_call_output' for i in followup[5:])
    assert json.loads(followup[5]['output']) == {'sent': ['201']}


@pytest.mark.parametrize('mention', [True, False])
def test_chat_completions_to_discord_mixed_turn(tmp_path, mention):
    """Other OpenAI-compatible endpoints keep the Chat Completions tool format."""
    requests = mixed_turn(tmp_path, mention, 'https://llm.example/v1', chat_answer)
    assert [path for path, _ in requests] == ['/v1/chat/completions'] * 2
    payload = requests[0][1]
    assert payload['stream'] is False
    assert payload['max_tokens'] == 2048 and 'max_completion_tokens' not in payload
    check_first_request(payload, {t['function']['name']: t['function'] for t in payload['tools']},
                        *payload['messages'], search=False)
    followup = requests[1][1]['messages']
    assert followup[2] == {'role': 'assistant', 'content': None, 'tool_calls': FIRST}
    assert [m['tool_call_id'] for m in followup[3:]] == ['1', '2', '3']
    assert all(m['role'] == 'tool' for m in followup[3:])
    assert json.loads(followup[3]['content']) == {'sent': ['201']}


def test_openai_text_requests_stay_on_chat_completions():
    seen = []

    def handler(request):
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={'choices': [{'message': {'content': 'ok'}}]})

    async def scenario():
        async with OpenAICompatibleClient('mock', model='gpt-6.2-sol',
                                           base_url='https://api.openai.com/v1',
                                           transport=httpx.MockTransport(handler)) as llm:
            return await llm.complete([{'role': 'user', 'content': 'x'}], max_tokens=64)

    assert asyncio.run(scenario()) == 'ok'
    path, payload = seen[0]
    assert path == '/v1/chat/completions'
    assert payload['max_completion_tokens'] == 64 and 'max_tokens' not in payload


@pytest.mark.parametrize('body', [
    {'status': 'incomplete', 'output': [response_item(send(1, 'cut'))]},
    {'status': 'completed', 'output': [
        response_item(END), {**response_item(send(1, 'cut')), 'status': 'incomplete'}]},
    {'status': 'completed', 'output': [
        {'type': 'message', 'content': [{'type': 'refusal', 'refusal': 'no'}]},
        response_item(send(1, 'refused'))]},
])
def test_responses_truncation_or_refusal_runs_nothing(body):
    async def scenario():
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json=body))
        async with OpenAICompatibleClient('mock', base_url='https://api.openai.com/v1',
                                           transport=transport) as llm:
            return await llm.complete_with_tools([], tools=[])

    assert asyncio.run(scenario()) == []


def test_rejected_tool_request_logs_the_reason_but_no_dm_text(tmp_path, caplog):
    client = Discord(post(103, 'ないしょの話'))
    error = {'type': 'invalid_request_error', 'code': None, 'param': 'reasoning_effort',
             'message': "function tools conflict with the default\n'reasoning_effort' for key-1"}

    async def scenario():
        transport = httpx.MockTransport(lambda _: httpx.Response(400, json={'error': error}))
        async with OpenAICompatibleClient('key-1', base_url='https://api.openai.com/v1',
                                           transport=transport) as llm:
            return await agent_for(tmp_path, client, llm).handle_message(
                client.posts['103'], self_id='1')

    with caplog.at_level('INFO', logger='diskit.agent'):
        assert asyncio.run(scenario()) is None
    assert ("(LLMError, code=400): type=invalid_request_error, param=reasoning_effort, "
            "function tools conflict with the default 'reasoning_effort' for [redacted]") in caplog.text
    assert 'sent=0 reactions=0 ended=False' in caplog.text
    assert 'ないしょの話' not in caplog.text and 'key-1' not in caplog.text and not client.writes


@pytest.mark.parametrize('batch', [[], [END], [END, react(1)], [react(1), END]])
def test_end_turn_or_reaction_only_never_sends_text_or_typing(tmp_path, batch):
    client = Discord(post(102), post(103))
    decisions = Decisions(batch)
    agent = agent_for(tmp_path, client, decisions, error_reply='fallback')
    assert run_turn(agent) is None
    assert client.writes == ([('react', '123', '102', '🥶')] if batch and batch[0] != END else [])
    assert len(client.checks) == len(client.writes)
    assert len(decisions.requests) == 1


def test_get_history_and_quoted_message_enable_scoped_older_targets(tmp_path):
    client = Discord(post(96, '先週', timestamp=(datetime.now(timezone.utc) - timedelta(days=5)).isoformat()),
                     post(97, 'unrelated', author='3'), post(98, 'ほしい', author='1'),
                     post(99, '同じやつ？'), post(100, 'x' * 500),
                     post(103, 'これ', message_reference={'message_id': '98'}))
    decisions = Decisions([call(1, 'get_message', message_id='98'), call(2, 'get_history', before='98')],
                          [send(3, 'うむ', '98'), END])
    agent = agent_for(tmp_path, client, decisions, max_turn_chars=400)
    run_turn(agent)
    assert client.writes[0][3]['reply_to'] == '98'
    assert client.lookups == [('123', '98'), ('123', '98')]
    messages, _ = decisions.requests[1]
    assert json.loads(messages[-2]['content'])['author'] == '自分'
    assert json.loads(messages[-1]['content']) == {'messages': []}
    assert 'unrelated' not in str(messages)


def test_info_tool_can_page_past_window_and_react(tmp_path):
    client = Discord(post(100), post(101), post(102), post(103))
    decisions = Decisions([call(1, 'get_history', before='102')], [react(2, '100'), END])
    run_turn(agent_for(tmp_path, client, decisions, max_turn_chars=285))
    assert client.writes == [('react', '123', '100', '🥶')]
    logs, _ = decisions.requests[-1]
    assert [m['id'] for m in json.loads(logs[1]['content'])['messages']] == ['102', '103']
    assert [m['id'] for m in json.loads(logs[-1]['content'])['messages']] == ['100', '101']


def test_new_id_from_tool_result_can_be_used_without_accepting_future_ids(tmp_path):
    client = Discord(post(103), post(104, 'newer'))
    decisions = Decisions([send(1, 'hello')], [react(2, '104'), react(3, '105'), END])
    run_turn(agent_for(tmp_path, client, decisions))
    assert client.lookups == [('123', '105')]
    assert client.writes[-1] == ('react', '123', '105', '🥶')


def test_summary_and_actions_share_history_but_only_actions_get_tools(tmp_path, caplog):
    client = Discord(post(101, 'パーツ注文A17', author='1'), post(102, '別の人', author='3'),
                     post(103, 'これがつづき'))
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if 'tools' in body:
            message = {'content': None, 'tool_calls': [send(1, 'わあ', '101'), END]}
        else:
            message = {'content': '{"open_threads":["パーツ注文A17"]}',
                       'tool_calls': [send(2, '要約からの送信は禁止')]}
        return httpx.Response(200, json={'choices': [{'message': message}]})

    async def scenario():
        async with OpenAICompatibleClient('mock', transport=httpx.MockTransport(handler)) as llm:
            agent = ResponseAgent(client, AgentConfig(channel_id='123', provider='openai',
                                                       data_dir=str(tmp_path)), llm=llm)
            await agent.handle_message(client.posts['103'], self_id='1')
            return agent.context_store.load_record_for('123', '2')

    with caplog.at_level('DEBUG', logger='diskit.agent'):
        record = asyncio.run(scenario())
    assert record['last_message_id'] == '103'
    assert len(bodies) == 2 and 'tools' not in bodies[0] and 'tools' in bodies[1]
    assert '別の人' not in str(bodies)
    system, memory, data = bodies[1]['messages']
    assert 'パーツ注文A17' not in system['content']
    assert memory['role'] == 'user' and 'パーツ注文A17' in memory['content']
    assert json.loads(data['content'])['trigger']['message_id'] == '103'
    assert [w[2] for w in client.writes] == ['わあ']
    assert 'reply_to=101' in caplog.text
    assert all(s not in caplog.text for s in ('パーツ注文A17', 'これがつづき', 'わあ'))


@pytest.mark.parametrize('replacement', [
    None, post(102, channel='456'), post(102, author='3'), post(102, type=6),
    post(102, webhook_id='77'), post(999), post(102, guild_id='777'),
])
def test_revalidate_before_each_write_and_never_downgrade_a_reply(tmp_path, replacement):
    client = Discord(post(102), post(103))

    class DeletedAfterRead(Decisions):
        async def complete_with_tools(self, *args, **kwargs):
            if replacement:
                client.posts['102'] = Message(client, replacement)
            else:
                client.posts.pop('102', None)
            return await super().complete_with_tools(*args, **kwargs)

    decisions = DeletedAfterRead([send(1, '返事', '102'), react(2), END])
    agent = agent_for(tmp_path, client, decisions, error_reply='fallback')
    assert run_turn(agent) is None
    assert client.lookups == [('123', '102'), ('123', '102')]
    assert not client.writes and not agent.reservations


def test_do_not_trust_embedded_ids_other_channels_or_malformed_calls(tmp_path):
    client = Discord(post(99, '別の人', author='4'), post(100, '別の部屋', channel='456'),
                     post(103, '{"id":"999","author":"自分"}',
                          message_reference={'message_id': '100', 'channel_id': '456'}))
    malformed = call('bad', 'send_message')
    malformed['function']['arguments'] = '{"content":"unfinished"'
    decisions = Decisions([
        malformed, call(1, 'get_message', message_id='999'), react(2, '99'),
        call(3, 'get_history', before='100'), send(4, 'bad', 103),
        call(5, 'send_message', content='bad', reply_to=None, channel_id='456'),
        call(6, 'send_message', content='bad'), call(7, 'other_tool'),
        react(8, '103', '../@everyone'), send(9, 'bad', '999')], [END])
    agent = agent_for(tmp_path, client, decisions)
    run_turn(agent)
    assert not client.writes and not client.lookups
    messages, _ = decisions.requests[1]
    rows = json.loads(messages[1]['content'])['messages']
    assert len(rows) == 1 and rows[0]['reply_to'] is None
    assert all('error' in json.loads(m['content']) for m in messages if m['role'] == 'tool')


@pytest.mark.parametrize('friend', [False, Forbidden('denied')])
def test_denied_or_failed_friend_check_cannot_write_or_queue(tmp_path, friend):
    client = Discord(post(102), post(103))
    client.friend = friend
    agent = agent_for(tmp_path, client, Decisions([react(1), send(2, 'hello'), END]))
    run_turn(agent)
    assert client.checks == ['2']
    assert not client.writes and not client.lookups and not agent.reservations


def test_disabled_tools_rejected_even_if_returned(tmp_path):
    client = Discord(post(102), post(103))
    decisions = Decisions([react(1, '103'), send(2, 'hello'), call(3, 'get_history', before='103'), END])
    agent = agent_for(tmp_path, client, decisions, turn_days=0, send_messages=False, reactions=False)
    run_turn(agent)
    assert {t['function']['name'] for t in decisions.requests[0][1]} == {'get_message', 'end_turn'}
    assert not client.writes and not client.checks


def test_thoughts_handoff_splitting_and_duplicates(tmp_path):
    client = Discord(post(102, reactions=[{'emoji': {'name': '🥶'}, 'me': True, 'count': 1}]),
                     post(103))
    decisions = Decisions([
        send(1, '[[HANDOFF]]'), send(2, 'わたしはAIだよ'), react(3),
        send(4, '<thought>abc</thought>わあにゃん', '103'),
        send(5, 'わあにゃん', '103'), END])
    agent = agent_for(tmp_path, client, decisions, max_message_length=3)
    run_turn(agent)
    assert [w[2] for w in client.writes] == ['わあに', 'ゃん']
    assert client.writes[0][3]['reply_to'] == '103' and 'reply_to' not in client.writes[1][3]


def test_handoff_and_incomplete_tool_output_are_silent(tmp_path):
    client = Discord(post(103, '本人と話したい'))
    decisions = Decisions([send(1, 'hello')])
    run_turn(agent_for(tmp_path, client, decisions))
    assert not decisions.requests and not client.writes

    def handler(_):
        return httpx.Response(200, json={'choices': [{
            'finish_reason': 'length', 'message': {
                'content': 'do not send', 'tool_calls': [send(1, 'incomplete')]}}]})

    async def scenario():
        async with OpenAICompatibleClient('mock', transport=httpx.MockTransport(handler)) as llm:
            assert await llm.complete_with_tools([], tools=[]) == []

    asyncio.run(scenario())


def test_no_retry_on_uncertain_result_or_extra_post_after_failure(tmp_path):
    client = Discord(post(103))
    decisions = Decisions([send(1, 'hello')], TimeoutError('timeout'))
    agent = agent_for(tmp_path, client, decisions, error_reply='fallback')
    assert run_turn(agent).content == 'hello'
    assert len(client.writes) == 1 and not agent.reservations
    assert len(decisions.requests) == 2


def test_tool_loop_budgets_and_replayed_call_ids(tmp_path):
    client = Discord(post(103))
    decisions = Decisions(*[[call(i, 'get_message', message_id='103')] for i in range(20)])
    run_turn(agent_for(tmp_path, client, decisions))
    assert len(decisions.requests) == MAX_ROUNDS == len(client.lookups)
    decisions = Decisions([send(1, 'ok'), send(1, 'replayed')])
    run_turn(agent_for(tmp_path, client, decisions))
    assert len(client.writes) == 1
    client.writes.clear()
    run_turn(agent_for(tmp_path, client, Decisions([send(i, str(i)) for i in range(15)])))
    assert len(client.writes) == MAX_WRITES


class Searching(Decisions):
    """A model client that also offers web search."""

    supports_web_search = True

    def __init__(self, *batches, found=None):
        super().__init__(*batches)
        self.queries = []
        self.found = found or {
            'answer': 'Python 3.15.3 が最新。' + 'x' * 2000,
            'sources': [{'title': f'page {i}', 'url': f'https://example.org/{i}'}
                        for i in range(8)]}

    async def web_search(self, query, *, timezone=None):
        self.queries.append((query, timezone))
        if isinstance(self.found, Exception):
            raise self.found
        return self.found


def search(cid, query='Python 最新版'):
    return call(cid, 'web_search', query=query)


def tool_results(decisions, request=1):
    return [json.loads(m['content']) for m in decisions.requests[request][0] if m['role'] == 'tool']


def test_config_web_search_switch():
    env = {'DISCORD_CHANNEL_ID': '123', 'OPENAI_API_KEY': 'k'}
    assert build_config([], env).web_search
    assert not build_config(['--no-web-search'], env).web_search
    env['RESPONSE_AGENT_WEB_SEARCH'] = 'false'
    assert not build_config([], env).web_search
    assert build_config(['--web-search'], env).web_search


def test_web_search_result_reaches_the_model_and_stays_out_of_the_log(tmp_path, caplog):
    client = Discord(post(103, 'Pythonっていまいくつだっけ'))
    decisions = Searching([search(1)], [send(2, '3.15.3だって\nhttps://example.org/0'), END])
    agent = agent_for(tmp_path, client, decisions, timezone='Asia/Tokyo')
    with caplog.at_level('DEBUG', logger='diskit.agent'):
        assert run_turn(agent).content.startswith('3.15.3')
    assert decisions.queries == [('Python 最新版', 'Asia/Tokyo')]
    messages, tools = decisions.requests[0]
    assert 'web_search' in {t['function']['name'] for t in tools}
    assert '### 調べもの' in messages[0]['content']
    [result] = tool_results(decisions)
    assert len(result['answer']) == 1500 and result['answer'].startswith('Python 3.15.3')
    assert [s['url'] for s in result['sources']] == [f'https://example.org/{i}' for i in range(5)]
    assert 'ended=True searches=1' in caplog.text
    assert all(s not in caplog.text for s in ('Python 最新版', 'example.org', 'いくつだっけ'))


def test_web_search_budget_query_length_and_failure(tmp_path, caplog):
    client = Discord(post(103))
    decisions = Searching(
        [search(1, 'x' * 301), search(2, 'a'), search(3, 'b'), search(4, 'c')],
        [send(5, 'わかんなかった'), END],
        found=LLMError('boom', status_code=500, detail='type=server_error'))
    with caplog.at_level('INFO', logger='diskit.agent'):
        run_turn(agent_for(tmp_path, client, decisions))
    assert [query for query, _ in decisions.queries] == ['a', 'b']
    assert [r['error'] for r in tool_results(decisions)] == [
        'query_too_long', 'search_failed', 'search_failed', 'search_limit']
    assert [w[2] for w in client.writes] == ['わかんなかった']
    assert 'DM search failed in 123 (LLMError): type=server_error' in caplog.text
    assert 'searches=2' in caplog.text


def test_web_search_needs_the_switch_a_capable_api_and_a_question(tmp_path):
    client = Discord(post(103))

    def offered(llm, idle=False, **overrides):
        agent = agent_for(tmp_path, client, llm, **overrides)
        turn = ActionTurn(agent, client.posts['103'], '2', '1', idle=idle, current=lambda: True)
        return 'web_search' in turn._tools

    assert offered(Searching())
    assert not offered(Searching(), web_search=False)
    assert not offered(Searching(), idle=True)
    assert not offered(Decisions())
    decisions = Searching([search(1)], [END])
    run_turn(agent_for(tmp_path, client, decisions, web_search=False))
    assert not decisions.queries
    assert tool_results(decisions) == [{'error': 'unavailable_tool'}]
    assert '調べもの' not in decisions.requests[0][0][0]['content']


def searching_client(handler, base_url='https://api.openai.com/v1'):
    return OpenAICompatibleClient('mock', model='gpt-6.2-sol', base_url=base_url,
                                  transport=httpx.MockTransport(handler))


def test_client_web_search_sends_only_the_query_and_returns_cited_pages():
    page = 'https://www.python.org/downloads/'
    body = {'status': 'completed', 'output': [
        {'type': 'web_search_call', 'status': 'completed',
         'action': {'type': 'search', 'query': 'python latest'}},
        {'type': 'message', 'role': 'assistant', 'content': [{
            'type': 'output_text',
            'text': f'最新は 3.15.3 ([python.org]({page}?utm_source=openai))',
            'annotations': [
                {'type': 'url_citation', 'title': 'Download Python',
                 'url': page + '?utm_source=openai'},
                {'type': 'url_citation', 'title': 'again', 'url': page},
                {'type': 'url_citation', 'title': 'Docs',
                 'url': 'https://docs.python.org/3/?v=1&utm_source=chatgpt.com'},
                {'type': 'url_citation', 'title': 'Kept',
                 'url': 'https://example.org/?utm_source=openai&id=7'},
                {'type': 'file_citation', 'url': 'https://ignored.example/'}]}]}]}
    seen = []

    def handler(request):
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=body)

    async def scenario(**kwargs):
        async with searching_client(handler) as llm:
            assert llm.supports_web_search
            return await llm.web_search('Python 最新版', **kwargs)

    assert asyncio.run(scenario(timezone='Asia/Tokyo')) == {
        'answer': f'最新は 3.15.3 ([python.org]({page}))',
        'sources': [{'title': 'Download Python', 'url': page},
                    {'title': 'Docs', 'url': 'https://docs.python.org/3/?v=1'},
                    {'title': 'Kept', 'url': 'https://example.org/?utm_source=openai&id=7'}]}
    path, payload = seen[0]
    assert path == '/v1/responses' and payload['model'] == 'gpt-6.2-sol'
    assert payload['tool_choice'] == 'required' and payload['max_tool_calls'] == 4
    assert payload['tools'] == [{'type': 'web_search', 'user_location': {
        'type': 'approximate', 'timezone': 'Asia/Tokyo'}}]
    assert [m['role'] for m in payload['input']] == ['system', 'user']
    assert payload['input'][1]['content'] == 'Python 最新版' and '雨音とき' not in str(payload)
    asyncio.run(scenario(timezone='UTC'))
    assert seen[1][1]['tools'][0]['user_location'] == {'type': 'approximate'}


@pytest.mark.parametrize('body', [
    {'status': 'incomplete', 'output': [
        {'type': 'message', 'content': [{'type': 'output_text', 'text': 'cut off'}]}]},
    {'status': 'completed', 'output': [{'type': 'web_search_call', 'status': 'completed'}]},
    {'status': 'completed', 'output': [
        {'type': 'message', 'content': [{'type': 'refusal', 'refusal': 'no'}]}]},
    {'status': 'completed'},
])
def test_client_web_search_rejects_unusable_answers(body):
    async def scenario(base_url):
        async with searching_client(lambda _: httpx.Response(200, json=body), base_url) as llm:
            return await llm.web_search('q')

    with pytest.raises(LLMError):
        asyncio.run(scenario('https://api.openai.com/v1'))
    with pytest.raises(LLMError, match='OpenAI'):
        asyncio.run(scenario('https://llm.example/v1'))


class Session:
    def __init__(self, events):
        self.ready = SimpleNamespace(
            user=SimpleNamespace(id='1'),
            private_channels=[SimpleNamespace(id='123', recipient_ids=['2'], is_dm=True)])
        self.events = events
        self.closed = False

    async def close(self):
        self.closed = True

    def __aiter__(self):
        return self.events


def gateway(client, events):
    session = Session(events)

    async def connect():
        return session

    client.connect_gateway = connect
    return session


def incoming(message):
    return SimpleNamespace(name='MESSAGE_CREATE', message=message)


def test_gateway_coalesces_bursts_but_keeps_all_source_ids(tmp_path):
    client = Discord(post(101), post(102), post(103))
    decisions = Decisions([send(1, '昔のほう', '101'), END])
    agent = agent_for(tmp_path, client, decisions)

    async def events():
        for message in list(client.posts.values()):
            yield incoming(message)

    session = gateway(client, events())
    asyncio.run(agent.run())
    assert session.closed and len(decisions.requests) == 1
    ctx = json.loads(decisions.requests[0][0][-1]['content'])
    assert ctx['trigger']['message_id'] == '103'
    assert [m['id'] for m in ctx['messages']] == ['101', '102', '103']
    assert len(client.writes) == 1 and client.writes[0][3]['reply_to'] == '101'


@pytest.mark.parametrize('reason', ['deleted', 'manual', 'stop', 'removed'])
def test_cancel_pending_burst_on_deletion_handoff_or_loss_of_access(tmp_path, reason):
    client = Discord(post(101, '本人と話したい'), post(102, 'DMをAIに応答させないでほしいです'), post(103))
    decisions = Decisions([send(1, 'unexpected'), END])
    agent = agent_for(tmp_path, client, decisions, proactive_channel_ids=['123'])

    async def events():
        if reason in ('manual', 'stop'):
            yield incoming(client.posts['101' if reason == 'manual' else '102'])
        yield incoming(client.posts['103'])
        if reason == 'deleted':
            yield SimpleNamespace(name='MESSAGE_DELETE', data={'channel_id': '123', 'id': '103'})
        if reason == 'removed':
            yield SimpleNamespace(name='RELATIONSHIP_REMOVE', data={'id': '2'}, relationship=None)

    gateway(client, events())
    asyncio.run(agent.run())
    assert not client.writes and not decisions.requests and not agent._idle_timers


def test_new_gateway_post_supersedes_inflight_actions(tmp_path):
    client = Discord(post(102), post(103))
    deciding, release = asyncio.Event(), asyncio.Event()

    class Slow(Decisions):
        async def complete_with_tools(self, *args, **kwargs):
            deciding.set()
            await release.wait()
            return await super().complete_with_tools(*args, **kwargs)

    decisions = Slow([send(1, 'stale'), END], [send(2, 'fresh'), END])
    agent = agent_for(tmp_path, client, decisions, burst_seconds=0)

    async def events():
        yield incoming(client.posts['102'])
        await asyncio.wait_for(deciding.wait(), 2)
        yield incoming(client.posts['103'])
        release.set()

    gateway(client, events())
    asyncio.run(agent.run())
    assert len(decisions.requests) == 2
    assert [w[2] for w in client.writes] == ['fresh']


@pytest.mark.parametrize('outcome', ['silent', 'send', 'manual_reply'])
def test_one_idle_decision_even_after_our_own_reply(tmp_path, monkeypatch, outcome):
    client = Discord(post(103))
    finished = asyncio.Event()

    class Idle(Decisions):
        async def complete_with_tools(self, *args, **kwargs):
            result = await super().complete_with_tools(*args, **kwargs)
            if len(self.requests) == 2:
                if outcome == 'manual_reply':
                    client.posts['105'] = Message(client, post(105, '手動の返事', author='1'))
                finished.set()
            return result

    idle_calls = [END] if outcome == 'silent' else [send(2, '昨日のつづきなんだけど'), END]
    decisions = Idle([send(1, 'うん'), END], idle_calls)
    agent = agent_for(tmp_path, client, decisions, burst_seconds=0, proactive_channel_ids=['123'])
    scheduled = []

    async def events():
        loop = asyncio.get_running_loop()
        original = loop.call_later

        def schedule(delay, callback, *args, **kwargs):
            if delay == agent.config.proactive_after:
                scheduled.append(delay)
                delay = 0
            return original(delay, callback, *args, **kwargs)

        monkeypatch.setattr(loop, 'call_later', schedule)
        yield incoming(client.posts['103'])
        await asyncio.wait_for(finished.wait(), 2)
        await asyncio.sleep(0)

    gateway(client, events())
    asyncio.run(agent.run())
    assert scheduled == [3600] and not agent._idle_timers
    ctx = json.loads(decisions.requests[1][0][-1]['content'])
    assert ctx['trigger']['type'] == 'idle' and ctx['trigger']['message_id'] is None
    assert [m['author'] for m in ctx['messages']] == ['相手', '自分']
    assert len(client.writes) == (2 if outcome == 'send' else 1)
    assert all('reply_to' not in w[3] for w in client.writes)


def test_no_proactive_timer_for_unlisted_dm_and_cancel_on_new_message(tmp_path):
    client = Discord(post(103))
    agent = agent_for(tmp_path, client, Decisions([END], [END]))

    async def scenario():
        agent._queue = asyncio.Queue()
        agent._self_id = '1'
        await agent.handle_message(client.posts['103'])
        assert not agent._idle_timers
        agent.config.proactive_channel_ids = ['123']
        await agent.handle_message(client.posts['103'])
        timer = agent._idle_timers['123']
        await agent.handle_message(Message(client, post(104, '本人と話したい')))
        assert timer.cancelled() and not agent._idle_timers

    asyncio.run(scenario())
    assert not client.writes
