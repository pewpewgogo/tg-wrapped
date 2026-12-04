---
id: tg-wrapped
name: Telegram Wrapped
summary: Turns a year of your Telegram into one shareable card. Runs in the VM, uploads nothing.
commands:
  wrapped: Make my Telegram Wrapped card. Read ~/.harness/plugins/tg-wrapped/GUIDE.md first and follow it. {args}
---

# Telegram Wrapped

`tg-wrapped` turns a year of the user's Telegram into one 1080x1920 card drawn as a chat:
messages sent, voice notes, top sticker, reactions, streak, a 24-hour clock, top chats and a
persona. It runs in this VM and sends nothing anywhere.

## Make the card

1. Get the messages.
   - If the user attached `result.json` from a Telegram Desktop export, or a .zip of it, save it
     with open_attachment and use that path as INPUT.
   - Otherwise collect them yourself with your Telegram tools: read
     ~/.harness/plugins/tg-wrapped/references/collect.md and follow it exactly. INPUT is then
     ~/tg-wrapped/messages.jsonl. Do not ask the user for an export.
   Never print messages or read them into the chat: scripts do the reading and counting.
2. Ask which look they want, day or night, unless they said. Then run:

       tg-wrapped INPUT --theme night --png --out ~/tg-wrapped/wrapped.html

   It prints one JSON line: the year, the message count and the paths of wrapped.html,
   wrapped.json and wrapped.png. More options: `--lang ru`, `--year 2026`, `--handle @name`,
   `--avatar photo.jpg`, `--private` (chat names become "A friend", "A group chat").
3. If `png` is null the VM has no browser. Call mcp__harness__install_packages with apt
   ["chromium", "fonts-noto-color-emoji"], tell the user the VM restarts, then run step 2 again.
4. Send ~/tg-wrapped/wrapped.png with send_file. Add two or three facts from wrapped.json that
   are not on the card (top words, reactions given, forwards, Cyrillic vs Latin).

## Rules

- Chat names on the card are other people's names. Before the card goes anywhere but this chat,
  ask the user and offer `--private`.
- Keep the export, the JSONL and wrapped.json in the VM. Do not upload them or paste from them.

## Setup

```bash setup
D="$HOME/.harness/plugins/tg-wrapped"
mkdir -p "$D"
curl -fsSL --max-time 90 "https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/73c8277785f22723a15a6f302942a3b98516874f/dictator/setup.sh" -o "$D/install.sh" || { echo "tg-wrapped: download failed. Is the VM online?"; exit 1; }
echo "7f2ed8e222cfaaa1aa5ac53fae0401520f570af993fce826a143a6942ed8f9cc  $D/install.sh" | sha256sum -c --quiet - || { echo "tg-wrapped: install.sh does not match its checksum"; exit 1; }
bash "$D/install.sh"
```
