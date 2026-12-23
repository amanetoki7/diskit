"""
State shared by one channel export: the request, the guild's channels and
roles, the members looked up so far, date formatting and the asset
downloader.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from .models import ExportMember, ExportRole, ExportUser
from .request import DIRECT_MESSAGES_GUILD_ID, ExportChannel, ExportRequest

if TYPE_CHECKING:
    from ..client.client import Client


# ---- dates ------------------------------------------------------------------------

_MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
           'September', 'October', 'November', 'December']
_DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


def _locale_style(locale: str | None) -> dict:
    """
    Date conventions for a locale: enough of .NET's ``g`` / ``f`` / ``t``
    / ``d`` / ``D`` to read naturally in the usual languages.
    """
    lang = (locale or 'en-US').replace('_', '-')
    base = lang.split('-')[0].lower()
    region = lang.split('-')[1].upper() if '-' in lang else ''
    if base == 'ja':
        return {'short_date': '{y}/{m:02d}/{d:02d}', 'long_date': '{y}年{m}月{d}日', 'h24': True}
    if base == 'zh':
        return {'short_date': '{y}/{m}/{d}', 'long_date': '{y}年{m}月{d}日', 'h24': True}
    if base == 'ko':
        return {'short_date': '{y}. {m}. {d}.', 'long_date': '{y}년 {m}월 {d}일', 'h24': False}
    if base == 'de' or base == 'ru' or base == 'pl' or base == 'cs' or base == 'fi' or base == 'nb' or base == 'tr':
        return {'short_date': '{d:02d}.{m:02d}.{y}', 'long_date': '{d}. {month} {y}', 'h24': True}
    if base in ('fr', 'es', 'it', 'pt', 'nl', 'sv', 'da', 'id', 'vi', 'uk', 'hu', 'ro', 'el'):
        return {'short_date': '{d:02d}/{m:02d}/{y}', 'long_date': '{d} {month} {y}', 'h24': True}
    if base == 'en' and region and region != 'US':
        return {'short_date': '{d:02d}/{m:02d}/{y}', 'long_date': '{d} {month} {y}', 'h24': True}
    return {'short_date': '{m}/{d}/{y}', 'long_date': '{month} {d}, {y}', 'h24': False}


def format_date(instant: datetime, fmt: str = 'g', locale: str | None = None) -> str:
    """
    .NET-style standard formats: ``g`` short date + short time (the default
    everywhere), ``f`` long date + short time, ``F`` full, ``t`` short time,
    ``T`` long time, ``d`` short date, ``D`` long date, ``o`` ISO 8601,
    ``R`` relative ("3 days ago", for ``<t:...:R>`` timestamps).
    """
    style = _locale_style(locale)
    y, m, d = instant.year, instant.month, instant.day
    short_date = style['short_date'].format(y=y, m=m, d=d)
    long_date = style['long_date'].format(y=y, m=m, d=d, month=_MONTHS[m - 1])
    if style['h24']:
        short_time = f'{instant.hour:02d}:{instant.minute:02d}'
        long_time = f'{instant.hour:02d}:{instant.minute:02d}:{instant.second:02d}'
    else:
        hour12 = instant.hour % 12 or 12
        suffix = 'AM' if instant.hour < 12 else 'PM'
        short_time = f'{hour12}:{instant.minute:02d} {suffix}'
        long_time = f'{hour12}:{instant.minute:02d}:{instant.second:02d} {suffix}'
    if fmt == 'g':
        return f'{short_date} {short_time}'
    if fmt == 'f':
        return f'{_DAYS[instant.weekday()]}, {long_date} {short_time}'
    if fmt == 'F':
        return f'{_DAYS[instant.weekday()]}, {long_date} {long_time}'
    if fmt == 't':
        return short_time
    if fmt == 'T':
        return long_time
    if fmt == 'd':
        return short_date
    if fmt == 'D':
        return f'{_DAYS[instant.weekday()]}, {long_date}'
    if fmt == 'o':
        return instant.isoformat()
    if fmt == 'R':
        return relative_time(instant)
    return f'{short_date} {short_time}'


def relative_time(instant: datetime, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    delta = now - instant.astimezone(timezone.utc)
    future = delta < timedelta(0)
    seconds = abs(delta.total_seconds())
    units = [('year', 31536000), ('month', 2592000), ('day', 86400), ('hour', 3600), ('minute', 60)]
    for name, size in units:
        if seconds >= size:
            count = int(seconds // size)
            text = f'{count} {name}{"s" if count != 1 else ""}'
            break
    else:
        text = 'a few seconds'
    return f'in {text}' if future else f'{text} ago'


# ---- assets --------------------------------------------------------------------------

_CDN_HOSTS = ('cdn.discordapp.com', 'media.discordapp.net')


def normalize_asset_url(url: str) -> str:
    """Drops the signature parameters Discord adds to CDN links (``ex``, ``is``, ``hm``)."""
    parts = urlsplit(url)
    if parts.netloc.lower() not in _CDN_HOSTS:
        return url
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ('ex', 'is', 'hm')]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ''))


def asset_file_name(url: str) -> str:
    """
    ``<original name, 42 chars at most>-<16 hex of sha256(url)><ext>``, the
    scheme DCE uses so re-exports find their previous downloads.
    """
    digest = hashlib.sha256(normalize_asset_url(url).encode('utf-8')).hexdigest()[:16]
    path = urlsplit(url).path
    name = os.path.basename(path)
    if not name:
        return digest
    stem, ext = os.path.splitext(name)
    if len(ext) > 41:
        stem, ext = name, ''
    from .request import escape_file_name
    return escape_file_name(f'{stem[:42]}-{digest}{ext}')


class AssetDownloader:
    def __init__(self, client: Client, working_dir: str, reuse: bool) -> None:
        self._client = client
        self.working_dir = working_dir
        self.reuse = reuse
        self._paths_by_url: dict[str, str] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def download(self, url: str) -> str:
        file_name = asset_file_name(url)
        file_path = os.path.join(self.working_dir, file_name)
        lock = self._locks.setdefault(file_path, asyncio.Lock())
        async with lock:
            cached = self._paths_by_url.get(url)
            if cached is not None:
                return cached
            if self.reuse and os.path.exists(file_path):
                self._paths_by_url[url] = file_path
                return file_path
            os.makedirs(self.working_dir, exist_ok=True)
            data = await self._client.download(url)
            with open(file_path, 'wb') as f:
                f.write(data)
            self._paths_by_url[url] = file_path
            return file_path


def encode_file_path_for_html(path: str) -> str:
    return '/'.join(quote(segment, safe="!$&'()*+,;=@-._~") for segment in path.replace(os.sep, '/').split('/'))


# ---- the context ----------------------------------------------------------------------

class ExportContext:
    """
    Everything a writer needs besides the messages: who the mentioned
    users are, what the channels and roles are called, how to format a
    date and where an asset ended up on disk.
    """

    def __init__(self, client: Client, request: ExportRequest) -> None:
        self.client = client
        self.request = request
        self._members: dict[str, ExportMember | None] = {}
        self._channels: dict[str, ExportChannel | None] = {}
        self._roles: dict[str, ExportRole] = {}
        self._assets = AssetDownloader(client, request.assets_dir, request.reuse_assets)

    # -- dates --

    def normalize_date(self, instant: datetime) -> datetime:
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=timezone.utc)
        return instant.astimezone(timezone.utc) if self.request.utc else instant.astimezone()

    def format_date(self, instant: datetime, fmt: str = 'g') -> str:
        return format_date(self.normalize_date(instant), fmt, self.request.locale)

    # -- lookups --

    async def populate_channels_and_roles(self) -> None:
        from .exporter import get_guild_channels
        if self.request.guild.id == DIRECT_MESSAGES_GUILD_ID:
            return
        try:
            for channel in await get_guild_channels(self.client, self.request.guild.id):
                self._channels[channel.id] = channel
        except Exception:
            pass
        try:
            data, _ = await self.client.get(f'/guilds/{self.request.guild.id}/roles', raise_exception=False)
            if isinstance(data, list):
                for role in data:
                    parsed = ExportRole.from_data(role)
                    self._roles[parsed.id] = parsed
        except Exception:
            pass

    async def populate_channel(self, channel_id: str) -> None:
        channel_id = str(channel_id)
        if channel_id in self._channels:
            return
        from .exporter import try_get_channel
        self._channels[channel_id] = await try_get_channel(self.client, channel_id)

    async def populate_member(self, user: ExportUser | str) -> None:
        user_id = user.id if isinstance(user, ExportUser) else str(user)
        if user_id in self._members:
            return
        fallback = user if isinstance(user, ExportUser) else None
        member = None
        if self.request.guild.id != DIRECT_MESSAGES_GUILD_ID:
            data, response = await self.client.get(
                f'/guilds/{self.request.guild.id}/members/{user_id}', raise_exception=False)
            if response.status_code < 400 and isinstance(data, dict) and isinstance(data.get('user'), dict):
                member = ExportMember.from_data(data, self.request.guild.id)
        if member is None:
            if fallback is None:
                data, response = await self.client.get(f'/users/{user_id}', raise_exception=False)
                if response.status_code < 400 and isinstance(data, dict) and data.get('id'):
                    fallback = ExportUser.from_data(data)
            if fallback is not None:
                member = ExportMember.fallback(fallback)
        self._members[user_id] = member

    def try_get_member(self, user_id: str) -> ExportMember | None:
        return self._members.get(str(user_id))

    def try_get_channel(self, channel_id: str) -> ExportChannel | None:
        return self._channels.get(str(channel_id))

    def try_get_role(self, role_id: str) -> ExportRole | None:
        return self._roles.get(str(role_id))

    def user_roles(self, user_id: str) -> list[ExportRole]:
        member = self.try_get_member(user_id)
        if member is None:
            return []
        roles = [self._roles[r] for r in member.role_ids if r in self._roles]
        return sorted(roles, key=lambda r: r.position, reverse=True)

    def user_color(self, user_id: str) -> tuple[int, int, int] | None:
        for role in self.user_roles(user_id):
            if role.color_rgb:
                return role.color_rgb
        return None

    def user_color_hex(self, user_id: str) -> str | None:
        for role in self.user_roles(user_id):
            if role.color_hex:
                return role.color_hex
        return None

    def display_name(self, user: ExportUser) -> str:
        if user.is_bot:
            return user.display_name
        member = self.try_get_member(user.id)
        return (member.display_name if member and member.display_name else None) or user.display_name

    def avatar_url(self, user: ExportUser) -> str:
        member = self.try_get_member(user.id)
        return (member.avatar_url if member and member.avatar_url else None) or user.avatar_url

    # -- assets --

    async def resolve_asset_url(self, url: str) -> str:
        if not self.request.download_assets or not url:
            return url
        try:
            file_path = await self._assets.download(url)
        except Exception:
            return url
        relative = os.path.relpath(file_path, self.request.output_dir_path)
        optimal = file_path if relative.startswith('..' + os.sep) or relative.startswith('../') else relative
        if self.request.format.is_html:
            return encode_file_path_for_html(optimal)
        return optimal
