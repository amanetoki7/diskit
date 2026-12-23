"""
The DiscordChatExporter-compatible commands of the ``diskit`` CLI:
``guilds``, ``channels``, ``dm``, ``export``, ``exportguild``,
``exportdm``, ``exportall`` and ``guide``, with the same option names.
"""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING

from .exporter import (
    export_channels,
    fetch_threads,
    get_guild_channels,
    get_user_guilds,
    resolve_channels,
)
from .request import DIRECT_MESSAGES_GUILD_ID, ExportFormat

if TYPE_CHECKING:
    from ..client.client import Client

EXPORT_COMMANDS = ('guilds', 'channels', 'dm', 'export', 'exportguild', 'exportdm', 'exportall', 'guide')


def parse_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'y', 'on'):
        return True
    if text in ('0', 'false', 'no', 'n', 'off'):
        return False
    raise argparse.ArgumentTypeError(f'expected true or false, got {value!r}')


def _bool_option(parser: argparse.ArgumentParser, *names: str, default: bool, help: str) -> None:
    """``--flag`` means true; ``--flag false`` / ``--flag true`` are accepted too (CliFx style)."""
    parser.add_argument(*names, nargs='?', const=True, default=default, type=parse_bool,
                        metavar='true|false', help=f'{help} (default: {str(default).lower()})')


def _thread_mode(value: str) -> str:
    text = (value or '').strip().lower()
    if text in ('', 'true', 'active'):
        return 'active'
    if text in ('false', 'none'):
        return 'none'
    if text == 'all':
        return 'all'
    raise argparse.ArgumentTypeError(f'expected none, active or all, got {value!r}')


def add_commands(commands: argparse._SubParsersAction, token_parent: argparse.ArgumentParser) -> None:
    export_parent = argparse.ArgumentParser(add_help=False)
    export_parent.add_argument('-o', '--output', default='.',
                               help='output file or directory path; directories end with a slash; '
                                    'supports %%g %%G %%t %%T %%c %%C %%p %%P %%a %%b %%d template tokens')
    export_parent.add_argument('-f', '--format', default='HtmlDark', type=ExportFormat.parse,
                               help='PlainText, HtmlDark, HtmlLight, Csv or Json (default: HtmlDark)')
    export_parent.add_argument('--after', help='only messages sent after this date or message id')
    export_parent.add_argument('--before', help='only messages sent before this date or message id')
    export_parent.add_argument('-p', '--partition',
                               help="split the output every N messages (e.g. '100') or bytes (e.g. '10mb')")
    export_parent.add_argument('--include-threads', nargs='?', const='active', default='none', type=_thread_mode,
                               metavar='none|active|all', help='which threads to include (default: none)')
    export_parent.add_argument('--filter', help='only messages matching this filter (see README)')
    export_parent.add_argument('--parallel', type=int, default=1, help='channels exported at once (default: 1)')
    _bool_option(export_parent, '--reverse', default=False, help='newest messages first')
    _bool_option(export_parent, '--markdown', default=True, help='process markdown, mentions and emoji')
    _bool_option(export_parent, '--media', default=False, help='download avatars, attachments and embedded images')
    _bool_option(export_parent, '--reuse-media', default=False, help='reuse previously downloaded assets')
    export_parent.add_argument('--media-dir', help='download assets to this directory')
    export_parent.add_argument('--dateformat', help=argparse.SUPPRESS)
    export_parent.add_argument('--locale', help='locale for dates (e.g. ja-JP, en-US); default: en-US')
    _bool_option(export_parent, '--utc', default=False, help='normalise timestamps to UTC')

    commands.add_parser('guide', help='explains how to obtain the token, server or channel ID')

    guilds = commands.add_parser('guilds', parents=[token_parent], help='lists the accessible servers')

    channels = commands.add_parser('channels', parents=[token_parent], help='lists the channels in a server')
    channels.add_argument('-g', '--guild', required=True, help='server ID')
    _bool_option(channels, '--include-vc', default=True, help='include voice channels')
    channels.add_argument('--include-threads', nargs='?', const='active', default='none', type=_thread_mode,
                          metavar='none|active|all', help='which threads to list (default: none)')

    commands.add_parser('dm', parents=[token_parent], help='lists all direct message channels')

    export = commands.add_parser('export', parents=[token_parent, export_parent],
                                 help='exports one or multiple channels')
    export.add_argument('-c', '--channel', required=True, action='append', nargs='+', metavar='ID',
                        help='channel ID(s); a category ID exports every channel inside it')

    exportguild = commands.add_parser('exportguild', parents=[token_parent, export_parent],
                                      help='exports all channels within the specified server')
    exportguild.add_argument('-g', '--guild', required=True, help='server ID')
    _bool_option(exportguild, '--include-vc', default=True, help='include voice channels')

    commands.add_parser('exportdm', parents=[token_parent, export_parent],
                        help='exports all direct message channels')

    exportall = commands.add_parser('exportall', parents=[token_parent, export_parent],
                                    help='exports all accessible channels')
    _bool_option(exportall, '--include-dm', default=True, help='include direct message channels')
    _bool_option(exportall, '--include-guilds', default=True, help='include server channels')
    _bool_option(exportall, '--include-vc', default=True, help='include voice channels')


GUIDE = """To get the token for your personal account:
 *  Automating user accounts is against Discord's Terms of Service - USE AT YOUR OWN RISK!
 1. Open Discord in your web browser and log in
 2. Open any server or direct message channel
 3. Press Ctrl+Shift+I (F12) to show the developer tools
 4. Switch to the Network tab
 5. Press Ctrl+R to reload
 6. Switch between a few channels to trigger requests
 7. Pick a request that starts with "messages" (or any under api/v9)
 8. Open the Headers tab on the right
 9. Scroll down to Request Headers
 10. Copy the value of the "authorization" header
 11. Put it in the DISCORD_TOKEN environment variable, or pass it with -t

To get the ID of a server or a channel:
 1. Open Discord
 2. Open Settings
 3. Go to the Advanced section
 4. Enable Developer Mode
 5. Right-click the server or channel and choose Copy Server ID / Copy Channel ID

Then, for example:
  diskit guilds
  diskit channels -g <server id>
  diskit export -c <channel id> -f Json -o exports/

Documentation: https://github.com/amanetoki7/diskit
"""


def _pad(values: list[str]) -> int:
    return max((len(v) for v in values), default=0)


async def run_command(args: argparse.Namespace, client: Client) -> int:
    """Runs one of :data:`EXPORT_COMMANDS`; returns the exit code."""
    command = args.command
    out = sys.stdout

    if command == 'guide':
        out.write(GUIDE)
        return 0

    if command == 'guilds':
        guilds = await get_user_guilds(client)
        guilds.sort(key=lambda g: (g.id != DIRECT_MESSAGES_GUILD_ID, g.name.lower()))
        width = _pad([g.id for g in guilds])
        for guild in guilds:
            out.write(f'{guild.id.ljust(width)} | {guild.name}\n')
        return 0

    if command == 'channels':
        channels = [c for c in await get_guild_channels(client, str(args.guild))
                    if not c.is_category and (args.include_vc or not c.is_voice)]
        channels.sort(key=lambda c: ((c.parent.position if c.parent and c.parent.position is not None else -1), c.name.lower()))
        width = _pad([c.id for c in channels])
        threads = []
        if args.include_threads != 'none':
            threads = await fetch_threads(client, channels, args.include_threads == 'all')
            threads.sort(key=lambda t: t.name.lower())
        for channel in channels:
            out.write(f'{channel.id.ljust(width)} | {channel.hierarchical_name}\n')
            mine = [t for t in threads if t.parent is not None and t.parent.id == channel.id]
            thread_width = _pad([t.id for t in mine])
            for thread in mine:
                state = 'Archived' if thread.is_archived else 'Active'
                out.write(f' * {thread.id.ljust(thread_width)} | Thread / {thread.name} | {state}\n')
        return 0

    if command == 'dm':
        channels = await get_guild_channels(client, DIRECT_MESSAGES_GUILD_ID)
        channels.sort(key=lambda c: (-(c.last_message_id or 0), c.name.lower()))
        width = _pad([c.id for c in channels])
        for channel in channels:
            out.write(f'{channel.id.ljust(width)} | {channel.hierarchical_name}\n')
        return 0

    # ---- the export family ----
    log = lambda text: out.write(text + '\n')  # noqa: E731
    if command == 'export':
        ids = [i for group in args.channel for item in group for i in str(item).split(',') if i.strip()]
        log('Resolving channel(s)...')
        channels = await resolve_channels(client, ids)
    elif command == 'exportguild':
        log('Fetching channels...')
        channels = [c for c in await get_guild_channels(client, str(args.guild))
                    if not c.is_category and (args.include_vc or not c.is_voice)]
        log(f'Fetched {len(channels)} channel(s).')
    elif command == 'exportdm':
        log('Fetching channels...')
        channels = await get_guild_channels(client, DIRECT_MESSAGES_GUILD_ID)
    elif command == 'exportall':
        channels = []
        for guild in await get_user_guilds(client):
            if guild.id == DIRECT_MESSAGES_GUILD_ID and not args.include_dm:
                continue
            if guild.id != DIRECT_MESSAGES_GUILD_ID and not args.include_guilds:
                continue
            log(f"Fetching channels for server '{guild.name}'...")
            fetched = [c for c in await get_guild_channels(client, guild.id)
                       if not c.is_category and (args.include_vc or not c.is_voice)]
            channels.extend(fetched)
            log(f'Fetched {len(fetched)} channel(s).')
    else:
        raise ValueError(command)

    outcome = await export_channels(
        client, channels, output=args.output, format=args.format, after=args.after, before=args.before,
        partition=args.partition, include_threads=args.include_threads, message_filter=args.filter,
        parallel=args.parallel, reverse=args.reverse, markdown=args.markdown, media=args.media,
        reuse_media=args.reuse_media, media_dir=args.media_dir, locale=args.locale, utc=args.utc, log=log)

    if outcome.warnings:
        sys.stderr.write('\nWarnings reported for the following channel(s):\n')
        for channel, message in outcome.warnings.items():
            sys.stderr.write(f'{channel.hierarchical_name}: {message}\n')
    if outcome.errors:
        sys.stderr.write('\nFailed to export the following channel(s):\n')
        for channel, message in outcome.errors.items():
            sys.stderr.write(f'{channel.hierarchical_name}: {message}\n')
    total = len(outcome.exported) + len(outcome.warnings) + len(outcome.errors)
    if total and len(outcome.errors) >= total:
        sys.stderr.write('Export failed.\n')
        return 1
    return 0
