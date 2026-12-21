---
id: tg-wrapped
name: Telegram Wrapped
summary: Your Telegram year or all-time recap in one interactive Paper Blue widget. Pictures of the summary for a Story or a chat.
commands:
  wrapped: Make my Telegram Recap. Read ~/.harness/plugins/tg-wrapped/GUIDE.md first and follow it. {args}
---

# Telegram Recap

For /wrapped or a recap request, start the Paper Blue recap in step 1. Never ask for a theme.
If the user only asked to install or update, stop after setup.
Never read or count Saved Messages. Never ask for access to them, even on retries.
LANG is ru or en: the language of the words the user adds to /wrapped or writes, or the one you
know they prefer. Reply only where this guide says to.

1. Run `tg-wrapped start --fast --lang LANG`. Add `--year Y` for a specific year
   or `--all` for all time ("за всё время"). Omit `--lang` to use Telegram’s language.
   With neither, it prints `asked`: a card asks the user which year. Reply with its `reply`
   and stop; a tap comes back as their message with the command to run
   ("Recap 2025: tg-wrapped recap 2025").
   Run it as a plain command, not in the background: it waits up to 2.5 minutes.
   Then run the `next` it prints, as written (a command or a tool with arguments).
   Follow each `next` in the same turn until the result has none.
   While `running` with next `tg-wrapped status --wait`, say once that the first count
   can take 2 to 15 minutes. If Dictator asks to keep the program running or read messages,
   explain that Allow lets it continue. Write an `asking` to the user as is, once, and go on with its
   `next` at once: the count waits for their tap, you don't.
   On an `error`, or `incomplete` above 0, say so and run the same start again: it goes on from
   where it stopped.
2. The last one prints `say`: the recap is in this chat already. Don't send it again or edit its
   widget.loom. Reply with the `say`, as is, and nothing after it: not NO_REPLY.
3. The recap's share buttons work by themselves: nothing to run. Only when the user asks in words,
   or an older recap's tap comes as a message with its command: `tg-wrapped share story Y LANG`
   (a Story) or `tg-wrapped share chat Y LANG`, Y a year or all. Run it, its `next`
   (preview_widget draws the poster), then its `then`: send_file the png here. The user posts
   Stories in Telegram's own editor.

## Only when the user asks

- For an explicitly requested PNG card, after step 1 run
  `tg-wrapped card --year Y --lang LANG --png`. Omit `--year` for all time.
  Only add `--theme day`, `--theme night`, `--style NAME` or `--private` if requested.
  If it prints `png` null, call mcp__harness__install_packages with apt
  ["chromium", "fonts-noto-color-emoji"], say the VM restarts, then run it again.
  Never pip or npm. Send the png with send_file, as drawn.
- Full mode reads eligible chats for activity by hour, words and streaks. It can take hours.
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
curl -fsSL --max-time 90 "https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/c079a183636b5afa0c3f9dac2689c399200b6f0b/dictator/setup.sh" -o "$D/install.sh" || { echo "tg-wrapped: download failed. Is the VM online?"; exit 1; }
echo "3d5ac6651214518eec6daac2407631633dc94cc4f584b4006af2904cf5a45130  $D/install.sh" | sha256sum -c --quiet - || { echo "tg-wrapped: install.sh does not match its checksum"; exit 1; }
bash "$D/install.sh"
```
