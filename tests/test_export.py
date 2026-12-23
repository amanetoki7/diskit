"""
The DiscordChatExporter-compatible export: request helpers, models,
filters, markdown, writers and the exporter, against a fake Discord.
"""
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from diskit import Client
from diskit.cli import build_parser, run
from diskit.export import (
    DIRECT_MESSAGES_GUILD,
    DIRECT_MESSAGES_GUILD_ID,
    ExportChannel,
    ExportFormat,
    ExportGuild,
    ExportRequest,
    MessageFilter,
    PartitionLimit,
    export_channels,
    parse_snowflake,
)
from diskit.export.context import ExportContext, asset_file_name, format_date, normalize_asset_url
from diskit.export.exporter import fetch_threads, get_guild_channels, get_user_guilds, iter_messages, resolve_channels
from diskit.export.filters import FilterError
from diskit.export.markdown import (
    EmojiNode,
    FormattingNode,
    InlineCodeNode,
    LinkNode,
    MentionNode,
    TextNode,
    TimestampNode,
    extract_links,
    format_html,
    format_plain_text,
    parse,
    parse_minimal,
)
from diskit.export.models import ExportMessage, ExportUser, file_size_text, twemoji_url
from diskit.export.request import (
    default_output_file_name,
    escape_file_name,
    format_path,
    output_base_file_path,
    parse_datetime,
    partition_file_path,
    snowflake_from_datetime,
    snowflake_to_datetime,
)

GUILD_ID = '900000000000000001'
CATEGORY_ID = '900000000000000002'
CHANNEL_ID = '900000000000000010'
VOICE_ID = '900000000000000011'
THREAD_ID = '900000000000000020'
DM_ID = '900000000000000030'

ALICE = {'id': '1000000000000000001', 'username': 'alice', 'discriminator': '0', 'global_name': 'Alice',
         'avatar': 'aaaa', 'bot': False}
BOB = {'id': '1000000000000000002', 'username': 'bob', 'discriminator': '1234', 'global_name': None,
       'avatar': None, 'bot': False}
ROBOT = {'id': '1000000000000000003', 'username': 'robot', 'discriminator': '0', 'global_name': 'Robot',
         'avatar': None, 'bot': True}


def ts(i: int) -> str:
    return (datetime(2026, 10, 14, 3, 0, tzinfo=timezone.utc) + timedelta(minutes=i)).isoformat()


def message_id(i: int) -> str:
    # real-looking snowflakes, increasing with i
    return str(1559553563733000254 + i * (1 << 22))


MESSAGES = [
    {'id': message_id(1), 'type': 0, 'channel_id': CHANNEL_ID, 'author': ALICE, 'timestamp': ts(1),
     'content': 'hello **world** <@1000000000000000002> :heart: <:AGI:555> <#' + VOICE_ID + '>',
     'attachments': [], 'embeds': [], 'reactions': [{'emoji': {'id': None, 'name': '👍'}, 'count': 2}],
     'mentions': [BOB], 'pinned': True},
    {'id': message_id(2), 'type': 0, 'channel_id': CHANNEL_ID, 'author': ALICE, 'timestamp': ts(2),
     'content': '', 'attachments': [{'id': '1', 'filename': 'SPOILER_cat.png', 'size': 2048,
                                     'url': 'https://cdn.discordapp.com/attachments/1/2/SPOILER_cat.png?ex=1&is=2&hm=3',
                                     'proxy_url': 'https://media.discordapp.net/attachments/1/2/SPOILER_cat.png'}],
     'embeds': [], 'mentions': []},
    {'id': message_id(3), 'type': 7, 'channel_id': CHANNEL_ID, 'author': BOB, 'timestamp': ts(3), 'content': '',
     'attachments': [], 'embeds': [], 'mentions': []},
    {'id': message_id(4), 'type': 19, 'channel_id': CHANNEL_ID, 'author': BOB, 'timestamp': ts(4),
     'content': 'reply ||secret|| `code` https://example.com/x',
     'message_reference': {'message_id': message_id(1), 'channel_id': CHANNEL_ID, 'guild_id': GUILD_ID, 'type': 0},
     'referenced_message': {'id': message_id(1), 'type': 0, 'channel_id': CHANNEL_ID, 'author': ALICE,
                            'timestamp': ts(1), 'content': 'hello **world**', 'attachments': [], 'embeds': [],
                            'mentions': []},
     'attachments': [], 'embeds': [], 'mentions': [ALICE]},
    {'id': message_id(5), 'type': 0, 'channel_id': CHANNEL_ID, 'author': ROBOT, 'timestamp': ts(5),
     'content': 'embed time', 'attachments': [], 'mentions': [],
     'embeds': [{'type': 'rich', 'title': 'Title', 'description': 'Desc <@1000000000000000001>', 'color': 5793266,
                 'url': 'https://example.com', 'fields': [{'name': 'f', 'value': 'v', 'inline': True}],
                 'footer': {'text': 'foot'}, 'thumbnail': {'url': 'https://example.com/t.png', 'width': 1, 'height': 1}}],
     'edited_timestamp': ts(6)},
    {'id': message_id(6), 'type': 0, 'channel_id': CHANNEL_ID, 'author': ALICE, 'timestamp': ts(20),
     'content': 'later', 'attachments': [], 'embeds': [], 'mentions': []},
    {'id': message_id(7), 'type': 0, 'channel_id': CHANNEL_ID, 'author': ALICE, 'timestamp': ts(21),
     'content': '<t:1791900000:F> and <t:1791900000:R>', 'attachments': [], 'embeds': [], 'mentions': []},
]

GUILD = {'id': GUILD_ID, 'name': 'Test Guild', 'icon': 'iconhash'}
CHANNELS = [
    {'id': CATEGORY_ID, 'type': 4, 'name': 'Text channels', 'position': 0, 'guild_id': GUILD_ID},
    {'id': CHANNEL_ID, 'type': 0, 'name': 'general', 'position': 0, 'parent_id': CATEGORY_ID, 'guild_id': GUILD_ID,
     'topic': 'the topic', 'last_message_id': message_id(7)},
    {'id': VOICE_ID, 'type': 2, 'name': 'Voice', 'position': 1, 'parent_id': CATEGORY_ID, 'guild_id': GUILD_ID},
    {'id': '900000000000000012', 'type': 0, 'name': 'empty', 'position': 2, 'guild_id': GUILD_ID, 'last_message_id': None},
]
THREAD = {'id': THREAD_ID, 'type': 11, 'name': 'a thread', 'parent_id': CHANNEL_ID, 'guild_id': GUILD_ID,
          'last_message_id': message_id(7), 'thread_metadata': {'archived': False}}
DM = {'id': DM_ID, 'type': 1, 'recipients': [BOB, ALICE], 'last_message_id': message_id(2)}


def fake_discord(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    params = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
    if path == '/api/v9/users/@me/guilds':
        return httpx.Response(200, json=[GUILD] if params.get('after') == '0' else [])
    if path == f'/api/v9/guilds/{GUILD_ID}':
        return httpx.Response(200, json=GUILD)
    if path == f'/api/v9/guilds/{GUILD_ID}/channels':
        return httpx.Response(200, json=CHANNELS)
    if path == f'/api/v9/guilds/{GUILD_ID}/roles':
        return httpx.Response(200, json=[{'id': 'r1', 'name': 'Red', 'position': 2, 'color': 0xFF0000},
                                         {'id': 'r0', 'name': '@everyone', 'position': 0, 'color': 0}])
    if path.startswith(f'/api/v9/guilds/{GUILD_ID}/members/'):
        user_id = path.rsplit('/', 1)[1]
        if user_id == ALICE['id']:
            return httpx.Response(200, json={'user': ALICE, 'nick': 'Ally', 'roles': ['r1']})
        return httpx.Response(404, json={'message': 'Unknown Member', 'code': 10007})
    if path == '/api/v9/users/@me/channels':
        return httpx.Response(200, json=[DM])
    if path in (f'/api/v9/channels/{CHANNEL_ID}', f'/api/v9/channels/{CATEGORY_ID}', f'/api/v9/channels/{VOICE_ID}',
                f'/api/v9/channels/{THREAD_ID}', f'/api/v9/channels/{DM_ID}'):
        wanted = path.rsplit('/', 1)[1]
        for c in CHANNELS + [THREAD, DM]:
            if c['id'] == wanted:
                return httpx.Response(200, json=c)
    if path == f'/api/v9/channels/{CHANNEL_ID}/threads/search':
        if params.get('archived') == 'true':
            return httpx.Response(200, json={'threads': [], 'has_more': False})
        return httpx.Response(200, json={'threads': [THREAD], 'has_more': False})
    if path.endswith('/threads/search'):
        return httpx.Response(403, json={'message': 'Missing Access', 'code': 50001})
    if path in (f'/api/v9/channels/{CHANNEL_ID}/messages', f'/api/v9/channels/{THREAD_ID}/messages',
                f'/api/v9/channels/{DM_ID}/messages'):
        store = MESSAGES if CHANNEL_ID in path else MESSAGES[:2]
        limit = int(params.get('limit', 50))
        if 'around' in params:
            return httpx.Response(200, json=[m for m in store if m['id'] == params['around']])
        if 'after' in params:
            selected = [m for m in store if int(m['id']) > int(params['after'])][:limit]
        elif 'before' in params:
            selected = [m for m in store if int(m['id']) < int(params['before'])][-limit:]
        else:
            selected = store[-limit:]
        return httpx.Response(200, json=list(reversed(selected)))
    if '/reactions/' in path:
        return httpx.Response(200, json=[ALICE, BOB] if params.get('after') == '0' else [])
    if path.startswith('/api/v9/users/'):
        return httpx.Response(404, json={'message': 'Unknown User', 'code': 10013})
    return httpx.Response(404, json={'message': 'Not Found', 'code': 0, 'path': path})


def make_client() -> Client:
    return Client('en-US', token='t', transport=httpx.MockTransport(fake_discord))


def run_async(coro):
    return asyncio.run(coro)


# ---- request ---------------------------------------------------------------------------

def test_export_format_parse_and_extensions():
    assert ExportFormat.parse('html') is ExportFormat.HTML_DARK
    assert ExportFormat.parse('HtmlLight').extension == 'html'
    assert ExportFormat.parse('txt') is ExportFormat.PLAIN_TEXT
    assert ExportFormat.parse('JSON').display_name == 'JSON'
    with pytest.raises(ValueError):
        ExportFormat.parse('docx')


def test_snowflake_parsing():
    assert parse_snowflake('1559553563733000254') == 1559553563733000254
    assert parse_snowflake(None) is None
    sf = parse_snowflake('2019-09-18')
    assert snowflake_to_datetime(sf).astimezone().strftime('%Y-%m-%d') == '2019-09-18'
    sf2 = parse_snowflake('2019-09-17 23:34')
    assert sf2 < sf
    assert parse_datetime('17-SEP-2019 11:34 PM').hour == 23
    with pytest.raises(ValueError):
        parse_snowflake('not a date')


def test_partition_limit():
    assert PartitionLimit.parse('100').is_reached(100, 0)
    assert not PartitionLimit.parse('100').is_reached(99, 10 ** 9)
    assert PartitionLimit.parse('10mb').size == 10_000_000
    assert PartitionLimit.parse('1.5kb').size == 1500
    assert PartitionLimit.parse(None) is None
    with pytest.raises(ValueError):
        PartitionLimit.parse('lots')


def make_channel(name='general', parent=None, cid=CHANNEL_ID, kind=0, position=0):
    return ExportChannel(cid, kind, GUILD_ID, parent, name, position, None, None, False, 5)


def test_default_file_name_and_templates(tmp_path):
    guild = ExportGuild(GUILD_ID, 'My server', 'x')
    category = make_channel('Text: channels', None, CATEGORY_ID, 4, 1)
    channel = make_channel('my-channel', category)
    name = default_output_file_name(guild, channel, ExportFormat.HTML_DARK)
    assert name == f'My server - Text_ channels - my-channel [{CHANNEL_ID}].html'
    after = parse_snowflake('2019-09-17')
    before = parse_snowflake('2019-09-18')
    assert '(2019-09-17 to 2019-09-18)' in default_output_file_name(guild, channel, ExportFormat.JSON, after, before)
    assert '(after 2019-09-17)' in default_output_file_name(guild, channel, ExportFormat.JSON, after)
    assert format_path('%G/%T/%C [%c] %a %% %p %P', guild, channel, after) == \
        f'My server/Text_ channels/my-channel [{CHANNEL_ID}] 2019-09-17 % 0 1'
    # directory vs file vs template
    out_dir = str(tmp_path) + os.sep
    assert output_base_file_path(guild, channel, out_dir, ExportFormat.CSV).endswith('.csv')
    assert output_base_file_path(guild, channel, 'exports/chat.html', ExportFormat.HTML_DARK) == 'exports/chat.html'
    assert output_base_file_path(guild, channel, 'exports/%C.json', ExportFormat.JSON) == 'exports/my-channel.json'
    assert output_base_file_path(guild, channel, 'exports', ExportFormat.JSON).startswith('exports' + os.sep)
    assert partition_file_path('a/b.json', 0) == 'a/b.json'
    assert partition_file_path('a/b.json', 1) == os.path.join('a', 'b [part 2].json')
    assert escape_file_name('a/b:c?') == 'a_b_c_'


# ---- models --------------------------------------------------------------------------------

def test_models_from_api_json():
    alice = ExportUser.from_data(ALICE)
    bob = ExportUser.from_data(BOB)
    assert alice.full_name == 'alice' and alice.discriminator_formatted == '0000'
    assert bob.full_name == 'bob#1234' and bob.display_name == 'bob'
    assert alice.avatar_url.endswith('/avatars/1000000000000000001/aaaa.png?size=512')
    assert bob.avatar_url.endswith('/embed/avatars/4.png')     # 1234 % 5
    m = ExportMessage.from_data(MESSAGES[3])
    assert m.kind_name == 'Reply' and m.is_reply and m.is_reply_like
    assert m.referenced_message.content == 'hello **world**'
    assert m.reference.message_id == message_id(1) and m.reference.kind_name == 'Default'
    system = ExportMessage.from_data(MESSAGES[2])
    assert system.kind_name == 'GuildMemberJoin' and system.is_system_notification
    assert system.fallback_content() == 'Joined the server.'
    first = ExportMessage.from_data(MESSAGES[0])
    assert first.reactions[0].emoji.code == 'thumbsup' and first.reactions[0].count == 2
    assert first.attachments == [] and first.is_pinned
    second = ExportMessage.from_data(MESSAGES[1])
    assert second.attachments[0].is_image and second.attachments[0].is_spoiler
    assert second.attachments[0].size_text == '2 KB'
    assert file_size_text(1536) == '1.5 KB' and file_size_text(5) == '5 bytes'
    assert twemoji_url('❤️').endswith('/2764.svg')
    fifth = ExportMessage.from_data(MESSAGES[4])
    assert fifth.embeds[0].color_hex == '#5865F2' and fifth.embeds[0].fields[0].is_inline
    assert fifth.edited_timestamp is not None


# ---- filters ---------------------------------------------------------------------------------

def test_filters_parse_and_match():
    msgs = [ExportMessage.from_data(m) for m in MESSAGES]
    assert MessageFilter.parse(None)(msgs[0])
    assert MessageFilter.parse('from:alice')(msgs[0]) and not MessageFilter.parse('from:alice')(msgs[3])
    assert MessageFilter.parse('from:bob#1234')(msgs[3]) and MessageFilter.parse('from:' + BOB['id'])(msgs[3])
    assert MessageFilter.parse('from:Alice')(msgs[0])                       # display name, case-insensitive
    assert MessageFilter.parse('hello world')(msgs[0])
    assert not MessageFilter.parse('"hello world"')(msgs[0])                # not adjacent in the content
    assert MessageFilter.parse('"hello **world"')(msgs[0])                  #  needs a word char next to it, as in DCE
    assert not MessageFilter.parse('hell')(msgs[0])                         # whole words only
    assert MessageFilter.parse('has:image')(msgs[1]) and MessageFilter.parse('has:file')(msgs[1])
    assert MessageFilter.parse('has:link')(msgs[3]) and not MessageFilter.parse('has:link')(msgs[0])
    assert MessageFilter.parse('has:embed')(msgs[4]) and MessageFilter.parse('has:pin')(msgs[0])
    assert MessageFilter.parse('mentions:bob')(msgs[0]) and MessageFilter.parse('reaction:thumbsup')(msgs[0])
    assert MessageFilter.parse('reaction:👍')(msgs[0])
    assert MessageFilter.parse('~from:alice')(msgs[3]) and MessageFilter.parse('-from:alice')(msgs[3])
    assert MessageFilter.parse('from:alice | from:bob')(msgs[3])
    assert not MessageFilter.parse('from:alice & from:bob')(msgs[3])
    assert MessageFilter.parse('(from:alice | from:bob) has:link')(msgs[3])
    assert not MessageFilter.parse('-(from:alice | from:bob)')(msgs[3])
    assert MessageFilter.parse(r'from:ali\ce')(msgs[0])
    assert MessageFilter.parse("from:bob 'reply'")(msgs[3])
    with pytest.raises(FilterError):
        MessageFilter.parse('(from:alice')
    with pytest.raises(FilterError):
        MessageFilter.parse('has:nothing')


# ---- markdown ----------------------------------------------------------------------------------

class FakeMarkdownContext:
    def __init__(self):
        self.members = {}
        self.channels = {}
        self.roles = {}
        self.populated = []

    async def populate_member(self, user_id):
        self.populated.append(user_id)

    async def populate_channel(self, channel_id):
        pass

    def try_get_member(self, user_id):
        return self.members.get(user_id)

    def try_get_channel(self, channel_id):
        return self.channels.get(channel_id)

    def try_get_role(self, role_id):
        return self.roles.get(role_id)

    def format_date(self, instant, fmt='g'):
        return format_date(instant.astimezone(timezone.utc), fmt, 'en-US')

    async def resolve_asset_url(self, url):
        return url

    class request:
        format_markdown = True


def test_markdown_parse_tree():
    nodes = parse('**bold** *it* __u__ ~~s~~ ||sp|| `c` <@1> <#2> <@&3> @everyone <a:party:9> :heart: https://x.y/z <t:0:R>')
    kinds = [type(n).__name__ for n in nodes if not isinstance(n, TextNode)]
    assert kinds == ['FormattingNode', 'FormattingNode', 'FormattingNode', 'FormattingNode', 'FormattingNode',
                     'InlineCodeNode', 'MentionNode', 'MentionNode', 'MentionNode', 'MentionNode', 'EmojiNode',
                     'EmojiNode', 'LinkNode', 'TimestampNode']
    assert [n.kind for n in nodes if isinstance(n, FormattingNode)] == ['bold', 'italic', 'underline', 'strikethrough', 'spoiler']
    party = [n for n in nodes if isinstance(n, EmojiNode)][0]
    assert party.id == '9' and party.is_animated and party.is_custom
    heart = [n for n in nodes if isinstance(n, EmojiNode)][1]
    assert heart.name == '❤️' and not heart.is_custom
    nested = parse('***both***')[0]
    assert nested.kind == 'italic' and nested.children[0].kind == 'bold'
    code = parse('```py\nprint(1)\n```')[0]
    assert code.language == 'py' and code.code == 'print(1)'
    quote = parse('> quoted\nplain')
    assert quote[0].kind == 'quote' and isinstance(quote[1], TextNode) and quote[1].text == 'plain'
    assert parse('# Title\nbody')[0].level == 1
    assert len(parse('- a\n- b')[0].items) == 2
    assert [n.url for n in extract_links('see [x](https://a.b/c) and <https://d.e/f> or https://g.h/i.')] == \
        ['https://a.b/c', 'https://d.e/f', 'https://g.h/i']
    assert parse(':notanemoji_xyz:') == [TextNode(':notanemoji_xyz:')]
    assert isinstance(parse('\\*not bold\\*')[0], TextNode)
    assert [type(n).__name__ for n in parse_minimal('**x** <@1>')] == ['TextNode', 'MentionNode']


def test_markdown_plain_text_and_html():
    context = FakeMarkdownContext()
    from diskit.export.models import ExportMember, ExportRole
    context.members['1'] = ExportMember(ExportUser('1', False, None, 'alice', 'Alice', 'u'), 'Ally', None, ['77'])
    context.roles['77'] = ExportRole('77', 'Red', 1, 0xFF0000)
    context.channels['2'] = make_channel('voice', None, '2', 2)
    plain = run_async(format_plain_text(context, '**hi** <@1> <#2> <@&77> <@9> <:AGI:5> <t:1791900000:d>'))
    assert plain == '**hi** @Ally #voice [voice] @Red @Unknown :AGI: 10/13/2026'
    assert context.populated == ['1', '9']
    html = run_async(format_html(context, '**b** ||s|| `c` <@1> <@&77> <:AGI:5> https://a.b/c\nline2'))
    assert '<strong>b</strong>' in html
    assert 'chatlog__markdown-spoiler--hidden' in html
    assert '<code class="chatlog__markdown-pre chatlog__markdown-pre--inline">c</code>' in html
    assert '<span class="chatlog__markdown-mention" title="alice">@Ally</span>' in html
    assert 'color: rgb(255, 0, 0)' in html
    assert 'src="https://cdn.discordapp.com/emojis/5.png"' in html
    assert '<a href="https://a.b/c">https://a.b/c</a>' in html
    assert '\nline2' in html
    jumbo = run_async(format_html(context, '<:AGI:5> :heart:'))
    assert jumbo.count('chatlog__emoji--large') == 2
    assert 'chatlog__emoji--large' not in run_async(format_html(context, 'text <:AGI:5>'))
    assert run_async(format_html(context, '<b>&')) == '&lt;b&gt;&amp;'


def test_format_date_locales():
    when = datetime(2026, 10, 14, 3, 42, 5, tzinfo=timezone.utc)
    assert format_date(when, 'g', 'en-US') == '10/14/2026 3:42 AM'
    assert format_date(when, 'f', 'en-US') == 'Wednesday, October 14, 2026 3:42 AM'
    assert format_date(when, 't', 'en-US') == '3:42 AM'
    assert format_date(when, 'g', 'ja-JP') == '2026/10/14 03:42'
    assert format_date(when, 'f', 'ja') == 'Wednesday, 2026年10月14日 03:42'
    assert format_date(when, 'g', 'de-DE') == '14.10.2026 03:42'
    assert format_date(when, 'g', 'en-GB') == '14/10/2026 03:42'
    assert format_date(when, 'o', 'en-US') == '2026-10-14T03:42:05+00:00'
    assert format_date(when - timedelta(days=3), 'R', 'en-US').endswith('ago')


def test_asset_naming():
    url = 'https://cdn.discordapp.com/attachments/1/2/SPOILER_cat.png?ex=1&is=2&hm=3&width=4'
    assert normalize_asset_url(url) == 'https://cdn.discordapp.com/attachments/1/2/SPOILER_cat.png?width=4'
    name = asset_file_name(url)
    assert name.startswith('SPOILER_cat-') and name.endswith('.png') and len(name) == len('SPOILER_cat-') + 16 + 4
    assert asset_file_name(url) == asset_file_name(url.replace('ex=1', 'ex=9'))  # signature ignored
    assert asset_file_name('https://x.y/') != ''


# ---- fetching ----------------------------------------------------------------------------------

def test_fetching_guilds_channels_threads_and_messages():
    client = make_client()

    async def go():
        guilds = await get_user_guilds(client)
        assert [g.name for g in guilds] == ['Direct Messages', 'Test Guild']
        channels = await get_guild_channels(client, GUILD_ID)
        general = next(c for c in channels if c.name == 'general')
        assert general.parent.name == 'Text channels' and general.hierarchical_name == 'Text channels / general'
        assert general.parent.position == 1 and [c.position for c in channels] == [0, 1, 2, 3]
        dms = await get_guild_channels(client, DIRECT_MESSAGES_GUILD_ID)
        assert dms[0].name == 'Alice, bob' and dms[0].is_direct and dms[0].kind_name == 'DirectTextChat'
        resolved = await resolve_channels(client, [CATEGORY_ID, DM_ID])
        assert [c.name for c in resolved] == ['general', 'Voice', 'Alice, bob']
        threads = await fetch_threads(client, channels, include_archived=True)
        assert [t.name for t in threads] == ['a thread'] and threads[0].parent.id == CHANNEL_ID
        assert threads[0].hierarchical_name == 'Text channels / general / a thread'
        forward = [m.id async for m in iter_messages(client, CHANNEL_ID)]
        assert forward == [message_id(i) for i in range(1, 8)]
        backward = [m.id async for m in iter_messages(client, CHANNEL_ID, reverse=True)]
        assert backward == list(reversed(forward))
        after = [m.id async for m in iter_messages(client, CHANNEL_ID, after=int(message_id(5)))]
        assert after == [message_id(6), message_id(7)]
        before = [m.id async for m in iter_messages(client, CHANNEL_ID, before=int(message_id(3)))]
        assert before == [message_id(1), message_id(2)]
        window = [m.id async for m in iter_messages(client, CHANNEL_ID, after=int(message_id(2)), before=int(message_id(5)))]
        assert window == [message_id(3), message_id(4)]
        progress = []
        _ = [m async for m in iter_messages(client, CHANNEL_ID, progress=progress.append)]
        assert progress[0] == 0.0 and progress[-1] == 1.0
        await client.close()

    run_async(go())


# ---- end-to-end exports --------------------------------------------------------------------------

def export_general(tmp_path, **kwargs):
    client = make_client()

    async def go():
        channels = await resolve_channels(client, [CHANNEL_ID])
        try:
            return await export_channels(client, channels, output=str(tmp_path) + os.sep, **kwargs)
        finally:
            await client.close()

    return run_async(go())


def test_json_export_matches_dce_schema(tmp_path):
    outcome = export_general(tmp_path, format='Json')
    assert not outcome.errors and len(outcome.exported) == 1
    files = os.listdir(tmp_path)
    assert files == [f'Test Guild - Text channels - general [{CHANNEL_ID}].json']
    with open(tmp_path / files[0], encoding='utf-8') as f:
        doc = json.load(f)
    assert doc['guild'] == {'id': GUILD_ID, 'name': 'Test Guild',
                            'iconUrl': f'https://cdn.discordapp.com/icons/{GUILD_ID}/iconhash.png?size=512'}
    assert doc['channel'] == {'id': CHANNEL_ID, 'type': 'GuildTextChat', 'categoryId': CATEGORY_ID,
                              'category': 'Text channels', 'name': 'general', 'topic': 'the topic'}
    assert doc['dateRange'] == {'after': None, 'before': None}
    assert doc['messageCount'] == 7 and len(doc['messages']) == 7
    first = doc['messages'][0]
    assert first['id'] == message_id(1) and first['type'] == 'Default' and first['isPinned'] is True
    assert first['content'] == 'hello **world** @bob :heart: :AGI: #Voice [voice]'   # :heart: stays as typed, like DCE
    assert first['author'] == {'id': ALICE['id'], 'name': 'alice', 'discriminator': '0000', 'nickname': 'Ally',
                               'color': '#FF0000', 'isBot': False,
                               'roles': [{'id': 'r1', 'name': 'Red', 'color': '#FF0000', 'position': 2}],
                               'avatarUrl': f'https://cdn.discordapp.com/avatars/{ALICE["id"]}/aaaa.png?size=512'}
    assert first['reactions'][0]['emoji']['code'] == 'thumbsup' and first['reactions'][0]['count'] == 2
    assert [u['name'] for u in first['reactions'][0]['users']] == ['alice', 'bob']
    assert first['mentions'][0]['nickname'] == 'bob' and first['inlineEmojis'][0]['code'] == 'heart'
    assert first['inlineEmojis'][1] == {'id': '555', 'name': 'AGI', 'code': 'AGI', 'isAnimated': False,
                                        'imageUrl': 'https://cdn.discordapp.com/emojis/555.png'}
    system = doc['messages'][2]
    assert system['type'] == 'GuildMemberJoin' and system['content'] == 'Joined the server.'
    reply = doc['messages'][3]
    assert reply['type'] == 'Reply' and reply['reference']['messageId'] == message_id(1)
    embed = doc['messages'][4]['embeds'][0]
    assert embed['title'] == 'Title' and embed['description'] == 'Desc @Ally' and embed['color'] == '#5865F2'
    assert embed['fields'] == [{'name': 'f', 'value': 'v', 'isInline': True}] and embed['footer'] == {'text': 'foot'}
    assert embed['thumbnail'] == {'url': 'https://example.com/t.png', 'canonicalUrl': 'https://example.com/t.png', 'width': 1, 'height': 1}
    assert doc['messages'][4]['timestampEdited'] is not None
    attachment = doc['messages'][1]['attachments'][0]
    assert attachment['fileName'] == 'SPOILER_cat.png' and attachment['fileSizeBytes'] == 2048


def test_csv_txt_and_html_exports(tmp_path):
    export_general(tmp_path / 'csv', format='Csv', after=message_id(1), utc=True)
    (csv_file,) = os.listdir(tmp_path / 'csv')
    assert '(after 2026-10-' in csv_file and csv_file.endswith('.csv')
    with open(tmp_path / 'csv' / csv_file, encoding='utf-8') as f:
        lines = f.read().splitlines()
    assert lines[0] == 'AuthorID,Author,Date,Content,Attachments,Reactions'
    assert len(lines) == 7 and lines[1].startswith(f'"{ALICE["id"]}","alice","2026-10-14T03:02:00+00:00","",')
    assert '"https://cdn.discordapp.com/attachments/1/2/SPOILER_cat.png?ex=1&is=2&hm=3"' in lines[1]
    assert lines[2].startswith(f'"{BOB["id"]}","bob#1234"') and '"Joined the server."' in lines[2]

    export_general(tmp_path / 'txt', format='PlainText', utc=True)
    (txt_file,) = os.listdir(tmp_path / 'txt')
    with open(tmp_path / 'txt' / txt_file, encoding='utf-8') as f:
        text = f.read()
    assert text.startswith('=' * 62 + '\nGuild: Test Guild\nChannel: Text channels / general\nTopic: the topic\n')
    assert '[10/14/2026 3:01 AM] alice (pinned)\nhello **world** @bob :heart: :AGI: #Voice [voice]\n\n{Reactions}\n👍 (2)\n' in text
    assert '{Attachments}\nhttps://cdn.discordapp.com/attachments/1/2/SPOILER_cat.png?ex=1&is=2&hm=3\n' in text
    assert '{Embed}\nhttps://example.com\nTitle\nDesc @Ally\nf\nv\nhttps://example.com/t.png\nfoot\n' in text
    assert text.endswith('=' * 62 + '\nExported 7 message(s)\n' + '=' * 62 + '\n')

    export_general(tmp_path / 'html', format='HtmlDark', utc=True)
    (html_file,) = os.listdir(tmp_path / 'html')
    with open(tmp_path / 'html' / html_file, encoding='utf-8') as f:
        html = f.read()
    assert html.startswith('<!DOCTYPE html>') and html.rstrip().endswith('</html>')
    assert '<title>Test Guild - general</title>' in html and 'background-color: #36393e' in html
    assert html.count('<div class="chatlog__message-group">') >= 4      # alice x2 (gap), bob join, bob reply...
    assert f'id="chatlog__message-container-{message_id(1)}"' in html
    assert 'chatlog__message-container--pinned' in html
    assert '<strong>world</strong>' in html and '@bob</span>' in html
    assert 'chatlog__attachment--hidden' in html and 'SPOILER' in html
    assert 'chatlog__reply' in html and 'chatlog__author-tag">BOT' in html
    assert 'chatlog__embed-color-pill" style="background-color: rgba(88, 101, 242, 255)"' in html
    assert '(edited)' in html and 'chatlog__reaction-count">2' in html
    assert 'Exported 7 message(s)' in html and 'Timezone: UTC+0' in html
    assert 'Wednesday, October 14, 2026 3:21 AM' in html     # <t:...:F>

    export_general(tmp_path / 'light', format='HtmlLight')
    (light_file,) = os.listdir(tmp_path / 'light')
    with open(tmp_path / 'light' / light_file, encoding='utf-8') as f:
        assert 'background-color: #ffffff' in f.read()


def test_partition_filter_reverse_and_threads(tmp_path):
    outcome = export_general(tmp_path / 'parts', format='Json', partition='3')
    names = sorted(os.listdir(tmp_path / 'parts'))
    assert len(names) == 3 and any(n.endswith('[part 2].json') for n in names) and any(n.endswith('[part 3].json') for n in names)
    counts = []
    for name in names:
        with open(tmp_path / 'parts' / name, encoding='utf-8') as f:
            counts.append(json.load(f)['messageCount'])
    assert sorted(counts) == [1, 3, 3]

    outcome = export_general(tmp_path / 'filtered', format='Json', message_filter='from:alice has:pin | has:embed')
    (name,) = os.listdir(tmp_path / 'filtered')
    with open(tmp_path / 'filtered' / name, encoding='utf-8') as f:
        doc = json.load(f)
    assert [m['id'] for m in doc['messages']] == [message_id(1), message_id(5)]

    export_general(tmp_path / 'reverse', format='Json', reverse=True)
    (name,) = os.listdir(tmp_path / 'reverse')
    with open(tmp_path / 'reverse' / name, encoding='utf-8') as f:
        assert [m['id'] for m in json.load(f)['messages']][0] == message_id(7)

    outcome = export_general(tmp_path / 'threads', format='Json', include_threads='all')
    names = sorted(os.listdir(tmp_path / 'threads'))
    assert len(names) == 2 and any('a thread' in n for n in names)
    assert len(outcome.exported) == 2

    export_general(tmp_path / 'tmpl' / '%G' / '%T' / '%C.json', format='Json')
    assert os.path.exists(tmp_path / 'tmpl' / 'Test Guild' / 'Text channels' / 'general.json')


def test_empty_channel_warning_and_output_validation(tmp_path):
    client = make_client()

    async def go():
        channels = await get_guild_channels(client, GUILD_ID)
        empty = [c for c in channels if c.name == 'empty']
        outcome = await export_channels(client, empty, output=str(tmp_path) + os.sep, format='Json')
        assert outcome.warnings and not outcome.errors
        (name,) = os.listdir(tmp_path)
        with open(tmp_path / name, encoding='utf-8') as f:
            assert json.load(f)['messageCount'] == 0        # an empty file is still a valid export
        with pytest.raises(ValueError):
            await export_channels(client, channels[:2], output=str(tmp_path / 'one.json'), format='Json')
        with pytest.raises(ValueError):
            await export_channels(client, channels[:1], output=str(tmp_path), reuse_media=True)
        await client.close()

    run_async(go())


def test_media_download_rewrites_urls(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host in ('cdn.discordapp.com', 'media.discordapp.net', 'cdn.jsdelivr.net', 'cdnjs.cloudflare.com'):
            return httpx.Response(200, content=b'binary')
        return fake_discord(request)

    client = Client('en-US', token='t', transport=httpx.MockTransport(handler))

    async def go():
        channels = await resolve_channels(client, [CHANNEL_ID])
        await export_channels(client, channels, output=str(tmp_path) + os.sep, format='Json', media=True, reuse_media=True)
        await client.close()

    run_async(go())
    (json_file,) = [n for n in os.listdir(tmp_path) if n.endswith('.json')]
    assets_dir = tmp_path / (json_file + '_Files')
    assert assets_dir.is_dir() and any(n.startswith('SPOILER_cat-') for n in os.listdir(assets_dir))
    with open(tmp_path / json_file, encoding='utf-8') as f:
        doc = json.load(f)
    assert doc['messages'][1]['attachments'][0]['url'].startswith(json_file + '_Files' + os.sep)
    assert doc['guild']['iconUrl'].startswith(json_file + '_Files')


# ---- CLI --------------------------------------------------------------------------------------------

def test_cli_parses_dce_style_arguments():
    p = build_parser()
    a = p.parse_args(['export', '-t', 'tok', '-c', '1', '2', '-c', '3,4', '-f', 'Json', '-o', 'out/',
                      '--include-threads', 'all', '--media', '--markdown', 'false', '--after', '2024-01-01',
                      '-p', '10mb', '--filter', 'from:alice', '--parallel', '3', '--reverse', '--utc'])
    assert a.command == 'export' and a.token == 'tok' and a.channel == [['1', '2'], ['3,4']]
    assert a.format is ExportFormat.JSON and a.output == 'out/' and a.include_threads == 'all'
    assert a.media is True and a.markdown is False and a.after == '2024-01-01' and a.partition == '10mb'
    assert a.filter == 'from:alice' and a.parallel == 3 and a.reverse is True and a.utc is True
    assert p.parse_args(['export', '-c', '1']).include_threads == 'none'
    assert p.parse_args(['export', '-c', '1', '--include-threads']).include_threads == 'active'
    b = p.parse_args(['exportall', '--include-dm', 'false', '--include-vc', 'false'])
    assert b.include_dm is False and b.include_guilds is True and b.include_vc is False
    c = p.parse_args(['channels', '-g', '9', '--include-vc', 'false', '--include-threads'])
    assert c.guild == '9' and c.include_vc is False and c.include_threads == 'active'
    assert p.parse_args(['exportguild', '-g', '9']).format is ExportFormat.HTML_DARK
    assert p.parse_args(['guide']).command == 'guide'
    assert p.parse_args(['--token', 'g', 'dm']).global_token == 'g'
    with pytest.raises(SystemExit):
        p.parse_args(['export'])


def test_cli_listing_commands(capsys, tmp_path):
    client = make_client()

    async def go():
        for argv in (['guilds'], ['channels', '-g', GUILD_ID, '--include-threads', 'all'], ['dm'], ['guide']):
            assert await run(build_parser().parse_args(argv), client) == 0
        code = await run(build_parser().parse_args(
            ['export', '-c', CHANNEL_ID, '-f', 'Json', '-o', str(tmp_path) + os.sep]), client)
        assert code == 0
        await client.close()

    run_async(go())
    out = capsys.readouterr().out
    assert f'0{" " * (len(GUILD_ID) - 1)} | Direct Messages\n{GUILD_ID} | Test Guild\n' in out
    assert f'{CHANNEL_ID} | Text channels / general\n' in out
    assert f' * {THREAD_ID} | Thread / a thread | Active\n' in out
    assert f'{VOICE_ID} | Text channels / Voice\n' in out
    assert f'{DM_ID} | Alice, bob\n' in out
    assert 'To get the token for your personal account' in out
    assert 'Exporting 1 channel(s)...' in out and 'Successfully exported 1 channel(s).' in out
    assert any(n.endswith('.json') for n in os.listdir(tmp_path))
