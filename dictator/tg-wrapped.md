---
id: tg-wrapped
name: Telegram Wrapped
summary: Turns a year of your Telegram into one shareable card. Runs in the VM, uploads nothing.
commands:
  wrapped: Make my Telegram Wrapped card. Read ~/.harness/plugins/tg-wrapped/GUIDE.md first and follow it. {args}
---

# Telegram Wrapped

`tg-wrapped` turns a Telegram export into one 1080x1920 card drawn as a chat: messages sent,
voice notes, top sticker, reactions, streak, a 24-hour clock, top chats and a persona. It runs
in this VM and sends nothing anywhere.

## Make the card

1. Get the export. The user attaches `result.json` from Telegram Desktop, or a .zip of it
   (attachments stop at 40 MB, so a bigger file has to be zipped). Save it with open_attachment.
   Never print the file or read it into the chat: the script does the counting.
   If they have no export, tell them how: Telegram Desktop (desktop.telegram.org, not the native
   macOS app), Settings > Advanced > Export Telegram data, format JSON, every media type off.
2. Ask which look they want, day or night, unless they said. Then run:

       tg-wrapped ~/uploads/result.json --theme night --png --out ~/tg-wrapped/wrapped.html

   It prints one JSON line: the year, the message count and the paths of wrapped.html,
   wrapped.json and wrapped.png. More options: `--lang ru`, `--year 2026`, `--handle @name`,
   `--private` (chat names become "A friend", "A group chat"), `--me "Their Name"` for an export
   of a single chat.
3. If `png` is null the VM has no browser. Call mcp__harness__install_packages with apt
   ["chromium", "fonts-noto-color-emoji"], tell the user the VM restarts, then run step 2 again.
4. Send ~/tg-wrapped/wrapped.png with send_file. Add two or three facts from wrapped.json that
   are not on the card (top words, reactions given, forwards, Cyrillic vs Latin).

## Without an export

Only if the user asks for it, and only if you can call your Telegram read tools from one script
(execute_code): page through this year's messages chat by chat and write one JSON object per
line to ~/tg-wrapped/messages.jsonl, then run `tg-wrapped ~/tg-wrapped/messages.jsonl ...`.
Fields: date (local, 2026-03-01T14:22:05), chat, chat_type (person, group, bot, channel, saved),
from_me, text, media (voice_message, video_message, sticker, animation, photo, file), duration,
sticker_emoji, forwarded, edited, reactions ([{"emoji": "x", "count": 3, "mine": false}]).
Only date, chat and from_me are required. Message text goes to the file, never to the chat.

## Rules

- Chat names on the card are other people's names. Before the card goes anywhere but this chat,
  ask the user and offer `--private`.
- Keep the export, the JSONL and wrapped.json in the VM. Do not upload them or paste from them.

## Setup

```bash setup
D="$HOME/.harness/plugins/tg-wrapped"
mkdir -p "$D"
curl -fsSL --max-time 90 "https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/f2388d4c944c0b66fcc9e922530aa9f21d647aa2/dictator/setup.sh" -o "$D/install.sh" || { echo "tg-wrapped: download failed. Is the VM online?"; exit 1; }
echo "0343ac7c05019c20a950f47a546127f781feca6dc18d78341924c9c4d53559e8  $D/install.sh" | sha256sum -c --quiet - || { echo "tg-wrapped: install.sh does not match its checksum"; exit 1; }
bash "$D/install.sh"
```
