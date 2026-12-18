# tg-wrapped

Your Telegram year, counted on your own machine. In [Dictator](https://github.com/TelegramMessenger/Dictator)'s
AI Assistant chat, the Paper Blue recap opens on your message count. Tap or swipe through up to
eight pages. Switch between English and Russian at any time.

![Paper Blue design preview of all eight pages with fictional data](docs/recap.png)

It also draws your year in cards, the way Telegram talks: the message count is a message,
the year is a voice note, your top sticker is a sticker, your top chats are a poll.

![Day and Night themes](docs/preview.png)

Everyone gets the basic card. Five more are drawn only if your year has something to put on
them: channels you read, calls, gifts, bots, and posts in your own channel.

![Channels, calls, gifts, bots and posts cards](docs/cards.png)

The set comes in one of four looks, picked at random each time: Telegram's own chat, a sheet
of die-cut stickers, a teleprinter telegram glued to its form, and the flight log of a paper
plane. `--style chat|stickers|wire|plane` fixes one; in Dictator, say `/wrapped night wire`.

![The four looks](docs/looks.png)

It runs on your own machine and writes 1080x1920 PNGs you can post as Stories or drop in a chat.
Nothing is uploaded. The pictures above are made-up data.

## Get yours

**With [Dictator](https://github.com/TelegramMessenger/Dictator)**, Telegram's agent for macOS,
there is nothing to export. Send your AI Assistant one message:

```
Install this plugin: https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/main/dictator/tg-wrapped.md
```

Then send `/wrapped`, `/wrapped all time` or `/wrapped 2025`. Telegram counts each chat on its
side. The recap skips pages without data. Personal avatars are illustrations and group avatars
use initials. No profile photos are loaded for the widget.

The last page lets you replay the recap or share a 9:16 Story or a 16:9 chat card. Both include
your first name, period, message count and totals for people, groups, bots and channel posts.
Chat names and rankings stay in your private recap.

- **Cards**: the PNG cards above, in one of the four looks. `/wrapped card`, `/wrapped night wire`
- **Full**: every card, with hours, words, streaks, calls and gifts. It reads your messages, so
  it takes hours; you can leave it running. `/wrapped full`, `/wrapped 2024 full`

A slow network or a busy Telegram is waited out. If a count stops anyway, ask again: it goes on
from where it stopped. A count is kept for 12 hours: asked again within them, the recap comes at
once; after that, it is counted anew.

Everything is counted with Dictator's own Telegram tools, inside its VM, on your Mac. Reading
messages has to be set to Allow in Dictator, or it will ask for every chat.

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
python3 make_demo.py demo/result.json && python3 wrapped.py demo demo/extras.jsonl --png
```

## What is on the card

| On the card | What it shows |
|---|---|
| Pinned message | Your persona for the year (see below) |
| Big bubble | Messages sent, how many chats, the daily average, the top reactions you received and how many you gave |
| Voice message | The waveform is your year week by week; the unplayed tail is the part of the year still to come. Below it: voice notes sent and total time |
| Sticker | Your most-sent sticker and how many stickers you sent |
| Chips | Longest streak, how fast you answer, your longest call, and the most notable of video circles, forwards, GIFs, new chats or edits |
| Circle | A 24-hour clock of when you write, with your peak hour |
| Service chips | Channels you follow and posts read, your own posts and their views, gifts received and sent |
| Poll | Top chats by share of your messages, with the most frequent conversation and the most popular chat marked, and your busiest day |

### The other cards

| Card | Drawn when | What it shows |
|---|---|---|
| Channels | you follow 3 or more channels | Posts read, the share of what was published, your most read channels with what is still unread |
| Calls | 5 calls or 30 minutes | Time on calls, incoming, outgoing and missed, the longest call, who you talked to most |
| Gifts | 2 or more gifts | Gifts received and their Stars, the biggest ones, what you sent |
| Bots | 100 messages to bots, or 5% of your messages | Messages to bots, your most used bots as an inline keyboard, top commands |
| Posts | 3 posts in your own channels, or 5 stories | Posts by month, views, reactions, comments, shares, the best post, stories |

`--cards basic` draws only the first one. `--private` hides every name on all of them.

`wrapped.json` has the rest: top channels read, best post, stories, Stars in gifts, top emoji and words, links, photos, files, share of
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

- Without an export the agent runs `tg-wrapped start`, which counts this year, the year you name
  or all time in the background by calling Dictator's Telegram tools from code inside the VM, and
  waits for it in the chat. The recap is in the language you write in, else in Telegram's. For
  the recap Telegram counts your messages in each chat on its side, and only this year's part of
  private chats is read. The full set reads every
  chat of the year for voice time, stickers, reactions, reply time and the clock, then calls,
  channels, your own posts, stories and gifts. A run that stops continues where it stopped, and
  each Telegram account keeps its own files. Messages go from Telegram to a file in the VM and
  never through the model. If the command
  cannot read what the tools return, the agent falls back to
  [`references/collect.md`](skills/tg-wrapped/references/collect.md). If you attach a
  `result.json` instead (zip it if it is over 40 MB), it uses that.
- The VM needs internet for the install.
- The recap and its posters need nothing more: Dictator draws them. The PNG cards need Chromium
  in the VM; the first card installs it and the VM restarts once, so send `/wrapped card` again.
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
| Channel Surfer | you read twice as many channel posts as you send messages |
| Channel Author | you published 100 or more posts in your own channels |
| Gift Exchange | 25 or more gifts given and received |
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
- **Most frequent conversation** is the person you exchanged messages with on the most days.
  **Most popular chat** is the group with the most messages from everyone, yours included.
- **Longest call** is the longest single answered call in your call history.
- **Posts read** is what the channels you follow published this year minus what is still unread,
  so it counts posts you scrolled past, not posts you read word for word. Albums count once per
  photo.
- **Own posts** are posts in channels where you are an admin.
- **Gifts received** are the ones on your profile (Telegram lists up to 50); **gifts sent** come
  from your Stars history.
- **Hours** are in the time zone of the computer that made the export. In Dictator the collector
  works out your offset by asking Telegram where your days end, month by month.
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
