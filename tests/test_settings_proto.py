"""
The status section of the protobuf settings, checked byte for byte against
the PATCH bodies the web client sent on 2026-10-14 while the custom status
was set with an expiry, set without one, cleared, given an emoji, and while
the online state was switched with and without a timer.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx

from diskit import Client, CustomStatus, StatusSettings
from diskit.gateway import SettingsUpdateEvent, _parse_event
from diskit.settings_proto import (
    custom_status_activity,
    decode_fields,
    encode_field,
    encode_fields,
    encode_varint,
)

# "nemu", expires +24 h, created 2026-10-13T18:11:18Z
WITH_EXPIRY = 'WjEKCAoGb25saW5lEhgKBG5lbXUh746cO6EBAAAp7zJ2NqEBAAAaAggBKgcI+pmMq5M0'
# "nemu", no expiry
NO_EXPIRY = 'WigKCAoGb25saW5lEg8KBG5lbXUpcIZ2NqEBAAAaAggBKgcI+pmMq5M0'
# cleared: status section without a custom status
CLEARED = 'WhcKCAoGb25saW5lGgIIASoHCPqZjKuTNA=='
# online, custom status with the ❤️ emoji (field 3 of CustomStatus)
WITH_EMOJI = 'WlkKCAoGb25saW5lEkAKJOOBmeOBjeOBj+OCk+OBruOBp+OBguOBneOCk+OBp+OBv+OCixoG4p2k77iPIbhNxzuhAQAAKbnxoDahAQAAGgIIASoHCKLNgrWTNA=='
# dnd, "until I change it" (no field 4)
DND_NO_TIMER = 'Wk4KBQoDZG5kEjgKJOOBmeOBjeOBj+OCk+OBruOBp+OBguOBneOCk+OBp+OBv+OCiyG+PMA7oQEAACm+4Jk2oQEAABoCCAEqBwiWiYG1kzQ='
# idle for 15 minutes (field 4 = field 5 + 900 000 ms)
IDLE_15M = 'WlgKBgoEaWRsZRI4CiTjgZnjgY3jgY/jgpPjga7jgafjgYLjgZ3jgpPjgafjgb/jgoshvjzAO6EBAAApvuCZNqEBAAAaAggBIVz0rTahAQAAKgcIvPGAtZM0'
# invisible for 8 hours
INVISIBLE_8H = 'Wl0KCwoJaW52aXNpYmxlEjgKJOOBmeOBjeOBj+OCk+OBruOBp+OBguOBneOCk+OBp+OBv+OCiyG+PMA7oQEAACm+4Jk2oQEAABoCCAEh/w1YOKEBAAAqBwiep4K1kzQ='

TEXT = 'すきくんのであそんでみる'


def ms(value):
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc)


def test_varint_roundtrip():
    for n in (0, 1, 127, 128, 300, 1791897046266, 2 ** 63):
        buf = encode_varint(n)
        assert decode_fields(encode_field(1, 0, n)) == [(1, 0, n)]
        assert buf[-1] < 0x80


def test_decode_captured_patch_with_expiry():
    s = StatusSettings.from_preloaded(WITH_EXPIRY)
    assert s.status == 'online'
    assert s.custom_status == CustomStatus('nemu', None, None, ms(1792001478383), ms(1791915078383))
    assert s.custom_status.emoji is None
    assert s.show_current_game is True
    assert s.status_expires_at is None
    assert s.status_updated_at == ms(1791897046266)
    assert s.extra == []


def test_reencode_reproduces_browser_bytes():
    for captured in (WITH_EXPIRY, NO_EXPIRY, CLEARED, WITH_EMOJI, DND_NO_TIMER, IDLE_15M, INVISIBLE_8H):
        s = StatusSettings.from_preloaded(captured)
        assert s.to_patch_base64() == captured, captured


def test_building_from_cleared_state_matches_captures():
    base = StatusSettings.from_preloaded(CLEARED)
    assert base.custom_status is None

    no_expiry = base.replace(custom_status=CustomStatus.build('nemu', created_at=ms(1791915099760)))
    assert no_expiry.to_patch_base64() == NO_EXPIRY

    with_expiry = base.replace(custom_status=CustomStatus.build(
        'nemu', expires_at=ms(1792001478383), created_at=ms(1791915078383)))
    assert with_expiry.to_patch_base64() == WITH_EXPIRY

    assert with_expiry.replace(custom_status=None).to_patch_base64() == CLEARED
    assert base == with_expiry.replace(custom_status=None)


def test_emoji_from_shortcode_matches_browser_bytes():
    s = StatusSettings.from_preloaded(WITH_EMOJI)
    assert s.custom_status.text == TEXT
    assert s.custom_status.emoji_name == '❤️' and s.custom_status.emoji_id is None
    assert s.custom_status.emoji == '❤️'
    built = StatusSettings(
        'online',
        CustomStatus.build(TEXT, ':heart:', expires_at=ms(1792004279736), created_at=ms(1791917879737)),
        True, status_updated_at=ms(1791917860514))
    assert built.to_patch_base64() == WITH_EMOJI


def test_state_timer_fields_match_browser_bytes():
    idle = StatusSettings.from_preloaded(IDLE_15M)
    assert idle.status == 'idle'
    assert idle.status_updated_at == ms(1791917832380)
    assert idle.status_expires_at - idle.status_updated_at == timedelta(minutes=15)
    assert idle.extra == []

    dnd = StatusSettings.from_preloaded(DND_NO_TIMER)
    assert dnd.status == 'dnd' and dnd.status_expires_at is None
    # switching dnd(no timer) -> idle for 15 min is exactly the captured payload
    assert dnd.replace(status='idle', status_expires_at=ms(1791918732380),
                       status_updated_at=ms(1791917832380)).to_patch_base64() == IDLE_15M

    invisible = StatusSettings.from_preloaded(INVISIBLE_8H)
    assert invisible.status == 'invisible'
    assert invisible.status_expires_at - invisible.status_updated_at == timedelta(hours=8, milliseconds=1633)
    assert invisible.activities() == []          # web sends no activity while invisible
    assert len(idle.activities()) == 1


def test_custom_emoji_fields_roundtrip():
    custom = CustomStatus.build('party', '<a:tada:1555531163529904168>', created_at=ms(1))
    assert custom.emoji_id == '1555531163529904168' and custom.emoji_name == 'tada'
    assert custom.emoji == 'tada:1555531163529904168'
    assert CustomStatus.from_bytes(custom.to_bytes()) == custom
    shortcode = CustomStatus.build('love', ':heart:', created_at=ms(1))
    assert shortcode.emoji_id is None and shortcode.emoji_name == '❤️'
    assert CustomStatus.from_bytes(shortcode.to_bytes()) == shortcode
    unicode = CustomStatus.build(None, '🔥', created_at=ms(1))
    assert unicode.text is None and unicode.emoji == '🔥'
    assert CustomStatus.from_bytes(unicode.to_bytes()) == unicode
    assert decode_fields(unicode.to_bytes())[0] == (3, 2, '🔥'.encode())


def test_status_section_is_found_inside_full_message():
    section = StatusSettings.from_preloaded(WITH_EXPIRY).to_bytes()
    full = encode_fields([
        (1, 2, encode_field(1, 0, 21)),           # versions
        (11, 2, section),
        (13, 2, encode_field(1, 2, b'\x08\x01')), # appearance
        (25, 0, 7),
    ])
    s = StatusSettings.from_preloaded(full)
    assert s.custom_status.text == 'nemu'
    assert StatusSettings.from_preloaded(__import__('base64').b64encode(full).decode()).status == 'online'
    assert StatusSettings.from_preloaded(b'').custom_status is None


def test_activity_matches_browser_op3():
    end = ms(1792001478383)
    assert custom_status_activity('nemu', None, end) == {
        'name': 'Custom Status', 'type': 4, 'state': 'nemu',
        'timestamps': {'end': 1792001478383}, 'emoji': None, 'metadata': {}}
    assert custom_status_activity('nemu') == {
        'name': 'Custom Status', 'type': 4, 'state': 'nemu', 'emoji': None, 'metadata': {}}
    # captured 2026-10-14: {"id":null,"name":"❤️","animated":false}
    assert custom_status_activity(TEXT, ':heart:', ms(1792004279736)) == {
        'name': 'Custom Status', 'type': 4, 'state': TEXT,
        'timestamps': {'end': 1792004279736},
        'emoji': {'id': None, 'name': '❤️', 'animated': False}, 'metadata': {}}
    assert custom_status_activity('x', '<a:tada:1>')['emoji'] == {'id': '1', 'name': 'tada', 'animated': True}
    assert StatusSettings.from_preloaded(CLEARED).activities() == []


def test_gateway_settings_update_event():
    ev = _parse_event(object(), 'USER_SETTINGS_PROTO_UPDATE',
                      {'settings': {'type': 1, 'proto': NO_EXPIRY}, 'partial': False})
    assert isinstance(ev, SettingsUpdateEvent)
    assert ev.type == 1 and ev.partial is False
    assert ev.status.custom_status.text == 'nemu'
    other = _parse_event(object(), 'USER_SETTINGS_PROTO_UPDATE', {'settings': {'type': 2, 'proto': 'AA=='}})
    assert other.status is None and other.proto == b'\x00'


class FakeGateway:
    connected = True

    def __init__(self):
        self.calls = []

    async def update_presence(self, status, activities):
        self.calls.append((status, activities))


def make(handler_state):
    seen = []

    def handler(request):
        if request.method == 'GET':
            return httpx.Response(200, json={'settings': handler_state['stored']})
        seen.append(json.loads(request.content))
        handler_state['stored'] = seen[-1]['settings']
        return httpx.Response(200, json={'settings': seen[-1]['settings']})

    client = Client('ja', token='t', transport=httpx.MockTransport(handler))
    gateway = FakeGateway()
    client._gateway = gateway
    return client, gateway, seen


def test_client_sets_and_clears_custom_status_like_the_browser():
    state = {'stored': CLEARED}
    client, gateway, seen = make(state)

    async def go():
        before = datetime.now(timezone.utc)
        saved = await client.set_custom_status('nemu')
        assert saved.custom_status.text == 'nemu' and saved.status == 'online'
        assert saved.custom_status.created_at >= before - timedelta(seconds=1)
        sent = StatusSettings.from_preloaded(seen[-1]['settings'])
        assert sent.custom_status.text == 'nemu'
        assert sent.custom_status.expires_at is None
        assert sent.show_current_game is True
        assert sent.status_updated_at == ms(1791897046266)     # untouched by a custom status change
        assert gateway.calls[-1][0] == 'online'
        assert gateway.calls[-1][1][0]['state'] == 'nemu'

        await client.set_custom_status(None)
        assert seen[-1]['settings'] == CLEARED
        assert gateway.calls[-1] == ('online', [])

    asyncio.run(go())
    assert all(list(body) == ['settings'] for body in seen)


def test_client_set_status_handles_timer_and_stamps_change_time():
    state = {'stored': WITH_EMOJI}
    client, gateway, seen = make(state)

    async def go():
        start = datetime.now(timezone.utc)
        until = start + timedelta(hours=8)
        saved = await client.set_status('dnd', expires_at=until)
        sent = StatusSettings.from_preloaded(seen[-1]['settings'])
        assert sent.status == 'dnd'
        assert abs(sent.status_expires_at - until) < timedelta(seconds=1)
        assert sent.status_updated_at >= start - timedelta(seconds=1)
        assert sent.custom_status.text == TEXT                    # custom status kept
        assert gateway.calls[-1][0] == 'dnd' and gateway.calls[-1][1][0]['state'] == TEXT
        stamped = sent.status_updated_at

        # same state, different timer: the change time stays
        await client.set_status('dnd', expires_at=until + timedelta(hours=1))
        sent = StatusSettings.from_preloaded(seen[-1]['settings'])
        assert sent.status_updated_at == stamped

        # invisible broadcasts no activity
        await client.set_status('invisible')
        sent = StatusSettings.from_preloaded(seen[-1]['settings'])
        assert sent.status == 'invisible' and sent.status_expires_at is None
        assert gateway.calls[-1] == ('invisible', [])

        # online never carries a timer, even if asked
        await client.set_status('online', expires_at=until)
        sent = StatusSettings.from_preloaded(seen[-1]['settings'])
        assert sent.status == 'online' and sent.status_expires_at is None
        assert gateway.calls[-1][0] == 'online' and gateway.calls[-1][1][0]['emoji']['name'] == '❤️'

    asyncio.run(go())
