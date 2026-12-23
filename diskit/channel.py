from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from .constants import DOMAIN, ChannelType
from .user import User
from .utils import cdn_url, parse_timestamp, snowflake_time

if TYPE_CHECKING:
    from .client.client import Client
    from .guild import Guild
    from .message import Message
    from .utils import Result


class Channel:
    """
    Any channel: guild text/voice/category/forum, DM, group DM or thread.

    :func:`channel_from_data` picks the subclass (:class:`DMChannel`,
    :class:`GroupChannel`, :class:`Thread`) from ``type``; every field that
    does not apply to a kind is simply None or empty.

    Attributes
    ----------
    id : :class:`str`
    type : :class:`ChannelType` | :class:`int`
    name : :class:`str` | None
        None for DMs; for a DM :attr:`display_name` is the recipient's name.
    guild_id : :class:`str` | None
    position : :class:`int` | None
    parent_id : :class:`str` | None
        The category, or the parent channel of a thread.
    topic : :class:`str` | None
    nsfw : :class:`bool`
    last_message_id : :class:`str` | None
    rate_limit_per_user : :class:`int`
        Slowmode, seconds.
    permission_overwrites : list[:class:`dict`]
    flags : :class:`int`
    owner_id : :class:`str` | None
        Group DM owner, or thread creator.
    recipients : list[:class:`User`]
        Other members of a DM / group DM.
    recipient_ids : list[:class:`str`]
        Same, as ids - the gateway READY sends only these.
    icon : :class:`str` | None
        Group DM icon hash.
    last_pin_timestamp : :class:`datetime` | None
    bitrate, user_limit : :class:`int` | None
        Voice.
    rtc_region : :class:`str` | None
    thread_metadata : :class:`dict` | None
        ``archived``, ``auto_archive_duration``, ``locked``...
    member_count, message_count : :class:`int` | None
        Threads.
    available_tags, applied_tags : :class:`list`
        Forum channels / forum posts.
    is_message_request : :class:`bool`
        DM from someone you share no friendship with, sitting in requests.
    is_spam : :class:`bool`
    """

    def __init__(self, client: Client, data: dict, users: dict[str, User] | None = None) -> None:
        self._client = client
        self._data = data

        self.id: str = str(data['id'])
        raw_type = data.get('type', 0)
        try:
            self.type: ChannelType | int = ChannelType(raw_type)
        except ValueError:
            self.type = raw_type
        self.name: str | None = data.get('name') or None
        self.guild_id: str | None = str(data['guild_id']) if data.get('guild_id') else None
        self.position: int | None = data.get('position')
        self.parent_id: str | None = str(data['parent_id']) if data.get('parent_id') else None
        self.topic: str | None = data.get('topic')
        self.nsfw: bool = bool(data.get('nsfw', False))
        self.last_message_id: str | None = (
            str(data['last_message_id']) if data.get('last_message_id') else None)
        self.rate_limit_per_user: int = data.get('rate_limit_per_user') or 0
        self.permission_overwrites: list[dict] = data.get('permission_overwrites') or []
        self.flags: int = data.get('flags') or 0
        self.owner_id: str | None = str(data['owner_id']) if data.get('owner_id') else None
        self.icon: str | None = data.get('icon')
        self.last_pin_timestamp: datetime | None = parse_timestamp(data.get('last_pin_timestamp'))
        self.bitrate: int | None = data.get('bitrate')
        self.user_limit: int | None = data.get('user_limit')
        self.rtc_region: str | None = data.get('rtc_region')
        self.thread_metadata: dict | None = data.get('thread_metadata')
        self.member_count: int | None = data.get('member_count')
        self.message_count: int | None = data.get('message_count')
        self.available_tags: list = data.get('available_tags') or []
        self.applied_tags: list = data.get('applied_tags') or []
        self.is_message_request: bool = bool(data.get('is_message_request', False))
        self.is_spam: bool = bool(data.get('is_spam', False))
        self.application_id: str | None = data.get('application_id')

        # REST sends full `recipients`; the gateway READY sends only
        # `recipient_ids` and lists the users separately, so both are read
        # and the id list is the one that is always there.
        recipients = [User(client, u) for u in data.get('recipients') or [] if isinstance(u, dict)]
        ids = [str(i) for i in data.get('recipient_ids') or []] or [u.id for u in recipients]
        if not recipients and users:
            recipients = [users[i] for i in ids if i in users]
        self.recipients: list[User] = recipients
        self.recipient_ids: list[str] = ids

    @property
    def created_at(self) -> datetime:
        return snowflake_time(self.id)

    @property
    def is_dm(self) -> bool:
        return self.type == ChannelType.DM

    @property
    def is_group(self) -> bool:
        return self.type == ChannelType.GROUP_DM

    @property
    def is_private(self) -> bool:
        return self.type in (ChannelType.DM, ChannelType.GROUP_DM)

    @property
    def is_text(self) -> bool:
        """Whether messages can be sent here (text, announcement, DM, thread, voice chat)."""
        return self.type in (
            ChannelType.GUILD_TEXT, ChannelType.DM, ChannelType.GROUP_DM,
            ChannelType.GUILD_ANNOUNCEMENT, ChannelType.ANNOUNCEMENT_THREAD,
            ChannelType.PUBLIC_THREAD, ChannelType.PRIVATE_THREAD,
            ChannelType.GUILD_VOICE, ChannelType.GUILD_STAGE_VOICE
        )

    @property
    def is_voice(self) -> bool:
        return self.type in (ChannelType.GUILD_VOICE, ChannelType.GUILD_STAGE_VOICE)

    @property
    def is_category(self) -> bool:
        return self.type == ChannelType.GUILD_CATEGORY

    @property
    def is_thread(self) -> bool:
        return self.type in (
            ChannelType.ANNOUNCEMENT_THREAD, ChannelType.PUBLIC_THREAD, ChannelType.PRIVATE_THREAD)

    @property
    def is_forum(self) -> bool:
        return self.type in (ChannelType.GUILD_FORUM, ChannelType.GUILD_MEDIA)

    @property
    def recipient(self) -> User | None:
        """The other party of a one-to-one DM."""
        if self.is_dm and self.recipients:
            return self.recipients[0]
        return None

    @property
    def display_name(self) -> str:
        if self.name:
            return self.name
        if self.is_dm and self.recipients:
            return self.recipients[0].display_name
        if self.is_group:
            return ', '.join(u.display_name for u in self.recipients) or 'Unnamed'
        return ''

    @property
    def mention(self) -> str:
        return f'<#{self.id}>'

    @property
    def url(self) -> str:
        where = self.guild_id or '@me'
        return f'https://{DOMAIN}/channels/{where}/{self.id}'

    @property
    def icon_url(self) -> str | None:
        if self.icon and self.is_group:
            return cdn_url(f'channel-icons/{self.id}/{self.icon}', 1024)
        return None

    async def send(self, content: str | None = None, **kwargs) -> Message:
        """
        Sends a message here.

        See Also
        --------
        Client.send_message
        """
        return await self._client.send_message(self.id, content, **kwargs)

    async def get_messages(self, limit: int = 50, before: str | None = None,
                           after: str | None = None, around: str | None = None) -> Result[Message]:
        """
        See Also
        --------
        Client.get_messages
        """
        return await self._client.get_messages(self.id, limit, before, after, around)

    async def get_message(self, message_id: str) -> Message:
        return await self._client.get_message(self.id, message_id)

    async def get_pins(self) -> list[Message]:
        return await self._client.get_pinned_messages(self.id)

    async def typing(self) -> dict | None:
        """Shows the typing indicator for about ten seconds.

        Returns the endpoint's slowmode info (``message_send_cooldown_ms``,
        ``thread_create_cooldown_ms``), or None on an empty 204 answer.
        """
        return await self._client.trigger_typing(self.id)

    send_typing = typing

    async def reply(self, message_id: Any = None, content: str | None = None, *,
                    reply_to: Any = None, **kwargs) -> Message:
        """Replies to a message in this channel via :func:`Client.send_message`."""
        if reply_to is not None and content is None and message_id is not None:
            content, message_id = message_id, reply_to
        target = reply_to if reply_to is not None else message_id
        return await self._client.send_message(self.id, content, reply_to=target, **kwargs)

    async def ack(self, message_id: str | None = None):
        """Marks the channel read up to `message_id` (default: the last message)."""
        return await self._client.ack_message(self.id, message_id or self.last_message_id)

    async def edit(self, **fields) -> Channel:
        """
        See Also
        --------
        Client.edit_channel
        """
        return await self._client.edit_channel(self.id, **fields)

    async def delete(self):
        """
        Deletes the channel - for a DM this closes it, for a group DM it
        leaves, for a thread it deletes it.
        """
        return await self._client.delete_channel(self.id)

    async def create_invite(self, **kwargs) -> Invite:
        return await self._client.create_invite(self.id, **kwargs)

    async def create_thread(self, name: str, message_id: str | None = None,
                            auto_archive_duration: int = 1440, private: bool = False) -> Channel:
        return await self._client.create_thread(
            self.id, name, message_id, auto_archive_duration, private)

    async def search(self, content: str | None = None, **kwargs) -> Result[Message]:
        """
        Searches messages in this channel.

        See Also
        --------
        Client.search_messages
        """
        if self.guild_id:
            return await self._client.search_messages(
                guild_id=self.guild_id, channel_id=self.id, content=content, **kwargs)
        return await self._client.search_messages(channel_id=self.id, content=content, **kwargs)

    async def fetch_guild(self) -> Guild | None:
        if self.guild_id is None:
            return None
        return await self._client.get_guild(self.guild_id)

    def __repr__(self) -> str:
        return f'<{type(self).__name__} id="{self.id}" name="{self.display_name}" type={int(self.type)}>'

    def __eq__(self, other) -> bool:
        return isinstance(other, Channel) and self.id == other.id

    def __ne__(self, other) -> bool:
        return not self == other

    def __hash__(self) -> int:
        return hash(self.id)


class DMChannel(Channel):
    """A one-to-one direct message channel."""

    async def close(self):
        """Hides the DM from the sidebar (history is kept)."""
        return await self._client.close_dm(self.id)


class GroupChannel(Channel):
    """A group DM."""

    async def add_recipient(self, user_id: str):
        return await self._client.add_group_recipient(self.id, user_id)

    async def remove_recipient(self, user_id: str):
        return await self._client.remove_group_recipient(self.id, user_id)

    async def leave(self, silent: bool = False):
        return await self._client.leave_group_dm(self.id, silent)

    async def rename(self, name: str) -> Channel:
        return await self._client.edit_group_dm(self.id, name=name)


class Thread(Channel):
    """A thread (public, private or announcement)."""

    @property
    def archived(self) -> bool:
        return bool((self.thread_metadata or {}).get('archived', False))

    @property
    def locked(self) -> bool:
        return bool((self.thread_metadata or {}).get('locked', False))

    @property
    def auto_archive_duration(self) -> int | None:
        return (self.thread_metadata or {}).get('auto_archive_duration')

    async def join(self):
        return await self._client.join_thread(self.id)

    async def leave(self):
        return await self._client.leave_thread(self.id)

    async def archive(self, locked: bool = False) -> Channel:
        return await self._client.edit_channel(self.id, archived=True, locked=locked)

    async def unarchive(self) -> Channel:
        return await self._client.edit_channel(self.id, archived=False)


def channel_from_data(client: Client, data: dict, users: dict[str, User] | None = None) -> Channel:
    """Builds the right :class:`Channel` subclass for `data`."""
    kind = data.get('type', 0)
    if kind == ChannelType.DM:
        return DMChannel(client, data, users)
    if kind == ChannelType.GROUP_DM:
        return GroupChannel(client, data, users)
    if kind in (ChannelType.ANNOUNCEMENT_THREAD, ChannelType.PUBLIC_THREAD,
                ChannelType.PRIVATE_THREAD):
        return Thread(client, data, users)
    return Channel(client, data, users)


class Invite:
    """
    An invite link.

    Attributes
    ----------
    code : :class:`str`
    url : :class:`str`
    guild : :class:`dict` | None
        Partial guild (``id``, ``name``, ``icon``, ``features``...).
    channel : :class:`dict` | None
        Partial channel (``id``, ``name``, ``type``).
    inviter : :class:`User` | None
    expires_at : :class:`datetime` | None
    uses, max_uses, max_age : :class:`int` | None
    temporary : :class:`bool`
    approximate_member_count, approximate_presence_count : :class:`int` | None
    type : :class:`int`
        0 guild, 1 group DM, 2 friend.
    """

    def __init__(self, client: Client, data: dict) -> None:
        self._client = client
        self._data = data
        self.code: str = data['code']
        self.type: int = data.get('type') or 0
        self.guild: dict | None = data.get('guild')
        self.channel: dict | None = data.get('channel')
        inviter = data.get('inviter')
        self.inviter: User | None = User(client, inviter) if isinstance(inviter, dict) else None
        self.expires_at: datetime | None = parse_timestamp(data.get('expires_at'))
        self.created_at: datetime | None = parse_timestamp(data.get('created_at'))
        self.uses: int | None = data.get('uses')
        self.max_uses: int | None = data.get('max_uses')
        self.max_age: int | None = data.get('max_age')
        self.temporary: bool = bool(data.get('temporary', False))
        self.approximate_member_count: int | None = data.get('approximate_member_count')
        self.approximate_presence_count: int | None = data.get('approximate_presence_count')
        self.new_member: bool | None = data.get('new_member')

    @property
    def url(self) -> str:
        return f'https://discord.gg/{self.code}'

    @property
    def guild_id(self) -> str | None:
        return str(self.guild['id']) if self.guild and self.guild.get('id') else None

    @property
    def channel_id(self) -> str | None:
        return str(self.channel['id']) if self.channel and self.channel.get('id') else None

    async def accept(self) -> Invite:
        """
        Joins the guild (or group DM) behind this invite.

        See Also
        --------
        Client.accept_invite
        """
        return await self._client.accept_invite(self.code)

    async def delete(self):
        return await self._client.delete_invite(self.code)

    def __repr__(self) -> str:
        return f'<Invite code="{self.code}" guild_id="{self.guild_id}">'

    def __eq__(self, other) -> bool:
        return isinstance(other, Invite) and self.code == other.code

    def __ne__(self, other) -> bool:
        return not self == other
