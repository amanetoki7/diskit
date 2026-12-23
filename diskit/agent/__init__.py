"""
DM response agent: replies to messages in one Discord DM with an
OpenAI-compatible chat completion API (Google AI Studio by default).

The pieces are split so each can be used and tested on its own:

* :class:`AgentConfig` - environment / CLI configuration.
* :class:`OpenAICompatibleClient` - non-streaming and SSE streaming requests.
* :class:`ResponseAgent` - gateway loop, typing indicator, reply and streaming
  message edits.
"""

from .agent import ResponseAgent
from .config import AgentConfig, build_config, parse_bool
from .llm import LLMError, OpenAICompatibleClient
from .thought import ThoughtFilter, strip_thoughts

__all__ = [
    'AgentConfig',
    'LLMError',
    'OpenAICompatibleClient',
    'ResponseAgent',
    'ThoughtFilter',
    'build_config',
    'parse_bool',
    'strip_thoughts',
]
