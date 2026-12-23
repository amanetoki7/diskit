"""Configuration for :class:`diskit.agent.ResponseAgent`."""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

#: Google AI Studio's OpenAI-compatible endpoint.
DEFAULT_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/openai'
#: Default model requested for the response agent.
DEFAULT_MODEL = 'gemma-4-26b-a4b-it'
DEFAULT_SYSTEM_PROMPT = ''
#: Discord rejects messages longer than this.
MAX_MESSAGE_LENGTH = 2000


def parse_bool(value: Any, *, default: bool = False) -> bool:
    """Reads booleans from environment variables or CLI strings."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'y', 'on'):
        return True
    if text in ('0', 'false', 'no', 'n', 'off', ''):
        return False
    raise ValueError(f'Expected true or false, got {value!r}')


def _optional_int(value: Any) -> int | None:
    if value is None or str(value).strip() == '':
        return None
    number = int(str(value).strip())
    return number if number > 0 else None


def _optional_float(value: Any) -> float | None:
    if value is None or str(value).strip() == '':
        return None
    return float(str(value).strip())


def _env(env: Mapping[str, str], *names: str, default: Any = None) -> Any:
    for name in names:
        value = env.get(name)
        if value is not None and str(value) != '':
            return value
    return default


@dataclass
class AgentConfig:
    """
    Settings for the response agent.

    Usually built with :func:`build_config` (environment + command line), but
    every field can also be set directly in tests or from Python.

    Attributes
    ----------
    channel_id : :class:`str`
        The DM channel to watch and reply in.
    api_key : :class:`str`
        Key for the OpenAI-compatible API (Google AI Studio by default).
    model : :class:`str`, default='gemma-4-26b-a4b-it'
    base_url : :class:`str`
        OpenAI-compatible base URL; ``/chat/completions`` is appended when
        it is not already there.
    stream : :class:`bool`, default=False
        Stream mode: send the reply on the first token and edit it as more
        tokens arrive.
    system_prompt : :class:`str`, default=''
        Prepended as a ``system`` message when non-empty.
    max_tokens, temperature : :class:`int` / :class:`float` | None
        Sent only when set (the API's defaults are used otherwise).
    typing_interval : :class:`float`, default=8.0
        Seconds between keep-alive typing notifications while generating.
        Discord's indicator lasts about ten seconds.
    edit_interval : :class:`float`, default=0.8
        Minimum seconds between streaming edits of the same message.
    request_timeout : :class:`float`, default=120.0
        HTTP timeout for the completion request.
    mention_author : :class:`bool`, default=True
        Whether the reply pings the incoming message's author.
    ignore_bots : :class:`bool`, default=True
        Ignore messages authored by bots.
    locale, timezone : :class:`str`
        Forwarded to :class:`diskit.Client` (headers/fingerprint).
    proxy : :class:`str` | None
        Optional proxy forwarded to :class:`diskit.Client`.
    error_reply : :class:`str` | None
        Optional text sent as a reply when generation fails.
    max_message_length : :class:`int`, default=2000
        Discord's per-message limit; long answers continue in more messages.
    """

    channel_id: str
    api_key: str
    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_BASE_URL
    stream: bool = False
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    max_tokens: int | None = None
    temperature: float | None = None
    typing_interval: float = 8.0
    edit_interval: float = 0.8
    request_timeout: float = 120.0
    mention_author: bool = True
    ignore_bots: bool = True
    locale: str = 'en-US'
    timezone: str = 'UTC'
    proxy: str | None = None
    error_reply: str | None = None
    max_message_length: int = MAX_MESSAGE_LENGTH

    def __post_init__(self) -> None:
        self.channel_id = str(self.channel_id)
        self.model = self.model or DEFAULT_MODEL
        self.base_url = self.base_url or DEFAULT_BASE_URL
        self.max_message_length = max(1, min(int(self.max_message_length), MAX_MESSAGE_LENGTH))
        self.typing_interval = max(0.01, float(self.typing_interval))
        self.edit_interval = max(0.0, float(self.edit_interval))


def build_config(
    argv: list[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> AgentConfig:
    """
    Builds an :class:`AgentConfig` from environment variables and CLI flags.

    Command-line arguments win over environment variables. Required values
    are ``DISCORD_CHANNEL_ID`` (or ``--channel-id``) and one of
    ``GOOGLE_API_KEY`` / ``GEMINI_API_KEY`` / ``OPENAI_API_KEY`` (or
    ``--api-key``). ``DISCORD_TOKEN`` is read by :class:`diskit.Client`.
    """
    source: Mapping[str, str] = os.environ if env is None else env
    parser = argparse.ArgumentParser(
        prog='diskit-response-agent',
        description='Reply to messages in one Discord DM with an OpenAI-compatible API '
                    '(Google AI gemma-4-26b-a4b-it by default).',
    )
    parser.add_argument('--channel-id', default=_env(source, 'DISCORD_CHANNEL_ID',
                                                     'RESPONSE_AGENT_CHANNEL_ID',
                                                     'TARGET_CHANNEL_ID'),
                        help='DM channel id to watch (default: DISCORD_CHANNEL_ID)')
    parser.add_argument('--api-key', default=_env(source, 'GOOGLE_API_KEY', 'GEMINI_API_KEY',
                                                  'RESPONSE_AGENT_API_KEY', 'OPENAI_API_KEY'),
                        help='API key (default: GOOGLE_API_KEY / GEMINI_API_KEY)')
    parser.add_argument('--model', default=_env(source, 'RESPONSE_AGENT_MODEL', 'GOOGLE_AI_MODEL',
                                                default=DEFAULT_MODEL),
                        help=f'OpenAI-compatible model (default: {DEFAULT_MODEL})')
    parser.add_argument('--base-url', default=_env(source, 'RESPONSE_AGENT_BASE_URL',
                                                   'GOOGLE_AI_BASE_URL', 'OPENAI_BASE_URL',
                                                   default=DEFAULT_BASE_URL),
                        help='OpenAI-compatible base URL (default: Google AI Studio)')
    parser.add_argument('--system-prompt', default=_env(source, 'RESPONSE_AGENT_SYSTEM_PROMPT',
                                                        default=DEFAULT_SYSTEM_PROMPT),
                        help='optional system message')
    parser.add_argument('--system-prompt-file', default=_env(source, 'RESPONSE_AGENT_SYSTEM_PROMPT_FILE'),
                        help='read the system message from this file')
    parser.add_argument('--stream', dest='stream', action='store_true', default=None,
                        help='stream mode: send on the first token and edit while generating')
    parser.add_argument('--no-stream', dest='stream', action='store_false',
                        help='wait for the full answer, then send one reply')
    parser.add_argument('--max-tokens', type=int,
                        default=_optional_int(_env(source, 'RESPONSE_AGENT_MAX_TOKENS')),
                        help='optional max_tokens for the completion request')
    parser.add_argument('--temperature', type=float,
                        default=_optional_float(_env(source, 'RESPONSE_AGENT_TEMPERATURE')),
                        help='optional sampling temperature')
    parser.add_argument('--typing-interval', type=float,
                        default=float(_env(source, 'RESPONSE_AGENT_TYPING_INTERVAL', default=8.0)),
                        help='seconds between typing keep-alives (default: 8)')
    parser.add_argument('--edit-interval', type=float,
                        default=float(_env(source, 'RESPONSE_AGENT_EDIT_INTERVAL', default=0.8)),
                        help='minimum seconds between streaming edits (default: 0.8)')
    parser.add_argument('--request-timeout', type=float,
                        default=float(_env(source, 'RESPONSE_AGENT_REQUEST_TIMEOUT', default=120.0)),
                        help='completion HTTP timeout in seconds (default: 120)')
    parser.add_argument('--locale', default=_env(source, 'DISCORD_LOCALE', 'RESPONSE_AGENT_LOCALE',
                                                 default='en-US'))
    parser.add_argument('--timezone', default=_env(source, 'DISCORD_TIMEZONE',
                                                   'RESPONSE_AGENT_TIMEZONE', default='UTC'))
    parser.add_argument('--proxy', default=_env(source, 'DISCORD_PROXY', 'RESPONSE_AGENT_PROXY'))
    parser.add_argument('--error-reply', default=_env(source, 'RESPONSE_AGENT_ERROR_REPLY'),
                        help='optional reply text when generation fails')
    mention_env = _env(source, 'RESPONSE_AGENT_MENTION_AUTHOR')
    parser.add_argument('--mention-author', dest='mention_author', action='store_true', default=None,
                        help='ping the author in the reply (default: true)')
    parser.add_argument('--no-mention-author', dest='mention_author', action='store_false',
                        help='reply without pinging the author')
    ignore_bots_env = _env(source, 'RESPONSE_AGENT_IGNORE_BOTS')
    parser.add_argument('--ignore-bots', dest='ignore_bots', action='store_true', default=None)
    parser.add_argument('--no-ignore-bots', dest='ignore_bots', action='store_false')

    args = parser.parse_args(argv)

    channel_id = args.channel_id
    if not channel_id:
        parser.error('channel id is required: set DISCORD_CHANNEL_ID or pass --channel-id')
    api_key = args.api_key
    if not api_key:
        parser.error('API key is required: set GOOGLE_API_KEY / GEMINI_API_KEY or pass --api-key')
    stream_env = _env(source, 'RESPONSE_AGENT_STREAM', 'STREAM_MODE')
    stream = args.stream if args.stream is not None else parse_bool(stream_env, default=False)
    mention_author = (args.mention_author if args.mention_author is not None
                      else parse_bool(mention_env, default=True))
    ignore_bots = (args.ignore_bots if args.ignore_bots is not None
                   else parse_bool(ignore_bots_env, default=True))
    system_prompt = args.system_prompt or ''
    if args.system_prompt_file:
        system_prompt = Path(args.system_prompt_file).read_text(encoding='utf-8')

    return AgentConfig(
        channel_id=str(channel_id),
        api_key=str(api_key),
        model=str(args.model),
        base_url=str(args.base_url),
        stream=bool(stream),
        system_prompt=system_prompt,
        max_tokens=args.max_tokens,
        temperature=args.temperature,
        typing_interval=float(args.typing_interval),
        edit_interval=float(args.edit_interval),
        request_timeout=float(args.request_timeout),
        mention_author=bool(mention_author),
        ignore_bots=bool(ignore_bots),
        locale=str(args.locale),
        timezone=str(args.timezone),
        proxy=args.proxy or None,
        error_reply=args.error_reply or None,
    )
