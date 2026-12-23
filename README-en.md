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

#### Choosing actions

OpenAI uses function calling by default. On the OpenAI API (`https://api.openai.com/v1`), action decisions go to the Responses API (`/v1/responses`), because reasoning models such as `gpt-6.2-sol` reject function tools on Chat Completions. Memory summaries, `--no-actions` replies and other OpenAI-compatible endpoints stay on Chat Completions. After a 1.2-second pause in incoming messages, the model reads the recent conversation and chooses which posts to address. A new arrival supersedes any remaining actions from the previous decision.

| Function | Effect |
| --- | --- |
| `send_message(content, reply_to)` | Send a plain message with `null` or quote an earlier message by its string ID. May be called several times |
| `add_reaction(message_id, emoji)` | React to a specific post. A reaction can be the only action |
| `get_message(message_id)` | Read a known post or its referenced message again |
| `get_history(before)` | Read up to ten older messages within the recent history window, starting before a known ID |
| `web_search(query)` | Look something up on the web and get a summary with source URLs. A URL as the query reads that page |
| `end_turn()` | Finish, optionally without sending anything. Subsequent calls in the batch are ignored |

The runtime fixes the channel, checks friendship, and fetches quoted or reacted-to posts again to verify the channel and author. Deleted targets never turn into plain messages. Text mentions cannot ping anyone. Use `--no-mention-author` to disable reply notifications too.

Each turn permits up to six model decisions, twelve function calls, and five Discord writes including reactions and 2000-character message segments. The agent executes complete calls in order. It never publishes free-form model output, typing indicators, or error replies in this mode. Failed actions do not trigger friend requests or pending deliveries. Existing text-mode reservations stay on disk.

| Environment variable | CLI | Default |
| --- | --- | --- |
| `RESPONSE_AGENT_ACTIONS` | `--actions` / `--no-actions` | On for OpenAI, off for Google |
| `RESPONSE_AGENT_SEND_MESSAGES` | `--no-send-messages` disables text sends | On |
| `RESPONSE_AGENT_REACTIONS` | `--no-reactions` disables reactions | On |
| `RESPONSE_AGENT_WEB_SEARCH` | `--no-web-search` disables web lookups | On (OpenAI API only) |
| `RESPONSE_AGENT_BURST_SECONDS` | `--burst-seconds` | 1.2 seconds, 0 disables the wait |
| `RESPONSE_AGENT_PROACTIVE_CHANNEL_IDS` | `--proactive-channel-id` | Empty, no proactive turns |
| `RESPONSE_AGENT_PROACTIVE_AFTER` | `--proactive-after` | 3600 seconds, minimum 60 |

#### Web search

On the OpenAI API the model can call `web_search` when it needs current events or exact facts. The lookup runs on OpenAI's hosted web search tool, and the reply carries the source URLs. Small talk does not trigger a search, and proactive turns cannot search.

The search request holds only the query the model wrote. It contains no DM conversation, memory or persona instructions. A query is limited to 300 characters and a turn to two searches. Queries are never logged; the `DM turn` line reports the count as `searches`. A failed search does not end the turn, so the model can say it could not find out.

Each search is billed at OpenAI's web search tool rate plus the tokens for the retrieved content. The model writes queries from what the other person said, so the topic of the conversation reaches OpenAI and the search provider. Set `RESPONSE_AGENT_WEB_SEARCH=false` to turn it off.

#### Starting a conversation

Enable this only for monitored one-to-one DMs where the recipient welcomes automated messages. This example lets the model decide once, an hour after a turn ends, whether to start a conversation.

```sh
python -m diskit.agent --actions --channel-id 123 --proactive-channel-id 123 --proactive-after 3600
```

An idle decision has `trigger.type` set to `idle` and `trigger.message_id` set to `null`. The model can stay silent. New arrivals and manual replies invalidate the old opportunity. Idle decisions cannot schedule further idle decisions. Timers expire on shutdown, and starting the agent alone never triggers outreach.

#### Text replies and shared settings

With `--no-actions`, the agent quotes the incoming message and refreshes the typing indicator during generation. Use `--stream` (`RESPONSE_AGENT_STREAM=true`) for progressive edits. This mode retains automatic friend requests and delivery of replies held in `RESPONSE_AGENT_DATA_DIR/reservations.json` after a failed friendship check or a 50007 send error.

The bundled [雨音とき persona](diskit/agent/amanetoki.md) is also available as `diskit.agent.AMANETOKI_SYSTEM_PROMPT`. Replace it with `--system-prompt` / `--system-prompt-file` or `RESPONSE_AGENT_SYSTEM_PROMPT` / `RESPONSE_AGENT_SYSTEM_PROMPT_FILE`. CLI flags take precedence over environment variables. Within each source the UTF-8 file wins. Action mode appends the tool instructions even with a custom persona. The bundled character leaves direct questions about authorship and requests for the account owner to the owner.

Startup logs include `actions`, `proactive`, `web_search` and the persona setting (`prompt=amanetoki-v2`, `prompt=custom` or `prompt=none`). The CLI logs triggers and action counts to stderr and keeps no local log file of full conversations or API payloads. When the API rejects an action request, the `DM action failed` line includes the error type, parameter and message the API returned. The runtime and API provider may keep separate records. OpenAI stores Responses API results according to its `store` default.

#### DM history and memory

The agent sends a fixed `system` message, optional memory in a separate `user` message and up to 64 posts in chronological order. Action mode keeps the `trigger` separate from the JSON message list. Each row has `id`, `author`, `timestamp`, `content`, `reply_to` and `reactions`. The character budget includes this metadata. Text mode uses `user` and `assistant` roles and joins consecutive posts from the same speaker within 60 seconds. Both modes preserve the incoming post and include only names for attachments and stickers.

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

#### Running under systemd

On the server that holds the checkout, run these three commands. They need systemd and Python 3.10 or newer (plus `python3-venv` on Debian / Ubuntu).

```bash
sudo sh deploy/install.sh                   # service user, code and unit
sudoedit /etc/diskit-response-agent.env     # tokens and DM channel IDs
sudo systemctl enable --now diskit-response-agent
```

To upgrade, run `sudo sh deploy/install.sh` again after `git pull`. It restarts a running service, leaves a stopped one stopped and never overwrites the environment file. Follow the log with `journalctl -u diskit-response-agent -f`.

| Path | Contents | Access |
| --- | --- | --- |
| `/opt/diskit-response-agent` | Virtualenv with the code | Owned by root, read-only for the service |
| `/etc/diskit-response-agent.env` | Tokens and settings | Root only (600). systemd reads it and passes the values as environment variables |
| `/var/lib/diskit-response-agent` | Per-DM memory | `diskit` user only (700) |

The service runs as the unprivileged `diskit` user. It is not restarted after exit status 2, which means a missing setting or a rejected token. `sudo sh deploy/install.sh --uninstall` removes the service and the code and keeps the environment file, the memory and the `diskit` user.

To carry over memory from manual runs, copy it before the first start.

```bash
sudo install -d -m 700 -o diskit -g diskit /var/lib/diskit-response-agent
sudo cp ~/.local/share/diskit/response-agent/*.json /var/lib/diskit-response-agent/
sudo chown -R diskit:diskit /var/lib/diskit-response-agent
```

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
