"""
Fetching what to export and writing it out: guilds, channels, threads,
message history (chronological or reversed, bounded by ``after`` /
``before``), partitioning, parallel channel exports and the summary.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import AsyncIterator, Awaitable, Callable, Literal

from ..client.client import Client
from ..errors import DiscordException
from ..utils import encode_emoji
from .context import ExportContext
from .filters import MessageFilter
from .models import ExportEmoji, ExportMessage, ExportUser
from .request import (
    DIRECT_MESSAGES_GUILD,
    DIRECT_MESSAGES_GUILD_ID,
    ExportChannel,
    ExportFormat,
    ExportGuild,
    ExportRequest,
    PartitionLimit,
    partition_file_path,
    snowflake_to_datetime,
)
from .writers import (
    CsvMessageWriter,
    HtmlMessageWriter,
    JsonMessageWriter,
    MessageWriter,
    PlainTextMessageWriter,
)

Log = Callable[[str], None]
Progress = Callable[[float], None]
ThreadMode = Literal['none', 'active', 'all']


class ChannelEmpty(Exception):
    """Raised when a channel has nothing to export (an empty file is still written)."""


# ---- fetching -------------------------------------------------------------------------

async def get_guild(client: Client, guild_id: str) -> ExportGuild:
    if str(guild_id) == DIRECT_MESSAGES_GUILD_ID:
        return DIRECT_MESSAGES_GUILD
    data, _ = await client.get(f'/guilds/{guild_id}')
    return ExportGuild.from_data(data)


async def get_user_guilds(client: Client) -> list[ExportGuild]:
    """The DM pseudo-guild first, then every guild the account is in."""
    guilds = [DIRECT_MESSAGES_GUILD]
    after = '0'
    while True:
        data, _ = await client.get('/users/@me/guilds', params={'limit': 100, 'after': after})
        if not data:
            break
        for item in data:
            guilds.append(ExportGuild.from_data(item))
            after = str(item['id'])
        if len(data) < 100:
            break
    return guilds


async def get_guild_channels(client: Client, guild_id: str) -> list[ExportChannel]:
    """
    A guild's channels with their category as ``parent`` and positions
    normalised to a running index (Discord's are relative), or the DMs for
    the pseudo-guild.
    """
    if str(guild_id) == DIRECT_MESSAGES_GUILD_ID:
        data, _ = await client.get('/users/@me/channels')
        return [ExportChannel.from_data(c) for c in data]
    data, _ = await client.get(f'/guilds/{guild_id}/channels')
    ordered = sorted(data, key=lambda c: (int(c.get('position') or 0), int(c['id'])))
    parents: dict[str, ExportChannel] = {}
    index = 1
    for item in ordered:
        if int(item.get('type', 0)) == 4:
            parents[str(item['id'])] = ExportChannel.from_data(item, None, index)
            index += 1
    channels = []
    for position, item in enumerate(ordered):
        parent = parents.get(str(item['parent_id'])) if item.get('parent_id') else None
        channels.append(ExportChannel.from_data(item, parent, position))
    return channels


async def try_get_channel(client: Client, channel_id: str) -> ExportChannel | None:
    data, response = await client.get(f'/channels/{channel_id}', raise_exception=False)
    if response.status_code >= 400 or not isinstance(data, dict):
        return None
    parent = None
    if data.get('parent_id'):
        parent = await try_get_channel(client, str(data['parent_id']))
    return ExportChannel.from_data(data, parent)


async def get_channel(client: Client, channel_id: str) -> ExportChannel:
    data, _ = await client.get(f'/channels/{channel_id}')
    parent = None
    if data.get('parent_id'):
        parent = await try_get_channel(client, str(data['parent_id']))
    return ExportChannel.from_data(data, parent)


async def resolve_channels(client: Client, channel_ids: list[str], log: Log | None = None) -> list[ExportChannel]:
    """Channel ids, with category ids expanded to the channels inside them."""
    channels: list[ExportChannel] = []
    by_guild: dict[str, list[ExportChannel]] = {}
    for channel_id in channel_ids:
        channel = await get_channel(client, str(channel_id))
        if channel.is_category:
            guild_channels = by_guild.get(channel.guild_id)
            if guild_channels is None:
                guild_channels = by_guild[channel.guild_id] = await get_guild_channels(client, channel.guild_id)
            channels.extend(c for c in guild_channels if c.parent is not None and c.parent.id == channel.id)
        else:
            channels.append(channel)
    return channels


async def fetch_threads(client: Client, channels: list[ExportChannel], include_archived: bool = False,
                        before: int | None = None, after: int | None = None,
                        on_thread: Callable[[ExportChannel], None] | None = None) -> list[ExportChannel]:
    """
    The threads of the given channels through the search endpoint (the
    one a user account can use), newest activity first.
    """
    candidates = [c for c in channels
                  if not c.is_category and not c.is_voice and not c.is_empty
                  and (before is None or c.may_have_messages_before(before))]
    seen: set[str] = set()
    threads: list[ExportChannel] = []
    for channel in candidates:
        for archived in ((False, True) if include_archived else (False,)):
            offset = 0
            while True:
                page = await client.search_threads(channel.id, archived=archived, offset=offset)
                if page is None:
                    break
                stop = False
                items = page.get('threads') or []
                for item in items:
                    thread = ExportChannel.from_data(item, channel)
                    if after is not None and not thread.may_have_messages_after(after):
                        stop = True
                        break
                    if thread.id not in seen:
                        seen.add(thread.id)
                        threads.append(thread)
                        if on_thread:
                            on_thread(thread)
                    offset += 1
                if stop or not page.get('has_more') or not items:
                    break
    return threads


async def iter_reaction_users(client: Client, channel_id: str, message_id: str,
                              emoji: ExportEmoji) -> AsyncIterator[ExportUser]:
    name = f'{emoji.name}:{emoji.id}' if emoji.id else emoji.name
    after = '0'
    while True:
        data, response = await client.get(
            f'/channels/{channel_id}/messages/{message_id}/reactions/{encode_emoji(name)}',
            params={'limit': 100, 'after': after}, raise_exception=False)
        if response.status_code >= 400 or not isinstance(data, list) or not data:
            return
        for item in data:
            user = ExportUser.from_data(item)
            yield user
            after = user.id


async def try_get_message(client: Client, channel_id: str, message_id: str) -> ExportMessage | None:
    data, response = await client.get(f'/channels/{channel_id}/messages',
                                      params={'around': message_id, 'limit': 1}, raise_exception=False)
    if response.status_code >= 400 or not isinstance(data, list):
        return None
    for item in data:
        if str(item.get('id')) == str(message_id):
            return ExportMessage.from_data(item)
    return None


async def iter_messages(client: Client, channel_id: str, after: int | None = None,
                        before: int | None = None, reverse: bool = False,
                        progress: Progress | None = None) -> AsyncIterator[ExportMessage]:
    """
    Every message of a channel in chronological order (or reversed with
    `reverse`), bounded by snowflakes. Discord refuses ``after`` and
    ``before`` together, so the far end of the range is pinned first by
    fetching its last (or first) message; that message is also what the
    progress estimate is measured against.
    """
    if not reverse:
        data, response = await client.get(f'/channels/{channel_id}/messages',
                                          params={'limit': 1, **({'before': str(before)} if before else {})},
                                          raise_exception=False)
    else:
        data, response = await client.get(f'/channels/{channel_id}/messages',
                                          params={'limit': 1, 'after': str(after or 0)}, raise_exception=False)
    if response.status_code >= 400 or not isinstance(data, list) or not data:
        return
    omega = ExportMessage.from_data(data[-1] if not reverse else data[0])
    if not reverse and after is not None and omega.timestamp < snowflake_to_datetime(after):
        return
    if reverse and before is not None and omega.timestamp > snowflake_to_datetime(before):
        return

    alpha: ExportMessage | None = None
    boundary = (after or 0) if not reverse else before
    while True:
        params = {'limit': 100}
        if not reverse:
            params['after'] = str(boundary)
        elif boundary is not None:
            params['before'] = str(boundary)
        data, _ = await client.get(f'/channels/{channel_id}/messages', params=params)
        batch = [ExportMessage.from_data(m) for m in data]
        if not reverse:
            batch.reverse()
        if not batch:
            return
        for message in batch:
            if (int(message.id) > int(omega.id)) if not reverse else (int(message.id) < int(omega.id)):
                return
            if alpha is None:
                alpha = message
            if progress is not None:
                fetched = abs((message.timestamp - alpha.timestamp).total_seconds())
                total = abs((omega.timestamp - alpha.timestamp).total_seconds())
                progress(fetched / total if total > 0 else 1.0)
            actual = None
            if message.kind == 21 and message.reference and message.reference.channel_id and message.reference.message_id:
                actual = await try_get_message(client, message.reference.channel_id, message.reference.message_id)
            yield actual or message
        boundary = int(batch[-1].id)


# ---- writing --------------------------------------------------------------------------

def _create_writer(file_path: str, fmt: ExportFormat, context: ExportContext) -> MessageWriter:
    if fmt == ExportFormat.PLAIN_TEXT:
        return PlainTextMessageWriter(file_path, context)
    if fmt == ExportFormat.CSV:
        return CsvMessageWriter(file_path, context)
    if fmt == ExportFormat.JSON:
        return JsonMessageWriter(file_path, context)
    if fmt == ExportFormat.HTML_DARK:
        return HtmlMessageWriter(file_path, context, 'Dark')
    if fmt == ExportFormat.HTML_LIGHT:
        return HtmlMessageWriter(file_path, context, 'Light')
    raise ValueError(f'Unknown export format {fmt!r}.')


class MessageExporter:
    """Writes messages, opening a new partition when the limit is reached."""

    def __init__(self, context: ExportContext) -> None:
        self.context = context
        self._partition = 0
        self._writer: MessageWriter | None = None
        self.messages_exported = 0
        self.files: list[str] = []

    async def _writer_ready(self) -> MessageWriter:
        limit = self.context.request.partition_limit
        if self._writer is not None and limit is not None and limit.is_reached(
                self._writer.messages_written, self._writer.bytes_written):
            await self._close_writer()
            self._partition += 1
        if self._writer is not None:
            return self._writer
        os.makedirs(self.context.request.output_dir_path, exist_ok=True)
        file_path = partition_file_path(self.context.request.output_file_path, self._partition)
        writer = _create_writer(file_path, self.context.request.format, self.context)
        await writer.write_preamble()
        self.files.append(file_path)
        self._writer = writer
        return writer

    async def _close_writer(self) -> None:
        if self._writer is None:
            return
        try:
            await self._writer.write_postamble()
        finally:
            await self._writer.close()
            self._writer = None

    async def export_message(self, message: ExportMessage) -> None:
        writer = await self._writer_ready()
        await writer.write_message(message)
        self.messages_exported += 1

    async def close(self) -> None:
        if self.messages_exported <= 0:
            await self._writer_ready()
        await self._close_writer()


class ChannelExporter:
    def __init__(self, client: Client) -> None:
        self.client = client

    async def export_channel(self, request: ExportRequest, progress: Progress | None = None) -> MessageExporter:
        """
        Exports one channel to the request's file(s).

        Raises
        ------
        ChannelEmpty
            Nothing to export; an empty file was written.
        DiscordException
            Discord refused (no access, unknown channel...).
        """
        if request.channel.is_forum:
            raise DiscordException(
                f"Channel '{request.channel.name}' of guild '{request.guild.name}' is a forum and cannot "
                'be exported directly. Pull its threads (--include-threads) and export them individually.')
        context = ExportContext(self.client, request)
        await context.populate_channels_and_roles()
        exporter = MessageExporter(context)
        try:
            if request.channel.is_empty:
                raise ChannelEmpty(
                    f"Channel '{request.channel.name}' of guild '{request.guild.name}' does not contain any "
                    'messages; an empty file will be created.')
            if ((request.before is not None and not request.channel.may_have_messages_before(request.before))
                    or (request.after is not None and not request.channel.may_have_messages_after(request.after))):
                raise ChannelEmpty(
                    f"Channel '{request.channel.name}' of guild '{request.guild.name}' does not contain any "
                    'messages within the specified period; an empty file will be created.')
            message_filter = request.message_filter or MessageFilter.parse(None)
            async for message in iter_messages(self.client, request.channel.id, request.after,
                                               request.before, request.reverse, progress):
                for user in message.referenced_users():
                    await context.populate_member(user)
                if message_filter(message):
                    await exporter.export_message(message)
        finally:
            await exporter.close()
        return exporter


@dataclass
class ExportOutcome:
    exported: list[tuple[ExportChannel, MessageExporter]] = field(default_factory=list)
    warnings: dict[ExportChannel, str] = field(default_factory=dict)
    errors: dict[ExportChannel, str] = field(default_factory=dict)

    @property
    def succeeded(self) -> int:
        return len(self.exported) + len(self.warnings)


async def export_channels(
    client: Client,
    channels: list[ExportChannel],
    *,
    output: str = '.',
    format: ExportFormat | str = ExportFormat.HTML_DARK,
    after: int | str | None = None,
    before: int | str | None = None,
    partition: PartitionLimit | str | None = None,
    include_threads: ThreadMode = 'none',
    message_filter: MessageFilter | str | None = None,
    parallel: int = 1,
    reverse: bool = False,
    markdown: bool = True,
    media: bool = False,
    reuse_media: bool = False,
    media_dir: str | None = None,
    locale: str | None = None,
    utc: bool = False,
    log: Log | None = None,
) -> ExportOutcome:
    """
    Exports several channels the way DCE's ``export`` family does: unwraps
    threads, validates the output path, runs up to `parallel` exports at
    once and collects warnings and errors per channel.
    """
    from .request import parse_snowflake
    log = log or (lambda text: None)
    fmt = format if isinstance(format, ExportFormat) else ExportFormat.parse(str(format))
    after_id = parse_snowflake(after)
    before_id = parse_snowflake(before)
    limit = partition if isinstance(partition, PartitionLimit) or partition is None else PartitionLimit.parse(partition)
    filt = message_filter if isinstance(message_filter, MessageFilter) else MessageFilter.parse(message_filter)
    if reuse_media and not media:
        raise ValueError('Option --reuse-media cannot be used without --media.')
    if media_dir and not media:
        raise ValueError('Option --media-dir cannot be used without --media.')

    may_export_multiple = len(channels) > 1 or include_threads != 'none'
    output_is_valid = (not may_export_multiple or '%' in output or os.path.isdir(output)
                       or output.endswith(('/', '\\')))
    if not output_is_valid:
        raise ValueError(
            'Attempted to export multiple channels, but the output path is neither a directory nor a template. '
            'If the provided output path is meant to be treated as a directory, make sure it ends with a slash. '
            f"Provided output path: '{output}'.")

    unwrapped = list(channels)
    if include_threads != 'none':
        log('Fetching threads...')
        threads = await fetch_threads(client, channels, include_threads == 'all', before_id, after_id,
                                      on_thread=lambda t: log(f"  Fetched '{t.hierarchical_name}'."))
        unwrapped.extend(threads)
        unwrapped = [c for c in unwrapped if not c.is_forum]
        log(f'Fetched {len(threads)} thread(s).')

    outcome = ExportOutcome()
    exporter = ChannelExporter(client)
    guilds: dict[str, ExportGuild] = {}
    semaphore = asyncio.Semaphore(max(1, int(parallel)))
    log(f'Exporting {len(unwrapped)} channel(s)...')

    async def one(channel: ExportChannel) -> None:
        async with semaphore:
            try:
                guild = guilds.get(channel.guild_id)
                if guild is None:
                    guild = guilds[channel.guild_id] = await get_guild(client, channel.guild_id)
                request = ExportRequest(
                    guild=guild, channel=channel, output_path=output, format=fmt, after=after_id,
                    before=before_id, partition_limit=limit, message_filter=filt, reverse=reverse,
                    format_markdown=markdown, download_assets=media, reuse_assets=reuse_media,
                    assets_dir_path=media_dir, locale=locale, utc=utc)
                result = await exporter.export_channel(request)
                outcome.exported.append((channel, result))
                log(f"  Exported '{channel.hierarchical_name}' ({result.messages_exported} message(s)) -> {request.output_file_path}")
            except ChannelEmpty as e:
                outcome.warnings[channel] = str(e)
            except DiscordException as e:
                outcome.errors[channel] = str(e)
            except (OSError, ValueError) as e:
                outcome.errors[channel] = str(e)

    await asyncio.gather(*(one(c) for c in unwrapped))
    log(f'Successfully exported {len(unwrapped) - len(outcome.errors)} channel(s).')
    return outcome
