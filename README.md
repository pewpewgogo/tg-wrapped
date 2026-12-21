```text
                                                         __
                                                   __.--'/
                                             __.--'    .'
  ______     __                             '--..__  .'
 /_  __/__  / /__  ____ __________ _____ ___       \/
  / / / _ \/ / _ \/ __ `/ ___/ __ `/ __ `__ \     .'
 / / /  __/ /  __/ /_/ / /  / /_/ / / / / / /   .-.
/_/  \___/_/\___/\__, /_/   \__,_/_/ /_/ /_/   (   )
                /____/  _       __        . '  `-'                __
                       | |     / /________ _____  ____  ___  ____/ /
                       | | /| / / ___/ __ `/ __ \/ __ \/ _ \/ __  /
                       | |/ |/ / /  / /_/ / /_/ / /_/ /  __/ /_/ /
                       |__/|__/_/   \__,_/ .___/ .___/\___/\__,_/
                                        /_/   /_/
```

Your Telegram year in one recap: how many messages you sent, who you wrote to most and which groups
kept you busy. Your Mac does the counting, and the recap opens right inside Telegram. No export needed.

## Get your recap in 10 steps

The first time takes about 10 minutes of clicking. Then the count runs by itself.

> **You need a Mac with an Apple chip and macOS 14 or later.** Not sure? Open the Apple menu in the
> top-left corner and choose **About This Mac**. **Chip: Apple M1** (or M2, M3 and so on) and macOS 14
> or higher mean you're good.

1. **Get Telegram for Mac** from [macos.telegram.org](https://macos.telegram.org) and log in.
   Take this one, not the App Store one: Dictator can't connect to the older App Store version yet.
2. **Get Dictator**, Telegram's AI helper for the Mac, from
   [macos.telegram.org/dictator](https://macos.telegram.org/dictator). Open the file you downloaded,
   drag **Dictator** into **Applications** and open it. If your Mac asks whether to open an app from
   the internet, click **Open**.
3. **Connect it to Telegram.** Click **Connect** in Dictator, then **Connect** again on the sheet that
   pops up in Telegram.
4. **Choose the AI.** Open **Model** in Dictator and pick a model there, not in Telegram's own model
   menu. We use **Muse Ember 1.1** (`meta/muse-ember-1.1` on [OpenRouter](https://openrouter.ai)):
   a recap costs about 3 cents. **Claude Haiku 5.5** works too.
5. **Wait for "Your agent is ready".** The first time, Dictator sets up a small computer of its own
   for the agent. It takes a few minutes. Then click **Open Telegram**.
6. **Open AI Assistant.** In Telegram, click **✦**, the first icon in the bar under your chat list.
   Then click **New chat**.
7. **Install the plugin.** Copy this whole line, paste it into the chat and send it:

   ```text
   Install this plugin: download https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/main/dictator/tg-wrapped.md with curl, save its text with create_plugin, then install it with install_plugin.
   ```

   Wait until the assistant says it's installed. To update later, send the same line again. If the
   assistant doesn't download the file first, ask it to.
8. **Send `/wrapped`.** A card asks which year. Pick one and press **Count**.
9. **Wait, and say yes.** Counting takes a few minutes, or up to half an hour if you chat a lot.
   Keep the chat open. Telegram asks before the assistant looks at your stickers or bots: **Allow**
   adds them to the recap, **Cancel** skips them. If Dictator asks whether to keep the agent's
   programs running, choose **Allow**, or the count pauses. Each question waits a few minutes.
10. **Enjoy!** The recap shows up in the chat by itself. Press **Next** to flip through it. On the
    last page, **For a Story** and **Send to chat** make pictures you can share.

<p align="center">
  <img src="docs/recap-demo.gif" width="384" alt="The recap flipping through its eight pages: messages sent, private chats, top people, groups, channel posts, stickers, gifts and the summary">
  <br>
  <sub>The recap with made-up data. Yours skips the pages it has no data for.</sub>
</p>

## Where it works

| Where | Works? |
| --- | --- |
| Mac with an Apple chip (M1 or newer) and macOS 14 or later | ✅ Yes |
| Telegram for macOS from [macos.telegram.org](https://macos.telegram.org) | ✅ Yes |
| Telegram for macOS from the Mac App Store | 🔜 Telegram says the new version is coming there [soon](https://t.me/tmacos/6). Until then, take the one from the site |
| Windows, Linux, iPhone, Android | 🔜 Telegram [plans](https://t.me/tmacos/6) to bring Loom, the engine that draws the recap, to other platforms. There are no dates yet, and Dictator runs only on a Mac for now |
| Mac with an Intel chip | ❌ No: Dictator needs an Apple chip |

Dictator can also take requests from your phone through a Telegram bot of your own while your Mac is
on ([its FAQ](https://macos.telegram.org/dictator)). We haven't tried the recap that way.

## If something goes wrong

**Dictator says your Telegram doesn't support it.** That's the App Store version. Install Telegram from
[macos.telegram.org](https://macos.telegram.org) and log in again: it keeps its data apart from the App
Store one.

**"Your agent is ready" takes a long time.** The first time, Dictator builds and checks the agent's small
computer, and retries by itself if a check fails. On a Mac busy with other work it took half an hour in our
test. Let it finish.

**The assistant refuses to install, takes the link for an attack, or spends a lot.** Pick the model in
Dictator, not in Telegram's own model menu. Muse Ember 1.1 and Claude Haiku 5.5 install the plugin as asked.
In our test GPT Chat Latest refused five times, and Qwen called the link a prompt injection.

**Dictator asks "Let the agent install a plugin?"** It asks because the plugin file came from the internet.
Choose **Allow**: once to save the plugin, once to install it.

**The assistant says it has no permission to save `tg-wrapped.md` in the `plugins` folder.** Dictator
saves the plugin file on your Mac itself, in `~/Library/Application Support/AgentHarness/plugins`, not on
the agent's small computer. So nothing in the chat can fix it, and the assistant may blame the wrong place.
The folder may belong to another user or be read-only, for example after an earlier Dictator build. Open
**Terminal**, paste this line and type your Mac password when it asks:

```bash
sudo chown -R "$(id -un)":staff ~/Library/Application\ Support/AgentHarness && chmod -R u+rwX ~/Library/Application\ Support/AgentHarness/plugins
```

It gives Dictator's own files back to your user and changes nothing else. Then start a new chat in
**AI Assistant** and send the install line again. If it still fails, open an
[issue](https://github.com/pewpewgogo/tg-wrapped/issues) with what this prints:
`ls -la@e ~/Library/Application\ Support/AgentHarness/plugins`.

**After "installed", `/wrapped` asks for an export.** The plugin never reached Dictator: the assistant ran
its setup by itself. Send the whole install line from step 7. It names each step: curl, `create_plugin`,
`install_plugin`.

**The count stands still.** Look for a question in the chat or in Dictator. Telegram asks before the
assistant reads your stickers or bots: **Allow** adds them to the recap, **Cancel** skips them. If Dictator
asks whether to keep the agent's programs running, choose **Allow**, or the count pauses. Each question waits
a few minutes, so keep the chat open while it counts.

**The assistant stopped, and no recap came.** The count goes on without it and sends the recap to the chat
when it's done. If nothing comes, send the same command again: it goes on from where it stopped.

**The recap says some chats are missing.** Telegram didn't answer for them, even when asked again. Send the
same command later to fill the gaps.

**The assistant asks to read Saved Messages.** That's a version older than 0.4.1. Choose **Cancel**, then
send the install line again to update.

## Commands

| Send | Period |
| --- | --- |
| `/wrapped` | A card asks which year: this one, the last one or all time |
| `/wrapped 2025` | Calendar year 2025, or any year you name |
| `/wrapped all time` | All your history |

A year counts only the chats with messages in it. All time asks every chat and takes longer.
If the assistant stops before the recap, the count still sends it to the chat once it is done.
Chats Telegram doesn't answer are asked again a few minutes later, and the recap comes either way.
Flip through up to eight pages, and switch between **EN** and **RU** without counting again.

## What the numbers mean

![All eight pages of the recap with made-up data: messages sent, private chats, top people, groups, channel posts, stickers, gifts and the summary with share buttons](docs/recap.png)

- **Your message total** includes messages you sent to people, groups and bots.
- **People, groups and bots** count distinct chats you wrote in. The rankings show up to
  three people and five groups by the number of messages you sent.
- **Channel posts** are counted separately. The recap ranks up to three channels you
  manage by the number of posts Telegram attributes to you.
- **Sticker and emoji usage** covers up to five of your own packs. The percentage
  shows your most popular pack’s share of those uses.
- **Other highlights** can include calls, Stories, gifts and Stars. Calls and Stories draw
  from the latest 100 entries each. A `+` marks a lower bound. Profile gifts and your
  Stars balance are snapshots, even when you choose a past year.

**Totals can be partial.** If a chat stays unavailable after the count asks again, the recap
says so first. To fill the gaps later, send the same command: the count goes on from where it
stopped. The recap covers only the chats Telegram returns.
The plugin reuses message counts for up to 12 hours and some other statistics for up to 24 hours.

## Privacy and sharing

The plugin runs in Dictator’s virtual machine on your Mac and saves progress there. It uses
Telegram’s tools to count messages. For a yearly recap, it reads private chats, bot chats
and posts in channels you manage. It also checks your chats with `@BotFather` and `@Stickers`.
Dictator may ask for permission to read messages, list your bots or send commands and pack
names to `@Stickers` for usage statistics.

**Version 0.4.1 skips Saved Messages** before requesting chat counts or history. If an older
installation asks to read Saved Messages, choose **Cancel** and update the plugin.

The interactive recap shows chat names, profile photos (yours and your top three people's, or
silhouettes when Telegram gives none) and group initials.
On the last page, **For a Story** puts a 9:16 picture of the summary into the assistant chat,
and **Send to chat** a 16:9 one. Nothing is posted for you: post the 9:16 picture as a Story
in Telegram's own editor, or forward either. Both pictures show your profile photo and first
name if available, the period, messages sent and totals for people, groups, bots and channel
posts. They omit chat names, rankings and other people's photos.

## Say thanks

If your recap made you smile, [send a few Grams to @vitalii](https://t.me/sendgrams?to=@vitalii) 💙
The link opens the wallet in Telegram.

---

[Other ways to run Telegram Wrapped](docs/usage.md) · [Plugin source](dictator/tg-wrapped.md) · [Development](docs/usage.md#development) · [What a clean-Mac test taught us](docs/clean-mac-test.md)

Unofficial project, unaffiliated with Telegram. [MIT license](LICENSE) · [Font licenses](skills/tg-wrapped/assets/fonts)
