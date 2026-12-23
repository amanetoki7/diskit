"""Select recent turns and a memory delta in one newest-first history walk."""

from __future__ import annotations

import json
import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, Iterable

from ..message import Message

if TYPE_CHECKING:
    from ..client.client import Client
    from .config import AgentConfig

logger = logging.getLogger('diskit.agent')
MAX_RECENT_MESSAGES = 64
MAX_HISTORY_PAGES = 100


def _time(message: Message) -> datetime | None:
    value = getattr(message, 'timestamp', None)
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def in_dm(message: Message, channel_id: str, peer_id: str, self_id: str | None,
          ignore_bots: bool) -> bool:
    """Check both participants as well as the channel, including on tool lookups."""
    author = getattr(message, 'author', None)
    participants = (peer_id, self_id)
    if (author is None or str(message.channel_id) != channel_id
            or getattr(message, 'guild_id', None)
            or str(author.id) not in participants
            or (ignore_bots and getattr(author, 'bot', False))
            or getattr(message, 'is_system', False) or getattr(message, 'webhook_id', None)):
        return False
    # In a group DM our own replies can be addressed to a different peer.
    ref = getattr(message, 'referenced_message', None)
    if str(author.id) == self_id and ref is not None:
        return (ref.channel_id == channel_id and ref.author is not None
                and str(ref.author.id) in participants)
    return True


def _role(message: Message, self_id: str | None) -> str:
    return 'assistant' if str(message.author.id) == self_id else 'user'


def _body(message: Message) -> str:
    parts = [getattr(message, 'content', '') or '']
    for attachment in getattr(message, 'attachments', None) or ():
        parts.append(f'[attachment:{getattr(attachment, "filename", "?")}]')
    for sticker in getattr(message, 'sticker_items', None) or ():
        parts.append(f'[sticker:{sticker.get("name", "?")}]')
    return ' '.join(parts).strip()


def message_row(message: Message, peer_id: str, self_id: str | None,
                ignore_bots: bool) -> dict[str, Any]:
    """Keep real Discord IDs as strings. Never parse IDs out of user text."""
    timestamp = _time(message)
    link = message.message_reference
    ref = message.referenced_message
    reply_to = None
    if ((not link or (link.type == 0 and link.channel_id in (None, message.channel_id)))
            and (not ref or in_dm(ref, message.channel_id, peer_id, self_id, ignore_bots))):
        reply_to = link.message_id if link else ref.id if ref else None
    return {
        'id': message.id,
        'author': '自分' if _role(message, self_id) == 'assistant' else '相手',
        'timestamp': timestamp.isoformat(timespec='seconds') if timestamp else None,
        'content': _body(message),
        'reply_to': reply_to,
        'reactions': [{'emoji': r.emoji_string, 'count': r.count, 'me': r.me}
                      for r in message.reactions],
    }


def _text(message: Message, peer_id: str, self_id: str | None, ignore_bots: bool) -> str:
    body = _body(message)
    # Bound repeated quotes in the text-only transcript.
    ref = getattr(message, 'referenced_message', None)
    if (ref and _role(message, self_id) == 'user'
            and in_dm(ref, message.channel_id, peer_id, self_id, ignore_bots)):
        quote = _body(ref)
        if quote:
            preview = quote if len(quote) <= 160 else quote[:159] + '…'
            return f'[返信先 {_role(ref, self_id)} {json.dumps(preview, ensure_ascii=False)}]\n{body}'
    return body


def _history_line(message: Message, who: str, text: str) -> str:
    timestamp = _time(message)
    stamp = timestamp.isoformat(timespec='seconds') if timestamp else ''
    # A multiline message cannot introduce another speaker in the transcript.
    return f'[{stamp}] {who}: {json.dumps(text, ensure_ascii=False)}'


def format_history(
    messages: Iterable[Any],
    self_id: str | None,
    *,
    max_chars: int = 40_000,
) -> str:
    """Format chronological history, retaining whole messages with their labels."""
    lines: deque[str] = deque()
    size = 0
    for message in messages:
        author = getattr(message, 'author', None)
        if author is None or getattr(message, 'is_system', False):
            continue
        body = _body(message)
        if not body:
            continue
        name = getattr(author, 'display_name', None) or getattr(author, 'username', '') or author.id
        who = 'assistant (you)' if _role(message, self_id) == 'assistant' else f'user ({name})'
        line = _history_line(message, who, body)
        lines.append(line)
        size += len(line) + 1
        while max_chars > 0 and size - 1 > max_chars:
            size -= len(lines.popleft()) + 1
    return '\n'.join(lines)


async def _messages(client: Client, target: Message) -> AsyncIterator[Message]:
    """Anchor to the triggering event, even when a newer event is already queued."""
    yield target
    if not callable(getattr(client, 'get_messages', None)):
        return
    seen = {target.id}
    page = None
    for _ in range(MAX_HISTORY_PAGES):
        if page is None:
            page = await client.get_messages(target.channel_id, 100, before=target.id)
        else:
            page = await page.next()
        if not page:
            return
        previous_count = len(seen)
        for item in sorted(page, key=lambda m: int(m.id), reverse=True):
            if item.id in seen or int(item.id) >= int(target.id):
                continue
            seen.add(item.id)
            yield item
        if len(page) < 100 or len(seen) == previous_count or not hasattr(page, 'next'):
            return


@dataclass
class DMHistory:
    turns: list[dict[str, str]]
    delta: str
    rows: list[dict[str, Any]]


def _merge_turns(recent: list[tuple[str, str, datetime | None]]) -> list[dict[str, str]]:
    """Read closely spaced posts from the same speaker as one utterance."""
    turns: list[dict[str, str]] = []
    previous = None
    for role, content, timestamp in reversed(recent):
        if (previous and timestamp and turns[-1]['role'] == role
                and 0 <= (timestamp - previous).total_seconds() <= 60):
            turns[-1]['content'] += '\n' + content
        else:
            turns.append({'role': role, 'content': content})
        previous = timestamp
    return turns


async def read_dm_history(
    client: Client, config: AgentConfig, target: Message, self_id: str | None,
    now: datetime, *, refresh: bool, after_id: str | None,
    peer_id: str | None = None,
) -> DMHistory:
    """Stop paging when both windows are full. Never checkpoint a partial read."""
    peer_id = peer_id or str(target.author.id)
    turn_cutoff = now - timedelta(days=config.turn_days)
    memory_cutoff = now - timedelta(days=config.history_days)
    turn_left = config.max_turn_chars if config.turn_days else 0
    # With an existing cursor, watch for new messages spilling out of either
    # window before the scheduled refresh. Once we reach the cursor, only
    # recent turns still need filling.
    watch_capacity = bool(after_id and config.context_refresh_hours and turn_left)
    memory_left = config.max_history_chars if refresh or watch_capacity else 0
    recent: list[tuple[str, str, datetime | None]] = []
    rows: list[dict[str, Any]] = []
    lines: list[str] = []
    try:
        async for item in _messages(client, target):
            timestamp = _time(item)
            if ((timestamp and timestamp < memory_cutoff)
                    or (after_id and str(item.id).isdecimal() and int(item.id) <= int(after_id))):
                memory_left = 0
            if timestamp and timestamp < turn_cutoff:
                turn_left = 0
            if item is not target:
                if turn_left <= 0 and memory_left <= 0:
                    break
                if not in_dm(item, target.channel_id, peer_id, self_id, config.ignore_bots):
                    continue
            role = _role(item, self_id)
            text = _text(item, peer_id, self_id, config.ignore_bots)
            if item is target:
                text = text or '[本文なし]'
            if config.actions and (item is target or turn_left > 0):
                row = message_row(item, peer_id, self_id, config.ignore_bots)
                size = len(json.dumps(row, ensure_ascii=False, separators=(',', ':')))
                if item is target or size <= turn_left:
                    rows.append(row)
                turn_left -= size + 1
                if len(rows) >= MAX_RECENT_MESSAGES:
                    turn_left = 0
            elif text and (item is target or turn_left > 0):
                if item is target or len(text) <= turn_left:
                    recent.append((role, text, timestamp))
                turn_left -= len(text) + 1
                if len(recent) >= MAX_RECENT_MESSAGES:
                    turn_left = 0
            if text and memory_left > 0:
                line = _history_line(item, role, text)
                if len(line) <= memory_left:
                    lines.append(line)
                memory_left -= len(line) + 1
                if watch_capacity and (turn_left <= 0 or memory_left <= 0):
                    refresh = True
            if turn_left <= 0 and memory_left <= 0:
                break
    except Exception:
        logger.warning('failed to read DM history for %s', target.channel_id, exc_info=True)
        lines.clear()
    # A first isolated message needs no separate profile generation.
    delta = '\n'.join(reversed(lines)) if refresh and (len(lines) > 1 or after_id) else ''
    return DMHistory(_merge_turns(recent), delta, list(reversed(rows)))
