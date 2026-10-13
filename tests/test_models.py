"""
Model parsing against payloads shaped like the ones the gateway and REST
API send (shapes captured 2026-10-13; ids and names are made up).
"""
from datetime import timezone

from diskit import (
    Channel,
    ChannelType,
    DMChannel,
    GroupChannel,
    Guild,
    Message,
    MessageType,
    ReadyEvent,
    Relationship,
    RelationshipType,
    Thread,
    User,
)
from diskit.channel import channel_from_data


class FakeClient:
    pass


CLIENT = FakeClient()

AUTHOR = {
    'vad_colors': None, 'username': 'alice', 'public_flags': 0,
    'primary_guild': {'tag': 'TAG', 'identity_guild_id': '100', 'identity_enabled': True, 'badge': 'b'},
    'id': '1000000000000000001', 'global_name': 'Alice', 'display_name_styles': None,
    'discriminator': '0', 'collectibles': None, 'clan': None, 'avatar_decoration_data': None,
    'avatar': 'c65d80dc31243d146357961a7826739c',
}

MESSAGE_CREATE = {
    'type': 19, 'tts': False, 'timestamp': '2026-10-13T13:09:04.698000+00:00',
    'referenced_message': {
        'type': 0, 'tts': False, 'timestamp': '2026-10-13T13:08:55.271000+00:00', 'pinned': False,
        'mentions': [], 'mention_roles': [], 'mention_everyone': False, 'id': '1559553524193304597',
        'flags': 0, 'embeds': [], 'edited_timestamp': None, 'content': 'original', 'components': [],
        'channel_type': 0, 'channel_id': '1552346936898752623',
        'author': {**AUTHOR, 'id': '1000000000000000002', 'username': 'bob', 'global_name': None},
        'attachments': [],
    },
    'pinned': False, 'nonce': '1559553562554400768',
    'message_reference': {'type': 0, 'message_id': '1559553524193304597',
                          'guild_id': '1551195569429422202', 'channel_id': '1552346936898752623'},
    'mentions': [{**AUTHOR, 'id': '1000000000000000002', 'username': 'bob', 'global_name': None,
                  'member': {'roles': [], 'nick': 'Bobby', 'joined_at': '2026-09-20T15:06:08.758000+00:00'}}],
    'mention_roles': [], 'mention_everyone': False,
    'member': {'roles': ['1551654769863565312', '1551654197135540388'], 'premium_since': None,
               'pending': False, 'nick': None, 'mute': False, 'joined_at': '2026-09-24T11:20:41.027000+00:00',
               'flags': 98, 'deaf': False, 'communication_disabled_until': None, 'banner': None, 'avatar': None},
    'id': '1559553563733000254', 'flags': 0, 'embeds': [], 'edited_timestamp': None, 'content': 'hello',
    'components': [], 'channel_type': 0, 'channel_id': '1552346936898752623', 'author': AUTHOR,
    'attachments': [{'id': '1', 'filename': 'a.png', 'size': 10, 'url': 'https://cdn.discordapp.com/attachments/1/1/a.png?ex=1',
                     'proxy_url': 'https://media.discordapp.net/attachments/1/1/a.png', 'content_type': 'image/png'}],
    'guild_id': '1551195569429422202',
}


def test_message_from_gateway_shape():
    m = Message(CLIENT, MESSAGE_CREATE)
    assert m.id == '1559553563733000254'
    assert m.guild_id == '1551195569429422202'
    assert m.author.username == 'alice'
    assert m.author.display_name == 'Alice'
    assert m.author.guild_tag == 'TAG'
    assert m.member is not None and m.member.user is m.author
    assert m.member.roles == ['1551654769863565312', '1551654197135540388']
    assert m.member.joined_at.year == 2026
    assert m.type == MessageType.REPLY and m.is_reply
    assert m.referenced_message.content == 'original'
    assert m.referenced_message.author.display_name == 'bob'
    assert m.message_reference.message_id == '1559553524193304597'
    assert m.mentions[0].id == '1000000000000000002'
    assert m.mentions_user('1000000000000000002')
    assert m.timestamp.tzinfo is not None and m.timestamp.hour == 13
    assert m.created_at.year == 2026
    assert m.url == 'https://discord.com/channels/1551195569429422202/1552346936898752623/1559553563733000254'
    assert m.attachments[0].is_image and m.attachments[0].filename == 'a.png'
    assert not m.is_dm and not m.is_system
    assert m.nonce == '1559553562554400768'


def test_partial_message_update_has_no_author():
    m = Message(CLIENT, {'id': '1', 'channel_id': '2', 'embeds': [{'type': 'link', 'url': 'https://x'}]})
    assert m.author is None
    assert m.embeds[0].type == 'link'
    assert m.content == ''
    assert m.is_dm
    assert m.url == 'https://discord.com/channels/@me/2/1'


def test_unknown_message_type_does_not_crash():
    m = Message(CLIENT, {'id': '1', 'channel_id': '2', 'type': 9999})
    assert m.type == 9999


def test_dm_channel_from_ready_shape_resolves_recipients():
    users = {'1044899728971796513': User(CLIENT, {**AUTHOR, 'id': '1044899728971796513', 'username': 'carol', 'global_name': 'Carol'})}
    data = {'type': 1, 'safety_warnings': [], 'recipient_ids': ['1044899728971796513'], 'recipient_flags': 0,
            'last_message_id': '1507396460776526058', 'is_spam': False, 'is_message_request_timestamp': None,
            'is_message_request': False, 'id': '1265971353769738342', 'flags': 0}
    ch = channel_from_data(CLIENT, data, users)
    assert isinstance(ch, DMChannel) and ch.is_dm and ch.is_private
    assert ch.recipient_ids == ['1044899728971796513']
    assert ch.recipient.username == 'carol'
    assert ch.display_name == 'Carol'
    assert ch.url == 'https://discord.com/channels/@me/1265971353769738342'
    assert ch.last_message_id == '1507396460776526058'


def test_rest_dm_channel_embeds_recipients():
    data = {'id': '1', 'type': 1, 'recipients': [{**AUTHOR}], 'last_message_id': None}
    ch = channel_from_data(CLIENT, data)
    assert ch.recipients[0].username == 'alice'
    assert ch.recipient_ids == ['1000000000000000001']


def test_group_and_thread_and_unknown_types():
    group = channel_from_data(CLIENT, {'id': '3', 'type': 3, 'name': '', 'recipients': [AUTHOR], 'owner_id': '1'})
    assert isinstance(group, GroupChannel) and group.is_group
    assert group.display_name == 'Alice'
    thread = channel_from_data(CLIENT, {'id': '4', 'type': 11, 'name': 't', 'parent_id': '9',
                                        'thread_metadata': {'archived': True, 'locked': False}})
    assert isinstance(thread, Thread) and thread.is_thread and thread.archived and not thread.locked
    odd = channel_from_data(CLIENT, {'id': '5', 'type': 99})
    assert type(odd) is Channel and odd.type == 99


GATEWAY_GUILD = {
    'version': 1, 'threads': [], 'stickers': [], 'stage_instances': [],
    'roles': [{'unicode_emoji': None, 'tags': {}, 'position': 0, 'permissions': '1096116560842305',
               'name': '@everyone', 'mentionable': False, 'managed': False, 'id': '807245652072857610',
               'icon': None, 'hoist': False, 'flags': 0, 'color': 0}],
    'properties': {'default_message_notifications': 1, 'explicit_content_filter': 2, 'verification_level': 2,
                   'vanity_url_code': None, 'rules_channel_id': '807246227351535616', 'system_channel_id': '807245652072857613',
                   'features': ['COMMUNITY', 'NEWS'], 'nsfw': False, 'id': '807245652072857610', 'premium_tier': 1,
                   'owner_id': '389240817124114434', 'name': 'yt-dlp', 'preferred_locale': 'en-US',
                   'icon': 'dc1ae5f4eaa70301d97a4e530d3099e1', 'profile': {'tag': '_dlp', 'badge': 'x'}},
    'premium_subscription_count': 5, 'member_count': 49968, 'lazy': True, 'large': True,
    'joined_at': '2026-09-10T18:26:56.315000+00:00', 'id': '807245652072857610',
    'emojis': [{'roles': [], 'require_colons': True, 'name': 'troll', 'managed': False, 'id': '865797779346948106',
                'available': True, 'animated': False}],
    'channels': [
        {'type': 0, 'topic': None, 'position': 16, 'permission_overwrites': [], 'parent_id': '807247266749612114',
         'nsfw': False, 'name': 'github', 'last_message_id': '1559541622981533778', 'id': '809848347183546378', 'flags': 0},
        {'type': 4, 'position': 0, 'name': 'category', 'id': '807247266749612114'},
        {'type': 2, 'position': 1, 'name': 'voice', 'id': '807247266749612115', 'bitrate': 64000},
    ],
}


def test_guild_from_gateway_shape():
    g = Guild(CLIENT, GATEWAY_GUILD)
    assert g.id == '807245652072857610' and g.name == 'yt-dlp'
    assert g.owner_id == '389240817124114434'
    assert g.member_count == 49968 and g.premium_tier == 1 and g.large
    assert g.tag == '_dlp'
    assert 'COMMUNITY' in g.features
    assert g.icon_url == 'https://cdn.discordapp.com/icons/807245652072857610/dc1ae5f4eaa70301d97a4e530d3099e1.png?size=1024'
    assert g.roles[0].name == '@everyone' and g.roles[0].is_everyone
    assert g.roles[0].permissions == 1096116560842305
    assert str(g.emojis[0]) == '<:troll:865797779346948106>'
    assert [c.name for c in g.text_channels] == ['github']
    assert [c.name for c in g.categories] == ['category']
    assert [c.name for c in g.voice_channels] == ['voice']
    assert g.get_channel('809848347183546378').guild_id == g.id
    assert g.joined_at.tzinfo is timezone.utc


def test_guild_from_users_me_guilds_shape():
    g = Guild(CLIENT, {'id': '1', 'name': 'n', 'icon': None, 'owner': True, 'permissions': '562949953421311',
                       'features': [], 'approximate_member_count': 12, 'approximate_presence_count': 3})
    assert g.owner is True and g.permissions == 562949953421311
    assert g.member_count == 12 and g.approximate_presence_count == 3
    assert g.icon_url is None and g.channels == []


def test_relationship_and_ready():
    users = [{**AUTHOR, 'id': '612785552315645953', 'username': 'dave', 'global_name': 'Dave'},
             {**AUTHOR, 'id': '722071083422973952', 'username': 'erin', 'global_name': None}]
    ready = ReadyEvent(CLIENT, {
        'user': {**AUTHOR, 'id': '720208933297324093', 'username': 'me', 'email': 'e@x', 'verified': True,
                 'mfa_enabled': True, 'premium_type': 2, 'bio': 'hi'},
        'users': users,
        'guilds': [GATEWAY_GUILD],
        'private_channels': [{'type': 1, 'recipient_ids': ['612785552315645953'], 'id': '55', 'last_message_id': None}],
        'relationships': [
            {'user_ignored': False, 'user_id': '612785552315645953', 'type': 4, 'nickname': None, 'is_spam_request': False, 'id': '612785552315645953'},
            {'user_ignored': False, 'user_id': '722071083422973952', 'type': 1, 'since': '2025-05-20T14:27:19.388000+00:00', 'nickname': 'Zoma', 'is_spam_request': False, 'id': '722071083422973952'},
        ],
        'session_id': 'sess', 'resume_gateway_url': 'wss://gateway-us-east1-d.discord.gg',
        'read_state': {'version': 1, 'partial': False, 'entries': [{'id': '55', 'mention_count': 0}]},
        'country_code': 'JP', 'v': 9,
    })
    assert ready.user.username == 'me' and ready.user.premium and ready.user.mfa_enabled
    assert ready.session_id == 'sess'
    assert ready.get_user('612785552315645953').display_name == 'Dave'
    assert ready.private_channels[0].recipient.username == 'dave'
    assert ready.get_channel('55').is_dm
    assert ready.get_channel('809848347183546378').name == 'github'
    assert len(ready.friends) == 1
    friend = ready.friends[0]
    assert isinstance(friend, Relationship)
    assert friend.user.username == 'erin' and friend.nickname == 'Zoma'
    assert friend.since.year == 2025
    outgoing = ready.relationships[0]
    assert outgoing.type == RelationshipType.OUTGOING_REQUEST and outgoing.is_outgoing_request
    assert ready.read_states[0]['id'] == '55'
    assert ready.guilds[0].name == 'yt-dlp'


def test_relationship_with_embedded_user():
    r = Relationship(CLIENT, {'id': '1', 'type': 3, 'user': AUTHOR})
    assert r.is_incoming_request and r.user.username == 'alice'
    odd = Relationship(CLIENT, {'id': '2', 'type': 42})
    assert odd.type == 42


def test_user_properties():
    u = User(CLIENT, AUTHOR)
    assert u.mention == '<@1000000000000000001>'
    assert u.tag == 'alice'
    assert u.avatar_url.endswith('/avatars/1000000000000000001/c65d80dc31243d146357961a7826739c.png?size=1024')
    legacy = User(CLIENT, {'id': '1', 'username': 'bot', 'discriminator': '0372', 'bot': True})
    assert legacy.tag == 'bot#0372' and legacy.bot
    assert ChannelType.DM == 1
