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

From a HAR capture of the web client (2026-10-13):

- **REST** - `https://discord.com/api/v9`; `authorization` is the raw token (no `Bearer`); `x-super-properties` (base64 browser fingerprint), `x-discord-locale`, `x-discord-timezone`, `x-debug-options`, the `sec-ch-ua` family and `referer: https://discord.com/channels/@me` are sent as the browser sends them. The user agent and the fingerprint are generated from one source, so they never disagree.
- **Gateway** - `wss://gateway.discord.gg/?encoding=json&v=9&compress=zlib-stream`; HELLO → IDENTIFY (`capabilities: 1767421`, same `properties`) → READY; heartbeat every 41.25 s; a single zlib stream split on `00 00 ff ff`.
- **Build number** - `CLIENT_BUILD_NUMBER` in `diskit/constants.py` (634304 at capture time); override with `Client(build_number=...)`.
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

## Disclaimer

This is an independent, unofficial project with **no affiliation with, endorsement by, or sponsorship from Discord Inc.** "Discord" is a trademark of Discord Inc. Comply with all applicable terms and laws.
