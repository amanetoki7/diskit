"""
What to export and where: formats, date / id boundaries, output path
templates and partition limits.

Modelled on DiscordChatExporter's ``ExportRequest`` so that the same
command lines produce the same file names and the same ``%G/%T/%C``
template tokens.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from ..constants import CDN_BASE, DISCORD_EPOCH, ChannelType
from ..utils import avatar_url, snowflake_time

#: ``/users/@me/guilds`` has no entry for DMs; DCE wraps them in a pseudo
#: guild with id 0 so every channel has a guild, and so does diskit.
DIRECT_MESSAGES_GUILD_ID = '0'

_KIND_NAMES = {
    0: 'GuildTextChat', 1: 'DirectTextChat', 2: 'GuildVoiceChat', 3: 'DirectGroupTextChat',
    4: 'GuildCategory', 5: 'GuildNews', 10: 'GuildNewsThread', 11: 'GuildPublicThread',
    12: 'GuildPrivateThread', 13: 'GuildStageVoice', 14: 'GuildDirectory', 15: 'GuildForum',
    16: 'GuildMedia',
}


class ExportFormat(str, Enum):
    PLAIN_TEXT = 'PlainText'
    HTML_DARK = 'HtmlDark'
    HTML_LIGHT = 'HtmlLight'
    CSV = 'Csv'
    JSON = 'Json'

    @property
    def extension(self) -> str:
        return {
            ExportFormat.PLAIN_TEXT: 'txt', ExportFormat.HTML_DARK: 'html',
            ExportFormat.HTML_LIGHT: 'html', ExportFormat.CSV: 'csv', ExportFormat.JSON: 'json',
        }[self]

    @property
    def display_name(self) -> str:
        return {
            ExportFormat.PLAIN_TEXT: 'TXT', ExportFormat.HTML_DARK: 'HTML (Dark)',
            ExportFormat.HTML_LIGHT: 'HTML (Light)', ExportFormat.CSV: 'CSV', ExportFormat.JSON: 'JSON',
        }[self]

    @property
    def is_html(self) -> bool:
        return self in (ExportFormat.HTML_DARK, ExportFormat.HTML_LIGHT)

    @classmethod
    def parse(cls, value: str) -> ExportFormat:
        """``HtmlDark`` / ``html`` / ``txt`` / ``json`` ..., any case."""
        key = re.sub(r'[\s_\-]', '', value).lower()
        aliases = {
            'plaintext': cls.PLAIN_TEXT, 'txt': cls.PLAIN_TEXT, 'text': cls.PLAIN_TEXT,
            'htmldark': cls.HTML_DARK, 'html': cls.HTML_DARK, 'dark': cls.HTML_DARK,
            'htmllight': cls.HTML_LIGHT, 'light': cls.HTML_LIGHT,
            'csv': cls.CSV, 'json': cls.JSON,
        }
        try:
            return aliases[key]
        except KeyError:
            raise ValueError(
                f'Unknown export format {value!r}; use PlainText, HtmlDark, HtmlLight, Csv or Json.'
            ) from None


# ---- snowflakes and dates ----------------------------------------------------

_DATE_FORMATS = (
    '%Y-%m-%d', '%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M:%S.%f',
    '%Y/%m/%d', '%Y/%m/%d %H:%M', '%Y/%m/%d %H:%M:%S',
    '%d-%b-%Y', '%d-%b-%Y %H:%M', '%d-%b-%Y %H:%M:%S', '%d-%b-%Y %H:%M:%S.%f',
    '%d-%b-%Y %I:%M %p', '%d-%b-%Y %I:%M:%S %p',
    '%m/%d/%Y', '%m/%d/%Y %H:%M', '%m/%d/%Y %I:%M %p',
    '%d %b %Y', '%b %d %Y', '%B %d, %Y',
)


def parse_datetime(value: str) -> datetime:
    """
    A date in any of the common spellings; naive values are local time, as
    in DCE (``2019-09-17 23:34`` means 23:34 on the machine's clock).
    """
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        parsed = None
        for fmt in _DATE_FORMATS:
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            raise ValueError(f'Cannot read date {value!r}.') from None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def snowflake_from_datetime(when: datetime) -> int:
    if when.tzinfo is None:
        when = when.astimezone()
    return max(0, (int(when.timestamp() * 1000) - DISCORD_EPOCH)) << 22


def parse_snowflake(value: str | int | None) -> int | None:
    """
    A message id as digits, or a date (see :func:`parse_datetime`) turned
    into the snowflake minted at that instant. None stays None.
    """
    if value is None:
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    return snowflake_from_datetime(parse_datetime(text))


def snowflake_to_datetime(snowflake: int | str) -> datetime:
    return snowflake_time(snowflake)


# ---- partition limits --------------------------------------------------------

class PartitionLimit:
    """
    ``-p 100`` (messages per file) or ``-p 10mb`` (bytes per file).
    """

    def __init__(self, messages: int | None = None, size: int | None = None) -> None:
        self.messages = messages
        self.size = size

    def is_reached(self, messages_written: int, bytes_written: int) -> bool:
        if self.messages is not None and messages_written >= self.messages:
            return True
        if self.size is not None and bytes_written >= self.size:
            return True
        return False

    @classmethod
    def parse(cls, value: str | None) -> PartitionLimit | None:
        if value is None or not str(value).strip():
            return None
        text = str(value).strip()
        match = re.match(r'^\s*(\d+[\.,]?\d*)\s*([kmg])?b\s*$', text, re.I)
        if match:
            number = float(match.group(1).replace(',', '.'))
            magnitude = {'k': 1_000, 'm': 1_000_000, 'g': 1_000_000_000, None: 1}[
                match.group(2).lower() if match.group(2) else None]
            return cls(size=int(number * magnitude))
        if text.isdigit():
            return cls(messages=int(text))
        raise ValueError(f"Invalid partition limit '{value}'.")

    def __repr__(self) -> str:
        return f'<PartitionLimit messages={self.messages} size={self.size}>'


# ---- the export-side guild / channel models ------------------------------------

@dataclass
class ExportGuild:
    id: str
    name: str
    icon_url: str

    @property
    def is_direct(self) -> bool:
        return self.id == DIRECT_MESSAGES_GUILD_ID

    @classmethod
    def from_data(cls, data: dict) -> ExportGuild:
        guild_id = str(data['id'])
        icon = data.get('icon')
        if icon:
            ext = 'gif' if str(icon).startswith('a_') else 'png'
            icon_url = f'{CDN_BASE}/icons/{guild_id}/{icon}.{ext}?size=512'
        else:
            icon_url = f'{CDN_BASE}/embed/avatars/0.png'
        return cls(guild_id, data.get('name') or guild_id, icon_url)


DIRECT_MESSAGES_GUILD = ExportGuild(DIRECT_MESSAGES_GUILD_ID, 'Direct Messages',
                                    f'{CDN_BASE}/embed/avatars/0.png')


@dataclass
class ExportChannel:
    id: str
    kind: int
    guild_id: str
    parent: ExportChannel | None
    name: str
    position: int | None
    icon_url: str | None
    topic: str | None
    is_archived: bool
    last_message_id: int | None
    data: dict = field(default_factory=dict, repr=False)

    @property
    def is_direct(self) -> bool:
        return self.kind in (ChannelType.DM, ChannelType.GROUP_DM)

    @property
    def is_guild(self) -> bool:
        return not self.is_direct

    @property
    def is_category(self) -> bool:
        return self.kind == ChannelType.GUILD_CATEGORY

    @property
    def is_voice(self) -> bool:
        return self.kind in (ChannelType.GUILD_VOICE, ChannelType.GUILD_STAGE_VOICE)

    @property
    def is_thread(self) -> bool:
        return self.kind in (ChannelType.ANNOUNCEMENT_THREAD, ChannelType.PUBLIC_THREAD,
                             ChannelType.PRIVATE_THREAD)

    @property
    def is_forum(self) -> bool:
        return self.kind in (ChannelType.GUILD_FORUM, ChannelType.GUILD_MEDIA)

    @property
    def is_empty(self) -> bool:
        return self.last_message_id is None

    @property
    def kind_name(self) -> str:
        """DCE's channel type name (``GuildTextChat``, ``DirectTextChat``...)."""
        return _KIND_NAMES.get(self.kind, str(self.kind))

    def parents(self) -> list[ExportChannel]:
        out = []
        current = self.parent
        while current is not None:
            out.append(current)
            current = current.parent
        return out

    @property
    def hierarchical_name(self) -> str:
        return ' / '.join([c.name for c in reversed(self.parents())] + [self.name])

    def may_have_messages_after(self, message_id: int) -> bool:
        return not self.is_empty and message_id < self.last_message_id

    def may_have_messages_before(self, message_id: int) -> bool:
        return not self.is_empty and message_id > int(self.id)

    @classmethod
    def from_data(cls, data: dict, parent: ExportChannel | None = None,
                  position_hint: int | None = None) -> ExportChannel:
        channel_id = str(data['id'])
        kind = int(data.get('type', 0))
        guild_id = str(data['guild_id']) if data.get('guild_id') else DIRECT_MESSAGES_GUILD_ID
        name = data.get('name') or None
        if not name:
            recipients = data.get('recipients') or []
            if recipients:
                ordered = sorted((r for r in recipients if isinstance(r, dict)), key=lambda r: int(r.get('id', 0)))
                name = ', '.join((r.get('global_name') or r.get('username') or '?') for r in ordered)
            else:
                name = channel_id
        position = position_hint if position_hint is not None else data.get('position')
        icon = data.get('icon')
        icon_url = f'{CDN_BASE}/channel-icons/{channel_id}/{icon}.png?size=512' if icon else None
        topic = data.get('topic')
        archived = bool((data.get('thread_metadata') or {}).get('archived', False))
        last = data.get('last_message_id')
        return cls(channel_id, kind, guild_id, parent, name, position, icon_url, topic, archived,
                   int(last) if last else None, data)

    def __hash__(self) -> int:
        return hash(self.id)

    def __eq__(self, other) -> bool:
        return isinstance(other, ExportChannel) and self.id == other.id


# ---- output paths ----------------------------------------------------------------

_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def escape_file_name(name: str) -> str:
    """Replaces the characters no file system accepts with ``_``."""
    return _INVALID_FILENAME_CHARS.sub('_', name).strip().rstrip('.') or '_'


def default_output_file_name(guild: ExportGuild, channel: ExportChannel, fmt: ExportFormat,
                             after: int | None = None, before: int | None = None) -> str:
    """
    ``Guild - Category - channel [id] (after 2019-09-17).html``, like DCE.
    """
    parts = [guild.name]
    if channel.parent is not None:
        parts.append(channel.parent.name)
    parts.append(f'{channel.name} [{channel.id}]')
    name = ' - '.join(parts)
    if after is not None or before is not None:
        if after is not None and before is not None:
            name += f' ({_day(after)} to {_day(before)})'
        elif after is not None:
            name += f' (after {_day(after)})'
        else:
            name += f' (before {_day(before)})'
    return escape_file_name(f'{name}.{fmt.extension}')


def _day(snowflake: int) -> str:
    return snowflake_to_datetime(snowflake).astimezone().strftime('%Y-%m-%d')


def format_path(path: str, guild: ExportGuild, channel: ExportChannel,
                after: int | None = None, before: int | None = None) -> str:
    """
    Expands the template tokens: ``%g`` guild id, ``%G`` guild name, ``%t`` /
    ``%T`` parent id / name, ``%c`` / ``%C`` channel id / name, ``%p`` /
    ``%P`` channel / parent position, ``%a`` / ``%b`` after / before dates,
    ``%d`` today, ``%%`` a literal percent.
    """
    def replace(match: re.Match) -> str:
        token = match.group(0)
        value = {
            '%g': guild.id,
            '%G': guild.name,
            '%t': channel.parent.id if channel.parent else '',
            '%T': channel.parent.name if channel.parent else '',
            '%c': channel.id,
            '%C': channel.name,
            '%p': str(channel.position if channel.position is not None else 0),
            '%P': str(channel.parent.position if channel.parent and channel.parent.position is not None else 0),
            '%a': _day(after) if after is not None else '',
            '%b': _day(before) if before is not None else '',
            '%d': datetime.now().strftime('%Y-%m-%d'),
            '%%': '%',
        }.get(token)
        if value is None:
            return token
        return escape_file_name(value) if token != '%%' else value
    return re.sub(r'%.', replace, path)


def output_base_file_path(guild: ExportGuild, channel: ExportChannel, output_path: str,
                          fmt: ExportFormat, after: int | None = None,
                          before: int | None = None) -> str:
    """
    The file an export lands in. A directory (existing, slash-terminated or
    extension-less) gets the default file name appended; anything else is
    taken as the file itself.
    """
    actual = format_path(output_path, guild, channel, after, before)
    # The extension heuristic looks at the template, not the expanded path: a
    # guild name with a period in it must not turn a directory into a file.
    treat_as_dir = (
        os.path.isdir(actual)
        or output_path.endswith(('/', '\\'))
        or not os.path.splitext(output_path)[1]
    )
    if treat_as_dir:
        return os.path.join(actual, default_output_file_name(guild, channel, fmt, after, before))
    return actual


def partition_file_path(base_file_path: str, partition_index: int) -> str:
    if partition_index <= 0:
        return base_file_path
    directory, file_name = os.path.split(base_file_path)
    stem, ext = os.path.splitext(file_name)
    return os.path.join(directory, f'{stem} [part {partition_index + 1}]{ext}')


# ---- the request -------------------------------------------------------------------

@dataclass
class ExportRequest:
    guild: ExportGuild
    channel: ExportChannel
    output_path: str
    format: ExportFormat = ExportFormat.HTML_DARK
    after: int | None = None
    before: int | None = None
    partition_limit: PartitionLimit | None = None
    message_filter: Any = None
    reverse: bool = False
    format_markdown: bool = True
    download_assets: bool = False
    reuse_assets: bool = False
    assets_dir_path: str | None = None
    locale: str | None = None
    utc: bool = False

    def __post_init__(self) -> None:
        self.output_file_path = output_base_file_path(
            self.guild, self.channel, self.output_path, self.format, self.after, self.before)
        self.output_dir_path = os.path.dirname(os.path.abspath(self.output_file_path))
        if self.assets_dir_path:
            self.assets_dir = format_path(self.assets_dir_path, self.guild, self.channel,
                                          self.after, self.before)
        else:
            self.assets_dir = self.output_file_path + '_Files' + os.sep
