"""Strip ``<thought>...</thought>`` reasoning blocks from model output.

Reasoning models (including Gemma variants behind the Google AI
OpenAI-compatible endpoint) may put hidden reasoning between
``<thought>`` and ``</thought>`` tags inside the normal ``content`` field.
The tags can be split across streaming chunks, so the filter keeps the
smallest possible suffix buffered until it knows whether it is a tag.
"""

from __future__ import annotations

OPEN_TAG = '<thought>'
CLOSE_TAG = '</thought>'


def _partial_tag_suffix(text: str, tag: str) -> int:
    """Length of the longest suffix of `text` that could start `tag`."""
    limit = min(len(text), len(tag) - 1)
    lower_text = text.lower()
    lower_tag = tag.lower()
    for size in range(limit, 0, -1):
        if lower_text[-size:] == lower_tag[:size]:
            return size
    return 0


class ThoughtFilter:
    """Incremental filter that yields only visible content."""

    def __init__(self) -> None:
        self._buffer = ''
        self._in_thought = False

    @property
    def thinking(self) -> bool:
        """True while inside a ``<thought>`` block."""
        return self._in_thought

    def feed(self, chunk: str) -> str:
        """Adds a stream chunk and returns visible text that is ready."""
        if not chunk:
            return ''
        self._buffer += chunk
        visible: list[str] = []
        while self._buffer:
            lower = self._buffer.lower()
            if self._in_thought:
                index = lower.find(CLOSE_TAG)
                if index != -1:
                    self._buffer = self._buffer[index + len(CLOSE_TAG):]
                    self._in_thought = False
                    continue
                keep = _partial_tag_suffix(self._buffer, CLOSE_TAG)
                self._buffer = self._buffer[-keep:] if keep else ''
                break

            open_index = lower.find(OPEN_TAG)
            close_index = lower.find(CLOSE_TAG)
            if open_index != -1 and (close_index == -1 or open_index < close_index):
                visible.append(self._buffer[:open_index])
                self._buffer = self._buffer[open_index + len(OPEN_TAG):]
                self._in_thought = True
                continue
            if close_index != -1:
                # Drop a stray closing tag rather than exposing it.
                visible.append(self._buffer[:close_index])
                self._buffer = self._buffer[close_index + len(CLOSE_TAG):]
                continue

            keep = max(
                _partial_tag_suffix(self._buffer, OPEN_TAG),
                _partial_tag_suffix(self._buffer, CLOSE_TAG),
            )
            if keep:
                cut = len(self._buffer) - keep
                if cut > 0:
                    visible.append(self._buffer[:cut])
                self._buffer = self._buffer[cut:]
            else:
                visible.append(self._buffer)
                self._buffer = ''
            break
        return ''.join(visible)

    def flush(self) -> str:
        """Finishes the stream, returning any buffered visible text."""
        if self._in_thought:
            self._buffer = ''
            return ''
        rest = self._buffer
        self._buffer = ''
        return rest


def strip_thoughts(text: str) -> str:
    """Removes complete or trailing ``<thought>`` blocks from `text`."""
    if not text:
        return ''
    filter_ = ThoughtFilter()
    return filter_.feed(text) + filter_.flush()
