from __future__ import annotations

import os
from datetime import datetime
from typing import TYPE_CHECKING

from .constants import DOMAIN, MessageFlags, MessageType
from .user import Member, User
from .utils import parse_timestamp, snowflake_time

if TYPE_CHECKING:
    from .channel import Channel
    from .client.client import Client
    from .utils import Result


class Attachment:
    """
    A file attached to a message.

    Attributes
    ----------
    id : :class:`str`
    filename : :class:`str`
    size : :class:`int`
        Bytes.
    url : :class:`str`
        Signed CDN URL. Discord signs attachment links and they expire after
        roughly a day, so download soon after fetching the message or fetch
        it again.
    proxy_url : :class:`str`
    content_type : :class:`str` | None
    width : :class:`int` | None
    height : :class:`int` | None
    description : :class:`str` | None
        Alt text.
    duration_secs : :class:`float` | None
        For voice messages.
    """

    def __init__(self, client: Client, data: dict) -> None:
        self._client = client
        self._data = data
        self.id: str = str(data['id'])
        self.filename: str = data.get('filename', '')
        self.size: int = data.get('size') or 0
        self.url: str = data.get('url', '')
        self.proxy_url: str = data.get('proxy_url', '')
        self.content_type: str | None = data.get('content_type')
        self.width: int | None = data.get('width')
        self.height: int | None = data.get('height')
        self.description: str | None = data.get('description')
        self.duration_secs: float | None = data.get('duration_secs')
        self.flags: int = data.get('flags') or 0

    @property
    def is_image(self) -> bool:
        return bool(self.content_type and self.content_type.startswith('image/'))

    @property
    def is_spoiler(self) -> bool:
        return self.filename.startswith('SPOILER_')

    async def read(self) -> bytes:
        """
        Downloads the file.

        Returns
        -------
        :class:`bytes`
        """
        return await self._client.download(self.url)

    async def save(self, path: str | None = None) -> str:
        """
        Downloads the file to `path` (a directory or a file name).

        Returns
        -------
        :class:`str`
            The path written.
        """
        data = await self.read()
        if path is None:
            path = self.filename
        elif os.path.isdir(path):
            path = os.path.join(path, self.filename)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def __repr__(self) -> str:
        return f'<Attachment id="{self.id}" filename="{self.filename}">'


class Embed:
    """
    A rich embed, as a thin wrapper over the raw dict.

    Attributes
    ----------
    type : :class:`str`
        ``rich``, ``image``, ``video``, ``gifv``, ``article``, ``link``...
    title, description, url : :class:`str` | None
    color : :class:`int` | None
    timestamp : :class:`datetime` | None
    footer, image, thumbnail, video, provider, author : :class:`dict` | None
    fields : list[:class:`dict`]
    """

    def __init__(self, data: dict) -> None:
        self._data = data
        self.type: str = data.get('type', 'rich')
        self.title: str | None = data.get('title')
        self.description: str | None = data.get('description')
        self.url: str | None = data.get('url')
        self.color: int | None = data.get('color')
        self.timestamp: datetime | None = parse_timestamp(data.get('timestamp'))
        self.footer: dict | None = data.get('footer')
        self.image: dict | None = data.get('image')
        self.thumbnail: dict | None = data.get('thumbnail')
        self.video: dict | None = data.get('video')
        self.provider: dict | None = data.get('provider')
        self.author: dict | None = data.get('author')
        self.fields: list[dict] = data.get('fields') or []

    def to_dict(self) -> dict:
        return dict(self._data)

    def __repr__(self) -> str:
        return f'<Embed type="{self.type}" title="{self.title}">'


class Reaction:
    """
    A reaction tally on a message.

    Attributes
    ----------
    emoji : :class:`dict`
        ``{'name': '👍', 'id': None}`` or ``{'name': 'AGI', 'id': '…'}``.
    count : :class:`int`
    me : :class:`bool`
        Whether the logged in account reacted.
    burst_count : :class:`int`
        Super reactions.
    """

    def __init__(self, client: Client, data: dict, message: Message) -> None:
        self._client = client
        self._message = message
        self.emoji: dict = data.get('emoji') or {}
        self.count: int = data.get('count') or 0
        self.me: bool = bool(data.get('me', False))
        details = data.get('count_details') or {}
        self.burst_count: int = details.get('burst') or 0
        self.me_burst: bool = bool(data.get('me_burst', False))

    @property
    def emoji_string(self) -> str:
        """The emoji in the form :func:`Client.add_reaction` accepts."""
        if self.emoji.get('id'):
            return f'{self.emoji.get("name")}:{self.emoji["id"]}'
        return self.emoji.get('name', '')

    @property
    def is_custom(self) -> bool:
        return bool(self.emoji.get('id'))

    async def get_users(self, limit: int = 100, after: str | None = None) -> list[User]:
        """
        Who reacted with this emoji.

        See Also
        --------
        Client.get_reactions
        """
        return await self._client.get_reactions(
            self._message.channel_id, self._message.id, self.emoji_string, limit, after)

    async def remove(self):
        """Removes the logged in account's reaction."""
        return await self._client.remove_reaction(
            self._message.channel_id, self._message.id, self.emoji_string)

    def __repr__(self) -> str:
        return f'<Reaction emoji="{self.emoji_string}" count={self.count}>'


class Poll:
    """
    A poll attached to a message.

    Attributes
    ----------
    question : :class:`str`
    answers : list[:class:`dict`]
        ``{'answer_id': 1, 'poll_media': {'text': ..., 'emoji': ...}}``.
    expiry : :class:`datetime` | None
    allow_multiselect : :class:`bool`
    is_finalized : :class:`bool`
    answer_counts : list[:class:`dict`]
        ``{'id': 1, 'count': 3, 'me_voted': False}`` per answer, once
        results are known.
    """

    def __init__(self, client: Client, data: dict, message: Message) -> None:
        self._client = client
        self._message = message
        self._data = data
        self.question: str = (data.get('question') or {}).get('text', '')
        self.answers: list[dict] = data.get('answers') or []
        self.expiry: datetime | None = parse_timestamp(data.get('expiry'))
        self.allow_multiselect: bool = bool(data.get('allow_multiselect', False))
        self.layout_type: int = data.get('layout_type') or 1
        results = data.get('results') or {}
        self.is_finalized: bool = bool(results.get('is_finalized', False))
        self.answer_counts: list[dict] = results.get('answer_counts') or []

    def answer_text(self, answer_id: int) -> str | None:
        for answer in self.answers:
            if answer.get('answer_id') == answer_id:
                return (answer.get('poll_media') or {}).get('text')
        return None

    async def vote(self, *answer_ids: int):
        """
        Casts (or replaces) the logged in account's vote.

        Pass no ids to retract the vote.

        See Also
        --------
        Client.vote_poll
        """
        return await self._client.vote_poll(
            self._message.channel_id, self._message.id, list(answer_ids))

    async def get_voters(self, answer_id: int, limit: int = 100,
                         after: str | None = None) -> list[User]:
        """
        See Also
        --------
        Client.get_poll_voters
        """
        return await self._client.get_poll_voters(
            self._message.channel_id, self._message.id, answer_id, limit, after)

    async def end(self):
        """Ends the poll early (only the poll's author can)."""
        return await self._client.end_poll(self._message.channel_id, self._message.id)

    def __repr__(self) -> str:
        return f'<Poll question="{self.question}" answers={len(self.answers)}>'


class MessageReference:
    """
    What a reply or forward points at.

    Attributes
    ----------
    message_id : :class:`str` | None
    channel_id : :class:`str` | None
    guild_id : :class:`str` | None
    type : :class:`int`
        0 reply, 1 forward.
    """

    def __init__(self, data: dict) -> None:
        self.message_id: str | None = str(data['message_id']) if data.get('message_id') else None
        self.channel_id: str | None = str(data['channel_id']) if data.get('channel_id') else None
        self.guild_id: str | None = str(data['guild_id']) if data.get('guild_id') else None
        self.type: int = data.get('type') or 0

    def to_dict(self) -> dict:
        d = {'type': self.type}
        if self.message_id:
            d['message_id'] = self.message_id
        if self.channel_id:
            d['channel_id'] = self.channel_id
        if self.guild_id:
            d['guild_id'] = self.guild_id
        return d

    def __repr__(self) -> str:
        return f'<MessageReference message_id="{self.message_id}" channel_id="{self.channel_id}">'


class Message:
    """
    A message in a channel, a DM or a thread.

    Attributes
    ----------
    id : :class:`str`
    channel_id : :class:`str`
    guild_id : :class:`str` | None
        None in DMs. The REST message endpoints omit it even in guilds; the
        gateway and search include it.
    author : :class:`User` | None
        None only on a partial ``MESSAGE_UPDATE`` (an embed resolving after
        the fact), which carries no author.
    member : :class:`Member` | None
        The author's guild membership (nickname, roles), when sent.
    content : :class:`str`
    timestamp : :class:`datetime`
    edited_timestamp : :class:`datetime` | None
    tts : :class:`bool`
    mention_everyone : :class:`bool`
    mentions : list[:class:`User`]
    mention_roles : list[:class:`str`]
    attachments : list[:class:`Attachment`]
    embeds : list[:class:`Embed`]
    reactions : list[:class:`Reaction`]
    pinned : :class:`bool`
    type : :class:`MessageType` | :class:`int`
    flags : :class:`int`
    nonce : :class:`str` | None
        Echo of the nonce the sender passed; see :func:`utils.generate_nonce`.
    message_reference : :class:`MessageReference` | None
    referenced_message : :class:`Message` | None
        The message replied to, inline, when Discord still has it.
    poll : :class:`Poll` | None
    sticker_items : list[:class:`dict`]
    components : list[:class:`dict`]
    thread : :class:`dict` | None
        The thread started from this message, when there is one.
    webhook_id : :class:`str` | None
    application_id : :class:`str` | None
    call : :class:`dict` | None
        For DM call messages: ``participants`` and ``ended_timestamp``.
    """

    def __init__(self, client: Client, data: dict) -> None:
        self._client = client
        self._data = data

        self.id: str = str(data['id'])
        self.channel_id: str = str(data['channel_id'])
        self.guild_id: str | None = str(data['guild_id']) if data.get('guild_id') else None
        author = data.get('author')
        self.author: User | None = User(client, author) if isinstance(author, dict) else None
        member = data.get('member')
        self.member: Member | None = (
            Member(client, member, self.guild_id, self.author)
            if isinstance(member, dict) else None
        )
        self.content: str = data.get('content') or ''
        self.timestamp: datetime | None = parse_timestamp(data.get('timestamp'))
        self.edited_timestamp: datetime | None = parse_timestamp(data.get('edited_timestamp'))
        self.tts: bool = bool(data.get('tts', False))
        self.mention_everyone: bool = bool(data.get('mention_everyone', False))
        self.mentions: list[User] = [
            User(client, u) for u in data.get('mentions') or [] if isinstance(u, dict)]
        self.mention_roles: list[str] = [str(r) for r in data.get('mention_roles') or []]
        self.attachments: list[Attachment] = [
            Attachment(client, a) for a in data.get('attachments') or []]
        self.embeds: list[Embed] = [Embed(e) for e in data.get('embeds') or []]
        self.reactions: list[Reaction] = [
            Reaction(client, r, self) for r in data.get('reactions') or []]
        self.pinned: bool = bool(data.get('pinned', False))
        raw_type = data.get('type', 0)
        try:
            self.type: MessageType | int = MessageType(raw_type)
        except ValueError:
            self.type = raw_type
        self.flags: int = data.get('flags') or 0
        self.nonce: str | None = str(data['nonce']) if data.get('nonce') is not None else None
        ref = data.get('message_reference')
        self.message_reference: MessageReference | None = (
            MessageReference(ref) if isinstance(ref, dict) else None)
        referenced = data.get('referenced_message')
        self.referenced_message: Message | None = (
            Message(client, referenced) if isinstance(referenced, dict) else None)
        poll = data.get('poll')
        self.poll: Poll | None = Poll(client, poll, self) if isinstance(poll, dict) else None
        self.sticker_items: list[dict] = data.get('sticker_items') or []
        self.components: list[dict] = data.get('components') or []
        self.thread: dict | None = data.get('thread')
        self.webhook_id: str | None = data.get('webhook_id')
        self.application_id: str | None = data.get('application_id')
        self.call: dict | None = data.get('call')
        self.position: int | None = data.get('position')
        self.channel_type: int | None = data.get('channel_type')

    @property
    def created_at(self) -> datetime:
        return snowflake_time(self.id)

    @property
    def url(self) -> str:
        """The jump link, ``https://discord.com/channels/{guild|@me}/{channel}/{message}``."""
        where = self.guild_id or '@me'
        return f'https://{DOMAIN}/channels/{where}/{self.channel_id}/{self.id}'

    jump_url = url

    @property
    def is_reply(self) -> bool:
        return self.type == MessageType.REPLY

    @property
    def is_edited(self) -> bool:
        return self.edited_timestamp is not None

    @property
    def edited_at(self) -> datetime | None:
        """Alias of :attr:`edited_timestamp`."""
        return self.edited_timestamp

    @property
    def is_system(self) -> bool:
        """System messages (joins, pins, boosts) cannot be replied to or edited."""
        return self.type not in (
            MessageType.DEFAULT, MessageType.REPLY,
            MessageType.CHAT_INPUT_COMMAND, MessageType.CONTEXT_MENU_COMMAND,
            MessageType.THREAD_STARTER_MESSAGE
        )

    @property
    def is_dm(self) -> bool:
        return self.guild_id is None

    @property
    def has_thread(self) -> bool:
        return bool(self.flags & MessageFlags.HAS_THREAD) or self.thread is not None

    @property
    def mentioned_ids(self) -> list[str]:
        return [u.id for u in self.mentions]

    def mentions_user(self, user_id: str) -> bool:
        return str(user_id) in self.mentioned_ids

    async def reply(self, content: str | None = None, mention_author: bool = True,
                    **kwargs) -> Message:
        """
        Replies to this message.

        Parameters
        ----------
        content : :class:`str`
        mention_author : :class:`bool`, default=True
            Whether the reply pings the author.
        **kwargs
            Forwarded to :func:`Client.send_message` (``files``, ``tts``...).

        Returns
        -------
        :class:`Message`
        """
        return await self._client.send_message(
            self.channel_id, content, reply_to=self, mention_author=mention_author,
            **kwargs)

    async def edit(self, content: str | None = None, **kwargs) -> Message:
        """
        Edits this message (yours only).

        Like the web client, editing a reply suppresses the reply ping unless
        the referenced author is already mentioned, and adding files keeps
        the existing attachments unless `attachments` is passed explicitly.

        See Also
        --------
        Client.edit_message
        """
        if 'allowed_mentions' not in kwargs and self.type == MessageType.REPLY:
            referenced = self.referenced_message
            if (referenced is not None and referenced.author is not None
                    and referenced.author.id not in self.mentioned_ids):
                kwargs['allowed_mentions'] = {
                    'parse': ['users', 'roles', 'everyone'], 'replied_user': False}
        if kwargs.get('files') and 'attachments' not in kwargs:
            kwargs['attachments'] = [{'id': a.id} for a in self.attachments]
        return await self._client.edit_message(self.channel_id, self.id, content, **kwargs)

    async def suppress_embeds(self, suppress: bool = True) -> Message:
        """
        Toggles the embeds of this message (the web client's "Suppress
        embeds" action).
        """
        flags = self.flags
        if suppress:
            flags |= MessageFlags.SUPPRESS_EMBEDS
        else:
            flags &= ~MessageFlags.SUPPRESS_EMBEDS
        return await self.edit(flags=flags)

    async def delete(self):
        """
        See Also
        --------
        Client.delete_message
        """
        return await self._client.delete_message(self.channel_id, self.id)

    async def add_reaction(self, emoji: str, burst: bool = False):
        """
        See Also
        --------
        Client.add_reaction
        """
        return await self._client.add_reaction(self.channel_id, self.id, emoji, burst)

    async def remove_reaction(self, emoji: str, user_id: str | None = None):
        """
        See Also
        --------
        Client.remove_reaction
        """
        return await self._client.remove_reaction(self.channel_id, self.id, emoji, user_id)

    async def get_reactions(self, emoji: str, limit: int = 100,
                            after: str | None = None) -> list[User]:
        return await self._client.get_reactions(self.channel_id, self.id, emoji, limit, after)

    async def pin(self):
        return await self._client.pin_message(self.channel_id, self.id)

    async def unpin(self):
        return await self._client.unpin_message(self.channel_id, self.id)

    async def ack(self):
        """
        Marks the channel as read up to this message.

        See Also
        --------
        Client.ack_message
        """
        return await self._client.ack_message(self.channel_id, self.id)

    async def create_thread(self, name: str, auto_archive_duration: int = 1440) -> Channel:
        """
        See Also
        --------
        Client.create_thread
        """
        return await self._client.create_thread(
            self.channel_id, name, message_id=self.id,
            auto_archive_duration=auto_archive_duration)

    async def fetch_channel(self) -> Channel:
        return await self._client.get_channel(self.channel_id)

    async def download_attachments(self, directory: str = '.') -> list[str]:
        """
        Saves every attachment into `directory`.

        Returns
        -------
        list[:class:`str`]
            Paths written.
        """
        return [await a.save(directory) for a in self.attachments]

    def __repr__(self) -> str:
        return f'<Message id="{self.id}" channel_id="{self.channel_id}">'

    def __eq__(self, other) -> bool:
        return isinstance(other, Message) and self.id == other.id

    def __ne__(self, other) -> bool:
        return not self == other

    def __hash__(self) -> int:
        return hash(self.id)
