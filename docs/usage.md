# Other ways to run Telegram Wrapped

For the interactive Paper Blue recap, [install the Dictator plugin](../README.md#get-your-recap).
The Python script and Hermes skill generate static cards from a Telegram Desktop export or JSONL files.
The day and night themes apply only to these cards, including when you explicitly request
`/wrapped card` in Dictator.

## Telegram Desktop export

In [Telegram Desktop](https://desktop.telegram.org), open **Settings → Advanced → Export Telegram data**.
Choose the chats you want to count, leave out Saved Messages and select **JSON**. You can
skip media files. The script opens the export and skips entries it can identify as Saved
Messages. Keep the export outside the repository.

With Python 3.8 or later, run the following in a terminal. Replace the example path with your
`result.json`, its folder or a ZIP containing it.

```sh
git clone https://github.com/pewpewgogo/tg-wrapped.git
cd tg-wrapped
python3 skills/tg-wrapped/scripts/wrapped.py /path/to/result.json --private
```

To try the script with fictional data instead, run these commands from the repository root.

```sh
python3 skills/tg-wrapped/scripts/make_demo.py demo/result.json
python3 skills/tg-wrapped/scripts/wrapped.py demo/result.json demo/extras.jsonl --out demo/wrapped.html
```

Open `wrapped.html` (or `demo/wrapped.html` for the example). The script writes statistics
to a JSON file beside it. Additional cards depend on the data in the input. ZIP input
extracts the data and any profile pictures beside the archive.

**Check the output before sharing.** `--private` hides chat names on the cards. Your handle
and profile picture may still appear, and the statistics file can contain names and words
from your chats. Keep the JSON and source files private.

| Option | Use |
| --- | --- |
| `--year 2025` | Choose a calendar year |
| `--lang ru` | Use Russian instead of English |
| `--me "Your Name"` | Identify your messages in a single-chat export |
| `--png` | Also save PNGs using Playwright with Chromium or a local Chromium-based browser |
| `--cards basic` | Write only the main card |
| `--help` | Show all options |

For large exports, installing `ijson` enables streaming. For additional inputs such as
channel posts or gifts, see the [JSONL format](../skills/tg-wrapped/SKILL.md#message-rows-for-messagesjsonl).

## Hermes Agent

Install the skill in [Hermes Agent](https://github.com/NousResearch/hermes-agent) and
ask it to make your Telegram Wrapped.

```sh
hermes skills install pewpewgogo/tg-wrapped/skills/tg-wrapped
```

## Dictator without GitHub access

The [standard installer](../dictator/tg-wrapped.md) downloads a [setup script](../dictator/setup.sh)
pinned to a commit. The installer checks the script’s SHA-256, and the script checks the
collector, widget, collection guide and fonts.

If the VM cannot reach GitHub, build the self-contained recap plugin from a local checkout.

```sh
python3 tools/build_dictator_plugin.py --embed --out tg-wrapped.md
```

Copy the generated file to `~/Library/Application Support/AgentHarness/plugins/` on the Mac
and send `/install tg-wrapped` to **AI Assistant**. The embedded plugin supports the interactive
recap and sharing. It still needs Telegram access to collect data.

## Development

From the repository root, run the tests with fictional data.

```sh
python3 -m unittest discover -s tests -v
```

On macOS, check the widget with [Loom](https://github.com/TelegramMessenger/Loom) at the
same trust level as a chat widget.

```sh
loomc check skills/tg-wrapped/widget/recap.loom --trust untrusted
```

Keep the version in `wrapped.py`, `plugin.json` and `SKILL.md` in sync. After changing
the script, widget, collection guide or fonts, commit and push those changes first.
Then update the installer in two commits.

1. Run `python3 tools/build_dictator_plugin.py --setup "$(git rev-parse HEAD)"`.
   Commit and push `dictator/setup.sh`.
2. Run `python3 tools/build_dictator_plugin.py --plugin "$(git rev-parse HEAD)"`.
   Commit and push `dictator/tg-wrapped.md`.

Preserve both referenced commits when merging. See the [plugin builder](../tools/build_dictator_plugin.py)
for the release process. The bundled [fonts](../skills/tg-wrapped/assets/fonts) include Martian Mono,
Onest and Unbounded under the SIL Open Font License 1.1.
