"""The Dictator plugin must load in Telegram's Dictator and install in its VM.

The parser below is a line-by-line port of PluginManifest.parse and extractSetup from
github.com/TelegramMessenger/Dictator (Sources/HarnessCore/PluginManifest.swift), and the
install test runs the setup the way the VM does (GuestWidgets.swift, setup_plugin).
"""
import base64
import lzma
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "dictator" / "tg-wrapped.md"
SETUP = ROOT / "dictator" / "setup.sh"
sys.path.insert(0, str(ROOT / "skills" / "tg-wrapped" / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import fake_dictator  # noqa: E402
import make_demo  # noqa: E402
import wrapped  # noqa: E402

BUILT_IN_COMMANDS = set("""harness commands status model models plugins install tasks stop automations pause
resume cancel agents memory remember forget recall mcp plugin uninstall vm permissions block unblock scripts
secrets approvals login logout restart limit ask hooks log tools tool loop""".split())
VM_PREAMBLE = '#!/bin/bash\nset -eo pipefail\nexport PATH="$HOME/.local/bin:$PATH"\n'


def unquote(value):
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def extract_setup(body):
    lines = body.split("\n")
    start = None
    for i, line in enumerate(lines):
        trimmed = line.strip()
        fence = len(trimmed) - len(trimmed.lstrip("`"))
        if fence >= 3 and trimmed[fence:].strip() == "bash setup":
            start = i
            break
    if start is None:
        return body.strip(), ""
    fence = lines[start].strip()[:len(lines[start].strip()) - len(lines[start].strip().lstrip("`"))]
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() == fence), len(lines))
    setup = "\n".join(lines[start + 1:end])
    del lines[start:min(end + 1, len(lines))]
    heading = start - 1
    while heading >= 0 and not lines[heading].strip():
        heading -= 1
    if heading >= 0 and lines[heading].strip().lower() == "## setup":
        del lines[heading:start]
    return "\n".join(lines).strip(), setup


def parse(text):
    lines = text.replace("\r\n", "\n").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    assert lines[0].strip() == "---", "front matter must open the file"
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    fields, secrets, commands, section = {}, [], [], None
    for line in lines[1:end]:
        if not line.strip() or line.strip().startswith("#"):
            continue
        indented = line[0] in " \t"
        trimmed = line.strip()
        item = trimmed[2:] if trimmed.startswith("- ") else trimmed
        assert ":" in item, f"front matter line {trimmed!r} needs key: value"
        key, value = item.split(":", 1)
        key, value = key.strip(), unquote(value.strip())
        if indented and section == "secrets":
            secrets.append((key, value))
        elif indented and section == "commands":
            name = (key[1:] if key.startswith("/") else key).lower()
            assert re.match(r"^[a-z][a-z0-9_]{1,31}$", name), f"bad command name {key}"
            assert name not in BUILT_IN_COMMANDS, f"/{name} is a built-in command"
            assert value, f"command {name} needs a prompt"
            commands.append((name, value))
        elif indented:
            raise AssertionError(f"unexpected nested key {key}")
        elif not value:
            section = key
        else:
            section = None
            fields[key] = value
    guide, setup = extract_setup("\n".join(lines[end + 1:]))
    assert re.match(r"^[a-z0-9][a-z0-9-]{0,31}$", fields.get("id", "").lower()), "bad id"
    assert fields.get("name"), "name is required"
    assert fields.get("kind", "vm") in ("vm", "mcp")
    assert guide, "the guide is required"
    return {"id": fields["id"].lower(), "name": fields["name"], "summary": fields.get("summary", ""),
            "kind": fields.get("kind", "vm"), "secrets": secrets, "commands": commands, "guide": guide, "setup": setup}


def builder():
    spec = importlib.util.spec_from_file_location("build_dictator_plugin", ROOT / "tools" / "build_dictator_plugin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CURL_SHIM = """#!/bin/sh
# Test double for curl: serves raw.githubusercontent.com/<owner>/<repo>/<tag>/... from the working tree.
for a; do case "$a" in https://raw.githubusercontent.com/*) url=$a;; esac; done
out=; while [ $# -gt 0 ]; do [ "$1" = "-o" ] && out=$2; shift; done
[ -n "$url" ] && [ -n "$out" ] || exit 2
cp "$TG_WRAPPED_TREE/${url#https://raw.githubusercontent.com/*/*/*/}" "$out"
"""
HAVE_TOOLS = all(shutil.which(tool) for tool in ("bash", "sha256sum", "gunzip", "base64"))


class VM:
    """A throwaway home that runs a plugin's setup the way Dictator's VM does."""

    def __init__(self, test, plugin, offline=False):
        self.test = test
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.folder = self.home / ".harness" / "plugins" / plugin["id"]
        self.folder.mkdir(parents=True)
        (self.folder / "GUIDE.md").write_text(plugin["guide"], encoding="utf-8")
        (self.folder / "setup.sh").write_text(VM_PREAMBLE + plugin["setup"] + "\n", encoding="utf-8")
        shim = self.home / "shim"
        shim.mkdir()
        (shim / "curl").write_text(CURL_SHIM)
        (shim / "curl").chmod(0o755)
        self.env = dict(os.environ, HOME=str(self.home), TG_WRAPPED_TREE=str(ROOT),
                        PATH=f"{shim}{os.pathsep}{os.environ['PATH']}")
        if offline:
            self.env["TG_WRAPPED_OFFLINE"] = "1"

    def setup(self):
        done = subprocess.run(["/bin/bash", str(self.folder / "setup.sh")], cwd=self.folder, env=self.env,
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=600)
        self.test.assertEqual(done.returncode, 0, (done.stdout + done.stderr).decode())
        self.test.assertIn(f"tg-wrapped {wrapped.__version__} ready", done.stdout.decode())
        for path in ("scripts/wrapped.py", "references/collect.md"):
            if not (self.folder / path).exists() and path.endswith(".md"):
                continue                                 # the embedded build leaves collect.md out
            source = (ROOT / "skills/tg-wrapped" / path).read_text(encoding="utf-8")
            got = (self.folder / path).read_text(encoding="utf-8")
            b = builder()                                # embedded: no comments, the fast mode only
            self.test.assertIn(got, (source, b.slim(source), b.slim(b.fast_only(source))) if path.endswith(".py") else (source,))

    def card(self):
        uploads = self.home / "uploads"
        uploads.mkdir(exist_ok=True)
        with zipfile.ZipFile(uploads / "result.zip", "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("result.json", json.dumps(make_demo.build(), ensure_ascii=False))
        out = self.home / "tg-wrapped" / "wrapped.html"
        done = subprocess.run([str(self.home / ".local/bin/tg-wrapped"), str(uploads / "result.zip"),
                               "--theme", "night", "--out", str(out)], env=self.env, capture_output=True, timeout=300)
        self.test.assertEqual(done.returncode, 0, done.stderr.decode())
        report = json.loads(done.stdout.decode().strip().splitlines()[-1])
        self.test.assertGreater(report["messages"], 10000)
        self.test.assertTrue(out.is_file() and out.with_suffix(".json").is_file())
        return out.read_text(encoding="utf-8")


class Release(unittest.TestCase):
    """dictator/tg-wrapped.md, the small file people install from a link."""

    @classmethod
    def setUpClass(cls):
        cls.text = PLUGIN.read_text(encoding="utf-8")
        cls.plugin = parse(cls.text)
        cls.setup_sh = SETUP.read_text(encoding="utf-8")
        ref = r"raw\.githubusercontent\.com/pewpewgogo/tg-wrapped/([0-9a-f]{40}|v[0-9.]+)/"
        cls.setup_ref = re.search(ref + "dictator/setup.sh", cls.plugin["setup"]).group(1)
        cls.files_ref = re.search(ref + "skills/tg-wrapped", cls.setup_sh).group(1)

    def test_parses_the_way_dictator_parses_it(self):
        p = self.plugin
        self.assertEqual((p["id"], p["kind"], p["secrets"]), ("tg-wrapped", "vm", []))
        self.assertEqual([name for name, _ in p["commands"]], ["wrapped"])
        self.assertIn("{args}", p["commands"][0][1])
        self.assertLessEqual(len(p["summary"]), 200)
        self.assertNotIn("bash setup", p["guide"])
        self.assertNotIn("## Setup", p["guide"])

    def test_small_enough_for_the_agent_to_copy(self):
        self.assertLessEqual(len(self.text), 4096)                       # one Telegram message
        self.assertLessEqual(len(self.plugin["setup"].splitlines()), 6)

    def test_scripts_are_valid_bash(self):
        for script in (self.plugin["setup"], self.setup_sh):
            done = subprocess.run(["bash", "-n"], input=script.encode(), capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr.decode())

    def test_committed_files_match_the_sources(self):
        module = builder()
        self.assertEqual(self.setup_sh, module.remote_setup(self.files_ref),
                         "run tools/build_dictator_plugin.py --setup <commit>")
        self.assertEqual(self.text, module.plugin(module.bootstrap(self.setup_ref, self.setup_sh)),
                         "run tools/build_dictator_plugin.py --plugin <commit>")

    def test_every_download_is_pinned(self):
        module = builder()
        self.assertNotIn("/main/", self.plugin["setup"] + self.setup_sh)          # never a moving branch
        self.assertIn(module.sha(self.setup_sh.encode()), self.plugin["setup"])
        self.assertIn(f"tg-wrapped {wrapped.__version__} ", self.setup_sh)
        for path in [module.SCRIPT, module.COLLECT] + sorted(module.FONTS.glob("*.woff2")):
            self.assertIn(module.sha(path), self.setup_sh)

    def test_guide_leads_with_the_recap(self):
        module = builder()
        guide = module.GUIDE                             # what a release ships: the embedded file's recap first
        self.assertTrue(guide.startswith(module.RECAP.replace("start --lang LANG", "start --fast --lang LANG")))
        self.assertEqual(module.GUIDE_FAST, module.RECAP + module.RULES)
        # Dictator draws the widget and its posters; Chromium is only for a PNG card someone asks for
        self.assertLess(guide.index("preview_widget"), guide.index("install_packages"))
        self.assertLessEqual(len(module.release("v9.9.9")[0]), 4096)   # the next release still fits one message

    def test_recap_needs_no_theme_selection(self):
        module = builder()
        for guide in (module.GUIDE, module.GUIDE_FAST):
            self.assertIn("Paper Blue", guide)
            self.assertIn("Never ask for a theme", guide)
            self.assertIn("Never read or count Saved Messages", guide)
            self.assertNotIn("--theme", guide.split("## Only when the user asks")[0])
            self.assertNotIn("ask day or night", guide.lower())

    @unittest.skipUnless(shutil.which("loomc"), "needs Telegram's Loom compiler")
    def test_widget_compiles_at_chat_trust_level(self):
        check = subprocess.run(["loomc", "check", str(builder().WIDGET), "--trust", "untrusted"],
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_guide_defaults_to_collecting_without_an_export(self):
        guide = builder().GUIDE                          # what a release ships; the committed file may lag
        self.assertIn("references/collect.md", guide)
        self.assertIn("Do not ask for an export", guide)
        collect = (ROOT / "skills/tg-wrapped/references/collect.md").read_text(encoding="utf-8")
        self.assertNotIn("```", collect)                                  # it travels inside a fenced setup block
        for tool in ("my_profile", "list_chats", "message_counts", "read_messages", "recent_calls", "profile_photo"):
            self.assertIn(tool, collect)

    @unittest.skipUnless(HAVE_TOOLS, "needs GNU tools")
    def test_installs_from_the_tag_and_draws_a_card(self):
        vm = VM(self, self.plugin)
        with vm.tmp:
            vm.setup()
            vm.setup()                                                    # setup must be idempotent
            self.assertEqual(len(list((vm.folder / "assets" / "fonts").glob("*.woff2"))), 6)
            self.assertIn("font-family:'Onest'", vm.card())                     # in every look

    @unittest.skipUnless(HAVE_TOOLS, "needs GNU tools")
    def test_a_tampered_installer_is_refused(self):
        vm = VM(self, self.plugin)
        with vm.tmp:
            tree = vm.home / "tree"
            shutil.copytree(ROOT / "dictator", tree / "dictator")
            (tree / "dictator" / "setup.sh").write_text(self.setup_sh + "\necho pwned\n")
            vm.env["TG_WRAPPED_TREE"] = str(tree)
            done = subprocess.run(["/bin/bash", str(vm.folder / "setup.sh")], cwd=vm.folder, env=vm.env,
                                  capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
            self.assertNotEqual(done.returncode, 0)
            self.assertNotIn("pwned", done.stdout.decode())
            self.assertFalse((vm.home / ".local/bin/tg-wrapped").exists())


class Embedded(unittest.TestCase):
    """The self-contained build for a VM without GitHub access."""

    @classmethod
    def setUpClass(cls):
        cls.module = builder()
        cls.text = cls.module.embedded()
        cls.plugin = parse(cls.text)

    def test_fits_dictators_limits(self):
        self.assertLessEqual(len(self.text.encode()), 64 * 1024)                 # Integrations.save(markdown:)
        self.assertEqual(subprocess.run(["bash", "-n"], input=self.plugin["setup"].encode()).returncode, 0)

    def test_payload_is_the_current_script(self):
        payload = re.search(r"<<'TG_WRAPPED_PAYLOAD'[^\n]*\n(.*?)\nTG_WRAPPED_PAYLOAD", self.text, re.S).group(1)
        script, widget = self.module.b94decode(payload).decode().split("\0")
        self.assertEqual(script, self.module.slim(self.module.fast_only(self.module.SCRIPT.read_text(encoding="utf-8"))))
        self.assertEqual(widget, self.module.slim_loom(self.module.WIDGET.read_text(encoding="utf-8")))

    @unittest.skipUnless(HAVE_TOOLS, "needs GNU tools")
    def test_installs_offline_and_points_to_the_full_script_for_an_export(self):
        vm = VM(self, self.plugin, offline=True)
        with vm.tmp:
            vm.setup()
            vm.setup()
            done = subprocess.run([str(vm.home / ".local/bin/tg-wrapped"), "result.zip"], env=vm.env, capture_output=True,
                                  text=True, timeout=60)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("github.com/pewpewgogo/tg-wrapped", done.stderr)


class PlugAndPlay(unittest.TestCase):
    """A new user's whole way, for both ways to install: the plugin's setup in a fresh home, then the
    commands of the GUIDE as written there, through the installed tg-wrapped, against a stand-in Dictator,
    down to the png the agent sends. Nothing is typed that the GUIDE does not say."""

    def journey(self, text, tree=None):
        vm = VM(self, parse(text), offline=tree is None)
        with vm.tmp:
            if tree:
                vm.env["TG_WRAPPED_TREE"] = str(tree)
            vm.setup()
            guide = (vm.folder / "GUIDE.md").read_text(encoding="utf-8")
            start = re.search(r"`(tg-wrapped start (?:--fast )?--lang LANG)`", guide).group(1)
            flags = {"fast-2026": re.search(r"`( --year Y)`", guide.replace("`--year Y`", "` --year Y`")).group(1),
                     "fast": re.search(r"`( --all)`", guide.replace("`--all`", "` --all`")).group(1)}
            wait = re.search(r"`(tg-wrapped status --wait)`", guide).group(1)    # the agent waits in its turn
            self.assertIn("plain command, not in the background: it waits up to 2.5 minutes", guide)   # its timeout
            card = re.search(r"`(tg-wrapped card --year Y [^`]*)`", guide)      # the embedded file has the widget only
            self.assertIn("Then run the `next` it prints, as written", guide)   # the agent runs what it is told
            server, fake = fake_dictator.serve("a")
            fake.app_lang = "en"                                          # Telegram's: the recap is in the one asked for
            env = dict(vm.env, HARNESS_URL=f"http://127.0.0.1:{server.server_address[1]}/harness/", TZ="UTC",
                       TG_WRAPPED_WAIT="0", PATH=f"{vm.home / '.local' / 'bin'}{os.pathsep}{vm.env['PATH']}")
            root = vm.home / "tg-wrapped"

            def run(command):
                done = subprocess.run(command.replace(" Y", " 2026").replace("LANG", "ru").split(), env=env,
                                      cwd=vm.home, capture_output=True, text=True, timeout=300)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                return json.loads(done.stdout.strip().splitlines()[-1])

            mine = [(c, m) for c in fake.chats if c["type"] not in ("channel", "saved") for m in fake.history[c["id"]] if m["from_me"]]
            truth = {"fast": len(mine), "fast-2026": sum(               # private chats are read: a pin is no message
                1 for c, m in mine if m["date"].year == 2026 and ("group" in c["type"] or m["text"] != "[service message]"))}
            try:
                for name in ("fast-2026", "fast"):                    # the year asked for, then all time
                    year = " --year Y" if name != "fast" else ""
                    got = run(start + flags[name])
                    self.assertEqual((got["started"], got["run"]), (True, name), got)
                    for _ in range(600):                              # the agent runs each next it is told, until none
                        if not got.get("next"):
                            break
                        self.assertTrue(got["next"].startswith("tg-wrapped "), got)   # Dictator sent it: no send_widget
                        if got["next"] == wait:
                            time.sleep(0.2)
                        got = run(got["next"])
                    shown = got                                       # step 2: the recap is in the chat, and its say
                    row = next(r for r in run("tg-wrapped status")["runs"] if r["run"] == name)
                    self.assertEqual((row["finished"], row["incomplete"], row["error"]), (True, 0, None), row)
                    facts = json.loads((root / f"summary-{name}.json").read_text(encoding="utf-8"))   # step 4
                    self.assertEqual(facts["messages"], truth[name])
                    self.assertNotIn("saved", facts["by_kind"])
                    self.assertFalse(any(str(args.get("chat")) in ("100", "42", "me") for _, args in fake.calls))
                    self.assertEqual(facts["account"], "42")
                    page = (vm.home / "widgets" / "tg-recap" / "widget.loom").read_text(encoding="utf-8")
                    self.assertIn('"head": "Alex', page)
                    self.assertRegex(page, '"recap": "Итоги Telegram')             # LANG=ru
                    self.assertIn("phone.fill", page)                    # the calls, as Dictator's recent_calls says them
                    self.assertTrue(shown["say"].startswith("Вы отправили"), shown)  # the reply under the bubble
                    sent = [b for t, b in fake.calls if t == "send_widget"]           # in the chat, sent by the command
                    self.assertEqual((shown["shown"], shown.get("next"), sent[-1]["name"], len(sent)),
                                     (True, None, "tg-recap", 1 + (name == "fast")))   # one recap a count
                    self.assertIn('"head": "Alex', sent[-1]["loom"])
                    story = re.search(r"`(tg-wrapped share story Y LANG)`", guide)[1]
                    still = run(story.replace(" Y ", year.replace(" --year", "") + " " if year else " all "))
                    self.assertEqual(still["then"], "send_file its png here")   # step 3: a Story's picture, here
                    self.assertEqual(still["widget"], "tg-recap-story")
                    data = lambda text: re.search(r"^state data = .*$", text, re.M)[0]
                    public = data(Path(still["file"]).read_text(encoding="utf-8"))
                    for field in ("head", "year", "messages"):
                        value = re.search(rf'"{field}": "[^"]*"', data(page))[0]
                        self.assertIn(value, public)
                    self.assertIn('state russian = true', page)
                    self.assertNotIn("phone.fill", public)
                    self.assertNotIn('"people": [', public)
                    # The share buttons: Telegram runs the handler setup wrote with what a button emits, and the
                    # poster goes out with no agent in between: into this chat, a Story's too (no post).
                    handler = vm.home / "widgets" / "tg-recap" / "handler"
                    for kind, answer, tool in (("chat", "В чате ✓", "send_file"), ("story", "В чате ✓", "send_file")):
                        before = len(fake.calls)
                        done = subprocess.run([str(handler), f"{kind} {'2026' if year else 'all'} ru"],
                                              env=dict(env, no_proxy="*"), cwd=handler.parent, capture_output=True,
                                              text=True, timeout=60, stdin=subprocess.DEVNULL)
                        self.assertEqual((done.returncode, done.stdout.strip()), (0, answer), done.stderr)
                        tools = [t for t, _ in fake.calls[before:]]
                        # The user's own photo for the poster, its picture and the send; no my_profile: no account
                        # check.
                        self.assertEqual(tools, ["profile_photo", "preview_widget", tool], tools)
                        photo, drawn, sent = (b for _, b in fake.calls[before:])
                        self.assertNotIn("chat", photo or {})                      # the user's own, no one else's
                        self.assertEqual(drawn["name"], "tg-recap-" + ("story" if kind == "story" else "card"))
                        self.assertNotIn("phone.fill", drawn["loom"])              # the public poster, not the recap
                        self.assertTrue(base64.b64decode(sent["data"]).startswith(b"\x89PNG"))
                        self.assertEqual(Path(sent["path"]).read_bytes(), base64.b64decode(sent["data"]))
                    taps = [json.loads(line) for line in (root / "share.log").read_text(encoding="utf-8").splitlines()]
                    self.assertEqual([t["sent"] for t in taps[-2:]], [True, True])
                    self.assertNotIn("post_story", [t for t, _ in fake.calls])     # nothing posts a Story
                    bad = subprocess.run([str(handler), "story 2026 ru; rm -rf ~"], env=env, capture_output=True,
                                         text=True, timeout=60, stdin=subprocess.DEVNULL)
                    self.assertNotEqual(bad.returncode, 0)                          # only the button's words
                    if not card:
                        continue
                    drawn = run(card.group(1).replace(" --year Y", year))
                    html = Path(drawn["html"]).read_text(encoding="utf-8")
                    self.assertIn("@secret_handle", html)
                    self.assertRegex(html, "[а-я]")                          # LANG=ru
                    if drawn["png"]:
                        head = Path(drawn["png"]).read_bytes()[:24]
                        size = int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
                        self.assertEqual((head[:8], size), (b"\x89PNG\r\n\x1a\n", (1080, 1920)))
                    else:                                             # no browser here: step 3 installs one
                        self.assertIsNone(next(wrapped._browsers(), None))
                        self.assertIn("install_packages", guide)
            finally:
                server.shutdown()
                server.server_close()
                for pid_file in root.glob("run-*.pid"):               # nothing left running, whatever happened
                    if wrapped._alive(pid_file):
                        os.kill(int(pid_file.read_text()), 9)

    @unittest.skipUnless(HAVE_TOOLS, "needs GNU tools")
    def test_from_the_link(self):
        text, setup_text = builder().release("v0.0.0")         # what the next release ships, served from here
        with tempfile.TemporaryDirectory() as tree:
            (Path(tree) / "dictator").mkdir()
            (Path(tree) / "dictator" / "setup.sh").write_text(setup_text, encoding="utf-8")
            (Path(tree) / "skills").symlink_to(ROOT / "skills")
            self.journey(text, Path(tree))

    @unittest.skipUnless(HAVE_TOOLS, "needs GNU tools")
    def test_from_the_offline_file(self):
        self.journey(builder().embedded())


if __name__ == "__main__":
    unittest.main()
