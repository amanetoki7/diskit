from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from .constants import RelationshipType
from .utils import avatar_url, image_url, parse_timestamp, snowflake_time

if TYPE_CHECKING:
    from .channel import Channel
    from .client.client import Client
    from .message import Message


class User:
    """
    Represents a Discord user.

    Attributes
    ----------
    id : :class:`str`
        The user's id.
    username : :class:`str`
        The unique username (``amanetoki7``). Since the 2023 username change
        this is lowercase and has no discriminator.
    discriminator : :class:`str`
        ``'0'`` for migrated accounts; the legacy four digits for bots and
        accounts that have not migrated.
    global_name : :class:`str` | None
        The display name shown instead of the username, when set.
    display_name : :class:`str`
        :attr:`global_name` if set, otherwise :attr:`username`.
    avatar : :class:`str` | None
        The avatar hash. ``a_`` prefixed hashes are animated.
    avatar_url : :class:`str`
        CDN URL of the avatar, or of the default avatar when there is none.
    banner : :class:`str` | None
        The profile banner hash (only sent by profile and ``/users/{id}``).
    accent_color : :class:`int` | None
    bot : :class:`bool`
    system : :class:`bool`
    public_flags : :class:`int`
    primary_guild : :class:`dict` | None
        The guild tag shown next to the name (``tag``, ``identity_guild_id``,
        ``badge``), when the user wears one.
    avatar_decoration : :class:`dict` | None
    mention : :class:`str`
        ``<@id>``, to mention this user in a message.
    created_at : :class:`datetime`
        When the account was created, read off the id.
    """

    def __init__(self, client: Client, data: dict) -> None:
        self._client = client
        self._data = data

        self.id: str = str(data['id'])
        self.username: str = data.get('username', '')
        self.discriminator: str = str(data.get('discriminator') or '0')
        self.global_name: str | None = data.get('global_name')
        self.avatar: str | None = data.get('avatar')
        self.banner: str | None = data.get('banner')
        self.accent_color: int | None = data.get('accent_color')
        self.bot: bool = bool(data.get('bot', False))
        self.system: bool = bool(data.get('system', False))
        self.public_flags: int = data.get('public_flags') or 0
        self.primary_guild: dict | None = data.get('primary_guild') or data.get('clan')
        self.avatar_decoration: dict | None = data.get('avatar_decoration_data')
        self.display_name_styles: dict | None = data.get('display_name_styles')

    @property
    def display_name(self) -> str:
        return self.global_name or self.username

    @property
    def name(self) -> str:
        """Alias of :attr:`display_name`."""
        return self.display_name

    @property
    def tag(self) -> str:
        """``username`` or ``username#1234`` for legacy accounts."""
        if self.discriminator and self.discriminator != '0':
            return f'{self.username}#{self.discriminator}'
        return self.username

    @property
    def mention(self) -> str:
        return f'<@{self.id}>'

    @property
    def created_at(self) -> datetime:
        return snowflake_time(self.id)

    @property
    def avatar_url(self) -> str:
        return avatar_url(self.id, self.avatar, self.discriminator)

    @property
    def banner_url(self) -> str | None:
        return image_url('banners', self.id, self.banner)

    @property
    def guild_tag(self) -> str | None:
        """The guild tag text, when the user wears one."""
        if self.primary_guild and self.primary_guild.get('identity_enabled'):
            return self.primary_guild.get('tag')
        return None

    async def create_dm(self) -> Channel:
        """
        Opens (or finds) the DM channel with this user.

        See Also
        --------
        Client.create_dm
        """
        return await self._client.create_dm(self.id)

    async def send(self, content: str | None = None, **kwargs) -> Message:
        """
        Sends this user a direct message.

        See Also
        --------
        Client.send_dm
        """
        return await self._client.send_dm(self.id, content, **kwargs)

    async def get_profile(self, guild_id: str | None = None) -> Profile:
        """
        See Also
        --------
        Client.get_user_profile
        """
        return await self._client.get_user_profile(self.id, guild_id=guild_id)

    async def add_friend(self):
        """
        Sends a friend request, or accepts one from this user.

        See Also
        --------
        Client.add_friend
        """
        return await self._client.add_friend(self.id)

    async def remove_friend(self):
        """
        See Also
        --------
        Client.remove_friend
        """
        return await self._client.remove_friend(self.id)

    async def block(self):
        """
        See Also
        --------
        Client.block_user
        """
        return await self._client.block_user(self.id)

    async def unblock(self):
        """
        See Also
        --------
        Client.unblock_user
        """
        return await self._client.unblock_user(self.id)

    def __repr__(self) -> str:
        return f'<User id="{self.id}" username="{self.username}">'

    def __str__(self) -> str:
        return self.display_name

    def __eq__(self, other) -> bool:
        return isinstance(other, User) and self.id == other.id

    def __ne__(self, other) -> bool:
        return not self == other

    def __hash__(self) -> int:
        return hash(self.id)


class ClientUser(User):
    """
    The logged in account, as ``/users/@me`` and the gateway READY send it.

    Attributes
    ----------
    email : :class:`str` | None
    phone : :class:`str` | None
    verified : :class:`bool`
        Whether the email address is verified.
    mfa_enabled : :class:`bool`
    premium_type : :class:`int`
        0 none, 1 Nitro Classic, 2 Nitro, 3 Nitro Basic.
    bio : :class:`str`
    pronouns : :class:`str`
    locale : :class:`str` | None
    flags : :class:`int`
    nsfw_allowed : :class:`bool` | None
    """

    def __init__(self, client: Client, data: dict) -> None:
        super().__init__(client, data)
        self.email: str | None = data.get('email')
        self.phone: str | None = data.get('phone')
        self.verified: bool = bool(data.get('verified', False))
        self.mfa_enabled: bool = bool(data.get('mfa_enabled', False))
        self.premium_type: int = data.get('premium_type') or 0
        self.bio: str = data.get('bio') or ''
        self.pronouns: str = data.get('pronouns') or ''
        self.locale: str | None = data.get('locale')
        self.flags: int = data.get('flags') or 0
        self.nsfw_allowed: bool | None = data.get('nsfw_allowed')

    @property
    def premium(self) -> bool:
        return self.premium_type != 0

    async def edit(self, **kwargs):
        """
        See Also
        --------
        Client.edit_profile
        """
        return await self._client.edit_profile(**kwargs)

    def __repr__(self) -> str:
        return f'<ClientUser id="{self.id}" username="{self.username}">'


class Member:
    """
    A user inside a guild.

    Attributes
    ----------
    user : :class:`User` | None
        The user, when the payload carried one. Messages carry the author
        separately and a ``member`` block without it; the client joins the
        two, so on a :class:`Message` this is always set.
    guild_id : :class:`str` | None
    nick : :class:`str` | None
    display_name : :class:`str`
        Nickname, else the user's display name.
    roles : list[:class:`str`]
        Role ids.
    joined_at : :class:`datetime` | None
    premium_since : :class:`datetime` | None
        When the member started boosting, or None.
    pending : :class:`bool`
        Whether membership screening has not been passed yet.
    deaf : :class:`bool`
    mute : :class:`bool`
    avatar : :class:`str` | None
        Guild-specific avatar hash.
    banner : :class:`str` | None
    flags : :class:`int`
    communication_disabled_until : :class:`datetime` | None
        End of the current timeout, or None.
    """

    def __init__(self, client: Client, data: dict, guild_id: str | None = None,
                 user: User | None = None) -> None:
        self._client = client
        self._data = data
        self.guild_id: str | None = str(guild_id) if guild_id else (
            str(data['guild_id']) if data.get('guild_id') else None)
        if user is None and isinstance(data.get('user'), dict):
            user = User(client, data['user'])
        self.user: User | None = user
        self.nick: str | None = data.get('nick')
        self.roles: list[str] = [str(r) for r in data.get('roles') or []]
        self.joined_at: datetime | None = parse_timestamp(data.get('joined_at'))
        self.premium_since: datetime | None = parse_timestamp(data.get('premium_since'))
        self.pending: bool = bool(data.get('pending', False))
        self.deaf: bool = bool(data.get('deaf', False))
        self.mute: bool = bool(data.get('mute', False))
        self.avatar: str | None = data.get('avatar')
        self.banner: str | None = data.get('banner')
        self.flags: int = data.get('flags') or 0
        self.communication_disabled_until: datetime | None = parse_timestamp(
            data.get('communication_disabled_until'))

    @property
    def id(self) -> str | None:
        return self.user.id if self.user else None

    @property
    def display_name(self) -> str:
        if self.nick:
            return self.nick
        return self.user.display_name if self.user else ''

    @property
    def avatar_url(self) -> str | None:
        if self.avatar and self.guild_id and self.user:
            from .utils import cdn_url
            return cdn_url(
                f'guilds/{self.guild_id}/users/{self.user.id}/avatars/{self.avatar}',
                1024, None, self.avatar.startswith('a_'))
        return self.user.avatar_url if self.user else None

    @property
    def is_timed_out(self) -> bool:
        until = self.communication_disabled_until
        if until is None:
            return False
        from datetime import timezone
        return until > datetime.now(timezone.utc)

    async def kick(self, reason: str | None = None):
        """
        See Also
        --------
        Client.kick_member
        """
        return await self._client.kick_member(self.guild_id, self.id, reason=reason)

    async def ban(self, delete_message_seconds: int = 0, reason: str | None = None):
        """
        See Also
        --------
        Client.ban_member
        """
        return await self._client.ban_member(
            self.guild_id, self.id, delete_message_seconds, reason=reason)

    async def add_role(self, role_id: str):
        return await self._client.add_member_role(self.guild_id, self.id, role_id)

    async def remove_role(self, role_id: str):
        return await self._client.remove_member_role(self.guild_id, self.id, role_id)

    def __repr__(self) -> str:
        return f'<Member id="{self.id}" nick="{self.nick}" guild_id="{self.guild_id}">'

    def __eq__(self, other) -> bool:
        return (isinstance(other, Member) and self.id == other.id
                and self.guild_id == other.guild_id)

    def __ne__(self, other) -> bool:
        return not self == other


class Relationship:
    """
    A friend, a pending request, or a block.

    Attributes
    ----------
    id : :class:`str`
        The other user's id (Discord keys relationships by it).
    type : :class:`RelationshipType`
        1 friend, 2 blocked, 3 incoming request, 4 outgoing request.
    user : :class:`User` | None
        The other user. ``/users/@me/relationships`` embeds it; the gateway
        READY lists users separately and the client joins them.
    nickname : :class:`str` | None
        The private nickname set for this friend.
    since : :class:`datetime` | None
        When the friendship (or request) started.
    is_spam_request : :class:`bool`
    user_ignored : :class:`bool`
    """

    def __init__(self, client: Client, data: dict, user: User | None = None) -> None:
        self._client = client
        self._data = data
        self.id: str = str(data.get('id') or data.get('user_id'))
        try:
            self.type: RelationshipType | int = RelationshipType(data.get('type', 0))
        except ValueError:
            self.type = data.get('type', 0)
        if user is None and isinstance(data.get('user'), dict):
            user = User(client, data['user'])
        self.user: User | None = user
        self.nickname: str | None = data.get('nickname')
        self.since: datetime | None = parse_timestamp(data.get('since'))
        self.is_spam_request: bool = bool(data.get('is_spam_request', False))
        self.user_ignored: bool = bool(data.get('user_ignored', False))

    @property
    def user_id(self) -> str:
        return self.id

    @property
    def is_friend(self) -> bool:
        return self.type == RelationshipType.FRIEND

    @property
    def is_blocked(self) -> bool:
        return self.type == RelationshipType.BLOCKED

    @property
    def is_incoming_request(self) -> bool:
        return self.type == RelationshipType.INCOMING_REQUEST

    @property
    def is_outgoing_request(self) -> bool:
        return self.type == RelationshipType.OUTGOING_REQUEST

    async def accept(self):
        """Accepts an incoming friend request."""
        return await self._client.add_friend(self.id)

    async def remove(self):
        """Unfriends, cancels the request, or unblocks."""
        return await self._client.remove_friend(self.id)

    def __repr__(self) -> str:
        return f'<Relationship id="{self.id}" type={int(self.type)}>'

    def __eq__(self, other) -> bool:
        return isinstance(other, Relationship) and self.id == other.id

    def __ne__(self, other) -> bool:
        return not self == other


class Profile:
    """
    The full profile card of a user (``/users/{id}/profile``).

    Attributes
    ----------
    user : :class:`User`
    bio : :class:`str`
    pronouns : :class:`str`
    accent_color : :class:`int` | None
    theme_colors : list[:class:`int`] | None
    banner : :class:`str` | None
    premium_since : :class:`datetime` | None
    premium_type : :class:`int` | None
    premium_guild_since : :class:`datetime` | None
        When the user started boosting the guild given to the lookup.
    connected_accounts : list[:class:`dict`]
        Linked accounts (``type``, ``name``, ``id``, ``verified``).
    mutual_guilds : list[:class:`dict`]
        ``{'id': guild_id, 'nick': ...}`` for each guild you share.
    mutual_friends_count : :class:`int` | None
    guild_member : :class:`Member` | None
        The member object for the guild passed to the lookup.
    badges : list[:class:`dict`]
    """

    def __init__(self, client: Client, data: dict) -> None:
        self._client = client
        self._data = data
        self.user: User = User(client, data['user'])
        profile = data.get('user_profile') or {}
        self.bio: str = profile.get('bio') or data['user'].get('bio') or ''
        self.pronouns: str = profile.get('pronouns') or ''
        self.accent_color: int | None = profile.get('accent_color')
        self.theme_colors: list[int] | None = profile.get('theme_colors')
        self.banner: str | None = profile.get('banner') or data['user'].get('banner')
        self.premium_since: datetime | None = parse_timestamp(data.get('premium_since'))
        self.premium_type: int | None = data.get('premium_type')
        self.premium_guild_since: datetime | None = parse_timestamp(
            data.get('premium_guild_since'))
        self.connected_accounts: list[dict] = data.get('connected_accounts') or []
        self.mutual_guilds: list[dict] = data.get('mutual_guilds') or []
        self.mutual_friends_count: int | None = data.get('mutual_friends_count')
        self.badges: list[dict] = data.get('badges') or []
        self.legacy_username: str | None = data.get('legacy_username')
        member = data.get('guild_member')
        self.guild_member: Member | None = (
            Member(client, member, data.get('guild_member_profile', {}).get('guild_id'), self.user)
            if isinstance(member, dict) else None
        )

    @property
    def banner_url(self) -> str | None:
        return image_url('banners', self.user.id, self.banner)

    def __repr__(self) -> str:
        return f'<Profile user={self.user!r}>'
