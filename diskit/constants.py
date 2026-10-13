"""
Constants shared by the client and the gateway.

The fingerprint values (build number, user agent, capabilities) were taken
from a capture of the official web client on 2026-10-13. Discord does not
reject requests whose build number lags behind, but it does flag clients that
send a user agent and a ``x-super-properties`` blob that disagree with each
other, so the two are kept together here and generated from one place.
"""

from __future__ import annotations

from enum import IntEnum

DOMAIN = 'discord.com'
API_VERSION = 9
API_BASE = f'https://{DOMAIN}/api/v{API_VERSION}'
CDN_BASE = 'https://cdn.discordapp.com'
GATEWAY_URL = 'wss://gateway.discord.gg'
GATEWAY_QUERY = f'/?encoding=json&v={API_VERSION}&compress=zlib-stream'

#: Environment variable the client reads the token from when none is given.
TOKEN_ENV = 'DISCORD_TOKEN'

#: Snowflake epoch (2015-01-01T00:00:00Z) in milliseconds.
DISCORD_EPOCH = 1420070400000

# Browser fingerprint of the official web client, captured 2026-10-13.
CLIENT_BUILD_NUMBER = 634304
BROWSER_VERSION = '155.0.0.0'
USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    f'(KHTML, like Gecko) Chrome/{BROWSER_VERSION.split(".")[0]}.0.0.0 '
    'Safari/537.36'
)
SEC_CH_UA = (
    f'"Google Chrome";v="{BROWSER_VERSION.split(".")[0]}", '
    f'"Chromium";v="{BROWSER_VERSION.split(".")[0]}", '
    '"Not(A:Brand";v="24"'
)
RELEASE_CHANNEL = 'stable'

#: Capability bitfield the web client identifies with. It tells the gateway
#: which READY shape to send (versioned guilds, split read states, ...).
GATEWAY_CAPABILITIES = 1767421

#: Discord caps one request at 10 attachments.
MAX_ATTACHMENTS = 10


class ChannelType(IntEnum):
    GUILD_TEXT = 0
    DM = 1
    GUILD_VOICE = 2
    GROUP_DM = 3
    GUILD_CATEGORY = 4
    GUILD_ANNOUNCEMENT = 5
    ANNOUNCEMENT_THREAD = 10
    PUBLIC_THREAD = 11
    PRIVATE_THREAD = 12
    GUILD_STAGE_VOICE = 13
    GUILD_DIRECTORY = 14
    GUILD_FORUM = 15
    GUILD_MEDIA = 16


class RelationshipType(IntEnum):
    NONE = 0
    FRIEND = 1
    BLOCKED = 2
    INCOMING_REQUEST = 3
    OUTGOING_REQUEST = 4
    IMPLICIT = 5
    SUGGESTION = 6


class MessageType(IntEnum):
    DEFAULT = 0
    RECIPIENT_ADD = 1
    RECIPIENT_REMOVE = 2
    CALL = 3
    CHANNEL_NAME_CHANGE = 4
    CHANNEL_ICON_CHANGE = 5
    CHANNEL_PINNED_MESSAGE = 6
    USER_JOIN = 7
    GUILD_BOOST = 8
    GUILD_BOOST_TIER_1 = 9
    GUILD_BOOST_TIER_2 = 10
    GUILD_BOOST_TIER_3 = 11
    CHANNEL_FOLLOW_ADD = 12
    THREAD_CREATED = 18
    REPLY = 19
    CHAT_INPUT_COMMAND = 20
    THREAD_STARTER_MESSAGE = 21
    CONTEXT_MENU_COMMAND = 23
    AUTO_MODERATION_ACTION = 24
    POLL_RESULT = 46


class MessageFlags(IntEnum):
    CROSSPOSTED = 1 << 0
    IS_CROSSPOST = 1 << 1
    SUPPRESS_EMBEDS = 1 << 2
    SOURCE_MESSAGE_DELETED = 1 << 3
    URGENT = 1 << 4
    HAS_THREAD = 1 << 5
    EPHEMERAL = 1 << 6
    LOADING = 1 << 7
    SUPPRESS_NOTIFICATIONS = 1 << 12
    IS_VOICE_MESSAGE = 1 << 13


class Status:
    """Presence status strings accepted by Discord."""
    ONLINE = 'online'
    IDLE = 'idle'
    DND = 'dnd'
    INVISIBLE = 'invisible'
    OFFLINE = 'offline'


class GatewayOpcode(IntEnum):
    DISPATCH = 0
    HEARTBEAT = 1
    IDENTIFY = 2
    PRESENCE_UPDATE = 3
    VOICE_STATE_UPDATE = 4
    RESUME = 6
    RECONNECT = 7
    REQUEST_GUILD_MEMBERS = 8
    INVALID_SESSION = 9
    HELLO = 10
    HEARTBEAT_ACK = 11
    GUILD_SUBSCRIPTIONS = 14
    REQUEST_SOUNDBOARD_SOUNDS = 31
    GUILD_SUBSCRIPTIONS_BULK = 37


#: Close codes after which the session must not be resumed or re-identified.
GATEWAY_FATAL_CLOSE_CODES = {
    4004: 'Authentication failed: the token is invalid.',
    4010: 'Invalid shard.',
    4011: 'Sharding required.',
    4012: 'Invalid API version.',
    4013: 'Invalid intents.',
    4014: 'Disallowed intents.',
}

#: Close codes after which the session cannot be resumed (re-identify instead).
GATEWAY_NO_RESUME_CLOSE_CODES = {4007, 4009}
