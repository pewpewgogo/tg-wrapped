---
id: tg-wrapped
name: Telegram Wrapped
summary: Turns a year of your Telegram into one shareable card. Runs in the VM, uploads nothing.
commands:
  wrapped: Make my Telegram Wrapped card. Read ~/.harness/plugins/tg-wrapped/GUIDE.md first and follow it. {args}
---

# Telegram Wrapped

`tg-wrapped` turns a year of the user's Telegram into 1080x1920 cards drawn as a chat. Everyone
gets the basic card: messages sent, reactions, voice notes, top sticker, streak, reply time,
longest call, a 24-hour clock, the most frequent conversation, the most popular chat and a
persona. Up to five more are drawn only when the user has the data: channels, calls, gifts, bots
and posts in their own channel. It runs in this VM and sends nothing anywhere.

## Make the card

1. Ask which look they want, day or night, unless they said.
2. Collect the year. Run this in the terminal:

       tg-wrapped collect

   It calls your Telegram tools from code and writes ~/tg-wrapped/messages.jsonl. Messages go
   from Telegram straight to that file: nothing is printed and nothing passes through you. Each
   run works for about 2.5 minutes and prints one JSON line. While it says "done": false, run
   the same command again (it continues where it stopped; 12 runs at most). Tell the user it
   takes a few minutes. Reading messages must be set to Allow, otherwise every call asks.
   Options: `--year 2025` for another year, `--tz Europe/London` only if the user told you their
   time zone (without it the command works the zone out by itself).
   - If the user attached `result.json` from a Telegram Desktop export, or a .zip of it, save it
     with open_attachment and use that path as INPUT in step 3 instead.
   - If the command fails or counts nothing, read
     ~/.harness/plugins/tg-wrapped/references/collect.md and collect by hand as it says.
   Do not ask the user for an export, and do not write your own collection script first.
3. Draw the card (INPUT is ~/tg-wrapped/messages.jsonl):

       tg-wrapped INPUT --theme night --png --out ~/tg-wrapped/wrapped.html

   It prints one JSON line. `cards` lists every card it drew, the basic one first, each with
   its `png`. The handle and profile photo are picked up by themselves. The look of the set
   is picked at random from four: `chat`, `stickers`, `wire`, `plane`. If the user names one, or
   asks for a different one, add `--style NAME`. More options: `--lang ru`, `--year 2026`,
   `--private`, `--cards basic` for the first card only.
4. If `png` is null the VM has no browser. Call mcp__harness__install_packages with apt
   ["chromium", "fonts-noto-color-emoji"], tell the user the VM restarts, then run step 3 again.
5. Send every png listed in `cards` with send_file, the basic one first, exactly as they were
   drawn. Add two or three facts from wrapped.json that are not on the cards (top words, top
   emoji), and say what share of messages was read in full if `detail_coverage` is below 1.

## Rules

- This is the user's own card, sent to them in their own chat. Keep the real chat names on it.
  Use `--private` only when the user asks for it.
- Never edit the html, rename labels, hide numbers or draw your own version of a card. If
  something is missing or partial, say so in your message, not on the card.
- Keep the export, the JSONL and wrapped.json in the VM. Do not upload them or paste from them.

## Setup

```bash setup
D="$HOME/.harness/plugins/tg-wrapped"
mkdir -p "$D"
curl -fsSL --max-time 90 "https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/1f222cc0704e4887d561bef02430a2238cc666f6/dictator/setup.sh" -o "$D/install.sh" || { echo "tg-wrapped: download failed. Is the VM online?"; exit 1; }
echo "040a2d45285212647507704202bb4facb9a3d16284dbb6b36e6af6743887b1af  $D/install.sh" | sha256sum -c --quiet - || { echo "tg-wrapped: install.sh does not match its checksum"; exit 1; }
bash "$D/install.sh"
```
