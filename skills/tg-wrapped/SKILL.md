---
name: tg-wrapped
description: Make a "Telegram Wrapped" year-in-review card from the user's own Telegram messages (messages sent, voice notes, stickers, reactions, channels read, posts, gifts, top chats, streak, peak hour, a persona). Use when the user asks for their Telegram wrapped, year in review, or yearly chat stats.
version: 0.5.1
license: MIT
metadata:
  hermes:
    tags: [telegram, wrapped, year-in-review, stats]
    category: social
    requires_toolsets: [terminal]
---

# Telegram Wrapped

In Dictator, use the installed `tg-wrapped` plugin guide at
`~/.harness/plugins/tg-wrapped/GUIDE.md` for `/wrapped` or a recap request. The interactive
recap uses Paper Blue. Never ask for a theme. An install or update by itself does not
request a count.

Never request, count or read Saved Messages. Skip the account’s own chat ID and any
saved or self chat before calling Telegram tools, including on retries. Ask users to leave
Saved Messages out of exports.

Use the steps below for static cards from exports or JSONL in other agents.

`SKILL_DIR` below is the folder this file is in. If you don't know it:
`find ~ -path '*tg-wrapped/scripts/wrapped.py' 2>/dev/null | head -1`

## When to use

The user wants their Telegram year in review, "wrapped", or yearly stats. Not for analysing what
was said in a chat, and not for anyone else's account.

## Procedure

1. **Get the messages.** Take the first route that works.
   - **An export exists.** Ask the user to send `result.json` from a Telegram Desktop export (or
     the zipped export folder; the folder also carries their profile picture).
   - **You can read history from code.** If your Telegram tools can page through chat history
     inside a script or a batch call that writes to disk, dump the year to `messages.jsonl` in the
     format below. Cover eligible chats only. In private chats include the other
     person's messages too: reply time and reactions need them.
   - **Neither.** Ask the user to export: Telegram Desktop (the cross-platform app from
     desktop.telegram.org, not the native macOS app) > Settings > Advanced > Export Telegram
     data. Untick every media type and both channel boxes, set the format to JSON, export, then
     send `result.json`. A fresh Telegram Desktop login has to wait 24 hours or be confirmed from
     another device.

2. **Use the defaults** unless the user requests a particular card theme. Offer `--private`
   before sharing. It masks chat names on the cards. The handle, avatar and JSON can still
   identify people.

3. **Run it.**

   ```bash
   python3 "$SKILL_DIR/scripts/wrapped.py" result.json --png
   ```

   The script prints one line of JSON with the paths it wrote: `wrapped.html`, `wrapped.json`
   and, with `--png`, `wrapped.png`. `cards` in that line lists every card drawn: the basic one
   and, when the data is there, channels, calls, gifts, bots and posts (`--cards basic` skips
   those). The look of the set is picked at random from `chat`, `stickers`, `wire` and `plane`;
   `--style NAME` fixes it. Year, handle and avatar are read from the export. Override
   with `--year 2026 --handle @name --avatar me.jpg`. `--lang ru` switches the card to Russian.
   For a single-chat export add `--me "Their Name"`.

4. **If `png` came back null**, there is no headless browser. Install one and run step 3 again:

   ```bash
   pip install playwright && playwright install --with-deps chromium
   sudo apt-get install -y fonts-noto-color-emoji   # Linux only: without it emoji are empty boxes
   ```

   If that is not possible, send `wrapped.html`. It is one self-contained file that opens in any
   browser.

5. **Send the user every PNG in `cards`**, with two or three lines from `wrapped.json` that are not on the
   card: top words, top channel read, best post, forwards, how much they wrote in Cyrillic vs Latin.

## Message rows for `messages.jsonl`

One JSON object per line. Only `date`, `chat` and `from_me` are required.

| field | meaning |
|---|---|
| `date` | local time, `2026-03-01T14:22:05` |
| `chat` | chat title |
| `chat_type` | `person`, `group`, `bot` or `channel` |
| `from_me` | `true` if the user sent it |
| `text` | message text |
| `media` | `voice_message`, `video_message`, `sticker`, `animation`, `photo`, `video_file`, `file`, `poll` |
| `duration` | seconds, for voice and video messages |
| `sticker_emoji` | the emoji a sticker stands for |
| `forwarded`, `edited`, `reply` | booleans |
| `reactions` | `[{"emoji": "🔥", "count": 3, "mine": false}]`, or just a total count |
| `call_duration` | seconds; a row with this field is a call, not a message |

Rows for what an export does not hold go in the same file, or in a second `.jsonl` passed after
the export (`wrapped.py result.json extras.jsonl`):

| row | example |
|---|---|
| a channel the user follows | `{"channel": "Title", "posts": 412, "unread": 3}`: posts this year, and how many are unread |
| a post in the user's own channel | `{"post": "Channel title", "date": "2026-05-02", "views": 5400, "reactions": 120, "comments": 14, "forwards": 9}` |
| a story the user posted | `{"story": true, "date": "2026-05-02", "views": 312}` |
| a gift | `{"gift": "received", "date": "2026-03-08", "stars": 500, "from": "Name"}`, or `"sent"` with `"to"` |

## Pitfalls

- Never read a year of messages into the conversation. Write them to disk from code and let the
  script count. If you can only see messages by reading them yourself, use the export route.
- Everything stays on this machine. Do not upload the export, the JSONL or `wrapped.json` anywhere.
- Chat names are other people's names. Before the card goes to anyone but the user, ask, and
  offer `--private`.
- An export over about 200 MB: `pip install ijson` first and the script streams it.
- "Can't tell which messages are yours": the export has no account info. Pass `--me`.

## Verification

- The printed JSON has `messages` above zero and a `png` path.
- The PNG is 1080x1920 and the big number equals `messages` in `wrapped.json`.
- Emoji on the card are pictures, not boxes.
