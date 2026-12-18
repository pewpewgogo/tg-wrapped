---
id: tg-wrapped
name: Telegram Wrapped
summary: Your Telegram year, or all of it, as a live recap in the chat, with posters for Stories. Runs in the VM, uploads nothing.
commands:
  wrapped: Make my Telegram Recap. Read ~/.harness/plugins/tg-wrapped/GUIDE.md first and follow it. {args}
---

# Telegram Recap

`tg-wrapped` counts the user's Telegram messages in the VM and shows them as a live recap widget.
LANG is ru or en: the language of the words the user adds to /wrapped or writes, or the one you
know they prefer. Reply only where this guide says to.

1. Count: `tg-wrapped start --fast --lang LANG` counts this year; add `--year Y` for a year Y they name,
   or `--all` for all time ("за всё время"). If you can't tell LANG, leave `--lang` out: Telegram's
   own is used. Run it as a plain command, not in the background: it waits up to 2.5 minutes (a
   background job wakes nobody when it ends). Then run the `next` it prints, as written (a command,
   or a tool and its arguments), and the `next` that one prints, until one prints none, in this
   same turn; nothing else. Each also takes up to 2.5 minutes. While it counts (`running`, next
   `tg-wrapped status --wait`), say one short line: the first count takes 2 to 15 minutes, several
   of them in a row. If Dictator asks to keep the program running or to read messages, ask the user
   to press Allow. On the way it asks for the user's bots (one card) and asks @Stickers for their
   sticker sets' numbers by message: Dictator shows a card for each, the user allows them or not.
   On an `error`, or `incomplete` above 0, say so and run the same start again: it goes on from
   where it stopped.
2. The last one prints `say`: the recap is in this chat already. Don't send it again or edit its
   widget.loom. Reply with the `say`, as is, and nothing after it: not NO_REPLY.
3. To share, use the requested LANG (RU means ru). Stories: `tg-wrapped widget --poster story --lang LANG`, with
   `--year Y` for a year's count (its `run` is fast-Y), then preview_widget
   {"name": "tg-recap-story"} and post_story its png. A chat: ask which, then the same with
   `--poster card`, preview_widget {"name": "tg-recap-card"} and send_file it there.

## Only when the user asks

- The PNG card, when they ask for a card or name day, night or a look (chat, stickers, wire,
  plane): after step 1, `tg-wrapped card --year Y --lang LANG --theme night --png` (Y and LANG
  as counted; all time: no `--year`; ask day or night unless named; `--style NAME` for
  a look; `--private` hides names, only when asked). If it prints `png` null, call
  mcp__harness__install_packages with apt ["chromium", "fonts-noto-color-emoji"], say the VM
  restarts, then run it again. Never pip or npm. Send the png with send_file, as drawn.
- Full mode (hours, words, streaks; it reads every message, so it takes hours):
  `tg-wrapped start --year Y --lang LANG` goes on in the background: say so, don't wait. Once
  `tg-wrapped status` shows it `finished`, `tg-wrapped ~/tg-wrapped/messages-Y.jsonl --year Y
  --lang LANG --png --out ~/tg-wrapped/wrapped-Y.html`, and send every png in `cards`.
- An attached Telegram Desktop `result.json` or .zip: save it with open_attachment, draw from it.

If a run fails or counts nothing, follow ~/.harness/plugins/tg-wrapped/references/collect.md.

## Rules

- What it draws is the user's own: keep real chat names. Never edit it or draw your own; say
  what is missing in your message. Do not ask for an export or write your own collector.

## Setup

```bash setup
D="$HOME/.harness/plugins/tg-wrapped"
mkdir -p "$D"
curl -fsSL --max-time 90 "https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/250210528daf83756a33bcf0e9a9363c5baa6db6/dictator/setup.sh" -o "$D/install.sh" || { echo "tg-wrapped: download failed. Is the VM online?"; exit 1; }
echo "5e14668cb4aa975ea15df97b83e74ddfb3e4bb760b7e5afffff391255965a365  $D/install.sh" | sha256sum -c --quiet - || { echo "tg-wrapped: install.sh does not match its checksum"; exit 1; }
bash "$D/install.sh"
```
