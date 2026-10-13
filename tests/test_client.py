import asyncio
import json

import httpx
import pytest

from diskit import Client, InvalidToken, Message, UnknownMessage
from diskit.constants import TOKEN_ENV
from diskit.utils import decode_super_properties


def make_client(handler, **kwargs):
    kwargs.setdefault('token', 'tok.en')
    return Client('ja', transport=httpx.MockTransport(handler), **kwargs)


def run(coro):
    return asyncio.run(coro)


def test_token_from_env(monkeypatch):
    monkeypatch.setenv(TOKEN_ENV, 'from-env')
    assert Client().token == 'from-env'
    assert Client(token='explicit').token == 'explicit'
    monkeypatch.delenv(TOKEN_ENV)
    assert Client().token is None


def test_request_without_token_raises_before_sending(monkeypatch):
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    client = Client(transport=httpx.MockTransport(handler))
    with pytest.raises(InvalidToken):
        run(client.get_me())
    assert calls == []


def test_headers_match_web_client():
    seen = {}

    def handler(request):
        seen['headers'] = request.headers
        seen['method'] = request.method
        return httpx.Response(200, json={'id': '1', 'username': 'me', 'discriminator': '0'})

    client = make_client(handler, timezone='Asia/Tokyo')
    me = run(client.get_me())
    h = seen['headers']
    assert me.username == 'me'
    assert h['authorization'] == 'tok.en'          # raw token, no "Bearer"
    assert h['x-discord-locale'] == 'ja'
    assert h['x-discord-timezone'] == 'Asia/Tokyo'
    assert h['x-debug-options'] == 'bugReporterEnabled'
    assert h['referer'] == 'https://discord.com/channels/@me'
    assert h['accept-language'].startswith('ja,')
    assert 'origin' not in h and 'content-type' not in h
    props = decode_super_properties(h['x-super-properties'])
    assert props['system_locale'] == 'ja'
    assert props['browser_user_agent'] == h['user-agent']
    assert props['client_build_number'] == client.super_properties['client_build_number']
    # the launch ids are minted once per client
    assert props['client_launch_id'] == client.super_properties['client_launch_id']


def test_post_sends_compact_json_and_origin():
    seen = {}

    def handler(request):
        seen['headers'] = request.headers
        seen['body'] = request.content
        seen['url'] = str(request.url)
        return httpx.Response(200, json={'id': '10', 'channel_id': '5', 'content': 'hi',
                                         'author': {'id': '1', 'username': 'me', 'discriminator': '0'}})

    client = make_client(handler)
    message = run(client.send_message('5', 'hi', reply_to='9', mention_author=False, silent=True))
    assert isinstance(message, Message) and message.content == 'hi'
    assert seen['url'] == 'https://discord.com/api/v9/channels/5/messages'
    assert seen['headers']['origin'] == 'https://discord.com'
    assert seen['headers']['content-type'] == 'application/json'
    body = json.loads(seen['body'])
    assert seen['body'] == json.dumps(body, separators=(',', ':'), ensure_ascii=False).encode()
    assert body['content'] == 'hi' and body['tts'] is False
    assert body['nonce'].isdigit()
    assert body['flags'] == 4096
    assert body['message_reference'] == {'channel_id': '5', 'message_id': '9', 'type': 0, 'fail_if_not_exists': False}
    assert body['allowed_mentions']['replied_user'] is False


def test_send_message_with_files_is_multipart():
    seen = {}

    def handler(request):
        seen['headers'] = request.headers
        seen['body'] = request.content
        return httpx.Response(200, json={'id': '10', 'channel_id': '5', 'content': '',
                                         'attachments': [{'id': '1', 'filename': 'x.txt', 'size': 3, 'url': 'u', 'proxy_url': 'p'}]})

    client = make_client(handler)
    message = run(client.send_message('5', files=[('x.txt', b'abc')]))
    assert message.attachments[0].filename == 'x.txt'
    assert seen['headers']['content-type'].startswith('multipart/form-data')
    assert b'name="payload_json"' in seen['body']
    assert b'name="files[0]"; filename="x.txt"' in seen['body']
    assert b'"attachments":[{"id":"0","filename":"x.txt"}]' in seen['body']


def test_get_messages_sorts_newest_first_and_paginates():
    calls = []

    def handler(request):
        calls.append(dict(request.url.params))
        if request.url.params.get('after'):
            # `after` pages come back oldest first
            return httpx.Response(200, json=[{'id': '30', 'channel_id': '5'}, {'id': '40', 'channel_id': '5'}])
        if request.url.params.get('before'):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[{'id': '20', 'channel_id': '5'}, {'id': '10', 'channel_id': '5'}])

    client = make_client(handler)

    async def go():
        page = await client.get_messages('5', 2)
        assert [m.id for m in page] == ['20', '10']
        assert page.next_cursor == '10' and page.previous_cursor == '20'
        newer = await page.previous()
        assert [m.id for m in newer] == ['40', '30']
        older = await page.next()
        assert len(older) == 0 and not older
        assert len(await older.next()) == 0

    run(go())
    assert calls[0] == {'limit': '2'}
    assert calls[1] == {'limit': '2', 'after': '20'}
    assert calls[2] == {'limit': '2', 'before': '10'}


def test_rate_limit_is_retried_then_errors_mapped():
    attempts = []

    def handler(request):
        attempts.append(request.url.path)
        if len(attempts) == 1:
            return httpx.Response(429, json={'message': 'You are being rate limited.', 'retry_after': 0.01, 'global': False})
        return httpx.Response(404, json={'message': 'Unknown Message', 'code': 10008})

    client = make_client(handler)
    with pytest.raises(UnknownMessage) as info:
        run(client.delete_message('1', '2'))
    assert len(attempts) == 2
    assert info.value.code == 10008


def test_no_content_response_is_none_and_delete_sends_json_body():
    seen = {}

    def handler(request):
        seen['method'] = request.method
        seen['body'] = request.content
        return httpx.Response(204)

    client = make_client(handler)
    run(client.leave_guild('77'))
    assert seen['method'] == 'DELETE'
    assert json.loads(seen['body']) == {'lurking': False}


def test_get_message_uses_around_and_raises_when_missing():
    def handler(request):
        assert request.url.params['around'] == '2'
        return httpx.Response(200, json=[{'id': '3', 'channel_id': '1'}])

    client = make_client(handler)
    with pytest.raises(UnknownMessage):
        run(client.get_message('1', '2'))


def test_reaction_path_is_encoded():
    seen = {}

    def handler(request):
        seen['url'] = str(request.url)
        return httpx.Response(204)

    client = make_client(handler)
    run(client.add_reaction('1', '2', '👍'))
    assert seen['url'] == 'https://discord.com/api/v9/channels/1/messages/2/reactions/%F0%9F%91%8D/@me?location=Message&type=0'
    run(client.remove_reaction('1', '2', '<:AGI:3>'))
    assert seen['url'] == 'https://discord.com/api/v9/channels/1/messages/2/reactions/AGI:3/@me?location=Message&burst=false'


def test_download_sends_no_token():
    seen = {}

    def handler(request):
        seen['headers'] = request.headers
        return httpx.Response(200, content=b'bytes')

    client = make_client(handler)
    assert run(client.download('https://cdn.discordapp.com/attachments/1/2/a.png')) == b'bytes'
    assert 'authorization' not in seen['headers']
