# Collecting a year of messages in Dictator, without an export

`tg-wrapped collect` does everything on this page by itself. Use this page only when that
command fails or counts nothing: `~/tg-wrapped/shapes.json` then shows what each tool returned
(keys and types, no text), and the steps below say what to collect by hand.

Goal: write `~/tg-wrapped/messages.jsonl`, one JSON object per line, then run `tg-wrapped` on it.
Do the whole collection in one Python script run in the terminal. Message text goes to the file
and never into the chat: print progress and totals only.

**Always skip Saved Messages**, including during diagnostics and retries. Never ask for
permission to access it. Before making any per-chat request, exclude the account’s own ID,
aliases like `me` and `self`, and every chat marked as saved. Apply the exclusion across
all lists, even if another list calls the same ID a private chat. If the account ID is
unavailable, stop before making per-chat requests.

## Calling Telegram tools from a script

    POST $HARNESS_URL/telegram/<tool>     (HARNESS_URL defaults to http://127.0.0.1:8080/harness/)
    body: the tool's arguments as JSON
    reply: {"ok": true, "result": ...} or {"ok": false, "error": "..."}

This is the endpoint your own Telegram tools use, so the user's permission rules apply to every
call. Respect the user’s permissions. Use an eligible chat for all examples.

    import sys; sys.path.insert(0, "/home/hermes/.harness/plugins/tg-wrapped/scripts")
    from wrapped import harness
    harness("message_counts", {"chat": chat_id, "from": me, "since": "2026-01-01"})

First call each tool below once and print only the keys and types of what it returns, never message
text. Write the script against those shapes. If the script's home is not /home/hermes, use
`~/.harness/plugins/tg-wrapped/scripts`.

## Steps

Y is the year the user wants; by default the current year.

1. `my_profile` gives the user's id and username.
2. `list_chats` with limit 100, again with archived true, and once per folder from `list_folders`.
   Drop repeats by id. Keep each chat's id, title, type and unread count. Map the type to person,
   group, bot or channel. Discard Saved Messages before step 3.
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
   Keep each message's reactions on both sides, with `mine` true where the user is the one who
   reacted: that is how reactions given are counted.
   For the most frequent conversation and the most popular chat, also count the other side
   once per chat, with no text read: in a private chat `message_counts` with from set to that
   chat, in a supergroup `message_counts` with no filter minus the user's own count. Write it as
   one row with `"from_me": false` and that `count`, dated like the chat's first row.
5. `recent_calls`: for each answered call this year write
   `{"date": "...", "chat": "Name", "chat_type": "person", "call_duration": seconds}`.
   The longest call comes from these rows.
6. Channels read. For every channel from step 2 that is not the user's own (step 7), write

       {"channel": "Title", "posts": 412, "unread": 3}

   `posts` is how many posts the channel published in year Y, `unread` comes from `list_chats`.
   Get `posts` from `message_counts` with chat, since and until and no other filter. If that is
   unknown or does not follow the dates, use ids, which a channel hands out in order: the id of
   the newest post up to the end of Y (`read_messages` with date Y-12-31, limit 1) minus the id
   of the newest post before Y (date (Y-1)-12-31, limit 1; 0 if there is none). `batch` runs 10
   of these calls at once. Leave `posts` out if neither works. No post text is needed.
7. Your own posts. A channel is the user's own if `admin_log` with limit 1 answers without an
   error. Page each one through year Y with `read_messages` and write one row per post, up to
   3,000 posts:

       {"post": "Channel title", "date": "2026-05-02T10:00:00", "views": 5400, "reactions": 120, "comments": 14, "forwards": 9}

   Then `story_archive` with limit 100: for each story dated in Y write
   `{"story": true, "date": "2026-05-02", "views": 312}`.
8. Gifts. `profile_gifts` with limit 50: for each gift dated in Y write

       {"gift": "received", "date": "2026-03-08", "stars": 500, "from": "Name", "collectible": false}

   `stars_history` with direction outgoing, from_date Y-01-01 and until_date Y-12-31, 100 a page
   (offset: next_offset while more is true): for each transaction of kind gift write
   `{"gift": "sent", "date": "2026-03-08", "stars": 250, "to": "Name"}`.
9. `profile_photo` with no arguments. If it returns an image path, pass it as `--avatar`.
10. Run:

        tg-wrapped ~/tg-wrapped/messages.jsonl --year Y --handle @username --theme night --png --out ~/tg-wrapped/wrapped.html

    Times must be the user's local time. If the tools give UTC, add the user's offset.
11. The printed JSON has `detail_coverage`, the share of sent messages read in full. If it is
    below 1, tell the user that voice time, stickers, reactions, reply time and the 24-hour clock
    are based on that share. Mention any gaps in chat coverage.

Steps 6 to 8 only use tools that run without asking. Skip a step whose tool fails, and never call
a tool that asks the user to confirm. If the user attached an export, do steps 6 to 8 only, write
the rows to `~/tg-wrapped/extras.jsonl` and pass both files: `tg-wrapped EXPORT ~/tg-wrapped/extras.jsonl ...`.

## Message rows

| field | meaning |
|---|---|
| `date` | local time, `2026-03-01T14:22:05` |
| `chat`, `chat_type` | title, and person, group, bot or channel |
| `from_me` | true if the user sent it |
| `text` | message text |
| `media` | `voice_message`, `video_message` (round video), `sticker`, `animation` (GIF), `photo`, `video_file`, `file`, `poll` |
| `duration` | seconds, for voice and round video |
| `sticker_emoji` | the emoji a sticker stands for |
| `forwarded`, `edited`, `reply` | booleans |
| `reactions` | `[{"emoji": "🔥", "count": 3, "mine": false}]` |

Only `date`, `chat` and `from_me` are required. Leave out what a tool does not return.

## Rows for the rest of Telegram

They go in the same file, one per line, in any order.

| row | fields |
|---|---|
| `channel` | channel title; `posts` published in year Y; `unread` of them, or `read` if you know it |
| `post` | title of the user's own channel; `date`, `views`, `reactions`, `comments`, `forwards` |
| `story` | `true`; `date`, `views` |
| `gift` | `received` or `sent`; `date`, `stars`, `from` or `to`, `collectible` |

Posts read is `posts` minus `unread`, so it counts what the channel published this year and the
user has scrolled past, not what they read word for word.
