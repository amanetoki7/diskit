"""
The ``--filter`` language, compatible with DiscordChatExporter's:

- ``from:Tyrrrz``, ``from:Tyrrrz#1234``, ``from:123456789`` (name, tag,
  display name or id of the author)
- ``mentions:<user>`` (same rules)
- ``reaction:<emoji name, code or id>``
- ``has:link|embed|file|video|image|sound|pin|invite``
- bare words (``hello``) or quoted strings (``"hello world"``) matched as
  whole words in the content, case-insensitively
- ``a b`` means and, ``a | b`` or, ``a & b`` and; ``-x`` / ``~x`` negate;
  ``( ... )`` groups; ``\\`` escapes the next character.
"""

from __future__ import annotations

import re
from typing import Any

from .models import ExportMessage, message_has

_UNQUOTED_STOP = set(' ()"\'-~|&')


class FilterError(ValueError):
    pass


class MessageFilter:
    def matches(self, message: ExportMessage) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    @staticmethod
    def parse(text: str | None) -> MessageFilter:
        if text is None or not text.strip():
            return NullFilter()
        return _Parser(text).parse()

    def __call__(self, message: ExportMessage) -> bool:
        return self.matches(message)


class NullFilter(MessageFilter):
    def matches(self, message: ExportMessage) -> bool:
        return True

    def __repr__(self) -> str:
        return 'NullFilter()'


class ContainsFilter(MessageFilter):
    def __init__(self, text: str) -> None:
        self.text = text
        self._regex = re.compile(r'\b' + re.escape(text) + r'\b', re.I)

    def matches(self, message: ExportMessage) -> bool:
        return bool(self._regex.search(message.content))

    def __repr__(self) -> str:
        return f'Contains({self.text!r})'


def _user_matches(user, value: str) -> bool:
    if user is None:
        return False
    needle = value.lower()
    return needle in (
        (user.name or '').lower(), (user.full_name or '').lower(),
        (user.display_name or '').lower(), str(user.id),
    )


class FromFilter(MessageFilter):
    def __init__(self, value: str) -> None:
        self.value = value

    def matches(self, message: ExportMessage) -> bool:
        return _user_matches(message.author, self.value)

    def __repr__(self) -> str:
        return f'From({self.value!r})'


class MentionsFilter(MessageFilter):
    def __init__(self, value: str) -> None:
        self.value = value

    def matches(self, message: ExportMessage) -> bool:
        return any(_user_matches(u, self.value) for u in message.mentioned_users)

    def __repr__(self) -> str:
        return f'Mentions({self.value!r})'


class ReactionFilter(MessageFilter):
    def __init__(self, value: str) -> None:
        self.value = value

    def matches(self, message: ExportMessage) -> bool:
        needle = self.value.strip(':').lower()
        for reaction in message.reactions:
            emoji = reaction.emoji
            if needle in ((emoji.name or '').lower(), (emoji.code or '').lower(), str(emoji.id or '')):
                return True
        return False

    def __repr__(self) -> str:
        return f'Reaction({self.value!r})'


class HasFilter(MessageFilter):
    KINDS = ('link', 'embed', 'file', 'video', 'image', 'sound', 'pin', 'invite')

    def __init__(self, kind: str) -> None:
        kind = kind.lower()
        if kind not in self.KINDS:
            raise FilterError(f'has:{kind} is not one of {", ".join(self.KINDS)}')
        self.kind = kind

    def matches(self, message: ExportMessage) -> bool:
        return message_has(message, self.kind)

    def __repr__(self) -> str:
        return f'Has({self.kind!r})'


class NegatedFilter(MessageFilter):
    def __init__(self, inner: MessageFilter) -> None:
        self.inner = inner

    def matches(self, message: ExportMessage) -> bool:
        return not self.inner.matches(message)

    def __repr__(self) -> str:
        return f'Not({self.inner!r})'


class BinaryFilter(MessageFilter):
    def __init__(self, left: MessageFilter, right: MessageFilter, is_or: bool) -> None:
        self.left, self.right, self.is_or = left, right, is_or

    def matches(self, message: ExportMessage) -> bool:
        if self.is_or:
            return self.left.matches(message) or self.right.matches(message)
        return self.left.matches(message) and self.right.matches(message)

    def __repr__(self) -> str:
        return f'({self.left!r} {"|" if self.is_or else "&"} {self.right!r})'


class _Parser:
    """
    A small recursive-descent parser for the grammar above. Whitespace
    between operands is an implicit ``&``; ``|`` and ``&`` may be padded
    with spaces.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0

    def parse(self) -> MessageFilter:
        self._skip_spaces()
        result = self._chained()
        self._skip_spaces()
        if self.pos < len(self.text):
            raise FilterError(f'Unexpected {self.text[self.pos]!r} at position {self.pos} in filter {self.text!r}.')
        return result

    def _peek(self) -> str:
        return self.text[self.pos] if self.pos < len(self.text) else ''

    def _skip_spaces(self) -> int:
        start = self.pos
        while self._peek() == ' ':
            self.pos += 1
        return self.pos - start

    def _chained(self) -> MessageFilter:
        left = self._operand()
        while True:
            save = self.pos
            spaces = self._skip_spaces()
            char = self._peek()
            if char in ('|', '&'):
                self.pos += 1
                self._skip_spaces()
                right = self._operand()
                left = BinaryFilter(left, right, is_or=(char == '|'))
                continue
            if spaces and char and char != ')':
                right = self._operand()
                left = BinaryFilter(left, right, is_or=False)
                continue
            self.pos = save
            return left

    def _operand(self) -> MessageFilter:
        char = self._peek()
        if char in ('-', '~'):
            self.pos += 1
            return NegatedFilter(self._group_or_primitive())
        return self._group_or_primitive()

    def _group_or_primitive(self) -> MessageFilter:
        if self._peek() == '(':
            self.pos += 1
            self._skip_spaces()
            inner = self._chained()
            self._skip_spaces()
            if self._peek() != ')':
                raise FilterError(f'Missing ")" in filter {self.text!r}.')
            self.pos += 1
            return inner
        return self._primitive()

    def _primitive(self) -> MessageFilter:
        for prefix, factory in (('from:', FromFilter), ('mentions:', MentionsFilter),
                                ('reaction:', ReactionFilter), ('has:', HasFilter)):
            if self.text[self.pos:self.pos + len(prefix)].lower() == prefix:
                save = self.pos
                self.pos += len(prefix)
                try:
                    value = self._string()
                except FilterError:
                    self.pos = save
                    break
                return factory(value)
        return ContainsFilter(self._string())

    def _string(self) -> str:
        char = self._peek()
        if char in ('"', "'"):
            quote = char
            self.pos += 1
            out = []
            while True:
                c = self._peek()
                if not c:
                    raise FilterError(f'Unterminated quote in filter {self.text!r}.')
                if c == '\\':
                    self.pos += 1
                    out.append(self._peek())
                    self.pos += 1
                    continue
                if c == quote:
                    self.pos += 1
                    return ''.join(out)
                out.append(c)
                self.pos += 1
        out = []
        while True:
            c = self._peek()
            if not c or c in _UNQUOTED_STOP:
                break
            if c == '\\':
                self.pos += 1
                out.append(self._peek())
                self.pos += 1
                continue
            out.append(c)
            self.pos += 1
        if not out:
            raise FilterError(f'Expected text at position {self.pos} in filter {self.text!r}.')
        return ''.join(out)
