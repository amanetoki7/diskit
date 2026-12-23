"""
================================
diskit - Discord user API wrapper
================================

https://github.com/amanetoki7/diskit
A Python library for driving a Discord *user account* the way the web
client does - no bot token, no application. A sibling of twikit
(https://github.com/amanetoki7/twikit) for Discord.
"""

__version__ = '0.1.0'

from .channel import Channel, DMChannel, GroupChannel, Invite, Thread
from .client.client import Client
from .constants import (
    ChannelType,
    GatewayOpcode,
    MessageFlags,
    MessageType,
    RelationshipType,
    Status,
)
from .errors import *
from .gateway import (
    GatewayEvent,
    GatewaySession,
    MessageDeleteEvent,
    PresenceEvent,
    ReactionEvent,
    ReadyEvent,
    SettingsUpdateEvent,
    TypingEvent,
)
from .guild import Emoji, Guild, Role, Sticker
from .message import Attachment, Embed, Message, MessageReference, Poll, Reaction
from .settings_proto import CustomStatus, StatusSettings
from .user import ClientUser, Member, Profile, Relationship, User
from .utils import Result, generate_nonce, snowflake_time
from .agent import (
    AgentConfig,
    ContextStore,
    LLMError,
    OpenAICompatibleClient,
    ReservationStore,
    ResponseAgent,
    ThoughtFilter,
    strip_thoughts,
)
