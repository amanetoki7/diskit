from diskit.errors import (
    BadRequest,
    CaptchaRequired,
    Forbidden,
    InvalidFormBody,
    InvalidToken,
    MFARequired,
    MissingPermissions,
    NotFound,
    ServerError,
    TooManyRequests,
    Unauthorized,
    UnknownMessage,
    exception_from_response,
)


def test_dead_token_is_invalid_token():
    exc = exception_from_response(401, {'message': '401: Unauthorized', 'code': 0})
    assert isinstance(exc, InvalidToken)
    assert isinstance(exc, Unauthorized)
    assert 'DISCORD_TOKEN' in str(exc)


def test_rate_limit_carries_retry_after():
    exc = exception_from_response(
        429, {'message': 'You are being rate limited.', 'retry_after': 1.5, 'global': False},
        {'retry-after': '2'})
    assert isinstance(exc, TooManyRequests)
    assert exc.retry_after == 1.5
    assert exc.is_global is False


def test_rate_limit_falls_back_to_header():
    exc = exception_from_response(429, 'html', {'retry-after': '3'})
    assert isinstance(exc, TooManyRequests)
    assert exc.retry_after == 3.0


def test_captcha():
    exc = exception_from_response(400, {
        'captcha_key': ['captcha-required'], 'captcha_sitekey': 'site', 'captcha_service': 'hcaptcha',
        'captcha_rqdata': 'rq', 'captcha_rqtoken': 'tok'})
    assert isinstance(exc, CaptchaRequired)
    assert isinstance(exc, BadRequest)
    assert (exc.sitekey, exc.service, exc.rqdata, exc.rqtoken) == ('site', 'hcaptcha', 'rq', 'tok')


def test_mfa_required():
    exc = exception_from_response(401, {
        'message': 'Two factor is required for this operation', 'code': 60003,
        'mfa': {'ticket': 'ticket', 'methods': [{'type': 'totp'}]}})
    assert isinstance(exc, MFARequired)
    assert exc.ticket == 'ticket'
    assert exc.methods[0]['type'] == 'totp'


def test_codes_map_to_subclasses():
    assert isinstance(exception_from_response(404, {'message': 'Unknown Message', 'code': 10008}), UnknownMessage)
    assert isinstance(exception_from_response(404, {'message': 'Unknown Message', 'code': 10008}), NotFound)
    assert isinstance(exception_from_response(403, {'message': 'Missing Permissions', 'code': 50013}), MissingPermissions)
    assert isinstance(exception_from_response(403, {'message': 'x', 'code': 999999}), Forbidden)
    exc = exception_from_response(400, {'message': 'Invalid Form Body', 'code': 50035,
                                        'errors': {'content': {'_errors': [{'code': 'BASE_TYPE_MAX_LENGTH', 'message': 'Must be 2000 or fewer in length.'}]}}})
    assert isinstance(exc, InvalidFormBody)
    assert exc.errors['content']['_errors'][0]['code'] == 'BASE_TYPE_MAX_LENGTH'
    assert exc.code == 50035


def test_server_error_with_html_body():
    exc = exception_from_response(502, '<html>bad gateway</html>')
    assert isinstance(exc, ServerError)
    assert 'bad gateway' in str(exc)
