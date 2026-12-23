"""
Discord's dialect of markdown, parsed the way the client (and
DiscordChatExporter) do it: not a grammar but a list of regular
expressions tried in order, the earliest match wins, and the matched
content is parsed again for nesting. That is what makes
``**bold *and italic***`` and the other oddities come out like Discord's.

Two renderers sit on top: plain text (only mentions, custom emoji and
timestamps are rewritten, every other marker stays as typed - what the
TXT, CSV and JSON exports use) and HTML (the full thing, with the CSS
classes the HTML export's stylesheet knows).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from ..emoji_data import SHORTCODES

MAX_DEPTH = 32


# ---- nodes ---------------------------------------------------------------------

@dataclass
class Node:
    pass


@dataclass
class TextNode(Node):
    text: str


@dataclass
class FormattingNode(Node):
    kind: str   # bold, italic, underline, strikethrough, spoiler, quote
    children: list[Node]


@dataclass
class HeadingNode(Node):
    level: int
    children: list[Node]


@dataclass
class ListNode(Node):
    items: list[list[Node]]


@dataclass
class InlineCodeNode(Node):
    code: str


@dataclass
class MultiLineCodeNode(Node):
    language: str
    code: str


@dataclass
class LinkNode(Node):
    url: str
    children: list[Node]


@dataclass
class MentionNode(Node):
    kind: str   # everyone, here, user, channel, role
    target_id: str | None = None


@dataclass
class EmojiNode(Node):
    id: str | None
    name: str
    is_animated: bool = False

    @property
    def is_custom(self) -> bool:
        return self.id is not None


@dataclass
class TimestampNode(Node):
    instant: datetime | None
    format: str | None = None


# ---- parser ----------------------------------------------------------------------

Parse = Callable[[str], list[Node]]
Builder = Callable[[re.Match, Parse], Node]
Matcher = tuple[re.Pattern, Builder]

_S = re.S
_M = re.M


def _text(match: re.Match, parse: Parse) -> Node:
    return TextNode(match.group(1) if match.groups() else match.group(0))


def _formatting(kind: str, group: int = 1, wrap: str | None = None) -> Builder:
    def build(match: re.Match, parse: Parse) -> Node:
        inner = parse(match.group(group))
        if wrap:
            inner = [FormattingNode(wrap, inner)]
        return FormattingNode(kind, inner)
    return build


def _quote_lines(match: re.Match, parse: Parse) -> Node:
    lines = [re.sub(r'^> ?', '', line) for line in match.group(0).split('\n')]
    text = '\n'.join(lines)
    if match.group(0).endswith('\n'):
        text = text  # the trailing newline is part of the quote block
    return FormattingNode('quote', parse(text.rstrip('\n')))


def _multiline_quote(match: re.Match, parse: Parse) -> Node:
    return FormattingNode('quote', parse(match.group(1)))


def _heading(match: re.Match, parse: Parse) -> Node:
    return HeadingNode(len(match.group(1)), parse(match.group(2)))


def _list(match: re.Match, parse: Parse) -> Node:
    items = []
    for line in match.group(0).rstrip('\n').split('\n'):
        stripped = re.sub(r'^\s*[-*]\s', '', line)
        items.append(parse(stripped))
    return ListNode(items)


def _multiline_code(match: re.Match, parse: Parse) -> Node:
    return MultiLineCodeNode(match.group(1) or '', match.group(2))


def _inline_code(match: re.Match, parse: Parse) -> Node:
    return InlineCodeNode(match.group(1))


def _masked_link(match: re.Match, parse: Parse) -> Node:
    return LinkNode(match.group(2), parse(match.group(1)))


def _auto_link(match: re.Match, parse: Parse) -> Node:
    return LinkNode(match.group(1), [TextNode(match.group(1))])


def _mention(kind: str) -> Builder:
    def build(match: re.Match, parse: Parse) -> Node:
        return MentionNode(kind, match.group(1) if match.groups() else None)
    return build


def _custom_emoji(match: re.Match, parse: Parse) -> Node:
    return EmojiNode(match.group(3), match.group(2), match.group(1) == 'a')


def _standard_emoji(match: re.Match, parse: Parse) -> Node:
    return EmojiNode(None, match.group(0))


def _coded_emoji(match: re.Match, parse: Parse) -> Node:
    emoji = SHORTCODES.get(match.group(1).lower())
    if emoji is None:
        return TextNode(match.group(0))
    return EmojiNode(None, emoji)


def _timestamp(match: re.Match, parse: Parse) -> Node:
    try:
        instant = datetime.fromtimestamp(int(match.group(1)), tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return TimestampNode(None, None)
    return TimestampNode(instant, match.group(2))


_standard_emoji_regex: re.Pattern | None = None


def standard_emoji_regex() -> re.Pattern:
    """
    Every emoji Discord knows, longest sequence first so ``👍🏼`` wins over
    ``👍``. Built lazily from the shortcode table the web client ships.
    """
    global _standard_emoji_regex
    if _standard_emoji_regex is None:
        sequences = sorted(set(SHORTCODES.values()), key=len, reverse=True)
        _standard_emoji_regex = re.compile('|'.join(re.escape(s) for s in sequences))
    return _standard_emoji_regex


class _LazyPattern:
    """Defers compiling the big emoji alternation until it is first used."""

    def search(self, text: str, pos: int = 0):
        return standard_emoji_regex().search(text, pos)


_ESCAPES: list[Matcher] = [
    (re.compile(r'¯\\_\(ツ\)_/¯'), _text),
    (re.compile(r'\\([^a-zA-Z0-9\s])'), _text),
]

_FORMATTING: list[Matcher] = [
    (re.compile(r'\*\*\*(.+?)\*\*\*', _S), _formatting('italic', wrap='bold')),
    (re.compile(r'___(.+?)___', _S), _formatting('italic', wrap='underline')),
    (re.compile(r'\*\*(.+?)\*\*', _S), _formatting('bold')),
    (re.compile(r'\*(?!\s)(.+?)(?<![\s*])\*(?!\*)', _S), _formatting('italic')),
    (re.compile(r'__(.+?)__', _S), _formatting('underline')),
    (re.compile(r'(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)', _S), _formatting('italic')),
    (re.compile(r'~~(.+?)~~', _S), _formatting('strikethrough')),
    (re.compile(r'\|\|(.+?)\|\|', _S), _formatting('spoiler')),
    (re.compile(r'^>>>\s(.+)', _S | _M), _multiline_quote),
    (re.compile(r'(?:^> ?.*(?:\n|$)){2,}', _M), _quote_lines),
    (re.compile(r'^> ?.*(?:\n|$)', _M), _quote_lines),
    (re.compile(r'^(#{1,3})\s(.+?)(?:\n|$)', _M), _heading),
    (re.compile(r'(?:^\s*[-*]\s.*(?:\n|$))+', _M), _list),
]

_CODE: list[Matcher] = [
    (re.compile(r'```(?:(\w*)\n)?(.+?)\n?```', _S), _multiline_code),
    (re.compile(r'``([^\n]+?)``'), _inline_code),
    (re.compile(r'`([^`\n]+)`'), _inline_code),
]

_MENTIONS: list[Matcher] = [
    (re.compile(r'@everyone'), _mention('everyone')),
    (re.compile(r'@here'), _mention('here')),
    (re.compile(r'<@!?(\d+)>'), _mention('user')),
    (re.compile(r'<#(\d+)>'), _mention('channel')),
    (re.compile(r'<@&(\d+)>'), _mention('role')),
]

_LINKS: list[Matcher] = [
    (re.compile(r'\[(.+?)\]\((\S+?)\)'), _masked_link),
    (re.compile(r'(https?://[^\s<>]*[^\s<>.,:;"\')\]])'), _auto_link),
    (re.compile(r'<(https?://[^\s<>]+)>'), lambda m, p: LinkNode(m.group(1), [TextNode(m.group(1))])),
]

_EMOJI: list[Matcher] = [
    (_LazyPattern(), _standard_emoji),  # type: ignore[list-item]
    (re.compile(r'<(a)?:(\w+):(\d+)>'), _custom_emoji),
    (re.compile(r':([\w+\-]+):'), _coded_emoji),
]

_MISC: list[Matcher] = [
    (re.compile(r'<t:(-?\d+)(?::(\w))?>'), _timestamp),
]

FULL_MATCHERS: list[Matcher] = _ESCAPES + _FORMATTING + _CODE + _MENTIONS + _LINKS + _EMOJI + _MISC
MINIMAL_MATCHERS: list[Matcher] = _MENTIONS + [_EMOJI[1]] + _MISC


def _parse(text: str, matchers: list[Matcher], depth: int) -> list[Node]:
    if depth >= MAX_DEPTH or not text:
        return [TextNode(text)] if text else []
    nodes: list[Node] = []
    pos = 0
    cache: dict[int, Any] = {}
    length = len(text)

    def nested(segment: str) -> list[Node]:
        return _parse(segment, matchers, depth + 1)

    while pos < length:
        best_index = -1
        best_match = None
        for index, (pattern, _) in enumerate(matchers):
            match = cache.get(index, False)
            if match is False or (match is not None and match.start() < pos):
                match = pattern.search(text, pos)
                cache[index] = match
            if match is None:
                continue
            if best_match is None or match.start() < best_match.start():
                best_match, best_index = match, index
                if match.start() == pos:
                    break
        if best_match is None:
            nodes.append(TextNode(text[pos:]))
            break
        if best_match.start() > pos:
            nodes.append(TextNode(text[pos:best_match.start()]))
        if best_match.end() == best_match.start():
            nodes.append(TextNode(text[pos]))
            pos += 1
            continue
        nodes.append(matchers[best_index][1](best_match, nested))
        pos = best_match.end()
    return nodes


def parse(markdown: str) -> list[Node]:
    return _parse(markdown, FULL_MATCHERS, 0)


def parse_minimal(markdown: str) -> list[Node]:
    """Only mentions, custom emoji and timestamps - what plain text rewrites."""
    return _parse(markdown, MINIMAL_MATCHERS, 0)


def _walk(nodes: list[Node], kind: type) -> list[Node]:
    found = []
    for node in nodes:
        if isinstance(node, kind):
            found.append(node)
        children = getattr(node, 'children', None)
        if children:
            found.extend(_walk(children, kind))
        if isinstance(node, ListNode):
            for item in node.items:
                found.extend(_walk(item, kind))
    return found


def extract_links(markdown: str) -> list[LinkNode]:
    return _walk(parse(markdown), LinkNode)  # type: ignore[return-value]


def extract_emojis(markdown: str) -> list[EmojiNode]:
    return _walk(parse(markdown), EmojiNode)  # type: ignore[return-value]


# ---- renderers --------------------------------------------------------------------

async def _mention_text(node: MentionNode, context) -> str:
    if node.kind == 'everyone':
        return '@everyone'
    if node.kind == 'here':
        return '@here'
    if node.kind == 'user':
        if node.target_id:
            await context.populate_member(node.target_id)
        member = context.try_get_member(node.target_id) if node.target_id else None
        name = (member.display_name or member.user.display_name) if member else 'Unknown'
        return f'@{name}'
    if node.kind == 'channel':
        if node.target_id:
            await context.populate_channel(node.target_id)
        channel = context.try_get_channel(node.target_id) if node.target_id else None
        text = f'#{channel.name if channel else "deleted-channel"}'
        if channel is not None and channel.is_voice:
            text += ' [voice]'
        return text
    if node.kind == 'role':
        role = context.try_get_role(node.target_id) if node.target_id else None
        return f'@{role.name if role else "deleted-role"}'
    return ''


async def format_plain_text(context, markdown: str) -> str:
    """Rewrites mentions, custom emoji and timestamps; leaves the rest as typed."""
    out: list[str] = []
    for node in parse_minimal(markdown):
        if isinstance(node, TextNode):
            out.append(node.text)
        elif isinstance(node, EmojiNode):
            out.append(f':{node.name}:' if node.is_custom else node.name)
        elif isinstance(node, MentionNode):
            out.append(await _mention_text(node, context))
        elif isinstance(node, TimestampNode):
            out.append(context.format_date(node.instant, node.format or 'g') if node.instant else 'Invalid date')
    return ''.join(out)


def _attr(value: str) -> str:
    return html.escape(value, quote=True)


async def _render_html(nodes: list[Node], context, out: list[str], jumbo: bool) -> None:
    for node in nodes:
        if isinstance(node, TextNode):
            out.append(html.escape(node.text, quote=False))
        elif isinstance(node, FormattingNode):
            if node.kind == 'bold':
                out.append('<strong>'); await _render_html(node.children, context, out, jumbo); out.append('</strong>')
            elif node.kind == 'italic':
                out.append('<em>'); await _render_html(node.children, context, out, jumbo); out.append('</em>')
            elif node.kind == 'underline':
                out.append('<u>'); await _render_html(node.children, context, out, jumbo); out.append('</u>')
            elif node.kind == 'strikethrough':
                out.append('<s>'); await _render_html(node.children, context, out, jumbo); out.append('</s>')
            elif node.kind == 'spoiler':
                out.append('<span class="chatlog__markdown-spoiler chatlog__markdown-spoiler--hidden" onclick="showSpoiler(event, this)">')
                await _render_html(node.children, context, out, jumbo)
                out.append('</span>')
            elif node.kind == 'quote':
                out.append('<div class="chatlog__markdown-quote"><div class="chatlog__markdown-quote-border"></div><div class="chatlog__markdown-quote-content">')
                await _render_html(node.children, context, out, jumbo)
                out.append('</div></div>')
        elif isinstance(node, HeadingNode):
            out.append(f'<h{node.level}>'); await _render_html(node.children, context, out, jumbo); out.append(f'</h{node.level}>')
        elif isinstance(node, ListNode):
            out.append('<ul>')
            for item in node.items:
                out.append('<li>'); await _render_html(item, context, out, jumbo); out.append('</li>')
            out.append('</ul>')
        elif isinstance(node, InlineCodeNode):
            out.append(f'<code class="chatlog__markdown-pre chatlog__markdown-pre--inline">{html.escape(node.code, quote=False)}</code>')
        elif isinstance(node, MultiLineCodeNode):
            lang = f' language-{_attr(node.language)}' if node.language else ' nohighlight'
            out.append(f'<code class="chatlog__markdown-pre chatlog__markdown-pre--multiline{lang}">{html.escape(node.code, quote=False)}</code>')
        elif isinstance(node, LinkNode):
            out.append(f'<a href="{_attr(node.url)}">'); await _render_html(node.children, context, out, jumbo); out.append('</a>')
        elif isinstance(node, MentionNode):
            text = await _mention_text(node, context)
            title = ''
            style = ''
            if node.kind == 'user' and node.target_id:
                member = context.try_get_member(node.target_id)
                if member:
                    title = f' title="{_attr(member.user.full_name)}"'
            if node.kind == 'role' and node.target_id:
                role = context.try_get_role(node.target_id)
                rgb = role.color_rgb if role else None
                if rgb:
                    style = f' style="color: rgb({rgb[0]}, {rgb[1]}, {rgb[2]}); background-color: rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, 0.1)"'
            out.append(f'<span class="chatlog__markdown-mention"{title}{style}>{html.escape(text, quote=False)}</span>')
        elif isinstance(node, EmojiNode):
            size = ' chatlog__emoji--large' if jumbo else ''
            if node.is_custom:
                url = await context.resolve_asset_url(_custom_emoji_url(node))
                out.append(f'<img loading="lazy" class="chatlog__emoji{size}" alt=":{_attr(node.name)}:" title=":{_attr(node.name)}:" src="{_attr(url)}">')
            else:
                from .models import ExportEmoji
                emoji = ExportEmoji(None, node.name)
                url = await context.resolve_asset_url(emoji.image_url)
                out.append(f'<img loading="lazy" class="chatlog__emoji{size}" alt="{_attr(node.name)}" title=":{_attr(emoji.code)}:" src="{_attr(url)}">')
        elif isinstance(node, TimestampNode):
            if node.instant is None:
                out.append('<span class="chatlog__markdown-timestamp">Invalid date</span>')
            else:
                out.append(f'<span class="chatlog__markdown-timestamp" title="{_attr(context.format_date(node.instant, "f"))}">'
                           f'{html.escape(context.format_date(node.instant, node.format or "g"), quote=False)}</span>')


def _custom_emoji_url(node: EmojiNode) -> str:
    from ..constants import CDN_BASE
    return f'{CDN_BASE}/emojis/{node.id}.{"gif" if node.is_animated else "png"}'


def _is_jumbo(nodes: list[Node]) -> bool:
    """Emoji-only messages show them big, like the client."""
    saw_emoji = False
    for node in nodes:
        if isinstance(node, EmojiNode):
            saw_emoji = True
        elif isinstance(node, TextNode):
            if node.text.strip():
                return False
        else:
            return False
    return saw_emoji


async def format_html(context, markdown: str, allow_jumbo: bool = True) -> str:
    nodes = parse(markdown)
    out: list[str] = []
    await _render_html(nodes, context, out, allow_jumbo and _is_jumbo(nodes))
    return ''.join(out)
