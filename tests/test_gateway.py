import asyncio
import json
import zlib

from diskit.gateway import (
    GatewayEvent,
    GatewaySession,
    MessageDeleteEvent,
    ReactionEvent,
    TypingEvent,
    _parse_event,
)


class FakeClient:
    token = 'token'
    _user_agent = 'ua'
    super_properties = {}

    def _on_ready(self, ready):
        self.ready = ready


class FakeSocket:
    """Hands out pre-built frames, like websockets' recv()."""

    def __init__(self, frames):
        self.frames = list(frames)
        self.sent = []

    async def recv(self):
        if not self.frames:
            raise asyncio.CancelledError
        return self.frames.pop(0)

    async def send(self, data):
        self.sent.append(json.loads(data))


def zlib_stream(messages):
    """Compresses `messages` as one zlib stream with a sync flush per message."""
    comp = zlib.compressobj()
    frames = []
    for m in messages:
        frames.append(comp.compress(json.dumps(m).encode()) + comp.flush(zlib.Z_SYNC_FLUSH))
    return frames


def test_zlib_stream_frames_are_reassembled_and_split_frames_buffered():
    hello = {'op': 10, 'd': {'heartbeat_interval': 41250}}
    ready = {'op': 0, 't': 'MESSAGE_DELETE', 's': 7, 'd': {'id': '1', 'channel_id': '2'}}
    big = {'op': 0, 't': 'X', 's': 8, 'd': {'blob': 'a' * 5000}}
    f1, f2, f3 = zlib_stream([hello, ready, big])
    # Discord may split one message over several WebSocket frames; only the
    # last one ends with the sync-flush marker.
    frames = [f1, f2[:5], f2[5:], f3[:100], f3[100:1000], f3[1000:]]

    session = GatewaySession(FakeClient())
    session._ws = FakeSocket(frames)
    session._inflator = zlib.decompressobj()

    async def run():
        return [await session._recv_payload() for _ in range(3)]

    out = asyncio.run(run())
    assert out[0] == hello
    assert out[1]['t'] == 'MESSAGE_DELETE'
    assert out[2]['d']['blob'] == 'a' * 5000


def test_text_frames_are_accepted_too():
    session = GatewaySession(FakeClient())
    session._ws = FakeSocket([json.dumps({'op': 11})])
    session._inflator = zlib.decompressobj()
    assert asyncio.run(session._recv_payload()) == {'op': 11}


def test_dispatch_sets_sequence_and_parses():
    session = GatewaySession(FakeClient())
    event = session._dispatch({'op': 0, 't': 'MESSAGE_DELETE', 's': 9,
                               'd': {'id': '1', 'channel_id': '2', 'guild_id': '3'}})
    assert isinstance(event, GatewayEvent)
    assert event.name == 'MESSAGE_DELETE' and event.sequence == 9
    assert event.parsed == MessageDeleteEvent('1', '2', '3')
    assert event.message is None


def test_parse_reaction_and_typing_and_unknown():
    client = FakeClient()
    r = _parse_event(client, 'MESSAGE_REACTION_ADD', {
        'user_id': '526621756329295882', 'type': 0, 'message_id': '1559404393244131399',
        'message_author_id': '1226888101226610770',
        'member': {'user': {'id': '526621756329295882', 'username': 'orange', 'discriminator': '0'},
                   'roles': ['1'], 'nick': None, 'joined_at': '2026-09-28T09:22:31.008000+00:00'},
        'emoji': {'name': 'AGI', 'id': '1555531163529904168'}, 'channel_id': '1551607699182067852',
        'burst': False, 'guild_id': '1551195569429422202'})
    assert isinstance(r, ReactionEvent)
    assert r.emoji_string == 'AGI:1555531163529904168'
    assert r.member.user.username == 'orange' and r.member.guild_id == '1551195569429422202'
    assert r.message_author_id == '1226888101226610770'

    t = _parse_event(client, 'TYPING_START', {'channel_id': '1', 'user_id': '2', 'timestamp': 3})
    assert t == TypingEvent('1', '2', 3, None, None)

    assert _parse_event(client, 'SESSIONS_REPLACE', [{'status': 'online'}]) is None
    assert _parse_event(client, 'MESSAGE_CREATE', {'broken': True}) is None
    # A malformed known event is swallowed rather than killing the loop.
    assert _parse_event(client, 'MESSAGE_REACTION_ADD', {'user_id': '1'}) is None


def test_wait_for_queues_skipped_events():
    session = GatewaySession(FakeClient())
    first = GatewayEvent('A', {}, None, 1)
    second = GatewayEvent('B', {}, None, 2)
    third = GatewayEvent('A', {}, None, 3)
    session._queue.extend([first, second, third])
    session._ws = object()   # pretend connected so _next_event does not connect

    async def run():
        hit = await session.wait_for('A', lambda e: e.sequence == 3, timeout=1)
        return hit, list(session._queue)

    hit, queued = asyncio.run(run())
    assert hit is third
    assert queued == [first, second]
