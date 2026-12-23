"""
The export-side view of Discord's objects, parsed straight from the API
JSON the way DiscordChatExporter's ``Data`` records do it, so the writers
can produce the same files (same ``type`` names, same user naming, same
file-size text).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..constants import CDN_BASE
from ..utils import parse_timestamp, shortcode_for

_MESSAGE_KIND_NAMES = {
    0: 'Default', 1: 'RecipientAdd', 2: 'RecipientRemove', 3: 'Call', 4: 'ChannelNameChange',
    5: 'ChannelIconChange', 6: 'ChannelPinnedMessage', 7: 'GuildMemberJoin', 18: 'ThreadCreated',
    19: 'Reply', 21: 'ThreadStarterMessage', 46: 'PollResult',
}

TWEMOJI_BASE = 'https://cdn.jsdelivr.net/gh/twitter/twemoji@latest/assets/svg'


def _ts(value) -> datetime | None:
    return parse_timestamp(value) if isinstance(value, str) else None


def file_size_text(size_bytes: int) -> str:
    """``1.5 MB`` the way DCE prints a FileSize (1024-based, two decimals at most)."""
    units = ['bytes', 'KB', 'MB', 'GB', 'TB']
    value = float(size_bytes)
    unit = 0
    while value >= 1024 and unit < len(units) - 1:
        value /= 1024
        unit += 1
    text = f'{value:.2f}'.rstrip('0').rstrip('.')
    return f'{text} {units[unit]}'


def twemoji_url(emoji: str) -> str:
    """The twemoji SVG for a unicode emoji, named the way twemoji names files."""
    chars = list(emoji)
    if '‍' not in emoji:
        chars = [c for c in chars if c != '️']
    return f'{TWEMOJI_BASE}/{"-".join(f"{ord(c):x}" for c in chars)}.svg'


@dataclass
class ExportUser:
    id: str
    is_bot: bool
    discriminator: int | None
    name: str
    display_name: str
    avatar_url: str

    @property
    def discriminator_formatted(self) -> str:
        return f'{self.discriminator:04d}' if self.discriminator is not None else '0000'

    @property
    def full_name(self) -> str:
        """The unique identity: ``name#1234`` for legacy accounts, the username otherwise."""
        return f'{self.name}#{self.discriminator_formatted}' if self.discriminator is not None else self.name

    @classmethod
    def from_data(cls, data: dict) -> ExportUser:
        user_id = str(data['id'])
        raw_disc = data.get('discriminator')
        discriminator = int(raw_disc) if raw_disc and str(raw_disc).isdigit() and int(raw_disc) != 0 else None
        name = data.get('username') or '?'
        display_name = data.get('global_name') or name
        avatar = data.get('avatar')
        if avatar:
            ext = 'gif' if str(avatar).startswith('a_') else 'png'
            avatar_url = f'{CDN_BASE}/avatars/{user_id}/{avatar}.{ext}?size=512'
        else:
            index = discriminator % 5 if discriminator is not None else (int(user_id) >> 22) % 6
            avatar_url = f'{CDN_BASE}/embed/avatars/{index}.png'
        return cls(user_id, bool(data.get('bot', False)), discriminator, name, display_name, avatar_url)


@dataclass
class ExportMember:
    user: ExportUser
    display_name: str | None
    avatar_url: str | None
    role_ids: list[str]

    @property
    def id(self) -> str:
        return self.user.id

    @classmethod
    def fallback(cls, user: ExportUser) -> ExportMember:
        return cls(user, None, None, [])

    @classmethod
    def from_data(cls, data: dict, guild_id: str | None = None,
                  user: ExportUser | None = None) -> ExportMember:
        if user is None:
            user = ExportUser.from_data(data['user'])
        avatar = data.get('avatar')
        avatar_url = None
        if avatar and guild_id:
            ext = 'gif' if str(avatar).startswith('a_') else 'png'
            avatar_url = f'{CDN_BASE}/guilds/{guild_id}/users/{user.id}/avatars/{avatar}.{ext}?size=512'
        return cls(user, data.get('nick') or None, avatar_url, [str(r) for r in data.get('roles') or []])


@dataclass
class ExportRole:
    id: str
    name: str
    position: int
    color: int | None

    @property
    def color_hex(self) -> str | None:
        return f'#{self.color:06X}' if self.color else None

    @property
    def color_rgb(self) -> tuple[int, int, int] | None:
        if not self.color:
            return None
        return (self.color >> 16) & 0xFF, (self.color >> 8) & 0xFF, self.color & 0xFF

    @classmethod
    def from_data(cls, data: dict) -> ExportRole:
        color = data.get('color') or 0
        return cls(str(data['id']), data.get('name', ''), int(data.get('position') or 0),
                   int(color) if color else None)


@dataclass
class ExportEmoji:
    id: str | None
    name: str
    is_animated: bool = False

    @property
    def is_custom(self) -> bool:
        return self.id is not None

    @property
    def code(self) -> str:
        """``LUL`` for a custom emoji, the shortcode (``slight_smile``) for a standard one."""
        if self.id is not None:
            return self.name
        return shortcode_for(self.name) or self.name

    @property
    def image_url(self) -> str:
        if self.id is not None:
            return f'{CDN_BASE}/emojis/{self.id}.{"gif" if self.is_animated else "png"}'
        return twemoji_url(self.name)

    @classmethod
    def from_data(cls, data: dict) -> ExportEmoji:
        raw_id = data.get('id')
        return cls(str(raw_id) if raw_id else None, data.get('name') or 'Unknown Emoji',
                   bool(data.get('animated', False)))


@dataclass
class ExportAttachment:
    id: str
    url: str
    file_name: str
    description: str | None
    width: int | None
    height: int | None
    size_bytes: int

    @property
    def file_extension(self) -> str:
        return os.path.splitext(self.file_name)[1].lower()

    @property
    def is_image(self) -> bool:
        return self.file_extension in ('.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp')

    @property
    def is_video(self) -> bool:
        return self.file_extension in ('.gifv', '.mp4', '.webm', '.mov')

    @property
    def is_audio(self) -> bool:
        return self.file_extension in ('.mp3', '.wav', '.ogg', '.flac', '.m4a')

    @property
    def is_spoiler(self) -> bool:
        return self.file_name.startswith('SPOILER_')

    @property
    def size_text(self) -> str:
        return file_size_text(self.size_bytes)

    @classmethod
    def from_data(cls, data: dict) -> ExportAttachment:
        return cls(str(data['id']), data.get('url', ''), data.get('filename', ''),
                   data.get('description') or None, data.get('width'), data.get('height'),
                   int(data.get('size') or 0))


@dataclass
class EmbedImage:
    url: str | None
    proxy_url: str | None
    width: int | None
    height: int | None

    @classmethod
    def from_data(cls, data: dict) -> EmbedImage:
        return cls(data.get('url') or None, data.get('proxy_url') or None,
                   data.get('width'), data.get('height'))


@dataclass
class EmbedAuthor:
    name: str | None
    url: str | None
    icon_url: str | None
    icon_proxy_url: str | None

    @classmethod
    def from_data(cls, data: dict) -> EmbedAuthor:
        return cls(data.get('name'), data.get('url') or None, data.get('icon_url') or None,
                   data.get('proxy_icon_url') or None)


@dataclass
class EmbedFooter:
    text: str
    icon_url: str | None
    icon_proxy_url: str | None

    @classmethod
    def from_data(cls, data: dict) -> EmbedFooter:
        return cls(data.get('text') or '', data.get('icon_url') or None, data.get('proxy_icon_url') or None)


@dataclass
class EmbedField:
    name: str
    value: str
    is_inline: bool

    @classmethod
    def from_data(cls, data: dict) -> EmbedField:
        return cls(data.get('name') or '', data.get('value') or '', bool(data.get('inline', False)))


@dataclass
class ExportEmbed:
    title: str | None
    kind: str
    url: str | None
    timestamp: datetime | None
    color: int | None
    author: EmbedAuthor | None
    description: str | None
    fields: list[EmbedField]
    thumbnail: EmbedImage | None
    images: list[EmbedImage]
    video: EmbedImage | None
    footer: EmbedFooter | None

    @property
    def image(self) -> EmbedImage | None:
        return self.images[0] if self.images else None

    @property
    def color_rgb(self) -> tuple[int, int, int] | None:
        if self.color is None:
            return None
        return (self.color >> 16) & 0xFF, (self.color >> 8) & 0xFF, self.color & 0xFF

    @property
    def color_hex(self) -> str | None:
        return f'#{self.color:06X}' if self.color is not None else None

    @classmethod
    def from_data(cls, data: dict) -> ExportEmbed:
        kind = (data.get('type') or 'rich').replace('_', '').lower()
        return cls(
            title=data.get('title'),
            kind=kind,
            url=data.get('url') or None,
            timestamp=_ts(data.get('timestamp')),
            color=data.get('color') if data.get('color') is not None else None,
            author=EmbedAuthor.from_data(data['author']) if isinstance(data.get('author'), dict) else None,
            description=data.get('description'),
            fields=[EmbedField.from_data(f) for f in data.get('fields') or [] if isinstance(f, dict)],
            thumbnail=EmbedImage.from_data(data['thumbnail']) if isinstance(data.get('thumbnail'), dict) else None,
            images=[EmbedImage.from_data(data['image'])] if isinstance(data.get('image'), dict) else [],
            video=EmbedImage.from_data(data['video']) if isinstance(data.get('video'), dict) else None,
            footer=EmbedFooter.from_data(data['footer']) if isinstance(data.get('footer'), dict) else None,
        )


def normalize_embeds(embeds: list[ExportEmbed]) -> list[ExportEmbed]:
    """
    Merges the extra image-only embeds Discord sends for multi-image
    tweets into the first one, as the client (and DCE) render them.
    """
    if len(embeds) <= 1:
        return embeds
    out: list[ExportEmbed] = []
    i = 0
    while i < len(embeds):
        embed = embeds[i]
        if embed.url and '://twitter.com/' in embed.url.lower():
            trailing = []
            j = i + 1
            while j < len(embeds):
                e = embeds[j]
                if (e.url == embed.url and e.timestamp is None and e.author is None and e.color is None
                        and not e.description and not e.fields and len(e.images) == 1 and e.footer is None):
                    trailing.append(e)
                    j += 1
                else:
                    break
            if trailing:
                merged = ExportEmbed(**{**embed.__dict__})
                merged.images = embed.images + [img for e in trailing for img in e.images]
                out.append(merged)
                i = j
                continue
        out.append(embed)
        i += 1
    return out


@dataclass
class ExportSticker:
    id: str
    name: str
    format: int

    @property
    def format_name(self) -> str:
        return {1: 'Png', 2: 'Apng', 3: 'Lottie', 4: 'Gif'}.get(self.format, str(self.format))

    @property
    def is_image(self) -> bool:
        return self.format != 3

    @property
    def source_url(self) -> str:
        if self.format == 4:
            return f'https://media.discordapp.net/stickers/{self.id}.gif'
        ext = 'json' if self.format == 3 else 'png'
        return f'{CDN_BASE}/stickers/{self.id}.{ext}'

    @classmethod
    def from_data(cls, data: dict) -> ExportSticker:
        return cls(str(data['id']), data.get('name', ''), int(data.get('format_type') or 1))


@dataclass
class ExportReaction:
    emoji: ExportEmoji
    count: int

    @classmethod
    def from_data(cls, data: dict) -> ExportReaction:
        return cls(ExportEmoji.from_data(data.get('emoji') or {}), int(data.get('count') or 0))


@dataclass
class ExportReference:
    kind: int
    message_id: str | None
    channel_id: str | None
    guild_id: str | None

    @property
    def kind_name(self) -> str:
        return {0: 'Default', 1: 'Forward'}.get(self.kind, str(self.kind))

    @classmethod
    def from_data(cls, data: dict) -> ExportReference:
        return cls(int(data.get('type') or 0),
                   str(data['message_id']) if data.get('message_id') else None,
                   str(data['channel_id']) if data.get('channel_id') else None,
                   str(data['guild_id']) if data.get('guild_id') else None)


@dataclass
class ExportSnapshot:
    timestamp: datetime | None
    edited_timestamp: datetime | None
    content: str
    attachments: list[ExportAttachment]
    embeds: list[ExportEmbed]
    stickers: list[ExportSticker]

    @classmethod
    def from_data(cls, data: dict) -> ExportSnapshot:
        return cls(_ts(data.get('timestamp')), _ts(data.get('edited_timestamp')), data.get('content') or '',
                   [ExportAttachment.from_data(a) for a in data.get('attachments') or []],
                   [ExportEmbed.from_data(e) for e in data.get('embeds') or []],
                   [ExportSticker.from_data(s) for s in data.get('sticker_items') or []])


@dataclass
class ExportInteraction:
    id: str
    name: str
    user: ExportUser

    @classmethod
    def from_data(cls, data: dict) -> ExportInteraction:
        return cls(str(data['id']), data.get('name') or '', ExportUser.from_data(data['user']))


@dataclass
class ExportPollAnswer:
    id: int
    text: str
    emoji: ExportEmoji | None


@dataclass
class ExportPoll:
    question: str
    answers: list[ExportPollAnswer]
    expires_at: datetime | None
    allows_multiple_answers: bool
    is_finalized: bool | None
    counts: dict[int, tuple[int, bool]]   # answer id -> (count, me_voted)

    @property
    def has_results(self) -> bool:
        return self.is_finalized is not None

    @property
    def total_votes(self) -> int:
        return sum(c for c, _ in self.counts.values())

    @property
    def winning_count(self) -> int:
        return max((c for c, _ in self.counts.values()), default=0)

    @classmethod
    def from_data(cls, data: dict) -> ExportPoll:
        answers = []
        for a in data.get('answers') or []:
            media = a.get('poll_media') or {}
            emoji = ExportEmoji.from_data(media['emoji']) if isinstance(media.get('emoji'), dict) else None
            answers.append(ExportPollAnswer(int(a.get('answer_id') or 0), media.get('text') or '', emoji))
        results = data.get('results')
        counts: dict[int, tuple[int, bool]] = {}
        finalized = None
        if isinstance(results, dict):
            finalized = bool(results.get('is_finalized', False))
            for c in results.get('answer_counts') or []:
                counts[int(c.get('id') or 0)] = (int(c.get('count') or 0), bool(c.get('me_voted', False)))
        return cls((data.get('question') or {}).get('text') or '', answers, _ts(data.get('expiry')),
                   bool(data.get('allow_multiselect', False)), finalized, counts)


@dataclass
class ExportMessage:
    id: str
    kind: int
    flags: int
    author: ExportUser
    timestamp: datetime
    edited_timestamp: datetime | None
    call_ended_timestamp: datetime | None
    is_pinned: bool
    content: str
    attachments: list[ExportAttachment]
    embeds: list[ExportEmbed]
    stickers: list[ExportSticker]
    reactions: list[ExportReaction]
    mentioned_users: list[ExportUser]
    reference: ExportReference | None
    referenced_message: ExportMessage | None
    forwarded_message: ExportSnapshot | None
    interaction: ExportInteraction | None
    poll: ExportPoll | None
    data: dict = field(default_factory=dict, repr=False)

    @property
    def kind_name(self) -> str:
        return _MESSAGE_KIND_NAMES.get(self.kind, str(self.kind))

    @property
    def is_empty(self) -> bool:
        return (not self.content.strip() and not self.attachments and not self.embeds
                and not self.stickers and self.poll is None)

    @property
    def is_system_notification(self) -> bool:
        return 1 <= self.kind <= 18 or self.kind == 46

    @property
    def is_reply(self) -> bool:
        return self.kind == 19

    @property
    def is_reply_like(self) -> bool:
        return self.is_reply or self.interaction is not None

    @property
    def is_forwarded(self) -> bool:
        return self.reference is not None and self.reference.kind == 1

    @property
    def is_crosspost(self) -> bool:
        return bool(self.flags & 2)

    def referenced_users(self) -> list[ExportUser]:
        users = [self.author] + list(self.mentioned_users)
        if self.referenced_message is not None:
            users.append(self.referenced_message.author)
        if self.interaction is not None:
            users.append(self.interaction.user)
        return users

    def is_content_hidden(self) -> bool:
        """Content that is just the link of its own image/gifv embed is not shown."""
        if len(self.embeds) != 1:
            return False
        embed = self.embeds[0]
        return (embed.url is not None and self.content.strip().lower() == embed.url.lower()
                and embed.kind in ('image', 'gifv'))

    def fallback_content(self) -> str:
        """What a system message says, as DCE prints it in TXT / CSV / JSON."""
        first = self.mentioned_users[0] if self.mentioned_users else None
        if self.kind == 1:
            return f'Added {first.display_name} to the group.' if first else 'Added a recipient.'
        if self.kind == 2:
            if first is None:
                return 'Removed a recipient.'
            if first.id == self.author.id:
                return 'Left the group.'
            return f'Removed {first.display_name} from the group.'
        if self.kind == 3:
            minutes = 0
            if self.call_ended_timestamp is not None:
                minutes = round((self.call_ended_timestamp - self.timestamp).total_seconds() / 60)
            return f'Started a call that lasted {minutes:,} minutes.'
        if self.kind == 4:
            return f'Changed the channel name: {self.content}' if self.content.strip() else 'Changed the channel name.'
        if self.kind == 5:
            return 'Changed the channel icon.'
        if self.kind == 6:
            return 'Pinned a message.'
        if self.kind == 18:
            return 'Started a thread.'
        if self.kind == 7:
            return 'Joined the server.'
        if self.kind == 46:
            question = _poll_result_question(self)
            if question:
                return f"{self.author.display_name}'s poll {question} has closed."
            return f"{self.author.display_name}'s poll has closed."
        return self.content

    @classmethod
    def from_data(cls, data: dict) -> ExportMessage:
        snapshots = data.get('message_snapshots') or []
        forwarded = None
        for snap in snapshots:
            if isinstance(snap, dict) and isinstance(snap.get('message'), dict):
                forwarded = ExportSnapshot.from_data(snap['message'])
                break
        referenced = data.get('referenced_message')
        return cls(
            id=str(data['id']),
            kind=int(data.get('type') or 0),
            flags=int(data.get('flags') or 0),
            author=ExportUser.from_data(data.get('author') or {'id': '0', 'username': 'Unknown'}),
            timestamp=_ts(data.get('timestamp')) or datetime.fromtimestamp(0, tz=timezone.utc),
            edited_timestamp=_ts(data.get('edited_timestamp')),
            call_ended_timestamp=_ts((data.get('call') or {}).get('ended_timestamp')),
            is_pinned=bool(data.get('pinned', False)),
            content=data.get('content') or '',
            attachments=[ExportAttachment.from_data(a) for a in data.get('attachments') or [] if isinstance(a, dict)],
            embeds=normalize_embeds([ExportEmbed.from_data(e) for e in data.get('embeds') or [] if isinstance(e, dict)]),
            stickers=[ExportSticker.from_data(s) for s in data.get('sticker_items') or [] if isinstance(s, dict)],
            reactions=[ExportReaction.from_data(r) for r in data.get('reactions') or [] if isinstance(r, dict)],
            mentioned_users=[ExportUser.from_data(u) for u in data.get('mentions') or [] if isinstance(u, dict)],
            reference=ExportReference.from_data(data['message_reference']) if isinstance(data.get('message_reference'), dict) else None,
            referenced_message=cls.from_data(referenced) if isinstance(referenced, dict) else None,
            forwarded_message=forwarded,
            interaction=ExportInteraction.from_data(data['interaction']) if isinstance(data.get('interaction'), dict) else None,
            poll=ExportPoll.from_data(data['poll']) if isinstance(data.get('poll'), dict) else None,
            data=data,
        )


def _poll_result_question(message: ExportMessage) -> str | None:
    for embed in message.embeds:
        if embed.kind == 'pollresult':
            for f in embed.fields:
                if f.name == 'poll_question_text':
                    return f.value
    return None


_INVITE_RE = re.compile(r'^https?://discord\.gg/(\w+)/?$')


def invite_code_from_url(url: str) -> str | None:
    match = _INVITE_RE.match(url)
    return match.group(1) if match else None


def message_has(message: ExportMessage, kind: str) -> bool:
    """The ``has:`` filter kinds."""
    from .markdown import extract_links
    if kind == 'link':
        return bool(extract_links(message.content))
    if kind == 'embed':
        return bool(message.embeds)
    if kind == 'file':
        return bool(message.attachments)
    if kind == 'video':
        return any(a.is_video for a in message.attachments)
    if kind == 'image':
        return any(a.is_image for a in message.attachments)
    if kind == 'sound':
        return any(a.is_audio for a in message.attachments)
    if kind == 'pin':
        return message.is_pinned
    if kind == 'invite':
        return any(invite_code_from_url(l.url) for l in extract_links(message.content))
    raise ValueError(f'Unknown message content kind {kind!r}.')
