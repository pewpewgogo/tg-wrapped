"""The repo doubles as an Agent Plugins 1.0 package and a skills tap. Keep it loadable."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "tg-wrapped"
sys.path.insert(0, str(SKILL / "scripts"))
import wrapped  # noqa: E402

NAME = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,62}[a-z0-9])?$")
MANIFEST_FIELDS = {"$schema", "name", "version", "description", "author", "homepage", "repository",
                   "license", "keywords", "extensions"}


def frontmatter(path):
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, f"{path} has no frontmatter"
    return dict(re.findall(r"^([a-z_]+):\s*(.+)$", match.group(1), re.M)), text[match.end():]


class Package(unittest.TestCase):
    def test_manifest_follows_agent_plugins_1_0(self):
        manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["$schema"], "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json")
        self.assertRegex(manifest["name"], NAME)
        self.assertNotIn("--", manifest["name"])
        self.assertNotIn("..", manifest["name"])
        self.assertLessEqual(set(manifest), MANIFEST_FIELDS)        # the schema is closed

    def test_every_skill_is_discoverable(self):
        skills = [d for d in (ROOT / "skills").iterdir() if d.is_dir() and not d.name.startswith((".", "_"))]
        self.assertTrue(skills)
        for skill in skills:
            meta, body = frontmatter(skill / "SKILL.md")
            self.assertEqual(meta["name"], skill.name)
            self.assertRegex(meta["name"], NAME)
            self.assertTrue(0 < len(meta["description"]) <= 1024)
            self.assertNotIn("<", meta["description"])
            self.assertLess(len(body.splitlines()), 500)

    def test_versions_agree(self):
        manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
        meta, _ = frontmatter(SKILL / "SKILL.md")
        self.assertEqual({manifest["version"], meta["version"]}, {wrapped.__version__})

    def test_fonts_ship_with_their_licenses(self):
        fonts = SKILL / "assets" / "fonts"
        for family in ("Unbounded", "Onest"):
            for subset in ("latin", "cyrillic"):
                self.assertTrue((fonts / f"{family}-{subset}.woff2").is_file())
            self.assertIn("SIL Open Font License", (fonts / f"OFL-{family}.txt").read_text(encoding="utf-8"))
        self.assertEqual(wrapped._fonts().count("@font-face"), 4)

    def test_card_is_one_self_contained_file(self):
        import make_demo
        s = wrapped.count(wrapped._row_message(r) for r in [
            {"date": "2026-01-01T10:00:00", "chat": "A", "from_me": True, "text": "hi"}])[0]
        page = wrapped.render(s)
        self.assertNotRegex(page, r'(src|href)="https?://')        # no network needed to open it
        self.assertNotIn("@import", page)
        self.assertTrue(make_demo.build()["chats"]["list"])


if __name__ == "__main__":
    unittest.main()
