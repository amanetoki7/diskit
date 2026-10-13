import asyncio
import os

from diskit import Client

# トークンは環境変数 DISCORD_TOKEN から読み込まれます。
client = Client('ja', timezone='Asia/Tokyo')

CHANNEL_ID = '0000000000'   # 画像を集めたいチャンネル（DM でも可）
OUTPUT_DIR = './downloads'
MAX_MESSAGES = 500


async def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    seen = 0
    page = await client.get_messages(CHANNEL_ID, 100)
    while page and seen < MAX_MESSAGES:
        for message in page:
            seen += 1
            for attachment in message.attachments:
                if not attachment.is_image:
                    continue
                # 添付 URL は署名付きで 1 日ほどで失効するので、取得したらすぐ落とします
                path = await attachment.save(OUTPUT_DIR)
                print('saved', path)
        # 1 ページ 100 件で、next() で過去へ遡ります
        page = await page.next()
        await asyncio.sleep(1)   # 連続リクエストは控えめに

    await client.close()


asyncio.run(main())
