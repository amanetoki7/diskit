"""
The ``diskit`` command: status and custom status from the shell.

::

    diskit set status -m "ねむたいなぁ"
    diskit set status -m "ねむたいなぁ" -e ":heart:" -x 4h
    diskit set state online | idle | dnd | invisible | offline | as-offline
    diskit set state dnd -x 8h
    diskit rm  status
    diskit get status        -> {"message": ..., "emoji": ..., "expires_at": ...}
    diskit get state         -> {"state": "online", "expires_at": null}

The token comes from ``DISCORD_TOKEN`` (or ``--token``). ``get`` is read
only. ``set`` and ``rm`` write the protobuf settings the way the web client
does; add ``--hold`` to also stay connected and broadcast the presence until
Ctrl+C, since other people only see a custom status while some session of
the account is showing it (see README).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import signal
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

from . import __version__
from .client.client import Client
from .errors import DiscordException, InvalidToken
from .settings_proto import StatusSettings
from .utils import shortcode_for

#: Every spelling accepted by ``set state`` and what Discord calls it.
STATE_ALIASES: dict[str, str] = {
    'online': 'online',
    'idle': 'idle',
    'dnd': 'dnd',
    'invisible': 'invisible',
    'offline': 'invisible',
    'as-offline': 'invisible',
}

_DURATION = re.compile(r'^\s*(\d+)\s*([mhd])\s*$', re.I)


def parse_expires(value: str | None) -> datetime | None:
    """
    ``30m`` / ``1h`` / ``4h`` / ``24h`` / ``today`` (24 h, as the web client
    does) / ``never`` / an ISO 8601 time. None and ``never`` mean no expiry.
    """
    if value is None:
        return None
    text = value.strip().lower()
    if text in ('', 'none', 'never', 'no'):
        return None
    now = datetime.now(timezone.utc)
    if text == 'today':
        return now + timedelta(hours=24)
    match = _DURATION.match(text)
    if match:
        amount, unit = int(match.group(1)), match.group(2).lower()
        return now + timedelta(**{{'m': 'minutes', 'h': 'hours', 'd': 'days'}[unit]: amount})
    try:
        when = datetime.fromisoformat(value.strip())
    except ValueError:
        raise ValueError(
            f'Cannot read expiry {value!r}: use 30m, 1h, 4h, 24h, today, never or an ISO time.'
        ) from None
    if when.tzinfo is None:
        when = when.astimezone()  # naive = local time
    return when


def _iso(when: datetime | None) -> str | None:
    return when.astimezone(timezone.utc).isoformat(timespec='seconds') if when else None


def status_to_json(settings: StatusSettings) -> dict[str, Any]:
    """The ``get status`` document: message, emoji and expiry."""
    custom = settings.custom_status
    if custom is None:
        return {'message': None, 'emoji': None, 'emoji_shortcode': None,
                'expires_at': None, 'created_at': None}
    shortcode = None
    if custom.emoji_id:
        shortcode = f':{custom.emoji_name}:'
    elif custom.emoji_name:
        name = shortcode_for(custom.emoji_name)
        shortcode = f':{name}:' if name else None
    return {
        'message': custom.text,
        'emoji': custom.emoji,
        'emoji_shortcode': shortcode,
        'expires_at': _iso(custom.expires_at),
        'created_at': _iso(custom.created_at),
    }


def state_to_json(settings: StatusSettings) -> dict[str, Any]:
    """The ``get state`` document: online state and when it reverts to online."""
    return {'state': settings.status or 'online',
            'expires_at': _iso(settings.status_expires_at)}


#: Which session wins when several broadcast different states. Measured
#: 2026-10-14 from the ``all`` row: online beat dnd and idle, idle beat dnd.
STATUS_PRECEDENCE = ('online', 'idle', 'dnd')


def sessions_to_json(sessions: list[dict], own_session_id: str | None = None) -> dict[str, Any]:
    """
    The ``get sessions`` document.

    Discord lists every connected session of the account and, unless the
    receiving session is invisible, one with ``session_id`` ``all``: the
    aggregate everyone else sees. When that row is missing it is computed
    here with the measured precedence. A session that keeps broadcasting an
    old state after a settings change shows up as the reason the change
    "did not take".
    """
    rows = []
    aggregate = None
    for s in sessions:
        info = s.get('client_info') or {}
        custom = next((a.get('state') for a in s.get('activities') or [] if a.get('type') == 4), None)
        row = {'session_id': s.get('session_id'), 'status': s.get('status'),
               'client': info.get('client'), 'os': info.get('os'),
               'custom_status': custom, 'activities': len(s.get('activities') or [])}
        if s.get('session_id') == 'all':
            aggregate = {'status': row['status'], 'custom_status': custom}
        elif s.get('session_id') != own_session_id:
            rows.append(row)
    if aggregate is None:
        visible = [r for r in rows if r['status'] in STATUS_PRECEDENCE]
        if visible:
            top = min(visible, key=lambda r: STATUS_PRECEDENCE.index(r['status']))
            custom = next((r['custom_status'] for r in visible if r['custom_status']), None)
            aggregate = {'status': top['status'], 'custom_status': custom}
        else:
            aggregate = {'status': 'offline', 'custom_status': None}
    return {'visible_to_others': aggregate, 'sessions': rows}


async def get_sessions(client: Client) -> dict[str, Any]:
    """
    Connects invisibly for a moment and reads the session list from READY
    (there is no REST endpoint for it; ``/auth/sessions`` lists logins, not
    live connections).
    """
    session = await client.connect_gateway(presence={'status': 'invisible', 'since': 0,
                                                      'activities': [], 'afk': False})
    try:
        data = session.ready._data.get('sessions') or []
        try:
            # Say invisible again explicitly (the IDENTIFY presence is not
            # always what the session list shows) and read the list Discord
            # answers with; it is the complete one, READY's predates us.
            await session.update_presence('invisible', [])
            event = await session.wait_for('SESSIONS_REPLACE', timeout=3)
            data = event.data
        except asyncio.TimeoutError:
            pass
        return sessions_to_json(data, session.session_id)
    finally:
        await session.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='diskit',
        description='Drive your Discord account from the shell (token from DISCORD_TOKEN).')
    parser.add_argument('--version', action='version', version=f'diskit {__version__}')
    parser.add_argument('--token', dest='global_token',
                        help='account token (default: the DISCORD_TOKEN environment variable)')
    parser.add_argument('--locale', dest='client_locale', default='en-US',
                        help='x-discord-locale to send (default: en-US)')
    parser.add_argument('--timezone', default='UTC', help='x-discord-timezone to send (default: UTC)')
    commands = parser.add_subparsers(
        dest='command', required=True,
        metavar='{set,get,rm,guilds,channels,dm,export,exportguild,exportdm,exportall,guide}')

    # DiscordChatExporter-compatible commands take the token after the
    # command too (`diskit export -t TOKEN -c ID`), so they share this parent.
    token_parent = argparse.ArgumentParser(add_help=False)
    token_parent.add_argument('-t', '--token', dest='token', default=None,
                              help='account token (default: the DISCORD_TOKEN environment variable)')
    from .export.cli import add_commands
    add_commands(commands, token_parent)

    set_parser = commands.add_parser('set', help='change the status or the custom status')
    set_targets = set_parser.add_subparsers(dest='target', required=True, metavar='{status,state}')
    set_status = set_targets.add_parser('status', help='set the custom status (message / emoji)')
    set_status.add_argument('-m', '--message', help='the status message (up to 128 characters)')
    set_status.add_argument('-e', '--emoji', help='emoji: ":heart:", "❤️" or "name:id" for a custom one')
    set_status.add_argument('-x', '--expires', help='clear after: 30m, 1h, 4h, 24h, today, never (default) or an ISO time')
    set_status.add_argument('--hold', action='store_true',
                            help='stay connected and keep showing it until Ctrl+C')
    set_state = set_targets.add_parser('state', help='set the online state')
    set_state.add_argument('state', choices=list(STATE_ALIASES), metavar='STATE',
                           help='online, idle, dnd, invisible (offline / as-offline are aliases)')
    set_state.add_argument('-x', '--expires',
                           help='revert to online after: 15m, 1h, 8h, 24h, 3d, never (default) or an ISO time')
    set_state.add_argument('--hold', action='store_true',
                           help='stay connected and keep showing it until Ctrl+C')

    get_parser = commands.add_parser('get', help='print the status or the custom status as JSON')
    get_targets = get_parser.add_subparsers(dest='target', required=True, metavar='{status,state}')
    get_targets.add_parser('status', help='message, emoji and expiry')
    get_targets.add_parser('state', help='online state')
    get_targets.add_parser('sessions',
                           help='every connected session of the account and what it broadcasts')

    rm_parser = commands.add_parser('rm', help='clear the custom status')
    rm_targets = rm_parser.add_subparsers(dest='target', required=True, metavar='{status}')
    rm_targets.add_parser('status', help='clear the custom status message')
    return parser


async def run(args: argparse.Namespace, client: Client | None = None) -> int:
    """Executes a parsed command; returns the exit code. Output is JSON on stdout."""
    own_client = client is None
    token = getattr(args, 'token', None) or getattr(args, 'global_token', None)
    if client is None:
        client = Client(getattr(args, 'client_locale', 'en-US'), token, timezone=args.timezone)
    try:
        from .export.cli import EXPORT_COMMANDS, run_command as run_export_command
        if args.command in EXPORT_COMMANDS:
            return await run_export_command(args, client)

        if args.command == 'get':
            if args.target == 'sessions':
                _emit(await get_sessions(client))
                return 0
            settings = await client.get_status_settings()
            _emit(status_to_json(settings) if args.target == 'status' else state_to_json(settings))
            return 0

        hold = getattr(args, 'hold', False)
        session = None
        if hold:
            # Connect first so the save also broadcasts the presence (op 3).
            session = await client.connect_gateway()

        if args.command == 'rm':
            settings = await client.set_custom_status(None)
            _emit(status_to_json(settings))
        elif args.target == 'status':
            if args.message is None and args.emoji is None:
                raise ValueError('set status needs -m/--message and/or -e/--emoji.')
            settings = await client.set_custom_status(
                args.message, args.emoji, expires_at=parse_expires(args.expires))
            _emit(status_to_json(settings))
        else:
            settings = await client.set_status(
                STATE_ALIASES[args.state], expires_at=parse_expires(args.expires))
            _emit(state_to_json(settings))

        if session is not None:
            print('diskit: holding the presence; press Ctrl+C to stop.', file=sys.stderr)
            try:
                async for _ in session:
                    pass
            except asyncio.CancelledError:
                print('diskit: Ctrl+C received, closing the connection...', file=sys.stderr)
                raise
            finally:
                await session.close()
                print('diskit: connection closed. The setting stays saved on Discord; '
                      'what others see now comes from your other clients.', file=sys.stderr)
        return 0
    finally:
        if own_client:
            await client.close()


async def run_interruptible(args: argparse.Namespace, client: Client | None = None) -> int:
    """
    :func:`run`, with Ctrl+C turned into an in-loop cancellation.

    Left to Python, Ctrl+C raises KeyboardInterrupt out of ``asyncio.run``,
    the loop is closed, and only then do the ``finally`` blocks try to close
    the WebSocket and the HTTP pool - which is the wall of "Event loop is
    closed" / "Task was destroyed but it is pending" tracebacks. Catching
    SIGINT and cancelling the task instead lets every close run while the
    loop is still alive.
    """
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    interrupted = False

    def on_sigint(signum, frame):
        nonlocal interrupted
        interrupted = True
        loop.call_soon_threadsafe(task.cancel)

    try:
        previous = signal.signal(signal.SIGINT, on_sigint)
    except ValueError:
        # Not the main thread: signals cannot be hooked, fall back to the
        # default KeyboardInterrupt behaviour.
        previous = None
    try:
        return await run(args, client)
    except asyncio.CancelledError:
        if interrupted:
            return 130
        raise
    finally:
        if previous is not None:
            signal.signal(signal.SIGINT, previous)


def _emit(document: dict[str, Any]) -> None:
    print(json.dumps(document, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Windows consoles default to a legacy code page that cannot print
        # emoji; the JSON is UTF-8 either way.
        try:
            stream.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run_interruptible(args))
    except KeyboardInterrupt:
        return 130
    except InvalidToken as e:
        print(f'diskit: {e}', file=sys.stderr)
        return 2
    except (DiscordException, ValueError) as e:
        print(f'diskit: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
