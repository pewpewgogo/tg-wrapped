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
summary: Your Telegram year in cards: quick for this year in minutes, or full for any year. Runs in the VM, uploads nothing.
commands:
  wrapped: Make my Telegram Wrapped card. Read ~/.harness/plugins/tg-wrapped/GUIDE.md first and follow it. {args}
---
"""

GUIDE = """\
# Telegram Wrapped

`tg-wrapped` draws a year of the user's Telegram as 1080x1920 cards: a main card for everyone,
plus channels, calls, gifts, bots and posts cards when there is data. It runs in this VM and
uploads nothing. LANG is ru if the user writes Russian, else en.

## Make the card

1. Run `tg-wrapped estimate --lang LANG` (add `--year Y` if they named a year). It takes about
   15 s. Send its `say` text as it is, then offer the two modes, unless the /wrapped words already chose:
   - quick: this year, the main card, in the `quick` minutes;
   - full: any year since 2013, every card, exact days and streaks, in the `full` minutes.
   "quick" or no year means quick; "full" or a past year means full. Also ask day or night.
   It scrolls Telegram's chat list itself to load every chat; do not scroll it yourself.
2. Collect in the background, so nothing stops at the terminal's one-minute limit:
   - quick, this year: `tg-wrapped start --quick --lang LANG`
   - full, one year: `tg-wrapped start --year Y --lang LANG`
   - all time ("за всё время", every year): `tg-wrapped start --all-years --lang LANG`. It collects
     every year with the user's messages, newest first, then sums them up with a row per year.
   Add `--pack-stats` when the user has their own sticker or emoji sets and wants their usage:
   it sends /packstats, the set's name and the year to @Stickers, three messages per set. Ask first.
   Then run `tg-wrapped status` when the user asks or about once a minute, and say one short line
   (year, messages so far). If Dictator asks whether to keep the programs running, ask the user to
   press Allow. When the run says `finished`, its `summary` file is the JSON with every number.
   Without background programs, run `tg-wrapped collect --quick` (or `--year Y`, `--all-years`)
   again and again while `done` is false. Reading messages must be set to Allow. `--tz Europe/London`
   only if the user told you their zone.
   - If the user attached `result.json` from a Telegram Desktop export, or a .zip of it, save it
     with open_attachment and use that path as INPUT instead.
   - If it fails or counts nothing, follow ~/.harness/plugins/tg-wrapped/references/collect.md.
   Do not ask the user for an export, and do not write your own collection script first.
   For all time there is no card: send the facts from the summary (years, best year, totals).
3. Draw a year (INPUT is ~/tg-wrapped/messages-Y.jsonl, or messages-Y-quick.jsonl after quick):

       tg-wrapped INPUT --year Y --theme night --lang LANG --png --out ~/tg-wrapped/wrapped-Y.html

   Add `--cards basic` after a quick run. It prints `cards`, each with its `png`. The look is
   random among `chat`, `stickers`, `wire`, `plane`; `--style NAME` if the user names one.
   `--private` hides chat names, only when asked.
4. If `png` is null, call the tool mcp__harness__install_packages with apt ["chromium",
   "fonts-noto-color-emoji"], say the VM restarts, then run step 3 again. Never pip, npm or
   playwright install: the VM has no network for them.
5. Send every png with send_file, the main card first, as drawn. Add two or three facts from
   the json beside it (top words, top emoji). After quick, offer the full version with its time.

## Rules

- The cards are the user's own: keep real chat names. Never edit the html or draw your own card;
  say what is missing in your message. Keep the export, the JSONL and the json in the VM.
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


def slim(text):
    """The script without # comments: the plugin file must stay under 64 KB. Strings are untouched."""
    import io, tokenize
    lines = text.splitlines(keepends=True)
    for tok in reversed(list(tokenize.generate_tokens(io.StringIO(text).readline))):
        if tok.type == tokenize.COMMENT and tok.start[0] > 1:
            row, col = tok.start
            line = lines[row - 1]
            lines[row - 1] = line[:col].rstrip() + "\n"
    text = "".join(l for l in lines if l.strip() or l == "\n")
    # Docstrings become "": still a statement, a few bytes instead of a paragraph.
    toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    starts = [0]
    for line in text.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    quote3 = ('"' * 3, "'" * 3)
    cut = []
    for k, tok in enumerate(toks):
        if tok.type != tokenize.STRING or not tok.string.endswith(quote3):
            continue
        before = toks[k - 1].type if k else tokenize.NEWLINE
        after = toks[k + 1].type if k + 1 < len(toks) else tokenize.NEWLINE
        if before in (tokenize.INDENT, tokenize.NEWLINE, tokenize.DEDENT, tokenize.NL) \
                and after in (tokenize.NEWLINE, tokenize.ENDMARKER):
            cut.append((starts[tok.start[0] - 1] + tok.start[1], starts[tok.end[0] - 1] + tok.end[1]))
    for a, b in reversed(cut):
        text = text[:a] + '""' + text[b:]
    return text


def embedded():
    """One self-contained plugin file: wrapped.py travels inside it."""
    files = {"scripts/wrapped.py": slim(SCRIPT.read_text(encoding="utf-8"))}   # collect.md stays out: 64 KB
    packed = lzma.compress(json.dumps(files, ensure_ascii=False).encode(), preset=9 | lzma.PRESET_EXTREME)
    payload = base64.b85encode(packed).decode()
    lines = [HEAD.rstrip(), "",
             "# wrapped.py without its comments, as JSON, xz + base85. The unpacked script must match",
             "# the SHA-256 below (skills/tg-wrapped/scripts/wrapped.py with # comments cut).",
             "python3 -c 'import base64, json, lzma, pathlib, sys",
             'packed = base64.b85decode("".join(sys.stdin.read().split()))',
             "for name, text in json.loads(lzma.decompress(packed).decode()).items():",
             "    pathlib.Path(sys.argv[1], name).write_bytes(text.encode())' \"$D\" <<'TG_WRAPPED_PAYLOAD'",
             "\n".join(textwrap.wrap(payload, 1000)),
             "TG_WRAPPED_PAYLOAD",
             f'ok {hashlib.sha256(slim(SCRIPT.read_text(encoding="utf-8")).encode()).hexdigest()} "$D/scripts/wrapped.py" || {{ echo "tg-wrapped: wrapped.py is damaged"; exit 1; }}',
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
