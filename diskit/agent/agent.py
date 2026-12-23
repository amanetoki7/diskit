"""
The Discord side of the response agent: watch one DM channel, show a typing
indicator while the model works, reply to the incoming message, and (in
stream mode) send on the first token and keep editing the reply.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from ..client.client import Client
from ..constants import RelationshipType
from ..errors import CannotSendToUser, UnknownUser
from ..message import Message
from .config import AgentConfig
from .context import (
    CONTEXT_SCHEMA_HINT,
    ContextStore,
    default_data_dir,
    format_history,
    parse_context_json,
    render_context_system_prompt,
)
from .llm import OpenAICompatibleClient
from .reservations import ReservationStore
from .thought import ThoughtFilter, strip_thoughts

logger = logging.getLogger('diskit.agent')


def _is_not_friend_error(exc: BaseException) -> bool:
    """Whether an API error means the recipient is not a friend / unreachable."""
    return (isinstance(exc, (CannotSendToUser, UnknownUser))
            or getattr(exc, 'code', None) in (50007, 10013))


def _message_timestamp(message: Any) -> datetime | None:
    value = getattr(message, 'timestamp', None)
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def _message_sort_key(message: Any) -> tuple[float, int]:
    timestamp = _message_timestamp(message)
    when = timestamp.timestamp() if timestamp is not None else 0.0
    raw_id = str(getattr(message, 'id', '') or '')
    ident = int(raw_id) if raw_id.isdigit() else 0
    return (when, ident)


class ResponseAgent:
    """
    Replies to messages in one DM channel using an OpenAI-compatible API.

    Parameters
    ----------
    client : :class:`diskit.Client`
        Logged in Discord client.
    config : :class:`AgentConfig`
        Target channel, model, stream mode and timing settings.
    llm : :class:`OpenAICompatibleClient` | None, default=None
        Optional custom client; one is created from `config` when omitted.
    context_store : :class:`ContextStore` | None, default=None
        Optional store override; defaults to a store under ``config.data_dir``.
    """

    def __init__(
        self,
        client: Client,
        config: AgentConfig,
        llm: OpenAICompatibleClient | None = None,
        context_store: ContextStore | None = None,
    ) -> None:
        self.client = client
        self.config = config
        self._owns_llm = llm is None
        self.llm = llm or OpenAICompatibleClient(
            config.api_key,
            model=config.model,
            base_url=config.base_url,
            timeout=config.request_timeout,
        )
        data_dir = config.data_dir or default_data_dir()
        self.context_store = context_store or ContextStore(data_dir)
        self.reservations = ReservationStore(data_dir)
        self.reservation_store = self.reservations
        channel_ids = getattr(config, 'channel_ids', None) or [config.channel_id]
        self.channel_ids: set[str] = {str(c) for c in channel_ids if str(c)}
        self._self_id: str | None = None
        self._session = None
        self._monitored_users: set[str] = set()
        self._channel_users: dict[str, set[str]] = {}
        self._friend_requested: set[str] = set()

    # ---- monitored targets, friendship and reservations ---------------

    def _track_user(self, channel_id: str, user_id: str | None) -> None:
        if not user_id:
            return
        user_id = str(user_id)
        if self._self_id is not None and user_id == str(self._self_id):
            return
        channel_id = str(channel_id)
        if channel_id not in self.channel_ids:
            return
        self._channel_users.setdefault(channel_id, set()).add(user_id)
        self._monitored_users.add(user_id)

    def _track_channel(self, channel_id: str, channel: Any) -> None:
        if str(channel_id) not in self.channel_ids or channel is None:
            return
        for user_id in getattr(channel, 'recipient_ids', None) or []:
            self._track_user(str(channel_id), str(user_id))
        for user in getattr(channel, 'recipients', None) or []:
            self._track_user(str(channel_id), str(getattr(user, 'id', '') or ''))

    def _is_monitored_user(self, user_id: str | None) -> bool:
        if user_id is None:
            return False
        user_id = str(user_id)
        if not user_id or user_id in ('', 'None'):
            return False
        return user_id in self._monitored_users

    def _track_monitored_message(self, message: Message) -> None:
        author = getattr(message, 'author', None)
        if author is not None:
            self._track_user(str(message.channel_id), str(getattr(author, 'id', '')))

    async def _check_friend(self, user_id: str) -> bool | None:
        """True/False from Client.is_friend, None when undetectable."""
        checker = getattr(self.client, 'is_friend', None)
        if checker is None:
            checker = getattr(self.client, 'check_friend', None)
        if checker is None:
            return None
        try:
            return bool(await checker(user_id))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning('failed to check friendship with %s', user_id, exc_info=True)
            return None

    async def _request_friend(self, user_id: str, *, force: bool = False) -> bool:
        """Sends a friend request only for monitored users, avoiding repeats."""
        if not self._is_monitored_user(user_id):
            return False
        user_id = str(user_id)
        if not force and user_id in self._friend_requested:
            return False
        add_friend = getattr(self.client, 'add_friend', None)
        if add_friend is None:
            return False
        self._friend_requested.add(user_id)
        try:
            await add_friend(user_id)
        except asyncio.CancelledError:
            self._friend_requested.discard(user_id)
            raise
        except Exception:
            self._friend_requested.discard(user_id)
            logger.warning('failed to send friend request to %s', user_id, exc_info=True)
            return False
        logger.info('sent friend request to monitored user %s', user_id)
        return True

    async def _reserve_and_request(self, message: Message, content: str, *,
                                   reason: str = 'not_friend') -> dict | None:
        if not content or not content.strip():
            return None
        channel_id = str(message.channel_id)
        if channel_id not in self.channel_ids:
            return None
        self._track_monitored_message(message)
        author = getattr(message, 'author', None)
        user_id = str(getattr(author, 'id', '') or '')
        record = self.reservations.add(
            channel_id, user_id, content,
            reply_to_message_id=str(getattr(message, 'id', '') or '') or None,
            reason=reason,
        )
        logger.info('reserved reply for channel %s user %s (%s)',
                    channel_id, user_id, reason)
        if user_id:
            await self._request_friend(user_id)
        return record

    async def _deliver_reservations(self, *, user_id: str | None = None,
                                    channel_id: str | None = None) -> int:
        """Sends reserved replies now that the user is a friend again."""
        records = self.reservations.all()
        delivered = 0
        for record in records:
            rec_channel = str(record.get('channel_id'))
            rec_user = str(record.get('user_id'))
            if rec_channel not in self.channel_ids:
                continue
            if user_id is not None and rec_user != str(user_id):
                continue
            if channel_id is not None and rec_channel != str(channel_id):
                continue
            # The reservation itself is scoped to a monitored channel.
            self._track_user(rec_channel, rec_user)
            if not self._is_monitored_user(rec_user):
                continue
            content = str(record.get('content') or '')
            if not content.strip():
                self.reservations.remove(str(record.get('id')))
                continue
            try:
                chunks = self._split(content)
                for index, chunk in enumerate(chunks):
                    kwargs: dict[str, Any] = {}
                    reply_to = record.get('reply_to_message_id')
                    if index == 0 and reply_to:
                        kwargs['reply_to'] = reply_to
                        kwargs['mention_author'] = self.config.mention_author
                    await self.client.send_message(rec_channel, chunk, **kwargs)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if _is_not_friend_error(exc):
                    logger.info('reservation for %s/%s still blocked by non-friend',
                                rec_channel, rec_user)
                    await self._request_friend(rec_user)
                else:
                    logger.warning('failed to deliver reservation %s',
                                   record.get('id'), exc_info=True)
                continue
            self.reservations.remove(str(record.get('id')))
            delivered += 1
            logger.info('delivered reserved reply for channel %s user %s',
                        rec_channel, rec_user)
        return delivered

    async def _handle_relationship_event(self, event: Any) -> None:
        data = event.data if isinstance(event.data, dict) else {}
        relationship = event.relationship
        user_id = None
        if relationship is not None:
            user_id = getattr(relationship, 'id', None)
        if not user_id:
            user_id = data.get('id') or data.get('user_id')
        if not user_id:
            return
        user_id = str(user_id)
        # Only monitored channels' peers trigger friend requests / delivery.
        if not self._is_monitored_user(user_id):
            # A stored reservation already proves this is a monitored talk.
            for record in self.reservations.all():
                rec_channel = str(record.get('channel_id'))
                if (str(record.get('user_id')) == user_id
                        and rec_channel in self.channel_ids):
                    self._track_user(rec_channel, user_id)
                    break
        if not self._is_monitored_user(user_id):
            return
        if event.name == 'RELATIONSHIP_REMOVE':
            self._friend_requested.discard(user_id)
            await self._request_friend(user_id)
            return
        rel_type = getattr(relationship, 'type', None)
        if rel_type is None:
            rel_type = data.get('type')
        if rel_type == int(RelationshipType.FRIEND):
            self._friend_requested.discard(user_id)
            await self._deliver_reservations(user_id=user_id)
        elif rel_type == int(RelationshipType.INCOMING_REQUEST):
            await self._request_friend(user_id, force=True)
        elif rel_type == int(RelationshipType.OUTGOING_REQUEST):
            self._friend_requested.add(user_id)

    async def _sync_ready(self, ready: Any) -> None:
        """Loads monitored channel recipients and delivers friend reservations."""
        if ready is None:
            return
        get_channel = getattr(ready, 'get_channel', None)
        if callable(get_channel):
            for channel_id in self.channel_ids:
                channel = get_channel(channel_id)
                if channel is not None:
                    self._track_channel(channel_id, channel)
        for channel in getattr(ready, 'private_channels', None) or []:
            channel_id = str(getattr(channel, 'id', '') or '')
            if channel_id in self.channel_ids:
                self._track_channel(channel_id, channel)
        friend_ids: set[str] = set()
        for relationship in getattr(ready, 'relationships', None) or []:
            try:
                if getattr(relationship, 'is_friend', False):
                    friend_ids.add(str(relationship.id))
            except Exception:
                continue
        for user_id in list(friend_ids):
            if self._is_monitored_user(user_id):
                await self._deliver_reservations(user_id=user_id)
        # If reservations exist for a monitored user who is not a friend yet,
        # request friendship on startup as well.
        for record in self.reservations.all():
            rec_channel = str(record.get('channel_id'))
            rec_user = str(record.get('user_id'))
            if rec_channel in self.channel_ids and rec_user:
                self._track_user(rec_channel, rec_user)
                if rec_user not in friend_ids:
                    await self._request_friend(rec_user)

    # ---- filtering ----------------------------------------------------

    def _matches(self, message: Message, self_id: str | None = None) -> bool:
        if str(message.channel_id) not in self.channel_ids:
            return False
        author = message.author
        if author is None:
            return False
        if self_id is not None and str(author.id) == str(self_id):
            return False
        if self._self_id is not None and str(author.id) == str(self._self_id):
            return False
        if self.config.ignore_bots and getattr(author, 'bot', False):
            return False
        if getattr(message, 'webhook_id', None):
            return False
        if getattr(message, 'is_system', False):
            return False
        return True

    # ---- typing indicator ---------------------------------------------

    async def _send_typing(self, channel_id: str) -> None:
        try:
            await self.client.trigger_typing(channel_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning('failed to send typing indicator', exc_info=True)

    async def _typing_keepalive(self, channel_id: str) -> None:
        try:
            while True:
                await asyncio.sleep(self.config.typing_interval)
                await self._send_typing(channel_id)
        except asyncio.CancelledError:
            raise

    # ---- message generation -------------------------------------------

    # ---- per-user context and recent turns ----------------------------

    async def _fetch_history(
        self,
        channel_id: str,
        days: float,
        now: datetime,
    ) -> list[Message] | None:
        """
        Reads channel history back to ``now - days`` (oldest first).

        Returns None when the client has no ``get_messages`` method (older
        minimal fakes); on HTTP errors it logs and returns an empty list so
        the current message still gets a reply.
        """
        getter = getattr(self.client, 'get_messages', None)
        if getter is None:
            return None
        cutoff = now - timedelta(days=max(0.0, float(days)))
        messages: list[Message] = []
        seen: set[str] = set()
        try:
            page = await getter(channel_id, 100)
            pages = 0
            while page and pages < 100:
                pages += 1
                page_has_older = False
                for item in page:
                    message_id = str(getattr(item, 'id', ''))
                    timestamp = _message_timestamp(item)
                    if timestamp is not None and timestamp < cutoff:
                        page_has_older = True
                        continue
                    if message_id and message_id in seen:
                        continue
                    if message_id:
                        seen.add(message_id)
                    messages.append(item)
                if page_has_older:
                    break
                next_page = getattr(page, 'next', None)
                if next_page is None:
                    break
                page = await next_page()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning('failed to read history for channel %s', channel_id, exc_info=True)
            return []
        messages.sort(key=_message_sort_key)
        return messages

    @staticmethod
    def _with_target(history: list[Message], target: Message) -> list[Message]:
        target_id = str(getattr(target, 'id', ''))
        if any(str(getattr(item, 'id', '')) == target_id for item in history):
            return list(history)
        result = list(history)
        result.append(target)
        result.sort(key=_message_sort_key)
        return result

    @staticmethod
    def _within_days(history: list[Message], days: float, now: datetime) -> list[Message]:
        cutoff = now - timedelta(days=max(0.0, float(days)))
        selected: list[Message] = []
        for item in history:
            timestamp = _message_timestamp(item)
            if timestamp is None or timestamp >= cutoff:
                selected.append(item)
        return selected

    @staticmethod
    def _content_text(message: Any) -> str:
        content = getattr(message, 'content', '') or ''
        attachments = getattr(message, 'attachments', None) or []
        if attachments:
            names = [getattr(a, 'filename', str(a)) for a in attachments]
            suffix = ' '.join(f'[attachment:{n}]' for n in names)
            content = f'{content} {suffix}'.strip()
        return content

    def _build_turns(
        self,
        history: list[Message],
        target: Message,
        self_id: str | None,
    ) -> list[dict[str, str]]:
        turns: list[dict[str, str]] = []
        for item in history:
            author = getattr(item, 'author', None)
            if author is None or getattr(item, 'is_system', False):
                continue
            content = self._content_text(item)
            if not content:
                continue
            role = ('assistant' if self_id is not None
                    and str(getattr(author, 'id', '')) == str(self_id) else 'user')
            turns.append({'role': role, 'content': content})
        if not any(getattr(item, 'id', None) == getattr(target, 'id', None)
                   for item in history):
            turns.append({'role': 'user', 'content': self._content_text(target)})
        if not turns:
            turns.append({'role': 'user', 'content': self._content_text(target)})
        return turns

    async def _initialize_context(
        self,
        message: Message,
        history: list[Message],
        peer_id: str,
        self_id: str | None,
        now: datetime,
    ) -> dict[str, Any]:
        formatted = format_history(
            history, self_id, max_chars=self.config.max_history_chars)
        if not formatted:
            formatted = format_history([message], self_id) or (
                f'user: {self._content_text(message)}')
        system = (
            'You maintain a persistent memory profile for a Discord DM assistant. '
            'Read the chat history and return ONLY a valid JSON object with these keys: '
            f'{CONTEXT_SCHEMA_HINT}. Summarize facts about the other person, the '
            'relationship, both people\'s speaking style/tone, recurring topics and '
            'important facts. Do not invent details; write values in the language '
            'used in the conversation.'
        )
        user = (
            f'Other user Discord id: {peer_id}\n'
            f'Chat history from the last {self.config.history_days:g} days '
            f'(oldest first):\n{formatted}\n\n'
            'Return only the JSON object.'
        )
        raw = await self.llm.complete(
            [{'role': 'system', 'content': system},
             {'role': 'user', 'content': user}],
            **self._llm_options(),
        )
        text = strip_thoughts(raw).strip() if isinstance(raw, str) else ''
        return parse_context_json(text)

    def _build_messages(
        self,
        message: Message,
        *,
        context: dict[str, Any] | None = None,
        turns: list[dict[str, str]] | None = None,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        system = render_context_system_prompt(self.config.system_prompt, context)
        if system:
            messages.append({'role': 'system', 'content': system})
        if turns is None:
            turns = [{'role': 'user', 'content': message.content or ''}]
        messages.extend(turns)
        return messages

    def _llm_options(self) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if self.config.max_tokens is not None:
            options['max_tokens'] = self.config.max_tokens
        if self.config.temperature is not None:
            options['temperature'] = self.config.temperature
        return options

    async def _send_reply(self, target: Message, content: str, *, reply: bool = True) -> Message:
        kwargs: dict[str, Any] = {}
        if reply:
            kwargs['reply_to'] = target
            kwargs['mention_author'] = self.config.mention_author
        return await self.client.send_message(target.channel_id, content, **kwargs)

    async def _edit_reply(self, message: Message, content: str) -> Message:
        return await self.client.edit_message(message.channel_id, message.id, content)

    def _split(self, text: str) -> list[str]:
        limit = self.config.max_message_length
        return [text[i:i + limit] for i in range(0, len(text), limit)]

    async def _generate_text(self, messages: list[dict[str, Any]]) -> str:
        """Generates a full visible answer (used when delivery is reserved)."""
        if self.config.stream:
            content = ''
            thought_filter = ThoughtFilter()
            async for token in self.llm.stream(messages, **self._llm_options()):
                if token:
                    content += thought_filter.feed(token)
            content += thought_filter.flush()
            return content.strip()
        answer = await self.llm.complete(messages, **self._llm_options())
        return strip_thoughts(answer).strip()

    async def _send_answer(self, target: Message, answer: str) -> Message | None:
        answer = strip_thoughts(answer).strip()
        if not answer:
            return None
        chunks = self._split(answer)
        first: Message | None = None
        for index, chunk in enumerate(chunks):
            sent = await self._send_reply(target, chunk, reply=index == 0)
            if first is None:
                first = sent
        return first

    async def _respond_stream(self, target: Message, messages: list[dict[str, Any]]) -> Message | None:
        content = ''
        sent: list[Message] = []
        rendered: list[str] = []
        last_edit = 0.0
        limit = self.config.max_message_length
        interval = self.config.edit_interval
        thought_filter = ThoughtFilter()

        async def flush(force: bool) -> None:
            nonlocal content, last_edit
            if not content.strip():
                if not sent:
                    # Drop whitespace/newlines that only separated a hidden
                    # thought block from the answer.
                    content = ''
                return
            if not sent:
                content = content.lstrip()
            segments = self._split(content)
            now = time.monotonic()

            # New 2000-character segments become new messages. The first one
            # is the reply to the incoming message.
            for index in range(len(sent), len(segments)):
                message = await self._send_reply(
                    target, segments[index], reply=index == 0)
                sent.append(message)
                rendered.append(segments[index])
                last_edit = now

            # Completed earlier segments must hold their exact full text
            # before the final segment keeps growing.
            for index in range(len(sent) - 1):
                if rendered[index] != segments[index]:
                    sent[index] = await self._edit_reply(sent[index], segments[index])
                    rendered[index] = segments[index]
                    last_edit = now

            last = len(sent) - 1
            if last < 0:
                return
            if rendered[last] != segments[last] and (force or now - last_edit >= interval):
                sent[last] = await self._edit_reply(sent[last], segments[last])
                rendered[last] = segments[last]
                last_edit = now

        stream = self.llm.stream(messages, **self._llm_options())
        async for token in stream:
            if not token:
                continue
            visible = thought_filter.feed(token)
            if visible:
                content += visible
                await flush(False)
        tail = thought_filter.flush()
        if tail:
            content += tail
            await flush(False)
        await flush(True)
        return sent[0] if sent else None

    async def handle_message(
        self,
        message: Message,
        *,
        self_id: str | None = None,
    ) -> Message | None:
        """
        Handles one incoming message: typing indicator, API call, reply
        (or streaming reply edits). Returns the first sent message, if any.
        Exceptions from the API are logged (and optionally answered with
        ``config.error_reply``) instead of killing the agent loop.
        """
        if not self._matches(message, self_id):
            return None
        self._track_monitored_message(message)

        await self._send_typing(message.channel_id)
        typing_task = asyncio.create_task(self._typing_keepalive(message.channel_id))
        try:
            effective_self_id = self_id or self._self_id
            channel_id = str(message.channel_id)
            peer_id = (str(message.author.id) if message.author is not None
                       else channel_id)
            now = datetime.now(timezone.utc)
            has_history = getattr(self.client, 'get_messages', None) is not None
            # Context is scoped to both the DM channel and its peer, so each
            # configured DISCORD_CHANNEL_ID keeps its own memory.
            context = self.context_store.load_for(channel_id, peer_id)
            history: list[Message] | None = None

            if context is None and has_history:
                history = await self._fetch_history(
                    message.channel_id, self.config.history_days, now) or []
                history = self._with_target(history, message)
                try:
                    context = await self._initialize_context(
                        message, history, peer_id, effective_self_id, now)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception('failed to build user context for %s', peer_id)
                    context = None
                if context is not None:
                    try:
                        self.context_store.save_for(
                            channel_id, peer_id, context, now=now)
                    except OSError:
                        logger.warning('failed to save user context for %s/%s',
                                       channel_id, peer_id, exc_info=True)

            turns: list[dict[str, str]] | None = None
            if has_history:
                if (history is not None
                        and self.config.turn_days <= self.config.history_days):
                    turn_history = self._within_days(
                        history, self.config.turn_days, now)
                else:
                    turn_history = await self._fetch_history(
                        message.channel_id, self.config.turn_days, now)
                turn_history = self._with_target(turn_history or [], message)
                turns = self._build_turns(turn_history, message, effective_self_id)

            messages = self._build_messages(message, context=context, turns=turns)
            friend_ok = await self._check_friend(peer_id)

            if friend_ok is False:
                await self._request_friend(peer_id)
                # Cannot send to a non-friend: generate the reply now and
                # keep it in the reservation queue until friendship exists.
                text = await self._generate_text(messages)
                if text:
                    await self._reserve_and_request(message, text, reason='not_friend')
                return None

            if friend_ok is True:
                await self._deliver_reservations(user_id=peer_id, channel_id=channel_id)

            if self.config.stream:
                try:
                    return await self._respond_stream(message, messages)
                except Exception as exc:
                    if _is_not_friend_error(exc):
                        text = await self._generate_text(messages)
                        await self._reserve_and_request(message, text, reason='send_failed')
                        return None
                    raise
            answer = await self.llm.complete(messages, **self._llm_options())
            try:
                return await self._send_answer(message, answer)
            except Exception as exc:
                if _is_not_friend_error(exc):
                    await self._reserve_and_request(
                        message, strip_thoughts(answer).strip(), reason='send_failed')
                    return None
                raise
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('failed to generate a reply for message %s', message.id)
            if self.config.error_reply:
                try:
                    return await self._send_reply(message, self.config.error_reply)
                except Exception:
                    logger.exception('failed to send error reply')
            return None
        finally:
            typing_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await typing_task

    # ---- gateway loop -------------------------------------------------

    async def _worker(self, queue: 'asyncio.Queue[Message | None]') -> None:
        while True:
            message = await queue.get()
            try:
                if message is None:
                    return
                await self.handle_message(message, self_id=self._self_id)
            finally:
                queue.task_done()

    async def run(self) -> None:
        """Connects to the gateway and processes messages until cancelled."""
        session = await self.client.connect_gateway()
        self._session = session
        ready = getattr(session, 'ready', None)
        if ready is not None and getattr(ready, 'user', None) is not None:
            self._self_id = str(ready.user.id)
        logger.info('watching DM channels %s as %s (stream=%s, model=%s)',
                    sorted(self.channel_ids), self._self_id, self.config.stream,
                    self.config.model)
        await self._sync_ready(ready)

        queue: asyncio.Queue[Message | None] = asyncio.Queue()
        worker = asyncio.create_task(self._worker(queue), name='response-agent-worker')
        cancelled = False
        try:
            async for event in session:
                if event.name in ('RELATIONSHIP_ADD', 'RELATIONSHIP_UPDATE',
                                  'RELATIONSHIP_REMOVE'):
                    await self._handle_relationship_event(event)
                    continue
                if event.name != 'MESSAGE_CREATE' or event.message is None:
                    continue
                message = event.message
                if self._matches(message, self._self_id):
                    await queue.put(message)
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if cancelled:
                worker.cancel()
            else:
                await queue.put(None)
            try:
                if cancelled:
                    with contextlib.suppress(asyncio.CancelledError):
                        await worker
                else:
                    await worker
            finally:
                self._session = None
                await session.close()
                if self._owns_llm:
                    await self.llm.aclose()

    async def aclose(self) -> None:
        """Closes the LLM HTTP client when this agent created it."""
        if self._owns_llm:
            await self.llm.aclose()
