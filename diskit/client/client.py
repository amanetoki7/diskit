from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Literal

from httpx import AsyncClient, Response

from ..channel import Channel, Invite, channel_from_data
from ..constants import (
    API_BASE,
    BROWSER_VERSION,
    CLIENT_BUILD_NUMBER,
    DOMAIN,
    MAX_ATTACHMENTS,
    SEC_CH_UA,
    TOKEN_ENV,
    USER_AGENT,
    ChannelType,
    MessageFlags,
    RelationshipType,
)
from ..errors import (
    BadRequest,
    CaptchaRequired,
    DiscordException,
    InvalidToken,
    LoginFailed,
    MFARequired,
    TooManyRequests,
    UnknownMessage,
    exception_from_response,
)
from ..gateway import GatewaySession, ReadyEvent
from ..guild import Emoji, Guild, Role, Sticker
from ..message import Message
from ..settings_proto import CustomStatus, StatusSettings
from ..user import ClientUser, Member, Profile, Relationship, User
from ..utils import (
    Result,
    as_id,
    build_super_properties,
    days_since_epoch,
    encode_emoji,
    encode_super_properties,
    generate_nonce,
    guess_content_type,
    totp_code,
)


FileLike = 'str | bytes | tuple[str, bytes | io.IOBase] | io.IOBase'


def _data_uri(image: str | bytes | None) -> str | None:
    """Turns an image path or bytes into the ``data:`` URI profile edits want."""
    if image is None:
        return None
    if isinstance(image, str):
        with open(image, 'rb') as f:
            data = f.read()
    else:
        data = bytes(image)
    if data.startswith(b'\x89PNG'):
        mime = 'image/png'
    elif data[:3] == b'\xff\xd8\xff':
        mime = 'image/jpeg'
    elif data[:6] in (b'GIF87a', b'GIF89a'):
        mime = 'image/gif'
    elif data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        mime = 'image/webp'
    else:
        mime = 'image/png'
    return f'data:{mime};base64,{base64.b64encode(data).decode("ascii")}'


def _normalize_token(value: Any) -> str | None:
    """
    Cleans up a token copied from the browser or an env file.

    Tokens themselves contain no whitespace, quotes or prefixes, so common
    copy/paste accidents (``Bearer ...``, ``Authorization: ...``, quotes,
    ``export DISCORD_TOKEN=...``, CRLF from a Windows-edited env file) can be
    removed safely instead of making every request fail with 4004/401.
    """
    if value is None:
        return None
    token = str(value).strip().lstrip('\ufeff')
    if not token:
        return None
    if token.lower().startswith('export '):
        token = token[7:].strip()
    if token.startswith('DISCORD_TOKEN='):
        token = token.split('=', 1)[1].strip()
    if token.lower().startswith('authorization:'):
        token = token.split(':', 1)[1].strip()
    token = token.strip().strip('"\'')
    if token.lower().startswith('bearer '):
        token = token[7:].strip()
    token = token.strip().strip('"\'')
    token = ''.join(token.split())
    return token or None


def _prepare_files(files) -> list[tuple[str, bytes, str]]:
    """
    Normalises the `files` argument into ``(filename, bytes, content_type)``.

    Accepts a path, raw bytes, a ``(filename, bytes_or_fileobj)`` pair, an
    open file object, or a list mixing any of those.
    """
    if files is None:
        return []
    if isinstance(files, (str, bytes, tuple)) or hasattr(files, 'read'):
        files = [files]
    out = []
    for index, item in enumerate(files):
        if isinstance(item, str):
            with open(item, 'rb') as f:
                data = f.read()
            name = os.path.basename(item)
        elif isinstance(item, (bytes, bytearray)):
            data, name = bytes(item), f'file{index}'
        elif isinstance(item, tuple):
            name, payload = item[0], item[1]
            data = payload.read() if hasattr(payload, 'read') else bytes(payload)
        elif hasattr(item, 'read'):
            data = item.read()
            name = os.path.basename(getattr(item, 'name', '') or f'file{index}')
        else:
            raise TypeError(f'Unsupported file item: {item!r}')
        if isinstance(data, str):
            data = data.encode('utf-8')
        out.append((name, data, guess_content_type(name)))
    if len(out) > MAX_ATTACHMENTS:
        raise ValueError(f'Discord accepts at most {MAX_ATTACHMENTS} attachments per message.')
    return out


class Client:
    """
    A client that talks to Discord as a logged in user account, the way the
    web client does: no bot, no application, just the account's token.

    Methods are coroutines and must be awaited.

    Parameters
    ----------
    language : :class:`str`, default='en-US'
        Locale sent as ``x-discord-locale`` and in the browser fingerprint.
    token : :class:`str` | None, default=None
        The account token. When omitted the ``DISCORD_TOKEN`` environment
        variable is read; when that is unset too, the first request raises
        :class:`InvalidToken`.
    timezone : :class:`str`, default='UTC'
        IANA name sent as ``x-discord-timezone`` (the web client sends the
        browser's, e.g. ``Asia/Tokyo``).
    proxy : :class:`str` | None, default=None
        Proxy URL for every request (``http://host:port``,
        ``socks5://host:port``).
    user_agent : :class:`str` | None, default=None
        Overrides the browser user agent. The ``x-super-properties``
        fingerprint is derived from it, so the two never disagree.
    build_number : :class:`int` | None, default=None
        Overrides the ``client_build_number`` in the fingerprint.
    totp_secret : :class:`str` | None, default=None
        The authenticator secret. When set, actions that come back with
        "two factor required" are verified and retried automatically.
    retry_rate_limits : :class:`bool`, default=True
        Sleep and retry on 429 when Discord asks for at most
        `max_rate_limit_wait` seconds; raise :class:`TooManyRequests`
        otherwise.
    max_rate_limit_wait : :class:`float`, default=10
    **kwargs
        Forwarded to :class:`httpx.AsyncClient` (``timeout``, ``verify``...).

    Examples
    --------
    >>> client = Client('ja')          # reads DISCORD_TOKEN
    >>> me = await client.get_me()
    >>> await client.send_dm(me.id, 'hello, me')
    """

    def __init__(
        self,
        language: str = 'en-US',
        token: str | None = None,
        *,
        timezone: str = 'UTC',
        proxy: str | None = None,
        user_agent: str | None = None,
        build_number: int | None = None,
        totp_secret: str | None = None,
        retry_rate_limits: bool = True,
        max_rate_limit_wait: float = 10.0,
        **kwargs
    ) -> None:
        self.language = language
        self.timezone = timezone
        self.proxy = proxy
        raw_token = token if token not in (None, '') else os.environ.get(TOKEN_ENV)
        self._token: str | None = _normalize_token(raw_token)
        self._user_agent = user_agent or USER_AGENT
        self._build_number = build_number or CLIENT_BUILD_NUMBER
        self._totp_secret = totp_secret
        self.retry_rate_limits = retry_rate_limits
        self.max_rate_limit_wait = max_rate_limit_wait

        kwargs.setdefault('timeout', 30.0)
        self.http = AsyncClient(proxy=proxy, **kwargs)

        # One browser "launch" per client: the ids inside the fingerprint
        # are minted once and reused on every request and on IDENTIFY.
        browser_version = self._user_agent.split('Chrome/')[-1].split(' ')[0] if 'Chrome/' in self._user_agent else BROWSER_VERSION
        self.super_properties: dict = build_super_properties(
            user_agent=self._user_agent,
            browser_version=browser_version,
            build_number=self._build_number,
            locale=language,
        )
        self._super_properties_header = encode_super_properties(self.super_properties)

        self._me: ClientUser | None = None
        self._mfa_token: str | None = None
        self._pending_mfa_ticket: str | None = None
        self._response_headers: dict | None = None
        self._gateway: GatewaySession | None = None

    # ---- token ------------------------------------------------------

    @property
    def token(self) -> str | None:
        """The account token in use, or None."""
        return self._token

    def set_token(self, token: str) -> None:
        """
        Replaces the token. Also clears the cached ``/users/@me``.
        """
        self._token = _normalize_token(token)
        self._me = None
        self._mfa_token = None

    # ---- headers ----------------------------------------------------

    @property
    def _accept_language(self) -> str:
        lang = self.language
        base = lang.split('-')[0]
        parts = [lang]
        if base != lang:
            parts.append(f'{base};q=0.9')
        if base != 'en':
            parts += ['en-US;q=0.8', 'en;q=0.7']
        return ','.join(parts)

    @property
    def _base_headers(self) -> dict[str, str]:
        """
        Headers the web client sends on every API call (2026-12-23).
        """
        headers = {
            'accept': '*/*',
            'accept-language': self._accept_language,
            'priority': 'u=1, i',
            'referer': f'https://{DOMAIN}/channels/@me',
            'sec-ch-ua': SEC_CH_UA,
            'sec-ch-ua-mobile': '?0',
            'sec-ch-ua-platform': '"Windows"',
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'sec-fetch-site': 'same-origin',
            'user-agent': self._user_agent,
            'x-debug-options': 'bugReporterEnabled',
            'x-discord-locale': self.language,
            'x-discord-timezone': self.timezone,
            'x-super-properties': self._super_properties_header,
        }
        if self._token:
            headers['authorization'] = self._token
        if self._mfa_token:
            headers['x-discord-mfa-authorization'] = self._mfa_token
        return headers

    # ---- rate limits ------------------------------------------------

    @property
    def rate_limit_remaining(self) -> int | None:
        """Requests left in the bucket of the last response."""
        value = (self._response_headers or {}).get('x-ratelimit-remaining')
        return int(value) if value is not None else None

    @property
    def rate_limit_reset(self) -> float | None:
        """Unix time the bucket of the last response resets."""
        value = (self._response_headers or {}).get('x-ratelimit-reset')
        return float(value) if value is not None else None

    @property
    def rate_limit_reset_after(self) -> float | None:
        """Seconds until the bucket of the last response resets."""
        value = (self._response_headers or {}).get('x-ratelimit-reset-after')
        return float(value) if value is not None else None

    # ---- requests ---------------------------------------------------

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: Any = None,
        data: dict | None = None,
        files: list[tuple[str, bytes, str]] | None = None,
        headers: dict | None = None,
        auth: bool = True,
        raise_exception: bool = True,
        _attempt: int = 0
    ) -> tuple[Any, Response]:
        """
        Sends one API request.

        Parameters
        ----------
        method : :class:`str`
        path : :class:`str`
            Path under ``/api/v9`` (``'/users/@me'``), or a full URL.
        params, json, data : as httpx takes them.
        files : list[tuple[str, bytes, str]]
            ``(filename, bytes, content_type)`` tuples; sent as
            ``files[n]`` multipart parts with ``json`` as ``payload_json``.
        auth : :class:`bool`, default=True
            Whether to send the token. Login turns it off.
        raise_exception : :class:`bool`, default=True

        Returns
        -------
        tuple[Any, :class:`httpx.Response`]
            The decoded body (None for 204) and the response.
        """
        if auth and not self._token:
            raise InvalidToken(
                f'No token: set the {TOKEN_ENV} environment variable or pass token= to Client.')
        url = path if path.startswith('http') else API_BASE + path
        hdrs = self._base_headers
        if not auth:
            hdrs.pop('authorization', None)
        if method.upper() != 'GET':
            hdrs['origin'] = f'https://{DOMAIN}'
        if headers:
            hdrs.update(headers)

        kwargs: dict[str, Any] = {'params': params, 'headers': hdrs}
        if files:
            form = dict(data or {})
            if json is not None:
                form['payload_json'] = _json_dumps(json)
            kwargs['data'] = form
            kwargs['files'] = {
                f'files[{i}]': (name, content, ctype)
                for i, (name, content, ctype) in enumerate(files)
            }
        else:
            if json is not None:
                # httpx would set content-type and encode; done here so the
                # body is compact like the browser's.
                hdrs['content-type'] = 'application/json'
                kwargs['content'] = _json_dumps(json).encode('utf-8')
            elif data is not None:
                kwargs['data'] = data

        response = await self.http.request(method, url, **kwargs)
        self._response_headers = dict(response.headers)

        body: Any = None
        if response.status_code != 204 and response.content:
            try:
                body = response.json()
            except ValueError:
                body = response.text

        status = response.status_code

        if status == 429 and self.retry_rate_limits and _attempt < 5:
            retry_after = None
            if isinstance(body, dict):
                retry_after = body.get('retry_after')
            if retry_after is None:
                retry_after = response.headers.get('retry-after')
            try:
                retry_after = float(retry_after)
            except (TypeError, ValueError):
                retry_after = None
            if retry_after is not None and retry_after <= self.max_rate_limit_wait:
                await asyncio.sleep(retry_after + 0.2)
                return await self.request(
                    method, path, params=params, json=json, data=data, files=files,
                    headers=headers, auth=auth, raise_exception=raise_exception,
                    _attempt=_attempt + 1)

        if status >= 400 and raise_exception:
            exc = exception_from_response(status, body, response.headers)
            if isinstance(exc, MFARequired):
                self._pending_mfa_ticket = exc.ticket
                # With a TOTP secret on hand the confirmation is routine:
                # verify once and replay the request with the MFA token.
                if self._totp_secret and exc.ticket and _attempt == 0:
                    await self.verify_mfa(totp_code(self._totp_secret), ticket=exc.ticket)
                    return await self.request(
                        method, path, params=params, json=json, data=data, files=files,
                        headers=headers, auth=auth, raise_exception=raise_exception,
                        _attempt=_attempt + 1)
            raise exc

        return body, response

    async def get(self, path: str, **kwargs) -> tuple[Any, Response]:
        ':meta private:'
        return await self.request('GET', path, **kwargs)

    async def post(self, path: str, **kwargs) -> tuple[Any, Response]:
        ':meta private:'
        return await self.request('POST', path, **kwargs)

    async def patch(self, path: str, **kwargs) -> tuple[Any, Response]:
        ':meta private:'
        return await self.request('PATCH', path, **kwargs)

    async def put(self, path: str, **kwargs) -> tuple[Any, Response]:
        ':meta private:'
        return await self.request('PUT', path, **kwargs)

    async def delete(self, path: str, **kwargs) -> tuple[Any, Response]:
        ':meta private:'
        return await self.request('DELETE', path, **kwargs)

    async def download(self, url: str) -> bytes:
        """
        Downloads a CDN file (attachment, avatar, emoji).

        The CDN needs no token - attachment links are signed instead - and
        sending one to another host would leak it, so nothing but a user
        agent goes out.
        """
        response = await self.http.get(
            url, headers={'user-agent': self._user_agent}, follow_redirects=True)
        if response.status_code >= 400:
            raise exception_from_response(response.status_code, None, response.headers)
        return response.content

    async def close(self) -> None:
        """Closes the gateway (if open) and the HTTP connection pool."""
        if self._gateway is not None:
            await self._gateway.close()
            self._gateway = None
        await self.http.aclose()

    async def __aenter__(self) -> Client:
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    # ---- authentication ---------------------------------------------

    async def login(
        self,
        email: str,
        password: str,
        *,
        totp_secret: str | None = None,
        code_callback: Callable[[str], str | Awaitable[str]] | None = None,
        undelete: bool = False
    ) -> str:
        """
        Logs in with email and password and stores the resulting token.

        .. warning::
            Discord treats a password login from anything that is not a
            browser it already knows as suspicious: it usually answers with
            an hCaptcha (:class:`CaptchaRequired`), and on success it mails
            a "new login location" notice. A token copied out of the browser
            avoids all of that - see the README - and is what the
            ``DISCORD_TOKEN`` environment variable is for.

        Parameters
        ----------
        email : :class:`str`
            Email address or phone number.
        password : :class:`str`
        totp_secret : :class:`str`, default=None
            Authenticator secret, used to answer the 2FA step.
        code_callback : Callable[[str], str], default=None
            Called with a prompt when a 2FA code is needed and no secret
            was given. May be a coroutine function. Defaults to
            :func:`input`.
        undelete : :class:`bool`, default=False
            Restore an account scheduled for deletion.

        Returns
        -------
        :class:`str`
            The token.

        Raises
        ------
        CaptchaRequired
            Discord wants a captcha solved first.
        LoginFailed
            Wrong credentials, or a verification Discord wants done by email.
        """
        body = {
            'login': email,
            'password': password,
            'undelete': undelete,
            'login_source': None,
            'gift_code_sku_id': None,
        }
        try:
            data, _ = await self.post('/auth/login', json=body, auth=False)
        except CaptchaRequired:
            raise
        except BadRequest as e:
            raise LoginFailed(_form_error_message(e) or str(e), code=e.code, errors=e.errors) from e
        except DiscordException as e:
            raise LoginFailed(str(e), code=e.code, errors=e.errors) from e

        if isinstance(data, dict) and data.get('token'):
            self.set_token(data['token'])
            return self._token

        if isinstance(data, dict) and data.get('ticket'):
            secret = totp_secret or self._totp_secret
            if secret:
                code = totp_code(secret)
            else:
                prompt = 'Enter the two-factor authentication code: '
                if code_callback is None:
                    code = input(prompt)
                else:
                    code = code_callback(prompt)
                    if asyncio.iscoroutine(code):
                        code = await code
            mfa_body = {
                'code': str(code).strip(),
                'ticket': data['ticket'],
                'login_source': None,
                'gift_code_sku_id': None,
            }
            try:
                data, _ = await self.post('/auth/mfa/totp', json=mfa_body, auth=False)
            except BadRequest as e:
                raise LoginFailed(_form_error_message(e) or str(e), code=e.code, errors=e.errors) from e
            if isinstance(data, dict) and data.get('token'):
                self.set_token(data['token'])
                return self._token

        raise LoginFailed(f'Unexpected login response: {data!r}')

    async def logout(self) -> None:
        """
        Invalidates the token on Discord's side and forgets it.
        """
        await self.post('/auth/logout', json={'provider': None, 'voip_provider': None})
        self._token = None
        self._me = None

    async def is_logged_in(self) -> bool:
        """
        Whether the token is accepted (``/users/@me`` answers 200).
        """
        if not self._token:
            return False
        try:
            await self.get_me(refresh=True)
        except InvalidToken:
            return False
        return True

    async def verify_mfa(
        self,
        code: str,
        *,
        ticket: str | None = None,
        method: Literal['totp', 'sms', 'backup', 'password'] = 'totp'
    ) -> str:
        """
        Answers a two-factor challenge raised as :class:`MFARequired`.

        The resulting token is sent as ``x-discord-mfa-authorization`` on
        every later request (Discord accepts it for a few minutes).

        Parameters
        ----------
        code : :class:`str`
            The authenticator / SMS / backup code, or the password.
        ticket : :class:`str`, default=None
            From :attr:`MFARequired.ticket`; defaults to the last one seen.
        method : :class:`str`, default='totp'
        """
        ticket = ticket or self._pending_mfa_ticket
        if not ticket:
            raise ValueError('No MFA ticket: pass the one from MFARequired.ticket.')
        data, _ = await self.post('/mfa/finish', json={
            'ticket': ticket, 'mfa_type': method, 'data': str(code)})
        self._mfa_token = data['token']
        self._pending_mfa_ticket = None
        return self._mfa_token

    # ---- the logged in account ---------------------------------------

    async def get_me(self, refresh: bool = False) -> ClientUser:
        """
        The logged in account (``/users/@me``), cached after the first call.
        """
        if self._me is None or refresh:
            data, _ = await self.get('/users/@me')
            self._me = ClientUser(self, data)
        return self._me

    async def user_id(self) -> str:
        """The logged in account's id."""
        return (await self.get_me()).id

    def _on_ready(self, ready: ReadyEvent) -> None:
        # The gateway READY carries the same user object; cache it so no
        # extra request is needed after connecting.
        self._me = ready.user

    async def edit_profile(
        self,
        *,
        username: str | None = None,
        global_name: str | None = None,
        bio: str | None = None,
        pronouns: str | None = None,
        avatar: str | bytes | None = None,
        banner: str | bytes | None = None,
        accent_color: int | None = None,
        password: str | None = None,
        new_password: str | None = None,
        email: str | None = None,
        **fields
    ) -> ClientUser:
        """
        Edits the account (``PATCH /users/@me``).

        Parameters
        ----------
        username, global_name, bio, pronouns : :class:`str`
            Pass ``''`` to clear a text field.
        avatar, banner : :class:`str` | :class:`bytes`
            Path or bytes of a PNG/JPEG/GIF/WebP; ``''`` removes it.
        accent_color : :class:`int`
        password : :class:`str`
            Required by Discord to change ``username``, ``email`` or the
            password.
        new_password, email : :class:`str`
        **fields
            Any other raw field.

        Returns
        -------
        :class:`ClientUser`
        """
        body: dict[str, Any] = dict(fields)
        if username is not None:
            body['username'] = username
        if global_name is not None:
            body['global_name'] = global_name or None
        if bio is not None:
            body['bio'] = bio
        if pronouns is not None:
            body['pronouns'] = pronouns
        if avatar is not None:
            body['avatar'] = _data_uri(avatar) if avatar != '' else None
        if banner is not None:
            body['banner'] = _data_uri(banner) if banner != '' else None
        if accent_color is not None:
            body['accent_color'] = accent_color
        if password is not None:
            body['password'] = password
        if new_password is not None:
            body['new_password'] = new_password
        if email is not None:
            body['email'] = email
        data, _ = await self.patch('/users/@me', json=body)
        if isinstance(data, dict) and data.get('token'):
            # Changing the password rotates the token.
            self.set_token(data['token'])
        self._me = ClientUser(self, data)
        return self._me

    async def get_settings(self) -> dict:
        """
        The legacy JSON user settings (``/users/@me/settings``).

        Still served, but stale: measured on 2026-10-14, its ``custom_status``
        was ``null`` while the protobuf settings held one, so it cannot be
        trusted for the status. Use :func:`get_status_settings`.
        """
        data, _ = await self.get('/users/@me/settings')
        return data

    async def get_settings_proto(self, type: int = 1) -> bytes:
        """
        The raw protobuf user settings (``/users/@me/settings-proto/{type}``).

        Type 1 is ``PreloadedUserSettings`` (status, text & images, privacy,
        guild folders...), type 2 ``FrecencyUserSettings``.

        Returns
        -------
        :class:`bytes`
            The decoded message; :class:`StatusSettings` reads it.
        """
        data, _ = await self.get(f'/users/@me/settings-proto/{int(type)}')
        return base64.b64decode(data['settings'])

    async def _patch_settings_proto(self, proto: bytes, type: int = 1) -> bytes:
        """
        Writes a partial ``PreloadedUserSettings``; Discord replaces the
        sections it contains and answers with the whole message.
        """
        data, _ = await self.patch(
            f'/users/@me/settings-proto/{int(type)}',
            json={'settings': base64.b64encode(proto).decode('ascii')})
        return base64.b64decode(data['settings']) if isinstance(data, dict) and data.get('settings') else b''

    async def get_status_settings(self) -> StatusSettings:
        """
        The account-wide status, custom status and "display current
        activity" switch, as stored on Discord.

        Returns
        -------
        :class:`StatusSettings`

        Examples
        --------
        >>> settings = await client.get_status_settings()
        >>> settings.status, settings.custom_status
        ('online', CustomStatus(text='nemu', ..., expires_at=datetime(...)))
        """
        return StatusSettings.from_preloaded(await self.get_settings_proto(1))

    async def _save_status_settings(self, settings: StatusSettings) -> StatusSettings:
        """
        Saves the status section and, when a gateway session is open, sends
        the matching presence (op 3) so the change shows immediately, which
        is exactly the pair of requests the web client makes.
        """
        await self._patch_settings_proto(settings.to_patch())
        gateway = self._gateway
        if gateway is not None and gateway.connected:
            try:
                await gateway.update_presence(settings.status or 'online', settings.activities())
            except Exception:
                # The setting is saved either way; presence catches up on
                # the next connect.
                pass
        return settings

    async def set_status(
        self,
        status: Literal['online', 'idle', 'dnd', 'invisible'],
        expires_at: datetime | None = None
    ) -> StatusSettings:
        """
        Sets the account-wide online state (what the web client's status
        picker changes). Persists across sessions, unlike
        :func:`GatewaySession.update_presence`; the custom status is kept.

        Parameters
        ----------
        status : :class:`str`
            ``online``, ``idle``, ``dnd`` or ``invisible``.
        expires_at : :class:`datetime`, default=None
            When to revert to online - the picker's 15 min / 1 h / 8 h /
            24 h / 3 days. None means "until I change it". Ignored for
            ``online``, which the web client never sends a timer for.

        Returns
        -------
        :class:`StatusSettings`
        """
        current = await self.get_status_settings()
        changes: dict[str, Any] = {
            'status': status,
            'status_expires_at': None if status == 'online' else expires_at,
        }
        # The web client stamps the change time only when the state itself
        # changes; picking a different timer for the same state keeps it.
        if status != current.status:
            changes['status_updated_at'] = datetime.now(timezone.utc)
        return await self._save_status_settings(current.replace(**changes))

    async def set_custom_status(
        self,
        text: str | None,
        emoji: str | None = None,
        expires_at: datetime | None = None,
        status: str | None = None
    ) -> StatusSettings:
        """
        Sets (or clears, with ``None``) the account-wide custom status.

        Written to the protobuf settings the way the web client does it
        (``PATCH /users/@me/settings-proto/1`` with the whole status
        section), so it persists and shows on every device. Clearing sends
        the section without a custom status, which is also what the web
        client does.

        What *other people* see is presence, not the stored setting: a
        connected session has to broadcast the custom status as an activity
        (op 3). This method does that when a gateway session from this
        client is open, and the official clients do it when they next
        connect (they do not re-broadcast on a settings change made
        elsewhere - measured 2026-10-14: an open web tab kept
        ``activities: []`` after the status was restored from here, and only
        showed it after a reload). So: keep a :func:`connect_gateway`
        session running, or reload the Discord app once.

        Parameters
        ----------
        text : :class:`str` | None
            Up to 128 characters. None (with no `emoji`) clears the status.
        emoji : :class:`str`, default=None
            Unicode emoji, ``name:id`` or ``<:name:id>`` for a custom one.
        expires_at : :class:`datetime`, default=None
            When Discord should clear it; None keeps it until changed.
        status : :class:`str`, default=None
            Also change the online status (``idle``, ``dnd``...).

        Returns
        -------
        :class:`StatusSettings`
            What is now stored.

        Examples
        --------
        >>> await client.set_custom_status('nemu')
        >>> await client.set_custom_status('back at 9', '🕘',
        ...     expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
        >>> await client.set_custom_status(None)   # clear
        """
        current = await self.get_status_settings()
        custom = None if text is None and emoji is None else CustomStatus.build(text, emoji, expires_at)
        changes: dict[str, Any] = {'custom_status': custom}
        if status is not None:
            changes['status'] = status
        elif current.status is None:
            changes['status'] = 'online'
        if changes.get('status') not in (None, current.status):
            changes['status_updated_at'] = datetime.now(timezone.utc)
            if changes['status'] == 'online':
                changes['status_expires_at'] = None
        return await self._save_status_settings(current.replace(**changes))

    # ---- users --------------------------------------------------------

    async def get_user(self, user_id: str) -> User:
        """
        A user by id.

        Parameters
        ----------
        user_id : :class:`str`

        Returns
        -------
        :class:`User`
        """
        data, _ = await self.get(f'/users/{as_id(user_id)}')
        return User(self, data)

    async def get_user_profile(
        self,
        user_id: str,
        guild_id: str | None = None,
        with_mutual_guilds: bool = True,
        with_mutual_friends_count: bool = False
    ) -> Profile:
        """
        The profile card: bio, banner, connections, mutual guilds.

        Parameters
        ----------
        user_id : :class:`str`
        guild_id : :class:`str`, default=None
            Also fetch their membership in this guild.

        Returns
        -------
        :class:`Profile`
        """
        params: dict[str, Any] = {
            'with_mutual_guilds': str(with_mutual_guilds).lower(),
            'with_mutual_friends_count': str(with_mutual_friends_count).lower(),
            'with_mutual_friends': str(with_mutual_friends_count).lower(),
        }
        if guild_id is not None:
            params['guild_id'] = as_id(guild_id)
        data, _ = await self.get(f'/users/{as_id(user_id)}/profile', params=params)
        return Profile(self, data)

    # ---- relationships ------------------------------------------------

    async def get_relationships(self) -> list[Relationship]:
        """
        Every relationship: friends, blocks, incoming and outgoing requests.
        """
        data, _ = await self.get('/users/@me/relationships')
        return [Relationship(self, r) for r in data]

    async def get_friends(self) -> list[Relationship]:
        return [r for r in await self.get_relationships() if r.is_friend]

    async def get_blocked_users(self) -> list[Relationship]:
        return [r for r in await self.get_relationships() if r.is_blocked]

    async def get_friend_requests(self) -> list[Relationship]:
        """Pending requests, incoming and outgoing."""
        return [r for r in await self.get_relationships()
                if r.type in (RelationshipType.INCOMING_REQUEST, RelationshipType.OUTGOING_REQUEST)]

    async def send_friend_request(self, username: str, discriminator: str | None = None) -> None:
        """
        Sends a friend request by username.

        Parameters
        ----------
        username : :class:`str`
        discriminator : :class:`str`, default=None
            Only for legacy ``name#1234`` accounts.
        """
        if discriminator is None and '#' in username:
            username, discriminator = username.rsplit('#', 1)
        await self.post('/users/@me/relationships', json={
            'username': username, 'discriminator': discriminator or None})

    async def is_friend(self, user_id: str) -> bool:
        """
        Whether `user_id` is currently a friend.

        Discord returns ``404`` with error code ``10013`` ("Unknown User")
        from the profile endpoint when the user is not a friend / is blocked
        (captured in ``discord_block_unblock_reqSent.har``). That response is
        the not-friend flag; a ``200`` profile response means the user is
        visible as a friend.
        """
        data, response = await self.get(
            f'/users/{as_id(user_id)}/profile',
            params={
                'with_mutual_guilds': 'false',
                'with_mutual_friends': 'false',
                'with_mutual_friends_count': 'false',
            },
            raise_exception=False,
        )
        if (response.status_code == 404 and isinstance(data, dict)
                and data.get('code') in (10013, '10013')):
            return False
        if response.status_code >= 400:
            raise exception_from_response(response.status_code, data, response.headers)
        return True

    check_friend = is_friend

    async def add_friend(self, user_id: str) -> None:
        """
        Sends a friend request to, or accepts one from, `user_id`.
        """
        await self.put(f'/users/@me/relationships/{as_id(user_id)}', json={})

    async def remove_friend(self, user_id: str) -> None:
        """
        Removes a friend, cancels or declines a request, or unblocks.
        """
        await self.delete(f'/users/@me/relationships/{as_id(user_id)}')

    remove_relationship = remove_friend

    async def block_user(self, user_id: str) -> None:
        await self.put(f'/users/@me/relationships/{as_id(user_id)}',
                       json={'type': int(RelationshipType.BLOCKED)})

    async def unblock_user(self, user_id: str) -> None:
        await self.remove_friend(user_id)

    async def set_friend_nickname(self, user_id: str, nickname: str | None) -> None:
        """A private nickname for a friend (None clears it)."""
        await self.patch(f'/users/@me/relationships/{as_id(user_id)}',
                         json={'nickname': nickname})

    # ---- direct messages -----------------------------------------------

    async def get_dm_channels(self) -> list[Channel]:
        """
        Every open DM and group DM (``/users/@me/channels``).
        """
        data, _ = await self.get('/users/@me/channels')
        return [channel_from_data(self, c) for c in data]

    async def create_dm(self, user_id: str) -> Channel:
        """
        Opens the DM channel with a user (returns the existing one if open).

        Parameters
        ----------
        user_id : :class:`str`

        Returns
        -------
        :class:`DMChannel`
        """
        data, _ = await self.post('/users/@me/channels', json={'recipients': [as_id(user_id)]})
        return channel_from_data(self, data)

    async def create_group_dm(self, user_ids: list[str]) -> Channel:
        """
        Creates a group DM with friends.

        Parameters
        ----------
        user_ids : list[:class:`str`]
            Two or more friends.

        Returns
        -------
        :class:`GroupChannel`
        """
        data, _ = await self.post('/users/@me/channels',
                                  json={'recipients': [as_id(u) for u in user_ids]})
        return channel_from_data(self, data)

    async def send_dm(self, user_id: str, content: str | None = None, **kwargs) -> Message:
        """
        Sends a direct message, opening the channel if needed.

        Parameters
        ----------
        user_id : :class:`str`
        content : :class:`str`
        **kwargs
            See :func:`send_message`.

        Returns
        -------
        :class:`Message`
        """
        channel = await self.create_dm(user_id)
        return await self.send_message(channel.id, content, **kwargs)

    async def close_dm(self, channel_id: str) -> Channel:
        """Hides a DM from the sidebar; the history stays."""
        data, _ = await self.delete(f'/channels/{as_id(channel_id)}')
        return channel_from_data(self, data)

    async def add_group_recipient(self, channel_id: str, user_id: str) -> None:
        await self.put(f'/channels/{as_id(channel_id)}/recipients/{as_id(user_id)}')

    async def remove_group_recipient(self, channel_id: str, user_id: str) -> None:
        await self.delete(f'/channels/{as_id(channel_id)}/recipients/{as_id(user_id)}')

    async def leave_group_dm(self, channel_id: str, silent: bool = False) -> None:
        """Leaves a group DM; `silent` skips the "left the group" message."""
        await self.delete(f'/channels/{as_id(channel_id)}',
                          params={'silent': 'true'} if silent else None)

    async def edit_group_dm(self, channel_id: str, name: str | None = None,
                            icon: str | bytes | None = None) -> Channel:
        body: dict[str, Any] = {}
        if name is not None:
            body['name'] = name
        if icon is not None:
            body['icon'] = _data_uri(icon) if icon != '' else None
        return await self.edit_channel(channel_id, **body)

    # ---- channels -----------------------------------------------------

    async def get_channel(self, channel_id: str) -> Channel:
        """
        A channel, DM or thread by id.

        Returns
        -------
        :class:`Channel`
        """
        data, _ = await self.get(f'/channels/{as_id(channel_id)}')
        return channel_from_data(self, data)

    async def edit_channel(self, channel_id: str, **fields) -> Channel:
        """
        Edits channel fields (``name``, ``topic``, ``nsfw``,
        ``rate_limit_per_user``, ``archived``, ``locked``...).
        """
        data, _ = await self.patch(f'/channels/{as_id(channel_id)}', json=fields)
        return channel_from_data(self, data)

    async def delete_channel(self, channel_id: str) -> Channel:
        """Deletes a channel or thread; closes a DM; leaves a group DM."""
        data, _ = await self.delete(f'/channels/{as_id(channel_id)}')
        return channel_from_data(self, data)

    async def create_channel(
        self,
        guild_id: str,
        name: str,
        type: int = ChannelType.GUILD_TEXT,
        parent_id: str | None = None,
        topic: str | None = None,
        **fields
    ) -> Channel:
        """
        Creates a guild channel (needs Manage Channels).
        """
        body: dict[str, Any] = {'name': name, 'type': int(type), **fields}
        if parent_id is not None:
            body['parent_id'] = as_id(parent_id)
        if topic is not None:
            body['topic'] = topic
        data, _ = await self.post(f'/guilds/{as_id(guild_id)}/channels', json=body)
        return channel_from_data(self, data)

    # ---- messages -----------------------------------------------------

    async def get_messages(
        self,
        channel_id: str,
        limit: int = 50,
        before: str | None = None,
        after: str | None = None,
        around: str | None = None
    ) -> Result[Message]:
        """
        Message history, newest first.

        Parameters
        ----------
        channel_id : :class:`str`
        limit : :class:`int`, default=50
            1 to 100.
        before, after, around : :class:`str`
            Message ids to anchor on (at most one).

        Returns
        -------
        Result[:class:`Message`]
            :func:`Result.next` goes further back in time,
            :func:`Result.previous` towards now.

        Examples
        --------
        >>> page = await client.get_messages(channel_id, 100)
        >>> while page:
        ...     for message in page:
        ...         print(message.author, message.content)
        ...     page = await page.next()
        """
        limit = max(1, min(int(limit), 100))
        params: dict[str, Any] = {'limit': limit}
        if before is not None:
            params['before'] = as_id(before)
        if after is not None:
            params['after'] = as_id(after)
        if around is not None:
            params['around'] = as_id(around)
        data, _ = await self.get(f'/channels/{as_id(channel_id)}/messages', params=params)
        messages = [Message(self, m) for m in data]
        # `after` pages arrive oldest-first; normalise so callers always
        # see newest-first and the cursors mean the same thing.
        messages.sort(key=lambda m: int(m.id), reverse=True)
        if not messages:
            return Result([])
        oldest, newest = messages[-1].id, messages[0].id

        async def fetch_next():
            return await self.get_messages(channel_id, limit, before=oldest)

        async def fetch_previous():
            return await self.get_messages(channel_id, limit, after=newest)

        return Result(messages, fetch_next, oldest, fetch_previous, newest)

    async def get_message(self, channel_id: str, message_id: str) -> Message:
        """
        One message by id.

        ``GET /channels/{id}/messages/{id}`` is closed to user accounts, so
        this asks for the one message ``around`` the id instead.
        """
        message_id = as_id(message_id)
        data, _ = await self.get(f'/channels/{as_id(channel_id)}/messages',
                                 params={'limit': 1, 'around': message_id})
        for m in data:
            if str(m.get('id')) == message_id:
                return Message(self, m)
        raise UnknownMessage(f'status: 404, code: 10008, message: "Unknown Message {message_id}"',
                             code=10008)

    async def upload_files(self, channel_id: str, files) -> list[dict]:
        """
        Uploads attachments through the endpoint the current web client uses
        (``POST /channels/{id}/attachments``), returning the attachment
        payloads to include when sending or editing a message.

        Parameters
        ----------
        channel_id : :class:`str`
        files
            Same forms :func:`send_message` accepts.

        Returns
        -------
        list[:class:`dict`]
            ``{'id', 'filename', 'uploaded_filename'}`` per file, ready for
            the ``attachments`` field of a message.
        """
        prepared = _prepare_files(files)
        if not prepared:
            return []
        uploaded = await self._upload_prepared(channel_id, prepared, allow_legacy=False)
        return uploaded or []

    async def _upload_prepared(self, channel_id: str, prepared: list[tuple[str, bytes, str]],
                               *, allow_legacy: bool = False) -> list[dict] | None:
        descriptors = [
            {
                'id': str(uuid.uuid4()),
                'filename': name,
                'file_size': len(data),
                'is_clip': False,
                'original_content_type': content_type,
            }
            for name, data, content_type in prepared
        ]
        result, _ = await self.post(
            f'/channels/{as_id(channel_id)}/attachments', json={'files': descriptors},
            raise_exception=not allow_legacy)
        uploaded = (result or {}).get('attachments') if isinstance(result, dict) else None
        if (not isinstance(uploaded, list) or len(uploaded) < len(prepared)
                or not all(isinstance(meta, dict) and meta.get('upload_url')
                           and meta.get('upload_filename') for meta in uploaded[:len(prepared)])):
            if allow_legacy:
                return None
            raise DiscordException(
                f'Attachment upload endpoint returned no upload URLs: {result!r}')
        attachments: list[dict] = []
        for index, ((name, data, _content_type), meta) in enumerate(zip(prepared, uploaded)):
            upload_url = meta['upload_url']
            upload_filename = meta['upload_filename']
            response = await self.http.put(
                upload_url, content=data,
                headers={'content-type': 'application/octet-stream'})
            if response.status_code >= 400:
                try:
                    body = response.json()
                except ValueError:
                    body = response.text
                raise exception_from_response(response.status_code, body, response.headers)
            attachments.append({
                'id': str(index),
                'filename': name,
                'uploaded_filename': upload_filename,
            })
        return attachments

    async def _try_upload_files(self, channel_id: str, prepared: list[tuple[str, bytes, str]]
                                ) -> list[dict] | None:
        """
        Uploads via the current attachment endpoint, or returns None when the
        response does not look like it (so a legacy multipart send can run).
        """
        return await self._upload_prepared(channel_id, prepared, allow_legacy=True)

    async def send_message(
        self,
        channel_id: str,
        content: str | None = None,
        *,
        files=None,
        reply_to: str | Message | Any | None = None,
        mention_author: bool = True,
        tts: bool = False,
        embeds: list[dict] | None = None,
        sticker_ids: list[str] | None = None,
        poll: dict | None = None,
        suppress_embeds: bool = False,
        silent: bool = False,
        allowed_mentions: dict | None = None,
        fail_if_not_exists: bool | None = None,
        nonce: str | None = None,
        **fields
    ) -> Message:
        """
        Sends a message.

        Parameters
        ----------
        channel_id : :class:`str`
        content : :class:`str`, default=None
            Up to 2000 characters (4000 with Nitro).
        files : path | bytes | (filename, bytes) | file object | list of those
            Up to ten attachments. A filename starting with ``SPOILER_`` is
            shown as a spoiler.
        reply_to : :class:`str` | :class:`Message` | :class:`MessageReference`, default=None
            The message to reply to.
        mention_author : :class:`bool`, default=True
            Whether the reply pings its author.
        tts : :class:`bool`, default=False
        embeds : list[:class:`dict`], default=None
            Raw embed objects. Discord only lets user accounts send embeds
            in a few cases (link previews are generated server side), so
            most of the time this is rejected.
        sticker_ids : list[:class:`str`], default=None
        poll : :class:`dict`, default=None
            ``{'question': str, 'answers': [str, ...], 'duration': hours,
            'allow_multiselect': bool}``. Answers may also be
            ``{'text': ..., 'emoji': ...}``.
        suppress_embeds : :class:`bool`, default=False
            Send without link previews.
        silent : :class:`bool`, default=False
            Send without a notification (``@silent``).
        allowed_mentions : :class:`dict`, default=None
            Raw allowed-mentions object; overrides `mention_author`.
        fail_if_not_exists : :class:`bool`, default=None
            Optional legacy field; the current web client omits it.
        nonce : :class:`str`, default=None
            Defaults to a fresh snowflake, like the web client.
        **fields
            Any other raw field.

        Returns
        -------
        :class:`Message`

        Examples
        --------
        >>> await client.send_message(channel_id, 'hello')
        >>> await client.send_message(channel_id, files=['photo.png'])
        >>> await client.send_message(channel_id, 'see above', reply_to=message)
        """
        body: dict[str, Any] = {
            'content': content or '',
            'tts': tts,
            'nonce': nonce or generate_nonce(),
            **fields,
        }
        flags = int(fields.get('flags', 0) or 0)
        if suppress_embeds:
            flags |= MessageFlags.SUPPRESS_EMBEDS
        if silent:
            flags |= MessageFlags.SUPPRESS_NOTIFICATIONS
        body['flags'] = flags
        if reply_to is not None:
            ref: dict[str, Any] = {
                'channel_id': as_id(channel_id),
                'message_id': as_id(getattr(reply_to, 'message_id', None) or reply_to),
            }
            guild_id = getattr(reply_to, 'guild_id', None)
            if guild_id:
                ref['guild_id'] = as_id(guild_id)
            if fail_if_not_exists is not None:
                ref['fail_if_not_exists'] = bool(fail_if_not_exists)
            body['message_reference'] = ref
            if allowed_mentions is None and not mention_author:
                allowed_mentions = {'parse': ['users', 'roles', 'everyone'], 'replied_user': False}
        if allowed_mentions is not None:
            body['allowed_mentions'] = allowed_mentions
        if embeds:
            body['embeds'] = embeds
        if sticker_ids:
            body['sticker_ids'] = [as_id(s) for s in sticker_ids]
        if poll:
            body['poll'] = _build_poll(poll)

        prepared = _prepare_files(files)
        if prepared:
            uploaded = await self._try_upload_files(channel_id, prepared)
            if uploaded is not None:
                body['attachments'] = uploaded
                data, _ = await self.post(f'/channels/{as_id(channel_id)}/messages', json=body)
            else:
                # Older endpoint shape: multipart to /messages. Kept for
                # compatibility with mocks and servers predating pre-upload.
                body['attachments'] = [
                    {'id': str(i), 'filename': name} for i, (name, _, _) in enumerate(prepared)]
                data, _ = await self.post(f'/channels/{as_id(channel_id)}/messages',
                                          json=body, files=prepared)
        else:
            data, _ = await self.post(f'/channels/{as_id(channel_id)}/messages', json=body)
        return Message(self, data)

    async def reply(
        self,
        channel_id: str,
        message_id: Any = None,
        content: str | None = None,
        *,
        reply_to: Any = None,
        **kwargs
    ) -> Message:
        """
        Replies to a message (`send_message` with ``reply_to`` set).

        Accepts ``client.reply(channel_id, message_id, 'text')`` or
        ``client.reply(channel_id, 'text', reply_to=message)``.
        """
        if reply_to is not None and content is None and message_id is not None:
            # reply(channel_id, 'text', reply_to=message)
            content, message_id = message_id, reply_to  # type: ignore[assignment]
        target = reply_to if reply_to is not None else message_id
        return await self.send_message(channel_id, content, reply_to=target, **kwargs)

    async def edit_message(
        self,
        channel_id: str,
        message_id: str,
        content: str | None = None,
        *,
        embeds: list[dict] | None = None,
        flags: int | None = None,
        attachments: list[dict] | None = None,
        components: list[dict] | None = None,
        allowed_mentions: dict | None = None,
        files=None,
        **fields
    ) -> Message:
        """
        Edits one of your messages.

        Parameters
        ----------
        content : :class:`str`
        attachments : list[:class:`dict`], default=None
            The attachments to *keep* (``[{'id': ...}]``); omit to keep all,
            pass ``[]`` to remove all.
        files : path | bytes | (filename, bytes) | file object | list of those
            New attachments to add, uploaded before the PATCH the way the
            current web client does it.
        components : list[:class:`dict`], default=None
        allowed_mentions : :class:`dict`, default=None
        flags : :class:`int`
            e.g. :attr:`MessageFlags.SUPPRESS_EMBEDS` to drop the previews.
        """
        body: dict[str, Any] = dict(fields)
        if content is not None:
            body['content'] = content
        if embeds is not None:
            body['embeds'] = embeds
        if flags is not None:
            body['flags'] = flags
        if components is not None:
            body['components'] = components
        if allowed_mentions is not None:
            body['allowed_mentions'] = allowed_mentions
        if files:
            uploaded = await self.upload_files(channel_id, files)
            kept = [_attachment_dict(a) for a in (attachments or [])]
            body['attachments'] = kept + uploaded
        elif attachments is not None:
            body['attachments'] = [_attachment_dict(a) for a in attachments]
        data, _ = await self.patch(
            f'/channels/{as_id(channel_id)}/messages/{as_id(message_id)}', json=body)
        return Message(self, data)

    async def delete_message(self, channel_id: str, message_id: str) -> None:
        """
        Deletes a message (yours, or any with Manage Messages).
        """
        await self.delete(f'/channels/{as_id(channel_id)}/messages/{as_id(message_id)}')

    async def add_reaction(self, channel_id: str, message_id: str, emoji: str,
                           burst: bool = False) -> None:
        """
        Reacts to a message.

        Parameters
        ----------
        emoji : :class:`str`
            Unicode (``'👍'``), ``'name:id'`` or ``'<:name:id>'``.
        burst : :class:`bool`, default=False
            A super reaction (Nitro).
        """
        await self.put(
            f'/channels/{as_id(channel_id)}/messages/{as_id(message_id)}'
            f'/reactions/{encode_emoji(emoji)}/@me',
            params={'location': 'Message', 'type': 1 if burst else 0})

    async def remove_reaction(self, channel_id: str, message_id: str, emoji: str,
                              user_id: str | None = None) -> None:
        """
        Removes a reaction - yours by default, or `user_id`'s with Manage
        Messages.
        """
        who = as_id(user_id) if user_id else '@me'
        await self.delete(
            f'/channels/{as_id(channel_id)}/messages/{as_id(message_id)}'
            f'/reactions/{encode_emoji(emoji)}/{who}',
            params={'location': 'Message', 'burst': 'false'})

    async def clear_reactions(self, channel_id: str, message_id: str,
                              emoji: str | None = None) -> None:
        """Removes every reaction (of one emoji, or all); needs Manage Messages."""
        path = f'/channels/{as_id(channel_id)}/messages/{as_id(message_id)}/reactions'
        if emoji is not None:
            path += f'/{encode_emoji(emoji)}'
        await self.delete(path)

    async def get_reactions(self, channel_id: str, message_id: str, emoji: str,
                            limit: int = 100, after: str | None = None) -> list[User]:
        """
        Who reacted with `emoji`.

        Returns
        -------
        list[:class:`User`]
        """
        params: dict[str, Any] = {'limit': max(1, min(int(limit), 100)), 'type': 0}
        if after is not None:
            params['after'] = as_id(after)
        data, _ = await self.get(
            f'/channels/{as_id(channel_id)}/messages/{as_id(message_id)}'
            f'/reactions/{encode_emoji(emoji)}', params=params)
        return [User(self, u) for u in data]

    async def pin_message(self, channel_id: str, message_id: str) -> None:
        await self.put(f'/channels/{as_id(channel_id)}/pins/{as_id(message_id)}')

    async def unpin_message(self, channel_id: str, message_id: str) -> None:
        await self.delete(f'/channels/{as_id(channel_id)}/pins/{as_id(message_id)}')

    async def get_pinned_messages(self, channel_id: str) -> list[Message]:
        data, _ = await self.get(f'/channels/{as_id(channel_id)}/pins')
        return [Message(self, m) for m in data]

    async def trigger_typing(self, channel_id: str) -> dict | None:
        """
        Shows "is typing..." for about ten seconds (or until a message is
        sent). Sending one before a reply looks a lot more human than an
        instant answer.

        The current endpoint answers 200 with slowmode information
        (``message_send_cooldown_ms``, ``thread_create_cooldown_ms``); that
        body is returned as a dict, or None when Discord answers 204.

        Returns
        -------
        dict | None
        """
        data, _ = await self.post(f'/channels/{as_id(channel_id)}/typing')
        return data if isinstance(data, dict) else None

    async def typing(self, channel_id: str) -> dict | None:
        """Alias of :func:`trigger_typing`."""
        return await self.trigger_typing(channel_id)

    send_typing = trigger_typing

    async def ack_message(self, channel_id: str, message_id: str | None,
                          manual: bool = False, mention_count: int = 0) -> dict | None:
        """
        Marks a channel as read up to `message_id`.

        The web client calls this each time a channel is viewed; a bot that
        never does leaves every channel "unread" on your other devices.

        Parameters
        ----------
        manual : :class:`bool`, default=False
            A "mark as unread" style manual ack.
        """
        if message_id is None:
            return None
        body: dict[str, Any] = {'token': None, 'last_viewed': days_since_epoch()}
        if manual:
            body['manual'] = True
            body['mention_count'] = mention_count
        data, _ = await self.post(
            f'/channels/{as_id(channel_id)}/messages/{as_id(message_id)}/ack', json=body)
        return data

    async def search_messages(
        self,
        *,
        guild_id: str | None = None,
        channel_id: str | None = None,
        content: str | None = None,
        author_id: str | list[str] | None = None,
        mentions: str | list[str] | None = None,
        has: str | list[str] | None = None,
        min_id: str | None = None,
        max_id: str | None = None,
        pinned: bool | None = None,
        limit: int = 25,
        offset: int = 0,
        sort_by: Literal['timestamp', 'relevance'] = 'timestamp',
        sort_order: Literal['desc', 'asc'] = 'desc',
        include_nsfw: bool = True
    ) -> Result[Message]:
        """
        Searches messages, like the search box in the web client.

        Parameters
        ----------
        guild_id : :class:`str`, default=None
            Search a guild (optionally narrowed with `channel_id`).
        channel_id : :class:`str`, default=None
            Without `guild_id`: search a DM or group DM.
        content : :class:`str`
        author_id, mentions : :class:`str` | list[:class:`str`]
        has : ``'link'``, ``'embed'``, ``'file'``, ``'video'``, ``'image'``, ``'sound'``, ``'sticker'``
        min_id, max_id : :class:`str`
            Snowflakes bounding the time range.
        limit : :class:`int`, default=25
            Up to 25.
        offset : :class:`int`, default=0

        Returns
        -------
        Result[:class:`Message`]
            :attr:`Result.total` holds the total hit count.
        """
        if guild_id is None and channel_id is None:
            raise ValueError('Pass guild_id or channel_id.')
        params: dict[str, Any] = {
            'limit': max(1, min(int(limit), 25)),
            'offset': int(offset),
            'sort_by': sort_by,
            'sort_order': sort_order,
            'include_nsfw': str(include_nsfw).lower(),
        }
        if content:
            params['content'] = content
        if guild_id is not None and channel_id is not None:
            params['channel_id'] = as_id(channel_id)
        if author_id:
            params['author_id'] = [as_id(a) for a in _as_list(author_id)]
        if mentions:
            params['mentions'] = [as_id(m) for m in _as_list(mentions)]
        if has:
            params['has'] = _as_list(has)
        if min_id is not None:
            params['min_id'] = as_id(min_id)
        if max_id is not None:
            params['max_id'] = as_id(max_id)
        if pinned is not None:
            params['pinned'] = str(pinned).lower()
        if guild_id is not None:
            path = f'/guilds/{as_id(guild_id)}/messages/search'
        else:
            path = f'/channels/{as_id(channel_id)}/messages/search'

        for _ in range(5):
            data, response = await self.get(path, params=params)
            # 202 means the search index is still warming up for this guild.
            if response.status_code != 202:
                break
            await asyncio.sleep(float((data or {}).get('retry_after', 1)) + 0.1)

        hits = []
        for group in (data or {}).get('messages') or []:
            hit = next((m for m in group if m.get('hit')), group[0] if group else None)
            if hit:
                hits.append(Message(self, hit))
        total = (data or {}).get('total_results')

        kwargs = dict(guild_id=guild_id, channel_id=channel_id, content=content,
                      author_id=author_id, mentions=mentions, has=has, min_id=min_id,
                      max_id=max_id, pinned=pinned, limit=limit, sort_by=sort_by,
                      sort_order=sort_order, include_nsfw=include_nsfw)
        next_offset = offset + len(hits)
        fetch_next = fetch_previous = None
        if hits and (total is None or next_offset < total):
            async def fetch_next():
                return await self.search_messages(offset=next_offset, **kwargs)
        if offset > 0:
            prev_offset = max(0, offset - limit)

            async def fetch_previous():
                return await self.search_messages(offset=prev_offset, **kwargs)
        return Result(hits, fetch_next, str(next_offset) if fetch_next else None,
                      fetch_previous, str(max(0, offset - limit)) if fetch_previous else None,
                      total)

    async def get_mentions(self, limit: int = 25, roles: bool = True, everyone: bool = True,
                           guild_id: str | None = None) -> list[Message]:
        """
        Recent messages mentioning you (the inbox "Mentions" tab).
        """
        params: dict[str, Any] = {'limit': max(1, min(int(limit), 100)),
                                  'roles': str(roles).lower(), 'everyone': str(everyone).lower()}
        if guild_id is not None:
            params['guild_id'] = as_id(guild_id)
        data, _ = await self.get('/users/@me/mentions', params=params)
        return [Message(self, m) for m in data]

    # ---- polls ----------------------------------------------------------

    async def vote_poll(self, channel_id: str, message_id: str, answer_ids: list[int]) -> None:
        """Casts (or with an empty list retracts) your vote."""
        await self.put(f'/channels/{as_id(channel_id)}/polls/{as_id(message_id)}/answers/@me',
                       json={'answer_ids': [str(a) for a in answer_ids]})

    async def get_poll_voters(self, channel_id: str, message_id: str, answer_id: int,
                              limit: int = 100, after: str | None = None) -> list[User]:
        params: dict[str, Any] = {'limit': max(1, min(int(limit), 100))}
        if after is not None:
            params['after'] = as_id(after)
        data, _ = await self.get(
            f'/channels/{as_id(channel_id)}/polls/{as_id(message_id)}/answers/{int(answer_id)}',
            params=params)
        return [User(self, u) for u in (data or {}).get('users') or []]

    async def end_poll(self, channel_id: str, message_id: str) -> Message:
        data, _ = await self.post(
            f'/channels/{as_id(channel_id)}/polls/{as_id(message_id)}/expire')
        return Message(self, data)

    # ---- invites --------------------------------------------------------

    async def create_invite(self, channel_id: str, max_age: int = 86400, max_uses: int = 0,
                            temporary: bool = False, unique: bool = True) -> Invite:
        """
        Creates an invite to a channel (needs Create Invite).

        Parameters
        ----------
        max_age : :class:`int`, default=86400
            Seconds; 0 for never.
        max_uses : :class:`int`, default=0
            0 for unlimited.
        """
        data, _ = await self.post(f'/channels/{as_id(channel_id)}/invites', json={
            'max_age': max_age, 'max_uses': max_uses, 'temporary': temporary,
            'unique': unique, 'flags': 0})
        return Invite(self, data)

    async def get_invite(self, code: str, with_counts: bool = True) -> Invite:
        """
        Looks an invite up without accepting it.
        """
        code = _invite_code(code)
        data, _ = await self.get(f'/invites/{code}', params={
            'with_counts': str(with_counts).lower(), 'with_expiration': 'true'})
        return Invite(self, data)

    async def accept_invite(self, code: str) -> Invite:
        """
        Joins the guild (or group DM) behind an invite.

        Discord often demands a captcha here for sessions it does not trust,
        and joining many guilds quickly is one of the fastest ways to get an
        account flagged.

        Parameters
        ----------
        code : :class:`str`
            The code or the full ``discord.gg/...`` link.

        Returns
        -------
        :class:`Invite`
        """
        code = _invite_code(code)
        session_id = self._gateway.session_id if self._gateway is not None else None
        data, _ = await self.post(f'/invites/{code}', json={'session_id': session_id})
        return Invite(self, data)

    join_guild = accept_invite

    async def delete_invite(self, code: str) -> Invite:
        data, _ = await self.delete(f'/invites/{_invite_code(code)}')
        return Invite(self, data)

    # ---- threads --------------------------------------------------------

    async def create_thread(
        self,
        channel_id: str,
        name: str,
        message_id: str | None = None,
        auto_archive_duration: int = 1440,
        private: bool = False,
        content: str | None = None
    ) -> Channel:
        """
        Starts a thread, from a message or standalone.

        Parameters
        ----------
        auto_archive_duration : :class:`int`, default=1440
            Minutes: 60, 1440, 4320 or 10080.
        private : :class:`bool`, default=False
            A private thread (standalone only).
        content : :class:`str`, default=None
            The first post, required in forum channels.
        """
        body: dict[str, Any] = {'name': name, 'auto_archive_duration': auto_archive_duration,
                                'location': 'Message' if message_id else 'Thread'}
        if message_id is not None:
            path = f'/channels/{as_id(channel_id)}/messages/{as_id(message_id)}/threads'
        else:
            path = f'/channels/{as_id(channel_id)}/threads'
            body['type'] = int(ChannelType.PRIVATE_THREAD if private else ChannelType.PUBLIC_THREAD)
            if content is not None:
                body['message'] = {'content': content}
        data, _ = await self.post(path, json=body)
        return channel_from_data(self, data)

    async def join_thread(self, thread_id: str) -> None:
        await self.put(f'/channels/{as_id(thread_id)}/thread-members/@me')

    async def leave_thread(self, thread_id: str) -> None:
        await self.delete(f'/channels/{as_id(thread_id)}/thread-members/@me')

    async def search_threads(self, channel_id: str, archived: bool = False, offset: int = 0,
                             limit: int = 25, sort_by: str = 'last_message_time') -> dict | None:
        """
        One page of a channel's threads (``/channels/{id}/threads/search``),
        the endpoint the web client's thread browser uses and the only one a
        user account can list threads through.

        Returns
        -------
        :class:`dict` | None
            ``{'threads': [...], 'has_more': bool, 'total_results': int}``;
            None when the channel refuses (no access or no threads).
        """
        params = {'sort_by': sort_by, 'sort_order': 'desc',
                  'archived': str(archived).lower(), 'offset': int(offset), 'limit': int(limit)}
        data, response = await self.get(f'/channels/{as_id(channel_id)}/threads/search',
                                        params=params, raise_exception=False)
        if response.status_code >= 400:
            return None
        return data if isinstance(data, dict) else None

    async def get_archived_threads(self, channel_id: str, private: bool = False,
                                   before: str | None = None, limit: int = 50) -> list[Channel]:
        kind = 'private' if private else 'public'
        params: dict[str, Any] = {'limit': limit}
        if before is not None:
            params['before'] = before
        data, _ = await self.get(
            f'/channels/{as_id(channel_id)}/threads/archived/{kind}', params=params)
        return [channel_from_data(self, t) for t in (data or {}).get('threads') or []]

    async def get_active_threads(self, guild_id: str) -> list[Channel]:
        data, _ = await self.get(f'/guilds/{as_id(guild_id)}/threads/active')
        return [channel_from_data(self, t) for t in (data or {}).get('threads') or []]

    # ---- guilds ---------------------------------------------------------

    async def get_guilds(self, with_counts: bool = True) -> list[Guild]:
        """
        Every guild the account is in (``/users/@me/guilds``).

        The objects are partial: name, icon, your permissions and the
        approximate counts. :func:`get_guild` fills the rest; the gateway
        READY has everything at once.
        """
        data, _ = await self.get('/users/@me/guilds',
                                 params={'with_counts': str(with_counts).lower()})
        return [Guild(self, g) for g in data]

    async def get_guild(self, guild_id: str, with_counts: bool = True) -> Guild:
        """
        A guild by id, with roles, emojis and stickers.
        """
        data, _ = await self.get(f'/guilds/{as_id(guild_id)}',
                                 params={'with_counts': str(with_counts).lower()})
        return Guild(self, data)

    async def get_guild_preview(self, guild_id: str) -> Guild:
        """A public guild's preview (works without being a member)."""
        data, _ = await self.get(f'/guilds/{as_id(guild_id)}/preview')
        return Guild(self, data)

    async def get_guild_channels(self, guild_id: str) -> list[Channel]:
        data, _ = await self.get(f'/guilds/{as_id(guild_id)}/channels')
        return [channel_from_data(self, {**c, 'guild_id': as_id(guild_id)}) for c in data]

    async def get_guild_roles(self, guild_id: str) -> list[Role]:
        data, _ = await self.get(f'/guilds/{as_id(guild_id)}/roles')
        return [Role(self, r, as_id(guild_id)) for r in data]

    async def get_guild_emojis(self, guild_id: str) -> list[Emoji]:
        data, _ = await self.get(f'/guilds/{as_id(guild_id)}/emojis')
        return [Emoji(self, e, as_id(guild_id)) for e in data]

    async def get_guild_stickers(self, guild_id: str) -> list[Sticker]:
        data, _ = await self.get(f'/guilds/{as_id(guild_id)}/stickers')
        return [Sticker(self, s) for s in data]

    async def get_member(self, guild_id: str, user_id: str) -> Member:
        """
        A guild member (nickname, roles, join date).
        """
        data, _ = await self.get(f'/guilds/{as_id(guild_id)}/members/{as_id(user_id)}')
        return Member(self, data, as_id(guild_id))

    async def search_members(self, guild_id: str, query: str, limit: int = 10) -> list[Member]:
        """
        Members whose username or nickname starts with `query`.

        Some guilds answer 403 to user accounts here; the member sidebar in
        the web client is filled through the gateway instead, see
        :func:`GatewaySession.get_guild_members`.
        """
        data, _ = await self.get(f'/guilds/{as_id(guild_id)}/members/search',
                                 params={'query': query, 'limit': max(1, min(int(limit), 1000))})
        return [Member(self, m, as_id(guild_id)) for m in data]

    async def leave_guild(self, guild_id: str, lurking: bool = False) -> None:
        """
        Leaves a guild.
        """
        await self.delete(f'/users/@me/guilds/{as_id(guild_id)}', json={'lurking': lurking})

    async def edit_my_nick(self, guild_id: str, nick: str | None) -> Member:
        """Changes your nickname in a guild (None clears it)."""
        data, _ = await self.patch(f'/guilds/{as_id(guild_id)}/members/@me', json={'nick': nick})
        return Member(self, data, as_id(guild_id))

    async def get_guild_invites(self, guild_id: str) -> list[Invite]:
        data, _ = await self.get(f'/guilds/{as_id(guild_id)}/invites')
        return [Invite(self, i) for i in data]

    async def kick_member(self, guild_id: str, user_id: str, reason: str | None = None) -> None:
        await self.delete(f'/guilds/{as_id(guild_id)}/members/{as_id(user_id)}',
                          headers=_reason_header(reason))

    async def ban_member(self, guild_id: str, user_id: str, delete_message_seconds: int = 0,
                         reason: str | None = None) -> None:
        await self.put(f'/guilds/{as_id(guild_id)}/bans/{as_id(user_id)}',
                       json={'delete_message_seconds': delete_message_seconds},
                       headers=_reason_header(reason))

    async def unban_member(self, guild_id: str, user_id: str, reason: str | None = None) -> None:
        await self.delete(f'/guilds/{as_id(guild_id)}/bans/{as_id(user_id)}',
                          headers=_reason_header(reason))

    async def add_member_role(self, guild_id: str, user_id: str, role_id: str) -> None:
        await self.put(f'/guilds/{as_id(guild_id)}/members/{as_id(user_id)}/roles/{as_id(role_id)}')

    async def remove_member_role(self, guild_id: str, user_id: str, role_id: str) -> None:
        await self.delete(f'/guilds/{as_id(guild_id)}/members/{as_id(user_id)}/roles/{as_id(role_id)}')

    async def timeout_member(self, guild_id: str, user_id: str, until: datetime | None,
                             reason: str | None = None) -> Member:
        """Times a member out until `until` (None lifts it)."""
        value = until.astimezone(timezone.utc).isoformat() if until is not None else None
        data, _ = await self.patch(f'/guilds/{as_id(guild_id)}/members/{as_id(user_id)}',
                                   json={'communication_disabled_until': value},
                                   headers=_reason_header(reason))
        return Member(self, data, as_id(guild_id))

    # ---- gateway --------------------------------------------------------

    async def get_gateway_url(self) -> str:
        data, _ = await self.get('/gateway')
        return data['url']

    async def connect_gateway(self, presence: dict | None = None,
                              auto_reconnect: bool = True) -> GatewaySession:
        """
        Opens a gateway session and waits for READY.

        Parameters
        ----------
        presence : :class:`dict`, default=None
            Initial presence, e.g. ``{'status': 'invisible'}``.
        auto_reconnect : :class:`bool`, default=True

        Returns
        -------
        :class:`GatewaySession`
            Iterate it for events; :attr:`GatewaySession.ready` has the
            account state.

        Examples
        --------
        >>> session = await client.connect_gateway()
        >>> async for event in session:
        ...     if event.message and not event.message.author.bot:
        ...         print(event.message.content)
        """
        session = GatewaySession(self, presence=presence, auto_reconnect=auto_reconnect)
        await session.connect()
        self._gateway = session
        await session.wait_ready()
        return session


# ---- helpers --------------------------------------------------------------

def _attachment_dict(attachment: Any) -> dict:
    """The JSON object an edit's ``attachments`` list wants for one item."""
    if isinstance(attachment, dict):
        return dict(attachment)
    raw = getattr(attachment, '_data', None)
    if isinstance(raw, dict):
        return dict(raw)
    item: dict[str, Any] = {'id': as_id(attachment)}
    for key in ('filename', 'description', 'duration_secs', 'waveform'):
        value = getattr(attachment, key, None)
        if value is not None:
            item[key] = value
    return item


def _json_dumps(obj: Any) -> str:
    return json.dumps(obj, separators=(',', ':'), ensure_ascii=False)


def _as_list(value) -> list:
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _invite_code(code: str) -> str:
    code = code.strip()
    for prefix in ('https://', 'http://'):
        if code.startswith(prefix):
            code = code[len(prefix):]
    for host in ('discord.gg/', 'discord.com/invite/', 'discordapp.com/invite/', 'www.'):
        if code.startswith(host):
            code = code[len(host):]
    return code.strip('/').split('?')[0]


def _reason_header(reason: str | None) -> dict | None:
    if not reason:
        return None
    from urllib.parse import quote
    return {'x-audit-log-reason': quote(reason, safe=' ')}


def _build_poll(poll: dict) -> dict:
    from ..utils import emoji_to_dict
    answers = []
    for answer in poll.get('answers') or []:
        if isinstance(answer, str):
            answers.append({'poll_media': {'text': answer}})
        else:
            media: dict[str, Any] = {'text': answer.get('text')}
            if answer.get('emoji'):
                media['emoji'] = emoji_to_dict(answer['emoji'])
            answers.append({'poll_media': media})
    return {
        'question': {'text': poll.get('question', '')},
        'answers': answers,
        'duration': int(poll.get('duration', 24)),
        'allow_multiselect': bool(poll.get('allow_multiselect', False)),
        'layout_type': int(poll.get('layout_type', 1)),
    }


def _form_error_message(exc: BadRequest) -> str | None:
    """The first human-readable message out of a 50035 error tree."""
    def walk(node):
        if isinstance(node, dict):
            for item in node.get('_errors') or []:
                if isinstance(item, dict) and item.get('message'):
                    return item['message']
            for value in node.values():
                found = walk(value)
                if found:
                    return found
        return None
    return walk(exc.errors) if exc.errors else None
