# Telegram Wrapped

See how many messages you sent, who you wrote to most, and which groups kept you busy.
Run `/wrapped` in [Dictator](https://github.com/TelegramMessenger/Dictator) on your Mac
to open the interactive recap in Telegram’s **AI Assistant** chat. No export needed.

![Paper Blue recap showing message totals, top chats, channel posts, sticker usage, gifts and sharing](docs/recap.png)

*Paper Blue preview with fictional data. Your recap skips pages without data.*

## Get your recap

1. Install **Telegram for macOS** from [macos.telegram.org](https://macos.telegram.org). Dictator can't
   connect to the App Store version when it is older.
2. Install [Dictator](https://macos.telegram.org/dictator), connect it to Telegram and choose a model.
   We use **Muse Ember 1.1** (`meta/muse-ember-1.1` on OpenRouter): in Dictator, open **Model**, click
   **Model** and search for `muse-ember`. Claude Haiku 5.5 works too.
3. Send this message to **AI Assistant** in Telegram. To update, send it again. Dictator may reinstall the
   copy it keeps: if the assistant doesn't download the file first, ask it to.

```text
Install this plugin: download https://raw.githubusercontent.com/pewpewgogo/tg-wrapped/main/dictator/tg-wrapped.md with curl, save its text with create_plugin, then install it with install_plugin.
```

Then choose a period. All three commands open the same **Paper Blue** recap.

| Send | Period |
| --- | --- |
| `/wrapped` | A card asks which year: this one, the last one or all time |
| `/wrapped 2025` | Calendar year 2025, or any year you specify |
| `/wrapped all time` | All available history |

A year counts only the chats with messages in it: a few minutes, or up to half an hour on a big
account. All time asks every chat and takes longer. Keep the AI Assistant chat open while it counts.
Telegram asks there before the assistant reads your sticker sets, bots or @Stickers statistics:
**Allow** adds them to the recap, **Cancel** skips them. If Dictator asks whether to keep the
agent's programs running, choose **Allow**, or the count pauses. Each card waits a few minutes.
If the assistant stops before the recap, the count still sends it to the chat once it is done. Chats
Telegram doesn't answer are asked again a few minutes later, and the recap comes either way.
Tap or swipe through up to eight pages. Switch between **EN** and **RU** without recounting.

## What the numbers mean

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

[Other ways to run Telegram Wrapped](docs/usage.md) · [Plugin source](dictator/tg-wrapped.md) · [Development](docs/usage.md#development) · [What a clean-Mac test taught us](docs/clean-mac-test.md)

Unofficial project, unaffiliated with Telegram. [MIT license](LICENSE) · [Font licenses](skills/tg-wrapped/assets/fonts)
