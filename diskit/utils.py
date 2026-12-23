from __future__ import annotations

import base64
import json
import time
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Generic, Iterator, TypeVar
from urllib.parse import quote

from .constants import (
    BROWSER_VERSION,
    CDN_BASE,
    CLIENT_BUILD_NUMBER,
    DISCORD_EPOCH,
    RELEASE_CHANNEL,
    USER_AGENT,
)

if TYPE_CHECKING:
    from .client.client import Client

T = TypeVar('T')


class Result(Generic[T]):
    """
    A page of results with :func:`next` / :func:`previous` to fetch more.

    Behaves like a list: index it, iterate it, ``len()`` it. For message
    history :func:`next` walks *backwards in time* (older messages, like
    scrolling up) and :func:`previous` walks forwards; for search results
    :func:`next` is simply the next page.

    Stop on the page, not on the cursor::

        page = await client.get_messages(channel_id, 100)
        while page:
            for message in page:
                ...
            page = await page.next()

    Attributes
    ----------
    next_cursor : :class:`str` | None
        Id (or offset) the next page starts from.
    previous_cursor : :class:`str` | None
        Id (or offset) the previous page starts from.
    total : :class:`int` | None
        Total number of hits, when the endpoint reports one (search).
    """

    def __init__(
        self,
        results: list[T],
        fetch_next_result: Callable[[], Awaitable[Result[T]]] | None = None,
        next_cursor: str | None = None,
        fetch_previous_result: Callable[[], Awaitable[Result[T]]] | None = None,
        previous_cursor: str | None = None,
        total: int | None = None
    ) -> None:
        self.__results = results
        self.next_cursor = next_cursor
        self.__fetch_next_result = fetch_next_result
        self.previous_cursor = previous_cursor
        self.__fetch_previous_result = fetch_previous_result
        self.total = total

    async def next(self) -> Result[T]:
        """The next page, or an empty result when there is none."""
        if self.__fetch_next_result is None:
            return Result([])
        return await self.__fetch_next_result()

    async def previous(self) -> Result[T]:
        """The previous page, or an empty result when there is none."""
        if self.__fetch_previous_result is None:
            return Result([])
        return await self.__fetch_previous_result()

    @classmethod
    def empty(cls) -> Result[T]:
        return cls([])

    def __iter__(self) -> Iterator[T]:
        yield from self.__results

    def __getitem__(self, index: int) -> T:
        return self.__results[index]

    def __len__(self) -> int:
        return len(self.__results)

    def __bool__(self) -> bool:
        return bool(self.__results)

    def __repr__(self) -> str:
        return self.__results.__repr__()


def as_id(value: Any) -> str:
    """
    The id of `value`, which may be a model object, an int or a str.

    Every client method accepts either an id or the object carrying it, so a
    ``Message`` can be passed where a message id is expected.
    """
    if value is None:
        return None
    inner = getattr(value, 'id', None)
    if inner is not None:
        return str(inner)
    return str(value)


def snowflake_time(snowflake: int | str) -> datetime:
    """
    When a snowflake id was minted, as an aware UTC datetime.

    Every Discord id - user, message, channel, guild - carries its creation
    time in the top 42 bits, so no request is needed to find out.
    """
    ms = (int(snowflake) >> 22) + DISCORD_EPOCH
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def generate_nonce() -> str:
    """
    A snowflake-shaped nonce for a new message, like the web client sends.

    Discord echoes it back in the created message and in the gateway
    MESSAGE_CREATE, so a sender can tell its own message apart from the
    rest. Only the time bits are set; the worker/process/increment bits the
    real client fills are not something the server checks.
    """
    return str((int(time.time() * 1000) - DISCORD_EPOCH) << 22)


def days_since_epoch(when: datetime | None = None) -> int:
    """
    Days since the Discord epoch; the unit of ``read_state.last_viewed``.
    """
    if when is None:
        ms = int(time.time() * 1000)
    else:
        ms = int(when.timestamp() * 1000)
    return (ms - DISCORD_EPOCH) // 86_400_000


def parse_timestamp(value: str | None) -> datetime | None:
    """
    Parses an ISO 8601 timestamp as Discord sends them, or None.

    Discord writes ``2026-10-13T13:09:04.698000+00:00``; the odd
    ``...T20:10:37+00:00`` (no fraction) and a trailing ``Z`` are accepted
    too, since both occur in older objects.
    """
    if not value:
        return None
    if value.endswith('Z'):
        value = value[:-1] + '+00:00'
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def build_super_properties(
    *,
    user_agent: str = USER_AGENT,
    browser_version: str = BROWSER_VERSION,
    build_number: int = CLIENT_BUILD_NUMBER,
    locale: str = 'en-US',
    os_name: str = 'Windows',
    os_version: str = '10',
    browser: str = 'Chrome',
    device_model_name: str = '',
    launch_id: str | None = None,
    referrer: str = '',
    referring_domain: str = '',
    search_engine: str = '',
    installation_id: str | None = None,
    is_fast_connect: bool = False,
    **legacy: Any
) -> dict:
    """
    The ``x-super-properties`` / IDENTIFY ``properties`` object.

    Mirrors what the web client sent on 2026-12-23, key for key. The uuid
    fields identify one browser launch; a client generates them once and
    keeps them for its lifetime, since changing them on every request is
    itself a tell. Older keyword arguments (``launch_signature``,
    ``heartbeat_session_id``, ``app_state``) are accepted and ignored: the
    current client no longer puts them in this blob.
    """
    return {
        'os': os_name,
        'browser': browser,
        'device': '',
        'system_locale': locale,
        'device_model_name': device_model_name,
        'has_client_mods': False,
        'browser_user_agent': user_agent,
        'browser_version': browser_version,
        'os_version': os_version,
        'referrer': referrer,
        'referring_domain': referring_domain,
        'search_engine': search_engine,
        'referrer_current': '',
        'referring_domain_current': '',
        'release_channel': RELEASE_CHANNEL,
        'client_build_number': build_number,
        'client_event_source': None,
        'client_launch_id': launch_id or str(uuid.uuid4()),
        'is_fast_connect': is_fast_connect,
        'installation_id': installation_id or f'{uuid.uuid4().int % 10**19}.{uuid.uuid4()}',
    }


def encode_super_properties(properties: dict) -> str:
    """Base64 of the compact JSON, as the header wants it."""
    raw = json.dumps(properties, separators=(',', ':'), ensure_ascii=False)
    return base64.b64encode(raw.encode('utf-8')).decode('ascii')


def decode_super_properties(header: str) -> dict:
    return json.loads(base64.b64decode(header).decode('utf-8'))


def resolve_shortcode(emoji: str) -> str:
    """
    Turns a Discord shortcode (``':heart:'``) into the unicode emoji, using
    the table the web client ships; anything else is returned untouched.

    Raises
    ------
    ValueError
        For a ``:name:`` Discord does not know.
    """
    text = emoji.strip()
    if len(text) > 2 and text.startswith(':') and text.endswith(':') and text.count(':') == 2:
        from .emoji_data import SHORTCODES
        name = text[1:-1].lower()
        try:
            return SHORTCODES[name]
        except KeyError:
            raise ValueError(
                f'Unknown emoji shortcode {text!r}: use the unicode emoji itself, '
                'or name:id for a custom emoji.') from None
    return text


_SHORTCODE_BY_EMOJI: dict[str, str] | None = None


def shortcode_for(emoji: str) -> str | None:
    """
    Discord's canonical shortcode name for a unicode emoji (``'❤️'`` ->
    ``'heart'``), or None when Discord has no name for it.

    The table lists each emoji's names in Discord's order, canonical first,
    so the first name seen for a given emoji is the one the picker shows.
    """
    global _SHORTCODE_BY_EMOJI
    if _SHORTCODE_BY_EMOJI is None:
        from .emoji_data import SHORTCODES
        reverse: dict[str, str] = {}
        for name, value in SHORTCODES.items():
            reverse.setdefault(value, name)
        _SHORTCODE_BY_EMOJI = reverse
    text = emoji.strip()
    return _SHORTCODE_BY_EMOJI.get(text) or _SHORTCODE_BY_EMOJI.get(text.rstrip('️'))


def encode_emoji(emoji: str) -> str:
    """
    The path segment Discord wants for a reaction emoji.

    Accepts a unicode emoji (``'👍'``), a shortcode (``':thumbsup:'``), a
    custom emoji in message form (``'<:name:123>'`` / ``'<a:name:123>'``)
    or the bare ``'name:123'``. Custom emoji are sent as ``name:id``;
    unicode is percent-encoded.
    """
    emoji = resolve_shortcode(emoji)
    if emoji.startswith('<') and emoji.endswith('>'):
        # <:name:id> or <a:name:id>
        parts = emoji[1:-1].split(':')
        if len(parts) == 3:
            return quote(f'{parts[1]}:{parts[2]}', safe=':')
    if ':' in emoji:
        name, _, emoji_id = emoji.rpartition(':')
        if emoji_id.isdigit() and name:
            return quote(f'{name}:{emoji_id}', safe=':')
    return quote(emoji, safe='')


def emoji_to_dict(emoji: str) -> dict:
    """
    The ``emoji`` object a poll answer or custom status wants.

    Takes the same spellings as :func:`encode_emoji`, shortcodes included.
    """
    emoji = resolve_shortcode(emoji)
    if emoji.startswith('<') and emoji.endswith('>'):
        parts = emoji[1:-1].split(':')
        if len(parts) == 3:
            return {'name': parts[1], 'id': parts[2], 'animated': parts[0] == 'a'}
    if ':' in emoji:
        name, _, emoji_id = emoji.rpartition(':')
        if emoji_id.isdigit() and name:
            return {'name': name, 'id': emoji_id}
    return {'name': emoji, 'id': None}


def cdn_url(path: str, size: int | None = None, fmt: str | None = None,
            animated: bool = False) -> str:
    """
    A CDN URL for `path` (without extension), picking gif for animated assets.
    """
    if fmt is None:
        fmt = 'gif' if animated else 'png'
    url = f'{CDN_BASE}/{path}.{fmt}'
    if size is not None:
        url += f'?size={size}'
    return url


def avatar_url(user_id: str, avatar: str | None, discriminator: str | None = None,
               size: int = 1024, fmt: str | None = None) -> str:
    """
    A user's avatar, or the default one Discord shows when they have none.

    Default avatars are indexed by ``(user_id >> 22) % 6`` for the new
    username system and by ``discriminator % 5`` for legacy accounts.
    """
    if avatar:
        return cdn_url(f'avatars/{user_id}/{avatar}', size, fmt, avatar.startswith('a_'))
    if discriminator and discriminator != '0':
        index = int(discriminator) % 5
    else:
        index = (int(user_id) >> 22) % 6
    return f'{CDN_BASE}/embed/avatars/{index}.png'


def image_url(kind: str, owner_id: str, image_hash: str | None,
              size: int | None = 1024, fmt: str | None = None) -> str | None:
    """CDN URL of a guild icon / banner / splash, None when there is none."""
    if not image_hash:
        return None
    return cdn_url(f'{kind}/{owner_id}/{image_hash}', size, fmt, image_hash.startswith('a_'))


def totp_code(secret: str, timestamp: float | None = None, digits: int = 6,
              interval: int = 30) -> str:
    """
    The current TOTP code for an authenticator `secret` (RFC 6238, SHA-1).

    Implemented here so two-factor login does not drag in a dependency;
    the secret is the base32 string the authenticator app was set up with
    (spaces and case are ignored).
    """
    import hashlib
    import hmac
    import struct
    cleaned = secret.replace(' ', '').replace('-', '').upper()
    cleaned += '=' * (-len(cleaned) % 8)
    key = base64.b32decode(cleaned)
    counter = int((time.time() if timestamp is None else timestamp) // interval)
    digest = hmac.new(key, struct.pack('>Q', counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def guess_content_type(filename: str) -> str:
    import mimetypes
    return mimetypes.guess_type(filename)[0] or 'application/octet-stream'


def find_dict(obj: list | dict, key: str | int, find_one: bool = False) -> list[Any]:
    """Retrieves every value stored under `key` anywhere inside `obj`."""
    results = []
    if isinstance(obj, dict):
        if key in obj:
            results.append(obj.get(key))
            if find_one:
                return results
    if isinstance(obj, (list, dict)):
        for elem in (obj if isinstance(obj, list) else obj.values()):
            r = find_dict(elem, key, find_one)
            results += r
            if r and find_one:
                return results
    return results
