import asyncio

from diskit import Client

###########################################

# トークンは環境変数 DISCORD_TOKEN から読み込まれます。
#   PowerShell: $env:DISCORD_TOKEN = '...'
#   bash:       export DISCORD_TOKEN='...'
# 取得方法は README の「使い方」を参照してください。
# 直接渡す場合: Client('ja', token='...')

client = Client('ja', timezone='Asia/Tokyo')


async def main():
    # 非同期クライアントのメソッドはコルーチンなので、
    # `await` を付けて呼び出す必要があります。

    # トークンがまだ有効か確認する
    if not await client.is_logged_in():
        raise SystemExit('トークンが無効です。ブラウザから取り直してください。')

    me = await client.get_me()
    print(f'ログイン中: {me.display_name} (@{me.username}, id={me.id})')

    ###########################################

    # 参加しているサーバー一覧
    guilds = await client.get_guilds()
    for guild in guilds:
        print(guild.id, guild.name, guild.member_count)

    # サーバーのチャンネル一覧
    channels = await guilds[0].get_channels()
    for channel in channels:
        print(channel.id, channel.display_name, channel.type)

    ###########################################

    # チャンネルのメッセージ履歴（新しい順）
    CHANNEL_ID = '0000000000'
    messages = await client.get_messages(CHANNEL_ID, 50)
    for message in messages:
        print(message.author, message.content, message.timestamp)
    # さらに古いメッセージを取得
    older = await messages.next()

    ###########################################

    # メッセージを送る
    sent = await client.send_message(CHANNEL_ID, 'hello')
    # 返信する
    await sent.reply('reply')
    # リアクションを付ける（Unicode または 'name:id'）
    await sent.add_reaction('👍')
    # 編集・削除
    await sent.edit('edited')
    await sent.delete()

    # ファイル付きで送る（最大 10 個）
    await client.send_message(CHANNEL_ID, '画像です', files=['./image.png'])

    ###########################################

    # DM を送る（チャンネルが無ければ自動で開かれます）
    USER_ID = '0000000000'
    await client.send_dm(USER_ID, 'hi')

    # 開いている DM 一覧
    for dm in await client.get_dm_channels():
        print(dm.id, dm.display_name)

    ###########################################

    # ユーザーのプロフィール
    profile = await client.get_user_profile(USER_ID)
    print(profile.user.display_name, profile.bio, profile.mutual_guilds)

    # フレンド一覧
    for friend in await client.get_friends():
        print(friend.user.display_name if friend.user else friend.id)

    ###########################################

    # サーバー内メッセージ検索
    results = await client.search_messages(guild_id=guilds[0].id, content='python')
    print(f'{results.total} 件')
    for message in results:
        print(message.url, message.content)

    ###########################################

    # ステータスを変える
    await client.set_status('idle')
    await client.set_custom_status('diskit で自動化中')

    await client.close()


asyncio.run(main())
