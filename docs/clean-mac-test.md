# What a test from a clean Mac taught us

On 20 December 2026 we removed Dictator and all its data from a Mac that had Telegram from the App Store,
and followed the [README](../README.md) as a newcomer would. We timed each step, tried five models through
OpenRouter and fixed what broke in plugin 0.5.1 ([PR #7](https://github.com/pewpewgogo/tg-wrapped/pull/7)).
It was one Mac and one test account, so take the numbers as a rough guide.

Setup: macOS 27 on Apple silicon, Dictator 1.0 (5055), Telegram for macOS 13.5, plugin 0.5.0 and then 0.5.1.

## In short

- **What works:** Telegram from macos.telegram.org, Dictator, and Muse Ember 1.1 on OpenRouter. The plugin
  installs in 25 s, a year already counted opens in 8 s, and the whole path costs about 3 cents.
- **The costliest mistake was the model.** GPT Chat Latest, picked in Telegram's model menu, refused to install
  for five messages and spent $1–3 on nothing. Telegram's menu has no cheap models: choose one in Dictator.
- **Telegram sets the speed, not the model.** The model takes 2–3% of a count. A fresh year was about
  14 minutes of Telegram calls on the test account.
- **A count must not outlive the agent's turn.** Dictator pauses a program that a finished turn leaves running,
  and Telegram's approval cards wait where nobody may look. Most of the bugs we fixed sat here.

## The path, step by step

1. **Dictator.** From [macos.telegram.org/dictator](https://macos.telegram.org/dictator): 33.7 MB in 1.3 s,
   dragged to Applications. On first launch macOS asks to open an app from the internet. Dictator then
   downloads its virtual machine and unpacks it in 71 s.
2. **Telegram.** Dictator refuses the App Store's Telegram 13.3 ("doesn't support Dictator") and links to
   [macos.telegram.org](https://macos.telegram.org). Telegram 13.5: 231 MB in 7.2 s. Finder asks whether to
   replace the older Telegram, and **Keep Both** leaves two identical icons, "Telegram" and "Telegram 2". The
   site's version keeps its data apart from the App Store's, so someone coming from the App Store logs in
   again either way.
3. **Connect.** **Connect** in Dictator, then **Connect** on Telegram's "Connect Dictator" sheet. Pairing takes
   seconds.
4. **Model.** Dictator opens **Model** and asks for an OpenRouter key. It remembered OpenRouter as chosen even
   after its data and Keychain item were deleted. A new key starts on Claude Sonnet 5.5. By default the agent
   has internet access and runs commands without asking.
5. **Wait for the agent.** Here it took 29 minutes from the first launch. The virtual machine's health check
   failed six times with "install out of sync (ffmpeg, node, npm, pnpm, ripgrep)". Dictator reset it to its
   clean snapshot twice and gave up once before trying again. The Mac was busy with unrelated work at full CPU,
   and the agent was ready four minutes after that stopped. We can't tell how much of the wait the load caused.
6. **Install the plugin.** The README's install line in **AI Assistant**: 25 s with Muse Ember, no cards.
7. **Count.** `/wrapped` shows the year card in 4–7 s, and a year already counted opens in 4–8 s. A fresh year
   took about 14 minutes of collecting on the test account, and 0.5.0 stood another 15 on the sticker cards:
   see [Where the time goes](#where-the-time-goes). Telegram's cards come during the count, so keep the AI
   Assistant chat in sight.
8. **Share.** Two buttons on the last page put a picture into the chat in 0.3 s. Nothing is posted: see
   [The Story picture](#the-story-picture).

## Models

Prices are OpenRouter's on 20 December, in dollars per million input and output tokens. Costs are estimates:
see [What it costs](#what-it-costs).

| Model | $/M in, out | Install | Recap | Cost | Verdict |
| --- | --- | --- | --- | --- | --- |
| Muse Ember 1.1 | 0.07, 0.35 | 25 s, 8 requests. Downloads, saves and installs as told, even when Dictator offers a shortcut | Year card in 5 s, a counted year in 8 s. With 0.5.1 it held its turn through both cards and the recap came by itself | ≈ $0.03 for the whole path | Recommended |
| Claude Haiku 5.5 | 0.10, 0.50 | 17 s with the explicit line. With the short one it ran the setup itself, and Dictator never registered the plugin | Year card in 7 s. On 0.5.0 it called the count stalled at the cards and stopped watching. On 0.5.2 it stopped after a card. On 0.5.3 it held its turn through both cards | ≈ $0.16 for 54 requests | Works |
| GLM 5.3 Flash | 0.042, 0.184 | 28 s, 9 requests. Next to a paused program it took Dictator's shortcut | Year card in 4 s, then it sent the recap three times without a word | ≈ $0.02 | No |
| Qwen4 35B A3B | 0.02, 0.15 | Called the link a prompt injection. Told "yes, it's me", it installed in 96 s with tool errors | Not reached: it filled the chat with 135,000 characters of its own reasoning | ≈ $0.17 | No |
| GPT Chat Latest | 5, 30 | Refused five times ("needs a security review"), then lost the context. Never installed | Not reached | ≈ $1–3 | No |

Replies under the recap came in English to questions asked in Russian: the agent passed on the plugin's
English `say`.

## What it costs

Dictator's usage counts requests, not tokens. Its journal, `~/Library/Application Support/AgentHarness/journal.log`,
logs the size of each request and reply:

```text
[llm] request #N → chat/completions (X bytes)
[llm] ← 200 Y bytes in Zs
```

We took tokens as bytes ÷ 4 and priced them by the model. The real bill is on
[openrouter.ai/activity](https://openrouter.ai/activity). Two things stand out:

- **Input dominates.** Each request carries the conversation and the tool list: 35–54 KB a request for Muse,
  up to 176 KB for Qwen. A cheap output price doesn't help a model that reads a lot.
- **A refusal costs as much as a success.** GPT Chat Latest's five refusals took 25 requests and about
  230,000 input tokens: 30 to 100 times the whole Muse path.

## Where the time goes

Dictator's journal times every model request and every Telegram call. The model is a small part of any run,
and a count spends its time in Telegram.

| Run | Total | Model | The rest |
| --- | --- | --- | --- |
| A fresh year's count (Haiku, 0.5.0) | 28.9 min | 0.7 min (2.5%) | 14 min collecting from Telegram, 15 min standing on the sticker cards |
| A year's count resumed from saved progress (Muse, 0.5.1) | 9.9 min | 0.2 min (2%) | 8.5 min of Telegram calls, 1.3 min of the plugin's own pauses |
| Plugin install (Muse) | 26 s | 8 s | Downloading, checking and installing in the virtual machine, and Dictator's snapshots |
| `/wrapped` to the year card | 4.5 s | 1.7 s | The profile and sending the card |
| A counted year to the recap | 8.5 s | 1.4 s | 4.6 s checking in Telegram that the counts are fresh |

- **The model's time overlaps the count.** The count runs in the background: the agent starts it and asks for
  its status every minute or two, so the model's minute or less runs alongside the collecting.
- **Telegram's time is counting and reading.** The plugin counts each chat's messages and reads history page
  by page, thousands of calls for a year. Telegram's search sometimes answers "try again in a minute", and the
  plugin waits.
- **0.5.0 lost half its time on cards.** The count stood still for 15 minutes while the sticker card was asked
  again and again. In 0.5.1 a card holds the count only until the person taps it.
- **A faster model won't make the count faster.** The model sets the cost and whether the recap arrives. The
  account's size and Telegram set the speed.

## Bugs we fixed in 0.5.1

| What people saw | Cause | Fix |
| --- | --- | --- |
| The count stood still under a pile of cards, Allow did nothing, and the agent said it had stalled | A call that Telegram shows a card for timed out after 75 s and was retried, while the card waits 3 minutes. Each retry added a card, and an Allow answered a call already given up. The agent couldn't see the cards and saw no progress | Such calls wait the card out and aren't retried when it goes unanswered. `status` says `asking` in the user's language, and `status --wait` returns as a card comes, once per kind per run (ee884b6) |
| The assistant said "allow the card" and stopped. The count paused and no recap came | The guide said to tell the user an `asking` once. Muse read that as "answer and stop", and Dictator pauses programs a finished turn leaves running | The guide says to write it and go on with `next` in the same turn (79c7bff) |
| The big count ended in "…" on the recap and on both share pictures | Loom can't measure text, so the template estimates it. Digits were counted at 0.64 em, and SF Pro Bold draws 0, 6, 8 and 9 at 0.66 | Digits are 0.68 em and `%` is 0.9. A test checks the estimate against measured glyphs (e5a017e) |
| After "installing", `/wrapped` asked for an export | With the short install line, Haiku ran the setup block in the terminal itself. Dictator never registered the plugin, so `/wrapped` reached the model as plain text | The README's line names each step: curl, `create_plugin`, `install_plugin` (529db2f) |
| A newcomer couldn't connect Telegram | Dictator doesn't support the App Store's Telegram 13.3 | The README sends people to macos.telegram.org (529db2f) |

## Fixed in 0.5.3

| What people saw | Cause | Fix |
| --- | --- | --- |
| Haiku wrote a card's words and ended its turn ten minutes into a count. After **Allow** on "Keep the programs…" the count finished, but no recap came until a second `/wrapped` | Only `start` and `status --wait`, which the agent runs, sent the recap. Once the turn was over, nobody ran them | The count sends its own recap as it ends, once, and notes it in its log. `start` and `status --wait` say what it sent, and send it only when the count died without sending. The guide says the count waits for the user's tap, not the agent (b9e77ba) |

## Dictator and Telegram: what to know

- **Telegram's model menu lists only expensive models:** GPT Chat Latest, Claude Sonnet 5.5, Claude Opus 5.5
  and GPT 5. Choose a cheap one in Dictator: open **Model**, click **Model** and search. The choice applies to
  every chat. After a switch, the OpenRouter row may still show the old model as "In use".
- **Approval cards wait about 3 minutes and show only in the AI Assistant chat.** When Telegram was out of
  sight (Stage Manager had moved it aside), a card expired unseen.
- **Dictator pauses what a turn leaves running.** If the agent has read other people's messages and its turn
  ends with a program running, Dictator asks "Keep the programs the agent left running?". With no answer in
  about 2 minutes they stay paused, and Dictator stops them 30 minutes later.
- **A paused program pulls the plugin's cards into its own chat.** The plugin's calls to Dictator carry no
  chat. While a program from an older chat is paused, a new chat's approvals and widgets appear in the old
  one. The new chat shows nothing, and the model still says "pick the year on the card". Answer in the old
  chat, or wait the 30 minutes out.
- **Dictator learns shortcuts.** After a few installs it offers the model `install_plugin` straight away,
  without the download. That reinstalls the copy Dictator keeps, so an update installs the old version. GLM
  took the shortcut and Muse didn't. The README tells people to ask for the download when it was skipped.
- **"Keep the agent's change?"** appears after an install when the chat had read other people's messages
  before it. **Allow** keeps the plugin; otherwise Dictator puts the files back.
- **@Stickers statistics ask before every message:** `/packtop 5`, then three messages for each of up to
  five packs, so up to 16 cards. **Cancel** on the first skips sticker statistics, and the count asks no more.
- **The assistant's history lives in Telegram.** Deleting Dictator's data leaves the old AI Assistant chats
  in place.

## The Story picture

The recap's last page has two buttons, and neither posts anything:

| Button | Picture | Where it goes |
| --- | --- | --- |
| **For a Story** | 9:16, 1080 × 1920 px | A photo in the AI Assistant chat, in 0.3 s |
| **Send to chat** | 16:9, 1200 × 676 px | A photo in the same chat, in 0.1 s |

Both show the profile photo, first name and username, the period in a pill, messages sent and the totals for
people, groups, bots and channel posts, each with the emoji of its Telegram folder, and "by @gramnews" in the
bottom right corner. Chat names, rankings and other people's photos stay out.

To post the Story, the person saves the 9:16 photo and adds it in Telegram's own story editor. On a phone,
for example: open the photo in the AI Assistant chat, save it, then pick it for a new Story. We haven't tested
this end to end. Either picture can also be forwarded.

The plugin doesn't post for the person. Dictator's `post_story` publishes without opening the editor, and a
`tg://` link doesn't open the editor from Dictator either. A recap shouldn't go public before its owner has
seen it in the editor.

Dictator's `preview_widget` lays a widget out 200 to 600 points wide, as asked, and draws two pixels a point.
Since 0.5.2 the plugin asks for 540 points for a Story (1080 × 1920, as sharp as a phone shows it) and 600 for
the chat picture (1200 × 676). Until then both came 360 points wide: 720 × 1280, which phones stretch and
soften, and 720 × 406. A Dictator that refuses the width still gets those.

## Lessons

For anyone shipping a Dictator plugin:

1. **Test the exact path you recommend, on a clean Mac.** The README's line, the App Store's Telegram and the
   model in Telegram's menu each broke it, and none of them showed up on our development setup.
2. **Name the tools in the install line.** "Install this plugin: <link>" let one model run the setup itself,
   and Dictator never learned of the plugin. "Download … with curl, save its text with create_plugin, then
   install it with install_plugin" worked on the first message.
3. **Treat the model as part of the product.** On each model you recommend, try the install, a counted recap
   and a fresh count, and price the run. Read what the model writes, not only whether the recap came. The
   model Telegram offered first cost 30 to 100 times the whole working path and installed nothing.
4. **Keep the agent's turn alive while your program runs.** Dictator pauses what a finished turn leaves
   running. Return from `status` as soon as there is something to tell the user, and tell the model to go on
   in the same turn: "tell the user" alone reads as "answer and stop". Don't count on it either: on 0.5.2
   Haiku still stopped after a card. A program that can outlive the turn should deliver its result itself.
5. **Never give up on a call sooner than Telegram's card does.** A 75 s timeout with retries, against a
   3-minute card, stacked seven cards for one call.
6. **Make waiting visible.** The agent can't see Telegram's cards. When the program says nothing, the agent
   decides it is stuck.
7. **Check text against the font.** Loom can't measure text, and an estimate 0.02 em short cut the most
   important number on the recap.
8. **Test in a fresh chat with nothing paused.** A paused program in an older chat pulls the new chat's cards
   to itself.
9. **Drive the interface with real clicks, and watch for every kind of card.** A background accessibility
   press marked a Loom button as pressed without sending its message. Our test watcher waited for Telegram's
   cards and missed Dictator's.
10. **Run the whole test suite before every push.** We pushed once before it finished, and it was red.
11. **Keep the tester's data out of a public repo.** No names and no counts from the test account, in files
    or in commit messages. Keep notes with real data somewhere else.
12. **Check a layout in Dictator's own render.** An HTML stand-in put our credit in the corner. Loom ignores a
    frame's alignment for text, and in the real picture the credit sat at the left, over the count.

## Still open

- Reply in the language the user writes in.
- Ask @Stickers fewer times, or let people choose sticker statistics before the count.
- Let the count send the recap when it ends, even after the agent's turn. The plugin's calls to Dictator would
  have to carry the chat first, or the recap can land in another chat.
- For Dictator: plugin calls that carry their chat, shortcuts that keep "download first", cheap models in
  Telegram's model menu, tokens in the usage count, a fresh "In use" label after a model switch, and a look at
  the first-start health-check loop.
