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
summary: Your Telegram year or all-time recap in one interactive Paper Blue widget. Get the summary as a picture for a Story or a chat.
commands:
  wrapped: Make my Telegram Recap. Read ~/.harness/plugins/tg-wrapped/GUIDE.md first and follow it. {args}
---
"""

# What every build does first: count in Dictator, show the recap widget, make its posters. Dictator
# draws the widget and the posters itself (send_widget, preview_widget), so no browser is needed.
RECAP = """\
# Telegram Recap

For /wrapped or a recap request, start the Paper Blue recap in step 1. Never ask for a theme.
If the user only asked to install or update, stop after setup.
Never read or count Saved Messages. Never ask for access to them, even on retries.
LANG is ru or en: the language of the words the user adds to /wrapped or writes, or the one you
know they prefer. Reply only where this guide says to.

1. Run `tg-wrapped start --lang LANG`. Add `--year Y` for a specific year
   or `--all` for all time ("за всё время"). Omit `--lang` to use Telegram’s language.
   With neither, it prints `asked`: a card asks the user which year. Reply with its `reply`
   and stop; a tap comes back as their message with the command to run
   ("Recap 2025: tg-wrapped recap 2025").
   Run it as a plain command, not in the background: it waits up to 2.5 minutes.
   Then run the `next` it prints, as written (a command or a tool with arguments).
   Follow each `next` in the same turn until the result has none.
   While `running` with next `tg-wrapped status --wait`, say once that the first count
   can take 2 to 15 minutes. If Dictator asks to keep the program running or read messages,
   explain that Allow lets it continue. Users can decline requests to list their bots or send
   messages to @Stickers for pack statistics.
   On an `error`, or `incomplete` above 0, say so and run the same start again: it goes on from
   where it stopped.
2. The last one prints `say`: the recap is in this chat already. Don't send it again or edit its
   widget.loom. Reply with the `say`, as is, and nothing after it: not NO_REPLY.
3. The recap's share buttons work by themselves: nothing to run. Only when the user asks in words,
   or an older recap's tap comes as a message with its command: `tg-wrapped share story Y LANG`
   (a Story) or `tg-wrapped share chat Y LANG`, Y a year or all. Run it, its `next`
   (preview_widget draws the poster), then its `then`: send_file the png here. A Story's picture
   comes here too: the user posts it in Telegram's own editor.
"""

RULES = """
## Rules

- What it draws is the user's own: keep real chat names. Never edit it or draw your own; say
  what is missing in your message. Do not ask for an export or write your own collector.
"""

# A release installs the whole script. It leads with the same recap; the PNG cards (Chromium in the
# VM), the full mode (hours of reading) and an export are there when the user asks for them.
GUIDE = RECAP.replace("`tg-wrapped start --lang LANG`", "`tg-wrapped start --fast --lang LANG`") + """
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
""" + RULES

# The embedded plugin counts in Dictator only (fast mode): it shows the recap widget and its posters.
# The cards from an export, the full mode that reads every message and the HTML cards with their
# fonts and Chrome stay in the repository's script; the build cuts them, 37 KB of the 64 the file
# may weigh, to make room for what the fast mode shows.
GUIDE_FAST = RECAP + RULES

# What the embedded build leaves out of wrapped.py: top-level names and Collector's methods.
FAST_ONLY_CUT = (
    # cards from a Telegram Desktop export
    "_text _when _export_message _row_extra _row_message _export_chats _guess_me _unzip read export_cards "
    # the full year's statistics and the cards' words
    "EMOJI WORD CYR LAT STOP _top Year persona count summary TEXT "
    "Words.__call__ Words.persona "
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
# The recap's share buttons run this, not the agent: Telegram's Loom hands a widget's emit("request") to
# ~/widgets/<name>/handler. Dictator keeps handlers as startup files and undoes one changed in a turn that read
# others' text, so it is written here, by the install the user allowed, with this home's path in it.
mkdir -p "$HOME/widgets/tg-recap"
cat > "$HOME/widgets/tg-recap/handler" <<TG_WRAPPED_HANDLER
#!/bin/sh
exec python3 "$D/scripts/wrapped.py" tap "\\$1"
TG_WRAPPED_HANDLER
chmod +x "$HOME/widgets/tg-recap/handler"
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
    that line anyway): bytes the 64 KB plugin file needs. Comments only stand alone or after code. The
    markers of the blocks `tg-wrapped widget` cuts (// <faces> … // </faces>) stay, without their words."""
    out = []
    for line in text.splitlines():
        marker = re.match(r"^// </?\w+>", line)
        if marker:
            out.append(marker[0])
            continue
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
