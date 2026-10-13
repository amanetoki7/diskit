import time
from datetime import datetime, timezone

from diskit.utils import (
    avatar_url,
    build_super_properties,
    days_since_epoch,
    decode_super_properties,
    encode_emoji,
    encode_super_properties,
    emoji_to_dict,
    generate_nonce,
    parse_timestamp,
    snowflake_time,
    totp_code,
)


def test_snowflake_time_reads_creation_date():
    # A message id captured on 2026-10-13 13:09 UTC.
    when = snowflake_time('1559553563733000254')
    assert when.tzinfo is timezone.utc
    assert (when.year, when.month, when.day, when.hour) == (2026, 10, 13, 13)


def test_generate_nonce_is_a_fresh_snowflake():
    nonce = generate_nonce()
    assert nonce.isdigit()
    delta = abs((snowflake_time(nonce) - datetime.now(timezone.utc)).total_seconds())
    assert delta < 5


def test_days_since_epoch_matches_read_state_scale():
    # read_state.last_viewed was 4294 on 2026-10-03; today is later.
    assert days_since_epoch() >= 4294
    assert days_since_epoch(datetime(2015, 1, 2, tzinfo=timezone.utc)) == 1


def test_parse_timestamp_variants():
    assert parse_timestamp('2026-10-13T13:09:04.698000+00:00') == datetime(
        2026, 10, 13, 13, 9, 4, 698000, tzinfo=timezone.utc)
    assert parse_timestamp('2023-05-11T20:10:37+00:00').minute == 10
    assert parse_timestamp('2023-05-11T20:10:37Z').tzinfo is not None
    assert parse_timestamp(None) is None
    assert parse_timestamp('not a date') is None


def test_super_properties_shape_and_roundtrip():
    props = build_super_properties(locale='ja')
    assert list(props)[:4] == ['os', 'browser', 'device', 'system_locale']
    assert props['system_locale'] == 'ja'
    assert props['browser_user_agent'] == props['browser_user_agent']
    assert props['client_build_number'] > 600000
    assert decode_super_properties(encode_super_properties(props)) == props


def test_encode_emoji():
    assert encode_emoji('👍') == '%F0%9F%91%8D'
    assert encode_emoji('<:AGI:1555531163529904168>') == 'AGI:1555531163529904168'
    assert encode_emoji('<a:party:1>') == 'party:1'
    assert encode_emoji('AGI:1555531163529904168') == 'AGI:1555531163529904168'
    assert emoji_to_dict('<a:party:1>') == {'name': 'party', 'id': '1', 'animated': True}
    assert emoji_to_dict('👍') == {'name': '👍', 'id': None}


def test_shortcodes_resolve_to_discords_own_table():
    import pytest
    from diskit.emoji_data import SHORTCODES
    from diskit.utils import resolve_shortcode
    assert len(SHORTCODES) > 1500
    assert resolve_shortcode(':heart:') == '❤️'
    assert resolve_shortcode(':thumbsup:') == '\U0001f44d'
    assert resolve_shortcode(':HEART:') == '❤️'
    assert resolve_shortcode(':thumbsup_tone2:') == '\U0001f44d\U0001f3fc'
    # non-shortcodes pass through untouched
    assert resolve_shortcode('👍') == '👍'
    assert resolve_shortcode('AGI:1555531163529904168') == 'AGI:1555531163529904168'
    assert resolve_shortcode('<:AGI:1>') == '<:AGI:1>'
    with pytest.raises(ValueError):
        resolve_shortcode(':definitely_not_an_emoji_xyz:')
    assert encode_emoji(':thumbsup:') == '%F0%9F%91%8D'
    assert emoji_to_dict(':heart:') == {'name': '❤️', 'id': None}


def test_avatar_url_default_index():
    assert avatar_url('720208933297324093', 'abc').endswith('/avatars/720208933297324093/abc.png?size=1024')
    assert avatar_url('720208933297324093', 'a_abc').endswith('.gif?size=1024')
    assert avatar_url('720208933297324093', None, '0').endswith(f'/embed/avatars/{(720208933297324093 >> 22) % 6}.png')
    assert avatar_url('1', None, '0003').endswith('/embed/avatars/3.png')


def test_totp_rfc6238_vector():
    # RFC 6238 appendix B, SHA-1, secret "12345678901234567890", T=59.
    secret = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
    assert totp_code(secret, timestamp=59, digits=8) == '94287082'
    assert totp_code(secret, timestamp=59) == '287082'
    assert totp_code('gezd gnbv gy3t qojq gezd gnbv gy3t qojq', timestamp=1111111109, digits=8) == '07081804'
    assert len(totp_code(secret)) == 6
