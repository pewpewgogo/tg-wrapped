# tg-wrapped

Your Telegram year on one card, drawn the way Telegram talks: the message count is a message,
the year is a voice note, your top sticker is a sticker, your top chats are a poll.

![Day and Night themes](docs/preview.png)

It reads a Telegram Desktop export on your own machine and writes a 1080x1920 PNG you can post
as a Story or drop in a chat. Nothing is uploaded. The cards above are made-up data.

## Get yours

**With [Dictator](https://github.com/TelegramMessenger/Dictator)**, Telegram's agent for macOS,
there is nothing to export. Send your AI Assistant one message:

```
Install this plugin: https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/main/dictator/tg-wrapped.md
```

Then send `/wrapped night`. The agent counts your year with its own Telegram tools, inside its
VM, and sends back the card. Reading messages has to be set to Allow in Dictator, or it will ask
for every chat.

**Without an agent**, from a Telegram Desktop export:

1. Install [Telegram Desktop](https://desktop.telegram.org) (the cross-platform app; the native
   macOS app cannot export). Settings > Advanced > Export Telegram data. Untick every media type
   and both channel boxes, choose JSON, export. A fresh login has to wait 24 hours or be
   confirmed from another device.
2. Run:

```bash
git clone https://github.com/pewpewgogo/tg-wrapped
python3 tg-wrapped/skills/tg-wrapped/scripts/wrapped.py ~/Downloads/Telegram\ Desktop/DataExport_* --theme night --png
```

Your username, profile picture and the year come from the export.

No Telegram at hand? Try it on made-up data:

```bash
cd tg-wrapped/skills/tg-wrapped/scripts
python3 make_demo.py demo/result.json && python3 wrapped.py demo --png
```

## What is on the card

| On the card | What it shows |
|---|---|
| Pinned message | Your persona for the year (see below) |
| Big bubble | Messages sent, how many chats, the daily average, and the top reactions you received |
| Voice message | The waveform is your year week by week; the unplayed tail is the part of the year still to come. Below it: voice notes sent and total time |
| Sticker | Your most-sent sticker and how many stickers you sent |
| Chips | Longest streak, how fast you answer, and the most notable of calls, video circles, forwards, GIFs, new chats or edits |
| Circle | A 24-hour clock of when you write, with your peak hour |
| Poll | Top chats by share of your messages, and your busiest day |

`wrapped.json` has the rest: reactions given, top emoji and words, links, photos, files, share of
Cyrillic vs Latin, longest message, messages by chat type.

## Options

| Option | |
|---|---|
| `--theme day\|night` | light or dark card |
| `--lang en\|ru` | card language |
| `--private` | replace chat names with "A friend", "A group chat" |
| `--year 2026` | default: the latest year in the data (in January, the year that just ended) |
| `--handle @you`, `--avatar me.jpg` | override what the export says |
| `--me "Your Name"` | needed for single-chat exports |
| `--png [path]`, `--scale 1.5` | write a PNG; 1.5 gives 1080x1920 |
| `--credit "text"` | the text typed into the message field at the bottom |

The input can be the export folder, its `result.json`, or a zip of either.

`--png` uses Playwright if it is installed, otherwise any Chrome, Chromium, Brave or Edge on the
machine (or the one in `TG_WRAPPED_CHROME`). Without a browser you still get `wrapped.html`, a
single self-contained file.

Exports over about 200 MB: `pip install ijson` and the script streams the file instead of
loading it.

## How the Dictator plugin installs

The link above is [`dictator/tg-wrapped.md`](dictator/tg-wrapped.md), a Dictator plugin: one
small Markdown file. Its setup downloads [`dictator/setup.sh`](dictator/setup.sh) from a fixed
commit and checks its SHA-256. That script installs `wrapped.py`, the fonts (each checked
against a pinned SHA-256) and a `tg-wrapped` command inside the agent's VM. Nothing is installed
on the Mac, and the plugin adds `/wrapped` to the AI Assistant chat.

- Without an export the agent follows
  [`references/collect.md`](skills/tg-wrapped/references/collect.md): exact day counts for every
  chat, then a full read of the busiest chats for voice time, stickers, reactions, reply time
  and the clock. If you attach a `result.json` instead (zip it if it is over 40 MB), it uses that.
- The VM needs internet for the install.
- The first card needs Chromium in the VM. If it is missing, the agent installs it and the VM
  restarts once; send `/wrapped night` again after that.
- By hand instead: save the file into `~/Library/Application Support/AgentHarness/plugins/` and
  send `/install tg-wrapped`.
- For a VM that cannot reach GitHub, build a self-contained plugin and install it by hand:
  `python3 tools/build_dictator_plugin.py --embed --out tg-wrapped.md`

## Other agents

The repo follows the [Agent Plugins 1.0](https://agent-plugins.org) layout (`plugin.json` plus
`skills/`), which [Hermes Agent](https://github.com/NousResearch/hermes-agent) can install.

```bash
# as a skill
hermes skills install pewpewgogo/tg-wrapped/skills/tg-wrapped

# or as a plugin
hermes plugins install pewpewgogo/tg-wrapped && hermes plugins enable tg-wrapped

# or by hand
cp -r skills/tg-wrapped ~/.hermes/skills/
```

Then: "make my Telegram Wrapped".

Agents that can read chat history from code can skip the export and feed the script a
`messages.jsonl` instead. The row format is in [SKILL.md](skills/tg-wrapped/SKILL.md); a row can
also be a day's tally (`"count": 37`) when only counts are available.

## Personas

| Persona | You get it when |
|---|---|
| Voice Note Podcaster | 8% or more of your messages are voice notes |
| Circle Director | 3% or more are video circles |
| Sticker Dealer | 12% or more are stickers |
| GIF Librarian | 6% or more are GIFs |
| Night Shift | 18% or more are sent between midnight and 5 am |
| Forward Machine | 15% or more are forwards |
| Note-to-Self Hoarder | 12% or more go to Saved Messages |
| Bot Whisperer | 25% or more go to bots |
| Essayist | you average 22 words a message |
| Speed Replier | your median reply takes 90 seconds or less |
| Reaction Magnet | you get a reaction on every second message |
| Group Chat Glue | 65% or more are in groups |
| DM Diplomat | 80% or more are in private chats |
| Always Online … Last Seen a Long Time Ago | none of the above; ranked by messages a day |

The strongest trait wins.

## How things are counted

- **Messages sent** is everything you sent, forwards and media included. Words, emoji, voice
  time and stickers leave forwards out: those were not yours.
- **Reply time** is the median time from a message that arrives after 15 quiet minutes to your
  first answer, in private chats. Answers that take over 12 hours are not counted, and the chip
  only appears with 30 or more samples.
- **Reactions received** are reactions on your messages, minus your own. **Reactions given** is a
  lower bound: the export lists only the latest few people per reaction.
- **Hours** are in the time zone of the computer that made the export.
- **New chats** needs an export that also holds earlier years.

## Privacy

The script opens no network connection. Fonts are embedded, the HTML has no external links, and
the PNG is rendered by a local headless browser. Chat names on the card are other people's
names: use `--private` before posting it anywhere public. `.gitignore` already keeps exports
and output out of the repo.

## Development

```bash
python3 -m unittest discover -s tests -v
```

Runs on Python 3.8 and later with no dependencies. To add a language, add an entry to `TEXT` and
`PLURAL` in `wrapped.py`.

After changing `wrapped.py` or the fonts, re-pin the Dictator plugin so it installs the new
files. Commit and push the change first, then:

```bash
python3 tools/build_dictator_plugin.py --setup $(git rev-parse HEAD)    # commit and push
python3 tools/build_dictator_plugin.py --plugin $(git rev-parse HEAD)   # commit and push
```

For a version bump, change `__version__` in `wrapped.py` and the version in `plugin.json` and
`SKILL.md` in that first commit.

## License

Code: MIT. Fonts: [Unbounded](https://github.com/googlefonts/unbounded) and
[Onest](https://github.com/simpals/onest), SIL Open Font License 1.1, bundled in
`skills/tg-wrapped/assets/fonts`.

This is an unofficial project and is not affiliated with Telegram.
