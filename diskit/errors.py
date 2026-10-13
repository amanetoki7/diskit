"""
Exceptions raised by diskit.

Discord error codes seen in practice
------------------------------------
Discord answers with an HTTP status *and* a numeric ``code`` inside the body.
The status says which class of failure it is; the code says what actually
went wrong, and is what the subclasses below are keyed on.

======  =======================================================================
code    meaning
======  =======================================================================
0       Generic. ``401: Unauthorized`` with code 0 is a dead or wrong token.
10003   Unknown channel.
10004   Unknown guild.
10006   Unknown invite.
10008   Unknown message.
10013   Unknown user.
10062   Unknown interaction.
20012   Not authorised to perform this action on this application.
20016   Slowmode: the channel's ``rate_limit_per_user`` applies to you.
30001   Maximum number of guilds reached (100, 200 with Nitro).
30003   Maximum number of pins reached (50).
40001   Unauthorized.
40002   You need to verify your account (phone / email) to do this.
40003   Opening direct messages too fast.
40007   The user is banned from this guild.
50001   Missing access: you are not in the channel or guild.
50003   Cannot execute action on a DM channel.
50006   Cannot send an empty message.
50007   Cannot send messages to this user (DMs closed, or not friends).
50013   You lack permissions to perform that action.
50021   Cannot execute action on a system message.
50024   Cannot execute action on this channel type.
50035   Invalid form body: look at :attr:`DiscordException.errors`.
50083   The thread is archived.
60003   Two factor is required for this operation (see :class:`MFARequired`).
160002  Cannot reply without permission to read message history.
220001  Webhook services cannot be used in forum channels.
======  =======================================================================

Captcha
-------
A ``400`` whose body carries ``captcha_key`` means Discord wants an hCaptcha
solved before it will do what you asked. It happens on login, on joining a
guild by invite and on sending friend requests from a session Discord does
not trust yet. The library cannot solve it; :class:`CaptchaRequired` exposes
the site key and ``rqdata`` so an external solver can, and the solution goes
back as the ``X-Captcha-Key`` header of a retry.
"""

from __future__ import annotations


class DiscordException(Exception):
    """
    Base class for Discord API related exceptions.

    Attributes
    ----------
    headers : :class:`dict` | None
        Response headers, when the error came from an HTTP response.
    code : :class:`int` | None
        Discord's numeric error code (``0`` when it sent none).
    errors : :class:`dict` | None
        The per-field validation errors of a ``50035 Invalid Form Body``.
    """
    def __init__(
        self,
        *args: object,
        headers: dict | None = None,
        code: int | None = None,
        errors: dict | None = None
    ) -> None:
        super().__init__(*args)
        self.headers = dict(headers) if headers is not None else None
        self.code = code
        self.errors = errors


class BadRequest(DiscordException):
    """Exception raised for 400 Bad Request errors."""


class Unauthorized(DiscordException):
    """Exception raised for 401 Unauthorized errors."""


class Forbidden(DiscordException):
    """Exception raised for 403 Forbidden errors."""


class NotFound(DiscordException):
    """Exception raised for 404 Not Found errors."""


class RequestTimeout(DiscordException):
    """Exception raised for 408 Request Timeout errors."""


class TooManyRequests(DiscordException):
    """
    Exception raised for 429 Too Many Requests errors.

    Attributes
    ----------
    retry_after : :class:`float` | None
        Seconds to wait before retrying, from the body (preferred) or the
        ``retry-after`` header.
    is_global : :class:`bool`
        Whether the limit applies to every route, not just this one.
    """
    def __init__(self, *args, headers: dict | None = None, code=None, errors=None,
                 retry_after: float | None = None, is_global: bool = False) -> None:
        super().__init__(*args, headers=headers, code=code, errors=errors)
        if retry_after is None and headers is not None:
            value = headers.get('retry-after') or headers.get('x-ratelimit-reset-after')
            try:
                retry_after = float(value) if value is not None else None
            except ValueError:
                retry_after = None
        self.retry_after = retry_after
        self.is_global = is_global


class ServerError(DiscordException):
    """Exception raised for 5xx Server Error responses."""


class InvalidToken(Unauthorized):
    """
    Exception raised when the token is missing, malformed or revoked.

    Discord answers ``401`` with ``{"message": "401: Unauthorized", "code": 0}``
    for every one of those, so the message cannot tell them apart; a token
    that worked yesterday and dies today was revoked (usually by a password
    change or by Discord itself after it spotted automation).
    """


class CaptchaRequired(BadRequest):
    """
    Exception raised when Discord demands an hCaptcha before proceeding.

    Attributes
    ----------
    sitekey : :class:`str` | None
        The hCaptcha site key.
    service : :class:`str` | None
        ``'hcaptcha'`` in every case observed so far.
    rqdata : :class:`str` | None
        Data the solver must pass to hCaptcha (``captcha_rqdata``).
    rqtoken : :class:`str` | None
        Token to send back alongside the solution (``captcha_rqtoken``).
    """
    def __init__(self, *args, headers=None, code=None, errors=None,
                 sitekey: str | None = None, service: str | None = None,
                 rqdata: str | None = None, rqtoken: str | None = None) -> None:
        super().__init__(*args, headers=headers, code=code, errors=errors)
        self.sitekey = sitekey
        self.service = service
        self.rqdata = rqdata
        self.rqtoken = rqtoken


class MFARequired(Unauthorized):
    """
    Exception raised when an action needs a fresh two-factor confirmation.

    Discord answers ``401`` with code ``60003`` and an ``mfa`` object holding a
    ``ticket`` and the accepted ``methods``. Verify with
    :func:`Client.verify_mfa` and retry; the client then sends the resulting
    ``X-Discord-MFA-Authorization`` header automatically.

    Attributes
    ----------
    ticket : :class:`str` | None
    methods : list[:class:`dict`]
        Each has a ``type`` such as ``'totp'``, ``'sms'`` or ``'password'``.
    """
    def __init__(self, *args, headers=None, code=None, errors=None,
                 ticket: str | None = None, methods: list | None = None) -> None:
        super().__init__(*args, headers=headers, code=code, errors=errors)
        self.ticket = ticket
        self.methods = methods or []


class LoginFailed(DiscordException):
    """
    Exception raised when :func:`Client.login` is rejected.

    Wrong credentials, a locked account that must be verified by email, or a
    "new login location" that Discord wants confirmed from the mailbox all
    land here. The message is the one Discord sent.
    """


class AccountVerificationRequired(Forbidden):
    """Exception raised for code 40002: the account needs email or phone verification."""


class MissingAccess(Forbidden):
    """Exception raised for code 50001: not in the channel or guild."""


class MissingPermissions(Forbidden):
    """Exception raised for code 50013: the action needs a permission you lack."""


class CannotSendToUser(Forbidden):
    """
    Exception raised for code 50007: the user does not accept your messages.

    Either their DMs are closed to non-friends, they blocked you, or you share
    no guild with them.
    """


class OpeningDMsTooFast(Forbidden):
    """Exception raised for code 40003: too many new DM channels in a short time."""


class UnknownChannel(NotFound):
    """Exception raised for code 10003."""


class UnknownGuild(NotFound):
    """Exception raised for code 10004."""


class UnknownInvite(NotFound):
    """Exception raised for code 10006."""


class UnknownMessage(NotFound):
    """Exception raised for code 10008."""


class UnknownUser(NotFound):
    """Exception raised for code 10013."""


class InvalidFormBody(BadRequest):
    """
    Exception raised for code 50035.

    :attr:`errors` holds Discord's per-field breakdown, for example
    ``{'content': {'_errors': [{'code': 'BASE_TYPE_MAX_LENGTH', ...}]}}``.
    """


class EmptyMessage(BadRequest):
    """Exception raised for code 50006: nothing to send."""


class GatewayError(DiscordException):
    """Exception raised when the gateway connection cannot continue."""


class GatewayClosed(GatewayError):
    """
    Exception raised when Discord closes the gateway with a fatal code.

    Attributes
    ----------
    close_code : :class:`int` | None
    """
    def __init__(self, *args, close_code: int | None = None) -> None:
        super().__init__(*args)
        self.close_code = close_code


ERROR_CODE_TO_EXCEPTION: dict[int, type[DiscordException]] = {
    10003: UnknownChannel,
    10004: UnknownGuild,
    10006: UnknownInvite,
    10008: UnknownMessage,
    10013: UnknownUser,
    40002: AccountVerificationRequired,
    40003: OpeningDMsTooFast,
    50001: MissingAccess,
    50006: EmptyMessage,
    50007: CannotSendToUser,
    50013: MissingPermissions,
    50035: InvalidFormBody,
}

STATUS_TO_EXCEPTION: dict[int, type[DiscordException]] = {
    400: BadRequest,
    401: Unauthorized,
    403: Forbidden,
    404: NotFound,
    408: RequestTimeout,
    429: TooManyRequests,
}


def exception_from_response(
    status: int, data, headers: dict | None = None
) -> DiscordException:
    """
    Builds the exception matching an error response.

    Parameters
    ----------
    status : :class:`int`
        HTTP status code.
    data : :class:`dict` | :class:`str` | None
        Decoded JSON body, or the raw text when it was not JSON.
    headers : :class:`dict`, default=None
        Response headers.
    """
    body = data if isinstance(data, dict) else {}
    code = body.get('code')
    message = body.get('message') if isinstance(body.get('message'), str) else None
    errors = body.get('errors') if isinstance(body.get('errors'), dict) else None
    text = f'status: {status}, code: {code}, message: "{message if message is not None else data}"'

    # Captcha challenges come as 400 with a captcha_key list and no `code`.
    if 'captcha_key' in body:
        return CaptchaRequired(
            f'status: {status}, captcha required: {body.get("captcha_key")}',
            headers=headers, code=code, errors=errors,
            sitekey=body.get('captcha_sitekey'),
            service=body.get('captcha_service'),
            rqdata=body.get('captcha_rqdata'),
            rqtoken=body.get('captcha_rqtoken'),
        )

    if code == 60003 or (status == 401 and isinstance(body.get('mfa'), dict)):
        mfa = body.get('mfa') or {}
        return MFARequired(
            text, headers=headers, code=code, errors=errors,
            ticket=mfa.get('ticket'), methods=mfa.get('methods')
        )

    if status == 429:
        retry_after = body.get('retry_after')
        try:
            retry_after = float(retry_after) if retry_after is not None else None
        except (TypeError, ValueError):
            retry_after = None
        return TooManyRequests(
            text, headers=headers, code=code, errors=errors,
            retry_after=retry_after, is_global=bool(body.get('global'))
        )

    if status == 401 and (code in (0, None)):
        return InvalidToken(
            text + ' (missing, malformed or revoked token; set DISCORD_TOKEN '
            'or pass token= to Client)',
            headers=headers, code=code, errors=errors
        )

    cls = ERROR_CODE_TO_EXCEPTION.get(code) if code is not None else None
    if cls is None:
        if 500 <= status < 600:
            cls = ServerError
        else:
            cls = STATUS_TO_EXCEPTION.get(status, DiscordException)
    return cls(text, headers=headers, code=code, errors=errors)
