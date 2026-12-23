"""Command-line entry point for ``python -m diskit.agent``."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys

from ..client.client import Client
from ..errors import DiscordException, InvalidToken
from .agent import ResponseAgent
from .config import AgentConfig, build_config


async def run_agent(config: AgentConfig, client: Client | None = None) -> None:
    """Runs the agent until cancelled or the gateway closes."""
    owns_client = client is None
    if client is None:
        client = Client(
            config.locale,
            timezone=config.timezone,
            proxy=config.proxy,
        )
    agent = ResponseAgent(client, config)
    try:
        await agent.run()
    finally:
        await agent.aclose()
        if owns_client:
            await client.close()


async def _run_with_signals(config: AgentConfig) -> int:
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    received: list[int] = []

    def on_signal(signum):
        received.append(signum)
        if task is not None:
            loop.call_soon_threadsafe(task.cancel)

    previous: dict[int, object] = {}
    signals = [signal.SIGINT]
    if hasattr(signal, 'SIGTERM'):
        signals.append(signal.SIGTERM)
    for sig in signals:
        try:
            previous[sig] = signal.signal(sig, lambda num, frame: on_signal(num))
        except (ValueError, OSError):
            pass
    try:
        await run_agent(config)
        return 0
    except asyncio.CancelledError:
        if received:
            return 0 if received[0] == getattr(signal, 'SIGTERM', None) else 130
        raise
    finally:
        for sig, handler in previous.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=os.environ.get('RESPONSE_AGENT_LOG_LEVEL', 'INFO').upper(),
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    )
    try:
        config = build_config(argv)
    except ValueError as exc:
        print(f'diskit-response-agent: {exc}', file=sys.stderr)
        return 2
    try:
        return asyncio.run(_run_with_signals(config))
    except KeyboardInterrupt:
        return 130
    except InvalidToken as exc:
        print(
            f'diskit-response-agent: Discord rejected the token ({exc}).\n'
            'Set DISCORD_TOKEN to the raw authorization value copied from a fresh '
            'browser session (discord.com/api/v9): no "Bearer " prefix, quotes, '
            'newlines or "export DISCORD_TOKEN=" prefix. Tokens are rotated when '
            'you log out or change the password, so copy a fresh one.',
            file=sys.stderr,
        )
        return 2
    except DiscordException as exc:
        logging.getLogger('diskit.agent').error('agent stopped: %s', exc)
        return 1
    except Exception as exc:
        logging.getLogger('diskit.agent').exception('agent stopped: %s', exc)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
