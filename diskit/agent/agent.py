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
from typing import Any

from ..client.client import Client
from ..message import Message
from .config import AgentConfig
from .llm import OpenAICompatibleClient
from .thought import ThoughtFilter, strip_thoughts

logger = logging.getLogger('diskit.agent')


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
    """

    def __init__(
        self,
        client: Client,
        config: AgentConfig,
        llm: OpenAICompatibleClient | None = None,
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
        self._self_id: str | None = None
        self._session = None

    # ---- filtering ----------------------------------------------------

    def _matches(self, message: Message, self_id: str | None = None) -> bool:
        if str(message.channel_id) != str(self.config.channel_id):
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

    def _build_messages(self, message: Message) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        if self.config.system_prompt:
            messages.append({'role': 'system', 'content': self.config.system_prompt})
        messages.append({'role': 'user', 'content': message.content or ''})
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

        await self._send_typing(message.channel_id)
        typing_task = asyncio.create_task(self._typing_keepalive(message.channel_id))
        try:
            messages = self._build_messages(message)
            if self.config.stream:
                return await self._respond_stream(message, messages)
            answer = await self.llm.complete(messages, **self._llm_options())
            return await self._send_answer(message, answer)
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
        logger.info('watching DM channel %s as %s (stream=%s, model=%s)',
                    self.config.channel_id, self._self_id, self.config.stream,
                    self.config.model)

        queue: asyncio.Queue[Message | None] = asyncio.Queue()
        worker = asyncio.create_task(self._worker(queue), name='response-agent-worker')
        cancelled = False
        try:
            async for event in session:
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
