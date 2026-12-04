# Collecting a year of messages in Dictator, without an export

Goal: write `~/tg-wrapped/messages.jsonl`, one JSON object per line, then run `tg-wrapped` on it.
Do the whole collection in one Python script run in the terminal. Message text goes to the file
and never into the chat: print progress and totals only.

## Calling Telegram tools from a script

    POST $HARNESS_URL/telegram/<tool>     (HARNESS_URL defaults to http://127.0.0.1:8080/harness/)
    body: the tool's arguments as JSON
    reply: {"ok": true, "result": ...} or {"ok": false, "error": "..."}

This is the endpoint your own Telegram tools use, so the user's permission rules apply to every
call. If reading messages is set to Ask, tell the user to set it to Allow first. From Python:

    import sys; sys.path.insert(0, "/home/hermes/.harness/plugins/tg-wrapped/scripts")
    from wrapped import harness
    harness("message_counts", {"chat": chat_id, "from": me, "since": "2026-01-01"})

Run `tg-wrapped probe` first. It calls each tool below once and prints the shape of every result
(keys and types, no text). Write the script against those shapes. If the script's home is not
/home/hermes, use `~/.harness/plugins/tg-wrapped/scripts`.

## Steps

Y is the year the user wants; by default the current year.

1. `my_profile` gives the user's id and username.
2. `list_chats` with limit 100, and again with archived true. Keep each chat's id, title and type.
   Map the type to person, group, bot, channel or saved.
3. Exact day counts, with no text read. For every chat call `message_counts` with chat, from (the
   user's id), since Y-01-01 and until (Y+1)-01-01. Skip chats where it is 0. For the others call
   it once per month with by "day" and write one row per day that has messages:

       {"date": "2026-03-14", "chat": "Title", "chat_type": "group", "from_me": true, "count": 37}

   If a count comes back as unknown, read that chat in step 4 instead.
4. Detail. Take the chats with the most messages first, until they cover 80% of the year's total,
   or you have read 60,000 messages, or 15 minutes have passed. For each one page through the year
   with `read_messages` (limit 100, date Y-12-31, then before: next_before) until the messages are
   older than Y-01-01. Write one row per message, from both sides, with the fields below. Then
   delete that chat's count rows: a chat has count rows or message rows, never both.
5. `recent_calls`: for each answered call this year write
   `{"date": "...", "chat": "Name", "chat_type": "person", "call_duration": seconds}`.
6. `profile_photo` with no arguments. If it returns an image path, pass it as `--avatar`.
7. Run:

       tg-wrapped ~/tg-wrapped/messages.jsonl --year Y --handle @username --theme night --png --out ~/tg-wrapped/wrapped.html

8. The printed JSON has `detail_coverage`, the share of sent messages read in full. If it is
   below 1, tell the user that voice time, stickers, reactions, reply time and the 24-hour clock
   are based on that share, while the totals, top chats and streak are exact.

## Message rows

| field | meaning |
|---|---|
| `date` | local time, `2026-03-01T14:22:05` |
| `chat`, `chat_type` | title, and person, group, bot, channel or saved |
| `from_me` | true if the user sent it |
| `text` | message text |
| `media` | `voice_message`, `video_message` (round video), `sticker`, `animation` (GIF), `photo`, `video_file`, `file`, `poll` |
| `duration` | seconds, for voice and round video |
| `sticker_emoji` | the emoji a sticker stands for |
| `forwarded`, `edited`, `reply` | booleans |
| `reactions` | `[{"emoji": "🔥", "count": 3, "mine": false}]` |

Only `date`, `chat` and `from_me` are required. Leave out what a tool does not return.
