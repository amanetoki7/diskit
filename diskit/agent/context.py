"""Persistent per-user context storage and helpers for the response agent."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

#: Keys requested from the LLM when structuring a new user's history.
CONTEXT_SCHEMA_HINT = (
    '{"user_profile": "facts about the other person (name, identity, '
    'preferences, background)", '
    '"assistant_profile": "how the assistant is related to them / how they '
    'treat each other", '
    '"user_tone": "the other person\'s writing style, tone and habits", '
    '"assistant_tone": "the tone/style the assistant uses with them", '
    '"relationship": "relationship and atmosphere between them", '
    '"topics": ["recurring topics"], '
    '"important_facts": ["things worth remembering"], '
    '"notes": "anything else useful"}'
)


def default_data_dir(env: Mapping[str, str] | None = None) -> str:
    """Default directory for per-user context files."""
    source: Mapping[str, str] = os.environ if env is None else env
    explicit = source.get('RESPONSE_AGENT_DATA_DIR')
    if explicit and explicit.strip():
        return explicit.strip()
    xdg = source.get('XDG_DATA_HOME')
    base = Path(xdg) if xdg and xdg.strip() else Path.home() / '.local' / 'share'
    return str(base / 'diskit' / 'response-agent')


def _safe_id(value: str) -> str:
    return re.sub(r'[^A-Za-z0-9_.-]', '_', str(value))


def parse_context_json(text: str) -> dict[str, Any]:
    """
    Parses the structured context returned by the LLM.

    Accepts plain JSON, fenced markdown JSON, and JSON preceded/followed by
    commentary; if nothing parseable is found the text is kept as ``summary``.
    """
    cleaned = (text or '').strip()
    # Remove markdown code fences if present.
    if cleaned.startswith('```'):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith('```'):
            lines = lines[:-1]
        cleaned = '\n'.join(lines).strip()

    decoder = json.JSONDecoder()
    candidates = [cleaned]
    start = cleaned.find('{')
    while start != -1:
        candidates.append(cleaned[start:])
        start = cleaned.find('{', start + 1)
    for candidate in candidates:
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            try:
                data, _end = decoder.raw_decode(candidate)
            except (json.JSONDecodeError, ValueError):
                continue
        if isinstance(data, dict):
            return data
    return {'summary': cleaned}


class ContextStore:
    """
    Stores each user's structured context as ``{data_dir}/{user_id}.json``.

    The file is written atomically (tmp + replace) so a crash during an
    update cannot leave a half-written JSON file.
    """

    def __init__(self, directory: str | os.PathLike[str]) -> None:
        self.directory = Path(directory)

    def path_for(self, user_id: str, channel_id: str | None = None) -> Path:
        if channel_id is not None:
            name = f'{_safe_id(channel_id)}_{_safe_id(user_id)}.json'
        else:
            name = f'{_safe_id(user_id)}.json'
        return self.directory / name

    def _read_record(self, path: Path) -> dict[str, Any] | None:
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
        except (FileNotFoundError, OSError, ValueError, TypeError):
            return None
        return raw if isinstance(raw, dict) else None

    @staticmethod
    def _context_from_record(raw: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        context = raw.get('context')
        if isinstance(context, dict):
            return context
        # Tolerate a file that contains the context object directly.
        if 'user_profile' in raw or 'summary' in raw:
            return raw
        return None

    def _scan_records(self) -> list[dict[str, Any]]:
        try:
            paths = sorted(self.directory.glob('*.json'))
        except OSError:
            return []
        records: list[dict[str, Any]] = []
        for path in paths:
            record = self._read_record(path)
            if record is not None:
                records.append(record)
        return records

    def _find_record(self, key: str, channel_id: str | None = None) -> dict[str, Any] | None:
        # A direct channel-scoped file first.
        if channel_id is not None:
            record = self._read_record(self.path_for(key, channel_id))
            if record is not None:
                return record
            # Migration tolerance: older versions stored the file only by
            # user id, with channel_id inside the record.
            legacy = self._read_record(self.path_for(key))
            if legacy is not None:
                legacy_channel = legacy.get('channel_id')
                if legacy_channel in (None, '', str(channel_id)):
                    return legacy
            return None
        record = self._read_record(self.path_for(key))
        if record is not None:
            return record
        # Accept either user id or channel id when no explicit scope is given.
        for candidate in self._scan_records():
            if (str(candidate.get('user_id', '')) == str(key)
                    or str(candidate.get('channel_id', '')) == str(key)):
                return candidate
        return None

    def exists(self, user_id: str, channel_id: str | None = None) -> bool:
        return self._find_record(user_id, channel_id) is not None

    def load(self, user_id: str, channel_id: str | None = None) -> dict[str, Any] | None:
        record = self._find_record(user_id, channel_id)
        context = self._context_from_record(record)
        if context is None and record is not None:
            # A channel-scoped file may have been requested with a channel id;
            # keep a direct raw-context file accepted as well.
            if 'user_profile' in record or 'summary' in record:
                return record
        return context

    def load_record(self, user_id: str, channel_id: str | None = None) -> dict[str, Any] | None:
        return self._find_record(user_id, channel_id)

    def load_for(self, channel_id: str, user_id: str) -> dict[str, Any] | None:
        return self.load(user_id, channel_id=channel_id)

    def load_record_for(self, channel_id: str, user_id: str) -> dict[str, Any] | None:
        return self.load_record(user_id, channel_id=channel_id)

    def save_for(
        self,
        channel_id: str,
        user_id: str,
        context: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        return self.save(user_id, context, channel_id=channel_id, now=now)

    def save(
        self,
        user_id: str,
        context: dict[str, Any],
        *,
        channel_id: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        stamp = timestamp.isoformat(timespec='seconds')
        existing = self._find_record(user_id, channel_id) or {}
        record: dict[str, Any] = {
            'user_id': str(user_id),
            'channel_id': str(channel_id) if channel_id is not None else existing.get('channel_id'),
            'created_at': existing.get('created_at') or stamp,
            'updated_at': stamp,
            'context': context,
        }
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.path_for(user_id, channel_id)
        # Keep dot-prefixed temp file in the same directory for atomic replace.
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(path)
        return record


def format_history(
    messages: Iterable[Any],
    self_id: str | None,
    *,
    max_chars: int = 40_000,
) -> str:
    """Formats Discord messages chronologically for the summary prompt."""
    lines: list[str] = []
    for message in messages:
        author = getattr(message, 'author', None)
        if author is None:
            continue
        if getattr(message, 'is_system', False):
            continue
        content = getattr(message, 'content', '') or ''
        attachments = getattr(message, 'attachments', None) or []
        if attachments:
            names = [getattr(a, 'filename', str(a)) for a in attachments]
            suffix = ' '.join(f'[attachment:{n}]' for n in names)
            content = f'{content} {suffix}'.strip()
        if not content:
            continue
        if self_id is not None and str(getattr(author, 'id', '')) == str(self_id):
            who = 'assistant (you)'
        else:
            name = getattr(author, 'display_name', None) or getattr(author, 'username', '') \
                or str(getattr(author, 'id', 'user'))
            who = f'user ({name})'
        timestamp = getattr(message, 'timestamp', None)
        stamp = timestamp.isoformat(timespec='seconds') if isinstance(timestamp, datetime) else ''
        lines.append(f'[{stamp}] {who}: {content}')
    text = '\n'.join(lines)
    if max_chars > 0 and len(text) > max_chars:
        # Keep the most recent part of the history.
        text = text[-max_chars:]
        newline = text.find('\n')
        if newline != -1:
            text = text[newline + 1:]
    return text


def render_context_system_prompt(system_prompt: str, context: dict[str, Any] | None) -> str:
    """Combines the configured system prompt with the user's JSON context."""
    parts: list[str] = []
    if system_prompt:
        parts.append(system_prompt.rstrip())
    if context:
        parts.append(
            'Persistent context for this user (JSON):\n'
            + json.dumps(context, ensure_ascii=False, indent=2)
        )
    return '\n\n'.join(parts)
