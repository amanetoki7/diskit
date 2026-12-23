"""Configuration for :class:`diskit.agent.ResponseAgent`."""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

#: Google AI Studio's OpenAI-compatible endpoint.
DEFAULT_GOOGLE_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/openai'
DEFAULT_BASE_URL = DEFAULT_GOOGLE_BASE_URL
#: Default Google AI model.
DEFAULT_GOOGLE_MODEL = 'gemma-4-26b-a4b-it'
DEFAULT_MODEL = DEFAULT_GOOGLE_MODEL
#: OpenAI's API endpoint and default model (used when OPENAI_API_KEY is set).
DEFAULT_OPENAI_BASE_URL = 'https://api.openai.com/v1'
DEFAULT_OPENAI_MODEL = 'gpt-6.2-sol'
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


def _clean_env(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _env(env: Mapping[str, str], *names: str, default: Any = None) -> Any:
    for name in names:
        value = env.get(name)
        if value is not None and str(value).strip() != '':
            return value
    return default


def _normalize_provider(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip().lower()
    if text in ('', 'auto'):
        return None
    if text in ('openai', 'open_ai', 'gpt'):
        return 'openai'
    if text in ('google', 'google_ai', 'googleai', 'gemini', 'google-ai'):
        return 'google'
    raise ValueError(f'Unknown provider {value!r}: use auto, openai or google')


def _google_value(value: str) -> bool:
    lower = value.strip().lower()
    return ('googleapis.com' in lower or 'generativelanguage' in lower
            or lower == 'google')


def _google_model(value: str) -> bool:
    lower = value.strip().lower()
    return 'gemma' in lower or 'gemini' in lower or lower == 'google'


def _openai_value(value: str) -> bool:
    lower = value.strip().lower()
    return ('api.openai.com' in lower or 'openai.com' in lower or lower == 'openai')


def _openai_model(value: str) -> bool:
    lower = value.strip().lower()
    return lower.startswith(('gpt-', 'gpt3', 'gpt4', 'chatgpt', 'o1', 'o3', 'o4', 'codex'))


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
        Key for the selected OpenAI-compatible provider.
    model : :class:`str`
        Model name; defaults to ``gpt-6.2-sol`` for OpenAI and
        ``gemma-4-26b-a4b-it`` for Google AI.
    base_url : :class:`str`
        OpenAI-compatible base URL; ``/chat/completions`` is appended when
        it is not already there. Defaults to the selected provider's URL.
    provider : :class:`str`, default='google'
        ``'openai'`` or ``'google'``. :func:`build_config` prefers OpenAI
        when ``OPENAI_API_KEY`` is present and falls back to Google AI when
        it is missing (using ``GOOGLE_API_KEY`` / ``GEMINI_API_KEY``).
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
    model: str | None = None
    base_url: str | None = None
    provider: str = 'google'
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
        self.provider = (_normalize_provider(self.provider) or 'google')
        self.api_key = str(self.api_key).strip()
        self.model = self.model or (
            DEFAULT_OPENAI_MODEL if self.provider == 'openai' else DEFAULT_GOOGLE_MODEL)
        self.base_url = self.base_url or (
            DEFAULT_OPENAI_BASE_URL if self.provider == 'openai' else DEFAULT_GOOGLE_BASE_URL)
        self.max_message_length = max(1, min(int(self.max_message_length), MAX_MESSAGE_LENGTH))
        self.typing_interval = max(0.01, float(self.typing_interval))
        self.edit_interval = max(0.0, float(self.edit_interval))

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AgentConfig:
        """Builds the config from environment variables only (no CLI)."""
        return build_config([], env=env)


def _resolve_provider_and_credentials(
    args: argparse.Namespace,
    source: Mapping[str, str],
) -> tuple[str, str, str, str]:
    openai_key = _clean_env(_env(source, 'OPENAI_API_KEY', 'OPENAI_KEY',
                                 'RESPONSE_AGENT_OPENAI_API_KEY'))
    google_key = _clean_env(_env(source, 'GOOGLE_API_KEY', 'GEMINI_API_KEY',
                                 'RESPONSE_AGENT_GOOGLE_API_KEY'))
    generic_key = _clean_env(_env(source, 'RESPONSE_AGENT_API_KEY'))
    cli_key = _clean_env(args.api_key) or generic_key

    openai_base = _clean_env(_env(source, 'OPENAI_BASE_URL', 'OPENAI_API_BASE',
                                  'RESPONSE_AGENT_OPENAI_BASE_URL'))
    google_base = _clean_env(_env(source, 'GOOGLE_AI_BASE_URL', 'GEMINI_BASE_URL',
                                  'RESPONSE_AGENT_GOOGLE_BASE_URL'))
    generic_base = _clean_env(_env(source, 'RESPONSE_AGENT_BASE_URL'))
    cli_base = _clean_env(args.base_url)

    openai_model = _clean_env(_env(source, 'OPENAI_MODEL', 'RESPONSE_AGENT_OPENAI_MODEL'))
    google_model = _clean_env(_env(source, 'GOOGLE_AI_MODEL', 'GEMINI_MODEL',
                                   'RESPONSE_AGENT_GOOGLE_MODEL'))
    generic_model = _clean_env(_env(source, 'RESPONSE_AGENT_MODEL'))
    cli_model = _clean_env(args.model)

    requested = (args.provider if getattr(args, 'provider', None) is not None
                 else _env(source, 'RESPONSE_AGENT_PROVIDER', default='auto'))
    provider = _normalize_provider(str(requested) if requested is not None else None)

    base_hint = cli_base or openai_base or google_base or generic_base
    model_hint = cli_model or openai_model or google_model or generic_model

    if provider is None:
        # OpenAI first whenever its key is configured; Google AI is the
        # fallback only when no OpenAI key exists.
        if openai_key:
            provider = 'openai'
        elif google_key:
            provider = 'google'
        elif cli_key:
            if ((base_hint and _google_value(base_hint))
                    or (model_hint and _google_model(model_hint))):
                provider = 'google'
            elif ((base_hint and _openai_value(base_hint))
                  or (model_hint and _openai_model(model_hint))):
                provider = 'openai'
            else:
                # Generic --api-key / RESPONSE_AGENT_API_KEY: OpenAI is the
                # preferred provider unless Google was indicated explicitly.
                provider = 'openai'
        else:
            provider = 'google'

    if provider == 'openai':
        api_key = cli_key or openai_key
        if not api_key:
            raise ValueError(
                'OpenAI API key is required: set OPENAI_API_KEY (or pass --api-key), '
                'or set GOOGLE_API_KEY / GEMINI_API_KEY to use Google AI instead.')
        base_url = cli_base or openai_base or generic_base or DEFAULT_OPENAI_BASE_URL
        model = cli_model or openai_model or generic_model or DEFAULT_OPENAI_MODEL
        # Ignore a leftover Google URL/model from an older shared env file.
        if (not cli_base and not openai_base and base_url
                and _google_value(base_url)):
            base_url = DEFAULT_OPENAI_BASE_URL
        if (not cli_model and not openai_model and model
                and _google_model(model)):
            model = DEFAULT_OPENAI_MODEL
    else:
        api_key = cli_key or google_key
        if not api_key:
            raise ValueError(
                'Google AI API key is required: set GOOGLE_API_KEY or GEMINI_API_KEY '
                '(or pass --api-key), or set OPENAI_API_KEY to use OpenAI.')
        base_url = cli_base or google_base or generic_base or DEFAULT_GOOGLE_BASE_URL
        model = cli_model or google_model or generic_model or DEFAULT_GOOGLE_MODEL
        # Ignore a leftover OpenAI URL/model from a shared env file.
        if (not cli_base and not google_base and base_url
                and _openai_value(base_url)):
            base_url = DEFAULT_GOOGLE_BASE_URL
        if (not cli_model and not google_model and model
                and _openai_model(model)):
            model = DEFAULT_GOOGLE_MODEL

    return provider, api_key, base_url, model


def build_config(
    argv: list[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> AgentConfig:
    """
    Builds an :class:`AgentConfig` from environment variables and CLI flags.

    Provider selection (OpenAI preferred):

    * ``OPENAI_API_KEY`` set -> OpenAI (``https://api.openai.com/v1``,
      ``OPENAI_BASE_URL`` / ``OPENAI_MODEL`` override its defaults, default
      model ``gpt-6.2-sol``).
    * Otherwise ``GOOGLE_API_KEY`` or ``GEMINI_API_KEY`` -> Google AI Studio
      (``https://generativelanguage.googleapis.com/v1beta/openai``, default
      model ``gemma-4-26b-a4b-it``).
    * ``RESPONSE_AGENT_PROVIDER=openai|google`` or ``--provider`` forces one.
    * ``OPENAI_API_KEY`` wins when both provider keys are present.

    Command-line arguments win over environment variables.
    """
    source: Mapping[str, str] = os.environ if env is None else env
    parser = argparse.ArgumentParser(
        prog='diskit-response-agent',
        description='Reply to messages in one Discord DM with an OpenAI-compatible API '
                    '(OpenAI when OPENAI_API_KEY is set, otherwise Google AI '
                    'gemma-4-26b-a4b-it).',
    )
    parser.add_argument('--channel-id', default=_env(source, 'DISCORD_CHANNEL_ID',
                                                     'RESPONSE_AGENT_CHANNEL_ID',
                                                     'TARGET_CHANNEL_ID'),
                        help='DM channel id to watch (default: DISCORD_CHANNEL_ID)')
    parser.add_argument('--api-key', default=None,
                        help='API key; defaults to OPENAI_API_KEY (or GOOGLE_API_KEY / '
                             'GEMINI_API_KEY when OpenAI is unavailable)')
    parser.add_argument('--provider', default=None,
                        help='auto, openai or google (default: RESPONSE_AGENT_PROVIDER or auto)')
    parser.add_argument('--model', default=None,
                        help='model name; default: OPENAI_MODEL / gpt-6.2-sol for OpenAI, '
                             'GOOGLE_AI_MODEL / gemma-4-26b-a4b-it for Google AI')
    parser.add_argument('--base-url', default=None,
                        help='OpenAI-compatible base URL; defaults to OPENAI_BASE_URL / '
                             'GOOGLE_AI_BASE_URL or the provider endpoint')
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

    channel_id = _clean_env(args.channel_id)
    if not channel_id:
        parser.error('channel id is required: set DISCORD_CHANNEL_ID or pass --channel-id')

    try:
        provider, api_key, base_url, model = _resolve_provider_and_credentials(args, source)
    except ValueError as exc:
        parser.error(str(exc))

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
        model=str(model),
        base_url=str(base_url),
        provider=provider,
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
