"""
The four output formats. Each writer opens one file, writes a preamble,
one message at a time, and a postamble; the exporter swaps writers when a
partition limit is reached.

The JSON schema, the CSV columns, the TXT layout and the HTML markup and
stylesheet follow DiscordChatExporter's, so tools built for its exports
(chat-analytics, DiscordChatExporter-frontend) read these too.
"""

from __future__ import annotations

import html
import json
import os
from datetime import datetime
from typing import Any

from .context import ExportContext
from .markdown import extract_emojis, format_html, format_plain_text
from .models import (
    ExportAttachment,
    ExportEmbed,
    ExportEmoji,
    ExportMessage,
    ExportReaction,
    ExportSnapshot,
    ExportSticker,
    ExportUser,
)


class MessageWriter:
    def __init__(self, file_path: str, context: ExportContext) -> None:
        self.file_path = file_path
        self.context = context
        self._file = open(file_path, 'w', encoding='utf-8', newline='\n')
        self.messages_written = 0

    @property
    def bytes_written(self) -> int:
        return self._file.tell()

    def _write(self, text: str) -> None:
        self._file.write(text)

    async def _markdown(self, markdown: str) -> str:
        if self.context.request.format_markdown:
            return await format_plain_text(self.context, markdown)
        return markdown

    async def write_preamble(self) -> None:
        pass

    async def write_message(self, message: ExportMessage) -> None:
        self.messages_written += 1

    async def write_postamble(self) -> None:
        pass

    async def close(self) -> None:
        self._file.close()


# ---- JSON ------------------------------------------------------------------------------

class JsonMessageWriter(MessageWriter):
    def __init__(self, file_path: str, context: ExportContext) -> None:
        super().__init__(file_path, context)
        self._first = True

    def _date(self, instant: datetime | None) -> str | None:
        return self.context.normalize_date(instant).isoformat() if instant else None

    async def _user(self, user: ExportUser, include_roles: bool = True) -> dict:
        member = self.context.try_get_member(user.id)
        doc: dict[str, Any] = {
            'id': user.id,
            'name': user.name,
            'discriminator': user.discriminator_formatted,
            'nickname': (member.display_name if member and member.display_name else None) or user.display_name,
            'color': self.context.user_color_hex(user.id),
            'isBot': user.is_bot,
        }
        if include_roles:
            doc['roles'] = [{'id': r.id, 'name': r.name, 'color': r.color_hex, 'position': r.position}
                            for r in self.context.user_roles(user.id)]
        doc['avatarUrl'] = await self.context.resolve_asset_url(self.context.avatar_url(user))
        return doc

    async def _emoji(self, emoji: ExportEmoji) -> dict:
        return {'id': emoji.id, 'name': emoji.name, 'code': emoji.code, 'isAnimated': emoji.is_animated,
                'imageUrl': await self.context.resolve_asset_url(emoji.image_url)}

    async def _attachment(self, attachment: ExportAttachment) -> dict:
        return {'id': attachment.id, 'url': await self.context.resolve_asset_url(attachment.url),
                'fileName': attachment.file_name, 'fileSizeBytes': attachment.size_bytes}

    async def _embed(self, embed: ExportEmbed) -> dict:
        doc: dict[str, Any] = {
            'title': await self._markdown(embed.title or ''),
            'url': embed.url,
            'timestamp': self._date(embed.timestamp),
            'description': await self._markdown(embed.description or ''),
        }
        if embed.color is not None:
            doc['color'] = embed.color_hex
        if embed.author is not None:
            author: dict[str, Any] = {'name': embed.author.name, 'url': embed.author.url}
            if embed.author.icon_url:
                author['iconUrl'] = await self.context.resolve_asset_url(embed.author.icon_proxy_url or embed.author.icon_url)
                author['iconCanonicalUrl'] = embed.author.icon_url
            doc['author'] = author
        for key, image in (('thumbnail', embed.thumbnail), ('image', embed.image), ('video', embed.video)):
            if image is not None:
                item: dict[str, Any] = {}
                if image.url:
                    item['url'] = await self.context.resolve_asset_url(image.proxy_url or image.url)
                    item['canonicalUrl'] = image.url
                item['width'] = image.width
                item['height'] = image.height
                doc[key] = item
        if embed.footer is not None:
            footer: dict[str, Any] = {'text': embed.footer.text}
            if embed.footer.icon_url:
                footer['iconUrl'] = await self.context.resolve_asset_url(embed.footer.icon_proxy_url or embed.footer.icon_url)
                footer['iconCanonicalUrl'] = embed.footer.icon_url
            doc['footer'] = footer
        images = []
        for image in embed.images:
            item = {}
            if image.url:
                item['url'] = await self.context.resolve_asset_url(image.proxy_url or image.url)
                item['canonicalUrl'] = image.url
            item['width'] = image.width
            item['height'] = image.height
            images.append(item)
        doc['images'] = images
        doc['fields'] = [{'name': await self._markdown(f.name), 'value': await self._markdown(f.value),
                          'isInline': f.is_inline} for f in embed.fields]
        doc['inlineEmojis'] = await self._inline_emojis(embed.description or '')
        return doc

    async def _inline_emojis(self, markdown: str) -> list[dict]:
        seen = set()
        out = []
        for node in extract_emojis(markdown):
            if node.name in seen:
                continue
            seen.add(node.name)
            out.append(await self._emoji(ExportEmoji(node.id, node.name, node.is_animated)))
        return out

    async def _sticker(self, sticker: ExportSticker) -> dict:
        return {'id': sticker.id, 'name': sticker.name, 'format': sticker.format_name,
                'sourceUrl': await self.context.resolve_asset_url(sticker.source_url)}

    async def _reaction(self, message: ExportMessage, reaction: ExportReaction) -> dict:
        users = []
        try:
            from .exporter import iter_reaction_users
            async for user in iter_reaction_users(self.context.client, message.data.get('channel_id') or self.context.request.channel.id,
                                                   message.id, reaction.emoji):
                users.append(await self._user(user, include_roles=False))
        except Exception:
            pass
        return {'emoji': await self._emoji(reaction.emoji), 'count': reaction.count, 'users': users}

    async def write_preamble(self) -> None:
        request = self.context.request
        guild = {'id': request.guild.id, 'name': request.guild.name,
                 'iconUrl': await self.context.resolve_asset_url(request.guild.icon_url)}
        channel: dict[str, Any] = {
            'id': request.channel.id, 'type': request.channel.kind_name,
            'categoryId': request.channel.parent.id if request.channel.parent else None,
            'category': request.channel.parent.name if request.channel.parent else None,
            'name': request.channel.name, 'topic': request.channel.topic,
        }
        if request.channel.icon_url:
            channel['iconUrl'] = await self.context.resolve_asset_url(request.channel.icon_url)
        from .request import snowflake_to_datetime
        head = {
            'guild': guild, 'channel': channel,
            'dateRange': {'after': self._date(snowflake_to_datetime(request.after)) if request.after is not None else None,
                          'before': self._date(snowflake_to_datetime(request.before)) if request.before is not None else None},
            'exportedAt': self._date(datetime.now().astimezone()),
        }
        text = json.dumps(head, ensure_ascii=False, indent=2)
        # open the root object and the messages array
        self._write(text[:-2] + ',\n  "messages": [')

    async def write_message(self, message: ExportMessage) -> None:
        await super().write_message(message)
        doc: dict[str, Any] = {
            'id': message.id,
            'type': message.kind_name,
            'timestamp': self._date(message.timestamp),
            'timestampEdited': self._date(message.edited_timestamp),
            'callEndedTimestamp': self._date(message.call_ended_timestamp),
            'isPinned': message.is_pinned,
            'content': message.fallback_content() if message.is_system_notification else await self._markdown(message.content),
            'author': await self._user(message.author),
            'attachments': [await self._attachment(a) for a in message.attachments],
            'embeds': [await self._embed(e) for e in message.embeds],
            'stickers': [await self._sticker(s) for s in message.stickers],
            'reactions': [await self._reaction(message, r) for r in message.reactions],
            'mentions': [await self._user(u) for u in message.mentioned_users],
        }
        if message.reference is not None:
            doc['reference'] = {'type': message.reference.kind_name, 'messageId': message.reference.message_id,
                                'channelId': message.reference.channel_id, 'guildId': message.reference.guild_id}
        if message.forwarded_message is not None:
            fwd = message.forwarded_message
            doc['forwardedMessage'] = {
                'timestamp': self._date(fwd.timestamp), 'timestampEdited': self._date(fwd.edited_timestamp),
                'content': await self._markdown(fwd.content),
                'attachments': [await self._attachment(a) for a in fwd.attachments],
                'embeds': [await self._embed(e) for e in fwd.embeds],
                'stickers': [await self._sticker(s) for s in fwd.stickers],
            }
        if message.interaction is not None:
            doc['interaction'] = {'id': message.interaction.id, 'name': message.interaction.name,
                                  'user': await self._user(message.interaction.user)}
        doc['inlineEmojis'] = await self._inline_emojis(message.content)
        body = json.dumps(doc, ensure_ascii=False, indent=2)
        body = '\n'.join('    ' + line for line in body.split('\n'))
        self._write(('\n' if self._first else ',\n') + body)
        self._first = False

    async def write_postamble(self) -> None:
        self._write(f'\n  ],\n  "messageCount": {self.messages_written}\n}}\n')


# ---- CSV ---------------------------------------------------------------------------------

def csv_encode(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


class CsvMessageWriter(MessageWriter):
    async def write_preamble(self) -> None:
        self._write('AuthorID,Author,Date,Content,Attachments,Reactions\n')

    async def write_message(self, message: ExportMessage) -> None:
        await super().write_message(message)
        content = message.fallback_content() if message.is_system_notification else await self._markdown(message.content)
        attachments = ','.join([await self.context.resolve_asset_url(a.url) for a in message.attachments])
        reactions = ','.join(f'{r.emoji.name} ({r.count})' for r in message.reactions)
        self._write(','.join([
            csv_encode(message.author.id), csv_encode(message.author.full_name),
            csv_encode(self.context.format_date(message.timestamp, 'o')), csv_encode(content),
            csv_encode(attachments), csv_encode(reactions),
        ]) + '\n')


# ---- plain text ----------------------------------------------------------------------------

class PlainTextMessageWriter(MessageWriter):
    RULE = '=' * 62

    async def write_preamble(self) -> None:
        request = self.context.request
        from .request import snowflake_to_datetime
        lines = [self.RULE, f'Guild: {request.guild.name}', f'Channel: {request.channel.hierarchical_name}']
        if request.channel.topic and request.channel.topic.strip():
            lines.append(f'Topic: {request.channel.topic}')
        if request.after is not None:
            lines.append(f'After: {self.context.format_date(snowflake_to_datetime(request.after))}')
        if request.before is not None:
            lines.append(f'Before: {self.context.format_date(snowflake_to_datetime(request.before))}')
        lines += [self.RULE, '']
        self._write('\n'.join(lines) + '\n')

    async def _attachments(self, attachments: list[ExportAttachment]) -> None:
        if not attachments:
            return
        self._write('{Attachments}\n')
        for a in attachments:
            self._write(await self.context.resolve_asset_url(a.url) + '\n')
        self._write('\n')

    async def _embeds(self, embeds: list[ExportEmbed]) -> None:
        for embed in embeds:
            self._write('{Embed}\n')
            if embed.author and embed.author.name and embed.author.name.strip():
                self._write(embed.author.name + '\n')
            if embed.url:
                self._write(embed.url + '\n')
            if embed.title and embed.title.strip():
                self._write(await self._markdown(embed.title) + '\n')
            if embed.description and embed.description.strip():
                self._write(await self._markdown(embed.description) + '\n')
            for f in embed.fields:
                if f.name.strip():
                    self._write(await self._markdown(f.name) + '\n')
                if f.value.strip():
                    self._write(await self._markdown(f.value) + '\n')
            if embed.thumbnail and embed.thumbnail.url:
                self._write(await self.context.resolve_asset_url(embed.thumbnail.proxy_url or embed.thumbnail.url) + '\n')
            for image in embed.images:
                if image.url:
                    self._write(await self.context.resolve_asset_url(image.proxy_url or image.url) + '\n')
            if embed.footer and embed.footer.text.strip():
                self._write(embed.footer.text + '\n')
            self._write('\n')

    async def _stickers(self, stickers: list[ExportSticker]) -> None:
        if not stickers:
            return
        self._write('{Stickers}\n')
        for s in stickers:
            self._write(await self.context.resolve_asset_url(s.source_url) + '\n')
        self._write('\n')

    def _reactions(self, reactions: list[ExportReaction]) -> None:
        if not reactions:
            return
        self._write('{Reactions}\n')
        parts = [f'{r.emoji.name} ({r.count})' if r.count > 1 else r.emoji.name for r in reactions]
        self._write(' '.join(parts) + '\n')

    async def write_message(self, message: ExportMessage) -> None:
        await super().write_message(message)
        header = f'[{self.context.format_date(message.timestamp)}] {message.author.full_name}'
        if message.is_pinned:
            header += ' (pinned)'
        self._write(header + '\n')
        content = message.fallback_content() if message.is_system_notification else await self._markdown(message.content)
        self._write(content + '\n\n')
        if message.forwarded_message is not None:
            fwd = message.forwarded_message
            self._write('{Forwarded Message}\n')
            if fwd.content.strip():
                self._write(await self._markdown(fwd.content) + '\n')
            if fwd.timestamp:
                self._write(f'Originally sent: {self.context.format_date(fwd.timestamp)}\n')
            await self._attachments(fwd.attachments)
            await self._embeds(fwd.embeds)
            await self._stickers(fwd.stickers)
            self._write('\n')
        await self._attachments(message.attachments)
        await self._embeds(message.embeds)
        await self._stickers(message.stickers)
        self._reactions(message.reactions)
        self._write('\n')

    async def write_postamble(self) -> None:
        self._write(f'{self.RULE}\nExported {self.messages_written:,} message(s)\n{self.RULE}\n')


# ---- HTML --------------------------------------------------------------------------------------

def _esc(value: str | None) -> str:
    return html.escape(value or '', quote=True)


class HtmlMessageWriter(MessageWriter):
    def __init__(self, file_path: str, context: ExportContext, theme: str) -> None:
        super().__init__(file_path, context)
        self.theme = theme
        self._group: list[ExportMessage] = []

    def _themed(self, dark: str, light: str) -> str:
        return dark if self.theme.lower() == 'dark' else light

    async def _md(self, markdown: str, allow_jumbo: bool = True) -> str:
        if self.context.request.format_markdown:
            return await format_html(self.context, markdown, allow_jumbo)
        return html.escape(markdown, quote=False)

    async def _asset(self, url: str) -> str:
        return _esc(await self.context.resolve_asset_url(url))

    def _date(self, instant: datetime, fmt: str = 'g') -> str:
        return _esc(self.context.format_date(instant, fmt))

    def _can_join_group(self, message: ExportMessage) -> bool:
        if not self._group:
            return True
        last = self._group[-1]
        if message.is_reply_like:
            return False
        if message.is_system_notification:
            return last.is_system_notification
        if last.is_system_notification:
            return False
        if abs((message.timestamp - last.timestamp).total_seconds()) > 7 * 60:
            return False
        if message.author.id != last.author.id:
            return False
        return message.author.full_name == last.author.full_name

    async def write_preamble(self) -> None:
        request = self.context.request
        from .request import snowflake_to_datetime
        icon = await self._asset(request.channel.icon_url or request.guild.icon_url)
        entries = [f'<div class="preamble__entry">{_esc(request.guild.name)}</div>',
                   f'<div class="preamble__entry">{_esc(request.channel.hierarchical_name)}</div>']
        if request.channel.topic and request.channel.topic.strip():
            entries.append(f'<div class="preamble__entry preamble__entry--small">{await self._md(request.channel.topic)}</div>')
        if request.after is not None or request.before is not None:
            if request.after is not None and request.before is not None:
                text = f'Between {self._date(snowflake_to_datetime(request.after))} and {self._date(snowflake_to_datetime(request.before))}'
            elif request.after is not None:
                text = f'After {self._date(snowflake_to_datetime(request.after))}'
            else:
                text = f'Before {self._date(snowflake_to_datetime(request.before))}'
            entries.append(f'<div class="preamble__entry preamble__entry--small">{text}</div>')
        fonts = []
        for style in ('normal', 'italic'):
            for weight in (400, 500, 600, 700, 800):
                url = await self._asset(f'https://cdn.jsdelivr.net/gh/Tyrrrz/DiscordFonts@master/ggsans-{style}-{weight}.woff2')
                fonts.append(f'@font-face {{ src: url("{url}"); font-family: gg sans; font-weight: {weight}; font-style: {style}; }}')
        hljs_css = await self._asset(f'https://cdnjs.cloudflare.com/ajax/libs/highlight.js/9.15.6/styles/solarized-{self.theme.lower()}.min.css')
        hljs_js = await self._asset('https://cdnjs.cloudflare.com/ajax/libs/highlight.js/9.15.6/highlight.min.js')
        lottie_js = await self._asset('https://cdnjs.cloudflare.com/ajax/libs/lottie-web/5.8.1/lottie.min.js')
        self._write(
            '<!DOCTYPE html>\n<html lang="en">\n<head>\n'
            f'<title>{_esc(request.guild.name)} - {_esc(request.channel.name)}</title>\n'
            '<meta charset="utf-8">\n<meta name="viewport" content="width=device-width">\n'
            '<style>\n' + '\n'.join(fonts) + '\n' + self._stylesheet() + '\n</style>\n'
            f'<link rel="stylesheet" href="{hljs_css}">\n<script src="{hljs_js}"></script>\n'
            "<script>document.addEventListener('DOMContentLoaded', () => { document.querySelectorAll('.chatlog__markdown-pre--multiline').forEach(e => hljs.highlightBlock(e)); });</script>\n"
            f'<script src="{lottie_js}"></script>\n'
            "<script>document.addEventListener('DOMContentLoaded', () => { document.querySelectorAll('.chatlog__sticker--media[data-source]').forEach(e => { const anim = lottie.loadAnimation({ container: e, renderer: 'svg', loop: true, autoplay: true, path: e.getAttribute('data-source') }); anim.addEventListener('data_failed', () => e.innerHTML = '<strong>[Sticker cannot be rendered]</strong>'); }); });</script>\n"
            '<script>\n' + _SCRIPTS + '\n</script>\n' + _ICONS + '\n</head>\n<body>\n'
            '<div class="preamble">\n'
            f'<div class="preamble__guild-icon-container"><img class="preamble__guild-icon" src="{icon}" alt="Guild icon" loading="lazy"></div>\n'
            '<div class="preamble__entries-container">\n' + '\n'.join(entries) + '\n</div>\n</div>\n'
            '<div class="chatlog">\n'
        )

    async def write_message(self, message: ExportMessage) -> None:
        await super().write_message(message)
        if self._can_join_group(message):
            self._group.append(message)
        else:
            await self._write_group(self._group)
            self._group = [message]

    async def write_postamble(self) -> None:
        if self._group:
            await self._write_group(self._group)
            self._group = []
        offset = 0.0 if self.context.request.utc else datetime.now().astimezone().utcoffset().total_seconds() / 3600
        sign = '+' if offset >= 0 else '-'
        offset_text = f'{sign}{abs(offset):g}' if offset else '+0'
        self._write(
            '</div>\n<div class="postamble">\n'
            f'<div class="postamble__entry">Exported {self.messages_written:,} message(s)</div>\n'
            f'<div class="postamble__entry">Timezone: UTC{offset_text}</div>\n'
            '</div>\n</body>\n</html>\n'
        )

    # -- group rendering --

    async def _write_group(self, messages: list[ExportMessage]) -> None:
        out = ['<div class="chatlog__message-group">']
        for index, message in enumerate(messages):
            out.append(await self._message(message, index == 0))
        out.append('</div>')
        self._write('\n'.join(out) + '\n')

    def _author_span(self, user: ExportUser, css_class: str) -> str:
        rgb = self.context.user_color(user.id)
        style = f' style="color: rgb({rgb[0]}, {rgb[1]}, {rgb[2]})"' if rgb else ''
        return (f'<span class="{css_class}"{style} title="{_esc(user.full_name)}" data-user-id="{user.id}">'
                f'{_esc(self.context.display_name(user))}</span>')

    async def _message(self, message: ExportMessage, is_first: bool) -> str:
        pinned = ' chatlog__message-container--pinned' if message.is_pinned else ''
        parts = [f'<div id="chatlog__message-container-{message.id}" class="chatlog__message-container{pinned}" data-message-id="{message.id}">',
                 '<div class="chatlog__message">']
        if message.is_system_notification:
            parts.append(await self._system_notification(message))
        else:
            parts.append(await self._regular(message, is_first))
        parts.append('</div></div>')
        return '\n'.join(parts)

    async def _system_notification(self, message: ExportMessage) -> str:
        icon = {1: 'join-icon', 2: 'leave-icon', 3: 'call-icon', 4: 'pencil-icon', 5: 'pencil-icon',
                6: 'pin-icon', 7: 'join-icon', 18: 'thread-icon', 46: 'poll-icon'}.get(message.kind, 'pencil-icon')
        first = message.mentioned_users[0] if message.mentioned_users else None
        if message.kind == 1 and first:
            body = f'<span>added </span><a class="chatlog__system-notification-link" title="{_esc(first.full_name)}">{_esc(first.display_name)}</a><span> to the group.</span>'
        elif message.kind == 2 and first:
            if first.id == message.author.id:
                body = '<span>left the group.</span>'
            else:
                body = f'<span>removed </span><a class="chatlog__system-notification-link" title="{_esc(first.full_name)}">{_esc(first.display_name)}</a><span> from the group.</span>'
        elif message.kind == 3:
            minutes = 0
            if message.call_ended_timestamp:
                minutes = round((message.call_ended_timestamp - message.timestamp).total_seconds() / 60)
            body = f'<span>started a call that lasted {minutes:,} minutes</span>'
        elif message.kind == 4:
            body = f'<span>changed the channel name: </span><span class="chatlog__system-notification-link">{_esc(message.content)}</span>'
        elif message.kind == 5:
            body = '<span>changed the channel icon.</span>'
        elif message.kind == 6 and message.reference is not None:
            body = f'<span>pinned </span><a class="chatlog__system-notification-link" href="#chatlog__message-container-{message.reference.message_id}">a message</a><span> to this channel.</span>'
        elif message.kind == 18:
            body = '<span>started a thread.</span>'
        elif message.kind == 7:
            body = '<span>joined the server.</span>'
        elif message.kind == 46:
            from .models import _poll_result_question
            question = _poll_result_question(message)
            if question:
                body = f"<span>'s poll </span><span class=\"chatlog__system-notification-link\">{_esc(question)}</span><span> has closed.</span>"
            else:
                body = "<span>'s poll has closed.</span>"
        else:
            body = f'<span>{_esc(message.content.lower())}</span>'
        space = '' if message.kind == 46 else '<span> </span>'
        return (
            f'<div class="chatlog__message-aside"><svg class="chatlog__system-notification-icon"><use href="#{icon}"></use></svg></div>'
            '<div class="chatlog__message-primary">'
            + self._author_span(message.author, 'chatlog__system-notification-author') + space
            + f'<span class="chatlog__system-notification-content">{body}</span>'
            f'<span class="chatlog__system-notification-timestamp" title="{self._date(message.timestamp, "f")}">'
            f'<a href="#chatlog__message-container-{message.id}">{self._date(message.timestamp)}</a></span>'
            '</div>'
        )

    async def _regular(self, message: ExportMessage, is_first: bool) -> str:
        out = ['<div class="chatlog__message-aside">']
        if is_first:
            if message.is_reply_like:
                out.append('<div class="chatlog__reply-symbol"></div>')
            out.append(f'<img class="chatlog__avatar" src="{await self._asset(self.context.avatar_url(message.author))}" alt="Avatar" loading="lazy">')
        else:
            out.append(f'<div class="chatlog__short-timestamp" title="{self._date(message.timestamp, "f")}">{self._date(message.timestamp, "t")}</div>')
        out.append('</div><div class="chatlog__message-primary">')
        if is_first:
            if message.is_reply_like:
                out.append(await self._reply(message))
            tag = ''
            if message.author.is_bot:
                tag = '<span class="chatlog__author-tag">SERVER</span>' if message.is_crosspost else '<span class="chatlog__author-tag">BOT</span>'
            out.append('<div class="chatlog__header">' + self._author_span(message.author, 'chatlog__author') + tag
                       + f'<span class="chatlog__timestamp" title="{self._date(message.timestamp, "f")}"><a href="#chatlog__message-container-{message.id}">{self._date(message.timestamp)}</a></span></div>')
        has_content = bool(message.content.strip()) and not message.is_content_hidden()
        if has_content or message.edited_timestamp is not None:
            out.append('<div class="chatlog__content chatlog__markdown">')
            if has_content:
                out.append(f'<span class="chatlog__markdown-preserve">{await self._md(message.content)}</span>')
            if message.edited_timestamp is not None:
                out.append(f'<span class="chatlog__edited-timestamp" title="{self._date(message.edited_timestamp, "f")}">(edited)</span>')
            out.append('</div>')
        if message.is_forwarded and message.forwarded_message is not None:
            out.append(await self._forwarded(message.forwarded_message))
        for attachment in message.attachments:
            out.append(await self._attachment(attachment))
        if message.poll is not None:
            out.append(self._poll(message))
        for embed in message.embeds:
            out.append(await self._embed(embed))
        for sticker in message.stickers:
            out.append(await self._sticker(sticker))
        if message.reactions:
            out.append('<div class="chatlog__reactions">')
            for reaction in message.reactions:
                out.append(f'<div class="chatlog__reaction" title="{_esc(reaction.emoji.code)}">'
                           f'<img class="chatlog__emoji chatlog__emoji--small" alt="{_esc(reaction.emoji.name)}" src="{await self._asset(reaction.emoji.image_url)}" loading="lazy">'
                           f'<span class="chatlog__reaction-count">{reaction.count}</span></div>')
            out.append('</div>')
        out.append('</div>')
        return ''.join(out)

    async def _reply(self, message: ExportMessage) -> str:
        ref = message.referenced_message
        if ref is not None:
            if ref.content.strip() and not ref.is_content_hidden():
                inner = await self._md(ref.content, allow_jumbo=False)
            elif ref.attachments or ref.embeds:
                inner = '<em>Click to see attachment</em> <span>🖼️</span>'
            else:
                inner = '<em>Click to see original message</em>'
            edited = (f'<span class="chatlog__reply-edited-timestamp" title="{self._date(ref.edited_timestamp, "f")}">(edited)</span>'
                      if ref.edited_timestamp else '')
            rgb = self.context.user_color(ref.author.id)
            style = f' style="color: rgb({rgb[0]}, {rgb[1]}, {rgb[2]})"' if rgb else ''
            return ('<div class="chatlog__reply">'
                    f'<img class="chatlog__reply-avatar" src="{await self._asset(self.context.avatar_url(ref.author))}" alt="Avatar" loading="lazy">'
                    f'<div class="chatlog__reply-author"{style} title="{_esc(ref.author.full_name)}">{_esc(self.context.display_name(ref.author))}</div>'
                    f'<div class="chatlog__reply-content"><span class="chatlog__reply-link" onclick="scrollToMessage(event, \'{ref.id}\')">{inner}</span>{edited}</div>'
                    '</div>')
        if message.interaction is not None:
            user = message.interaction.user
            rgb = self.context.user_color(user.id)
            style = f' style="color: rgb({rgb[0]}, {rgb[1]}, {rgb[2]})"' if rgb else ''
            return ('<div class="chatlog__reply">'
                    f'<img class="chatlog__reply-avatar" src="{await self._asset(self.context.avatar_url(user))}" alt="Avatar" loading="lazy">'
                    f'<div class="chatlog__reply-author"{style} title="{_esc(user.full_name)}">{_esc(self.context.display_name(user))}</div>'
                    f'<div class="chatlog__reply-content">used /{_esc(message.interaction.name)}</div></div>')
        return '<div class="chatlog__reply"><div class="chatlog__reply-unknown">Original message was deleted or could not be loaded.</div></div>'

    async def _attachment(self, attachment: ExportAttachment, css: str = 'chatlog__attachment-media') -> str:
        url = await self._asset(attachment.url)
        alt = _esc(attachment.description or '')
        if attachment.is_image:
            media = f'<a href="{url}"><img class="{css}" src="{url}" alt="{alt or "Image attachment"}" title="Image: {_esc(attachment.file_name)} ({attachment.size_text})" loading="lazy"></a>'
        elif attachment.is_video:
            media = f'<video class="{css}" controls><source src="{url}" alt="{alt or "Video attachment"}" title="Video: {_esc(attachment.file_name)} ({attachment.size_text})"></video>'
        elif attachment.is_audio:
            media = f'<audio class="{css}" controls><source src="{url}" alt="{alt or "Audio attachment"}" title="Audio: {_esc(attachment.file_name)} ({attachment.size_text})"></audio>'
        else:
            media = ('<div class="chatlog__attachment-generic"><svg class="chatlog__attachment-generic-icon"><use href="#attachment-icon"/></svg>'
                     f'<div class="chatlog__attachment-generic-name"><a href="{url}">{_esc(attachment.file_name)}</a></div>'
                     f'<div class="chatlog__attachment-generic-size">{attachment.size_text}</div></div>')
        if css != 'chatlog__attachment-media':
            return media
        hidden = ' chatlog__attachment--hidden' if attachment.is_spoiler else ''
        onclick = ' onclick="showSpoiler(event, this)"' if attachment.is_spoiler else ''
        caption = '<div class="chatlog__attachment-spoiler-caption">SPOILER</div>' if attachment.is_spoiler else ''
        return f'<div class="chatlog__attachment{hidden}"{onclick}>{caption}{media}</div>'

    async def _forwarded(self, fwd: ExportSnapshot) -> str:
        out = ['<div class="chatlog__forwarded"><div class="chatlog__forwarded-header"><svg class="chatlog__forwarded-icon"><use href="#forward-icon"></use></svg><em>Forwarded</em></div>']
        if fwd.content.strip():
            out.append(f'<div class="chatlog__forwarded-content chatlog__markdown"><span class="chatlog__markdown-preserve">{await self._md(fwd.content)}</span></div>')
        if fwd.attachments:
            out.append('<div class="chatlog__forwarded-attachments">')
            for a in fwd.attachments:
                out.append(await self._attachment(a, 'chatlog__forwarded-attachment'))
            out.append('</div>')
        for sticker in fwd.stickers:
            out.append(await self._sticker(sticker))
        if fwd.timestamp:
            edited = f'<span title="{self._date(fwd.edited_timestamp, "f")}"> (edited)</span>' if fwd.edited_timestamp else ''
            out.append(f'<div class="chatlog__forwarded-timestamp"><span title="{self._date(fwd.timestamp, "f")}">Originally sent: {self._date(fwd.timestamp)}</span>{edited}</div>')
        out.append('</div>')
        return ''.join(out)

    def _poll(self, message: ExportMessage) -> str:
        poll = message.poll
        out = [f'<div class="chatlog__poll"><div class="chatlog__poll-question">{_esc(poll.question)}</div><div class="chatlog__poll-answers">']
        total = poll.total_votes
        for answer in poll.answers:
            count, me = poll.counts.get(answer.id, (0, False))
            share = (count / total) if total else 0.0
            winning = poll.is_finalized and poll.winning_count > 0 and count >= poll.winning_count
            css = ' chatlog__poll-answer--winning' if winning else (' chatlog__poll-answer--selected' if me and not poll.is_finalized else '')
            emoji = f'<img class="chatlog__poll-answer-emoji" alt="{_esc(answer.emoji.name)}" title="{_esc(answer.emoji.code)}" src="{_esc(answer.emoji.image_url)}" loading="lazy">' if answer.emoji else ''
            details = ''
            if poll.has_results:
                details = f'<span class="chatlog__poll-answer-count">{count:,} {"vote" if count == 1 else "votes"}</span><span class="chatlog__poll-answer-percentage">{share:.0%}</span>'
            if me:
                details += '<span class="chatlog__poll-answer-selected" title="Selected"><span aria-hidden="true">✓</span><span class="chatlog__poll-accessible-label">Selected</span></span>'
            out.append(f'<div class="chatlog__poll-answer{css}" style="--poll-answer-fill: {share * 100:.2f}%">'
                       f'<div class="chatlog__poll-answer-content">{emoji}<span class="chatlog__poll-answer-text">{_esc(answer.text)}</span></div>'
                       f'<div class="chatlog__poll-answer-details">{details}</div></div>')
        out.append('</div>')
        footer = []
        if poll.has_results:
            footer.append(f'<span class="chatlog__poll-footer-item">{total:,} {"vote" if total == 1 else "votes"}</span>')
        if poll.allows_multiple_answers:
            footer.append('<span class="chatlog__poll-footer-item">Multiple answers allowed</span>')
        if poll.is_finalized:
            footer.append('<span class="chatlog__poll-footer-item">Poll closed</span>')
        elif poll.expires_at is not None:
            footer.append(f'<span class="chatlog__poll-footer-item">Ends <time datetime="{poll.expires_at.isoformat()}" title="{self._date(poll.expires_at, "f")}">{self._date(poll.expires_at)}</time></span>')
        if footer:
            out.append('<div class="chatlog__poll-footer">' + ''.join(footer) + '</div>')
        out.append('</div>')
        return ''.join(out)

    async def _embed(self, embed: ExportEmbed) -> str:
        if embed.kind == 'image' and embed.url:
            source = (embed.image.proxy_url if embed.image and embed.image.proxy_url else None) or \
                     (embed.image.url if embed.image else None) or \
                     (embed.thumbnail.proxy_url if embed.thumbnail and embed.thumbnail.proxy_url else None) or \
                     (embed.thumbnail.url if embed.thumbnail else None) or embed.url
            canonical = (embed.image.url if embed.image else None) or (embed.thumbnail.url if embed.thumbnail else None) or embed.url
            url = await self._asset(source)
            return f'<div class="chatlog__embed"><a href="{url}"><img class="chatlog__embed-generic-image" src="{url}" alt="Embedded image" loading="lazy" data-canonical-url="{_esc(canonical)}"></a></div>'
        if embed.kind in ('video', 'gifv') and embed.url and not (embed.url and 'twitch.tv' in embed.url):
            source = (embed.video.proxy_url if embed.video and embed.video.proxy_url else None) or (embed.video.url if embed.video else None) or embed.url
            canonical = (embed.video.url if embed.video else None) or embed.url
            size = ''
            if embed.video and embed.video.width and embed.video.height:
                size = f' width="{embed.video.width}" height="{embed.video.height}"'
            url = await self._asset(source)
            if embed.kind == 'gifv':
                return f'<div class="chatlog__embed"><video class="chatlog__embed-generic-gifv"{size} loop onmouseover="this.play()" onmouseout="this.pause()" data-canonical-url="{_esc(canonical)}"><source src="{url}" alt="Embedded gifv"></video></div>'
            return f'<div class="chatlog__embed"><video class="chatlog__embed-generic-video"{size} controls data-canonical-url="{_esc(canonical)}"><source src="{url}" alt="Embedded video"></video></div>'
        rgb = embed.color_rgb
        pill = (f'<div class="chatlog__embed-color-pill" style="background-color: rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, 255)"></div>'
                if rgb else '<div class="chatlog__embed-color-pill chatlog__embed-color-pill--default"></div>')
        text = []
        if embed.author is not None:
            author = ['<div class="chatlog__embed-author-container">']
            if embed.author.icon_url:
                author.append(f'<img class="chatlog__embed-author-icon" src="{await self._asset(embed.author.icon_proxy_url or embed.author.icon_url)}" alt="Author icon" loading="lazy" onerror="this.style.visibility=\'hidden\'" data-canonical-url="{_esc(embed.author.icon_url)}">')
            if embed.author.name and embed.author.name.strip():
                name = f'<div class="chatlog__embed-author">{_esc(embed.author.name)}</div>'
                author.append(f'<a class="chatlog__embed-author-link" href="{_esc(embed.author.url)}">{name}</a>' if embed.author.url else name)
            author.append('</div>')
            text.append(''.join(author))
        if embed.title and embed.title.strip():
            title = f'<div class="chatlog__markdown chatlog__markdown-preserve">{await self._md(embed.title, False)}</div>'
            if embed.url:
                title = f'<a class="chatlog__embed-title-link" href="{_esc(embed.url)}">{title}</a>'
            text.append(f'<div class="chatlog__embed-title">{title}</div>')
        if embed.description and embed.description.strip():
            text.append(f'<div class="chatlog__embed-description"><div class="chatlog__markdown chatlog__markdown-preserve">{await self._md(embed.description, False)}</div></div>')
        if embed.fields:
            fields = ['<div class="chatlog__embed-fields">']
            for f in embed.fields:
                inline = ' chatlog__embed-field--inline' if f.is_inline else ''
                fields.append(f'<div class="chatlog__embed-field{inline}">')
                if f.name.strip():
                    fields.append(f'<div class="chatlog__embed-field-name"><div class="chatlog__markdown chatlog__markdown-preserve">{await self._md(f.name, False)}</div></div>')
                if f.value.strip():
                    fields.append(f'<div class="chatlog__embed-field-value"><div class="chatlog__markdown chatlog__markdown-preserve">{await self._md(f.value, False)}</div></div>')
                fields.append('</div>')
            fields.append('</div>')
            text.append(''.join(fields))
        thumbnail = ''
        if embed.thumbnail is not None and embed.thumbnail.url:
            url = await self._asset(embed.thumbnail.proxy_url or embed.thumbnail.url)
            thumbnail = (f'<div class="chatlog__embed-thumbnail-container"><a class="chatlog__embed-thumbnail-link" href="{url}">'
                         f'<img class="chatlog__embed-thumbnail" src="{url}" alt="Thumbnail" loading="lazy" data-canonical-url="{_esc(embed.thumbnail.url)}"></a></div>')
        images = ''
        if embed.images:
            single = ' chatlog__embed-images--single' if len(embed.images) == 1 else ''
            items = []
            for image in embed.images:
                if image.url:
                    url = await self._asset(image.proxy_url or image.url)
                    items.append(f'<div class="chatlog__embed-image-container"><a class="chatlog__embed-image-link" href="{url}"><img class="chatlog__embed-image" src="{url}" alt="Image" loading="lazy" data-canonical-url="{_esc(image.url)}"></a></div>')
            images = f'<div class="chatlog__embed-images{single}">{"".join(items)}</div>'
        footer = ''
        if embed.footer is not None or embed.timestamp is not None:
            icon = ''
            if embed.footer is not None and embed.footer.icon_url:
                icon = f'<img class="chatlog__embed-footer-icon" src="{await self._asset(embed.footer.icon_proxy_url or embed.footer.icon_url)}" alt="Footer icon" loading="lazy" data-canonical-url="{_esc(embed.footer.icon_url)}">'
            pieces = []
            if embed.footer is not None and embed.footer.text.strip():
                pieces.append(_esc(embed.footer.text))
            if embed.timestamp is not None:
                pieces.append(self._date(embed.timestamp))
            footer = f'<div class="chatlog__embed-footer">{icon}<span class="chatlog__embed-footer-text">{" • ".join(pieces)}</span></div>'
        return (f'<div class="chatlog__embed">{pill}<div class="chatlog__embed-content-container"><div class="chatlog__embed-content">'
                f'<div class="chatlog__embed-text">{"".join(text)}</div>{thumbnail}</div>{images}{footer}</div></div>')

    async def _sticker(self, sticker: ExportSticker) -> str:
        url = await self._asset(sticker.source_url)
        if sticker.is_image:
            media = f'<img class="chatlog__sticker--media" src="{url}" alt="Sticker">'
        else:
            media = f'<div class="chatlog__sticker--media" data-source="{url}"></div>'
        return f'<div class="chatlog__sticker" title="{_esc(sticker.name)}">{media}</div>'

    def _stylesheet(self) -> str:
        t = self._themed
        return _CSS_TEMPLATE.format(
            bg=t('#36393e', '#ffffff'), fg=t('#dcddde', '#23262a'), weight=t('400', '500'),
            link=t('#00aff4', '#0068e0'), white=t('#ffffff', '#2f3136'), border=t('rgba(255, 255, 255, 0.1)', '#eceeef'),
            hover=t('#32353b', '#fafafa'), muted=t('#a3a6aa', '#5e6772'), reply=t('#b5b6b8', '#5f5f60'),
            symbol=t('#4f545c', '#c7ccd1'), quote_bg=t('rgba(46, 48, 54, 0.3)', 'rgba(249, 249, 249, 0.3)'),
            content=t('#dcddde', '#2e3338'), sys=t('#96989d', '#5e6772'), bold=t('500', '600'),
            poll_fg=t('#f2f3f5', '#060607'), poll_border=t('#4e5058', '#c4c9ce'), poll_bg=t('#2b2d31', '#f2f3f5'),
            poll_text=t('#dbdee1', '#2e3338'), poll_fill=t('#3a3c42', '#dfe1e5'), poll_win=t('#2f5142', '#d8f3e3'),
            poll_sel=t('#3c4164', '#e1e4ff'), poll_chip_bg=t('#f2f3f5', '#313338'), poll_chip_fg=t('#313338', '#f2f3f5'),
            poll_muted=t('#b5bac1', '#5c646c'),
            generic_border=t('#292b2f', '#ebedef'), generic_bg=t('#2f3136', '#f2f3f5'),
            pill=t('#202225', 'rgba(227, 229, 232, 1)'), embed_border=t('rgba(46, 48, 54, 0.6)', 'rgba(204, 204, 204, 0.3)'),
            embed_title=t('#ffffff', '#4f545c'), field_name=t('#ffffff', '#36393e'),
            reaction_bg=t('#2f3136', '#f2f3f5'), reaction_border=t('hsla(0,0%,100%,.2)', 'rgba(0, 0, 0, 0.2)'),
            reaction_hover=t('transparent', 'white'), reaction_fg=t('#b9bbbe', '#4f5660'),
            spoiler=t('rgba(255, 255, 255, 0.1)', 'rgba(0, 0, 0, 0.1)'), spoiler_hidden=t('#202225', '#b9bbbe'),
            spoiler_hover=t('rgba(32, 34, 37, 0.8)', 'rgba(185, 187, 190, 0.8)'),
            pre_bg=t('#2f3136', '#f9f9f9'), pre_border=t('#282b30', '#f3f3f3'), pre_fg=t('#b9bbbe', '#657b83'),
            mention_bg=t('rgba(88, 101, 242, .3)', 'rgba(88, 101, 242, .15)'), mention_fg=t('#dee0fc', '#505cdc'),
        )


_SCRIPTS = """function scrollToMessage(event, id) {
    const element = document.getElementById('chatlog__message-container-' + id);
    if (!element) return;
    event.preventDefault();
    element.classList.add('chatlog__message-container--highlighted');
    window.scrollTo({ top: element.getBoundingClientRect().top - document.body.getBoundingClientRect().top - (window.innerHeight / 2), behavior: 'smooth' });
    window.setTimeout(() => element.classList.remove('chatlog__message-container--highlighted'), 2000);
}
function showSpoiler(event, element) {
    if (!element) return;
    if (element.classList.contains('chatlog__attachment--hidden')) { event.preventDefault(); element.classList.remove('chatlog__attachment--hidden'); }
    if (element.classList.contains('chatlog__markdown-spoiler--hidden')) { event.preventDefault(); element.classList.remove('chatlog__markdown-spoiler--hidden'); }
}"""

_ICONS = """<svg style="display: none" xmlns="http://www.w3.org/2000/svg"><defs>
<symbol id="attachment-icon" viewBox="0 0 720 960"><path fill="#f4f5fb" d="M50,935a25,25,0,0,1-25-25V50A25,25,0,0,1,50,25H519.6L695,201.32V910a25,25,0,0,1-25,25Z"/><path fill="#7789c4" d="M509.21,50,670,211.63V910H50V50H509.21M530,0H50A50,50,0,0,0,0,50V910a50,50,0,0,0,50,50H670a50,50,0,0,0,50-50h0V191Z"/><path fill="#f4f5fb" d="M530,215a25,25,0,0,1-25-25V50a25,25,0,0,1,16.23-23.41L693.41,198.77A25,25,0,0,1,670,215Z"/><path fill="#7789c4" d="M530,70.71,649.29,190H530V70.71M530,0a50,50,0,0,0-50,50V190a50,50,0,0,0,50,50H670a50,50,0,0,0,50-50Z"/></symbol>
<symbol id="join-icon" viewBox="0 0 18 18"><path fill="#3ba55c" d="m0 8h14.2l-3.6-3.6 1.4-1.4 6 6-6 6-1.4-1.4 3.6-3.6h-14.2"/></symbol>
<symbol id="leave-icon" viewBox="0 0 18 18"><path fill="#ed4245" d="m3.8 8 3.6-3.6-1.4-1.4-6 6 6 6 1.4-1.4-3.6-3.6h14.2v-2"/></symbol>
<symbol id="call-icon" viewBox="0 0 18 18"><path fill="#3ba55c" fill-rule="evenodd" d="M17.7163041 15.36645368c-.0190957.02699568-1.9039523 2.6680735-2.9957762 2.63320406-3.0676659-.09785935-6.6733809-3.07188394-9.15694343-5.548738C3.08002193 9.9740657.09772497 6.3791404 0 3.3061316v-.024746C0 2.2060575 2.61386252.3152347 2.64082114.2972376c.7110335-.4971705 1.4917101-.3149497 1.80959713.1372281.19320342.2744561 2.19712724 3.2811005 2.42290565 3.6489167.09884826.1608492.14714912.3554431.14714912.5702838 0 .2744561-.07975258.5770327-.23701117.8751101-.1527655.2902036-.65262318 1.1664385-.89862055 1.594995.2673396.3768148.94804468 1.26429792 2.351016 2.66357424 1.39173858 1.39027775 2.28923588 2.07641807 2.67002628 2.34187563.4302146-.2452108 1.3086162-.74238132 1.5972981-.89423205.5447887-.28682915 1.0907006-.31944893 1.4568885-.08661115.3459689.2182151 3.3383754 2.21027167 3.6225641 2.41611376.2695862.19234426.4144887.5399137.4144887.91672846 0 .2969525-.089862.61190215-.2808189.88523346"/></symbol>
<symbol id="pencil-icon" viewBox="0 0 18 18"><path fill="#99aab5" d="m0 14.25v3.75h3.75l11.06-11.06-3.75-3.75zm17.71-10.21c.39-.39.39-1.02 0-1.41l-2.34-2.34c-.39-.39-1.02-.39-1.41 0l-1.83 1.83 3.75 3.75z"/></symbol>
<symbol id="pin-icon" viewBox="0 0 18 18"><path fill="#b9bbbe" d="m16.908 8.39684-8.29587-8.295827-1.18584 1.184157 1.18584 1.18584-4.14834 4.1475v.00167l-1.18583-1.18583-1.185 1.18583 3.55583 3.55502-4.740831 4.74 1.185001 1.185 4.74083-4.74 3.55581 3.555 1.185-1.185-1.185-1.185 4.1475-4.14836h.0009l1.185 1.185z"/></symbol>
<symbol id="poll-icon" viewBox="0 0 18 18"><path fill="#b9bbbe" d="M2 3h2v2H2V3Zm4 0h10v2H6V3ZM2 8h2v2H2V8Zm4 0h10v2H6V8ZM2 13h2v2H2v-2Zm4 0h10v2H6v-2Z"/></symbol>
<symbol id="thread-icon" viewBox="0 0 24 24"><path fill="#b9bbbe" d="M5.43309 21C5.35842 21 5.30189 20.9325 5.31494 20.859L5.99991 17H2.14274C2.06819 17 2.01168 16.9327 2.02453 16.8593L2.33253 15.0993C2.34258 15.0419 2.39244 15 2.45074 15H6.34991L7.40991 9H3.55274C3.47819 9 3.42168 8.93274 3.43453 8.85931L3.74253 7.09931C3.75258 7.04189 3.80244 7 3.86074 7H7.75991L8.45234 3.09903C8.46251 3.04174 8.51231 3 8.57049 3H10.3267C10.4014 3 10.4579 3.06746 10.4449 3.14097L9.75991 7H15.7599L16.4523 3.09903C16.4625 3.04174 16.5123 3 16.5705 3H18.3267C18.4014 3 18.4579 3.06746 18.4449 3.14097L17.7599 7H21.6171C21.6916 7 21.7481 7.06725 21.7353 7.14069L21.4273 8.90069C21.4172 8.95811 21.3674 9 21.3091 9H17.4099L17.0495 11.04H15.05L15.4104 9H9.41035L8.35035 15H10.5599V17H7.99991L7.30749 20.901C7.29732 20.9583 7.24752 21 7.18934 21H5.43309Z"/><path fill="#b9bbbe" d="M13.4399 12.96C12.9097 12.96 12.4799 13.3898 12.4799 13.92V20.2213C12.4799 20.7515 12.9097 21.1813 13.4399 21.1813H14.3999C14.5325 21.1813 14.6399 21.2887 14.6399 21.4213V23.4597C14.6399 23.6677 14.8865 23.7773 15.0408 23.6378L17.4858 21.4289C17.6622 21.2695 17.8916 21.1813 18.1294 21.1813H22.5599C23.0901 21.1813 23.5199 20.7515 23.5199 20.2213V13.92C23.5199 13.3898 23.0901 12.96 22.5599 12.96H13.4399Z"/></symbol>
<symbol id="forward-icon" viewBox="0 0 24 24"><path fill="#b9bbbe" d="M13 4L21 12L13 20V15C8 15 4 17 1 22C2 16 6 10 13 9V4Z"/></symbol>
</defs></svg>"""

_CSS_TEMPLATE = """html, body {{ margin: 0; padding: 0; background-color: {bg}; color: {fg}; font-family: "gg sans", "Helvetica Neue", Helvetica, Arial, sans-serif; font-size: 17px; font-weight: {weight}; scroll-behavior: smooth; }}
a {{ color: {link}; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
img {{ object-fit: contain; image-rendering: high-quality; image-rendering: -webkit-optimize-contrast; }}
.preamble {{ display: grid; grid-template-columns: auto 1fr; max-width: 100%; padding: 1rem; }}
.preamble__guild-icon-container {{ grid-column: 1; }}
.preamble__guild-icon {{ max-width: 88px; max-height: 88px; }}
.preamble__entries-container {{ grid-column: 2; margin-left: 1rem; }}
.preamble__entry {{ margin-bottom: 0.15rem; color: {white}; font-size: 1.4rem; }}
.preamble__entry--small {{ font-size: 1rem; }}
.chatlog {{ padding: 1rem 0; width: 100%; border-top: 1px solid {border}; border-bottom: 1px solid {border}; }}
.chatlog__message-group {{ margin-bottom: 1rem; }}
.chatlog__message-container {{ background-color: transparent; transition: background-color 1s ease; }}
.chatlog__message-container--highlighted {{ background-color: rgba(114, 137, 218, 0.2); }}
.chatlog__message-container--pinned {{ background-color: rgba(249, 168, 37, 0.05); }}
.chatlog__message {{ display: grid; grid-template-columns: auto 1fr; padding: 0.15rem 0; direction: ltr; unicode-bidi: bidi-override; }}
.chatlog__message:hover {{ background-color: {hover}; }}
.chatlog__message:hover .chatlog__short-timestamp {{ display: block; }}
.chatlog__message-aside {{ grid-column: 1; width: 72px; padding: 0.15rem 0.15rem 0 0.15rem; text-align: center; }}
.chatlog__reply-symbol {{ height: 10px; margin: 6px 4px 4px 36px; border-left: 2px solid {symbol}; border-top: 2px solid {symbol}; border-radius: 8px 0 0 0; }}
.chatlog__avatar {{ width: 40px; height: 40px; border-radius: 50%; }}
.chatlog__short-timestamp {{ display: none; color: {muted}; font-size: 0.75rem; font-weight: 500; direction: ltr; unicode-bidi: bidi-override; }}
.chatlog__message-primary {{ grid-column: 2; min-width: 0; }}
.chatlog__reply {{ display: flex; margin-bottom: 0.15rem; align-items: center; color: {reply}; font-size: 0.875rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.chatlog__reply-avatar {{ width: 16px; height: 16px; margin-right: 0.25rem; border-radius: 50%; }}
.chatlog__reply-author {{ margin-right: 0.3rem; font-weight: 600; }}
.chatlog__reply-content {{ overflow: hidden; text-overflow: ellipsis; }}
.chatlog__reply-link {{ cursor: pointer; }}
.chatlog__reply-link * {{ display: inline; pointer-events: none; }}
.chatlog__reply-link .chatlog__markdown-quote {{ display: inline; }}
.chatlog__reply-link .chatlog__markdown-pre {{ display: inline; }}
.chatlog__reply-link:hover {{ color: {white}; }}
.chatlog__reply-link:hover *:not(.chatlog__markdown-spoiler) {{ color: inherit; }}
.chatlog__reply-edited-timestamp {{ margin-left: 0.25rem; color: {muted}; font-size: 0.75rem; font-weight: 500; direction: ltr; unicode-bidi: bidi-override; }}
.chatlog__forwarded {{ display: flex; flex-direction: column; margin-bottom: 0.15rem; padding: 0.5rem; border-left: 4px solid {symbol}; border-radius: 4px; background-color: {quote_bg}; }}
.chatlog__forwarded-header {{ display: flex; align-items: center; margin-bottom: 0.25rem; color: {reply}; font-size: 0.75rem; font-weight: 600; }}
.chatlog__forwarded-icon {{ width: 16px; height: 16px; margin-right: 0.25rem; }}
.chatlog__forwarded-content {{ color: {content}; font-size: 0.95rem; }}
.chatlog__forwarded-attachments {{ margin-top: 0.3rem; }}
.chatlog__forwarded-attachment {{ max-width: 300px; max-height: 200px; border-radius: 3px; }}
.chatlog__forwarded-timestamp {{ margin-top: 0.25rem; color: {muted}; font-size: 0.75rem; }}
.chatlog__system-notification-icon {{ width: 18px; height: 18px; }}
.chatlog__system-notification-author {{ font-weight: {bold}; color: {white}; }}
.chatlog__system-notification-content {{ color: {sys}; }}
.chatlog__system-notification-link {{ font-weight: 500; color: {white}; }}
.chatlog__system-notification-timestamp {{ margin-left: 0.3rem; color: {muted}; font-size: 0.75rem; font-weight: 500; direction: ltr; unicode-bidi: bidi-override; }}
.chatlog__system-notification-timestamp a {{ color: inherit; }}
.chatlog__header {{ margin-bottom: 0.1rem; }}
.chatlog__author {{ font-weight: {bold}; color: {white}; }}
.chatlog__author-tag {{ position: relative; top: -0.1rem; margin-left: 0.3rem; padding: 0.05rem 0.3rem; border-radius: 3px; background-color: #5865F2; color: #ffffff; font-size: 0.625rem; font-weight: 500; line-height: 1.3; }}
.chatlog__timestamp {{ margin-left: 0.3rem; color: {muted}; font-size: 0.75rem; font-weight: 500; direction: ltr; unicode-bidi: bidi-override; }}
.chatlog__timestamp a {{ color: inherit; }}
.chatlog__content {{ padding-right: 1rem; font-size: 0.95rem; word-wrap: break-word; }}
.chatlog__edited-timestamp {{ margin-left: 0.15rem; color: {muted}; font-size: 0.75rem; font-weight: 500; }}
.chatlog__poll {{ box-sizing: border-box; width: 100%; max-width: 32rem; margin-top: 0.35rem; }}
.chatlog__poll-question {{ margin-bottom: 0.6rem; color: {poll_fg}; font-size: 1rem; font-weight: 600; word-wrap: break-word; }}
.chatlog__poll-answers {{ display: flex; flex-direction: column; gap: 0.4rem; }}
.chatlog__poll-answer {{ display: flex; position: relative; align-items: center; justify-content: space-between; min-height: 2.25rem; padding: 0.35rem 0.65rem; border: 1px solid {poll_border}; border-radius: 0.5rem; background-color: {poll_bg}; color: {poll_text}; overflow: hidden; }}
.chatlog__poll-answer::before {{ position: absolute; inset: 0 auto 0 0; width: var(--poll-answer-fill, 0%); background-color: {poll_fill}; content: ""; }}
.chatlog__poll-answer--winning {{ border-color: #23a559; }}
.chatlog__poll-answer--winning::before {{ background-color: {poll_win}; }}
.chatlog__poll-answer--selected {{ border-color: #5865f2; }}
.chatlog__poll-answer--selected::before {{ background-color: {poll_sel}; }}
.chatlog__poll-answer-content {{ display: flex; position: relative; z-index: 1; align-items: center; min-width: 0; }}
.chatlog__poll-answer-details {{ display: flex; position: relative; z-index: 1; align-items: center; gap: 0.5rem; margin-left: 0.75rem; }}
.chatlog__poll-answer-selected {{ display: inline-flex; align-items: center; justify-content: center; width: 1.25rem; height: 1.25rem; border-radius: 50%; background-color: {poll_chip_bg}; color: {poll_chip_fg}; font-size: 0.75rem; font-weight: 700; }}
.chatlog__poll-answer-emoji {{ width: 1.25rem; height: 1.25rem; margin-right: 0.45rem; object-fit: contain; }}
.chatlog__poll-answer-text {{ overflow-wrap: anywhere; }}
.chatlog__poll-answer-count, .chatlog__poll-answer-percentage {{ color: {poll_muted}; font-size: 0.8rem; font-weight: 600; white-space: nowrap; }}
.chatlog__poll-answer-percentage {{ color: {poll_fg}; font-size: 0.9rem; }}
.chatlog__poll-footer {{ display: flex; flex-wrap: wrap; margin-top: 0.45rem; color: {poll_muted}; font-size: 0.75rem; }}
.chatlog__poll-footer-item + .chatlog__poll-footer-item::before {{ margin: 0 0.35rem; content: "•"; }}
.chatlog__poll-accessible-label {{ position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; border: 0; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; }}
.chatlog__attachment {{ position: relative; width: fit-content; margin-top: 0.3rem; border-radius: 3px; overflow: hidden; }}
.chatlog__attachment--hidden {{ cursor: pointer; box-shadow: 0 0 1px 1px rgba(0, 0, 0, 0.1); }}
.chatlog__attachment--hidden * {{ pointer-events: none; }}
.chatlog__attachment-spoiler-caption {{ display: none; position: absolute; left: 50%; top: 50%; z-index: 999; padding: 0.4rem 0.8rem; border-radius: 20px; transform: translate(-50%, -50%); background-color: rgba(0, 0, 0, 0.9); color: #dcddde; font-size: 0.9rem; font-weight: 600; letter-spacing: 0.05rem; }}
.chatlog__attachment--hidden .chatlog__attachment-spoiler-caption {{ display: block; }}
.chatlog__attachment--hidden:hover .chatlog__attachment-spoiler-caption {{ color: #fff; }}
.chatlog__attachment-media {{ max-width: 45vw; max-height: 500px; vertical-align: top; border-radius: 3px; }}
.chatlog__attachment--hidden .chatlog__attachment-media {{ filter: blur(44px); }}
.chatlog__attachment-generic {{ max-width: 520px; width: 100%; height: 40px; padding: 10px; border: 1px solid {generic_border}; border-radius: 3px; background-color: {generic_bg}; overflow: hidden; }}
.chatlog__attachment--hidden .chatlog__attachment-generic {{ filter: blur(44px); }}
.chatlog__attachment-generic-icon {{ float: left; width: 30px; height: 100%; margin-right: 10px; }}
.chatlog__attachment-generic-size {{ color: #72767d; font-size: 12px; }}
.chatlog__attachment-generic-name {{ overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }}
.chatlog__embed {{ display: flex; margin-top: 0.3rem; max-width: 520px; }}
.chatlog__embed-color-pill {{ flex-shrink: 0; width: 0.25rem; border-top-left-radius: 3px; border-bottom-left-radius: 3px; }}
.chatlog__embed-color-pill--default {{ background-color: {pill}; }}
.chatlog__embed-content-container {{ display: flex; flex-direction: column; padding: 0.5rem 0.6rem; border: 1px solid {embed_border}; border-top-right-radius: 3px; border-bottom-right-radius: 3px; background-color: {quote_bg}; }}
.chatlog__embed-content {{ display: flex; width: 100%; }}
.chatlog__embed-text {{ flex: 1; }}
.chatlog__embed-author-container {{ display: flex; margin-bottom: 0.5rem; align-items: center; }}
.chatlog__embed-author-icon {{ width: 20px; height: 20px; margin-right: 0.5rem; border-radius: 50%; }}
.chatlog__embed-author {{ color: {embed_title}; font-size: 0.875rem; font-weight: 600; direction: ltr; unicode-bidi: bidi-override; }}
.chatlog__embed-author-link {{ color: {embed_title}; }}
.chatlog__embed-title {{ margin-bottom: 0.5rem; color: {embed_title}; font-size: 0.875rem; font-weight: 600; }}
.chatlog__embed-description {{ color: {content}; font-weight: 500; font-size: 0.85rem; }}
.chatlog__embed-fields {{ display: flex; flex-wrap: wrap; gap: 0 0.5rem; }}
.chatlog__embed-field {{ flex: 0; min-width: 100%; max-width: 506px; padding-top: 0.6rem; font-size: 0.875rem; }}
.chatlog__embed-field--inline {{ flex: 1; flex-basis: auto; min-width: 50px; }}
.chatlog__embed-field-name {{ margin-bottom: 0.2rem; color: {field_name}; font-weight: 600; }}
.chatlog__embed-field-value {{ color: {content}; font-weight: 500; }}
.chatlog__embed-thumbnail {{ flex: 0; max-width: 80px; max-height: 80px; margin-left: 1.2rem; border-radius: 3px; }}
.chatlog__embed-images {{ display: grid; margin-top: 0.6rem; grid-template-columns: repeat(2, 1fr); gap: 0.25rem; }}
.chatlog__embed-images--single {{ display: block; }}
.chatlog__embed-image {{ object-fit: cover; object-position: center; max-width: 500px; max-height: 400px; width: 100%; height: 100%; border-radius: 3px; }}
.chatlog__embed-footer {{ margin-top: 0.6rem; color: {content}; }}
.chatlog__embed-footer-icon {{ width: 20px; height: 20px; margin-right: 0.2rem; border-radius: 50%; vertical-align: middle; }}
.chatlog__embed-footer-text {{ vertical-align: middle; font-size: 0.75rem; font-weight: 500; }}
.chatlog__embed-generic-image, .chatlog__embed-generic-video, .chatlog__embed-generic-gifv {{ object-fit: contain; object-position: left; max-width: 45vw; max-height: 500px; vertical-align: top; border-radius: 3px; }}
.chatlog__sticker {{ width: 180px; height: 180px; }}
.chatlog__sticker--media {{ max-width: 100%; max-height: 100%; }}
.chatlog__reactions {{ display: flex; }}
.chatlog__reaction {{ display: flex; margin: 0.35rem 0.1rem 0.1rem 0; padding: 0.125rem 0.375rem; border: 1px solid transparent; border-radius: 8px; background-color: {reaction_bg}; align-items: center; }}
.chatlog__reaction:hover {{ border: 1px solid {reaction_border}; background-color: {reaction_hover}; }}
.chatlog__reaction-count {{ min-width: 9px; margin-left: 0.35rem; color: {reaction_fg}; font-size: 0.875rem; }}
.chatlog__reaction:hover .chatlog__reaction-count {{ color: {content}; }}
.chatlog__markdown {{ max-width: 100%; line-height: 1.3; overflow-wrap: break-word; }}
.chatlog__markdown h1 {{ margin: 1rem 0 0.5rem; color: {poll_fg}; font-size: 1.5rem; line-height: 1; }}
.chatlog__markdown h2 {{ margin: 1rem 0 0.5rem; color: {poll_fg}; font-size: 1.25rem; line-height: 1; }}
.chatlog__markdown h3 {{ margin: 1rem 0 0.5rem; color: {poll_fg}; font-size: 1rem; line-height: 1; }}
.chatlog__markdown h1:first-child, h2:first-child, h3:first-child {{ margin-top: 0.5rem; }}
.chatlog__markdown ul, ol {{ margin: 0 0 0 1rem; padding: 0; }}
.chatlog__markdown-preserve {{ white-space: pre-wrap; }}
.chatlog__markdown-spoiler {{ background-color: {spoiler}; padding: 0 2px; border-radius: 3px; }}
.chatlog__markdown-spoiler--hidden {{ cursor: pointer; background-color: {spoiler_hidden}; color: rgba(0, 0, 0, 0); }}
.chatlog__markdown-spoiler--hidden:hover {{ background-color: {spoiler_hover}; }}
.chatlog__markdown-spoiler--hidden::selection {{ color: rgba(0, 0, 0, 0); }}
.chatlog__markdown-quote {{ display: flex; margin: 0.05rem 0; }}
.chatlog__markdown-quote-border {{ margin-right: 0.5rem; border: 2px solid {symbol}; border-radius: 3px; }}
.chatlog__markdown-pre {{ background-color: {pre_bg}; font-family: "Consolas", "Courier New", Courier, monospace; font-size: 0.85rem; text-decoration: inherit; }}
.chatlog__markdown-pre--multiline {{ display: block; margin-top: 0.25rem; padding: 0.5rem; border: 2px solid {pre_border}; border-radius: 5px; color: {pre_fg}; }}
.chatlog__markdown-pre--multiline.hljs {{ background-color: {pre_bg}; color: {pre_fg}; }}
.chatlog__markdown-pre--inline {{ display: inline-block; padding: 2px; border-radius: 3px; }}
.chatlog__markdown-mention {{ border-radius: 3px; padding: 0 2px; background-color: {mention_bg}; color: {mention_fg}; font-weight: 500; }}
.chatlog__markdown-mention:hover {{ background-color: #5865f2; color: #ffffff; }}
.chatlog__markdown-timestamp {{ background-color: {spoiler}; padding: 0 2px; border-radius: 3px; }}
.chatlog__emoji {{ width: 1.325rem; height: 1.325rem; margin: 0 0.06rem; vertical-align: -0.4rem; }}
.chatlog__emoji--small {{ width: 1rem; height: 1rem; }}
.chatlog__emoji--large {{ width: 2.8rem; height: 2.8rem; }}
.postamble {{ padding: 1.25rem; }}
.postamble__entry {{ color: {white}; }}"""
