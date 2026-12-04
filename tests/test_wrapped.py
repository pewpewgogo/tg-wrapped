"""Run from the repo root:  python3 -m unittest discover -s tests -v"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "tg-wrapped" / "scripts"))
import make_demo  # noqa: E402
import wrapped  # noqa: E402

ME = "user1"


def msg(i, date, sender="user1", **extra):
    m = {"id": i, "type": "message", "date": date, "from": "Me" if sender == ME else "Bo",
         "from_id": sender, "text": ""}
    m.update(extra)
    return m


def tiny_export():
    """Small enough to count by hand."""
    bo = [
        msg(1, "2025-12-31T10:00:00", text="old"),
        msg(2, "2026-03-01T10:00:00", "user2", text="hi"),
        msg(3, "2026-03-01T10:01:00", text="hello 😀", reactions=[
            {"type": "emoji", "emoji": "🔥", "count": 2, "recent": [{"from": "Me", "from_id": ME}]}]),
        msg(4, "2026-03-02T09:00:00", media_type="voice_message", duration_seconds=30),
        msg(5, "2026-03-03T09:00:00", media_type="sticker", sticker_emoji="🐸"),
        msg(6, "2026-03-03T09:05:00", text="these are not my words", forwarded_from="Someone"),
        msg(7, "2026-03-05T23:30:00", text="edited msg", edited="2026-03-05T23:31:00"),
        {"id": 8, "type": "service", "date": "2026-03-06T12:00:00", "actor": "Bo", "actor_id": "user2",
         "action": "phone_call", "duration_seconds": 120},
        {"id": 9, "type": "service", "date": "2026-03-06T13:00:00", "actor": "Bo", "actor_id": "user2",
         "action": "pin_message"},
    ]
    group = [
        msg(1, "2026-03-03T12:00:00", "user3", text="x", reactions=[
            {"type": "emoji", "emoji": "❤️", "count": 1, "recent": [{"from": "Me", "from_id": ME}]}]),
        msg(2, "2026-03-03T12:01:00", media_type="video_message", duration_seconds=10),
    ]
    saved = [msg(1, "2026-03-04T01:00:00", text="note to self")]
    return {
        "personal_information": {"user_id": 1, "first_name": "Me", "username": "@me"},
        "chats": {"list": [
            {"name": "Bo", "type": "personal_chat", "id": 10, "messages": bo},
            {"name": "G", "type": "private_group", "id": 11, "messages": group},
            {"name": None, "type": "saved_messages", "id": 12, "messages": saved},
        ]},
    }


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, data, name="result.json"):
        path = self.dir / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def stats(self, data, year=None, me=None, name="result.json"):
        _profile, messages = wrapped.read(self.write(data, name), me)
        return wrapped.count(messages, year)[0]


class Counting(Base):
    def test_hand_counted_export(self):
        s = self.stats(tiny_export())
        self.assertEqual(s["year"], 2026)
        self.assertEqual(s["messages"], 7)
        self.assertEqual(s["received"], 2)
        self.assertEqual(s["chats"], 3)
        self.assertEqual(s["messages_by_kind"], {"person": 5, "group": 1, "bot": 0, "channel": 0, "saved": 1})
        self.assertEqual((s["active_days"], s["streak"]), (5, 5))
        self.assertEqual(s["busiest_day"], ["2026-03-03", 3])
        self.assertEqual(s["peak_hour"], 9)
        self.assertEqual(s["voice"], {"count": 1, "seconds": 30})
        self.assertEqual(s["circles"], {"count": 1, "seconds": 10})
        self.assertEqual(s["stickers"], {"count": 1, "top": [["🐸", 1]]})
        self.assertEqual(s["calls"], {"count": 1, "seconds": 120})
        self.assertEqual(s["new_chats"], 2)
        self.assertEqual(s["top_chats"][0]["name"], "Bo")
        self.assertEqual(s["top_chats"][0]["sent"], 5)

    def test_forwards_are_not_your_words(self):
        s = self.stats(tiny_export())
        self.assertEqual(s["forwards"], 1)
        self.assertEqual(s["words"], 7)                      # hello 😀 / edited msg / note to self
        self.assertEqual(s["edited"], 1)
        self.assertAlmostEqual(s["edit_share"], 1 / 6, places=3)
        self.assertEqual(s["emoji"], [["😀", 1]])

    def test_reactions_split_into_received_and_given(self):
        r = self.stats(tiny_export())["reactions"]
        self.assertEqual((r["received"], r["received_top"]), (1, [["🔥", 1]]))   # own 🔥 not counted
        self.assertEqual((r["given"], r["given_top"]), (1, [["❤️", 1]]))

    def test_reply_time_is_measured_in_private_chats(self):
        _p, messages = wrapped.read(self.write(tiny_export()))
        year = wrapped.Year(2026)
        for m in messages:
            if m["dt"].year == 2026:
                year.add(m)
        self.assertEqual(year.reply_secs, [60])

    def test_live_back_and_forth_is_not_timed(self):
        chat = {"name": "Bo", "type": "personal_chat", "id": 10, "messages": [
            msg(1, "2026-05-01T10:00:00", "user2", text="you there?"),
            msg(2, "2026-05-01T10:00:20", "user2", text="hello??"),
            msg(3, "2026-05-01T10:05:00", text="here"),            # 300 s after the first ping
            msg(4, "2026-05-01T10:05:10", "user2", text="ok"),     # live chat from here on
            msg(5, "2026-05-01T10:05:15", text="so"),
            msg(6, "2026-05-02T09:00:00", "user2", text="morning"),
            msg(7, "2026-05-03T09:00:00", text="sorry, late"),     # a day later: not a reply
        ]}
        _p, messages = wrapped.read(self.write({"personal_information": {"user_id": 1}, "chats": {"list": [chat]}}))
        year = wrapped.Year(2026)
        for m in messages:
            year.add(m)
        self.assertEqual(year.reply_secs, [300])

    def test_emoji_sequences_count_as_one(self):
        family, flag, thumb = "\U0001F468\u200D\U0001F469\u200D\U0001F467", "\U0001F1EC\U0001F1E7", "\U0001F44D\U0001F3FD"
        found = wrapped.EMOJI.findall(f"hi {family} ok {flag}{thumb} \u2764\uFE0F 100% #1 (c)")
        self.assertEqual(found, [family, flag, thumb, "\u2764\uFE0F"])

    def test_year_can_be_chosen(self):
        self.assertEqual(self.stats(tiny_export(), year=2025)["messages"], 1)
        with self.assertRaises(SystemExit):
            self.stats(tiny_export(), year=2019)

    def test_january_run_reports_the_year_that_just_ended(self):
        data = tiny_export()
        data["chats"]["list"][0]["messages"].append(msg(99, "2027-01-02T10:00:00", text="happy new year"))
        self.assertEqual(self.stats(data)["year"], 2026)

    def test_owner_is_inferred_without_account_info(self):
        data = tiny_export()
        del data["personal_information"]
        self.assertEqual(self.stats(data)["messages"], 7)

    def test_single_chat_export_needs_me(self):
        chat = tiny_export()["chats"]["list"][0]
        with self.assertRaises(SystemExit):
            self.stats(chat)
        self.assertEqual(self.stats(chat, me="Me")["messages"], 5)
        self.assertEqual(self.stats(chat, me="1")["messages"], 5)

    def test_jsonl_rows_give_the_same_numbers(self):
        rows = [
            {"date": "2026-03-01T10:00:00", "chat": "Bo", "chat_type": "person", "from_me": False, "text": "hi"},
            {"date": "2026-03-01T10:01:00", "chat": "Bo", "chat_type": "person", "from_me": True,
             "text": "hello 😀", "reactions": [{"emoji": "🔥", "count": 2, "mine": True}]},
            {"date": "2026-03-02T09:00:00", "chat": "Bo", "chat_type": "person", "from_me": True,
             "media": "voice_message", "duration": 30},
            {"date": "2026-03-03T12:01:00", "chat": "G", "chat_type": "group", "from_me": True,
             "media": "sticker", "sticker_emoji": "🐸", "reactions": 3},
            {"date": "2026-03-06T12:00:00", "chat": "Bo", "chat_type": "person", "call_duration": 120},
        ]
        path = self.dir / "messages.jsonl"
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
        s = wrapped.count(wrapped.read(path)[1])[0]
        self.assertEqual((s["messages"], s["received"], s["chats"]), (3, 1, 2))
        self.assertEqual(s["voice"], {"count": 1, "seconds": 30})
        self.assertEqual(s["reactions"]["received"], 4)
        self.assertEqual(s["calls"]["seconds"], 120)

    def test_left_chats_count_too(self):
        data = tiny_export()
        data["left_chats"] = {"list": [{"name": "Old group", "type": "public_supergroup", "id": 13,
                                        "messages": [msg(1, "2026-03-02T15:00:00", text="bye")]}]}
        s = self.stats(data)
        self.assertEqual((s["messages"], s["chats"]), (8, 4))

    def test_zipped_export_is_read_in_place(self):
        import zipfile
        archive = self.dir / "DataExport.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("DataExport_2026-12-04/result.json", json.dumps(tiny_export(), ensure_ascii=False))
            z.writestr("__MACOSX/DataExport_2026-12-04/._result.json", "junk")
            z.writestr("DataExport_2026-12-04/chats/chat_01/photos/p.jpg", "not needed")
        s = wrapped.count(wrapped.read(archive)[1])[0]
        self.assertEqual(s["messages"], 7)
        self.assertFalse((self.dir / "DataExport" / "DataExport_2026-12-04" / "chats").exists())

    def test_day_tallies_mix_with_real_messages(self):
        rows = [
            {"date": "2026-03-01", "chat": "G", "chat_type": "group", "from_me": True, "count": 40},
            {"date": "2026-03-02", "chat": "G", "chat_type": "group", "from_me": True, "count": 10},
            {"date": "2026-03-02T21:15:00", "chat": "Bo", "chat_type": "person", "from_me": True,
             "media": "voice_message", "duration": 30},
            {"date": "2026-03-04T21:40:00", "chat": "Bo", "chat_type": "person", "from_me": True, "text": "hi"},
        ]
        path = self.dir / "messages.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        s = wrapped.count(wrapped.read(path)[1])[0]
        self.assertEqual((s["messages"], s["chats"], s["active_days"], s["streak"]), (52, 2, 3, 2))
        self.assertEqual(s["busiest_day"], ["2026-03-01", 40])
        self.assertEqual(s["top_chats"][0]["name"], "G")
        self.assertEqual((s["peak_hour"], s["voice"]["count"]), (21, 1))      # from the two real messages
        self.assertAlmostEqual(s["detail_coverage"], 2 / 52, places=3)
        self.assertIn("card day", wrapped.render(s))

    def test_tallies_alone_still_make_a_card(self):
        path = self.dir / "messages.jsonl"
        path.write_text(json.dumps({"date": "2026-05-05", "chat": "G", "from_me": True, "count": 9}), encoding="utf-8")
        s = wrapped.count(wrapped.read(path)[1])[0]
        self.assertEqual((s["messages"], s["peak_hour"], s["detail_coverage"]), (9, None, 0))
        self.assertNotIn("None", wrapped.render(s))

    def test_not_an_export(self):
        with self.assertRaises(SystemExit):
            self.stats({"hello": "world"})


class Harness(unittest.TestCase):
    """probe and call talk to Dictator's local tool endpoint; here a stand-in answers."""

    @classmethod
    def setUpClass(cls):
        import http.server
        import threading
        cls.calls = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
                tool = self.path.rsplit("/", 1)[-1]
                cls.calls.append((self.path, body))
                results = {
                    "my_profile": {"id": 42, "username": "secret_handle", "name": "Private Name"},
                    "list_chats": {"chats": [{"id": 7, "title": "Private Chat Title", "type": "group"}]},
                    "message_counts": {"count": 12},
                    "read_messages": {"messages": [{"id": 1, "date": "2026-03-01T10:00:00", "text": "private words",
                                                    "from_me": True},
                                                   {"id": 2, "date": "2026-03-01T10:01:00", "media": {"type": "voice", "duration": 3}}]},
                }
                reply = {"ok": True, "result": results[tool]} if tool in results else {"ok": False, "error": "no such tool"}
                data = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.old = os.environ.get("HARNESS_URL")
        os.environ["HARNESS_URL"] = f"http://127.0.0.1:{cls.server.server_address[1]}/harness/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        if cls.old is None:
            del os.environ["HARNESS_URL"]
        else:
            os.environ["HARNESS_URL"] = cls.old

    def test_call_posts_arguments_and_returns_the_result(self):
        self.assertEqual(wrapped.harness("message_counts", {"chat": 7, "from": 42}), {"count": 12})
        self.assertEqual(self.calls[-1], ("/harness/telegram/message_counts", {"chat": 7, "from": 42}))
        with self.assertRaises(RuntimeError):
            wrapped.harness("nope")

    def test_probe_prints_shapes_and_no_content(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(wrapped.main(["probe"]), 0)
        text = out.getvalue()
        shapes = json.loads(text)
        for private in ("secret_handle", "Private", "private words"):
            self.assertNotIn(private, text)
        self.assertEqual(shapes["list_chats"]["chats"][0], {"id": "int", "title": "str[18]", "type": "group"})
        self.assertEqual(shapes["read_messages"]["messages"][0]["media"], {"type": "voice", "duration": "int"})
        self.assertTrue(shapes["recent_calls"].startswith("error"))
        self.assertIn(("/harness/telegram/message_counts", {"chat": 7, "since": shapes and f"{__import__('datetime').date.today().year}-01-01", "from": 42}),
                      self.calls)


class Drawing(Base):
    def test_demo_renders_in_every_theme_and_language(self):
        _p, messages = wrapped.read(self.write(make_demo.build()))
        s = wrapped.count(messages)[0]
        self.assertGreater(s["messages"], 10000)
        for theme in ("day", "night"):
            for lang in wrapped.TEXT:
                page = wrapped.render(s, "@yourname", None, theme, lang)
                self.assertIn(f'class="card {theme}"', page)
                self.assertIn(wrapped.Words(lang).num(s["messages"]), page)
                self.assertIn("Ship It Crew", page)
        private = wrapped.render(s, "@yourname", private=True)
        self.assertNotIn("Ship It Crew", private)
        self.assertNotIn("Mira", private)

    def test_every_persona_has_words_in_every_language(self):
        s = self.stats(tiny_export())
        for lang in wrapped.TEXT:
            w = wrapped.Words(lang)
            for key in wrapped.TEXT["en"]["persona"]:
                s["persona"] = {"key": key}
                name, emoji, why = w.persona(s)
                self.assertTrue(name and emoji and why)
                self.assertNotIn("{", why)

    def test_chat_names_are_escaped(self):
        data = tiny_export()
        data["chats"]["list"][0]["name"] = "<script>alert(1)</script>"
        page = wrapped.render(self.stats(data), "@me")
        self.assertNotIn("<script>alert(1)</script>", page)

    def test_cli_writes_html_and_json(self):
        out = self.dir / "card.html"
        code = wrapped.main([str(self.write(tiny_export())), "--out", str(out), "--theme", "night"])
        self.assertEqual(code, 0)
        self.assertIn("<main", out.read_text(encoding="utf-8"))
        saved = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(saved["messages"], 7)
        self.assertIn("name", saved["persona"])


if __name__ == "__main__":
    unittest.main()
