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

### チャットのエクスポート（DiscordChatExporter 互換）

[DiscordChatExporter](https://github.com/Tyrrrz/DiscordChatExporter)（DCE）の CLI と同じコマンド名・オプション名で、チャット履歴をファイルに書き出せます。出力形式は HTML（ダーク / ライト）、TXT、CSV、JSON で、JSON のスキーマ・CSV の列・ファイル名の付け方・テンプレートトークン・`--filter` の文法も DCE に合わせてあるので、DCE の出力を読むツール（chat-analytics など）にそのまま渡せます。

```bash
diskit guide                                    # トークンと ID の取り方
diskit guilds                                   # 参加サーバー一覧（DM は ID 0 の疑似サーバー）
diskit channels -g <サーバーID> --include-threads all   # チャンネル一覧（スレッド付き）
diskit dm                                       # DM チャンネル一覧

diskit export -c <チャンネルID>                                  # HTML（ダーク）で書き出す
diskit export -c <チャンネルID> -f Json -o "exports/"            # JSON、ディレクトリ指定（末尾のスラッシュ必須）
diskit export -c <ID1> <ID2> -f Csv -o "exports/%G/%T/%C.csv"    # 複数チャンネル、テンプレートで命名
diskit export -c <チャンネルID> --after 2024-01-01 --before "2024-02-01 12:00"
diskit export -c <チャンネルID> -p 1000                          # 1000 件ごとに分割（10mb などサイズ指定も可）
diskit export -c <チャンネルID> --filter "from:alice has:image"  # 絞り込み
diskit export -c <チャンネルID> --media --reuse-media             # 添付・アイコンも一緒に保存
diskit exportguild -g <サーバーID> --include-threads all --parallel 3
diskit exportdm -f Json -o "dm/"
diskit exportall --include-dm false -o "all/"
```

主なオプション: `-o/--output`、`-f/--format`（PlainText / HtmlDark / HtmlLight / Csv / Json）、`--after` / `--before`（日付またはメッセージ ID）、`-p/--partition`、`--include-threads none|active|all`、`--filter`、`--parallel`、`--reverse`、`--markdown false`、`--media` / `--reuse-media` / `--media-dir`、`--locale ja-JP`、`--utc`、`-t/--token`。テンプレートトークンは `%g %G`（サーバー ID / 名前）、`%t %T`（カテゴリ）、`%c %C`（チャンネル）、`%p %P`（位置）、`%a %b`（期間）、`%d`（今日）、`%%`。

フィルタは `from:名前`、`mentions:名前`、`reaction:絵文字`、`has:link|embed|file|video|image|sound|pin|invite`、単語（`"引用で句"`）、`|`（または）、`&`（かつ、空白でも同じ）、`-x` / `~x`（否定）、`( )`（グループ）を組み合わせます。

スレッド一覧は、ユーザーアカウントでも使える検索エンドポイント（`/channels/{id}/threads/search`）経由で取得します。JSON 形式は DCE と同じく各リアクションの「誰が押したか」まで取得するため、リアクションの多いチャンネルではリクエスト数とファイルサイズが大きくなります（CSV / TXT / HTML は件数のみ）。Python からは `diskit.export.export_channels()` で同じことができます。

### DM 応答エージェント（`diskit.agent`）

指定した 1 つまたは複数の DM チャンネルを監視し、受信メッセージを OpenAI 互換 API へ送って返信します。`OPENAI_API_KEY` が設定されていれば（Google のキーも同時にある場合も）OpenAI API の `gpt-6.2-sol` を使用し、OpenAI キーがない場合だけ Google AI Studio の `gemma-4-26b-a4b-it` にフォールバックします。

#### 行動の選択

OpenAI では既定で Function Calling を使います。OpenAI API（`https://api.openai.com/v1`）では、行動判断だけを Responses API（`/v1/responses`）へ送ります。`gpt-6.2-sol` などの推論モデルが Chat Completions で関数を受け付けないためです。会話メモの要約、`--no-actions` の返信、ほかの OpenAI 互換エンドポイントは Chat Completions のままです。相手の連投が 1.2 秒途切れたところで、直近の会話をまとめて読みます。受信した発言は判断のきっかけです。引用先やリアクション先は、話題のつながりからモデルが選びます。判断中に新着があれば、その時点で未実行の操作を取りやめ、新しい会話を読み直します。

| 関数 | 動作 |
| --- | --- |
| `send_message(content, reply_to)` | `null` で通常送信。文字列の発言 ID で引用返信。1 ターンで複数回呼べます |
| `add_reaction(message_id, emoji)` | 過去の発言にも絵文字を付けられます。リアクションだけで終えても構いません |
| `get_message(message_id)` | 表示済みの発言や、同じ DM の引用元を読み直します |
| `get_history(before)` | 表示済みの ID より前の発言を、直近の履歴の範囲で最大 10 件取得します |
| `web_search(query)` | Web で調べ、要約と出典の URL を受け取ります。URL を渡すとそのページを読みます |
| `end_turn()` | 何も送らずに終了できます。この呼び出し以降の操作は実行しません |

たとえば #101 が買い物、#102 が寒さ、#103 が「にゃーん」の場合、#101 に「なにかったの？」と引用返信し、「にゃーん」は通常送信、#102 には 🥶 だけ、という組み合わせができます。

Python 側で宛先を現在の DM に固定し、フレンド状態を確認します。引用とリアクションは対象を再取得してチャンネルと話者を照合します。削除された発言への引用が通常送信に変わることはありません。本文中のメンション通知は無効で、引用通知だけを `--no-mention-author` で切り替えられます。

1 ターンにつきモデルの行動判断は最大 6 回、関数呼び出しは最大 12 回、送信とリアクションは合計 5 件までです。2000 文字を超える本文は分割し、各通を 1 件と数えます。関数の引数が確定してから順に実行します。通常のモデル出力、タイピング表示、エラー返信は送信しません。送信できないときも、自動フレンド申請や予約の作成・配信は行いません。

| 環境変数 | CLI | 既定値 |
| --- | --- | --- |
| `RESPONSE_AGENT_ACTIONS` | `--actions` / `--no-actions` | OpenAI で有効、Google で無効 |
| `RESPONSE_AGENT_SEND_MESSAGES` | `--no-send-messages` で本文送信を停止 | 有効 |
| `RESPONSE_AGENT_REACTIONS` | `--no-reactions` でリアクションを停止 | 有効 |
| `RESPONSE_AGENT_WEB_SEARCH` | `--no-web-search` で Web 検索を停止 | 有効（OpenAI API のみ） |
| `RESPONSE_AGENT_BURST_SECONDS` | `--burst-seconds` | 1.2 秒。0 で待ち時間なし |
| `RESPONSE_AGENT_PROACTIVE_CHANNEL_IDS` | `--proactive-channel-id` | 空。自発的な声かけは無効 |
| `RESPONSE_AGENT_PROACTIVE_AFTER` | `--proactive-after` | 3600 秒。最小 60 秒 |

#### Web 検索

OpenAI API では、いまの出来事や正確な事実が必要なときにモデルが `web_search` を呼べます。検索は OpenAI の Web 検索ツールで行い、わかったことは出典の URL を添えて送ります。雑談では検索しません。自発的な声かけのターンでは使えません。

検索用のリクエストには、モデルが書いた検索語だけを送ります。DM の会話、メモ、人格の指示は含めません。検索語は 300 文字まで、検索は 1 ターンに 2 回までです。検索語はログに出さず、回数だけを `DM turn` の行の `searches` に出します。検索に失敗した場合もターンは続き、モデルは調べられなかったと答えられます。

検索 1 回ごとに、OpenAI の Web 検索ツールの料金と、検索結果を読む分のトークン料金がかかります。検索語は相手の発言をもとにモデルが作るため、会話の話題が OpenAI と検索先に伝わります。使わない場合は `RESPONSE_AGENT_WEB_SEARCH=false` を指定します。

#### 自分から話しかける

自動応答を希望する相手の 1 対 1 の DM だけを、監視対象から明示的に選びます。次の例では、指定の DM で最後のターンが終わってから 1 時間後に、話しかけるかを一度だけ判断します。

```sh
python -m diskit.agent --actions --channel-id 123 --proactive-channel-id 123 --proactive-after 3600
```

新着のない判断では `trigger.type` が `idle`、`trigger.message_id` が `null` になります。話題がなければ見送ります。新着や手動返信があれば以前の予定は無効です。自発ターンから次の自発ターンは予約しません。タイマーはプロセス終了時に消え、起動しただけでは話しかけません。

#### 従来のテキスト返信と共通設定

`--no-actions` では受信メッセージを引用し、生成中にタイピング表示を更新します。`--stream`（`RESPONSE_AGENT_STREAM=true`）で途中の本文を順次編集できます。このモードでは、非フレンド判定や送信エラー 50007 による予約を `RESPONSE_AGENT_DATA_DIR/reservations.json` に保存し、監視対象のフレンド申請と復帰後の配信を行います。

共通の[雨音とき](diskit/agent/amanetoki.md)は `diskit.agent.AMANETOKI_SYSTEM_PROMPT` からも使えます。`--system-prompt` / `--system-prompt-file` または `RESPONSE_AGENT_SYSTEM_PROMPT` / `RESPONSE_AGENT_SYSTEM_PROMPT_FILE` で差し替えられます。CLI が環境変数に優先し、同じ指定元では UTF-8 ファイルを優先します。行動モードでは独自指定にも関数の使い方を追加します。同梱版では、書き手の確認や本人だけの返答を求められた場合に自動返信を見送ります。

起動ログの `actions`、`proactive`、`web_search` でモード、声かけ対象、検索の有無を確認できます。`prompt=amanetoki-v2` は同梱版、`prompt=custom` は独自指定、`prompt=none` は人格指定なしです。CLI は標準エラーに起動のきっかけや送信数、リアクション数を出し、会話全文や API 入出力をローカルのログファイルには保存しません。API が行動判断のリクエストを拒否したときは、`DM action failed` の行に API が返したエラーの種類、対象の引数、説明文を出します。実行環境や API 提供元の記録は別です。Responses API の応答は、OpenAI 側の既定（`store`）に従って保存されます。

#### DM の履歴とメモ

返信用の `system` は全チャンネル共通です。相手別のメモは参考情報として `user` に分け、直近の発言を最大 64 件、古い順に渡します。添付とスタンプは名前のみです。行動モードでは各発言を `id`、`author`、`timestamp`、`content`、`reply_to`、`reactions` 付きの JSON にし、メタデータも文字数に含めます。起動のきっかけは別の `trigger` に入れます。テキスト返信モードでは `user` と `assistant` を使い、同じ話者の 60 秒以内の連投を改行でまとめます。どちらも受信した本文を優先して残します。

過去のやりとりがあれば、同じ LLM に呼び方・距離感・話題・決定事項・続いている話を要約させます。メモと要約済みのメッセージ ID は `RESPONSE_AGENT_DATA_DIR/<channel>_<user>.json` に保存します。期限が来たとき、または新しい発言で履歴の枠が埋まったときに、受信をきっかけに差分を要約します。履歴の取得や要約に失敗した場合は前のメモを維持します。旧形式のユーザー単位のファイルは、記録されたチャンネル ID が一致するときだけ使います。

| 環境変数 | CLI | 既定値 | 用途 |
| --- | --- | ---: | --- |
| `RESPONSE_AGENT_HISTORY_DAYS` | `--history-days` | 7 | 要約でさかのぼる日数。0 でメモの読み書きを停止 |
| `RESPONSE_AGENT_MAX_HISTORY_CHARS` | `--max-history-chars` | 40000 | 1 回の要約に含める履歴の文字数 |
| `RESPONSE_AGENT_CONTEXT_REFRESH_HOURS` | `--context-refresh-hours` | 24 | メモ更新の間隔。0 で初回作成後の自動更新を停止 |
| `RESPONSE_AGENT_TURN_DAYS` | `--turn-days` | 1 | 返信に含める直近の発言の日数。0 で受信分のみ |
| `RESPONSE_AGENT_MAX_TURN_CHARS` | `--max-turn-chars` | 6000 | 直近の発言の文字数。0 または受信分だけで超える場合は受信分のみ |

指定した LLM API に履歴とメモが送られます。現在の受信分だけで返信するには `--history-days 0 --turn-days 0` を指定します。

```bash
export DISCORD_TOKEN='...'
export DISCORD_CHANNEL_ID='DM チャンネル ID'
export GOOGLE_API_KEY='...'
python -m diskit.agent --stream
# または: diskit-response-agent --channel-id DM_CHANNEL_ID --api-key KEY
```

環境変数: `DISCORD_TOKEN`、`DISCORD_CHANNEL_ID` / `DISCORD_CHANNEL_IDS`（1つ、またはカンマ・空白・改行区切りの複数 ID。`--channel-id` の複数指定も可）。プロバイダーのキー: `OPENAI_API_KEY` が設定されていれば常に OpenAI API（既定モデル `gpt-6.2-sol`、エンドポイント `https://api.openai.com/v1`）を優先し、`GOOGLE_API_KEY` / `GEMINI_API_KEY` のみの場合は Google AI（`gemma-4-26b-a4b-it`、`https://generativelanguage.googleapis.com/v1beta/openai`）を使用します。両方ある場合は OpenAI が優先されます。上書き用: `OPENAI_BASE_URL`、`OPENAI_MODEL`、`GOOGLE_AI_BASE_URL`、`GOOGLE_AI_MODEL`、`RESPONSE_AGENT_BASE_URL`、`RESPONSE_AGENT_MODEL`、`RESPONSE_AGENT_PROVIDER`（`auto` / `openai` / `google`）。その他: `RESPONSE_AGENT_STREAM`、`RESPONSE_AGENT_DATA_DIR`、`RESPONSE_AGENT_HISTORY_DAYS`（既定 7）、`RESPONSE_AGENT_TURN_DAYS`（既定 1）、`RESPONSE_AGENT_MAX_HISTORY_CHARS`、`RESPONSE_AGENT_SYSTEM_PROMPT` / `RESPONSE_AGENT_SYSTEM_PROMPT_FILE`、`RESPONSE_AGENT_MAX_TOKENS`、`RESPONSE_AGENT_TEMPERATURE`、`RESPONSE_AGENT_TYPING_INTERVAL`（既定 8 秒）、`RESPONSE_AGENT_EDIT_INTERVAL`（既定 0.8 秒）。

#### systemd で常駐させる

リポジトリを取得したサーバーで、次の 3 つを実行します。systemd と Python 3.10 以上が必要です（Debian / Ubuntu では `python3-venv` も）。

```bash
sudo sh deploy/install.sh                   # 専用ユーザー、コード、ユニットを配置
sudoedit /etc/diskit-response-agent.env     # トークンと DM チャンネル ID を記入
sudo systemctl enable --now diskit-response-agent
```

更新するときは `git pull` のあとに `sudo sh deploy/install.sh` をもう一度実行します。稼働中なら再起動し、停止中なら起動しません。環境ファイルは上書きしません。ログは `journalctl -u diskit-response-agent -f` で確認できます。

| 場所 | 内容 | 権限 |
| --- | --- | --- |
| `/opt/diskit-response-agent` | コードを入れた venv | root 所有。サービスからは読み取りのみ |
| `/etc/diskit-response-agent.env` | トークンと設定 | root のみ（600）。systemd が読み込み、環境変数として渡します |
| `/var/lib/diskit-response-agent` | 相手別のメモ | `diskit` ユーザーのみ（700） |

サービスは権限を持たない `diskit` ユーザーで動きます。設定の不足や無効なトークンで終了したとき（終了コード 2）は、自動で再起動しません。`sudo sh deploy/install.sh --uninstall` はサービスとコードを削除し、環境ファイル、メモ、`diskit` ユーザーを残します。

手動実行で作ったメモを引き継ぐには、サービスを起動する前にコピーします。

```bash
sudo install -d -m 700 -o diskit -g diskit /var/lib/diskit-response-agent
sudo cp ~/.local/share/diskit/response-agent/*.json /var/lib/diskit-response-agent/
sudo chown -R diskit:diskit /var/lib/diskit-response-agent
```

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

Web 版 Discord の通信を記録した HAR（2026-12-23）をもとに、ヘッダーと Gateway のプロトコルを合わせています。

- **REST** — `https://discord.com/api/v9`。`authorization` は生のトークン（`Bearer` なし）。`x-super-properties`（ブラウザ情報の base64）、`x-discord-locale`、`x-discord-timezone`、`x-debug-options`、`sec-ch-ua` 系、`referer: https://discord.com/channels/@me` を Web 版と同じ値で送ります。`User-Agent` と `x-super-properties` の中身は同じ値から生成するので食い違いません。
- **Gateway** — `wss://gateway.discord.gg/?encoding=json&v=9&compress=zlib-stream`。HELLO → IDENTIFY（`capabilities: 1767421`、`properties` は上と同じ）→ READY、ハートビートは 41.25 秒ごと。受信は 1 本の zlib ストリームで、`00 00 ff ff` で区切って伸長します。
- **ビルド番号** — `diskit/constants.py` の `CLIENT_BUILD_NUMBER`（記録時点で 700444）。古くても拒否はされませんが、気になるときは `Client(build_number=...)` で上書きできます。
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
- **[Tyrrrz/DiscordChatExporter](https://github.com/Tyrrrz/DiscordChatExporter)**（[@Tyrrrz](https://github.com/Tyrrrz)）— エクスポート機能のコマンド体系、出力形式（HTML のスタイル・JSON スキーマ・CSV・TXT）、ファイル命名、フィルタ文法、スレッド取得やメッセージ走査の手順は、このプロジェクト（MIT）を読んで Python に移植したものです。
- すきくん **[八雲ゆかり](https://x.com/yukari_557fd8) さま** ([@yukari-557fd8](https://github.com/yukari-557fd8)) - twikit のときからずっと。

## 免責事項

このリポジトリは独立した非公式プロジェクトであり、**Discord Inc. とは一切の提携・承認・スポンサー関係はありません。**「Discord」は Discord Inc. の商標です。利用にあたっては、適用される規約および法令を守ってください。
