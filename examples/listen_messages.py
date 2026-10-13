import asyncio

from diskit import Client

# トークンは環境変数 DISCORD_TOKEN から読み込まれます。
client = Client('ja', timezone='Asia/Tokyo')

# 監視したいチャンネル ID（空なら全部）
WATCH_CHANNEL_IDS: set[str] = set()


async def main():
    # ステータスを「オフライン表示」にしたまま接続することもできます
    session = await client.connect_gateway(presence={'status': 'invisible'})
    ready = session.ready
    print(f'{ready.user.display_name}: サーバー {len(ready.guilds)} / DM {len(ready.private_channels)}')

    async for event in session:
        if event.name == 'MESSAGE_CREATE' and event.message:
            m = event.message
            if WATCH_CHANNEL_IDS and m.channel_id not in WATCH_CHANNEL_IDS:
                continue
            channel = ready.get_channel(m.channel_id)
            where = channel.display_name if channel else m.channel_id
            author = m.author.display_name if m.author else '?'
            print(f'[{where}] {author}: {m.content}')
            for attachment in m.attachments:
                print(f'    添付: {attachment.filename} ({attachment.size} bytes)')

        elif event.name == 'MESSAGE_REACTION_ADD' and event.reaction:
            r = event.reaction
            print(f'[reaction] {r.user_id} -> {r.message_id}: {r.emoji_string}')

        elif event.name == 'TYPING_START' and event.typing:
            print(f'[typing] {event.typing.user_id} in {event.typing.channel_id}')

        elif event.name == 'RELATIONSHIP_ADD' and event.relationship:
            r = event.relationship
            if r.is_incoming_request:
                print(f'[friend request] from {r.user.display_name if r.user else r.id}')


asyncio.run(main())
