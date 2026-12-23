"""
Small dependency-free client for OpenAI-compatible chat completion APIs.

Google AI Studio exposes an OpenAI-compatible endpoint at
``https://generativelanguage.googleapis.com/v1beta/openai``; the default
model is ``gemma-4-26b-a4b-it``. Only ``httpx`` is used, so the agent does
not need the ``openai`` package.
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx

from .config import DEFAULT_BASE_URL, DEFAULT_MODEL, DEFAULT_OPENAI_BASE_URL


class LLMError(RuntimeError):
    """The completion endpoint answered with an error or unusable body."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _content_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get('text')
                if isinstance(text, str):
                    parts.append(text)
                elif isinstance(item.get('content'), str):
                    parts.append(item['content'])
        return ''.join(parts)
    return str(value)


def _extract_message(data: Any) -> str:
    if not isinstance(data, dict):
        return ''
    choices = data.get('choices')
    if not isinstance(choices, list) or not choices:
        return ''
    choice = choices[0] if isinstance(choices[0], dict) else {}
    message = choice.get('message')
    if isinstance(message, dict):
        return _content_text(message.get('content'))
    return ''


def _extract_delta(data: Any) -> str:
    if not isinstance(data, dict):
        return ''
    choices = data.get('choices')
    if not isinstance(choices, list) or not choices:
        return ''
    choice = choices[0] if isinstance(choices[0], dict) else {}
    delta = choice.get('delta')
    if isinstance(delta, dict):
        content = delta.get('content')
        if content is not None:
            return _content_text(content)
    message = choice.get('message')
    if isinstance(message, dict):
        return _content_text(message.get('content'))
    return ''


def _is_complete_event(data: str) -> bool:
    if data.strip() == '[DONE]':
        return True
    try:
        json.loads(data)
    except json.JSONDecodeError:
        return False
    return True


async def _iter_sse_data(response: httpx.Response) -> AsyncIterator[str]:
    """Yields the data payload of each Server-Sent Event."""
    data_lines: list[str] = []
    async for raw_line in response.aiter_lines():
        line = raw_line.rstrip('\r')
        if line == '':
            if data_lines:
                yield '\n'.join(data_lines)
                data_lines = []
            continue
        if line.startswith(':'):
            continue
        if line.startswith('data:'):
            if data_lines and _is_complete_event('\n'.join(data_lines)):
                # Tolerate servers/mocks that omit the blank separator line.
                yield '\n'.join(data_lines)
                data_lines = []
            data_lines.append(line[5:].lstrip(' '))
        elif line.startswith(('event:', 'id:', 'retry:')):
            continue
        else:
            # Tolerate servers that omit the SSE framing in mocks/proxies.
            data_lines.append(line)
    if data_lines:
        yield '\n'.join(data_lines)


def _iter_sse_text(text: str) -> list[str]:
    events: list[str] = []
    data_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.rstrip('\r')
        if line == '':
            if data_lines:
                events.append('\n'.join(data_lines))
                data_lines = []
            continue
        if line.startswith(':'):
            continue
        if line.startswith('data:'):
            if data_lines and _is_complete_event('\n'.join(data_lines)):
                events.append('\n'.join(data_lines))
                data_lines = []
            data_lines.append(line[5:].lstrip(' '))
        elif line.startswith(('event:', 'id:', 'retry:')):
            continue
        else:
            data_lines.append(line)
    if data_lines:
        events.append('\n'.join(data_lines))
    return events


class OpenAICompatibleClient:
    """
    Calls ``{base_url}/chat/completions`` with OpenAI's request/response
    shape, including ``stream: true`` SSE deltas.

    Parameters
    ----------
    api_key : :class:`str`
        Sent as ``Authorization: Bearer ...``.
    model : :class:`str`, default='gemma-4-26b-a4b-it'
    base_url : :class:`str`, default=Google AI Studio OpenAI-compatible URL
    timeout : :class:`float`, default=120.0
    http_client : :class:`httpx.AsyncClient` | None
        Optional shared client (not closed by this object).
    transport : :class:`httpx.AsyncBaseTransport` | None
        Optional transport (useful in tests).
    """

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        *,
        timeout: float = 120.0,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model or DEFAULT_MODEL
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip('/')
        self.timeout = float(timeout)
        self._extra_headers = dict(headers or {})
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=self.timeout, transport=transport)

    @property
    def endpoint(self) -> str:
        if self.base_url.endswith('/chat/completions'):
            return self.base_url
        return self.base_url + '/chat/completions'

    def _headers(self, *, stream: bool = False) -> dict[str, str]:
        headers = {'content-type': 'application/json'}
        if self.api_key:
            headers['authorization'] = f'Bearer {self.api_key}'
        if stream:
            headers['accept'] = 'text/event-stream'
        headers.update(self._extra_headers)
        return headers

    def _payload(
        self,
        messages: list[dict[str, Any]],
        *,
        stream: bool,
        max_tokens: int | None = None,
        temperature: float | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            'model': self.model,
            'messages': messages,
            'stream': bool(stream),
        }
        if max_tokens is not None:
            key = ('max_completion_tokens' if self.base_url in
                   (DEFAULT_OPENAI_BASE_URL, DEFAULT_OPENAI_BASE_URL + '/chat/completions')
                   else 'max_tokens')
            payload[key] = int(max_tokens)
        if temperature is not None:
            payload['temperature'] = float(temperature)
        if extra:
            payload.update(extra)
        return payload

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        extra: dict[str, Any] | None = None,
    ) -> str:
        """Requests one non-streaming completion and returns its text."""
        payload = self._payload(
            messages, stream=False, max_tokens=max_tokens,
            temperature=temperature, extra=extra)
        return _extract_message(await self._post(payload))

    async def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]],
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> list[dict[str, Any]]:
        """Return complete function calls, never publish text or a truncated call."""
        payload = self._payload(
            messages, stream=False, max_tokens=max_tokens, temperature=temperature,
            extra={'tools': tools, 'tool_choice': 'required'})
        data = await self._post(payload)
        choices = data.get('choices') if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMError('Missing tool completion choice')
        choice = choices[0]
        message = choice.get('message')
        if not isinstance(message, dict):
            raise LLMError('Missing tool completion message')
        if choice.get('finish_reason') not in (None, 'stop', 'tool_calls') or message.get('refusal'):
            return []
        calls = message.get('tool_calls') or []
        if not isinstance(calls, list):
            raise LLMError('Invalid tool_calls response')
        return calls

    async def _post(self, payload: dict[str, Any]) -> Any:
        response = await self._http.post(
            self.endpoint, headers=self._headers(), json=payload)
        if response.status_code >= 400:
            raise LLMError(
                f'LLM request failed with {response.status_code}: '
                f'{response.text[:500]}', status_code=response.status_code)
        try:
            return response.json()
        except ValueError as exc:
            raise LLMError(f'LLM returned invalid JSON: {response.text[:500]}') from exc

    async def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        extra: dict[str, Any] | None = None,
    ) -> AsyncIterator[str]:
        """Yields text deltas from a streaming chat completion."""
        payload = self._payload(
            messages, stream=True, max_tokens=max_tokens,
            temperature=temperature, extra=extra)
        async with self._http.stream(
            'POST', self.endpoint, headers=self._headers(stream=True), json=payload
        ) as response:
            if response.status_code >= 400:
                body = (await response.aread()).decode('utf-8', errors='replace')
                raise LLMError(
                    f'LLM request failed with {response.status_code}: {body[:500]}')
            content_type = response.headers.get('content-type', '')
            if 'text/event-stream' in content_type.lower():
                async for data in _iter_sse_data(response):
                    if data.strip() == '[DONE]':
                        break
                    if not data.strip():
                        continue
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    text = _extract_delta(obj)
                    if text:
                        yield text
                return

            body = (await response.aread()).decode('utf-8', errors='replace')
            if not body.strip():
                return
            if body.lstrip().startswith('data:') or '\ndata:' in body or '\r\ndata:' in body:
                for data in _iter_sse_text(body):
                    if data.strip() == '[DONE]':
                        break
                    if not data.strip():
                        continue
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    text = _extract_delta(obj)
                    if text:
                        yield text
                return
            try:
                obj = json.loads(body)
            except json.JSONDecodeError:
                # NDJSON (one completion chunk per line) as a last resort.
                for line in body.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    text = _extract_delta(obj) or _extract_message(obj)
                    if text:
                        yield text
            else:
                text = _extract_delta(obj) or _extract_message(obj)
                if text:
                    yield text

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    close = aclose

    async def __aenter__(self) -> OpenAICompatibleClient:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()
