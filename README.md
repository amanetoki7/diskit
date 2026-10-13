<h1 align="center">diskit</h1>

<p align="center">
  <b>Bot トークン不要</b>で、自分の <b>Discord アカウント</b>として動く Python ライブラリ。<br>
  <a href="https://github.com/amanetoki7/twikit">twikit</a>（Twitter / X 用）の設計をそのまま Discord に持ち込んだ兄弟プロジェクトです。
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="MIT License">
  <img src="https://img.shields.io/github/stars/amanetoki7/diskit?style=flat&color=yellow" alt="Stars">
</p>

<p align="center">
  [日本語] · [<a href="README-en.md">English</a>]
</p>

> [!WARNING]
> このライブラリは Discord の Web 版が内部で使っている API を、**あなたのユーザーアカウントとして**呼び出します。Discord の利用規約はユーザーアカウントの自動操作（selfbot）を禁止しており、見つかればアカウントが停止されることがあります。自己責任で、[アカウントを守るために](ToProtectYourAccount.md) を読んでから使ってください。Bot を作りたいだけなら、公式の Bot API（discord.py など）を使ってください。

---

## インストール

このリポジトリは PyPI には公開していません。git から直接インストールしてください。

```bash
pip install git+https://github.com/amanetoki7/diskit.git
```

clone して開発する場合:

```bash
git clone https://github.com/amanetoki7/diskit.git
cd diskit
pip install -e .
```

**Python 3.10 以上**が必要です。依存は `httpx` と `websockets` だけです。

## 使い方

### 1. トークンを取り出す

パスワードではなく、**ブラウザでログインしたセッションのトークン**を使います（理由は後述）。

1. ブラウザで [discord.com/app](https://discord.com/app) にログインする
2. 開発者ツール（F12）を開き、**Network**（ネットワーク）タブを選ぶ
3. 何かチャンネルを開くか、フィルタに `api/v9` と入れる
4. `discord.com/api/v9/...` へのリクエストをどれか選び、**Request Headers** の `authorization` の値をコピーする

これがトークンです（70 文字ほどの文字列）。パスワードと同じ扱いで、コードに直書きせず環境変数に入れてください。

### 2. 環境変数 `DISCORD_TOKEN` にセットする

`Client` はトークンが渡されないと環境変数 `DISCORD_TOKEN` を読みます。

```powershell
# PowerShell
$env:DISCORD_TOKEN = 'ここにトークン'
```

```bash
# bash / zsh
export DISCORD_TOKEN='ここにトークン'
```

直接渡すこともできます: `Client('ja', token='...')`

### 3. 使う

```python
import asyncio
from diskit import Client

client = Client('ja', timezone='Asia/Tokyo')   # DISCORD_TOKEN を読む

async def main():
    if not await client.is_logged_in():
        raise SystemExit('トークンが無効です。ブラウザから取り直してください。')

    me = await client.get_me()
    print(me.display_name, me.id)

    # チャンネルの履歴（新しい順、next() で過去へ）
    messages = await client.get_messages('チャンネルID', 50)
    for message in messages:
        print(message.author, message.content)

    # 送信・返信・リアクション
    sent = await client.send_message('チャンネルID', 'hello', files=['photo.png'])
    await sent.reply('返信')
    await sent.add_reaction('👍')

    # DM（チャンネルが無ければ自動で開く）
    await client.send_dm('ユーザーID', 'hi')

    await client.close()

asyncio.run(main())
```

**リアルタイムに受信する（Gateway）。** Web 版と同じ WebSocket に接続すると、新着メッセージ・リアクション・入力中・フレンド申請などが流れてきます。

```python
session = await client.connect_gateway()
print(session.ready.user, len(session.ready.guilds), 'servers')

async for event in session:
    if event.name == 'MESSAGE_CREATE' and event.message:
        m = event.message
        if m.is_dm and m.author.id != session.ready.user.id:
            await m.reply('いま手が離せません')
```

**その他、よく使う呼び出し。**

```python
await client.get_guilds()                                  # 参加サーバー一覧
await client.get_guild_channels(guild_id)                  # チャンネル一覧
await client.search_messages(guild_id=guild_id, content='python')   # 検索
await client.get_user_profile(user_id)                     # プロフィール（bio、相互サーバー）
await client.get_friends()                                 # フレンド一覧
await client.set_custom_status('作業中', '🔥')              # カスタムステータス（None で解除）
await client.set_custom_status('作業中', ':heart:')         # 絵文字は :shortcode: / Unicode / name:id のどれでも
await client.get_status_settings()                         # いまのステータス設定を読む
await client.accept_invite('https://discord.gg/xxxx')      # 招待で参加
```

さらに詳しい例は [examples](examples) にあります。

### コマンドライン（`diskit` コマンド）

`pip install` すると `diskit` コマンドが入ります（`python -m diskit` でも同じ）。トークンは環境変数 `DISCORD_TOKEN` から読みます。

```bash
diskit set status -m "ねむたいなぁ"                 # カスタムステータスを設定
diskit set status -m "ねむたいなぁ" -e ":heart:"    # 絵文字付き（:shortcode: / Unicode / name:id）
diskit set status -m "会議中" -x 1h                 # 1 時間で消す（30m / 4h / 24h / today / never）
diskit set state online                             # オンライン状態: online / idle / dnd / invisible
diskit set state as-offline                         # offline / as-offline は invisible の別名
diskit set state dnd -x 8h                          # 8 時間後に online に戻す（15m / 1h / 8h / 24h / 3d / never）
diskit rm  status                                   # カスタムステータスを消す
diskit get status                                   # メッセージ・絵文字・期限を JSON で
diskit get state                                    # オンライン状態と戻る時刻を JSON で
diskit get sessions                                 # 接続中の各セッションが流している状態と、他人に見える集計結果
```

`get status` の出力例:

```json
{
  "message": "ねむたいなぁ",
  "emoji": "❤️",
  "emoji_shortcode": ":heart:",
  "expires_at": "2026-10-14T18:20:28+00:00",
  "created_at": "2026-10-13T18:20:28+00:00"
}
```

`set` と `rm` は Web 版と同じく protobuf の設定を保存します。ただし他人に見えるのはプレゼンスなので、公式クライアントを再読み込みするか、`--hold` を付けて `diskit` 自身を接続したままにしてください（Ctrl+C で終了）。

## 主な機能

- **Bot トークン不要** — Web 版と同じ API・同じヘッダーで、ユーザーアカウントとして動きます。
- **無料・オープンソース**（MIT）。
- **twikit と同じ書き味** — 非同期の `Client`、`Result` によるページネーション、モデルオブジェクト（`Message` / `User` / `Channel` / `Guild` ...）からの操作。
- **メッセージ** — 履歴、送信（添付 10 個まで）、返信、編集、削除、リアクション、ピン、既読、検索、メンション、投票（作成・投票・集計）、スレッド。
- **DM** — 一覧、作成、グループ DM の作成・メンバー操作・離脱。
- **ユーザー・フレンド** — プロフィール、フレンド申請・承認・解除、ブロック、ニックネーム。
- **サーバー** — 一覧、チャンネル・ロール・絵文字・ステッカー、メンバー検索、参加・退出、招待の作成・取得、ニックネーム変更、（権限があれば）キック・BAN・ロール付与・タイムアウト。
- **自分のアカウント** — プロフィール編集（名前・アバター・バナー・bio）、ステータス、カスタムステータス、2 段階認証の確認。
- **絵文字の指定** — リアクションやカスタムステータスの絵文字は、Unicode（`'👍'`）、Discord のショートコード（`':thumbsup:'`）、サーバー絵文字（`'name:id'` / `'<:name:id>'`）のどれでも渡せます。ショートコードは Web 版が同梱しているテーブル（[emoji_data.py](diskit/emoji_data.py)、HAR から [tools/extract_emoji_data.py](tools/extract_emoji_data.py) で生成）で解決するので、Discord と同じ名前が使えます。
- **Gateway** — READY（全サーバー・DM・フレンドを一括取得）、イベントの非同期イテレータ、`wait_for()`、自動 RESUME、プレゼンス変更、メンバー一覧の取得（`get_guild_members`）、ボイスチャンネルへの在席。
- **エラー** — Discord のエラーコードを型に対応付け（`UnknownMessage`、`MissingPermissions`、`CannotSendToUser`、`CaptchaRequired`、`MFARequired`、`InvalidToken` ...）。429 は自動で待って再送。

## 実装の根拠

Web 版 Discord の通信を記録した HAR（2026-10-13）をもとに、ヘッダーと Gateway のプロトコルを合わせています。

- **REST** — `https://discord.com/api/v9`。`authorization` は生のトークン（`Bearer` なし）。`x-super-properties`（ブラウザ情報の base64）、`x-discord-locale`、`x-discord-timezone`、`x-debug-options`、`sec-ch-ua` 系、`referer: https://discord.com/channels/@me` を Web 版と同じ値で送ります。`User-Agent` と `x-super-properties` の中身は同じ値から生成するので食い違いません。
- **Gateway** — `wss://gateway.discord.gg/?encoding=json&v=9&compress=zlib-stream`。HELLO → IDENTIFY（`capabilities: 1767421`、`properties` は上と同じ）→ READY、ハートビートは 41.25 秒ごと。受信は 1 本の zlib ストリームで、`00 00 ff ff` で区切って伸長します。
- **ビルド番号** — `diskit/constants.py` の `CLIENT_BUILD_NUMBER`（記録時点で 634304）。古くても拒否はされませんが、気になるときは `Client(build_number=...)` で上書きできます。
- **ステータス・カスタムステータス（protobuf）** — Web 版は設定を JSON ではなく protobuf で保存しています（`PATCH /users/@me/settings-proto/1`、本文は base64 の `PreloadedUserSettings`）。カスタムステータス・絵文字・オンライン状態・状態のタイマーを変えた HAR（2026-10-14、計 18 回の PATCH）から、送っているのはフィールド 11（status / custom_status / show_current_game / 状態の期限 / 状態変更時刻）だけで、解除はそのフィールドを省いて送ることだと分かりました。絵文字は `CustomStatus` に Unicode 文字列（`❤️`）またはサーバー絵文字の id と名前で入ります。[settings_proto.py](diskit/settings_proto.py) に依存なしの最小エンコーダを置き、テストで記録したバイト列と完全一致することを確認しています。`set_custom_status()` は保存と同時に Gateway の op 3 も送るので、Web 版と同じ 2 リクエストになります。実機で設定・読み戻し・解除まで確認済みです。旧 JSON の `/users/@me/settings` は `custom_status` が `null` のまま更新されないので、読むときも `get_status_settings()` を使ってください。
  なお**他人に見えるのは保存値ではなくプレゼンス**です。接続中のセッションが op 3 でカスタムステータスを流している間だけ表示されます。`set_custom_status()` は diskit の Gateway セッションが開いていればその場で流しますが、スクリプトが終われば消えます。公式クライアントは次回接続時（アプリの再起動・タブの再読み込み）に保存値を流し始めます。他端末での変更をその場では流し直さないことを実測で確認しています。

Web 版が HAR 上でほとんど REST を呼ばず、データの大半を Gateway の READY で受け取っているのが分かったので、`connect_gateway()` を使うとサーバー・チャンネル・DM・フレンドが 1 往復で手に入ります。

## 制限事項・既知の注意点

- **パスワードログインは勧めません。** `client.login(email, password)` は実装してありますが、ブラウザ以外からだとほぼ hCaptcha（`CaptchaRequired`）を要求されます。ライブラリは captcha を解けません。トークンを使ってください。
- **招待で参加・フレンド申請**も、信用の低いセッションでは captcha を要求されることがあります。
- **メンバー一覧**の REST エンドポイントはユーザーアカウントには閉じられています。`session.get_guild_members(guild_id, query)`（Gateway）を使ってください。
- **埋め込み（embed）の送信**はユーザーアカウントではほぼ拒否されます（リンクのプレビューはサーバー側で生成されます）。
- **音声**（通話・ボイスチャットの送受信）は対応していません。`update_voice_state()` でチャンネルに「いる」状態にできるだけです。
- **検索**はサーバーごとにインデックスが温まるまで 202 を返すことがあり、その間は自動で待って再試行します。
- 添付ファイルの URL は署名付きで 1 日ほどで失効します。`Attachment.save()` で早めに落としてください。

## ドキュメント

- API リファレンス: 各メソッドの docstring（numpy スタイル）。`help(diskit.Client)` で読めます。
- アカウントを守るために: [ToProtectYourAccount.md](ToProtectYourAccount.md)
- Discord の非公開 API の資料（英語）: [discord-userdoccers](https://github.com/discord-userdoccers/discord-userdoccers)

## テスト

ネットワークに触らない単体テストです（ヘッダー、エラー対応付け、モデルの解析、zlib ストリームの伸長、ページネーション）。

```bash
pip install pytest
python -m pytest tests
```

## コントリビュート

不具合を見つけたとき、修正があるときは、[Issues](https://github.com/amanetoki7/diskit/issues) に Issue や Pull Request をお願いします。

役に立ったら、すたー を付けてもらえると励みになります。

## クレジット

- **[d60/twikit](https://github.com/d60/twikit)**（[@d60](https://github.com/d60)）— `Client` / `Result` / モデルの設計はここから来ています。
- **[discord-userdoccers](https://github.com/discord-userdoccers/discord-userdoccers)** — ユーザーアカウント向け API の非公式ドキュメント。
- すきくん **[八雲ゆかり](https://x.com/yukari_557fd8) さま** ([@yukari-557fd8](https://github.com/yukari-557fd8)) - twikit のときからずっと。

## 免責事項

このリポジトリは独立した非公式プロジェクトであり、**Discord Inc. とは一切の提携・承認・スポンサー関係はありません。**「Discord」は Discord Inc. の商標です。利用にあたっては、適用される規約および法令を守ってください。
