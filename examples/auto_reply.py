import asyncio

from diskit import Client

# トークンは環境変数 DISCORD_TOKEN から読み込まれます。
client = Client('ja', timezone='Asia/Tokyo')

REPLY_MESSAGE = 'ただいま離席中です。あとで返信します。'


async def main():
    # Gateway（WebSocket）に接続すると、Web 版と同じように
    # 新着メッセージがリアルタイムで流れてきます。
    session = await client.connect_gateway()
    me = session.ready.user
    print(f'{me.display_name} として待機中 ...')

    async for event in session:
        message = event.message
        if event.name != 'MESSAGE_CREATE' or message is None:
            continue
        # DM 以外は無視する
        if not message.is_dm:
            continue
        # 自分が送ったメッセージには反応しない
        if message.author is None or message.author.id == me.id:
            continue

        print(f'{message.author.display_name}: {message.content}')
        # 「入力中…」を出してから返すと自然に見えます
        await client.trigger_typing(message.channel_id)
        await asyncio.sleep(2)
        await message.reply(REPLY_MESSAGE)


asyncio.run(main())
