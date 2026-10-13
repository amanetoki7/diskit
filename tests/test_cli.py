import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from diskit import Client
from diskit.cli import STATE_ALIASES, build_parser, main, parse_expires, run, status_to_json
from diskit.settings_proto import StatusSettings

CLEARED = 'WhcKCAoGb25saW5lGgIIASoHCPqZjKuTNA=='
WITH_EXPIRY = 'WjEKCAoGb25saW5lEhgKBG5lbXUh746cO6EBAAAp7zJ2NqEBAAAaAggBKgcI+pmMq5M0'


def test_parser_accepts_the_documented_commands():
    p = build_parser()
    a = p.parse_args(['set', 'status', '-m', 'ねむたいなぁ'])
    assert (a.command, a.target, a.message, a.emoji, a.expires) == ('set', 'status', 'ねむたいなぁ', None, None)
    a = p.parse_args(['set', 'status', '-m', 'ねむたいなぁ', '-e', ':heart:', '-x', '4h'])
    assert (a.emoji, a.expires) == (':heart:', '4h')
    for state in ('online', 'as-offline', 'offline', 'invisible', 'idle', 'dnd'):
        assert p.parse_args(['set', 'state', state]).state == state
    assert STATE_ALIASES['as-offline'] == STATE_ALIASES['offline'] == 'invisible'
    assert p.parse_args(['rm', 'status']).command == 'rm'
    assert p.parse_args(['get', 'status']).target == 'status'
    assert p.parse_args(['get', 'state']).target == 'state'
    with pytest.raises(SystemExit):
        p.parse_args(['set', 'state', 'busy'])
    with pytest.raises(SystemExit):
        p.parse_args(['get'])


def test_parse_expires():
    now = datetime.now(timezone.utc)
    assert parse_expires(None) is None and parse_expires('never') is None
    assert abs((parse_expires('4h') - now) - timedelta(hours=4)) < timedelta(seconds=5)
    assert abs((parse_expires('30m') - now) - timedelta(minutes=30)) < timedelta(seconds=5)
    assert abs((parse_expires('today') - now) - timedelta(hours=24)) < timedelta(seconds=5)
    assert parse_expires('2026-10-15T03:20:28+09:00') == datetime(2026, 10, 14, 18, 20, 28, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        parse_expires('soon')


def test_status_to_json_shapes():
    assert status_to_json(StatusSettings.from_preloaded(CLEARED)) == {
        'message': None, 'emoji': None, 'emoji_shortcode': None, 'expires_at': None, 'created_at': None}
    doc = status_to_json(StatusSettings.from_preloaded(WITH_EXPIRY))
    assert doc['message'] == 'nemu' and doc['emoji'] is None
    # 1792001478383 ms / 1791915078383 ms: set 2026-10-13 18:11:18Z, "today" = +24 h
    assert doc['expires_at'] == '2026-10-14T18:11:18+00:00'
    assert doc['created_at'] == '2026-10-13T18:11:18+00:00'


class Recorder:
    def __init__(self, stored=CLEARED):
        self.stored = stored
        self.patches = []

    def __call__(self, request):
        if request.method == 'GET':
            return httpx.Response(200, json={'settings': self.stored})
        body = json.loads(request.content)
        self.patches.append(body['settings'])
        self.stored = body['settings']
        return httpx.Response(200, json={'settings': self.stored})


def cli(capsys, recorder, *argv):
    args = build_parser().parse_args(list(argv))
    client = Client('ja', token='t', transport=httpx.MockTransport(recorder))
    code = asyncio.run(run(args, client))
    out = capsys.readouterr().out
    return code, json.loads(out)


def test_set_get_rm_status_roundtrip(capsys):
    rec = Recorder()
    code, doc = cli(capsys, rec, 'set', 'status', '-m', 'ねむたいなぁ', '-e', ':heart:', '-x', '1h')
    assert code == 0
    assert doc['message'] == 'ねむたいなぁ'
    assert doc['emoji'] == '❤️' and doc['emoji_shortcode'] == ':heart:'
    assert doc['expires_at'] is not None
    sent = StatusSettings.from_preloaded(rec.patches[-1])
    assert sent.custom_status.text == 'ねむたいなぁ' and sent.custom_status.emoji_name == '❤️'
    assert sent.status == 'online' and sent.show_current_game is True
    assert sent.status_updated_at is not None

    code, doc = cli(capsys, rec, 'get', 'status')
    assert code == 0 and doc['message'] == 'ねむたいなぁ' and doc['emoji_shortcode'] == ':heart:'

    code, doc = cli(capsys, rec, 'rm', 'status')
    assert code == 0 and doc['message'] is None
    assert rec.patches[-1] == CLEARED

    code, doc = cli(capsys, rec, 'get', 'state')
    assert doc == {'state': 'online', 'expires_at': None}


def test_set_state_aliases_timer_and_keeps_custom_status(capsys):
    rec = Recorder(WITH_EXPIRY)
    code, doc = cli(capsys, rec, 'set', 'state', 'as-offline')
    assert code == 0 and doc == {'state': 'invisible', 'expires_at': None}
    sent = StatusSettings.from_preloaded(rec.patches[-1])
    assert sent.status == 'invisible' and sent.custom_status.text == 'nemu'

    code, doc = cli(capsys, rec, 'set', 'state', 'dnd', '-x', '8h')
    assert doc['state'] == 'dnd' and doc['expires_at'] is not None
    sent = StatusSettings.from_preloaded(rec.patches[-1])
    assert abs((sent.status_expires_at - datetime.now(timezone.utc)) - timedelta(hours=8)) < timedelta(seconds=5)

    code, doc = cli(capsys, rec, 'get', 'state')
    assert doc['state'] == 'dnd' and doc['expires_at'] == sent.status_expires_at.isoformat(timespec='seconds')

    code, doc = cli(capsys, rec, 'set', 'state', 'online')
    assert doc == {'state': 'online', 'expires_at': None}


def test_sessions_to_json_splits_aggregate_from_sessions():
    from diskit.cli import sessions_to_json
    doc = sessions_to_json([
        {'session_id': 'all', 'status': 'dnd', 'client_info': {'client': 'unknown', 'os': 'unknown'},
         'activities': [{'type': 4, 'state': 'nemu'}]},
        {'session_id': 'abc', 'status': 'dnd', 'client_info': {'client': 'web', 'os': 'other'}, 'activities': []},
        {'session_id': 'def', 'status': 'idle', 'client_info': {'client': 'desktop', 'os': 'windows'},
         'activities': [{'type': 4, 'state': 'nemu'}]},
    ])
    assert doc['visible_to_others'] == {'status': 'dnd', 'custom_status': 'nemu'}
    assert [(r['session_id'], r['status'], r['client'], r['custom_status']) for r in doc['sessions']] == [
        ('abc', 'dnd', 'web', None), ('def', 'idle', 'desktop', 'nemu')]
    assert build_parser().parse_args(['get', 'sessions']).target == 'sessions'

    # no "all" row (we were invisible): computed with online > idle > dnd, own session dropped
    doc = sessions_to_json([
        {'session_id': 'me', 'status': 'invisible', 'client_info': {'client': 'web', 'os': 'windows'}, 'activities': []},
        {'session_id': 'abc', 'status': 'dnd', 'client_info': {'client': 'web', 'os': 'other'}, 'activities': []},
        {'session_id': 'def', 'status': 'idle', 'client_info': {'client': 'desktop', 'os': 'windows'},
         'activities': [{'type': 4, 'state': 'nemu'}]},
    ], own_session_id='me')
    assert doc['visible_to_others'] == {'status': 'idle', 'custom_status': 'nemu'}
    assert [r['session_id'] for r in doc['sessions']] == ['abc', 'def']
    assert sessions_to_json([], 'me')['visible_to_others'] == {'status': 'offline', 'custom_status': None}


class FakeSession:
    """A held gateway session that only ends when cancelled."""
    session_id = 'fake'
    connected = True
    ready = None

    def __init__(self):
        self.closed = False
        self.presence_calls = []

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.sleep(3600)

    async def close(self, code=1000):
        self.closed = True

    async def update_presence(self, status, activities):
        self.presence_calls.append((status, activities))


def test_hold_closes_cleanly_on_ctrl_c(monkeypatch, capsys):
    import signal
    from diskit.cli import run_interruptible

    fake = FakeSession()

    async def fake_connect(self, presence=None, auto_reconnect=True):
        self._gateway = fake
        return fake

    monkeypatch.setattr(Client, 'connect_gateway', fake_connect)
    rec = Recorder(CLEARED)
    client = Client('ja', token='t', transport=httpx.MockTransport(rec))
    args = build_parser().parse_args(['set', 'state', 'idle', '--hold'])

    async def go():
        asyncio.get_running_loop().call_later(0.1, signal.raise_signal, signal.SIGINT)
        return await run_interruptible(args, client)

    code = asyncio.run(go())
    captured = capsys.readouterr()
    assert code == 130
    assert fake.closed
    assert fake.presence_calls[-1][0] == 'idle'              # the hold did broadcast
    assert json.loads(captured.out)['state'] == 'idle'
    assert 'press Ctrl+C' in captured.err
    assert 'Ctrl+C received' in captured.err
    assert 'connection closed' in captured.err
    # the previous SIGINT handler is restored
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_set_status_without_arguments_is_an_error(capsys):
    rec = Recorder()
    args = build_parser().parse_args(['set', 'status'])
    client = Client('ja', token='t', transport=httpx.MockTransport(rec))
    with pytest.raises(ValueError):
        asyncio.run(run(args, client))
    assert rec.patches == []


def test_main_reports_missing_token(monkeypatch, capsys):
    monkeypatch.delenv('DISCORD_TOKEN', raising=False)
    assert main(['get', 'status']) == 2
    assert 'DISCORD_TOKEN' in capsys.readouterr().err
