"""
DM response agent with function calling and text-only replies through
an OpenAI-compatible chat completion API.

The pieces are split so each can be used and tested on its own:

* :class:`AgentConfig` - environment / CLI configuration.
* :class:`OpenAICompatibleClient` - text, tool-call and SSE streaming requests.
* :class:`ResponseAgent` - gateway events, idle decisions and Discord actions.
"""

from .agent import ResponseAgent
from .config import (
    AMANETOKI_SYSTEM_PROMPT,
    DEFAULT_SYSTEM_PROMPT,
    AgentConfig,
    build_config,
    parse_bool,
    parse_channel_ids,
)
from .context import (
    CONTEXT_SCHEMA_HINT,
    ContextStore,
    default_data_dir,
    format_history,
    parse_context_json,
    render_context_system_prompt,
)
from .llm import LLMError, OpenAICompatibleClient
from .reservations import ReservationStore
from .thought import ThoughtFilter, strip_thoughts

__all__ = [
    'AMANETOKI_SYSTEM_PROMPT',
    'AgentConfig',
    'CONTEXT_SCHEMA_HINT',
    'ContextStore',
    'DEFAULT_SYSTEM_PROMPT',
    'LLMError',
    'OpenAICompatibleClient',
    'ReservationStore',
    'ResponseAgent',
    'ThoughtFilter',
    'build_config',
    'default_data_dir',
    'format_history',
    'parse_bool',
    'parse_channel_ids',
    'parse_context_json',
    'render_context_system_prompt',
    'strip_thoughts',
]
