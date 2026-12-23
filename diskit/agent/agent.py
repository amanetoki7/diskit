"""Watch configured Discord DMs and run tool-based or text-only turns."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator

from ..client.client import Client
from ..constants import RelationshipType
from ..errors import CannotSendToUser, UnknownUser
from ..message import Message
from .actions import ActionTurn
from .config import DEFAULT_SYSTEM_PROMPT, AgentConfig
from .context import (
    MEMORY_SYSTEM_PROMPT,
    ContextStore,
    apply_context_update,
    compact_context,
    default_data_dir,
    render_context_data,
)
from .history import DMHistory, in_dm, read_dm_history
from .llm import LLMError, OpenAICompatibleClient
from .reply import HANDOFF, RETRY_INSTRUCTION, hold_opening, identity_claim, requests_human
from .reservations import ReservationStore
from .thought import ThoughtFilter, strip_thoughts

logger = logging.getLogger('diskit.agent')


@dataclass(frozen=True)
class _IdleCheck:
    channel_id: str
    peer_id: str
    incoming_id: str
    latest_id: str


def _is_not_friend_error(exc: BaseException) -> bool:
    """Whether an API error means the recipient is not a friend / unreachable."""
    return (isinstance(exc, (CannotSendToUser, UnknownUser))
            or getattr(exc, 'code', None) in (50007, 10013))


def _refresh_due(record: dict[str, Any], now: datetime, hours: float) -> bool:
    if not hours:
        return False
    try:
        updated = datetime.fromisoformat(record['updated_at'])
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError):
        return True
    return now - updated >= timedelta(hours=hours)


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
        self._latest_incoming: dict[str, str] = {}
        self._direct_channels: set[str] = set()
        self._idle_timers: dict[str, asyncio.TimerHandle] = {}
        self._queue: asyncio.Queue[Message | _IdleCheck | None] | None = None

    @property
    def web_search(self) -> bool:
        """Whether action turns can look things up: enabled, and offered by this API."""
        return bool(self.config.web_search and getattr(self.llm, 'supports_web_search', False))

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
        if getattr(channel, 'is_dm', False):
            self._direct_channels.add(str(channel_id))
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
        if self.config.actions:
            # Do not retry writes or request friendship from an action turn.
            if (event.name == 'RELATIONSHIP_REMOVE'
                    or getattr(relationship, 'type', data.get('type')) == RelationshipType.BLOCKED):
                for channel, peers in self._channel_users.items():
                    if user_id in peers:
                        self._invalidate(channel)
            return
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
        if self.config.actions:
            return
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
        if str(message.channel_id) not in self.channel_ids or getattr(message, 'guild_id', None):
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

    async def _context(
        self,
        message: Message,
        self_id: str | None,
        now: datetime,
        *,
        peer_id: str,
        idle: bool = False,
    ) -> tuple[DMHistory, str]:
        """One history walk for both reply formats. Idle turns only read memory."""
        channel_id = str(message.channel_id)
        record = (self.context_store.load_record_for(channel_id, peer_id)
                  if self.config.history_days else None)
        saved = ContextStore.context_from_record(record)
        context = compact_context(saved)
        refresh = False
        cursor = ''
        if not idle and self.config.history_days and callable(getattr(self.client, 'get_messages', None)):
            refresh = saved is None or _refresh_due(
                record or {}, now, self.config.context_refresh_hours)
            if record and saved is not None:
                cursor = str(record.get('last_message_id') or '')
        history = await read_dm_history(
            self.client, self.config, message, self_id, now, refresh=refresh,
            after_id=cursor if cursor.isdecimal() else None, peer_id=peer_id,
        )
        if history.delta:
            memory_input = (
                f'{render_context_data(context)}\n'
                f'New messages within the last {self.config.history_days:g} days '
                f'(oldest first):\n{history.delta}')
            try:
                raw = await self.llm.complete([
                    {'role': 'system', 'content': MEMORY_SYSTEM_PROMPT},
                    {'role': 'user', 'content': memory_input},
                ], **self._llm_options())
                context = apply_context_update(context, strip_thoughts(raw))
                self.context_store.save_for(
                    channel_id, peer_id, context, now=now, last_message_id=message.id)
            except Exception:
                logger.warning('failed to update context for %s/%s',
                               channel_id, peer_id, exc_info=True)

        return history, render_context_data(context)

    async def _build_messages(
        self, message: Message, self_id: str | None, now: datetime,
    ) -> list[dict[str, str]]:
        history, memory = await self._context(message, self_id, now, peer_id=str(message.author.id))
        messages = []
        if self.config.system_prompt:
            messages.append({'role': 'system', 'content': self.config.system_prompt})
        if memory:
            messages.append({'role': 'user', 'content': memory})
        messages.extend(history.turns)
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

    async def _visible_deltas(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        if not self.config.stream:
            answer = await self.llm.complete(messages, **self._llm_options())
            yield strip_thoughts(answer).strip()
            return
        thought_filter = ThoughtFilter()
        async for token in self.llm.stream(messages, **self._llm_options()):
            if token and (visible := thought_filter.feed(token)):
                yield visible
        if tail := thought_filter.flush():
            yield tail

    async def _reply_deltas(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        """Check the opening before publishing. Never retry after a visible delta."""
        for attempt in range(2):
            checking = self.config.system_prompt == DEFAULT_SYSTEM_PROMPT
            pending = ''
            async for delta in self._visible_deltas(messages):
                if not checking:
                    yield delta
                    continue
                pending += delta
                if not self.config.stream or hold_opening(pending):
                    continue
                checking = False
                yield pending
            if not checking:
                return
            if pending.lstrip().startswith(HANDOFF):
                logger.info('manual reply requested by model')
                return
            if not identity_claim(pending):
                if pending:
                    yield pending
                return
            if attempt:
                logger.info('manual reply needed after repeated identity claim')
                return
            logger.info('retrying off-topic identity claim')
            system = {'role': 'system', 'content': DEFAULT_SYSTEM_PROMPT + '\n\n' + RETRY_INSTRUCTION}
            messages = [system, *messages[1:]]

    async def _generate_text(self, messages: list[dict[str, str]]) -> str:
        return ''.join([delta async for delta in self._reply_deltas(messages)]).strip()

    async def _send_answer(self, target: Message, answer: str) -> Message | None:
        if not answer:
            return None
        chunks = self._split(answer)
        first: Message | None = None
        for index, chunk in enumerate(chunks):
            sent = await self._send_reply(target, chunk, reply=index == 0)
            if first is None:
                first = sent
        return first

    async def _respond_stream(self, target: Message, messages: list[dict[str, str]]) -> Message | None:
        content = ''
        sent: list[Message] = []
        rendered: list[str] = []
        last_edit = 0.0
        interval = self.config.edit_interval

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

        async for visible in self._reply_deltas(messages):
            content += visible
            await flush(False)
        await flush(True)
        return sent[0] if sent else None

    # ---- action turns and optional idle decisions ----------------------

    def _invalidate(self, channel: str) -> None:
        """Invalidate older decisions immediately, even while the worker is busy."""
        self._latest_incoming.pop(channel, None)
        timer = self._idle_timers.pop(channel, None)
        if timer:
            timer.cancel()

    def _incoming(self, message: Message) -> None:
        self._invalidate(message.channel_id)
        self._latest_incoming[message.channel_id] = message.id

    def _schedule_idle(self, turn: ActionTurn) -> None:
        channel = turn.channel_id
        if (self._queue is None or turn.idle or not turn.ended or not turn.current()
                or turn.blocked
                or channel not in self.config.proactive_channel_ids
                or self._channel_users.get(channel) != {turn.peer_id}):
            return
        latest = turn.sent[-1] if turn.sent else turn.anchor
        check = _IdleCheck(channel, turn.peer_id, turn.anchor.id, latest.id)
        self._idle_timers[channel] = asyncio.get_running_loop().call_later(
            self.config.proactive_after, self._queue.put_nowait, check)

    async def _handle_idle(self, check: _IdleCheck) -> None:
        channel = check.channel_id
        if (not self.config.actions or channel not in self.config.proactive_channel_ids
                or channel not in self.channel_ids or not self._self_id
                or self._latest_incoming.get(channel) != check.incoming_id
                or self._channel_users.get(channel) != {check.peer_id}):
            return
        self._idle_timers.pop(channel, None)
        try:
            if channel not in self._direct_channels:
                self._track_channel(channel, await self.client.get_channel(channel))
                if (channel not in self._direct_channels
                        or self._channel_users.get(channel) != {check.peer_id}):
                    return
            # A manual reply, a deletion or an intervening incoming post
            # invalidates the single opportunity to start a conversation.
            page = await self.client.get_messages(channel, 1)
            if not page or page[0].id != check.latest_id:
                return
            latest = page[0]
            if not in_dm(latest, channel, check.peer_id, self._self_id, self.config.ignore_bots):
                return
            await self._action_turn(latest, check.peer_id, self._self_id, idle=check)
        except Exception as exc:
            logger.warning('idle check failed for %s (%s)', channel, type(exc).__name__)

    async def _action_turn(self, anchor: Message, peer_id: str, self_id: str | None,
                           *, idle: _IdleCheck | None = None) -> Message | None:
        channel = anchor.channel_id
        incoming_id = idle.incoming_id if idle else anchor.id

        def current() -> bool:
            return (channel in self.channel_ids
                    and self._latest_incoming.get(channel) == incoming_id
                    and (not idle or self._queue is not None))

        turn = ActionTurn(self, anchor, peer_id, self_id, idle=bool(idle), current=current)
        try:
            history, memory = await self._context(
                anchor, self_id, datetime.now(timezone.utc), peer_id=peer_id, idle=bool(idle))
            await turn.run(history, memory)
            self._schedule_idle(turn)
        except Exception as exc:
            # A write may already have succeeded. Never retry a whole turn,
            # queue its output or fall back to an unsolicited error message.
            code = getattr(exc, 'status_code', None) or getattr(exc, 'code', None)
            # Only the provider's own error fields are logged, never the request.
            detail = exc.detail if isinstance(exc, LLMError) else None
            logger.warning('DM action failed in %s (%s, code=%s)%s', channel,
                           type(exc).__name__, code, f': {detail}' if detail else '')
        logger.info('DM turn channel=%s trigger=%s sent=%d reactions=%d ended=%s searches=%d',
                    channel, 'idle' if idle else incoming_id, len(turn.sent), turn.reactions,
                    turn.ended, turn.searches)
        return turn.sent[0] if turn.sent else None

    async def handle_message(
        self,
        message: Message,
        *,
        self_id: str | None = None,
    ) -> Message | None:
        """
        Process a DM and return the first sent message, if any.
        Tool turns can also finish silently or with just a reaction.
        """
        if not self._matches(message, self_id):
            return None
        if self.config.actions:
            self._incoming(message)
        if self.config.system_prompt == DEFAULT_SYSTEM_PROMPT and requests_human(message.content):
            logger.info('manual reply requested for message %s', message.id)
            return None
        self._track_monitored_message(message)
        if self.config.actions:
            return await self._action_turn(message, str(message.author.id), self_id or self._self_id)

        await self._send_typing(message.channel_id)
        typing_task = asyncio.create_task(self._typing_keepalive(message.channel_id))
        try:
            effective_self_id = self_id or self._self_id
            channel_id = str(message.channel_id)
            peer_id = (str(message.author.id) if message.author is not None
                       else channel_id)
            messages = await self._build_messages(
                message, effective_self_id, datetime.now(timezone.utc))
            friend_ok = await self._check_friend(peer_id)

            if friend_ok is False:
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
            answer = await self._generate_text(messages)
            try:
                return await self._send_answer(message, answer)
            except Exception as exc:
                if _is_not_friend_error(exc):
                    await self._reserve_and_request(message, answer, reason='send_failed')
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

    async def _worker(self, queue: asyncio.Queue[Message | _IdleCheck | None]) -> None:
        while True:
            message = await queue.get()
            try:
                if message is None:
                    return
                if isinstance(message, _IdleCheck):
                    if self._queue is not None:
                        await self._handle_idle(message)
                    continue
                if (self.config.actions
                        and self._latest_incoming.get(message.channel_id) != message.id):
                    continue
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
        prompt = ('amanetoki-v2' if self.config.system_prompt == DEFAULT_SYSTEM_PROMPT
                  else 'custom' if self.config.system_prompt else 'none')
        logger.info('watching DM channels %s as %s (stream=%s, model=%s, prompt=%s, '
                    'actions=%s, proactive=%s, web_search=%s)', sorted(self.channel_ids),
                    self._self_id, self.config.stream and not self.config.actions,
                    self.config.model, prompt, self.config.actions,
                    self.config.proactive_channel_ids, self.config.actions and self.web_search)
        await self._sync_ready(ready)

        queue: asyncio.Queue[Message | _IdleCheck | None] = asyncio.Queue()
        self._queue = queue
        # A None entry holds the whole burst for a requested manual reply.
        bursts: dict[str, tuple[Message | None, asyncio.TimerHandle]] = {}

        def flush(channel: str) -> None:
            message, timer = bursts.pop(channel)
            timer.cancel()
            if message is not None and self._latest_incoming.get(channel) == message.id:
                queue.put_nowait(message)

        worker = asyncio.create_task(self._worker(queue), name='response-agent-worker')
        cancelled = False
        try:
            async for event in session:
                if event.name in ('RELATIONSHIP_ADD', 'RELATIONSHIP_UPDATE',
                                  'RELATIONSHIP_REMOVE'):
                    await self._handle_relationship_event(event)
                    continue
                if self.config.actions and event.name == 'MESSAGE_DELETE':
                    channel = str(event.data.get('channel_id'))
                    if self._latest_incoming.get(channel) == str(event.data.get('id')):
                        self._invalidate(channel)
                    continue
                if event.name != 'MESSAGE_CREATE' or event.message is None:
                    continue
                message = event.message
                if self._matches(message, self._self_id):
                    if self.config.actions:
                        self._incoming(message)
                        if self.config.burst_seconds:
                            channel = message.channel_id
                            manual = (self.config.system_prompt == DEFAULT_SYSTEM_PROMPT
                                      and requests_human(message.content))
                            if channel in bursts:
                                previous, previous_timer = bursts[channel]
                                previous_timer.cancel()
                                manual = manual or previous is None
                            timer = asyncio.get_running_loop().call_later(
                                self.config.burst_seconds, flush, channel)
                            bursts[channel] = (None if manual else message, timer)
                            continue
                    queue.put_nowait(message)
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            self._queue = None
            for timer in self._idle_timers.values():
                timer.cancel()
            self._idle_timers.clear()
            if cancelled:
                for _, timer in bursts.values():
                    timer.cancel()
                worker.cancel()
            else:
                for channel in list(bursts):
                    flush(channel)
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
