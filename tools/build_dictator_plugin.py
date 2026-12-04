#!/usr/bin/env python3
"""Build the plugin for Telegram's Dictator.

A Dictator plugin is one Markdown file: front matter, the guide the agent reads, and a
`bash setup` block that runs inside the agent's VM (no sudo). People install it by sending their
AI Assistant a link to that file, and the agent copies the file's text into its plugin store, so
the file has to stay small.

The plugin's setup block downloads dictator/setup.sh and checks its SHA-256; setup.sh downloads
wrapped.py and the fonts and checks theirs. Both downloads name an exact commit (or tag), so what
an installed plugin fetches can never change under it. That takes two steps:

  python3 tools/build_dictator_plugin.py --setup $(git rev-parse HEAD)
      Writes dictator/setup.sh. The ref must be a pushed commit that already holds the current
      wrapped.py and fonts. Commit and push the result.

  python3 tools/build_dictator_plugin.py --plugin $(git rev-parse HEAD)
      Writes dictator/tg-wrapped.md. The ref must be a pushed commit that holds the setup.sh you
      just made. Commit and push again.

  python3 tools/build_dictator_plugin.py --release v0.2.0
      Both files at once, pinned to a tag you create right after committing them.

  python3 tools/build_dictator_plugin.py --embed --out tg-wrapped-offline.md
      One self-contained file with wrapped.py inside (gzip + base64, about 30 KB), for a VM that
      cannot reach GitHub. Too big to install from a link: put it in
      ~/Library/Application Support/AgentHarness/plugins/ and send /install tg-wrapped.
"""
import argparse
import base64
import json
import lzma
import hashlib
import re
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "tg-wrapped"
SCRIPT = SKILL / "scripts" / "wrapped.py"
FONTS = SKILL / "assets" / "fonts"
COLLECT = SKILL / "references" / "collect.md"
PLUGIN = ROOT / "dictator" / "tg-wrapped.md"
SETUP = ROOT / "dictator" / "setup.sh"
REPO = "pewpewgogo/tg-wrapped"

# Where the bundled fonts come from in an --embed build (file in the npm package -> ours).
NPM_FONTS = {
    ("unbounded", "5.3.0"): {"unbounded-latin-wght-normal.woff2": "Unbounded-latin.woff2",
                             "unbounded-cyrillic-wght-normal.woff2": "Unbounded-cyrillic.woff2"},
    ("onest", "5.3.1"): {"onest-latin-wght-normal.woff2": "Onest-latin.woff2",
                         "onest-cyrillic-wght-normal.woff2": "Onest-cyrillic.woff2"},
    ("martian-mono", "5.3.0"): {"martian-mono-latin-wght-normal.woff2": "MartianMono-latin.woff2",
                                "martian-mono-cyrillic-wght-normal.woff2": "MartianMono-cyrillic.woff2"},
}

FRONT = """\
---
id: tg-wrapped
name: Telegram Wrapped
summary: Turns a year of your Telegram into one shareable card. Runs in the VM, uploads nothing.
commands:
  wrapped: Make my Telegram Wrapped card. Read ~/.harness/plugins/tg-wrapped/GUIDE.md first and follow it. {args}
---
"""

GUIDE = """\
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
"""

HEAD = """\
D="$HOME/.harness/plugins/tg-wrapped"
mkdir -p "$D/scripts" "$D/assets/fonts" "$D/references" "$HOME/.local/bin"
ok() { echo "$1  $2" | sha256sum -c --quiet - >/dev/null 2>&1; }
"""

HELPER = """\
cat > "$HOME/.local/bin/tg-wrapped" <<'TG_WRAPPED_HELPER'
#!/bin/sh
exec python3 "$HOME/.harness/plugins/tg-wrapped/scripts/wrapped.py" "$@"
TG_WRAPPED_HELPER
chmod +x "$HOME/.local/bin/tg-wrapped"
echo "tg-wrapped $("$HOME/.local/bin/tg-wrapped" --version) ready"
"""


def sha(data):
    if isinstance(data, Path):
        data = data.read_bytes()
    return hashlib.sha256(data).hexdigest()


def plugin(setup):
    return f"{FRONT}\n{GUIDE}\n## Setup\n\n```bash setup\n{setup.rstrip()}\n```\n"


def raw(repo, ref, path):
    return f"https://raw.githubusercontent.com/{repo}/{ref}/{path}"


def version():
    return re.search(r'^__version__ = "([^"]+)"', SCRIPT.read_text(encoding="utf-8"), re.M).group(1)


def remote_setup(ref, repo=REPO):
    """dictator/setup.sh: installs the files of one commit into the VM. Every file is pinned."""
    lines = ["#!/bin/bash",
             f"# Installs tg-wrapped {version()} into a Dictator VM. The plugin's setup block downloads this file,",
             "# checks its SHA-256 and runs it. Written by tools/build_dictator_plugin.py; safe to run again.",
             "set -eo pipefail",
             f'BASE="${{TG_WRAPPED_BASE:-{raw(repo, ref, "skills/tg-wrapped")}}}"',
             HEAD.rstrip(),
             "get() {  # path under BASE, sha256",
             '  ok "$2" "$D/$1" && return 0',
             '  curl -fsSL --max-time 90 "$BASE/$1" -o "$D/$1.new" && ok "$2" "$D/$1.new" && mv "$D/$1.new" "$D/$1"',
             "}",
             "",
             f'get scripts/wrapped.py {sha(SCRIPT)} || {{ echo "tg-wrapped: could not download wrapped.py"; exit 1; }}',
             f'get references/collect.md {sha(COLLECT)} || {{ echo "tg-wrapped: could not download collect.md"; exit 1; }}',
             "",
             "# Fonts are optional: without them the card still renders, in a system font.",
             'if [ -z "${TG_WRAPPED_OFFLINE:-}" ]; then']
    for font in sorted(FONTS.glob("*.woff2")):
        lines.append(f'  get assets/fonts/{font.name} {sha(font)} || echo "tg-wrapped: {font.name} not downloaded"')
    lines += ["fi", "", HELPER.rstrip(), ""]
    return "\n".join(lines)


def bootstrap(ref, setup_text, repo=REPO):
    """The plugin's own setup block: fetch setup.sh from one commit, check it, run it."""
    url = raw(repo, ref, "dictator/setup.sh")
    return "\n".join([
        'D="$HOME/.harness/plugins/tg-wrapped"',
        'mkdir -p "$D"',
        f'curl -fsSL --max-time 90 "{url}" -o "$D/install.sh" || {{ echo "tg-wrapped: download failed. Is the VM online?"; exit 1; }}',
        f'echo "{sha(setup_text.encode())}  $D/install.sh" | sha256sum -c --quiet - || {{ echo "tg-wrapped: install.sh does not match its checksum"; exit 1; }}',
        'bash "$D/install.sh"',
    ])


def embedded():
    """One self-contained plugin file: wrapped.py travels inside it."""
    files = {"scripts/wrapped.py": SCRIPT.read_text(encoding="utf-8"),
             "references/collect.md": COLLECT.read_text(encoding="utf-8")}
    packed = lzma.compress(json.dumps(files, ensure_ascii=False).encode(), preset=9 | lzma.PRESET_EXTREME)
    payload = base64.b85encode(packed).decode()
    lines = [HEAD.rstrip(), "",
             "# wrapped.py and collect.md, as JSON, xz + base85. The unpacked script must match the SHA-256",
             "# below, which is the hash of skills/tg-wrapped/scripts/wrapped.py in the repository.",
             "python3 -c 'import base64, json, lzma, pathlib, sys",
             'packed = base64.b85decode("".join(sys.stdin.read().split()))',
             "for name, text in json.loads(lzma.decompress(packed).decode()).items():",
             "    pathlib.Path(sys.argv[1], name).write_bytes(text.encode())' \"$D\" <<'TG_WRAPPED_PAYLOAD'",
             "\n".join(textwrap.wrap(payload, 100)),
             "TG_WRAPPED_PAYLOAD",
             f'ok {sha(SCRIPT)} "$D/scripts/wrapped.py" || {{ echo "tg-wrapped: wrapped.py is damaged"; exit 1; }}',
             "",
             "# Fonts (Unbounded and Onest, SIL Open Font License) from the npm registry. Optional:",
             "# without them the card still renders, in a system font.",
             "fonts() {",
             "  pkg=$1; ver=$2; shift 2; missing=0",
             '  for item in "$@"; do',
             '    IFS=: read -r src dst sum <<<"$item"',
             '    ok "$sum" "$D/assets/fonts/$dst" || missing=1',
             "  done",
             '  [ "$missing" = 1 ] || return 0',
             "  tmp=$(mktemp -d)",
             '  if curl -fsSL --max-time 90 "https://registry.npmjs.org/@fontsource-variable/$pkg/-/$pkg-$ver.tgz" -o "$tmp/f.tgz" \\',
             '     && tar -xzf "$tmp/f.tgz" -C "$tmp"; then',
             '    for item in "$@"; do',
             '      IFS=: read -r src dst sum <<<"$item"',
             '      if ok "$sum" "$tmp/package/files/$src"; then mv "$tmp/package/files/$src" "$D/assets/fonts/$dst"; fi',
             "    done",
             "  else",
             '    echo "tg-wrapped: $pkg font not downloaded, the card will use a system font"',
             "  fi",
             '  rm -rf "$tmp"',
             "}",
             'if [ -z "${TG_WRAPPED_OFFLINE:-}" ]; then']
    for (pkg, version), files in NPM_FONTS.items():
        items = " ".join(f"{src}:{dst}:{sha(FONTS / dst)}" for src, dst in files.items())
        lines.append(f"  fonts {pkg} {version} {items}")
    lines += ["fi", "", HELPER.rstrip()]
    return plugin("\n".join(lines))


def release(tag, repo=REPO):
    """(plugin file, setup.sh) for a tagged release."""
    setup_text = remote_setup(tag, repo)
    return plugin(bootstrap(tag, setup_text, repo)), setup_text


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--setup", metavar="REF", help="write dictator/setup.sh; REF holds the current wrapped.py and fonts")
    mode.add_argument("--plugin", metavar="REF", help="write dictator/tg-wrapped.md; REF holds the current dictator/setup.sh")
    mode.add_argument("--release", metavar="TAG", help="write both files, pinned to a tag you are about to create")
    mode.add_argument("--embed", action="store_true", help="write one self-contained plugin file")
    ap.add_argument("--repo", default=REPO, help="owner/name on GitHub (default: %(default)s)")
    ap.add_argument("--out", help="where to write the --embed file")
    a = ap.parse_args()
    if a.embed:
        if not a.out:
            sys.exit("--embed needs --out FILE (the embedded build is not kept in the repository)")
        files = {Path(a.out): embedded()}
    elif a.setup:
        files = {SETUP: remote_setup(a.setup, a.repo)}
    elif a.plugin:
        files = {PLUGIN: plugin(bootstrap(a.plugin, SETUP.read_text(encoding="utf-8"), a.repo))}
    else:
        text, setup_text = release(a.release, a.repo)
        files = {PLUGIN: text, SETUP: setup_text}
    for path, text in files.items():
        if path.suffix == ".md" and len(text.encode()) > 64 * 1024:
            sys.exit(f"{path.name}: Dictator refuses plugin files over 64 KB")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"{path} ({len(text.encode()) / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
