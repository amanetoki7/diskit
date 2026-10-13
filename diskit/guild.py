from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from .channel import Channel, channel_from_data
from .utils import cdn_url, image_url, parse_timestamp, snowflake_time

if TYPE_CHECKING:
    from .client.client import Client
    from .user import Member, User
    from .message import Message
    from .utils import Result


class Role:
    """
    A guild role.

    Attributes
    ----------
    id : :class:`str`
    guild_id : :class:`str` | None
    name : :class:`str`
    color : :class:`int`
    hoist : :class:`bool`
    position : :class:`int`
    permissions : :class:`int`
        Bitfield (Discord sends it as a string; it is parsed here).
    managed, mentionable : :class:`bool`
    icon : :class:`str` | None
    unicode_emoji : :class:`str` | None
    flags : :class:`int`
    """

    def __init__(self, client: Client, data: dict, guild_id: str | None = None) -> None:
        self._client = client
        self._data = data
        self.id: str = str(data['id'])
        self.guild_id: str | None = str(guild_id) if guild_id else None
        self.name: str = data.get('name', '')
        self.color: int = data.get('color') or 0
        self.hoist: bool = bool(data.get('hoist', False))
        self.position: int = data.get('position') or 0
        try:
            self.permissions: int = int(data.get('permissions') or 0)
        except (TypeError, ValueError):
            self.permissions = 0
        self.managed: bool = bool(data.get('managed', False))
        self.mentionable: bool = bool(data.get('mentionable', False))
        self.icon: str | None = data.get('icon')
        self.unicode_emoji: str | None = data.get('unicode_emoji')
        self.flags: int = data.get('flags') or 0
        self.tags: dict = data.get('tags') or {}

    @property
    def mention(self) -> str:
        return f'<@&{self.id}>'

    @property
    def is_everyone(self) -> bool:
        return self.id == self.guild_id

    @property
    def icon_url(self) -> str | None:
        if self.icon:
            return cdn_url(f'role-icons/{self.id}/{self.icon}', 256)
        return None

    def __repr__(self) -> str:
        return f'<Role id="{self.id}" name="{self.name}">'

    def __eq__(self, other) -> bool:
        return isinstance(other, Role) and self.id == other.id

    def __ne__(self, other) -> bool:
        return not self == other


class Emoji:
    """
    A custom emoji.

    Attributes
    ----------
    id : :class:`str`
    name : :class:`str`
    animated : :class:`bool`
    guild_id : :class:`str` | None
    roles : list[:class:`str`]
    managed, available, require_colons : :class:`bool`
    url : :class:`str`
    """

    def __init__(self, client: Client, data: dict, guild_id: str | None = None) -> None:
        self._client = client
        self._data = data
        self.id: str = str(data['id'])
        self.name: str = data.get('name', '')
        self.animated: bool = bool(data.get('animated', False))
        self.guild_id: str | None = str(guild_id) if guild_id else None
        self.roles: list[str] = [str(r) for r in data.get('roles') or []]
        self.managed: bool = bool(data.get('managed', False))
        self.available: bool = bool(data.get('available', True))
        self.require_colons: bool = bool(data.get('require_colons', True))

    @property
    def url(self) -> str:
        return cdn_url(f'emojis/{self.id}', None, 'gif' if self.animated else 'png')

    @property
    def reaction_string(self) -> str:
        """The form :func:`Client.add_reaction` accepts."""
        return f'{self.name}:{self.id}'

    def __str__(self) -> str:
        prefix = 'a' if self.animated else ''
        return f'<{prefix}:{self.name}:{self.id}>'

    def __repr__(self) -> str:
        return f'<Emoji id="{self.id}" name="{self.name}" animated={self.animated}>'

    def __eq__(self, other) -> bool:
        return isinstance(other, Emoji) and self.id == other.id

    def __ne__(self, other) -> bool:
        return not self == other


class Sticker:
    """
    A sticker.

    Attributes
    ----------
    id, name : :class:`str`
    description, tags : :class:`str` | None
    format_type : :class:`int`
        1 PNG, 2 APNG, 3 Lottie, 4 GIF.
    guild_id : :class:`str` | None
    available : :class:`bool`
    url : :class:`str`
    """

    def __init__(self, client: Client, data: dict) -> None:
        self._client = client
        self._data = data
        self.id: str = str(data['id'])
        self.name: str = data.get('name', '')
        self.description: str | None = data.get('description')
        self.tags: str | None = data.get('tags')
        self.format_type: int = data.get('format_type') or 1
        self.type: int = data.get('type') or 2
        self.guild_id: str | None = str(data['guild_id']) if data.get('guild_id') else None
        self.available: bool = bool(data.get('available', True))

    @property
    def url(self) -> str:
        ext = {1: 'png', 2: 'png', 3: 'json', 4: 'gif'}.get(self.format_type, 'png')
        if ext == 'gif':
            return f'https://media.discordapp.net/stickers/{self.id}.gif'
        return cdn_url(f'stickers/{self.id}', None, ext)

    def __repr__(self) -> str:
        return f'<Sticker id="{self.id}" name="{self.name}">'


class Guild:
    """
    A guild ("server").

    Built from any of the three shapes Discord uses: ``/users/@me/guilds``
    (partial: name, icon, your permissions, counts), ``/guilds/{id}`` (full)
    and the gateway READY / GUILD_CREATE (full, with the properties nested
    under ``properties`` and the channels, roles and emojis inline).

    Attributes
    ----------
    id : :class:`str`
    name : :class:`str`
    icon, splash, banner, discovery_splash : :class:`str` | None
    description : :class:`str` | None
    owner_id : :class:`str` | None
    owner : :class:`bool` | None
        Whether the logged in account owns it (``/users/@me/guilds`` only).
    permissions : :class:`int` | None
        Your permission bitfield (``/users/@me/guilds`` only).
    features : list[:class:`str`]
    member_count : :class:`int` | None
        Exact when the gateway sent it, else :attr:`approximate_member_count`.
    approximate_member_count, approximate_presence_count : :class:`int` | None
    premium_tier, premium_subscription_count : :class:`int`
    preferred_locale : :class:`str` | None
    verification_level, nsfw_level, explicit_content_filter, mfa_level : :class:`int`
    vanity_url_code : :class:`str` | None
    system_channel_id, rules_channel_id, afk_channel_id, public_updates_channel_id : :class:`str` | None
    afk_timeout : :class:`int` | None
    max_members : :class:`int` | None
    roles : list[:class:`Role`]
    emojis : list[:class:`Emoji`]
    stickers : list[:class:`Sticker`]
    channels : list[:class:`Channel`]
        Only the gateway sends channels inline; otherwise fetch them with
        :func:`get_channels`.
    threads : list[:class:`Channel`]
    joined_at : :class:`datetime` | None
    large, unavailable : :class:`bool`
    """

    def __init__(self, client: Client, data: dict) -> None:
        self._client = client
        self._data = data
        props = data.get('properties') if isinstance(data.get('properties'), dict) else data

        self.id: str = str(data.get('id') or props.get('id'))
        self.name: str = props.get('name', '')
        self.icon: str | None = props.get('icon')
        self.splash: str | None = props.get('splash')
        self.banner: str | None = props.get('banner')
        self.discovery_splash: str | None = props.get('discovery_splash')
        self.description: str | None = props.get('description')
        self.owner_id: str | None = str(props['owner_id']) if props.get('owner_id') else None
        self.owner: bool | None = data.get('owner')
        perms = data.get('permissions')
        try:
            self.permissions: int | None = int(perms) if perms is not None else None
        except (TypeError, ValueError):
            self.permissions = None
        self.features: list[str] = props.get('features') or []
        self.approximate_member_count: int | None = data.get('approximate_member_count')
        self.approximate_presence_count: int | None = data.get('approximate_presence_count')
        self.member_count: int | None = data.get('member_count') or self.approximate_member_count
        self.premium_tier: int = props.get('premium_tier') or 0
        self.premium_subscription_count: int = data.get('premium_subscription_count') or 0
        self.preferred_locale: str | None = props.get('preferred_locale')
        self.verification_level: int = props.get('verification_level') or 0
        self.nsfw_level: int = props.get('nsfw_level') or 0
        self.nsfw: bool = bool(props.get('nsfw', False))
        self.explicit_content_filter: int = props.get('explicit_content_filter') or 0
        self.mfa_level: int = props.get('mfa_level') or 0
        self.vanity_url_code: str | None = props.get('vanity_url_code')
        self.system_channel_id: str | None = (
            str(props['system_channel_id']) if props.get('system_channel_id') else None)
        self.rules_channel_id: str | None = (
            str(props['rules_channel_id']) if props.get('rules_channel_id') else None)
        self.afk_channel_id: str | None = (
            str(props['afk_channel_id']) if props.get('afk_channel_id') else None)
        self.public_updates_channel_id: str | None = (
            str(props['public_updates_channel_id']) if props.get('public_updates_channel_id') else None)
        self.afk_timeout: int | None = props.get('afk_timeout')
        self.max_members: int | None = props.get('max_members')
        self.roles: list[Role] = [
            Role(client, r, self.id) for r in data.get('roles') or [] if isinstance(r, dict)]
        self.emojis: list[Emoji] = [
            Emoji(client, e, self.id) for e in data.get('emojis') or [] if isinstance(e, dict)]
        self.stickers: list[Sticker] = [
            Sticker(client, s) for s in data.get('stickers') or [] if isinstance(s, dict)]
        self.channels: list[Channel] = [
            channel_from_data(client, {**c, 'guild_id': self.id})
            for c in data.get('channels') or [] if isinstance(c, dict)]
        self.threads: list[Channel] = [
            channel_from_data(client, {**t, 'guild_id': self.id})
            for t in data.get('threads') or [] if isinstance(t, dict)]
        self.joined_at: datetime | None = parse_timestamp(data.get('joined_at'))
        self.large: bool = bool(data.get('large', False))
        self.unavailable: bool = bool(data.get('unavailable', False))
        self.profile: dict | None = props.get('profile')

    @property
    def created_at(self) -> datetime:
        return snowflake_time(self.id)

    @property
    def icon_url(self) -> str | None:
        return image_url('icons', self.id, self.icon)

    @property
    def banner_url(self) -> str | None:
        return image_url('banners', self.id, self.banner)

    @property
    def splash_url(self) -> str | None:
        return image_url('splashes', self.id, self.splash)

    @property
    def tag(self) -> str | None:
        """The guild tag members can wear, when the guild has one."""
        return (self.profile or {}).get('tag')

    @property
    def text_channels(self) -> list[Channel]:
        # Voice channels accept messages too (is_text), but nobody means
        # them when asking for the text channels.
        return [c for c in self.channels if c.is_text and not c.is_thread and not c.is_voice]

    @property
    def voice_channels(self) -> list[Channel]:
        return [c for c in self.channels if c.is_voice]

    @property
    def categories(self) -> list[Channel]:
        return [c for c in self.channels if c.is_category]

    def get_channel(self, channel_id: str) -> Channel | None:
        """A channel from the inline list, or None (does not fetch)."""
        channel_id = str(channel_id)
        for c in self.channels:
            if c.id == channel_id:
                return c
        return None

    def get_role(self, role_id: str) -> Role | None:
        role_id = str(role_id)
        for r in self.roles:
            if r.id == role_id:
                return r
        return None

    async def get_channels(self) -> list[Channel]:
        """
        Fetches the channel list and caches it on :attr:`channels`.

        See Also
        --------
        Client.get_guild_channels
        """
        self.channels = await self._client.get_guild_channels(self.id)
        return self.channels

    async def get_roles(self) -> list[Role]:
        self.roles = await self._client.get_guild_roles(self.id)
        return self.roles

    async def get_emojis(self) -> list[Emoji]:
        self.emojis = await self._client.get_guild_emojis(self.id)
        return self.emojis

    async def get_member(self, user_id: str) -> Member:
        return await self._client.get_member(self.id, user_id)

    async def search_members(self, query: str, limit: int = 10) -> list[Member]:
        return await self._client.search_members(self.id, query, limit)

    async def search(self, content: str | None = None, **kwargs) -> Result[Message]:
        """
        Searches messages across the guild.

        See Also
        --------
        Client.search_messages
        """
        return await self._client.search_messages(guild_id=self.id, content=content, **kwargs)

    async def leave(self):
        """
        See Also
        --------
        Client.leave_guild
        """
        return await self._client.leave_guild(self.id)

    async def edit_nick(self, nick: str | None) -> Member:
        """Changes your own nickname here (None clears it)."""
        return await self._client.edit_my_nick(self.id, nick)

    async def get_invites(self) -> list:
        return await self._client.get_guild_invites(self.id)

    async def get_active_threads(self) -> list[Channel]:
        return await self._client.get_active_threads(self.id)

    def __repr__(self) -> str:
        return f'<Guild id="{self.id}" name="{self.name}">'

    def __eq__(self, other) -> bool:
        return isinstance(other, Guild) and self.id == other.id

    def __ne__(self, other) -> bool:
        return not self == other

    def __hash__(self) -> int:
        return hash(self.id)
