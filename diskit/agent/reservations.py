"""Persistent reservation queue for messages that cannot be sent yet.

A reply to someone who is not a friend (or whose DMs are closed) cannot be
sent immediately. It is kept here by channel + user and delivered when the
friendship is restored or on a later successful friend check.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class ReservationStore:
    """Stores pending replies atomically in ``{data_dir}/reservations.json``."""

    def __init__(self, directory: str | os.PathLike[str]) -> None:
        self.directory = Path(directory)
        self.path = self.directory / 'reservations.json'

    def _read(self) -> list[dict[str, Any]]:
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
        except (FileNotFoundError, OSError, ValueError, TypeError):
            return []
        if isinstance(raw, dict):
            records = raw.get('reservations')
        else:
            records = raw
        if not isinstance(records, list):
            return []
        return [r for r in records if isinstance(r, dict)]

    def _write(self, records: list[dict[str, Any]]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + '.tmp')
        tmp.write_text(
            json.dumps({'reservations': records}, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
        tmp.replace(self.path)

    def all(self) -> list[dict[str, Any]]:
        return self._read()

    def for_user(self, user_id: str) -> list[dict[str, Any]]:
        return [r for r in self._read() if str(r.get('user_id')) == str(user_id)]

    def for_channel(self, channel_id: str) -> list[dict[str, Any]]:
        return [r for r in self._read() if str(r.get('channel_id')) == str(channel_id)]

    def add(
        self,
        channel_id: str,
        user_id: str,
        content: str,
        *,
        reply_to_message_id: str | None = None,
        reason: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        record: dict[str, Any] = {
            'id': uuid.uuid4().hex,
            'channel_id': str(channel_id),
            'user_id': str(user_id),
            'reply_to_message_id': (str(reply_to_message_id)
                                    if reply_to_message_id is not None else None),
            'content': content,
            'reason': reason,
            'created_at': timestamp.isoformat(timespec='seconds'),
        }
        records = self._read()
        records.append(record)
        self._write(records)
        return record

    def remove(self, reservation_id: str) -> bool:
        records = self._read()
        kept = [r for r in records if str(r.get('id')) != str(reservation_id)]
        if len(kept) == len(records):
            return False
        self._write(kept)
        return True

    def clear(self) -> None:
        self._write([])

    def __len__(self) -> int:
        return len(self._read())
