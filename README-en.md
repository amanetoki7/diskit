<h1 align="center">diskit</h1>

<p align="center">
  A Python library that drives your <b>Discord user account</b> the way the web client does - <b>no bot token required</b>.<br>
  The Discord sibling of <a href="https://github.com/amanetoki7/twikit">twikit</a> (Twitter / X), sharing its design.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="MIT License">
</p>

<p align="center">
  [<a href="README.md">日本語</a>] · [English]
</p>

> [!WARNING]
> This library calls the private API the Discord web client uses, **as your user account**. Discord's Terms of Service forbid automating user accounts ("selfbots") and accounts that get caught are terminated. Use it at your own risk and read [ToProtectYourAccount.md](ToProtectYourAccount.md) (Japanese) first. If you just want a bot, use the official Bot API.

---

## Installation

Not on PyPI; install from git.

```bash
pip install git+https://github.com/amanetoki7/diskit.git
```

Python 3.10+. The only dependencies are `httpx` and `websockets`.

## Usage

### 1. Get your token

Use the token of a browser session rather than your password (see "Limitations" for why).

1. Log in at [discord.com/app](https://discord.com/app)
2. Open DevTools (F12), **Network** tab
3. Open any channel, or filter by `api/v9`
4. Pick any request to `discord.com/api/v9/...` and copy the `authorization` request header

Treat it like a password: never commit it, never log it.

### 2. Put it in `DISCORD_TOKEN`

`Client` reads the `DISCORD_TOKEN` environment variable when no token is passed.

```bash
export DISCORD_TOKEN='...'        # bash / zsh
$env:DISCORD_TOKEN = '...'        # PowerShell
```

Or pass it directly: `Client('en-US', token='...')`.

### 3. Use it

```python
import asyncio
from diskit import Client

client = Client('en-US', timezone='America/New_York')   # reads DISCORD_TOKEN

async def main():
    if not await client.is_logged_in():
        raise SystemExit('Token rejected; copy a fresh one from the browser.')

    me = await client.get_me()
    print(me.display_name, me.id)

    # history, newest first; next() walks back in time
    messages = await client.get_messages('CHANNEL_ID', 50)
    for message in messages:
        print(message.author, message.content)

    sent = await client.send_message('CHANNEL_ID', 'hello', files=['photo.png'])
    await sent.reply('a reply')
    await sent.add_reaction('👍')

    await client.send_dm('USER_ID', 'hi')     # opens the DM if needed
    await client.close()

asyncio.run(main())
```

**Real time (the gateway).** The same WebSocket the web client uses: new messages, reactions, typing, friend requests, and the READY dump with every guild, DM and friend.

```python
session = await client.connect_gateway()
print(session.ready.user, len(session.ready.guilds), 'guilds')

async for event in session:
    if event.name == 'MESSAGE_CREATE' and event.message:
        m = event.message
        if m.is_dm and m.author.id != session.ready.user.id:
            await m.reply('busy right now')
```

**Other common calls.**

```python
await client.get_guilds()
await client.get_guild_channels(guild_id)
await client.search_messages(guild_id=guild_id, content='python')
await client.get_user_profile(user_id)
await client.get_friends()
await client.set_custom_status('working', '🔥')   # None clears it
await client.set_custom_status('working', ':heart:')   # :shortcode:, unicode or name:id
await client.get_status_settings()
await client.accept_invite('https://discord.gg/xxxx')
```

More in [examples](examples).

### Command line (`diskit`)

`pip install` adds a `diskit` command (`python -m diskit` works too). The token comes from `DISCORD_TOKEN`.

```bash
diskit set status -m "sleepy"                   # custom status
diskit set status -m "sleepy" -e ":heart:"      # with an emoji (:shortcode: / unicode / name:id)
diskit set status -m "in a meeting" -x 1h       # clear after 1h (30m / 4h / 24h / today / never)
diskit set state online                         # online / idle / dnd / invisible
diskit set state as-offline                     # offline / as-offline are aliases of invisible
diskit set state dnd -x 8h                      # back to online after 8h (15m / 1h / 8h / 24h / 3d / never)
diskit rm  status                               # clear the custom status
diskit get status                               # message, emoji and expiry as JSON
diskit get state                                # online state and when it reverts, as JSON
diskit get sessions                             # what each connected session broadcasts, and the aggregate others see
```

`set` and `rm` save the protobuf settings like the web client. Other people see presence, though: reload the official client, or pass `--hold` to keep `diskit` connected and showing it (Ctrl+C to stop).

### Chat export (DiscordChatExporter-compatible)

The same commands and options as [DiscordChatExporter](https://github.com/Tyrrrz/DiscordChatExporter)'s CLI, producing HTML (dark / light), TXT, CSV and JSON. The JSON schema, CSV columns, file naming, template tokens and `--filter` grammar follow DCE's, so tools that read DCE exports (chat-analytics, DiscordChatExporter-frontend) read these too.

```bash
diskit guide                                      # how to get the token and IDs
diskit guilds                                     # servers (DMs are the pseudo-server with id 0)
diskit channels -g <server id> --include-threads all
diskit dm

diskit export -c <channel id>                                   # HTML (dark)
diskit export -c <channel id> -f Json -o "exports/"             # directory paths end with a slash
diskit export -c <id1> <id2> -f Csv -o "exports/%G/%T/%C.csv"   # template tokens
diskit export -c <channel id> --after 2024-01-01 --before "2024-02-01 12:00"
diskit export -c <channel id> -p 1000                           # partition every 1000 messages (or 10mb)
diskit export -c <channel id> --filter "from:alice has:image"
diskit export -c <channel id> --media --reuse-media             # download attachments, avatars...
diskit exportguild -g <server id> --include-threads all --parallel 3
diskit exportdm -f Json -o "dm/"
diskit exportall --include-dm false -o "all/"
```

Options: `-o/--output`, `-f/--format` (PlainText / HtmlDark / HtmlLight / Csv / Json), `--after` / `--before` (date or message id), `-p/--partition`, `--include-threads none|active|all`, `--filter`, `--parallel`, `--reverse`, `--markdown false`, `--media` / `--reuse-media` / `--media-dir`, `--locale`, `--utc`, `-t/--token`. Template tokens: `%g %G` (server id / name), `%t %T` (category), `%c %C` (channel), `%p %P` (positions), `%a %b` (date range), `%d` (today), `%%`.

Filters combine `from:name`, `mentions:name`, `reaction:emoji`, `has:link|embed|file|video|image|sound|pin|invite`, words (`"quoted phrase"`), `|` (or), `&` (and, as is a space), `-x` / `~x` (not) and `( )`.

Threads are listed through the search endpoint a user account can use (`/channels/{id}/threads/search`). Like DCE, the JSON format also fetches who reacted to each message, so channels with many reactions mean many requests and big files (CSV / TXT / HTML keep only the counts). From Python, `diskit.export.export_channels()` does the same.

### DM response agent (`diskit.agent`)

Replies to messages in one or more DM channels through an OpenAI-compatible API. It uses the OpenAI API with `gpt-6.2-sol` when `OPENAI_API_KEY` is set (even if a Google key is also present), and falls back to Google AI Studio's `gemma-4-26b-a4b-it` when only `GOOGLE_API_KEY` / `GEMINI_API_KEY` is set.

- Shows a typing indicator before calling the API and keeps refreshing it while generating.
- Sends the answer as a reply to the incoming message.
- Hides `<thought>...</thought>` reasoning blocks and keeps the typing indicator running while the model thinks.
- `RESPONSE_AGENT_STREAM=true` (`--stream`) sends the opening and edits the reply as tokens arrive. The bundled prompt buffers possible handoff markers and identity preambles before publishing them.
- Long answers are split at Discord's 2000-character limit.
- Uses Discord's profile `404` / code `10013` ("Unknown User") as the not-friend flag, and also handles `50007` send failures. For monitored channels only, replies that cannot be sent are kept in `RESPONSE_AGENT_DATA_DIR/reservations.json`; friend requests are sent automatically when a monitored friend is removed or a reply is blocked, and reserved replies are delivered once friendship is restored.
- The default [雨音とき persona](diskit/agent/amanetoki.md) is bundled with the package and available as `diskit.agent.AMANETOKI_SYSTEM_PROMPT`. The agent appends Discord-specific guidance on roles and available capabilities. No reference archives are required.
- Both providers and both streaming modes share the same default. Replace it with `--system-prompt` / `--system-prompt-file` or `RESPONSE_AGENT_SYSTEM_PROMPT` / `RESPONSE_AGENT_SYSTEM_PROMPT_FILE`. CLI flags take precedence over environment variables. Within each source, the UTF-8 file wins.
- The bundled character replies in the first person. Direct questions about the actual sender and requests for the account owner can be left to the owner for that turn. A detected identity preamble triggers one retry before sending. Repeated matches are neither sent nor queued. Custom prompts bypass these checks.

Startup logs show `prompt=amanetoki-v2`, `prompt=custom` or `prompt=none`. The CLI logs to stderr and keeps no local log file of full conversations or API payloads. The runtime and API provider may keep separate records.

#### DM history and memory

The agent sends a fixed `system` message, optional memory as reference data in a separate `user` message, then up to 64 recent posts in chronological order. Incoming posts use `user`, and the account's replies use `assistant`. Consecutive posts by the same speaker within 60 seconds are joined with a newline. The incoming text always stays at the end. Attachments and stickers contribute names only. Replies can include a short excerpt of a referenced message in the same DM.

Once prior conversation exists, the same LLM summarizes preferences, rapport, topics, decisions and open threads. Each `RESPONSE_AGENT_DATA_DIR/<channel>_<user>.json` stores the summary and the last summarized message ID. Incoming messages trigger incremental updates when the interval expires or new posts fill the window. History or summary failures preserve the previous record. A legacy user-only file is used only if its recorded channel ID matches.

| Environment variable | CLI | Default | Purpose |
| --- | --- | ---: | --- |
| `RESPONSE_AGENT_HISTORY_DAYS` | `--history-days` | 7 | Memory lookback in days. Set to 0 to disable reading and writing memory |
| `RESPONSE_AGENT_MAX_HISTORY_CHARS` | `--max-history-chars` | 40000 | History character budget per summary |
| `RESPONSE_AGENT_CONTEXT_REFRESH_HOURS` | `--context-refresh-hours` | 24 | Refresh interval. Set to 0 to keep the initial summary without updates |
| `RESPONSE_AGENT_TURN_DAYS` | `--turn-days` | 1 | Days of recent turns. Set to 0 for the incoming post only |
| `RESPONSE_AGENT_MAX_TURN_CHARS` | `--max-turn-chars` | 6000 | Recent turn budget. At 0 or below the incoming post's size, only that post is included |

The configured LLM API receives this history and memory. To use just the incoming post, set `--history-days 0 --turn-days 0`.

```bash
export DISCORD_TOKEN='...'
export DISCORD_CHANNEL_ID='DM channel id'
export GOOGLE_API_KEY='...'
python -m diskit.agent --stream
# or: diskit-response-agent --channel-id DM_CHANNEL_ID --api-key KEY
```

Environment variables: `DISCORD_TOKEN`, `DISCORD_CHANNEL_ID` / `DISCORD_CHANNEL_IDS` (one id or comma/space/newline separated ids; or repeated `--channel-id`). Provider keys: `OPENAI_API_KEY` (OpenAI, default model `gpt-6.2-sol`, endpoint `https://api.openai.com/v1`) takes priority whenever set; `GOOGLE_API_KEY` / `GEMINI_API_KEY` fall back to Google AI (`gemma-4-26b-a4b-it`, `https://generativelanguage.googleapis.com/v1beta/openai`). `OPENAI_API_KEY` wins when both keys exist. Overrides: `OPENAI_BASE_URL`, `OPENAI_MODEL`, `GOOGLE_AI_BASE_URL`, `GOOGLE_AI_MODEL`, `RESPONSE_AGENT_BASE_URL`, `RESPONSE_AGENT_MODEL`, `RESPONSE_AGENT_PROVIDER` (`auto` / `openai` / `google`). Other settings: `RESPONSE_AGENT_STREAM`, `RESPONSE_AGENT_DATA_DIR`, `RESPONSE_AGENT_HISTORY_DAYS` (default 7), `RESPONSE_AGENT_TURN_DAYS` (default 1), `RESPONSE_AGENT_MAX_HISTORY_CHARS`, `RESPONSE_AGENT_SYSTEM_PROMPT` / `RESPONSE_AGENT_SYSTEM_PROMPT_FILE`, `RESPONSE_AGENT_MAX_TOKENS`, `RESPONSE_AGENT_TEMPERATURE`, `RESPONSE_AGENT_TYPING_INTERVAL` (default 8 s), `RESPONSE_AGENT_EDIT_INTERVAL` (default 0.8 s).

systemd files are in [`deploy/`](deploy): install `deploy/diskit-response-agent.service` to `/etc/systemd/system/`, copy `deploy/diskit-response-agent.env.example` to `/etc/diskit-response-agent.env` (mode 600) and fill it in, then `sudo systemctl enable --now diskit-response-agent`. The unit assumes the repository and virtualenv are under `/opt/diskit` and runs as the `diskit` user.

## Features

- **No bot token** - same endpoints, same headers as the web client.
- **twikit's shape** - async `Client`, `Result` pagination, model objects (`Message`, `User`, `Channel`, `Guild`, ...) with methods on them.
- **Messages** - history, send (up to 10 attachments), reply, edit, delete, reactions, pins, read acks, search, mentions, polls, threads.
- **DMs** - list, open, group DMs (create, add/remove, leave).
- **Users and friends** - profiles, friend requests, accept/remove, block, nicknames.
- **Guilds** - list, channels/roles/emojis/stickers, member search, join/leave, invites, nickname, and (with permissions) kick/ban/roles/timeout.
- **Your account** - edit profile, status, custom status, two-factor confirmation.
- **Emoji spellings** - reactions and custom status take unicode (`'👍'`), Discord shortcodes (`':thumbsup:'`) or custom emoji (`'name:id'` / `'<:name:id>'`). Shortcodes resolve through the table the web client ships (`diskit/emoji_data.py`, generated from a HAR by `tools/extract_emoji_data.py`), so the names are exactly Discord's.
- **Gateway** - READY, async event iterator, `wait_for()`, automatic RESUME, presence, `get_guild_members()`, voice channel presence.
- **Errors** - Discord error codes mapped to types (`UnknownMessage`, `MissingPermissions`, `CannotSendToUser`, `CaptchaRequired`, `MFARequired`, `InvalidToken`, ...); 429s are waited out and retried.

## How it was built

From a HAR capture of the web client (2026-12-23):

- **REST** - `https://discord.com/api/v9`; `authorization` is the raw token (no `Bearer`); `x-super-properties` (base64 browser fingerprint), `x-discord-locale`, `x-discord-timezone`, `x-debug-options`, the `sec-ch-ua` family and `referer: https://discord.com/channels/@me` are sent as the browser sends them. The user agent and the fingerprint are generated from one source, so they never disagree.
- **Gateway** - `wss://gateway.discord.gg/?encoding=json&v=9&compress=zlib-stream`; HELLO → IDENTIFY (`capabilities: 1767421`, same `properties`) → READY; heartbeat every 41.25 s; a single zlib stream split on `00 00 ff ff`.
- **Build number** - `CLIENT_BUILD_NUMBER` in `diskit/constants.py` (700444 at capture time); override with `Client(build_number=...)`.
- **Status / custom status (protobuf)** - the web client stores settings as protobuf, not JSON (`PATCH /users/@me/settings-proto/1`, body a base64 `PreloadedUserSettings`). Captures (2026-10-14, 18 PATCHes) of the custom status, its emoji, the online state and the state's timer being changed showed it sends only field 11 (status / custom_status / show_current_game / state expiry / state change time) and clears by omitting the custom status. The emoji travels inside `CustomStatus` as the unicode string (`❤️`) or a custom emoji's id and name. `diskit/settings_proto.py` is a dependency-free encoder for that section; the tests reproduce the captured bytes exactly. `set_custom_status()` also sends the gateway op 3, so the pair of requests is the same as the browser's. Verified live (set, read back, clear). The legacy JSON `/users/@me/settings` keeps reporting `custom_status: null`, so read it with `get_status_settings()` too.
  Note that **what others see is presence, not the stored value**: it shows only while a connected session broadcasts it (op 3). `set_custom_status()` does that while a diskit gateway session is open, and it stops when the script exits; the official clients start broadcasting the stored value on their next connect (restart the app / reload the tab) and, as measured, do not re-broadcast a change made from another device.

## Limitations

- **Password login is not recommended.** `client.login()` exists, but from anything that is not a trusted browser Discord almost always demands an hCaptcha (`CaptchaRequired`), which the library cannot solve. Use a token.
- Joining by invite and sending friend requests may also be captcha-gated for untrusted sessions.
- The REST member list is closed to user accounts; use `session.get_guild_members()` over the gateway.
- Sending embeds is mostly rejected for user accounts.
- No voice audio; `update_voice_state()` only makes you appear in a channel.
- Search may answer 202 while the guild's index warms up; the client waits and retries.
- Attachment URLs are signed and expire after about a day.

## Tests

Network-free unit tests (headers, error mapping, model parsing, zlib stream, pagination):

```bash
pip install pytest
python -m pytest tests
```

## Credits

- **[d60/twikit](https://github.com/d60/twikit)** - the `Client` / `Result` / model design.
- **[discord-userdoccers](https://github.com/discord-userdoccers/discord-userdoccers)** - unofficial documentation of the user API.
- **[Tyrrrz/DiscordChatExporter](https://github.com/Tyrrrz/DiscordChatExporter)** ([@Tyrrrz](https://github.com/Tyrrrz)) - the export commands, output formats (HTML styling, JSON schema, CSV, TXT), file naming, filter grammar and the thread / message fetching procedures were read from this MIT-licensed project and ported to Python.

## Disclaimer

This is an independent, unofficial project with **no affiliation with, endorsement by, or sponsorship from Discord Inc.** "Discord" is a trademark of Discord Inc. Comply with all applicable terms and laws.
