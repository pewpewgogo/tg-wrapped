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
WIDGET = SKILL / "widget" / "recap.loom"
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
summary: Your Telegram year, or all of it, on a card in minutes. Runs in the VM, uploads nothing.
commands:
  wrapped: Make my Telegram Wrapped card. Read ~/.harness/plugins/tg-wrapped/GUIDE.md first and follow it. {args}
---
"""

GUIDE = """\
# Telegram Wrapped

`tg-wrapped` draws the user's Telegram as 1080x1920 cards. LANG is ru if the user writes
Russian, else en. Y is this year unless they name one.

## Make the card

1. Collect in the background (the terminal stops commands after a minute):
   `tg-wrapped start --fast --year Y`; for all time ("за всё время") leave out `--year`.
   It takes 5 to 30 minutes.
   Run `tg-wrapped status` when the user asks or once a minute; say one short line. If Dictator
   asks whether to keep the programs running, ask the user to press Allow. Reading messages
   must be set to Allow. Wait until it prints `finished`. If it shows an `error`, or `incomplete`
   above 0, say so and run the same start again: it goes on from where it stopped.
2. Draw: `tg-wrapped card --year Y --lang LANG --theme night --png` (all time: no `--year`).
   Ask day or night first. `--style chat|stickers|wire|plane` if named; `--private` hides
   names, only when asked. It prints `png`.
3. If `png` is null, call mcp__harness__install_packages with apt ["chromium",
   "fonts-noto-color-emoji"], say the VM restarts, then run step 2 again. Never pip or npm.
4. Send the png with send_file, as drawn, with two or three facts from
   ~/tg-wrapped/summary-fast-Y.json (summary-fast.json for all time).
5. Then the live recap: `tg-wrapped widget --year Y --lang LANG`, then send_widget
   {"name": "tg-recap"}. Don't edit its widget.loom.
6. Its last page asks to share it. Stories: the same command with `--poster story`, then
   preview_widget {"name": "tg-recap-story"} and post_story its png. A chat: ask which,
   `--poster card`, preview_widget {"name": "tg-recap-card"} and send_file it there.

Full mode, only when the user asks for it (hours, words, streaks, calls, gifts; hours to run):
`tg-wrapped start --year Y --lang LANG`, then `tg-wrapped ~/tg-wrapped/messages-Y.jsonl --year Y
--lang LANG --png --out ~/tg-wrapped/wrapped-Y.html`, and send every png in `cards`. With an
attached Telegram Desktop `result.json` or .zip, save it with open_attachment and draw from it.
If a run fails or counts nothing, follow ~/.harness/plugins/tg-wrapped/references/collect.md.

## Rules

- The cards are the user's own: keep real chat names. Never edit the html or draw your own card;
  say what is missing in your message. Do not ask for an export or write your own collector.
"""

# The embedded plugin counts in Dictator only (fast mode): it shows the recap widget and its posters.
# The cards from an export, the full mode that reads every message and the HTML cards with their
# fonts and Chrome stay in the repository's script; the build cuts them, 37 KB of the 64 the file
# may weigh, to make room for what the fast mode shows.
GUIDE_FAST = """\
# Telegram Recap

`tg-wrapped` counts the user's Telegram messages in the VM and shows them as a live recap widget.
LANG is ru if the user writes Russian, else en. Y is this year unless they name one.

1. Count in the background (the terminal stops commands after a minute):
   `tg-wrapped start --year Y`; for all time ("за всё время") leave out `--year`. It takes
   2 to 15 minutes. Run `tg-wrapped status` when the user asks or once a minute; say one short
   line. If Dictator asks whether to keep the program running, ask the user to press Allow;
   reading messages must be allowed. Near the end it asks for the list of the user's bots (one
   card: it counts the bots made in @BotFather's mini app) and asks @Stickers for the numbers of
   the user's own sticker sets, by message: Dictator shows a card for each, the user allows them
   or not. Wait for `finished`. On an `error`, or `incomplete` above 0, say so and run the same
   start again: it goes on from where it stopped.
2. `tg-wrapped widget --year Y --lang LANG` (all time: no `--year`), then send_widget
   {"name": "tg-recap"}. Don't edit its widget.loom. Add two or three facts from
   ~/tg-wrapped/summary-fast-Y.json (summary-fast.json for all time).
3. Its last page asks to share it. Stories: the same widget command with `--poster story`, then
   preview_widget {"name": "tg-recap-story"} and post_story its png. A chat: ask which, then
   `--poster card`, preview_widget {"name": "tg-recap-card"} and send_file it there.

## Rules

- The recap is the user's own: keep real chat names. Never edit the widget or draw your own;
  say what is missing in your message. Do not ask for an export or write your own collector.
"""

# What the embedded build leaves out of wrapped.py: top-level names and Collector's methods.
FAST_ONLY_CUT = (
    # cards from a Telegram Desktop export
    "_text _when _export_message _row_extra _row_message _export_chats _guess_me _unzip read export_cards "
    # the full year's statistics and the cards' words
    "EMOJI WORD CYR LAT STOP _top Year persona count summary TEXT "
    "Words.__call__ Words.span Words.persona "
    # the HTML cards and their picture through Chrome
    "COLORS ICON _DOODLES _doodle _fonts CSS _hours_ring render STYLES STYLE_CSS pick_style CARDS GIFT_EMOJI "
    "cards_for _fit _shell render_card compact clock _browsers to_png _find _first fast_card "
    # the full mode, which reads every message
    "Collector.shift Collector.in_year Collector.newest_id Collector.id_span Collector.read_chat Collector.row "
    "Collector.small_extras Collector.channel Collector.run Collector.assemble _media _MEDIA _reactions collect _loop"
).split()


def fast_only(text, cut=FAST_ONLY_CUT):
    """wrapped.py without the names in cut: whole statements, found by Python's own parser."""
    import ast
    spans, found = [], set()
    for node in ast.parse(text).body:
        members = [(f"{node.name}.{f.name}", f) for f in node.body if isinstance(f, ast.FunctionDef)] \
            if isinstance(node, ast.ClassDef) else []
        names = [node.name] if isinstance(node, (ast.FunctionDef, ast.ClassDef)) else \
            [t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)]
        for name, n in [(x, node) for x in names] + members:
            if name in cut:
                found.add(name)
                spans.append((min([n.lineno] + [d.lineno for d in getattr(n, "decorator_list", [])]), n.end_lineno))
    gone = {i for a, z in spans for i in range(a, z + 1)}
    if set(cut) - found:                                  # renamed in wrapped.py: rename it here too
        raise SystemExit(f"fast_only: wrapped.py has no {sorted(set(cut) - found)}")
    return "".join(line for i, line in enumerate(text.splitlines(keepends=True), 1) if i not in gone)


HEAD = """\
D="$HOME/.harness/plugins/tg-wrapped"
mkdir -p "$D/scripts" "$D/widget" "$D/assets/fonts" "$D/references" "$HOME/.local/bin"
ok() { case "$(sha256sum "$2" 2>/dev/null)" in "$1"*) ;; *) return 1;; esac; }  # sha256 or its start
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


def plugin(setup, guide=GUIDE):
    return f"{FRONT}\n{guide}\n## Setup\n\n```bash setup\n{setup.rstrip()}\n```\n"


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
             f'get widget/recap.loom {sha(WIDGET)} || {{ echo "tg-wrapped: could not download the widget"; exit 1; }}',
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
    # One space per indentation level and no blank lines, except inside strings: the same program, fewer bytes.
    inside = set()
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type == tokenize.STRING and tok.start[0] != tok.end[0]:
            inside.update(range(tok.start[0] + 1, tok.end[0] + 1))
    out = []
    for n, line in enumerate(text.splitlines(keepends=True), 1):
        body = line.lstrip(" ")
        pad = len(line) - len(body)
        if n in inside:
            out.append(line)
        elif body.strip():
            out.append(" " * (pad // 4 + pad % 4) + body)
    return "".join(out)


def slim_loom(text):
    """The widget template without // comments and without its sample data (`tg-wrapped widget` writes
    that line anyway): bytes the 64 KB plugin file needs. Comments only stand alone or after code."""
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith("//"):
            continue
        code = re.match(r'^((?:[^"/]|"[^"]*"|/(?!/))*?)\s+//.*$', line)
        line = (code[1] if code else line).strip()            # Loom reads braces, not indentation
        if line:
            out.append(line)
    return re.sub(r"^state data = .*$", "state data = [:]", "\n".join(out) + "\n", count=1, flags=re.M)


B94 = "".join(map(chr, range(33, 127)))


def b94encode(data):
    """Every 9 bytes as 11 of the 94 printable ASCII characters, after one digit that says how many zero
    bytes pad the end: the text is 22 % longer than the data, where base85's is 25 %, ~1.2 KB of 64."""
    pad = -len(data) % 9
    data += bytes(pad)
    out = [str(pad)]
    for i in range(0, len(data), 9):
        n = int.from_bytes(data[i:i + 9], "big")
        for _ in range(11):
            n, r = divmod(n, 94)
            out.append(B94[r])
    return "".join(out)


# The same decoder runs in the plugin's setup, inside python3 -c '...': no single quotes.
B94DECODE = ('s = "".join(sys.stdin.read().split())\n'
             't = b"".join(sum((ord(c) - 33) * 94 ** j for j, c in enumerate(s[i:i + 11])).to_bytes(9, "big")'
             ' for i in range(1, len(s), 11))\n'
             't = lzma.decompress(t[:len(t) - int(s[0])])')


def b94decode(text):
    scope = {"sys": type("S", (), {"stdin": __import__("io").StringIO(text)}), "lzma": lzma}
    exec(B94DECODE, scope)
    return scope["t"]


def embedded():
    """One self-contained plugin file: wrapped.py travels inside it."""
    files = {"scripts/wrapped.py": slim(fast_only(SCRIPT.read_text(encoding="utf-8"))),   # collect.md stays out
             "widget/recap.loom": slim_loom(WIDGET.read_text(encoding="utf-8"))}
    joined = "\0".join(files.values()).encode()
    packed = lzma.compress(joined, format=lzma.FORMAT_ALONE, filters=[{"id": lzma.FILTER_LZMA1, "preset": 9 | lzma.PRESET_EXTREME,
                                                                       "lc": 3, "lp": 0, "pb": 0, "dict_size": 1 << 20}])
    payload = b94encode(packed)
    width = next(n for n in range(1000, 900, -1)                 # no line may close the code block
                 if not any(payload[i:i + 3] == "```" for i in range(n, len(payload), n)))
    lines = [HEAD.rstrip(), "",
             "# wrapped.py and the widget: lzma + base94, checked by SHA-256.",
             "python3 -c 'import hashlib, lzma, pathlib, sys",
             *B94DECODE.split("\n"),
             'hashlib.sha256(t).hexdigest() == sys.argv[2] or sys.exit("tg-wrapped: the plugin file is damaged")',
             "for name, part in zip((" + ", ".join(f'"{name}"' for name in files) + '), t.split(b"\\0")):',
             "    pathlib.Path(sys.argv[1], name).write_bytes(part)' \"$D\" " + hashlib.sha256(joined).hexdigest()
             + " <<'TG_WRAPPED_PAYLOAD' || exit 1",
             "\n".join(payload[i:i + width] for i in range(0, len(payload), width)),
             "TG_WRAPPED_PAYLOAD",
             "", HELPER.rstrip()]
    return plugin("\n".join(lines), GUIDE_FAST)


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
