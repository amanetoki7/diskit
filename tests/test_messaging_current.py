import asyncio
import json

import httpx

from diskit import Client, Message, MessageReference


def make_client(handler):
    return Client('ja', token='tok.en', transport=httpx.MockTransport(handler))


def run(coro):
    return asyncio.run(coro)


def message_payload(**extra):
    data = {'id': '10', 'channel_id': '5', 'content': 'hi',
            'author': {'id': '1', 'username': 'me', 'discriminator': '0'}}
    data.update(extra)
    return data


def test_reply_reference_matches_current_web_client():
    seen = {}

    def handler(request):
        seen['body'] = json.loads(request.content)
        return httpx.Response(200, json=message_payload())

    client = make_client(handler)
    target = Message(client, message_payload(id='9', guild_id='77'))
    run(client.send_message('5', 'answer', reply_to=target))
    assert seen['body']['message_reference'] == {
        'channel_id': '5', 'message_id': '9', 'guild_id': '77'}
    assert 'allowed_mentions' not in seen['body']

    run(client.send_message('5', 'no ping', reply_to=target, mention_author=False))
    assert seen['body']['allowed_mentions'] == {
        'parse': ['users', 'roles', 'everyone'], 'replied_user': False}

    ref = MessageReference({'type': 0, 'message_id': '9', 'channel_id': '5', 'guild_id': '77'})
    run(client.send_message('5', 'answer', reply_to=ref))
    assert seen['body']['message_reference'] == {
        'channel_id': '5', 'message_id': '9', 'guild_id': '77'}


def test_trigger_typing_returns_current_cooldown_body_and_handles_204():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), request.content))
        if len(seen) == 1:
            return httpx.Response(200, json={'message_send_cooldown_ms': 2500,
                                              'thread_create_cooldown_ms': 5000})
        return httpx.Response(204)

    client = make_client(handler)
    result = run(client.trigger_typing('5'))
    assert result == {'message_send_cooldown_ms': 2500, 'thread_create_cooldown_ms': 5000}
    assert seen[0] == ('POST', 'https://discord.com/api/v9/channels/5/typing', b'')
    assert run(client.trigger_typing('5')) is None


def test_edit_message_and_message_edit_use_current_fields():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), json.loads(request.content)))
        return httpx.Response(200, json=message_payload(
            content='new', type=19, edited_timestamp='2026-12-23T12:00:00+00:00',
            attachments=[]))

    client = make_client(handler)
    edited = run(client.edit_message(
        '5', '10', 'new', components=[], allowed_mentions={'parse': []}))
    assert seen[-1][0] == 'PATCH'
    assert seen[-1][1] == 'https://discord.com/api/v9/channels/5/messages/10'
    assert seen[-1][2] == {'content': 'new', 'components': [], 'allowed_mentions': {'parse': []}}
    assert edited.is_edited and edited.edited_timestamp is not None

    original = Message(client, message_payload(
        type=19, mentions=[],
        message_reference={'type': 0, 'message_id': '9', 'channel_id': '5'},
        referenced_message=message_payload(id='9', author={'id': '2', 'username': 'them'})))
    run(original.edit('changed'))
    assert seen[-1][2]['allowed_mentions'] == {
        'parse': ['users', 'roles', 'everyone'], 'replied_user': False}


def test_attachment_upload_uses_current_endpoint_for_send_and_edit():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), request.content))
        if request.url.path == '/api/v9/channels/5/attachments':
            return httpx.Response(200, json={
                'attachments': [{'upload_url': 'https://upload.example/u',
                                 'upload_filename': 'uploaded/x.txt'}]})
        if request.url.host == 'upload.example':
            return httpx.Response(200)
        if request.method == 'PATCH':
            return httpx.Response(200, json=message_payload(
                attachments=[{'id': '0', 'filename': 'x.txt', 'size': 3,
                              'url': 'https://cdn/x', 'proxy_url': 'https://cdn/p'}]))
        return httpx.Response(200, json=message_payload(
            attachments=[{'id': '0', 'filename': 'x.txt', 'size': 3,
                          'url': 'https://cdn/x', 'proxy_url': 'https://cdn/p'}]))

    client = make_client(handler)
    run(client.send_message('5', 'hi', files=[('x.txt', b'abc')]))
    assert [s[0] for s in seen] == ['POST', 'PUT', 'POST']
    descriptor = json.loads(seen[0][2])['files'][0]
    assert descriptor['filename'] == 'x.txt' and descriptor['file_size'] == 3
    sent = json.loads(seen[-1][2])
    assert sent['attachments'] == [{'id': '0', 'filename': 'x.txt',
                                    'uploaded_filename': 'uploaded/x.txt'}]

    seen.clear()
    original = Message(client, message_payload(
        attachments=[{'id': '99', 'filename': 'old.png', 'size': 1,
                      'url': 'https://cdn/old', 'proxy_url': 'https://cdn/oldp'}]))
    run(original.edit('with file', files=[('x.txt', b'abc')]))
    assert [s[0] for s in seen] == ['POST', 'PUT', 'PATCH']
    edited = json.loads(seen[-1][2])
    assert edited['attachments'][0] == {'id': '99'}
    assert edited['attachments'][1]['uploaded_filename'] == 'uploaded/x.txt'


def test_fingerprint_matches_december_har():
    client = Client('ja', token='t')
    assert client.super_properties['client_build_number'] == 700444
    assert 'Chrome/159.0.0.0' in client.super_properties['browser_user_agent']
    assert client.super_properties['browser_version'] == '159.0.0.0'
    assert 'device_model_name' in client.super_properties
    assert client.super_properties['search_engine'] == ''
    run(client.close())
