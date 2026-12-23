"""
The gateway: Discord's WebSocket, where everything the web client shows
actually arrives.

The REST API answers questions; the gateway pushes the answers before you
ask. New messages, edits, reactions, typing, presence, friend requests and
the big READY dump (every guild, DM and relationship of the account) all
come through here, which is why the web client makes only a handful of HTTP
calls after loading.

Protocol, as measured on 2026-12-23 against
``wss://gateway.discord.gg/?encoding=json&v=9&compress=zlib-stream``:

1. Server sends HELLO (op 10) with ``heartbeat_interval`` (41250 ms).
2. Client sends IDENTIFY (op 2): token, ``capabilities``, ``properties``
   (the same object as the ``x-super-properties`` header), ``client_state``.
3. Server sends READY (op 0, ``t: "READY"``) - about 700 KB of JSON for an
   account in a dozen guilds - then READY_SUPPLEMENTAL.
4. Client sends HEARTBEAT (op 1) with the last sequence every
   ``heartbeat_interval`` ms; server answers HEARTBEAT_ACK (op 11). Two
   missed ACKs mean the connection is dead and must be resumed.

Server frames are binary: a single zlib stream, each message terminated by
``00 00 ff ff`` (Z_SYNC_FLUSH), so the decompressor is kept for the life of
the connection and fed frame by frame. Client frames are plain JSON text.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
import zlib
from collections import deque
from datetime import datetime
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, NamedTuple

from .channel import Channel, channel_from_data
from .constants import (
    DOMAIN,
    GATEWAY_CAPABILITIES,
    GATEWAY_FATAL_CLOSE_CODES,
    GATEWAY_NO_RESUME_CLOSE_CODES,
    GATEWAY_QUERY,
    GATEWAY_URL,
    GatewayOpcode as Op,
    Status,
)
from .errors import GatewayClosed, GatewayError, InvalidToken
from .guild import Guild
from .message import Message
from .settings_proto import StatusSettings, custom_status_activity
from .user import ClientUser, Member, Relationship, User
from .utils import as_id

if TYPE_CHECKING:
    from .client.client import Client


ZLIB_SUFFIX = b'\x00\x00\xff\xff'


class ReadyEvent:
    """
    The READY payload: the whole account state in one object.

    Attributes
    ----------
    user : :class:`ClientUser`
    guilds : list[:class:`Guild`]
        Every guild, with channels, roles and emojis inline.
    private_channels : list[:class:`Channel`]
        Every DM and group DM, recipients resolved from :attr:`users`.
    relationships : list[:class:`Relationship`]
        Friends, blocks and pending requests, users resolved likewise.
    users : dict[:class:`str`, :class:`User`]
        Everyone referenced by the above, keyed by id.
    session_id : :class:`str`
    resume_gateway_url : :class:`str`
    read_states : list[:class:`dict`]
        Per-channel ``last_message_id`` / ``mention_count`` you have seen.
    country_code : :class:`str` | None
    """

    def __init__(self, client: Client, data: dict) -> None:
        self._client = client
        self._data = data
        self.users: dict[str, User] = {}
        for u in data.get('users') or []:
            if isinstance(u, dict) and u.get('id') is not None:
                self.users[str(u['id'])] = User(client, u)
        self.user: ClientUser = ClientUser(client, data['user'])
        self.guilds: list[Guild] = [
            Guild(client, g) for g in data.get('guilds') or [] if isinstance(g, dict)]
        self.private_channels: list[Channel] = [
            channel_from_data(client, c, self.users)
            for c in data.get('private_channels') or [] if isinstance(c, dict)]
        self.relationships: list[Relationship] = []
        for r in data.get('relationships') or []:
            if not isinstance(r, dict):
                continue
            user = self.users.get(str(r.get('id') or r.get('user_id')))
            self.relationships.append(Relationship(client, r, user))
        self.session_id: str = data.get('session_id', '')
        self.resume_gateway_url: str = data.get('resume_gateway_url') or GATEWAY_URL
        read_state = data.get('read_state')
        self.read_states: list[dict] = (
            read_state.get('entries', []) if isinstance(read_state, dict) else (read_state or []))
        self.country_code: str | None = data.get('country_code')
        self.api_version: int | None = data.get('v')
        # READY carries the protobuf settings; the status section is the
        # one worth decoding (custom status, online status).
        self.status_settings: StatusSettings | None = None
        proto = data.get('user_settings_proto')
        if isinstance(proto, str) and proto:
            try:
                self.status_settings = StatusSettings.from_preloaded(proto)
            except Exception:
                self.status_settings = None

    @property
    def custom_status(self):
        """The stored custom status, from the settings in READY."""
        return self.status_settings.custom_status if self.status_settings else None

    @property
    def friends(self) -> list[Relationship]:
        return [r for r in self.relationships if r.is_friend]

    @property
    def dm_channels(self) -> list[Channel]:
        return [c for c in self.private_channels if c.is_dm]

    def get_user(self, user_id: str) -> User | None:
        return self.users.get(str(user_id))

    def get_guild(self, guild_id: str) -> Guild | None:
        guild_id = str(guild_id)
        for g in self.guilds:
            if g.id == guild_id:
                return g
        return None

    def get_channel(self, channel_id: str) -> Channel | None:
        """A DM or guild channel by id, from the inline lists."""
        channel_id = str(channel_id)
        for c in self.private_channels:
            if c.id == channel_id:
                return c
        for g in self.guilds:
            c = g.get_channel(channel_id)
            if c is not None:
                return c
        return None

    def __repr__(self) -> str:
        return (f'<ReadyEvent user={self.user!r} guilds={len(self.guilds)} '
                f'private_channels={len(self.private_channels)}>')


class MessageDeleteEvent(NamedTuple):
    id: str
    channel_id: str
    guild_id: str | None


class ReactionEvent(NamedTuple):
    user_id: str
    channel_id: str
    message_id: str
    guild_id: str | None
    emoji: dict
    member: Member | None
    burst: bool
    message_author_id: str | None

    @property
    def emoji_string(self) -> str:
        if self.emoji.get('id'):
            return f'{self.emoji.get("name")}:{self.emoji["id"]}'
        return self.emoji.get('name') or ''


class TypingEvent(NamedTuple):
    channel_id: str
    user_id: str
    timestamp: int
    guild_id: str | None
    member: Member | None


class PresenceEvent(NamedTuple):
    user: User | None
    user_id: str
    status: str
    activities: list[dict]
    client_status: dict
    guild_id: str | None


class SettingsUpdateEvent(NamedTuple):
    """
    ``USER_SETTINGS_PROTO_UPDATE``: the protobuf settings changed (from any
    device). ``status`` is decoded for type 1; ``proto`` is the whole message.
    """
    type: int
    proto: bytes
    status: StatusSettings | None
    partial: bool


class GatewayEvent:
    """
    One dispatch from the gateway.

    Attributes
    ----------
    name : :class:`str`
        The event type, e.g. ``MESSAGE_CREATE``.
    data : :class:`dict`
        The raw ``d`` payload.
    parsed : Any
        The model built from it, when the library knows the event:
        :class:`Message`, :class:`Channel`, :class:`Guild`,
        :class:`Relationship`, :class:`ReadyEvent`, :class:`ReactionEvent`,
        :class:`TypingEvent`, :class:`PresenceEvent` or
        :class:`MessageDeleteEvent`. None otherwise.
    sequence : :class:`int` | None
    """

    __slots__ = ('name', 'data', 'parsed', 'sequence')

    def __init__(self, name: str, data: Any, parsed: Any = None,
                 sequence: int | None = None) -> None:
        self.name = name
        self.data = data
        self.parsed = parsed
        self.sequence = sequence

    @property
    def message(self) -> Message | None:
        return self.parsed if isinstance(self.parsed, Message) else None

    @property
    def channel(self) -> Channel | None:
        return self.parsed if isinstance(self.parsed, Channel) else None

    @property
    def guild(self) -> Guild | None:
        return self.parsed if isinstance(self.parsed, Guild) else None

    @property
    def relationship(self) -> Relationship | None:
        return self.parsed if isinstance(self.parsed, Relationship) else None

    @property
    def ready(self) -> ReadyEvent | None:
        return self.parsed if isinstance(self.parsed, ReadyEvent) else None

    @property
    def reaction(self) -> ReactionEvent | None:
        return self.parsed if isinstance(self.parsed, ReactionEvent) else None

    @property
    def typing(self) -> TypingEvent | None:
        return self.parsed if isinstance(self.parsed, TypingEvent) else None

    @property
    def presence(self) -> PresenceEvent | None:
        return self.parsed if isinstance(self.parsed, PresenceEvent) else None

    @property
    def settings(self) -> SettingsUpdateEvent | None:
        return self.parsed if isinstance(self.parsed, SettingsUpdateEvent) else None

    def __repr__(self) -> str:
        return f'<GatewayEvent name="{self.name}" parsed={self.parsed!r}>'


def _parse_event(client: Client, name: str, data: Any) -> Any:
    """Builds the model for a dispatch, or returns None for unknown ones."""
    if not isinstance(data, dict):
        return None
    try:
        if name == 'READY':
            return ReadyEvent(client, data)
        if name in ('MESSAGE_CREATE', 'MESSAGE_UPDATE'):
            if 'channel_id' in data and 'id' in data:
                return Message(client, data)
            return None
        if name == 'MESSAGE_DELETE':
            return MessageDeleteEvent(
                str(data['id']), str(data['channel_id']),
                str(data['guild_id']) if data.get('guild_id') else None)
        if name in ('MESSAGE_REACTION_ADD', 'MESSAGE_REACTION_REMOVE'):
            member = data.get('member')
            guild_id = str(data['guild_id']) if data.get('guild_id') else None
            return ReactionEvent(
                str(data['user_id']), str(data['channel_id']), str(data['message_id']),
                guild_id, data.get('emoji') or {},
                Member(client, member, guild_id) if isinstance(member, dict) else None,
                bool(data.get('burst', False)),
                str(data['message_author_id']) if data.get('message_author_id') else None)
        if name == 'TYPING_START':
            member = data.get('member')
            guild_id = str(data['guild_id']) if data.get('guild_id') else None
            return TypingEvent(
                str(data['channel_id']), str(data['user_id']), data.get('timestamp') or 0,
                guild_id, Member(client, member, guild_id) if isinstance(member, dict) else None)
        if name == 'PRESENCE_UPDATE':
            user = data.get('user') or {}
            return PresenceEvent(
                User(client, user) if user.get('username') is not None else None,
                str(user.get('id')), data.get('status', 'offline'),
                data.get('activities') or [], data.get('client_status') or {},
                str(data['guild_id']) if data.get('guild_id') else None)
        if name in ('CHANNEL_CREATE', 'CHANNEL_UPDATE', 'CHANNEL_DELETE',
                    'THREAD_CREATE', 'THREAD_UPDATE', 'THREAD_DELETE'):
            return channel_from_data(client, data)
        if name in ('GUILD_CREATE', 'GUILD_UPDATE', 'GUILD_DELETE'):
            return Guild(client, data)
        if name in ('RELATIONSHIP_ADD', 'RELATIONSHIP_UPDATE', 'RELATIONSHIP_REMOVE'):
            return Relationship(client, data)
        if name == 'USER_UPDATE':
            return ClientUser(client, data)
        if name == 'USER_SETTINGS_PROTO_UPDATE':
            import base64
            settings = data.get('settings') or {}
            kind = int(settings.get('type') or 0)
            proto = base64.b64decode(settings.get('proto') or '')
            status = StatusSettings.from_preloaded(proto) if kind == 1 and proto else None
            return SettingsUpdateEvent(kind, proto, status, bool(data.get('partial', False)))
    except (KeyError, TypeError, ValueError):
        # A shape the model did not expect must not kill the event loop;
        # the raw payload is still on the event.
        return None
    return None


class GatewaySession:
    """
    A live connection to the gateway, iterated for events.

    Examples
    --------
    >>> session = await client.connect_gateway()
    >>> ready = await session.wait_ready()
    >>> print(ready.user, len(ready.guilds))
    >>> async for event in session:
    ...     if event.name == 'MESSAGE_CREATE':
    ...         print(event.message.author, event.message.content)

    Parameters
    ----------
    client : :class:`Client`
    presence : :class:`dict` | None
        Initial presence, e.g. ``{'status': 'idle'}``. Defaults to online.
    auto_reconnect : :class:`bool`, default=True
        Resume (or re-identify) after a dropped connection instead of
        raising :class:`GatewayClosed`.
    capabilities : :class:`int`
        The capability bitfield to identify with.

    Attributes
    ----------
    session_id : :class:`str` | None
    sequence : :class:`int` | None
        Last sequence number seen; sent with heartbeats and RESUME.
    resume_gateway_url : :class:`str` | None
    ready : :class:`ReadyEvent` | None
        Set once READY arrived.
    latency : :class:`float` | None
        Seconds between the last heartbeat and its ACK.
    """

    def __init__(
        self,
        client: Client,
        presence: dict | None = None,
        auto_reconnect: bool = True,
        capabilities: int = GATEWAY_CAPABILITIES
    ) -> None:
        self._client = client
        self.presence = presence or {'status': Status.ONLINE, 'since': 0, 'activities': [], 'afk': False}
        self.auto_reconnect = auto_reconnect
        self.capabilities = capabilities

        self.session_id: str | None = None
        self.sequence: int | None = None
        self.resume_gateway_url: str | None = None
        self.ready: ReadyEvent | None = None
        self.latency: float | None = None

        self._ws = None
        self._inflator = None
        self._buffer = bytearray()
        self._heartbeat_task: asyncio.Task | None = None
        self._heartbeat_interval: float | None = None
        self._ack_pending = False
        self._last_heartbeat: float | None = None
        self._closing = False
        self._queue: deque[GatewayEvent] = deque()
        self._reconnect_attempts = 0

    # ---- connection -------------------------------------------------

    @property
    def connected(self) -> bool:
        ws = self._ws
        if ws is None:
            return False
        # websockets >= 13 exposes `state`; the legacy client exposes `open`
        state = getattr(ws, 'state', None)
        if state is not None:
            return getattr(state, 'name', '') == 'OPEN'
        return bool(getattr(ws, 'open', False))

    async def _open(self, url: str):
        import websockets
        headers = {
            'Origin': f'https://{DOMAIN}',
            'User-Agent': self._client._user_agent,
        }
        kwargs = dict(max_size=None, ping_interval=None, ping_timeout=None,
                      close_timeout=5, compression=None)
        try:
            return await websockets.connect(url, additional_headers=headers, **kwargs)
        except TypeError:
            # websockets < 13 spells it extra_headers
            return await websockets.connect(url, extra_headers=headers, **kwargs)

    async def connect(self, resume: bool = False) -> None:
        """
        Opens the socket and identifies (or resumes). Called by the
        iterator on first use, so it rarely needs calling by hand.
        """
        if self._client.token is None:
            raise InvalidToken(
                'No token: set the DISCORD_TOKEN environment variable or pass token= to Client.')
        await self._teardown_socket()
        base = (self.resume_gateway_url or GATEWAY_URL) if resume else GATEWAY_URL
        self._ws = await self._open(base.rstrip('/') + GATEWAY_QUERY)
        self._inflator = zlib.decompressobj()
        self._buffer = bytearray()
        self._ack_pending = False
        self._closing = False

        hello = await self._recv_payload()
        if hello.get('op') != Op.HELLO:
            raise GatewayError(f'Expected HELLO, got op {hello.get("op")}')
        self._heartbeat_interval = hello['d']['heartbeat_interval'] / 1000
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        if resume and self.session_id:
            await self.send(Op.RESUME, {
                'token': self._client.token,
                'session_id': self.session_id,
                'seq': self.sequence,
            })
        else:
            self.sequence = None
            await self.send(Op.IDENTIFY, {
                'token': self._client.token,
                'capabilities': self.capabilities,
                'properties': self._client.super_properties,
                'presence': self.presence,
                'compress': False,
                'client_state': {'guild_versions': {}},
            })

    async def close(self, code: int = 1000) -> None:
        """Closes the connection; the iterator then ends."""
        self._closing = True
        await self._teardown_socket(code)

    async def _teardown_socket(self, code: int = 1000) -> None:
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                await ws.close(code=code)
            except Exception:
                pass

    async def send(self, op: int, data: Any) -> None:
        """Sends a raw gateway payload."""
        if self._ws is None:
            raise GatewayError('Not connected.')
        await self._ws.send(json.dumps({'op': int(op), 'd': data}, separators=(',', ':')))

    async def _recv_payload(self) -> dict:
        while True:
            raw = await self._ws.recv()
            if isinstance(raw, (bytes, bytearray)):
                self._buffer.extend(raw)
                if len(raw) < 4 or raw[-4:] != ZLIB_SUFFIX:
                    continue
                text = self._inflator.decompress(bytes(self._buffer)).decode('utf-8')
                self._buffer = bytearray()
            else:
                text = raw
            return json.loads(text)

    async def _heartbeat_loop(self) -> None:
        interval = self._heartbeat_interval or 41.25
        # First beat after a random fraction of the interval, as the docs ask.
        await asyncio.sleep(interval * random.random())
        while True:
            if self._ack_pending:
                # No ACK since the last beat: the socket is a zombie. Closing
                # it makes recv() raise and the iterator resume the session.
                ws = self._ws
                if ws is not None:
                    try:
                        await ws.close(code=4000, reason='heartbeat ACK timeout')
                    except Exception:
                        pass
                return
            self._ack_pending = True
            self._last_heartbeat = time.monotonic()
            try:
                await self.send(Op.HEARTBEAT, self.sequence)
            except Exception:
                return
            await asyncio.sleep(interval)

    async def _handle_close(self, code: int | None, reason: str) -> None:
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None
        if self._closing:
            return
        if code in GATEWAY_FATAL_CLOSE_CODES:
            if code == 4004:
                raise InvalidToken(f'Gateway closed with {code}: {GATEWAY_FATAL_CLOSE_CODES[code]}')
            raise GatewayClosed(
                f'Gateway closed with {code}: {GATEWAY_FATAL_CLOSE_CODES[code]}', close_code=code)
        if not self.auto_reconnect:
            raise GatewayClosed(f'Gateway closed with {code}: {reason}', close_code=code)
        resume = code not in GATEWAY_NO_RESUME_CLOSE_CODES and self.session_id is not None
        await self._reconnect(resume)

    async def _reconnect(self, resume: bool) -> None:
        delay = 1.0
        while True:
            try:
                await self.connect(resume=resume)
                self._reconnect_attempts = 0
                return
            except (InvalidToken, GatewayClosed):
                raise
            except Exception:
                self._reconnect_attempts += 1
                if self._reconnect_attempts > 10 and not self.auto_reconnect:
                    raise
                await asyncio.sleep(delay + random.random())
                delay = min(delay * 2, 60.0)
                # A failed resume is retried as a fresh identify.
                resume = False

    # ---- events -----------------------------------------------------

    def _dispatch(self, payload: dict) -> GatewayEvent:
        name = payload.get('t') or ''
        data = payload.get('d')
        parsed = _parse_event(self._client, name, data)
        if isinstance(parsed, ReadyEvent):
            self.ready = parsed
            self.session_id = parsed.session_id
            self.resume_gateway_url = parsed.resume_gateway_url
            self._client._on_ready(parsed)
        return GatewayEvent(name, data, parsed, payload.get('s'))

    async def _next_event(self) -> GatewayEvent | None:
        """The next dispatch, handling control opcodes in between; None once closed."""
        if self._queue:
            return self._queue.popleft()
        if self._ws is None:
            if self._closing:
                return None
            await self.connect()
        while True:
            try:
                payload = await self._recv_payload()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if self._closing:
                    return None
                code = getattr(e, 'code', None)
                if code is None:
                    rcvd = getattr(e, 'rcvd', None)
                    code = getattr(rcvd, 'code', None)
                reason = getattr(e, 'reason', '') or getattr(getattr(e, 'rcvd', None), 'reason', '')
                await self._handle_close(code, str(reason))
                continue

            op = payload.get('op')
            if op == Op.DISPATCH:
                if payload.get('s') is not None:
                    self.sequence = payload['s']
                return self._dispatch(payload)
            if op == Op.HEARTBEAT:
                await self.send(Op.HEARTBEAT, self.sequence)
            elif op == Op.HEARTBEAT_ACK:
                self._ack_pending = False
                if self._last_heartbeat is not None:
                    self.latency = time.monotonic() - self._last_heartbeat
            elif op == Op.RECONNECT:
                await self._reconnect(resume=True)
            elif op == Op.INVALID_SESSION:
                resumable = bool(payload.get('d'))
                await asyncio.sleep(1 + random.random() * 4)
                await self._reconnect(resume=resumable)
            # HELLO outside connect() and unknown opcodes are ignored.

    def __aiter__(self) -> AsyncIterator[GatewayEvent]:
        return self

    async def __anext__(self) -> GatewayEvent:
        event = await self._next_event()
        if event is None:
            raise StopAsyncIteration
        return event

    async def __aenter__(self) -> GatewaySession:
        await self.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def wait_ready(self, timeout: float | None = 60) -> ReadyEvent:
        """
        Connects if needed and waits for READY; other events that arrive
        meanwhile are queued for the iterator.
        """
        if self.ready is not None:
            return self.ready
        return (await self.wait_for('READY', timeout=timeout)).ready

    async def wait_for(
        self,
        name: str,
        check: Callable[[GatewayEvent], bool] | None = None,
        timeout: float | None = None
    ) -> GatewayEvent:
        """
        Waits for the next event called `name` that passes `check`.

        Events skipped over are queued and still come out of the iterator
        afterwards, so this is safe to call from inside the loop.
        """
        async def _wait():
            skipped: list[GatewayEvent] = []
            try:
                while True:
                    event = await self._next_event()
                    if event is None:
                        raise GatewayClosed('Gateway closed while waiting for ' + name)
                    if event.name == name and (check is None or check(event)):
                        return event
                    skipped.append(event)
            finally:
                self._queue.extend(skipped)

        if timeout is None:
            return await _wait()
        return await asyncio.wait_for(_wait(), timeout)

    # ---- outgoing commands -----------------------------------------

    async def update_presence(
        self,
        status: str = Status.ONLINE,
        activities: list[dict] | None = None,
        afk: bool = False,
        since: int = 0
    ) -> None:
        """
        Changes the presence (op 3) for this session.

        Parameters
        ----------
        status : :class:`str`
            ``online``, ``idle``, ``dnd`` or ``invisible``.
        activities : list[:class:`dict`]
            Activity objects; see :func:`set_custom_status` for the common one.
        """
        self.presence = {'status': status, 'since': since,
                         'activities': activities or [], 'afk': afk}
        await self.send(Op.PRESENCE_UPDATE, self.presence)

    async def set_custom_status(
        self,
        text: str | None,
        emoji: str | None = None,
        status: str | None = None,
        expires_at: datetime | None = None
    ) -> None:
        """
        Sets (or clears, with None) the custom status for this session.

        Only lasts as long as the session; use :func:`Client.set_custom_status`
        for the account-wide one that survives reconnects (it also sends
        this presence when the session is open).
        """
        activities = []
        if text is not None or emoji is not None:
            activities.append(custom_status_activity(text, emoji, expires_at))
        await self.update_presence(status or self.presence.get('status', Status.ONLINE), activities)

    async def request_guild_members(
        self,
        guild_id: str,
        query: str = '',
        limit: int = 0,
        user_ids: list[str] | None = None,
        presences: bool = False,
        nonce: str | None = None
    ) -> None:
        """
        Sends REQUEST_GUILD_MEMBERS (op 8); the answer arrives as one or
        more ``GUILD_MEMBERS_CHUNK`` events. :func:`get_guild_members`
        does the collecting.
        """
        data = {'guild_id': as_id(guild_id), 'presences': presences}
        if user_ids:
            data['user_ids'] = [as_id(u) for u in user_ids]
        else:
            data['query'] = query
            data['limit'] = limit
        if nonce is not None:
            data['nonce'] = nonce
        await self.send(Op.REQUEST_GUILD_MEMBERS, data)

    async def get_guild_members(
        self,
        guild_id: str,
        query: str = '',
        limit: int = 100,
        timeout: float = 30
    ) -> list[Member]:
        """
        Members of a guild whose username starts with `query`.

        The REST member list is closed to user accounts; this is how the
        web client fills the member sidebar. An empty query with
        ``limit=0`` asks for everyone, which Discord only honours for
        guilds you have permission to see all members of (small guilds, or
        with Manage Server).
        """
        nonce = str(int(time.time() * 1000))
        await self.request_guild_members(guild_id, query, limit, nonce=nonce)
        members: list[Member] = []
        guild_id = as_id(guild_id)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError('GUILD_MEMBERS_CHUNK did not arrive in time')
            event = await self.wait_for(
                'GUILD_MEMBERS_CHUNK',
                lambda e: str(e.data.get('guild_id')) == guild_id
                and (e.data.get('nonce') in (None, nonce)),
                timeout=remaining)
            members.extend(
                Member(self._client, m, guild_id) for m in event.data.get('members') or [])
            index = event.data.get('chunk_index', 0)
            count = event.data.get('chunk_count', 1)
            if index + 1 >= count:
                return members

    async def subscribe_guild(
        self,
        guild_id: str,
        typing: bool = True,
        activities: bool = True,
        threads: bool = True,
        channels: dict[str, list[list[int]]] | None = None
    ) -> None:
        """
        Subscribes to a lazy guild (op 37) so member list updates, typing and
        presence for it start flowing. ``channels`` maps a channel id to the
        member list ranges to watch, e.g. ``{'123': [[0, 99]]}``.
        """
        sub = {'typing': typing, 'activities': activities, 'threads': threads}
        if channels:
            sub['channels'] = {as_id(k): v for k, v in channels.items()}
        await self.send(Op.GUILD_SUBSCRIPTIONS_BULK, {'subscriptions': {as_id(guild_id): sub}})

    async def update_voice_state(
        self,
        guild_id: str | None,
        channel_id: str | None,
        self_mute: bool = False,
        self_deaf: bool = False,
        self_video: bool = False
    ) -> None:
        """
        Joins (or, with ``channel_id=None``, leaves) a voice channel as far
        as the gateway is concerned. No audio is sent or received; this is
        enough to appear in the channel.
        """
        await self.send(Op.VOICE_STATE_UPDATE, {
            'guild_id': as_id(guild_id) if guild_id else None,
            'channel_id': as_id(channel_id) if channel_id else None,
            'self_mute': self_mute, 'self_deaf': self_deaf, 'self_video': self_video,
            'flags': 2,
        })

    def __repr__(self) -> str:
        return f'<GatewaySession session_id="{self.session_id}" connected={self.connected}>'
