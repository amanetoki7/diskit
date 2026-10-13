"""
Discord's protobuf user settings, without a protobuf dependency.

The web client stopped saving settings as JSON. Status and custom status
now go through ``PATCH /users/@me/settings-proto/1`` as a base64
``PreloadedUserSettings`` message, and come back through the gateway as
``USER_SETTINGS_PROTO_UPDATE`` and in READY's ``user_settings_proto``.

Measured on 2026-10-14 (eighteen PATCHes while changing the custom status,
its emoji, the online state and the state's timer): the client sends *only*
field 11 (``StatusSettings``) and always the whole section, so the server
replaces that section outright. Clearing the custom status is sending the
section without field 2; an online state with no timer is one without
field 4::

    PreloadedUserSettings
      11  StatusSettings
          1  Status            { 1: string  status }      online/idle/dnd/invisible
          2  CustomStatus      { 1: string  text,
                                 2: fixed64 emoji_id,     custom emoji only
                                 3: string  emoji_name,   "❤️", or the custom name
                                 4: fixed64 expires_at_ms,
                                 5: fixed64 created_at_ms }
          3  ShowCurrentGame   { 1: bool    value }
          4  fixed64           status_expires_at_ms      the state's timer
                                                         (15 m / 1 h / 8 h / 24 h / 3 d)
          5  { 1: varint ms }  status_updated_at_ms      moves when the state
                                                         itself changes, not
                                                         when its timer or the
                                                         custom status does

Only the wire format is implemented here (varint, fixed64 and
length-delimited fields), which is all this message needs. Unknown fields
are kept as raw bytes and written back in field order, so a round trip
reproduces the browser's bytes exactly; the tests check that against the
captured payloads.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from typing import Any, NamedTuple

from .utils import emoji_to_dict

#: Field of ``PreloadedUserSettings`` that holds ``StatusSettings``.
STATUS_FIELD = 11

WIRE_VARINT = 0
WIRE_FIXED64 = 1
WIRE_BYTES = 2
WIRE_FIXED32 = 5


# ---- wire codec ------------------------------------------------------------

def encode_varint(value: int) -> bytes:
    if value < 0:
        value &= (1 << 64) - 1
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def decode_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(buf):
            raise ValueError('truncated varint')
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def encode_field(field: int, wire_type: int, value: Any) -> bytes:
    """
    One field: an int for varint/fixed types, bytes for length-delimited.
    """
    tag = encode_varint((field << 3) | wire_type)
    if wire_type == WIRE_VARINT:
        return tag + encode_varint(int(value))
    if wire_type == WIRE_FIXED64:
        return tag + int(value).to_bytes(8, 'little', signed=False)
    if wire_type == WIRE_FIXED32:
        return tag + int(value).to_bytes(4, 'little', signed=False)
    if wire_type == WIRE_BYTES:
        payload = value.encode('utf-8') if isinstance(value, str) else bytes(value)
        return tag + encode_varint(len(payload)) + payload
    raise ValueError(f'unsupported wire type {wire_type}')


def encode_fields(fields: list[tuple[int, int, Any]]) -> bytes:
    """Encodes ``(field, wire_type, value)`` tuples in ascending field order."""
    return b''.join(encode_field(f, w, v) for f, w, v in sorted(fields, key=lambda t: t[0]))


def decode_fields(buf: bytes) -> list[tuple[int, int, Any]]:
    """
    Splits a message into ``(field, wire_type, value)`` tuples; values are
    ints for varint/fixed types and raw bytes for length-delimited ones.
    """
    out: list[tuple[int, int, Any]] = []
    pos = 0
    while pos < len(buf):
        tag, pos = decode_varint(buf, pos)
        field, wire_type = tag >> 3, tag & 7
        if wire_type == WIRE_VARINT:
            value, pos = decode_varint(buf, pos)
        elif wire_type == WIRE_FIXED64:
            value = int.from_bytes(buf[pos:pos + 8], 'little')
            pos += 8
        elif wire_type == WIRE_FIXED32:
            value = int.from_bytes(buf[pos:pos + 4], 'little')
            pos += 4
        elif wire_type == WIRE_BYTES:
            length, pos = decode_varint(buf, pos)
            value = buf[pos:pos + length]
            pos += length
        else:
            raise ValueError(f'unsupported wire type {wire_type} at {pos}')
        out.append((field, wire_type, value))
    return out


def _first(fields: list[tuple[int, int, Any]], number: int) -> Any:
    for field, _, value in fields:
        if field == number:
            return value
    return None


def _ms_to_datetime(ms: int | None) -> datetime | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def _datetime_to_ms(when: datetime | None) -> int | None:
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return round(when.timestamp() * 1000)


# ---- StatusSettings -----------------------------------------------------------

class CustomStatus(NamedTuple):
    """
    The custom status ("status message") as stored in the settings.

    Attributes
    ----------
    text : :class:`str` | None
    emoji_id : :class:`str` | None
        Set for a custom (guild) emoji.
    emoji_name : :class:`str` | None
        The unicode emoji, or the custom emoji's name.
    expires_at : :class:`datetime` | None
        When Discord clears it, or None for "don't clear".
    created_at : :class:`datetime` | None
        When it was set.
    """
    text: str | None = None
    emoji_id: str | None = None
    emoji_name: str | None = None
    expires_at: datetime | None = None
    created_at: datetime | None = None

    @property
    def emoji(self) -> str | None:
        """``name:id`` for a custom emoji, the unicode emoji otherwise."""
        if self.emoji_id:
            return f'{self.emoji_name}:{self.emoji_id}'
        return self.emoji_name or None

    @classmethod
    def build(cls, text: str | None, emoji: str | None = None,
              expires_at: datetime | None = None,
              created_at: datetime | None = None) -> CustomStatus:
        """
        Builds one from the user-facing arguments (`emoji` as unicode,
        ``:shortcode:``, ``name:id`` or ``<:name:id>``), stamping
        `created_at` with now.
        """
        emoji_id = emoji_name = None
        if emoji:
            parsed = emoji_to_dict(emoji)
            emoji_name = parsed.get('name')
            emoji_id = parsed.get('id')
        return cls(text or None, emoji_id, emoji_name, expires_at,
                   created_at or datetime.now(timezone.utc))

    def to_bytes(self) -> bytes:
        fields: list[tuple[int, int, Any]] = []
        if self.text:
            fields.append((1, WIRE_BYTES, self.text))
        if self.emoji_id:
            fields.append((2, WIRE_FIXED64, int(self.emoji_id)))
        if self.emoji_name:
            fields.append((3, WIRE_BYTES, self.emoji_name))
        if self.expires_at is not None:
            fields.append((4, WIRE_FIXED64, _datetime_to_ms(self.expires_at)))
        if self.created_at is not None:
            fields.append((5, WIRE_FIXED64, _datetime_to_ms(self.created_at)))
        return encode_fields(fields)

    @classmethod
    def from_bytes(cls, data: bytes) -> CustomStatus:
        fields = decode_fields(data)
        text = _first(fields, 1)
        name = _first(fields, 3)
        emoji_id = _first(fields, 2)
        return cls(
            text.decode('utf-8') if text is not None else None,
            str(emoji_id) if emoji_id else None,
            name.decode('utf-8') if name is not None else None,
            _ms_to_datetime(_first(fields, 4)),
            _ms_to_datetime(_first(fields, 5)),
        )

    def to_activity(self) -> dict:
        """The gateway presence activity (op 3) for this custom status."""
        return custom_status_activity(self.text, self.emoji, self.expires_at)


def custom_status_activity(text: str | None, emoji: str | None = None,
                           expires_at: datetime | None = None) -> dict:
    """
    The ``Custom Status`` activity object the web client puts in op 3,
    byte for byte what it sent on 2026-10-14: ``timestamps.end`` only when
    an expiry is set, ``emoji`` null or ``{id, name, animated}``.
    """
    activity: dict[str, Any] = {'name': 'Custom Status', 'type': 4}
    if text:
        activity['state'] = text
    if expires_at is not None:
        activity['timestamps'] = {'end': _datetime_to_ms(expires_at)}
    if emoji:
        parsed = emoji_to_dict(emoji)
        activity['emoji'] = {'id': parsed.get('id'), 'name': parsed.get('name'),
                             'animated': bool(parsed.get('animated', False))}
    else:
        activity['emoji'] = None
    activity['metadata'] = {}
    return activity


class StatusSettings:
    """
    Field 11 of ``PreloadedUserSettings``: online state, custom status and
    the "display current activity" switch.

    Attributes
    ----------
    status : :class:`str` | None
        ``online``, ``idle``, ``dnd`` or ``invisible``.
    custom_status : :class:`CustomStatus` | None
    show_current_game : :class:`bool` | None
    status_expires_at : :class:`datetime` | None
        When the online state reverts to online (the picker's 15 min / 1 h /
        8 h / 24 h / 3 days), None for "until I change it". Never set with
        ``online``.
    status_updated_at : :class:`datetime` | None
        When the online state was last changed. The web client stamps it on
        a state change only, not when the timer or the custom status moves.
    extra : list[tuple[int, int, Any]]
        Fields this library does not model, kept raw and written back so
        nothing is lost on a round trip.
    """

    def __init__(self, status: str | None = None, custom_status: CustomStatus | None = None,
                 show_current_game: bool | None = None,
                 status_expires_at: datetime | None = None,
                 status_updated_at: datetime | None = None,
                 extra: list[tuple[int, int, Any]] | None = None) -> None:
        self.status = status
        self.custom_status = custom_status
        self.show_current_game = show_current_game
        self.status_expires_at = status_expires_at
        self.status_updated_at = status_updated_at
        self.extra = list(extra or [])

    @classmethod
    def from_bytes(cls, data: bytes) -> StatusSettings:
        status = custom = show = expires = updated = None
        extra = []
        for field, wire_type, value in decode_fields(data):
            if field == 1 and wire_type == WIRE_BYTES:
                inner = _first(decode_fields(value), 1)
                status = inner.decode('utf-8') if inner is not None else None
            elif field == 2 and wire_type == WIRE_BYTES:
                custom = CustomStatus.from_bytes(value)
            elif field == 3 and wire_type == WIRE_BYTES:
                inner = _first(decode_fields(value), 1)
                show = bool(inner) if inner is not None else None
            elif field == 4 and wire_type == WIRE_FIXED64:
                expires = _ms_to_datetime(value)
            elif field == 5 and wire_type == WIRE_BYTES:
                updated = _ms_to_datetime(_first(decode_fields(value), 1))
            else:
                extra.append((field, wire_type, value))
        return cls(status, custom, show, expires, updated, extra)

    @classmethod
    def from_preloaded(cls, proto: bytes | str) -> StatusSettings:
        """
        Reads the status section out of a whole ``PreloadedUserSettings``
        (raw bytes, or the base64 string Discord sends).
        """
        if isinstance(proto, str):
            proto = base64.b64decode(proto)
        section = _first([f for f in decode_fields(proto) if f[1] == WIRE_BYTES], STATUS_FIELD)
        return cls.from_bytes(section) if section is not None else cls()

    def to_bytes(self) -> bytes:
        fields: list[tuple[int, int, Any]] = list(self.extra)
        if self.status is not None:
            fields.append((1, WIRE_BYTES, encode_field(1, WIRE_BYTES, self.status)))
        if self.custom_status is not None:
            fields.append((2, WIRE_BYTES, self.custom_status.to_bytes()))
        if self.show_current_game is not None:
            fields.append((3, WIRE_BYTES, encode_field(1, WIRE_VARINT, int(self.show_current_game))))
        if self.status_expires_at is not None:
            fields.append((4, WIRE_FIXED64, _datetime_to_ms(self.status_expires_at)))
        if self.status_updated_at is not None:
            fields.append((5, WIRE_BYTES,
                           encode_field(1, WIRE_VARINT, _datetime_to_ms(self.status_updated_at))))
        return encode_fields(fields)

    def to_patch(self) -> bytes:
        """A ``PreloadedUserSettings`` holding only this section - the PATCH body."""
        return encode_field(STATUS_FIELD, WIRE_BYTES, self.to_bytes())

    def to_patch_base64(self) -> str:
        return base64.b64encode(self.to_patch()).decode('ascii')

    def replace(self, **changes) -> StatusSettings:
        """A copy with the given attributes changed."""
        new = StatusSettings(self.status, self.custom_status, self.show_current_game,
                             self.status_expires_at, self.status_updated_at, self.extra)
        for key, value in changes.items():
            if not hasattr(new, key):
                raise AttributeError(key)
            setattr(new, key, value)
        return new

    def activities(self) -> list[dict]:
        """
        The op 3 ``activities`` list matching these settings: the custom
        status, except while invisible (the web client sends none then).
        """
        if self.status == 'invisible' or not self.custom_status:
            return []
        return [self.custom_status.to_activity()]

    def __repr__(self) -> str:
        return (f'<StatusSettings status="{self.status}" custom_status={self.custom_status!r} '
                f'show_current_game={self.show_current_game} '
                f'status_expires_at={self.status_expires_at!r}>')

    def __eq__(self, other) -> bool:
        return isinstance(other, StatusSettings) and self.to_bytes() == other.to_bytes()
