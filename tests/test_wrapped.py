"""Run from the repo root:  python3 -m unittest discover -s tests -v"""
import json
import math
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "tg-wrapped" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["TG_WRAPPED_WAIT"] = "0"                                # no real waiting for Telegram in tests
import fake_dictator  # noqa: E402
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
        self.assertEqual(s["messages"], 6)
        self.assertEqual(s["received"], 2)
        self.assertEqual(s["chats"], 2)
        self.assertEqual(s["messages_by_kind"], {"person": 5, "group": 1, "bot": 0, "channel": 0, "saved": 0})
        self.assertEqual((s["active_days"], s["streak"]), (4, 3))
        self.assertEqual(s["busiest_day"], ["2026-03-03", 3])
        self.assertEqual(s["peak_hour"], 9)
        self.assertEqual(s["voice"], {"count": 1, "seconds": 30})
        self.assertEqual(s["circles"], {"count": 1, "seconds": 10})
        self.assertEqual(s["stickers"], {"count": 1, "top": [["🐸", 1]]})
        self.assertEqual({k: s["calls"][k] for k in ("count", "seconds", "longest_sec", "longest_with")},
                         {"count": 1, "seconds": 120, "longest_sec": 120, "longest_with": "Bo"})
        self.assertEqual(s["new_chats"], 1)
        self.assertEqual(s["top_chats"][0]["name"], "Bo")
        self.assertEqual(s["top_chats"][0]["sent"], 5)

    def test_forwards_are_not_your_words(self):
        s = self.stats(tiny_export())
        self.assertEqual(s["forwards"], 1)
        self.assertEqual(s["words"], 4)                      # hello 😀 / edited msg
        self.assertEqual(s["edited"], 1)
        self.assertAlmostEqual(s["edit_share"], 1 / 5, places=3)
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
        self.assertEqual(self.stats(data)["messages"], 6)

    def test_saved_export_skips_owner_inference_and_message_parsing(self):
        data = tiny_export()
        del data["personal_information"]
        # A different sender would misidentify the account. A missing date would fail parsing.
        data["chats"]["list"][-1]["messages"] = [{"from_id": "user2"}]
        data["left_chats"] = {"list": [{"is_self": True, "messages": [{"from_id": "user3"}]}]}
        self.assertEqual(self.stats(data)["messages"], 6)
        del data["chats"]["list"][1]                     # one ordinary chat cannot identify the owner
        with self.assertRaisesRegex(SystemExit, "Pass --me"):
            self.stats(data)

    def test_saved_rows_are_skipped_before_tallies_and_message_parsing(self):
        self.write({"id": 42}, "profile.json")
        rows = [{"chat": alias, "count": 120} for alias in
                ("me", "@me", "self", "saved", "Saved Messages", "saved_messages", "Избранное")]
        rows += [{"chat_type": "saved"}, {"chat_type": "saved_messages"}, {"chat_id": "42"},
                 {"chat_type": "person", "is_saved_messages": True},
                 {"date": "2026-03-01", "chat": "Saved Messages", "chat_type": "group", "count": 3},
                 {"date": "2026-03-01", "chat": "Bo", "id": 42, "from_me": True}]
        path = self.dir / "messages.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
        for source in (path, self.write(rows, "messages.json")):
            s = wrapped.count(wrapped.read(source)[1])[0]
            self.assertEqual((s["messages"], s["chats"], s["messages_by_kind"]["saved"]), (4, 2, 0))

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
        self.assertEqual((s["messages"], s["chats"]), (7, 3))

    def test_zipped_export_is_read_in_place(self):
        import zipfile
        archive = self.dir / "DataExport.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("DataExport_2026-12-04/result.json", json.dumps(tiny_export(), ensure_ascii=False))
            z.writestr("__MACOSX/DataExport_2026-12-04/._result.json", "junk")
            z.writestr("DataExport_2026-12-04/chats/chat_01/photos/p.jpg", "not needed")
        s = wrapped.count(wrapped.read(archive)[1])[0]
        self.assertEqual(s["messages"], 6)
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
            import importlib.util
            spec = importlib.util.spec_from_file_location("probe", Path(__file__).resolve().parent.parent / "tools" / "probe.py")
            tool = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tool)
            self.assertEqual(tool.probe(), 0)
        text = out.getvalue()
        shapes = json.loads(text)
        for private in ("secret_handle", "Private", "private words"):
            self.assertNotIn(private, text)
        self.assertEqual(shapes["list_chats"]["chats"][0], {"id": "int", "title": "str[18]", "type": "group"})
        self.assertEqual(shapes["read_messages"]["messages"][0]["media"], {"type": "voice", "duration": "int"})
        self.assertTrue(shapes["recent_calls"].startswith("error"))
        self.assertNotIn("read_messages me", shapes)
        self.assertFalse(any(str(args.get("chat")) in ("42", "me") for _, args in self.calls))
        self.assertIn(("/harness/telegram/message_counts", {"chat": 7, "since": shapes and f"{__import__('datetime').date.today().year}-01-01", "from": 42}),
                      self.calls)


class Extras(Base):
    """Channels, own posts, stories, gifts, and the superlatives on the poll."""

    ROWS = [
        {"date": "2026-03-01T10:00:00", "chat": "Mira", "chat_type": "person", "from_me": True, "text": "hi"},
        {"date": "2026-03-02T10:00:00", "chat": "Mira", "chat_type": "person", "from_me": False, "text": "yo",
         "reactions": [{"emoji": "🔥", "count": 1, "mine": True}]},
        {"date": "2026-03-03T10:00:00", "chat": "Mira", "chat_type": "person", "from_me": True, "text": "ok"},
        {"date": "2026-03-01", "chat": "Tom", "chat_type": "person", "from_me": True, "count": 9},
        {"date": "2026-03-01", "chat": "Crew", "chat_type": "group", "from_me": True, "count": 4},
        {"date": "2026-03-01", "chat": "Crew", "chat_type": "group", "from_me": False, "count": 500},
        {"date": "2026-04-01T10:00:00", "chat": "Mira", "chat_type": "person", "call_duration": 3047},
        {"date": "2026-04-02T10:00:00", "chat": "Tom", "chat_type": "person", "call_duration": 60},
        {"channel": "Pixel Weather", "posts": 365, "unread": 5},
        {"channel": "Tiny Deploys", "posts": 100, "read": 40},
        {"channel": "No Numbers"},
        {"post": "Alex Ships", "date": "2026-05-02T10:00:00", "views": 5400, "reactions": [{"emoji": "🔥", "count": 120}],
         "comments": 14, "forwards": 9},
        {"post": "Alex Ships", "date": "2026-05-03T10:00:00", "views": 600, "reactions": 7},
        {"post": "Alex Ships", "date": "2025-05-03T10:00:00", "views": 99999},
        {"story": True, "date": "2026-02-02", "views": 312},
        {"gift": "received", "date": "2026-03-08", "stars": 500, "from": "Mira", "collectible": True},
        {"gift": "sent", "date": "2026-03-09", "stars": 250, "to": "Tom"},
        {"gift": "sent", "date": "2025-03-09", "stars": 1, "to": "Tom"},
    ]

    def rows(self, rows=None, name="rows.jsonl"):
        path = self.dir / name
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows or self.ROWS), encoding="utf-8")
        return path

    def test_the_rest_of_telegram_is_counted_for_the_year(self):
        s = wrapped.count(wrapped.read(self.rows())[1], 2026)[0]
        self.assertEqual(s["messages"], 15)
        self.assertEqual(s["channels"]["followed"], 3)
        self.assertEqual((s["channels"]["posts"], s["channels"]["read"]), (465, 400))
        self.assertEqual(s["channels"]["top"][0], {"name": "Pixel Weather", "posts": 365, "read": 360})
        self.assertEqual((s["posts"]["count"], s["posts"]["views"], s["posts"]["reactions"]), (2, 6000, 127))
        self.assertEqual(s["posts"]["top"]["views"], 5400)
        self.assertEqual(s["stories"], {"count": 1, "views": 312, "reactions": 0})
        self.assertEqual(s["gifts"]["received"], {"count": 1, "stars": 500, "collectibles": 1, "top": ["Mira", 1],
                                                  "list": [{"stars": 500, "from": "Mira", "collectible": True}]})
        self.assertEqual(s["gifts"]["sent"]["count"], 1)
        self.assertEqual(s["reactions"]["given"], 1)

    def test_superlatives(self):
        s = wrapped.count(wrapped.read(self.rows())[1], 2026)[0]
        self.assertEqual((s["top_person"]["name"], s["top_person"]["days"]), ("Mira", 3))      # most days, not most messages
        self.assertEqual((s["top_group"]["name"], s["top_group"]["messages"]), ("Crew", 504))
        self.assertEqual((s["calls"]["longest_sec"], s["calls"]["longest_with"]), (3047, "Mira"))

    def test_they_reach_the_card(self):
        s = wrapped.count(wrapped.read(self.rows())[1], 2026)[0]
        page = wrapped.render(s, "@me")
        for text in ("3 channels, 400 posts read", "2 posts, 6K views", "1 gift in, 1 out", "longest call 50 min",
                     "most frequent · 3 days", "most popular · 504 messages", "gave 1"):
            self.assertIn(text, page)
        self.assertEqual(page.count('class="opt"'), 3)
        ru = wrapped.render(s, "@me", lang="ru")
        self.assertIn("3 канала", ru)
        self.assertNotIn("{", ru.split("</style>")[1])

    def test_a_card_without_them_keeps_four_chats_and_no_row(self):
        s = self.stats(make_demo.build())
        page = wrapped.render(s, "@me")
        self.assertNotIn('class="more"', page)
        self.assertEqual(page.count('class="opt"'), 4)

    def test_an_export_and_extra_rows_are_counted_together(self):
        export = self.write(tiny_export())
        extra = self.rows([{"channel": "Pixel Weather", "posts": 10, "unread": 1},
                           {"gift": "received", "date": "2026-03-08", "stars": 5}], "extras.jsonl")
        out = self.dir / "card.html"
        self.assertEqual(wrapped.main([str(export), str(extra), "--out", str(out)]), 0)
        saved = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual((saved["messages"], saved["channels"]["read"], saved["gifts"]["received"]["count"]), (6, 9, 1))


class CardSet(Base):
    """The basic card is for everyone; the others appear only when there is something to show."""

    def demo(self):
        export = self.write(make_demo.build())
        extras = self.dir / "extras.jsonl"
        extras.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in make_demo.extras()), encoding="utf-8")
        return export, extras

    def test_a_quiet_account_gets_only_the_basic_card(self):
        self.assertEqual(wrapped.cards_for(self.stats(tiny_export())), [])

    def test_the_demo_year_fills_every_card_in_both_languages(self):
        export, extras = self.demo()
        import itertools
        s = wrapped.count(itertools.chain(wrapped.read(export)[1], wrapped.read(extras)[1]))[0]
        self.assertEqual(wrapped.cards_for(s), list(wrapped.CARDS))
        self.assertEqual(s["calls"]["incoming"] + s["calls"]["outgoing"], s["calls"]["count"])
        self.assertGreater(s["calls"]["missed"], 0)
        self.assertEqual(s["bots"]["commands"][0][0], "/today")
        for kind in wrapped.CARDS:
            for lang in wrapped.TEXT:
                for theme in ("day", "night"):
                    page = wrapped.render_card(kind, s, "@yourname", theme, lang)
                    body = page.split("</style>")[1]
                    self.assertIn(f'class="card {theme} x s-chat"', page)
                    self.assertNotIn("{", body, (kind, lang))
                    self.assertNotIn("None", body, (kind, lang))
        self.assertIn("Tiny Deploys", wrapped.render_card("channels", s))
        self.assertIn("/today", wrapped.render_card("bots", s))
        self.assertIn("50 min with Mira", wrapped.render_card("calls", s))

    def test_private_cards_name_nobody(self):
        export, extras = self.demo()
        import itertools
        s = wrapped.count(itertools.chain(wrapped.read(export)[1], wrapped.read(extras)[1]))[0]
        for kind in wrapped.CARDS:
            body = wrapped.render_card(kind, s, "@yourname", private=True).split("</style>")[1]
            for name in ("Mira", "Tom H.", "Tiny Deploys", "Expense Tracker", "Alex Ships", "Noor", "Мама"):
                self.assertNotIn(name, body, kind)

    def test_cli_writes_every_card_it_has_data_for(self):
        export, extras = self.demo()
        out = self.dir / "w.html"
        import contextlib
        import io
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.assertEqual(wrapped.main([str(export), str(extras), "--out", str(out)]), 0)
        report = json.loads(printed.getvalue())
        self.assertEqual([c["name"] for c in report["cards"]], ["basic"] + list(wrapped.CARDS))
        for card in report["cards"]:
            self.assertTrue(Path(card["html"]).is_file())
        with contextlib.redirect_stdout(io.StringIO()):
            wrapped.main([str(export), str(extras), "--out", str(self.dir / "b.html"), "--cards", "basic"])
        self.assertFalse((self.dir / "b-calls.html").exists())


class Looks(Base):
    """Four looks over the same cards; one is picked at random unless it is named."""

    def year(self):
        import itertools
        export = self.write(make_demo.build())
        extras = self.dir / "extras.jsonl"
        extras.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in make_demo.extras()), encoding="utf-8")
        return export, extras, wrapped.count(itertools.chain(wrapped.read(export)[1], wrapped.read(extras)[1]))[0]

    def test_every_look_draws_every_card(self):
        _export, _extras, s = self.year()
        self.assertEqual(wrapped.STYLES, ("chat", "stickers", "wire", "plane"))
        for style in wrapped.STYLES:
            pages = [wrapped.render(s, "@yourname", theme=theme, lang=lang, style=style)
                     for theme in ("day", "night") for lang in wrapped.TEXT]
            pages += [wrapped.render_card(kind, s, "@yourname", "night", "ru", style=style) for kind in wrapped.CARDS]
            for page in pages:
                self.assertIn(f"s-{style}\">", page)
                self.assertIn("22,925" if "lang=\"en\"" in page and "My 2026" in page else "2026", page)
                self.assertEqual("font-family:'Martian Mono'" in page, style == "wire")
                self.assertEqual("font-family:'Unbounded'" in page, style != "wire")
                self.assertNotIn("PATH_", page)

    def test_the_look_is_random_unless_named(self):
        export, extras, _s = self.year()
        import contextlib
        import io
        seen = set()
        for i in range(24):
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                wrapped.main([str(export), str(extras), "--out", str(self.dir / f"r{i}.html"), "--cards", "basic"])
            seen.add(json.loads(printed.getvalue())["style"])
        self.assertTrue(seen <= set(wrapped.STYLES))
        self.assertGreater(len(seen), 1)
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            wrapped.main([str(export), str(extras), "--out", str(self.dir / "w.html"), "--style", "wire"])
        report = json.loads(printed.getvalue())
        self.assertEqual(report["style"], "wire")
        for card in report["cards"]:
            self.assertIn("s-wire", Path(card["html"]).read_text(encoding="utf-8"))


class Collecting(Base):
    """`tg-wrapped collect` against a stand-in for Dictator's tools."""

    def setUp(self):
        super().setUp()
        import time
        self.zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"                             # Dictator's VM keeps UTC; the stand-in answers in UTC
        time.tzset()

    def tearDown(self):
        import time
        if self.zone is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = self.zone
        time.tzset()
        super().tearDown()

    def collect(self, variant="a", offset=0, tag="", **options):
        server, fake = fake_dictator.serve(variant, offset=offset)
        old = os.environ.get("HARNESS_URL")
        os.environ["HARNESS_URL"] = f"http://127.0.0.1:{server.server_address[1]}/harness/"
        try:
            out = self.dir / (variant + tag) / "messages.jsonl"
            out.parent.mkdir(exist_ok=True)
            reports = []
            for _ in range(60):
                reports.append(wrapped.Collector(2026, out, say=lambda text: None, **options).run())
                if reports[-1]["done"]:
                    break
            s = wrapped.count(wrapped.read(out)[1], 2026)[0]
            return reports, s, fake, out
        finally:
            server.shutdown()
            if old is None:
                del os.environ["HARNESS_URL"]
            else:
                os.environ["HARNESS_URL"] = old

    def truth(self, fake):
        year = [(c, m) for c in fake.chats for m in fake.history[c["id"]] if m["date"].year == 2026]
        return {
            "sent": sum(1 for c, m in year if c["type"] not in ("channel", "saved") and m["from_me"] and m["text"] != "[service message]"),
            "crew": sum(1 for c, m in year if c["id"] == -301 and m["text"] != "[service message]"),
            "mira": sum(1 for c, m in year if c["id"] == 201 and m["text"] != "[service message]"),
            "own": sum(1 for c, m in year if c["id"] == -503 and m["from_me"]),
            "pixel": sum(1 for c, m in year if c["id"] == -501),
        }

    def test_both_result_shapes_give_the_true_numbers(self):
        for variant in ("a", "b"):
            reports, s, fake, out = self.collect(variant)
            t = self.truth(fake)
            self.assertEqual(len(reports), 1, variant)
            self.assertEqual(s["messages"], t["sent"], variant)
            self.assertFalse(any(str(args.get("chat")) == "100" for _, args in fake.calls))
            self.assertEqual(s["messages_by_kind"]["saved"], 0)
            self.assertEqual(reports[0]["messages"], t["sent"], variant)
            self.assertGreaterEqual(s["detail_coverage"], 0.8, variant)
            self.assertEqual((s["top_group"]["name"], s["top_group"]["messages"]), ("Ship It Crew", t["crew"]), variant)
            self.assertEqual((s["top_person"]["name"], s["top_person"]["messages"]), ("Mira", t["mira"]), variant)
            self.assertEqual(s["posts"]["count"], t["own"], variant)
            self.assertEqual(s["channels"]["followed"], 2, variant)
            self.assertEqual(s["channels"]["top"][-1], {"name": "Pixel Weather", "posts": t["pixel"], "read": t["pixel"] - 4}, variant)
            self.assertEqual((s["calls"]["count"], s["calls"]["longest_sec"], s["calls"]["longest_with"]), (2, 3047, "Mira"), variant)
            self.assertEqual((s["gifts"]["received"]["count"], s["gifts"]["sent"]["count"], s["stories"]["count"]), (1, 1, 1), variant)
            self.assertGreater(s["voice"]["seconds"], 0, variant)
            self.assertGreater(s["stickers"]["count"], 0, variant)
            self.assertGreater(s["reactions"]["received"], 0, variant)
            report = json.dumps(reports[0], ensure_ascii=False)
            shapes = (out.parent / "shapes.json").read_text(encoding="utf-8")
            for private in ("private words", "Mira", "Ship It Crew"):
                self.assertNotIn(private, report, variant)
                self.assertNotIn(private, shapes, variant)

    def test_a_run_that_hits_its_time_limit_continues(self):
        whole, expected, _fake, _out = self.collect("a")
        import time
        ticks, real_clock, real_call = [0], time.monotonic, wrapped.harness

        def slow(*args, **kwargs):                           # every tool call takes one "second"
            ticks[0] += 1
            return real_call(*args, **kwargs)

        time.monotonic, wrapped.harness = (lambda: ticks[0]), slow
        try:
            reports, s, _fake, _out = self.collect("b", minutes=0.4)
        finally:
            time.monotonic, wrapped.harness = real_clock, real_call
        self.assertGreaterEqual(len(reports), 2)
        self.assertFalse(reports[0]["done"])
        self.assertIn("left", reports[0])
        self.assertTrue(reports[-1]["done"])
        for key in ("messages", "received", "active_days", "streak", "voice", "top_person", "top_group"):
            self.assertEqual(s[key], expected[key], key)

    def test_hours_follow_the_users_clock(self):
        _r, utc, _f, _o = self.collect("a")
        for offset in (3, -5):
            reports, s, _fake, _out = self.collect("b", offset=offset, tag=str(offset))
            self.assertEqual(reports[-1]["utc_offset_hours"], offset)
            turned = utc["hours"][-offset:] + utc["hours"][:-offset]
            # a few messages around New Year land in the neighbouring year once the clock moves
            self.assertLess(sum(abs(a - b) for a, b in zip(s["hours"], turned)), 8)
        reports, s, _fake, _out = self.collect("a", offset=3, tag="tz", tz=wrapped._zone("+03:00"))
        self.assertNotIn("utc_offset_hours", reports[-1])
        self.assertLess(sum(abs(a - b) for a, b in zip(s["hours"], utc["hours"][-3:] + utc["hours"][:-3])), 8)

    def test_dictator_media_tags_and_reaction_strings(self):
        w = wrapped
        m = w._row_message({"date": "2026-03-01T10:00:00Z", "chat": "Mira", "text": "[photo] look https://x.io"})
        self.assertEqual((m["media"], m["text"], m["links"]), ("photo", "look https://x.io", 1))
        m = w._row_message({"date": "2026-03-01T10:00:00Z", "chat": "Mira", "text": "[voice message]"})
        self.assertEqual(m["media"], "voice_message")
        self.assertEqual([r["count"] for r in w._reactions({"reactions": "👍 3, custom 2"})], [3, 2])

    def test_start_runs_in_the_background_and_status_reports(self):
        server, fake = fake_dictator.serve("a")
        old_url, old_home = os.environ.get("HARNESS_URL"), os.environ.get("HOME")
        os.environ["HARNESS_URL"] = f"http://127.0.0.1:{server.server_address[1]}/harness/"
        os.environ["HOME"] = str(self.dir / "home-bg")
        try:
            import contextlib, io, time
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                wrapped.main(["start", "--fast", "--year", "2026"])
            self.assertTrue(json.loads(buf.getvalue())["started"])
            for _ in range(240):
                time.sleep(0.5)
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    wrapped.main(["status"])
                run = json.loads(buf.getvalue())["runs"][0]
                if run["finished"] or not run["running"]:
                    break
            self.assertTrue(run["finished"], run)
            self.assertEqual((run["run"], run["incomplete"], run["error"]), ("fast-2026", 0, None))
            self.assertEqual(json.loads(Path(run["summary"]).read_text())["year"], 2026)
        finally:
            server.shutdown()
            os.environ["HOME"] = old_home
            if old_url is None:
                del os.environ["HARNESS_URL"]
            else:
                os.environ["HARNESS_URL"] = old_url

    def test_start_waits_for_a_short_count(self):
        # The agent waits in its own turn: a job it leaves in the background wakes nobody when it ends.
        server, fake = fake_dictator.serve("a")
        old = {k: os.environ.get(k) for k in ("HARNESS_URL", "HOME", "TG_WRAPPED_WAIT")}
        os.environ.update(HARNESS_URL=f"http://127.0.0.1:{server.server_address[1]}/harness/",
                          HOME=str(self.dir / "home-wait"), TG_WRAPPED_WAIT="0.2")   # up to 20 s here
        try:
            import contextlib, io
            from unittest import mock

            def said(*argv):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf), mock.patch.object(wrapped, "_recap_year", return_value=2026):
                    wrapped.main(list(argv))
                return json.loads(buf.getvalue())
            got = said("start", "--fast")                            # no year named: the user picks it on a card
            self.assertEqual((got["asked"], got["reply"]), ("year", "Выберите год на карточке."), got)
            card = next(args for tool, args in fake.calls if tool == "send_widget")["loom"]
            self.assertIn('state head = "Итоги Telegram"', card)
            self.assertIn('state question = "За какой год считаем?"', card)
            years = re.search(r"^state years = \[(.*)\]$", card, flags=re.M).group(1).split(", ")
            asks = re.findall(r'"([^"]+)"', re.search(r"^state asks = \[(.*)\]$", card, flags=re.M).group(1))
            self.assertEqual(years, [str(y) for y in range(2026, 2012, -1)])   # newest first, back to 2013
            self.assertEqual(asks, [f"Итоги {y}: tg-wrapped recap {y}" for y in years])   # the year shown, asked
            self.assertIn("state at = 0", card)                                # the arrows start at this year
            self.assertIn('state go = "Посчитать"', card)
            self.assertIn('state askAll = "За всё время: tg-wrapped recap all"', card)
            self.assertTrue(all(len(a.encode()) <= 60 and not a.startswith("/")
                                for a in asks + ["За всё время: tg-wrapped recap all"]))   # emit("ask")
            self.assertFalse(list((self.dir / "home-wait" / "tg-wrapped").glob("run-*.pid")))   # nothing counted yet
            got = said(*asks[0].split(": ", 1)[1].split()[1:])      # the tap: "Итоги 2026: tg-wrapped recap 2026"
            self.assertEqual((got["run"], got["started"], got["running"], got["finished"], got["incomplete"],
                              got["error"]), ("fast-2026", True, False, True, 0, None), got)
            self.assertEqual(got["lang"], "ru")                      # Telegram's language, kept for widget
            self.assertEqual((got["shown"], got.get("next")), (True, None))   # done in time: the recap is in the chat
            self.assertTrue(got["say"].startswith("Вы отправили"), got)
            self.assertNotIn("messages", got)                        # no stale progress next to the recap's count
            self.assertEqual((self.dir / "home-wait" / "tg-wrapped" / "lang").read_text(), "ru")
            self.assertEqual(json.loads(Path(got["summary"]).read_text())["year"], 2026)
            got = said("start", "--all", "--lang", "en")             # all time, in the user's language
            self.assertEqual((got["run"], got["finished"], got["lang"], got["shown"], got.get("next")),
                             ("fast", True, "en", True, None), got)
            self.assertTrue(got["say"].startswith("You sent"), got)
            got = said("status", "--wait")                           # nothing runs: it answers at once
            self.assertEqual(([r["run"] for r in got["runs"]], got["run"], got["finished"], got["shown"], got.get("next")),
                             (["fast-2026", "fast"], "fast", True, True, None))   # the latest on top, its say again,
            recaps = [c for c in fake.calls if c[0] == "send_widget" and c[1].get("name") == "tg-recap"]
            self.assertEqual(len(recaps), 2)                         # and no second recap (the year card aside)
        finally:
            server.shutdown()
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_a_count_asked_while_another_goes_on_is_that_count(self):
        """All time asked while the year's count goes on: start and status say all time's and name its widget,
        not the year's recap, and all time is counted once the year's is over (two would ask Telegram
        everything twice)."""
        import contextlib, fcntl, io, subprocess, sys, time
        from unittest import mock
        server, fake = fake_dictator.serve("a")
        home = self.dir / "home-queue"
        root = home / "tg-wrapped"
        root.mkdir(parents=True)
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "wrapped"])   # the year's count
        (root / "run-fast-2026.pid").write_text(str(other.pid))
        turn = open(root / ".fast.lock", "w")
        fcntl.flock(turn, fcntl.LOCK_EX)                                  # it holds the turn
        env = {"HARNESS_URL": f"http://127.0.0.1:{server.server_address[1]}/harness/", "HOME": str(home)}

        def said(*argv):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                wrapped.main(list(argv))
            return json.loads(buf.getvalue())
        try:
            with mock.patch.dict(os.environ, env):
                got = said("start", "--all", "--lang", "en")
                self.assertEqual((got["run"], got["started"], got["running"], got["next"]),
                                 ("fast", True, True, "tg-wrapped status --wait"), got)
                time.sleep(1.5)                                           # long enough to have asked Telegram
                self.assertEqual((said("status", "--wait")["run"], fake.calls), ("fast", []))   # it waits its turn
                other.kill()
                other.wait()
                fcntl.flock(turn, fcntl.LOCK_UN)                          # the year's is over
                for _ in range(240):
                    try:
                        os.waitpid(-1, os.WNOHANG)    # start's count is this process's child here: reap it once over
                    except ChildProcessError:
                        pass
                    got = said("status", "--wait")
                    if not got["running"]:
                        break
                    time.sleep(0.25)
                self.assertEqual((got["run"], got["finished"], got["error"], got["shown"], got.get("next")),
                                 ("fast", True, None, True, None), got)
                self.assertTrue(got["say"].startswith("You sent"), got)          # all time's recap, in the chat
        finally:
            other.kill()
            turn.close()
            server.shutdown()

    def test_a_year_s_count_shows_no_all_time_messages(self):
        """A year's count first counts all time: those messages so far are not the year's, and the agent quoted
        the number next to the recap's own."""
        import time
        root = self.dir / "progress"
        root.mkdir()
        (root / "run-fast-2026.pid").write_text(str(os.getpid()))        # going on
        lines = [{"started": True}, {"done": False, "current": {"run": "fast", "messages": 48760, "left": {"chats": 12}}}]
        (root / "run-fast-2026.log").write_text("".join(json.dumps(x) + "\n" for x in lines))
        began = time.time() - 75
        os.utime(root / "run-fast-2026.pid", (began, began))
        row = wrapped._runs(root)[0]
        self.assertEqual((row["run"], row["running"], row["messages"], row["left"]), ("fast-2026", True, None, {"chats": 12}))
        self.assertIn(row["seconds"], (75, 76))     # how long it has run: no two answers a wait apart are the same
        lines.append({"done": False, "current": {"run": "fast", "messages": 48760, "left": {"chats": 0}}})
        (root / "run-fast.pid").write_text(str(os.getpid()))
        (root / "run-fast.log").write_text("".join(json.dumps(x) + "\n" for x in lines))
        self.assertEqual(next(r for r in wrapped._runs(root) if r["run"] == "fast")["messages"], 48760)   # all time's own
        self.assertEqual(wrapped._next(root, {"run": "2026", "running": True}), None)   # a full run: hours, no wait in a turn

    def test_a_card_waiting_for_the_user_is_said_at_once_and_once(self):
        """A card Telegram shows the user (sticker sets, bots, a message to @Stickers) waits three minutes. The
        agent cannot see it: status says it, and status --wait returns as it comes. On 20.12 nobody was told,
        and the agent called the count stalled."""
        import time
        from unittest import mock
        root = self.dir / "asking"
        root.mkdir()
        (root / "run-fast-2026.pid").write_text(str(os.getpid()))
        (root / "lang").write_text("ru")
        log = root / "run-fast-2026.log"
        lines = [{"started": True}, {"done": False, "current": {"run": "fast", "messages": 5, "left": {"chats": 12}}},
                 {"asking": "my_sticker_sets", "at": 1.0}]
        log.write_text("".join(json.dumps(x) + "\n" for x in lines))
        self.assertIn("наборы стикеров", wrapped._runs(root)[0]["asking"])
        real = wrapped._BEGUN
        self.addCleanup(lambda: setattr(wrapped, "_BEGUN", real))
        with mock.patch.dict(os.environ, {"TG_WRAPPED_WAIT": "0.02"}):        # status --wait: two seconds
            wrapped._BEGUN = began = time.time()
            wrapped._wait_for(root, "fast-2026")
            self.assertLess(time.time() - began, 1)                          # said at once
            wrapped._BEGUN = began = time.time()
            wrapped._wait_for(root, "fast-2026")
            self.assertGreater(time.time() - began, 1.5)                     # and once: the next wait waits
        with open(log, "a") as out:
            out.write(json.dumps({"asked": "my_sticker_sets"}) + "\n")
        self.assertNotIn("asking", wrapped._runs(root)[0])

    def test_stars_count_every_kind_spent(self):
        _r, s, _fake, _out = self.collect("a", tag="stars")
        self.assertEqual(s["stars"]["spent"], 265)
        self.assertEqual(s["gifts"]["sent"]["stars"], 250)

    def fast(self, tag, *argv, harness=None):
        """One fast run against the stand-in, in its own home; its summary and the stand-in."""
        import contextlib
        import io
        server, fake = fake_dictator.serve("a")
        home = self.dir / tag
        home.mkdir(exist_ok=True)
        old = {k: os.environ.get(k) for k in ("HARNESS_URL", "HOME")}
        os.environ.update(HARNESS_URL=f"http://127.0.0.1:{server.server_address[1]}/harness/", HOME=str(home))
        real = wrapped.harness
        wrapped.harness = harness(real) if harness else real
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                wrapped.main(["_fast", "--fast", *argv])
            name = f"summary-fast-{argv[-1]}.json" if "--year" in argv else "summary-fast.json"
            return json.loads((home / "tg-wrapped" / name).read_text(encoding="utf-8")), fake
        finally:
            wrapped.harness = real
            server.shutdown()
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_saved_messages_are_excluded_across_duplicate_listings(self):
        rows = [{"id": 42, "type": "user"}, {"id": "user42"}, {"chat_id": "100", "type": "private"},
                {"id": 100, "type": "saved"}, {"id": 100, "type": "user"},
                {"id": 200, "is_self": True}, {"id": "me"}, {"id": "@me"}, {"id": "SELF"},
                {"id": 201, "type": "user"}, {"id": 202, "kind": "group", "title": "Saved Messages"}]
        for listing in (rows, reversed(rows)):
            self.assertEqual({c["id"] for c in wrapped._eligible_chats(listing, {"42"})}, {201, 202})

    def test_saved_messages_never_requested_on_cold_or_resumed_runs(self):
        tag = "private"
        clean, fake = self.fast(tag, "--year", "2026")
        cache = self.dir / tag / "tg-wrapped" / ".collect"
        self.assertNotIn("saved", clean["by_kind"])
        self.assertFalse(any(str(args.get("chat")) == "100" for _, args in fake.calls))
        # Simulate upgrading with an old chat list, all-time totals and a partially read year.
        path = cache / wrapped.CHATS
        listing = json.loads(path.read_text())
        self.assertNotIn("100", {str(c["id"]) for c in listing["chats"]})
        listing["chats"].extend([{"id": 100, "kind": "saved"}, {"id": "42", "kind": "person"}])
        path.write_text(json.dumps(listing))
        for path in (cache / "fast.json", cache / "fast-2026.json"):
            old = json.loads(path.read_text())
            for key, kind in (("100", "saved"), ("42", "person")):
                old[key] = {"title": "private", "kind": kind, "mine": 9999, "cursor": 10}
            path.write_text(json.dumps(old))
        again, fake = self.fast(tag, "--year", "2026")
        self.assertEqual((again["messages"], again["by_kind"]), (clean["messages"], clean["by_kind"]))
        self.assertEqual((again["incomplete"], again["no_answer"]), (0, 0))
        self.assertFalse(any(str(args.get("chat")) in ("42", "100") for _, args in fake.calls))
        for name in ("fast.json", "fast-2026.json"):
            self.assertFalse({"100", "42"}.intersection(json.loads((cache / name).read_text())))

    def test_no_account_id_stops_before_per_chat_requests(self):
        from unittest import mock
        with mock.patch.object(wrapped, "harness", return_value={"username": "alex"}) as calls:
            with self.assertRaisesRegex(SystemExit, "account ID"):
                wrapped.Collector(2026, self.dir / "out.jsonl").run()
            self.assertEqual([call.args[0] for call in calls.call_args_list], ["my_profile"])

    def test_saved_only_account_makes_no_per_chat_requests(self):
        from unittest import mock
        def tools(name, args=None, **kwargs):
            if name == "my_profile":
                return {"id": 42}
            if name == "list_chats":
                return {"chats": [{"id": "42", "type": "private"}, {"id": 100, "type": "saved"}]}
            return {}
        with mock.patch.object(wrapped, "harness", side_effect=tools) as calls:
            out = self.dir / "messages.jsonl"
            cache = self.dir / ".collect" / "2026"
            cache.mkdir(parents=True)
            (cache / "full_100.jsonl").write_text("must never be parsed")
            result = wrapped.Collector(2026, out, say=lambda _: None).run()
            self.assertEqual(result["messages"], 0)
            self.assertEqual(out.read_text(), "")
            self.assertFalse(any("chat" in (call.args[1] or {}) for call in calls.call_args_list if len(call.args) > 1))

    def test_direct_call_rejects_saved_messages_before_access(self):
        from unittest import mock
        with mock.patch.object(wrapped, "harness", return_value={"id": 42}) as calls:
            for ref in ("me", "@me", "self", "saved", "Saved Messages", 42, "042"):
                with self.assertRaisesRegex(SystemExit, "Saved Messages"):
                    wrapped.main(["call", "read_messages", json.dumps({"chat": ref})])
            self.assertTrue(all(call.args[0] == "my_profile" for call in calls.call_args_list))

    def test_fast_year_waits_for_history_and_loses_no_chat(self):
        real = fake_dictator.Fake.__init__
        def init(self, *a, **k):
            real(self, *a, **k)
            self.hole, self.hole_left = (201, 400), 9                 # longer than one read's patience
        fake_dictator.Fake.__init__ = init
        try:
            s, fake = self.fast("fastyear", "--year", "2026")
        finally:
            fake_dictator.Fake.__init__ = real
        mira = next(r for r in s["top_people"] if r["title"] == "Mira")
        mine = sum(1 for m in fake.history[201] if m["date"].year == 2026 and m["from_me"]
                   and m["text"] != "[service message]")
        self.assertEqual(mira["mine"], mine)
        self.assertEqual(s["incomplete"], 0)
        self.assertEqual(s["account"], "42")

    def test_fast_missing_chats_cover_both_passes_and_recover(self):
        asked = []

        def denied(real):
            def harness(tool, args=None, **kw):
                chat = (args or {}).get("chat")
                asked.append(chat)
                if tool == "message_counts" and (chat in (202, 203) or (chat == -302 and "since" in args)):
                    raise RuntimeError("permission denied")
                if tool == "read_messages" and chat == 201 and args.get("before"):
                    raise RuntimeError("permission denied")
                return real(tool, args, **kw)
            return harness

        partial, _ = self.fast("denied", "--year", "2026", harness=denied)
        root = self.dir / "denied" / "tg-wrapped"
        self.assertNotIn(203, asked)                             # quiet since 2024: a 2026 count never asks it
        self.assertEqual((partial["no_answer"], partial["incomplete"]), (3, 0))  # 202, -302's year, 201's history
        restored, _ = self.fast("denied", "--year", "2026")
        clean, _ = self.fast("clean", "--year", "2026")
        self.assertLess(partial["messages"], clean["messages"])
        self.assertEqual((restored["messages"], restored["no_answer"], restored["incomplete"]),
                         (clean["messages"], 0, 0))            # no duplicate messages from the partial read
        (root / ".collect" / "fast.json").unlink()
        kept, _ = self.fast("denied", "--year", "2026", harness=denied)
        self.assertEqual((kept["messages"], kept["no_answer"]), (clean["messages"], 0))  # year already counted

    def test_a_year_asks_its_own_chats_and_leaves_all_time_as_it_was(self):
        """A year's count asks only the chats that can hold a message from it (and the undated ones): 0.4.1
        asked every chat of the account first, half an hour on a big account. What it did not ask, all time's
        counts and summary, stays for the next count of all time."""
        whole, _ = self.fast("years")                                      # all time: every chat
        root = self.dir / "years" / "tg-wrapped"
        store = root / ".collect" / "fast.json"
        self.assertIn("203", json.loads(store.read_text()))                # quiet since 2024, counted for all time
        before = (root / "summary-fast.json").read_text()
        year, fake = self.fast("years", "--year", "2026")
        self.assertIn("203", json.loads(store.read_text()))                # kept, though the year did not ask it
        self.assertEqual((root / "summary-fast.json").read_text(), before)
        self.assertFalse(any(args.get("chat") == 203 for _, args in fake.calls))
        self.assertLess(year["messages"], whole["messages"])
        cold, fake = self.fast("years-cold", "--year", "2026")             # no all-time counts to go on from
        firsts = {args.get("chat") for t, args in fake.calls if t == "message_counts" and "since" not in args}
        self.assertNotIn(203, firsts)
        self.assertIn(201, firsts)
        self.assertEqual((cold["messages"], cold["incomplete"]), (year["messages"], 0))
        self.assertFalse((self.dir / "years-cold" / "tg-wrapped" / "summary-fast.json").exists())

    def test_fast_year_keeps_retryable_gaps_from_the_first_pass(self):
        from unittest import mock
        real = wrapped.Collector.total

        def timeout(c, **args):
            if args["chat"] == 201:
                c.failure = "later"
                return None
            return real(c, **args)

        with mock.patch.object(wrapped.Collector, "total", timeout):
            partial, _ = self.fast("retry", "--year", "2026")
        self.assertEqual((partial["incomplete"], partial["no_answer"]), (1, 0))
        restored, _ = self.fast("retry", "--year", "2026")
        self.assertEqual((restored["incomplete"], restored["no_answer"]), (0, 0))
        self.assertGreater(restored["messages"], partial["messages"])

    def test_a_count_left_incomplete_goes_on_again_by_itself(self):
        """A count Telegram left incomplete goes on again by itself after a pause, from what it kept, and sends
        its recap once whole: up to 0.5.3 the agent ran start again, and with its turn over nobody did until a
        second /wrapped. Still incomplete after its last round, it sends the recap it has, partial."""
        import contextlib
        from unittest import mock
        real_total, real_fast = wrapped.Collector.total, wrapped.fast
        for tag, failing in (("whole", 1), ("partial", len(wrapped.ROUNDS) + 1)):
            rounds = []

            def fast(argv):
                rounds.append(argv)
                return real_fast(argv)

            def total(c, **args):
                if args["chat"] == 201 and len(rounds) <= failing:      # Telegram can't count it this round
                    c.failure = "later"
                    return None
                return real_total(c, **args)
            server, fake = fake_dictator.serve("a")
            root = self.dir / tag / "tg-wrapped"
            root.mkdir(parents=True)
            (root / "run-fast-2026.pid").write_text(str(os.getpid()))
            log = root / "run-fast-2026.log"
            log.write_text(json.dumps({"started": True}) + "\n")
            try:
                with mock.patch.dict(os.environ, {"HOME": str(self.dir / tag),
                                                  "HARNESS_URL": f"http://127.0.0.1:{server.server_address[1]}/harness/"}), \
                        mock.patch.object(wrapped, "fast", fast), mock.patch.object(wrapped.Collector, "total", total), \
                        open(log, "a", encoding="utf-8") as out, contextlib.redirect_stdout(out):
                    wrapped.main(["_fast", "--fast", "--year", "2026"])
                run = wrapped._runs(root)[0]
            finally:
                server.shutdown()
            rows = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines() if x.startswith("{")]
            agains = [r["again"] for r in rows if "again" in r]
            recaps = [a for t, a in fake.calls if t == "send_widget" and a.get("name") == "tg-recap"]
            self.assertEqual(len(rounds), min(failing + 1, len(wrapped.ROUNDS) + 1), tag)
            self.assertEqual(agains, list(range(1, len(rounds))), tag)    # each round said, status waits on
            self.assertEqual((run["finished"], run["incomplete"], run["shown"], len(recaps)),
                             (True, 0 if tag == "whole" else 1, True, 1), (tag, run))
            self.assertEqual(run["say"].startswith("Totals are partial: 1 chat couldn't be read."), tag == "partial",
                             run)

    def test_a_kept_count_keeps_its_date(self):
        """A run that only takes up kept counts saves them with their own date: runs less than 12 hours apart
        must not keep a count from days ago, nor the bots and sticker stats asked once a day."""
        import time
        self.fast("aged", "--year", "2026")
        kept = self.dir / "aged" / "tg-wrapped" / ".collect"
        names = ("fast.json", "fast-2026.json", "made.json", "packs-2026.json")
        old = time.time() - 11 * 3600
        for name in names:
            os.utime(kept / name, (old, old))
        _s, fake = self.fast("aged", "--year", "2026")
        self.assertFalse([a for tool, a in fake.calls if tool in ("message_counts", "send_message")])  # taken up
        for name in names:
            self.assertAlmostEqual((kept / name).stat().st_mtime, old, delta=2, msg=name)
        stale = time.time() - 13 * 3600
        os.utime(kept / "fast.json", (stale, stale))
        _s, fake = self.fast("aged", "--year", "2026")
        self.assertTrue([a for tool, a in fake.calls if tool == "message_counts"])   # too old: counted again
        self.assertGreater((kept / "fast.json").stat().st_mtime, time.time() - 60)

    def test_a_channel_that_does_not_answer_is_asked_again_not_taken_for_someone_elses(self):
        clean, _fake = self.fast("fastclean")
        left = [9]                                               # one call's whole patience, then once more
        def flaky(real):
            def harness(tool, args=None, **k):
                if tool == "admin_log" and (args or {}).get("chat") == -503 and left[0]:
                    left[0] -= 1
                    raise RuntimeError("Request timed out")
                return real(tool, args, **k)
            return harness
        s, _fake = self.fast("fastflaky", harness=flaky)
        self.assertGreater(clean["posts"], 0)
        self.assertEqual((s["posts"], s["incomplete"], left[0]), (clean["posts"], 0, 0))

    def test_full_mode_asks_a_silent_channel_again(self):
        _r, clean, _f, _o = self.collect("a", tag="chclean")
        real, left = wrapped.harness, [9]
        def flaky(tool, args=None, **k):
            if tool == "admin_log" and (args or {}).get("chat") == -503 and left[0]:
                left[0] -= 1
                raise RuntimeError("Request timed out")
            return real(tool, args, **k)
        wrapped.harness = flaky
        try:
            _r, s, _f, _o = self.collect("a", tag="chflaky")
        finally:
            wrapped.harness = real
        self.assertGreater(clean["posts"]["count"], 0)
        self.assertEqual((s["posts"]["count"], left[0]), (clean["posts"]["count"], 0))

    def test_no_answer_on_the_clock_is_no_verdict_not_utc(self):
        real = wrapped.harness
        def mute(tool, args=None, **k):
            if tool == "read_messages" and (args or {}).get("limit") == 1:
                raise RuntimeError("CHANNEL_PRIVATE")             # will not change: every probe goes unanswered
            return real(tool, args, **k)
        wrapped.harness = mute
        try:
            reports, _s, _f, out = self.collect("b", offset=3, tag="tzmute")
        finally:
            wrapped.harness = real
        self.assertNotIn("utc_offset_hours", reports[-1])
        self.assertEqual(list(out.parent.glob(".collect/*/offset.json")), [])   # the next run asks again

    def test_bots_sets_and_their_numbers_come_from_botfather_and_stickers(self):
        s, fake = self.fast("made", "--year", "2026")
        self.assertEqual(s["made"], {"bots": {"2025": 2, "2026": 2}, "apps": {"2026": 1}, "sets": {"2024": 1, "2026": 1},
                                     "owned": 4})                    # c and d: made in the mini app, dated by id
        self.assertEqual(s["packs"], {"sets": 3, "rows": [
            {"name": "Alex’s Cats", "kind": "emoji", "uses": 98765, "installs": 4321, "ever": 1234567, "ever_installs": 8900},
            {"name": "Tiny Ships", "kind": "stickers", "uses": 900, "installs": 12, "ever": 5000, "ever_installs": 70}]})
        said = [b["text"] for t, b in fake.calls if t == "send_message"]
        self.assertEqual(said, ["/packtop 5", "/packstats", "alexcats", "2026", "/packstats", "tinyships", "2026"])

    def test_no_numbers_when_stickers_may_not_be_asked(self):
        """A refused message ends the asking, and the no is kept for the day: Dictator asks the user for each
        message every time, and one who said no got the same two cards on every recap."""
        real = fake_dictator.Fake.__init__
        def init(self, *a, **k):
            real(self, *a, **k)
            self.allow_sends = False
        fake_dictator.Fake.__init__ = init
        try:
            s, fake = self.fast("nosend")
            self.assertEqual(s["packs"], {"sets": 3, "rows": [], "refused": True})
            self.assertEqual(sum(t == "send_message" for t, _ in fake.calls), 1)       # one refusal: no more asking
            s, fake = self.fast("nosend")                                   # the same day: not asked again
            self.assertEqual(s["packs"], {"sets": 3, "rows": [], "refused": True})
            self.assertFalse([t for t, _ in fake.calls if t in ("send_message", "my_sticker_sets")])
        finally:
            fake_dictator.Fake.__init__ = real

    def test_one_fast_count_at_a_time(self):
        import contextlib, io
        root = self.dir / "home-busy" / "tg-wrapped"
        root.mkdir(parents=True)
        (root / "run-fast-2026.pid").write_text(str(os.getpid()))  # a year's count is going
        old = os.environ.get("HOME")
        os.environ["HOME"] = str(root.parent)
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                wrapped.start(["--fast", "--year", "2026"])
        finally:
            os.environ["HOME"] = old
        got = json.loads(buf.getvalue())
        self.assertEqual((got["started"], got["running"], got["run"]), (False, True, "fast-2026"))
        self.assertFalse((root / "run-fast.pid").exists())

    def test_a_count_that_starts_on_another_account_stops(self):
        self.fast("fastacct")                                       # the last account's count, kept
        calls = []
        def blind(real):
            def harness(tool, args=None, **k):
                calls.append(tool)
                if tool == "my_profile":
                    if calls.count("my_profile") == 1:
                        raise RuntimeError("Request timed out")     # the switch was not seen before the run
                    return {"id": 43, "username": "someone_else"}
                return real(tool, args, **k)
            return harness
        with self.assertRaises(SystemExit) as stop:
            self.fast("fastacct", harness=blind)
        self.assertIn("another account", str(stop.exception))
        self.assertNotIn("message_counts", calls)

    def test_full_mode_stops_at_once_on_another_account(self):
        import contextlib, io, time
        server, _fake = fake_dictator.serve("a")
        root = self.dir / "home-full" / "tg-wrapped"
        (root / ".collect" / "2026").mkdir(parents=True)
        (root / ".account").write_text("42")
        (root / ".collect" / "2026" / "profile.json").write_text(json.dumps(
            {"id": 7, "username": "", "name": "", "avatar": None}))    # kept from the account before
        old = {k: os.environ.get(k) for k in ("HARNESS_URL", "HOME")}
        os.environ.update(HARNESS_URL=f"http://127.0.0.1:{server.server_address[1]}/harness/", HOME=str(root.parent))
        began = time.time()
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(wrapped._loop(["--year", "2026"]), 1)
        finally:
            server.shutdown()
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.assertIn("tg-wrapped: Telegram switched to another account", buf.getvalue())
        self.assertLess(time.time() - began, 60)                     # no twenty retries

    def test_a_card_before_any_count_says_what_to_run(self):
        home = self.dir / "home-nocard"
        home.mkdir()
        old = os.environ.get("HOME")
        os.environ["HOME"] = str(home)
        try:
            with self.assertRaises(SystemExit) as stop:
                wrapped.fast_card(["--year", "2026"])
        finally:
            os.environ["HOME"] = old
        self.assertIn("start --fast --year 2026", str(stop.exception))

    def test_a_count_from_days_ago_is_not_reused(self):
        clean, _fake = self.fast("fastold")
        store = self.dir / "fastold" / "tg-wrapped" / ".collect" / "fast.json"
        done = json.loads(store.read_text(encoding="utf-8"))
        for r in done.values():
            r["mine"] = (r.get("mine") or 0) + 1000                  # what an old run would have left
        store.write_text(json.dumps(done))
        again, _fake = self.fast("fastold")
        self.assertGreater(again["messages"], clean["messages"])     # a fresh store goes on from where it was
        old = store.stat().st_mtime - 2 * 86400
        os.utime(store, (old, old))
        third, _fake = self.fast("fastold")
        self.assertEqual(third["messages"], clean["messages"])        # an old one is counted again

    def test_a_switch_of_account_mid_run_stops_the_run(self):
        asked = []
        def switching(real):
            def harness(tool, args=None, **k):
                asked.append(tool)
                if tool == "my_profile" and asked.count("message_counts") > 3:
                    return {"id": 43, "username": "someone_else"}
                return real(tool, args, **k)
            return harness
        with self.assertRaises(SystemExit) as stop:
            self.fast("fastswitch", "--year", "2026", harness=switching)
        self.assertIn("another account", str(stop.exception))
        self.assertFalse((self.dir / "fastswitch" / "tg-wrapped" / "summary-fast-2026.json").exists())

    def test_history_not_loaded_yet_is_not_the_start_of_a_chat(self):
        real = fake_dictator.Fake.__init__
        def init(self, *a, **k):
            real(self, *a, **k)
            self.hole, self.hole_left = (201, 400), 6                 # Mira's older half arrives late
        fake_dictator.Fake.__init__ = init
        try:
            reports, s, fake, _out = self.collect("a", tag="hole")
        finally:
            fake_dictator.Fake.__init__ = real
        self.assertTrue(reports[-1]["done"])
        self.assertEqual(s["top_person"]["messages"], self.truth(fake)["mira"])

    def test_chats_quiet_all_year_are_not_counted(self):
        _reports, _s, fake, _out = self.collect("a")
        counted = {a.get("chat") for tool, a in fake.calls if tool in ("read_messages", "search_messages")}
        self.assertNotIn(203, counted)
        self.assertIn(201, counted)

    def test_no_endpoint_is_said_plainly(self):
        old = os.environ.get("HARNESS_URL")
        os.environ["HARNESS_URL"] = "http://127.0.0.1:9/harness/"
        try:
            with self.assertRaises(SystemExit) as stop:
                wrapped.Collector(2026, self.dir / "m.jsonl", say=lambda text: None).run()
            self.assertIn("did not answer", str(stop.exception))
            self.assertFalse((self.dir / ".collect" / "2026" / "profile.json").exists())
        finally:
            if old is None:
                del os.environ["HARNESS_URL"]
            else:
                os.environ["HARNESS_URL"] = old


class Drawing(Base):
    def test_demo_renders_in_every_theme_and_language(self):
        _p, messages = wrapped.read(self.write(make_demo.build()))
        s = wrapped.count(messages)[0]
        self.assertGreater(s["messages"], 10000)
        for theme in ("day", "night"):
            for lang in wrapped.TEXT:
                page = wrapped.render(s, "@yourname", None, theme, lang)
                self.assertIn(f'class="card {theme} s-chat"', page)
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
        self.assertEqual(saved["messages"], 6)
        self.assertIn("name", saved["persona"])



class Recap(Base):
    """The live recap and its two posters: a fast run's summary and the extras Telegram answered."""

    SUMMARY = {"messages": 900, "posts": 40,
               "by_kind": {"person": {"chats": 12, "messages": 600}, "group": {"chats": 5, "messages": 250},
                           "bot": {"chats": 3, "messages": 50}},
               "top_people": [{"title": "Mira", "mine": 300}], "top_groups": [{"title": "Ship It Crew", "mine": 200}],
               "own_channels": [{"title": "Alex Ships", "mine": 40}], "top_bots": [{"title": "Weather Bot", "mine": 50}]}
    EXTRAS = {"stars": {"stars": 0},
              "gifts": {"gifts": [{"stars": 100}, {"stars": 25}, {"title": "Cake"}], "total": 5},
              "spent": {"stars": 265, "kinds": {"gift": 250, "reaction": 15}},
              "views": [{"graphs": {"views": {"from": "2026-09-16", "to": "2026-12-16", "series": [
                  {"name": "Views", "total": 1200}, {"name": "Shares", "total": 30}]}}}],
              "contacts": {"total": 3, "ids": ["1", "2"]},
              "calls": {"count": 0, "calls": []}, "stories": {"list": "archive", "total": 0, "stories": []}}

    def home(self):
        root = self.dir / "tg-wrapped"
        (root / ".collect").mkdir(parents=True)
        for name, value in (("summary-fast-2026.json", self.SUMMARY), ("summary-fast.json", dict(self.SUMMARY, messages=5000)),
                            ("profile.json", {"name": "Alex Doe", "username": "alex"}),
                            (".collect/extras-2026.json", self.EXTRAS)):
            (root / name).write_text(json.dumps(value), encoding="utf-8")
        return root

    def test_a_list_s_items_come_under_its_key(self):
        self.assertEqual(list(wrapped._walk({"Series": [{"total": 1}]})),
                         [("series", [{"total": 1}]), ("series", {"total": 1}), ("total", 1)])

    def test_the_more_page_reads_what_telegram_answered(self):
        more = wrapped._more(self.home(), {"username": "alex"}, self.SUMMARY, 2026, wrapped.Words("en"), wrapped.RECAP["en"])
        self.assertEqual([(m["i"], m["v"], m["s"]) for m in more], [
            ("eye.fill", "1,200", "since 16 Sep"),     # the views series, not the shares; Telegram keeps months, not the year
            ("gift.fill", "5", "worth 125 Stars"),     # no Stars on the balance: no tile
            ("cart.fill", "265", "250 on gifts"),      # the Stars spent, and on what the most
            ("heart.fill", "Weather Bot", "50 messages"),
            ("person.crop.circle.fill", "3", "")])    # two of three contacts known: no tile of strangers

    def test_calls_and_stories_come_from_dictator_s_own_lists(self):
        at = lambda *day: wrapped.dt.datetime(*day, 12).timestamp()          # noqa: E731
        extras = dict(self.EXTRAS, calls={"count": 4, "calls": [            # recent_calls, newest first
            {"name": "Mira", "chat_id": "7000000001", "date": at(2026, 11, 2), "outgoing": True, "count": 2,
             "video": False, "duration_seconds": 1500, "result": "answered"},
            {"name": "Mira", "chat_id": "7000000001", "date": at(2026, 10, 1), "outgoing": False, "count": 1,
             "video": True, "result": "missed"},
            {"name": "Sam", "chat_id": "7000000002", "date": at(2026, 3, 5), "outgoing": False, "count": 1,
             "video": False, "duration_seconds": 2400, "result": "answered"},
            {"name": "Sam", "chat_id": "7000000002", "date": at(2025, 12, 30), "outgoing": True, "count": 1,
             "video": False, "duration_seconds": 60, "result": "answered"}]},
            stories={"list": "archive", "total": 3, "stories": [                # story_archive, newest first
                {"id": 3, "date": "2026-08-01T10:00:00Z", "views": 120, "media": "photo"},
                {"id": 2, "date": "2026-02-01T10:00:00Z", "views": 80, "media": "video"},
                {"id": 1, "date": "2025-05-01T10:00:00Z", "views": 40, "media": "photo"}]})
        root = self.home()
        for name in ("extras-2026.json", "extras-all.json"):
            (root / ".collect" / name).write_text(json.dumps(extras), encoding="utf-8")
        more = wrapped._more(root, {"username": "alex"}, self.SUMMARY, 2026, wrapped.Words("en"), wrapped.RECAP["en"])
        self.assertEqual([m["i"] for m in more], ["eye.fill", "circle.dashed", "gift.fill", "cart.fill", "phone.fill",
                                                  "heart.fill"])              # six at most: the contacts wait
        tiles = {m["i"]: (m["v"], m["l"], m["s"]) for m in more}
        self.assertEqual(tiles["circle.dashed"], ("2", "stories", "200 views"))
        self.assertEqual(tiles["phone.fill"], ("3", "calls", "1 h 5 min"))   # answered in 2026: two in a row, then one
        ever = {m["i"]: (m["v"], m["l"], m["s"]) for m in
                wrapped._more(root, {"username": "alex"}, self.SUMMARY, None, wrapped.Words("ru"), wrapped.RECAP["ru"])}
        self.assertEqual(ever["circle.dashed"], ("3", "истории", "240 просмотров"))
        self.assertEqual(ever["phone.fill"], ("4", "звонка", "1 ч 6 мин"))

    def test_the_stars_spent_are_the_outgoing_ones_page_by_page(self):
        pages = {0: {"transactions": [{"amount": -250, "kind": "gift"}, {"amount": -15, "kind": "paid reaction"},
                                      {"amount": 40, "kind": "refund"}], "more": True, "next_offset": 100},
                 100: {"transactions": [{"amount": -5000, "kind": "withdrawal"}, {"amount": -100, "kind": "paid message"},
                                        {"amount": -35, "kind": "premium"}], "more": False}}
        asked = []

        def ask(tool, **arguments):
            asked.append(arguments)
            return pages[arguments["offset"]]
        self.assertEqual(wrapped._spent(ask, 2026), {"stars": 400, "kinds": {"gift": 250, "reaction": 15, "message": 100,
                                                                           "other": 35}})
        self.assertEqual(asked[0], {"direction": "outgoing", "limit": 100, "offset": 0,
                                    "from_date": "2026-01-01", "until_date": "2026-12-31"})
        self.assertEqual(wrapped._spent(lambda tool, **a: None, 2026), None)      # no answer: no tile, ask again
        words = wrapped.Words("ru")
        self.assertEqual(words.plural("spentstar", 400), "звёзд потрачено")
        self.assertEqual(words.plural("spentstar", 2), "звезды потрачено")

    def test_a_day_s_extras_kept_before_the_stars_spent_ask_for_them_once(self):
        from unittest import mock
        root = self.home()
        old = {k: v for k, v in self.EXTRAS.items() if k != "spent"}
        (root / ".collect" / "extras-2026.json").write_text(json.dumps(old), encoding="utf-8")
        answer = {"transactions": [{"amount": -30, "kind": "subscription"}], "more": False}
        with mock.patch.object(wrapped, "harness", return_value=answer) as asked:
            more = wrapped._more(root, {"username": "alex"}, self.SUMMARY, 2026, wrapped.Words("ru"), wrapped.RECAP["ru"])
            again = wrapped._more(root, {"username": "alex"}, self.SUMMARY, 2026, wrapped.Words("ru"), wrapped.RECAP["ru"])
        self.assertEqual(asked.call_count, 1)                                     # then it comes from the day's cache
        self.assertEqual(next((m["v"], m["l"], m["s"]) for m in more if m["i"] == "cart.fill"),
                         ("30", "звёзд потрачено", "всё на подписки"))
        self.assertEqual(more, again)

    def test_a_long_dash_from_the_chat_is_two_hyphens(self):
        import contextlib
        import io
        from unittest import mock
        self.home()
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness"), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(wrapped.main(["widget", "\u2014year", "2026", "\u2013lang", "ru"]), 0)
        page = Path(json.loads(out.getvalue().splitlines()[-1])["file"]).read_text(encoding="utf-8")
        self.assertIn("Итоги Telegram", page)

    def test_the_recap_says_its_first_facts_in_telegram_s_language(self):
        import contextlib
        import io
        from unittest import mock
        root = self.home()
        (root / "lang").write_text("ru", encoding="utf-8")             # what start saw: Telegram is in Russian
        said = {}
        for argv in (["--year", "2026"], ["--year", "2026", "--lang", "en"]):
            with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness") as asked, \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(wrapped.widget(argv), 0)
            calls = [c.args[0] for c in asked.call_args_list if c.args[0] != "profile_photo"]   # the photos: below
            self.assertEqual(calls, ["send_widget"])                     # the language: start's file
            said[argv[-1]] = json.loads(out.getvalue().splitlines()[-1])["say"]
        self.assertEqual(said["2026"], "Вы отправили 900 сообщений за 2026 год. Вы написали 12 людям. "
                                       "Вы опубликовали 40 постов в своих каналах.")
        self.assertEqual(said["en"], "You sent 900 messages in 2026. You wrote to 12 people. "
                                     "You posted 40 posts in your channels.")

    def test_partial_recap_warns_in_both_languages_without_naming_chats(self):
        from unittest import mock
        root = self.home()
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness"), \
                mock.patch.object(wrapped, "_extra_data", return_value={}):
            for key, period in (("no_answer", []), ("incomplete", ["--year", "2026"])):
                path = root / ("summary-fast-2026.json" if period else "summary-fast.json")
                path.write_text(json.dumps({**self.SUMMARY, key: 1}))
                for lang, warning in (("en", "Totals are partial: 1 chat couldn't be read. You sent"),
                                      ("ru", "Итоги неполные: 1 чат не удалось прочитать. Вы отправили")):
                    say = wrapped._widget([*period, "--lang", lang])["say"]
                    self.assertTrue(say.startswith(warning), say)
                    self.assertNotIn("Mira", say)
                    self.assertNotIn("Ship It Crew", say)
            # how many, the two kinds together: chats Telegram said no for and chats it never answered
            path.write_text(json.dumps({**self.SUMMARY, "no_answer": 2, "incomplete": 3}))
            for lang, warning in (("en", "Totals are partial: 5 chats couldn't be read."),
                                  ("ru", "Итоги неполные: 5 чатов не удалось прочитать.")):
                self.assertTrue(wrapped._widget([*period, "--lang", lang])["say"].startswith(warning))
            path.write_text(json.dumps(self.SUMMARY))
            self.assertTrue(wrapped._widget([*period, "--lang", "en"])["say"].startswith("You sent"))

    def test_the_year_is_asked_in_words_without_a_card(self):
        """No card (an older Dictator, two chats at work at once): the agent asks in words, with the same years."""
        from unittest import mock
        with mock.patch.object(wrapped, "harness", side_effect=RuntimeError("Several chats are answering at once")), \
                mock.patch.object(wrapped, "_recap_year", return_value=2026):
            got = wrapped._ask_year("en")
        self.assertEqual((got["asked"], got["reply"]), ("year", "Which year should I count: 2026, 2025 or all time?"))
        self.assertIn("Several chats", got["card"])
        with mock.patch.object(wrapped, "harness", return_value={"shown": True}) as asked, \
                mock.patch.object(wrapped, "_recap_year", return_value=2025):          # January 2026: last year first
            self.assertEqual(wrapped._ask_year("en"), {"asked": "year", "reply": "Pick the year on the card."})
        (tool, card), extra = asked.call_args.args, asked.call_args.kwargs
        # Sent like the recap, by name with the state written into the source. show_review's card, which sends
        # its state beside the source, Telegram for macOS didn't show.
        self.assertEqual((tool, extra["service"], sorted(card)), ("send_widget", "widgets", ["loom", "name", "width"]))
        self.assertEqual(card["width"], 220)     # the card's own width: Telegram's focus ring goes round the message
        loom = card["loom"]
        asks = re.findall(r'"([^"]+)"', re.search(r"^state asks = \[(.*)\]$", loom, flags=re.M).group(1))
        self.assertIn("state years = [2025, 2024, ", loom)                     # January: the year that just ended
        self.assertEqual((len(asks), asks[0], asks[-1]),
                         (13, "Recap 2025: tg-wrapped recap 2025", "Recap 2013: tg-wrapped recap 2013"))
        self.assertIn('state askAll = "All time: tg-wrapped recap all"', loom)
        asks.append("All time: tg-wrapped recap all")
        self.assertTrue(all(len(a.encode()) <= 60 and not a.startswith("/") for a in asks))   # Dictator's limit
        for loop in re.findall(r"^\s*for .+? in (.+?) key ", loom, flags=re.M):
            self.assertTrue(loop.startswith("slice("), loop)                  # send_widget refuses unbounded loops
        self.assertIn("if chosen == 0 && at < oldest() { at = at + 1 }", loom)   # ‹ stops at Telegram's first year
        self.assertIn("if chosen == 0 && at > 0 { at = at - 1 }", loom)          # › at the newest
        self.assertIn('emit("ask", asks[at])', loom)
        self.assertIn('emit("ask", askAll)', loom)
        self.assertIn(".frame(width: 220)", loom)                              # as wide as its buttons, not the chat
        # The year's box is its line alone: with the interline spacing under it, the digits stood 3 pt above the
        # arrows' centre (filmed 21.12).
        self.assertIn('Text("\\(shown())").font(size: 22, weight: .semibold).lineHeight(1).textAlign(.center)', loom)
        with mock.patch.object(wrapped, "harness", return_value={"shown": False, "error": "no chat"}), \
                mock.patch.object(wrapped, "_recap_year", return_value=2026):
            got = wrapped._ask_year("en")                                      # a no is asked in words too
        self.assertEqual((got["reply"], got["card"]), ("Which year should I count: 2026, 2025 or all time?", "no chat"))

    def test_a_tap_runs_the_count_it_names(self):
        """recap YEAR|all is start's fast count of that year or of all time, in the language start kept."""
        from unittest import mock
        root = self.dir / "home-recap" / "tg-wrapped"
        root.mkdir(parents=True)
        (root / "lang").write_text("ru")
        with mock.patch.dict(os.environ, {"HOME": str(self.dir / "home-recap")}), \
                mock.patch.object(wrapped, "start", return_value=0) as start:
            wrapped.recap(["2025"])
            wrapped.recap(["all"])
            wrapped.recap(["2026", "--lang", "en"])
        self.assertEqual([c.args[0] for c in start.call_args_list],
                         [["--fast", "--year", "2025", "--lang", "ru"], ["--fast", "--all", "--lang", "ru"],
                          ["--fast", "--year", "2026", "--lang", "en"]])
        for bad in ([], ["last"], ["2026x"], ["--year"]):
            with self.assertRaises(SystemExit):
                wrapped.recap(bad)

    def test_the_recap_goes_into_the_chat_by_itself(self):
        """The widget command puts the recap in the chat itself: an agent that sent it read send_widget's
        "Reply with exactly NO_REPLY", and after its own lines Dictator showed NO_REPLY under the recap. When
        Dictator can't send it (two chats at work at once), the agent is told to."""
        import contextlib
        import io
        from unittest import mock
        import urllib.error
        self.home()
        again = 'send_widget {"name": "tg-recap"}'
        refused = "line 40, column 20: unknown function text.measure. Edit widget.loom and retry."
        for effect, shown, after, unsent in (
                ({"return_value": {"shown": True, "message": "Reply with exactly NO_REPLY"}}, True, None, None),
                ({"return_value": None}, True, None, None),               # an answer that is no error: it is there
                ({"return_value": {"shown": False}}, False, again, None),
                ({"side_effect": RuntimeError("which chat?")}, False, again, "which chat?"),
                ({"side_effect": RuntimeError(refused)}, False, again, refused),   # Dictator's own words, kept
                ({"side_effect": TimeoutError("timed out")}, None, None, None),  # no answer in time: it may still come,
                ({"side_effect": urllib.error.URLError(TimeoutError())}, None, None, None)):   # and two would show
            with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness", **effect) \
                    as asked, mock.patch.object(wrapped, "_BEGUN", None), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(wrapped.widget(["--year", "2026"]), 0)
            got = json.loads(out.getvalue().splitlines()[-1])
            (tool, arguments), extra = asked.call_args.args, asked.call_args.kwargs
            self.assertEqual((tool, arguments["name"], extra["service"]), ("send_widget", "tg-recap", "widgets"))
            self.assertEqual(arguments["width"], 360)     # as wide as the card, not the ~600 pt bubble
            # Dictator waits up to 90 s for a reconnecting Telegram; the guide gives the command 2 minutes
            self.assertTrue(90 < extra["timeout"] <= wrapped.SEND < 120, extra)
            self.assertIn("state data = [", arguments["loom"])           # the source itself, as the bridge sends it
            self.assertEqual((got["shown"], got.get("next"), got.get("unsent")), (shown, after, unsent))
            self.assertNotIn("NO_REPLY", out.getvalue())
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness") as asked, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(wrapped.widget(["--year", "2026", "--poster", "story"]), 0)
        # A poster is drawn for its png, not sent; it asks only for the user's own photo.
        self.assertEqual([c.args for c in asked.call_args_list if c.args], [("profile_photo", {})])
        self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["next"],
                         'preview_widget {"name": "tg-recap-story", "width": 540}')      # 1080 × 1920

    def test_a_stopped_compiler_gets_one_more_send_then_the_user_is_told(self):
        """21.12 Dictator answered every send of a recap with "the Loom compiler service stopped: Couldn't
        communicate with a helper application", and the agent, told to send it by name, sent it until Dictator
        paused it. A compiler restarting gets the same recap once more after a pause, then the recap as it was
        before the photos; one that keeps stopping is named in the say, with no send by name."""
        import contextlib
        import io
        import time
        from unittest import mock
        root = self.home()
        stop = "the Loom compiler service stopped: Couldn't communicate with a helper application"
        for answers, shown in (((RuntimeError(stop), {"shown": True}), True),          # restarted: it is in
                               (({"shown": False, "error": stop},) * 3, False)):       # keeps stopping
            sent = []

            def harness(tool, args=None, **kw):
                if tool != "send_widget":
                    return {}
                sent.append(args["loom"])
                answer = answers[len(sent) - 1]
                if isinstance(answer, Exception):
                    raise answer
                return answer
            with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness", harness), \
                    mock.patch.object(wrapped, "_BEGUN", None), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(wrapped.widget(["--year", "2026"]), 0)
            got = json.loads(out.getvalue().splitlines()[-1])
            self.assertEqual(got["shown"], shown, got)
            self.assertEqual(sent[1], sent[0])                           # the same recap again, after the pause
            self.assertNotIn("next", got)                                # never a send by name
            if shown:
                self.assertEqual((len(sent), got.get("unsent")), (2, None))
                self.assertNotIn(wrapped.RECAP["en"]["stopped"], got["say"])
            else:
                self.assertEqual(len(sent), 3)                           # then as it was before the photos, once
                self.assertNotEqual(sent[2], sent[0])
                self.assertIn("compiler service stopped", got["unsent"])
                self.assertTrue(got["say"].startswith("You sent"), got)
                self.assertTrue(got["say"].endswith(wrapped.RECAP["en"]["stopped"]), got)
        # Any other no still has the agent send it by name: Dictator can't tell which chat, with two at work.
        sent, answers = [], ({"shown": False, "error": "which chat?"},) * 2
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness", harness), \
                mock.patch.object(wrapped, "_BEGUN", None), contextlib.redirect_stdout(io.StringIO()) as out:
            wrapped.widget(["--year", "2026"])
        got = json.loads(out.getvalue().splitlines()[-1])
        self.assertEqual((len(sent), got["next"]), (2, 'send_widget {"name": "tg-recap"}'))
        self.assertNotIn(wrapped.RECAP["en"]["stopped"], got["say"])
        # The count's own send that the compiler stopped on is kept, unlike a no the agent is told to send by
        # name: status says it and sends none, so one count does not stop the compiler twice.
        log, pid = root / "run-fast-2026.log", root / "run-fast-2026.pid"
        pid.write_text(str(os.getpid()))                                  # its process still going
        log.write_text("".join(json.dumps(x) + "\n" for x in ({"started": True},
                                                               {"finished": True, "run": "fast-2026", "incomplete": 0})))
        row = lambda: wrapped._runs(root)[0]
        sent, answers = [], ({"shown": False, "error": stop},) * 3
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness", harness), \
                mock.patch.object(wrapped, "_BEGUN", time.time()):
            wrapped._recap_alone(root, "fast-2026")
            self.assertEqual((len(sent), row()["shown"]), (3, False))
            self.assertTrue(row()["say"].endswith(wrapped.RECAP["en"]["stopped"]), row())
            pid.write_text("999999")                                      # over
            self.assertEqual((wrapped._recap_now(root, row()), wrapped._next(root, row())),
                             ({"shown": False, "say": row()["say"]}, None))
            self.assertEqual(len(sent), 3)                                # said again, not sent again

    def test_start_shows_a_done_count_s_recap_once(self):
        """start and status --wait send a finished count's recap themselves (one command and one line less for
        the agent), once, and only when the send can end before the agent stops them; else the agent runs
        widget, as before."""
        import contextlib
        import io
        import time
        from unittest import mock
        root = self.home()

        def ran(*lines):
            (root / "run-fast-2026.pid").write_text("999999")             # over
            (root / "run-fast-2026.log").write_text("".join(json.dumps(x) + "\n" for x in ({"started": True}, *lines)))
        done, widget = {"finished": True, "run": "fast-2026", "incomplete": 0}, "tg-wrapped widget --year 2026 --lang en"
        row = lambda: wrapped._runs(root)[0]
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), \
                mock.patch.object(wrapped, "harness", return_value={"shown": True}) as asked:
            sends = lambda: [c.args[0] for c in asked.call_args_list].count("send_widget")
            ran(done)
            with mock.patch.object(wrapped, "_BEGUN", time.time() - wrapped.SHOWN + wrapped.SEND_LEAST - 5):  # too late:
                self.assertEqual((wrapped._recap_now(root, row()), wrapped._next(root, row())), ({}, widget))
            ran(done)
            with mock.patch.object(wrapped, "_widget", side_effect=SystemExit("tg-wrapped: damaged")):
                self.assertEqual(wrapped._recap_now(root, row()), {})     # widget, run by the agent, says what
            self.assertLessEqual(wrapped.WAIT + 5, wrapped.SHOWN - wrapped.SEND_LEAST)   # a count done in the wait,
            with mock.patch.object(wrapped, "_BEGUN", time.time() - wrapped.WAIT - 1):    # even at its end, is sent
                got = wrapped._recap_now(root, row())
            self.assertEqual((got["shown"], got.get("next"), sends()), (True, None, 1))
            self.assertTrue(got["say"].startswith("You sent"), got)
            self.assertNotIn("story", json.dumps(got))                      # no poster command: the agent made one
            self.assertEqual(wrapped._recap_now(root, row()), {"shown": True, "say": got["say"]})   # said again,
            self.assertEqual((sends(), wrapped._next(root, row())), (1, None))                     # not sent again
            ran(done)                                                     # widget, run by the agent, notes it too
            with contextlib.redirect_stdout(io.StringIO()):
                wrapped.widget(["--year", "2026"])
            self.assertEqual((sends(), row()["shown"], wrapped._recap_now(root, row())["say"]), (2, True, got["say"]))

    def test_a_done_count_sends_its_recap_itself_once(self):
        """A count sends its own recap as it ends: on 20.12 the agent wrote a card's words, stopped to let the
        user answer, and its turn ended with the count 10 minutes in; only a second /wrapped brought the recap.
        start and status --wait send it only once the count's process is over and nothing was sent."""
        import time
        from unittest import mock
        root = self.home()
        log, pid = root / "run-fast-2026.log", root / "run-fast-2026.pid"

        def ran(*lines):
            pid.write_text(str(os.getpid()))                              # its process still going
            log.write_text("".join(json.dumps(x) + "\n" for x in ({"started": True}, *lines)))
        done = {"finished": True, "run": "fast-2026", "incomplete": 0}
        row = lambda: wrapped._runs(root)[0]
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "_BEGUN", time.time()), \
                mock.patch.object(wrapped, "harness", return_value={"shown": True}) as asked:
            sends = lambda: [c.args[0] for c in asked.call_args_list].count("send_widget")
            ran(done)                                    # counted, and the count sending: the agent waits on
            self.assertEqual((wrapped._recap_now(root, row()), wrapped._next(root, row())),
                             ({}, "tg-wrapped status --wait"))
            with mock.patch.object(wrapped, "_widget", side_effect=SystemExit("tg-wrapped: damaged")):
                wrapped._recap_alone(root, "fast-2026")  # a failed send stops nothing: start says what is wrong
            self.assertEqual((sends(), "shown" in row()), (0, False))
            wrapped._recap_alone(root, "fast-2026")
            wrapped._recap_alone(root, "fast-2026")      # once
            self.assertEqual((sends(), row()["shown"]), (1, True))
            self.assertTrue(row()["say"].startswith("You sent"), row())
            pid.write_text("999999")                     # over: status says it again and sends none
            self.assertEqual(wrapped._recap_now(root, row()), {"shown": True, "say": row()["say"]})
            self.assertEqual((sends(), wrapped._next(root, row())), (1, None))

    def test_a_count_nobody_waits_for_sends_its_recap(self):
        """start returns while the count goes on, and nothing asks again, as when the agent's turn is over: the
        count puts the recap in the chat itself, and a later status --wait says it without a second one."""
        import contextlib, io, time
        server, fake = fake_dictator.serve("a")
        old = {k: os.environ.get(k) for k in ("HARNESS_URL", "HOME", "TG_WRAPPED_WAIT")}
        os.environ.update(HARNESS_URL=f"http://127.0.0.1:{server.server_address[1]}/harness/",
                          HOME=str(self.dir / "home-alone"), TG_WRAPPED_WAIT="0")   # start waits for nothing

        def said(*argv):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                wrapped.main(list(argv))
            return json.loads(buf.getvalue())
        recaps = lambda: [c for c in fake.calls if c[0] == "send_widget" and c[1].get("name") == "tg-recap"]
        try:
            said("start", "--fast", "--year", "2026", "--lang", "en")
            for _ in range(240):
                try:
                    os.waitpid(-1, os.WNOHANG)          # start's count is this process's child here: reap it once over
                except ChildProcessError:
                    pass
                run = said("status")["runs"][0]
                if not run["running"]:
                    break
                time.sleep(0.25)
            self.assertEqual((run["finished"], run["incomplete"], run["error"], run["shown"]), (True, 0, None, True), run)
            self.assertEqual(len(recaps()), 1)                      # the count sent it, with no command asking
            got = said("status", "--wait")
            self.assertEqual((got["shown"], got.get("next")), (True, None), got)
            self.assertTrue(got["say"].startswith("You sent"), got)
            self.assertEqual(len(recaps()), 1)                      # said again, not sent again
        finally:
            server.shutdown()
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_a_recap_dictator_refused_the_count_is_sent_by_status(self):
        """A recap the count sent alone that Dictator refused is not taken as in the chat: status --wait sends
        it once the count is over. 0.5.3 kept the refusal, and told the agent the recap was there."""
        import time
        from unittest import mock
        root = self.home()
        log, pid = root / "run-fast-2026.log", root / "run-fast-2026.pid"
        pid.write_text(str(os.getpid()))                                  # its process still going
        log.write_text("".join(json.dumps(x) + "\n" for x in ({"started": True},
                                                               {"finished": True, "run": "fast-2026", "incomplete": 0})))
        row = lambda: wrapped._runs(root)[0]
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "_BEGUN", time.time()):
            with mock.patch.object(wrapped, "harness", return_value={"shown": False, "error": "which chat?"}) as asked:
                wrapped._recap_alone(root, "fast-2026")
            self.assertGreaterEqual([c.args[0] for c in asked.call_args_list].count("send_widget"), 1)
            self.assertNotIn("say", row())                                # not in the chat, so not said to be
            pid.write_text("999999")                                      # over
            self.assertEqual(wrapped._next(root, row()), "tg-wrapped widget --year 2026 --lang en")
            with mock.patch.object(wrapped, "harness", return_value={"shown": True}) as asked:
                got = wrapped._recap_now(root, row())
                self.assertEqual(wrapped._recap_now(root, row())["say"], got["say"])   # once
            self.assertEqual((got["shown"], [c.args[0] for c in asked.call_args_list].count("send_widget")), (True, 1))
            self.assertTrue(got["say"].startswith("You sent"), got)
            log.write_text("".join(json.dumps(x) + "\n" for x in ({"started": True},
                                                                   {"finished": True, "run": "fast-2026"})))
            wrapped._note(root, "fast-2026", {"shown": False, "say": "You sent 1 message."})   # widget, refused in
            self.assertEqual((row()["shown"], wrapped._next(root, row())), (False, None))   # the agent's turn: it
            # was told to send it by name, and the refusal is kept: status sends no second one

    def test_a_partial_count_s_recap_comes_once_it_is_over(self):
        """A count Telegram left incomplete is sent once its process is over, after its last round: its recap
        says it is partial first. While it lives, it may go on again: the agent waits on. Stopped in a pause or
        a later round (a Cancel on Dictator's card, a VM restart), it is done with the round it finished, and its
        recap still comes."""
        import time
        from unittest import mock
        root = self.home()
        (root / "summary-fast-2026.json").write_text(json.dumps(dict(self.SUMMARY, incomplete=2)), encoding="utf-8")
        log, pid = root / "run-fast-2026.log", root / "run-fast-2026.pid"
        row = lambda: wrapped._runs(root)[0]
        partial = {"finished": True, "run": "fast-2026", "incomplete": 2}
        rows = lambda *xs: log.write_text("".join(json.dumps(x) + "\n" for x in ({"started": True}, *xs)))
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "_BEGUN", time.time()), \
                mock.patch.object(wrapped, "harness", return_value={"shown": True}) as asked:
            sends = lambda: [c.args[0] for c in asked.call_args_list].count("send_widget")
            pid.write_text(str(os.getpid()))
            for going in ([partial, {"again": 1, "pause": 60}],                      # in its pause
                          [partial, {"again": 1, "pause": 60}, {"done": False, "current": {"messages": 9}}]):  # round 2
                rows(*going)
                self.assertEqual((row()["running"], row()["finished"], row()["incomplete"]), (True, False, None))
                self.assertEqual((wrapped._recap_now(root, row()), wrapped._next(root, row())),
                                 ({}, "tg-wrapped status --wait"))
            rows(partial, {"again": 1, "pause": 60}, partial)             # round 2 over, still incomplete
            self.assertEqual((row()["finished"], row()["incomplete"]), (True, 2))
            rows(partial, {"again": 1, "pause": 60})
            pid.write_text("999999")                                      # stopped in its pause
            self.assertEqual((row()["finished"], row()["incomplete"], row()["error"]), (True, 2, None))
            got = wrapped._recap_now(root, row())
            self.assertEqual((got["shown"], sends()), (True, 1))
            self.assertTrue(got["say"].startswith("Totals are partial: 2 chats couldn't be read."), got)
            log.write_text(json.dumps({"started": True}) + "\n" + wrapped.QUIET + " for over ten minutes.\n"
                           + json.dumps({"again": 1, "pause": 60}) + "\n")   # a quiet Telegram stopped round 1, and
            self.assertEqual((row()["finished"], row()["error"][:len(wrapped.QUIET)]), (False, wrapped.QUIET))
            self.assertEqual((wrapped._recap_now(root, row()), wrapped._next(root, row()), sends()), ({}, None, 1))
            # the count stopped in its pause: no round done, so its words say why, and the agent runs start again

    def test_a_count_telegram_stopped_answering_goes_on_again(self):
        """Stopped by a Telegram that has not answered for ten minutes, the count goes on again after a pause,
        and stops with the same words only after its last round. Other stops are not tried again."""
        import contextlib
        import io
        from unittest import mock
        self.home()
        quiet = SystemExit(wrapped.QUIET + " for over ten minutes (the network?).")
        argv = ["--fast", "--year", "2026"]
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "_recap_alone") as alone, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            with mock.patch.object(wrapped, "fast", side_effect=[quiet, 0]) as counted:
                self.assertEqual(wrapped._fast_run(argv), 0)
            self.assertEqual((counted.call_count, alone.call_count), (2, 1))
            self.assertIn(json.dumps({"again": 1, "pause": wrapped.ROUNDS[0]}), out.getvalue())
            with mock.patch.object(wrapped, "fast", side_effect=[quiet] * (len(wrapped.ROUNDS) + 1)) as counted, \
                    self.assertRaises(SystemExit) as stop:
                wrapped._fast_run(argv)
            self.assertEqual(counted.call_count, len(wrapped.ROUNDS) + 1)
            self.assertTrue(str(stop.exception.code).startswith(wrapped.QUIET))
            other = SystemExit("tg-wrapped: this summary is another Telegram account's.")
            with mock.patch.object(wrapped, "fast", side_effect=[other]) as counted, self.assertRaises(SystemExit):
                wrapped._fast_run(argv)
            self.assertEqual(counted.call_count, 1)

    def test_telegram_s_language_is_the_recap_s(self):
        from unittest import mock
        root = self.home()
        with mock.patch.object(wrapped, "harness", return_value={"language": "ru", "title": "Russian"}):
            self.assertEqual(wrapped._app_lang(root), "ru")
        with mock.patch.object(wrapped, "harness", side_effect=RuntimeError("no such tool")):
            self.assertEqual(wrapped._app_lang(root), "ru")             # an older Dictator: the last one known
        with mock.patch.object(wrapped, "harness", return_value={"language": "de"}):
            self.assertEqual(wrapped._app_lang(root), "en")             # the recap has no words for it
        self.assertEqual(wrapped._lang(root), "en")

    def test_what_the_user_made_counts_in_its_year(self):
        made = dict(self.SUMMARY, made={"bots": {"2025": 1, "2026": 2}, "apps": {"2026": 1}, "sets": {"2024": 1, "2026": 1}},
                    packs={"sets": 3, "rows": []})
        root = self.home()
        more = wrapped._more(root, {"username": "alex"}, made, 2026, wrapped.Words("en"), wrapped.RECAP["en"])
        tiles = {m["i"]: (m["v"], m["l"], m["s"]) for m in more}
        self.assertEqual(tiles["hammer.fill"], ("2", "bots you made", "1 mini app"))
        self.assertEqual(tiles["face.smiling.inverse"], ("3", "sticker sets", "1 new in 2026"))
        ever = wrapped._more(root, {"username": "alex"}, made, None, wrapped.Words("en"), wrapped.RECAP["en"])
        self.assertEqual(next(m for m in ever if m["i"] == "hammer.fill")["v"], "3")
        made["made"] = {"bots": {"2025": 7, "2026": 2, "?": 1}}         # no mini app: the bots made all time
        more = wrapped._more(root, {"username": "alex"}, made, 2026, wrapped.Words("en"), wrapped.RECAP["en"])
        self.assertEqual(next(m for m in more if m["i"] == "hammer.fill")["s"], "10 all time")

    def test_a_list_cut_inside_the_year_counts_with_a_plus(self):
        """recent_calls and story_archive give the newest 100, not the year's. In January the newest are partly
        this year's: the year before has more than its part of the list, and its counts say so."""
        root = self.home()
        jan, dec = (int(wrapped.dt.datetime(*d, 12).timestamp()) for d in ((2027, 1, 5), (2026, 12, 20)))
        calls = [{"date": jan - i * 3600, "duration_seconds": 60} for i in range(20)] + \
                [{"date": dec - i * 3600, "duration_seconds": 60} for i in range(80)]
        stories = [{"date": "2027-01-03T10:00:00Z", "views": 10}] * 10 + [{"date": "2026-12-01T10:00:00Z", "views": 10}] * 90

        def tiles():
            (root / ".collect" / "extras-2026.json").write_text(json.dumps(
                {"calls": {"calls": calls}, "stories": {"stories": stories, "total": 400}, "spent": {}}))
            more = wrapped._more(root, {"username": "alex"}, self.SUMMARY, 2026, wrapped.Words("en"), wrapped.RECAP["en"])
            return {m["i"]: (m["v"], m["s"]) for m in more}
        got = tiles()
        self.assertEqual((got["phone.fill"], got["circle.dashed"]), (("80+", "1 h 20 min+"), ("90+", "900+ views")))
        calls[-1] = dict(calls[-1], date=int(wrapped.dt.datetime(2025, 12, 30, 12).timestamp()))
        stories[-1] = {"date": "2025-12-30T10:00:00Z", "views": 10}      # the list reaches the year before:
        got = tiles()                                                     # all of the year's are in it
        self.assertEqual((got["phone.fill"], got["circle.dashed"]), (("79", "1 h 19 min"), ("89", "890 views")))

    def test_a_bot_made_in_the_mini_app_is_dated_by_its_id(self):
        day = wrapped.dt.date
        dated = [{"name": "a", "id": None, "day": day(2025, 1, 1)}, {"name": "b", "id": 200, "day": day(2026, 1, 1)},
                 {"name": "gone", "id": 50, "day": day(2023, 1, 1)}]       # b's id from its token; gone was deleted
        owned = [{"name": "a", "id": 100}, {"name": "b_renamed", "id": 200}, {"name": "between", "id": 150},
                 {"name": "newer", "id": 210}, {"name": "older", "id": 90}, {"name": "unknown", "id": None}]
        self.assertEqual(wrapped._bot_days(owned, dated, day(2026, 12, 17)),
                         [day(2025, 7, 2), day(2026, 3, 15), day(2024, 8, 7), None])   # 150 ids in 1096 days
        alone = [{"name": "a", "id": 100}, {"name": "newer", "id": 120}, {"name": "older", "id": 80}]
        once = [{"name": "a", "id": None}]
        self.assertEqual(wrapped._bot_days(alone, [dict(once[0], day=day(2026, 5, 1))], day(2026, 12, 17)),
                         [day(2026, 5, 1), None])                      # one dated bot: newer is its day or later
        self.assertEqual(wrapped._bot_days(alone, [dict(once[0], day=day(2025, 5, 1))], day(2026, 12, 17)), [None, None])
        far = [{"name": "future", "id": 10_000}]
        self.assertEqual(wrapped._bot_days(far, dated, day(2026, 12, 17)), [day(2026, 12, 17)])    # never past today

    def test_paper_blue_pages_in_both_languages(self):
        from unittest import mock
        root = self.home()
        packs = {"rows": [{"name": "Orbits", "uses": 10, "ever": 120, "installs": 1200, "ever_installs": 5000},
                          {"name": "Clouds", "uses": 30, "ever": 50, "installs": 34}]}
        f = dict(self.SUMMARY, packs=packs)
        (root / "summary-fast-2026.json").write_text(json.dumps(f))
        with mock.patch.object(wrapped, "_extra_data", return_value=self.EXTRAS) as extras:
            data = wrapped._paper_data(root, {"name": "Alex Doe"}, f, 2026, None)
            ever = wrapped._paper_data(root, {"name": "Alex Doe"}, f, None, None)
            none = wrapped._paper_data(root, {"name": "Alex Doe"}, dict(f, packs={"rows": [{"name": "O", "uses": 3}]}),
                                       2026, None)
        self.assertEqual((data["installs"], ever["installs"], none["installs"]), ("1,234", "5,000", ""))   # the same packs'
        template = (Path(wrapped.__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
        self.assertIn('if data.installs != "" {', template[template.index("component Stickers("):])
        self.assertEqual(data["pages"], ["sent", "split", "people", "groups", "channels", "stickers", "more", "final"])
        self.assertEqual((data["head"], data["largest"], data["percent"]), ("Alex", "person", 67))
        self.assertEqual((data["people"][0]["name"], data["groups"][0]["name"]), ("Mira", "Ship It Crew"))
        self.assertEqual((data["uses"], data["pack"], data["share"]), ("40", "Clouds", 75))
        self.assertEqual([data[lang]["more"][0]["v"] for lang in ("en", "ru")], ["5", "5"])
        self.assertEqual((data["en"]["message"], data["ru"]["message"]), ("messages", "сообщений"))
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness") as asked:
            for i, key in enumerate(data["pages"]):
                for lang in ("en", "ru"):
                    got = wrapped._widget(["--year", "2026", "--page", key, "--lang", lang])
                    source = Path(got["file"]).read_text(encoding="utf-8")
                    self.assertIn(f"state page = {i}\n", source)
                    self.assertIn("state russian = " + wrapped._loom(lang == "ru"), source)
                    self.assertLessEqual(len(source.encode()), 65536)
            asked.assert_not_called()

    def test_paper_blue_shares_only_the_public_result(self):
        from unittest import mock
        root = self.home()
        (root / ".collect/extras-2026.json").unlink()
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness") as asked, \
                mock.patch.object(wrapped, "_extra_data", return_value=self.EXTRAS) as extras:
            me = {"name": "Alex Doe", "username": "alex"}                    # the home's profile.json
            summary = wrapped._paper_data(root, me, self.SUMMARY, 2026, None)
            # The username, as Telegram shows it, for the posters' head; none without one.
            for username, handle in (("alex_ships", "@alex_ships"), ("@alex_ships", "@alex_ships"), ("", ""), (None, "")):
                who = {"name": "Alex Doe", "username": username}
                self.assertEqual(wrapped._paper_data(root, who, self.SUMMARY, 2026, "story")["handle"], handle)
            for poster in ("story", "card"):
                data = wrapped._paper_data(root, me, self.SUMMARY, 2026, poster)
                self.assertEqual(set(data), {"head", "handle", "messages", "year", "stats", "en", "ru"})
                self.assertEqual(data["handle"], "@alex")
                self.assertEqual([r["en"] for r in data["stats"]], ["People", "Groups", "Bots", "Channel posts"])
                self.assertEqual([r["e"] for r in data["stats"]], ["👤", "👥", "🤖", "📢"])    # Telegram's folders
                self.assertEqual([r["v"] for r in data["stats"]], ["12", "5", "3", "40"])
                for key in ("head", "year", "messages", "stats"):
                    self.assertEqual(data[key], summary[key])
                got = wrapped._widget(["--poster", poster, "--year", "2026", "--lang", "ru"])
                source = Path(got["file"]).read_text(encoding="utf-8")
                no_faces = dict(data, faces={"me": 0, "p0": 0, "p1": 0, "p2": 0})   # the mock gave no photo
                self.assertIn("state data = " + wrapped._loom(no_faces), source)
                self.assertIn(f'state poster = "{poster}"', source)
                self.assertIn("state russian = true", source)
                for private in ("Mira", "Ship It Crew", "Weather Bot", "Alex Ships", "Doe", "phone.fill"):
                    self.assertNotIn(private, source)
            extras.assert_called_once()              # the live recap only, even without the cache
            # The posters ask for the user's own photo, and for nothing of anyone else's.
            self.assertEqual([c.args for c in asked.call_args_list if c.args], [("profile_photo", {})] * 2)

    def test_a_share_button_runs_its_handler(self):
        """A share button's tap runs the recap's own handler (emit "request", 1 to 64 bytes) with what to make, of
        which count and in which language, and tap reads exactly that. Through the agent the taps went astray
        (filmed: asked in a chat without the guide, it sent nothing). share stays for the agent, when the user
        asks in words: it writes that count's poster for preview_widget and says what then."""
        import contextlib
        import io
        from unittest import mock
        self.home()
        template = (Path(wrapped.__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
        button = template[template.index("component ShareButton"):template.index("component Final(")]
        self.assertIn('let request = kind + " " + (data.year == "" ? "all" : data.year) + (russian ? " ru" : " en")',
                      button)
        self.assertIn('emit("request", request)', button)
        self.assertNotIn('emit("ask"', button)
        for name in ("response", "responseError", "asked"):              # Telegram's answer, and whose it is
            self.assertIn(f'state {name} = ""', template)
        self.assertIn('if failure() != "" {', template[template.index("component Final("):])
        # When the picture came into the chat Telegram drew the recap again and the error came back empty, not
        # "" (filmed: "Try again" over a blank error). An empty answer or error is none: no error, and the button
        # as it was, not "Making it…" for good.
        self.assertIn('func said() = trim(response ?? "")', template)
        self.assertIn('func failure() = asked == "" ? "" : trim(responseError ?? "")', template)
        self.assertIn('func waiting() = asked != "" && response == "" && responseError == ""', template)
        self.assertIn('(busy ? recapText("Making it…", "Готовлю…") : base)', button)
        self.assertIn("let busy = waiting()", button)
        self.assertNotIn("responseError !=", template)
        self.assertNotIn("Text(responseError)", template)
        for kind in ("story", "chat"):
            for year in ("2026", "all"):
                for lang in ("ru", "en"):
                    request = f"{kind} {year} {lang}"
                    self.assertTrue(1 <= len(request.encode()) <= 64)
                    self.assertTrue(wrapped.TAP.fullmatch(request), request)
        for bad in ("story 2026", "story 2026 de", "post 2026 ru", "story 2026 ru; ls", "chat 1812 ru"):
            with self.assertRaises(SystemExit):
                wrapped.tap([bad])
        for kind in ("story", "chat"):
            with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), \
                    mock.patch.object(wrapped, "harness") as asked, contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(wrapped.share([kind, "2026", "ru"]), 0)
            # A poster is drawn, not sent; it asks only for the user's own photo.
            self.assertEqual([c.args for c in asked.call_args_list if c.args], [("profile_photo", {})])
            got = json.loads(out.getvalue())
            poster = "tg-recap-" + ("story" if kind == "story" else "card")
            width = 540 if kind == "story" else 600                         # 1080 × 1920 and 1200 × 676
            self.assertEqual((got["widget"], got["next"]),
                             (poster, f'preview_widget {{"name": "{poster}", "width": {width}}}'))
            self.assertEqual(got["then"], "send_file its png here")             # a Story's picture too
            source = Path(got["file"]).read_text(encoding="utf-8")
            self.assertIn("state russian = true", source)
            self.assertIn('"year": "2026"', source)
        with self.assertRaises(SystemExit):
            wrapped.share(["story"])

    def test_a_tap_shares_without_the_agent(self):
        """tap draws the count's poster with Dictator's renderer and sends it into the assistant chat from a
        process of its own, so a slow send outlives the handler's 30 s; the button says what is known by then.
        A Story's picture goes there too: nothing posts a Story, the user does in Telegram's own editor. A
        failure goes to stderr, which the recap shows in its summary's place, and every tap to share.log."""
        import base64
        import contextlib
        import io
        import warnings
        from unittest import mock
        self.home()
        picture = base64.b64encode(fake_dictator.png()).decode()
        called = self.dir / "called.txt"                      # the send runs in a child: its calls, in a file

        def dictator(tool, args=None, service="telegram", timeout=180):
            with open(called, "a", encoding="utf-8") as out:
                out.write(f"{service} {tool}" + (f" {args.get('width')}" if tool == "preview_widget" else "") + "\n")
            if tool == "preview_widget":
                return {"data": picture}
            if tool == "send_file" and slow:
                import time
                time.sleep(3)
            return {"sent": True}

        log = self.dir / "tg-wrapped" / "share.log"
        for kind, slow, said in (("chat", False, "В чате ✓"), ("story", False, "В чате ✓"), ("story", True, "Отправляю…")):
            with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "TAP_TIME", 1.5), \
                    mock.patch.object(wrapped, "harness", side_effect=dictator), warnings.catch_warnings(), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                warnings.simplefilter("ignore", DeprecationWarning)   # the test runner has threads; a handler has none
                self.assertEqual(wrapped.tap([f"{kind} 2026 ru"]), 0)
            self.assertEqual(out.getvalue().strip(), said)
        import time
        for _ in range(50):                                   # the slow send is still out when its tap answered
            if len(log.read_text(encoding="utf-8").splitlines()) == 3:
                break
            time.sleep(0.1)
        taps = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(t["tap"], t["sent"]) for t in taps], [("chat 2026 ru", True), ("story 2026 ru", True),
                                                                 ("story 2026 ru", True)])
        self.assertTrue((self.dir / "tg-wrapped" / "share" / "tg-recap-story-2026.png").read_bytes().startswith(b"\x89PNG"))
        tools = called.read_text(encoding="utf-8").splitlines()
        self.assertEqual(tools.count("widgets send_file"), 3, tools)          # each picture into the chat
        # Laid out wider than preview_widget's 360, for a picture as sharp as the screen it is seen on.
        self.assertEqual([t for t in tools if "preview_widget" in t],
                         ["widgets preview_widget 600", "widgets preview_widget 540", "widgets preview_widget 540"])
        self.assertFalse([t for t in tools if t.endswith("post_story")], tools)
        # No picture, or Dictator says no: the reason, in the recap's language, and nothing sent.
        for drawn, sent, why in (({"data": ""}, None, "Не вышло: Dictator drew no picture"),
                                 ({"data": picture}, RuntimeError("The file is too big"),
                                  "Не вышло: The file is too big")):
            def refusing(tool, args=None, service="telegram", timeout=180):
                if tool == "preview_widget":
                    return drawn
                raise sent
            with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), \
                    mock.patch.object(wrapped, "harness", side_effect=refusing), warnings.catch_warnings(), \
                    contextlib.redirect_stdout(io.StringIO()):
                warnings.simplefilter("ignore", DeprecationWarning)
                with self.assertRaises(SystemExit) as stop:
                    wrapped.tap(["story 2026 ru"])
            self.assertEqual(stop.exception.code, why)
        # A Dictator that knows no width: the picture as it draws it, not a failure.
        drawn = []

        def narrow(tool, args=None, service="telegram", timeout=180):
            if tool == "preview_widget":
                drawn.append(sorted(args))
                if "width" in args:
                    raise RuntimeError("unknown argument: width")
                return {"data": picture}
            return {"sent": True}
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness", side_effect=narrow), \
                warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()) as out:
            warnings.simplefilter("ignore", DeprecationWarning)
            self.assertEqual(wrapped.tap(["chat 2026 ru"]), 0)
        self.assertEqual(drawn, [["loom", "name", "width"], ["loom", "name"]])
        self.assertTrue(out.getvalue().strip())

    def test_nothing_posts_a_story(self):
        """The user asked for the picture, not a post: a Story's goes into the assistant chat like the chat's, and
        the user posts it in Telegram's own editor. Nothing calls post_story or tells the agent to."""
        root = Path(__file__).resolve().parent.parent
        self.assertNotIn('"post_story"', Path(wrapped.__file__).read_text(encoding="utf-8"))
        self.assertNotIn("post_story", (root / "tools" / "build_dictator_plugin.py").read_text(encoding="utf-8"))
        loom = (root / "skills" / "tg-wrapped" / "widget" / "recap.loom").read_text(encoding="utf-8")
        self.assertIn('recapText("For a Story", "Для сторис")', loom)                # a picture, not a post
        self.assertNotIn("В сторис", loom)

    def test_posters_carry_the_user_the_title_and_the_credit(self):
        """The shared pictures (asked for on them, 20.12): the user's photo as tall as their name and username, the
        recap's title in a pill (not a grey line), each row with its folder's emoji, and "by @gramnews" in the
        bottom right corner. The live recap draws neither the credit nor the emoji."""
        template = (Path(wrapped.__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
        root = template[template.index("HStack(spacing: 0) {\n    ZStack {"):]
        story = root[root.index('if poster == "story" {'):root.index('} else if poster == "card" {')]
        card = root[root.index('} else if poster == "card" {'):root.index("} else {")]
        live = root[root.index("} else {"):root.index("}.frame(width: across()")]
        self.assertIn("Credit(", story)
        self.assertIn("Credit(", card)
        self.assertNotIn("Credit(", live)
        self.assertIn('Text("by @gramnews")', template)
        # Loom's frame places no Text: the Text is as wide as the frame, its words placed by textAlign, halfway down
        # (alignment: .bottomTrailing drew the credit at the left, over the count, on both pictures: 20.12).
        credit = template[template.index("component Credit("):]
        credit = credit[:credit.index("\n}\n")]
        self.assertIn("textAlign(.trailing)", credit)
        self.assertNotRegex(template, r"\.frame\([^)\n]*alignment: \.bottom")
        for name in ("Story", "Card"):
            body = template[template.index(f"component {name}(s, t) {{"):]
            body = body[:body.index("\n}\n")]
            for part in ("Profile(", "Pill(", "Summary("):
                self.assertIn(part, body)
            self.assertNotIn("muted", body)
        self.assertIn('if poster != "" && (row.e ?? "") != "" {', template)
        profile = template[template.index("component Profile("):template.index("component Handle(")]
        self.assertIn("Avatar(size: av * s)", profile)                  # as tall as the two lines beside it
        self.assertIn("Handle(value: handle()", profile)

    def test_no_component_has_an_if_for_a_body(self):
        """A component whose body is an if has no layer: a modifier on it is dropped with a warning, and send_widget
        refuses a widget that has one (".offset on Avatar is dropped: its body is an if")."""
        import re
        template = (Path(wrapped.__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
        bodies = re.findall(r"^component (\w+)\(.*\) \{\n(?:    (?:let |//).*\n)*    (\S+)", template, flags=re.M)
        self.assertGreater(len(bodies), 25)
        for name, first in bodies:
            self.assertNotEqual(first, "if", name)

    def test_sprites_have_a_constant_scale(self):
        """send_widget refuses a sprite whose scale is worked out: "Sprite scale: is a constant number of points
        per pixel, 0…64". The script writes the one that draws each sheet at its size; nothing scales a photo,
        since under a .scale its circle's clip came off (a square with one round corner, filmed in Telegram).
        A sprite draws from its frame's top left: a smaller circle showed the photo's corner (filmed), so the
        sprite moves by half the difference and the circle shows the middle."""
        import re
        template = (Path(wrapped.__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
        sprites = re.findall(r"Sprite\(([^)]*)\)(\.offset\([^)]*\))?", template)
        self.assertEqual(len(sprites), 4)
        for args, moved in sprites:
            self.assertRegex(args, r'^"p?\w+", clip: "still", scale: 0\.5$')
            self.assertEqual(moved, ".offset(x: off, y: off)")
        face = template[template.index("component Face("):template.index("// </faces>")]
        self.assertNotIn(".scale(", face)
        self.assertNotIn(".opacity(", face)                  # a photo leaves with its page, not before it
        self.assertIn("let off = (size - (faceSizes[sheet] ?? size)) / 2", face)
        self.assertIn("}.frame(width: size, height: size).cornerRadius(size / 2).clip()", face)
        sizes = re.search(r"^let faceSizes = (\[.*\])$", template, re.M).group(1)
        self.assertEqual(dict(re.findall(r'"(\w+)": (\d+)', sizes)), {k: str(v) for k, v in wrapped.FACES.items()})
        # A widget with sprites is a game to Telegram, sent only with keys that do what its buttons do: "this
        # game has no keyboard controls: add on key(code, down) { … } that maps the arrows, WASD and space".
        keys = re.search(r"^on key\(code\) \{\n(.*?)^\}", template, flags=re.M | re.S)
        self.assertIsNotNone(keys)
        for name in ("right", "left", "up", "down", "space", "w", "a", "s", "d"):
            self.assertIn(f'k == "{name}"', keys.group(1))
        self.assertIn('show(current() == "final" ? 0 : page + 1)', keys.group(1))
        self.assertIn("show(page - 1)", keys.group(1))

    def test_pages_turn_by_their_own_drift(self):
        """In a chat bubble Telegram swaps a container's content at once, and a page's own exit left its photos
        behind (sprites vanished at once; faded out first, they blinked away before the page moved: both filmed).
        So the page on screen drifts off by its own offset, blur and opacity, which its photos follow, and then
        the new page, a keyed child, comes in part by part. The swap is no animated update: with withAnimation in
        its action Telegram animated the drift's return too, and the page that had drifted off came back over the
        new one without its photos (filmed). Nothing a turn changes restarts a part on screen."""
        template = (Path(wrapped.__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
        recap = template[template.index("component Recap("):template.index("component Story(")]
        self.assertNotIn("contentTransition", recap)
        self.assertNotIn(".transition(", recap)
        self.assertIn("for p in [page] key p {", recap)
        self.assertIn("}.offset(x: reduce ? 0 : -leaving * 24 * s).blur(reduce ? 0 : abs(leaving) * 6)"
                      ".opacity(1 - abs(leaving))\n        }.frame(width: 360 * s, height: 352 * s).clip()", recap)
        for gone in ("func turn()", "func photos()", "state hide", "hide ="):
            self.assertNotIn(gone, template)
        show = template[template.index("func show(to)"):template.index("on key(code)")]
        self.assertIn("&& leaving == 0 {", show)                  # a tap while a page drifts off is dropped
        drift = "withAnimation(0.16) { leaving = dir }"
        self.assertLess(show.index("dir = to > page ? 1 : -1"), show.index(drift))
        self.assertLess(show.index(drift), show.index("after(0.16) {"))
        # The new page takes its place at once, standing, and the drift is undone with it; only its parts and the
        # header animate. Under Reduce motion the page comes in by fading, in an action of its own.
        swap = show[show.index("after(0.16) {"):]
        self.assertIn("after(0.16) {\n            came = dir\n            page = to\n            if reduce {", swap)
        self.assertEqual(swap.count("withAnimation"), 1)
        self.assertIn("if reduce {\n                after(0.01) { withAnimation(0.2) { leaving = 0 } }\n"
                      "            } else {\n                leaving = 0\n            }", swap)
        self.assertIn("state came = 0", template)                  # the first page drawn stands still
        enter = template[template.index("component Enter("):template.index("component Messages(")]
        self.assertIn("let still = came == 0 || reduce", enter)
        # The keyframes move a layer of their own. On the layer the call's .offset moved, the x track drew a part
        # without its offset while it played, and the part jumped into place at the end (filmed in Telegram).
        self.assertIn("    ZStack(alignment: .topLeading) {\n        ZStack(alignment: .topLeading) { content }"
                      ".anchor(.leading)\n            .keyframes(", enter)
        self.assertEqual(template.count(".keyframes("), 2)          # Enter's, and a flight line drawing itself
        self.assertIn("still ? [1, 1, 1] : [0, 0, 1]", enter)
        # Every part of every page comes in: no bare view is left to pop in at once.
        pages = template[template.index("component Messages("):template.index("component ShareButton(")]
        pages += template[template.index("component Final("):template.index("component Page(")]
        for line in pages.splitlines():
            if re.match(r"^ {8}(Line|Headline|Avatar|Plane|Trail|Loop|Sticker|Gift|Image|Rect)\(", line):
                self.fail("not in Enter: " + line.strip())
        self.assertGreaterEqual(pages.count("Enter(n: "), 30)

    def test_a_line_fits_at_the_size_it_is_drawn(self):
        """Under 20 pt the system font draws wider: measured on a Mac with AppKit, "сообщений отправлено" is
        11.07 em at 29 pt, 11.78 at 13 and 12.01 at 11, and "Топ-3 по сообщениям · Всего 49 человек" 19.23 em at
        29 and 20.37 at 14. The chat's card is drawn at half its design size, and with the estimate taken at any
        size, its "сообщений отправлено" was cut short (seen in Telegram). Shrunk as Line shrinks it, each line
        fits at the size it ends up drawn at, on the card, the Story and the live recap."""
        template = (Path(wrapped.__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
        self.assertIn("func wider(pt) = 1 + max(0, 20 - pt) * 0.014", template)
        self.assertIn("let f = max(min(14, size) * s, size * s * min(1, w / max(1, ems(value, 0.58) * size * "
                      "wider(size * s))))", template)
        self.assertIn("ems(value, 0.62) * size * wider(size * s)", template)

        def measured(table, pt):                       # em at pt, straight between the sizes measured
            sizes = sorted(table)
            if pt <= sizes[0]:
                return table[sizes[0]]
            for a, b in zip(sizes, sizes[1:]):
                if pt <= b:
                    return table[a] + (table[b] - table[a]) * (pt - a) / (b - a)
            return table[sizes[-1]]

        # The template's ems(), in Python: its own character classes, its own weights.
        sums = re.search(r"^func ems\(v, base\) = (.*)$", template, re.M).group(1)
        space, lower, narrow, digit, capital = re.findall(r'hits\(v, "(\[[^"]+\])"\)', sums)
        self.assertEqual(sums, f'base * count(v) + (0.25 - base) * hits(v, "{space}") + (0.52 - base) * '
                               f'hits(v, "{lower}") - 0.2 * hits(v, "{narrow}") + (0.68 - base) * hits(v, "{digit}") '
                               f'+ (0.9 - base) * hits(v, "%") + (0.68 - base) * hits(v, "{capital}") '
                               f'+ 0.6 * (utf16(v) - count(v))')

        def ems(v, base):
            hits = lambda c: len(re.findall(c, v))
            return (base * len(v) + (0.25 - base) * hits(space) + (0.52 - base) * hits(lower) - 0.2 * hits(narrow)
                    + (0.68 - base) * hits(digit) + (0.9 - base) * hits("%") + (0.68 - base) * hits(capital)
                    + 0.6 * (len(v.encode("utf-16-le")) // 2 - len(v)))

        sent = {11: 12.01, 13: 11.78, 14: 11.63, 17: 11.39, 20: 11.19, 21: 11.14, 26: 11.07, 29: 11.07}
        top = {11: 21.09, 13: 20.64, 14: 20.37, 17: 19.90, 20: 19.51, 21: 19.40, 26: 19.24, 29: 19.23}
        lines = [("сообщений отправлено", sent, 29, 294, 0.5),                     # the chat's card
                 ("сообщений отправлено", sent, 26, 312, 1),                       # the Story
                 ("сообщений отправлено", sent, 21, 312, 1),                       # the recap's last page
                 ("Топ-3 по сообщениям · Всего 49 человек", top, 14, 312, 1)]      # a page's caption
        for value, table, size, w, s in lines:
            wider = 1 + max(0, 20 - size * s) * 0.014
            f = max(min(14, size) * s, size * s * min(1, w / max(1, ems(value, 0.58) * size * wider)))
            self.assertLessEqual(measured(table, f) * f, w * s, (value, size, s, f))
        # Without wider(), the card's line was cut (as seen): the test can tell.
        f = 29 * 0.5 * min(1, 294 / (ems("сообщений отправлено", 0.58) * 29))
        self.assertGreater(measured(sent, f) * f, 294 * 0.5)
        # A big count is bold (Headline, base 0.62): never short of its glyphs in SF Pro Bold, as measured on a Mac
        # at 45 pt (each narrower at 90), summed without kerning. Digits at 0.64 left a five-digit count 0.4 pt over
        # its 312, and Telegram cut it to "…" on the card and both share pictures (20.12).
        bold = {"0": .664, "1": .488, "2": .611, "3": .637, "4": .655, "5": .633, "6": .660, "7": .580, "8": .657,
                "9": .660, ",": .249, "\u202f": .107, "%": .898}
        for value in ("88,888", "808,080", "1,000,000", "99,999,999", "88\u202f888", "888\u202f888", "100%", "70%"):
            self.assertGreaterEqual(ems(value, 0.62), sum(bold[c] for c in value), value)

    def test_group_letters_sit_in_the_middle(self):
        """A group's letter filmed in Telegram sat left of its circle's middle (by the glyph's own width, so the
        narrow ones most). Centred across the whole circle, it was filmed 1.25 pt below the middle of a 24 pt
        circle: it goes up by that much."""
        template = (Path(wrapped.__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
        group = template[template.index("component GroupAvatar("):template.index("// Live pages use")]
        self.assertIn(".textAlign(.center).frame(width: size, height: size).offset(y: -size * 0.032)", group)

    def test_lines_break_for_sense(self):
        """The recap's lines are set by hand, so they break by sense: a number keeps the word it counts on its line
        ("раз." alone under its count was a broken line), and a one- or two-letter preposition or conjunction leans
        on the word after it (Milchin; for English, any word of one or two letters): no line ends on one."""
        import re
        template = (Path(wrapped.__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
        stickers = template[template.index("component Stickers("):template.index("component Extras(")]
        self.assertIn('Counted(lead: "", value: number(data.uses), tail: t.times + ".", ', stickers)
        self.assertNotIn("Line(value: t.times", stickers)
        groups = template[template.index("component Publishing("):template.index("component Stickers(")]
        self.assertIn('Counted(lead: recapText("in", "в"), value: value, tail: noun, ', groups)
        # Three texts on one baseline: Telegram sized a line of spans by its small words, and the number rose out
        # of it onto the line above (filmed).
        counted = template[template.index("component Counted("):template.index("// <plane>")]
        self.assertNotIn("Span(", counted)
        self.assertIn("HStack(spacing: gap * s, alignment: .firstBaseline) {", counted)
        # Loom draws a stack in the middle of its frame whatever frame(alignment:) says: "в 62 группах." stood
        # centred under a left-aligned "Вы писали" (filmed 21.12). A Spacer after the words keeps them at the left.
        self.assertIn("        }\n        Spacer()\n    }.frame(width: w * s, height: h * s)\n}", counted)
        self.assertNotIn("alignment: .leading", counted)
        russian = {"а", "в", "во", "и", "к", "ко", "о", "об", "с", "со", "у", "до", "за", "из", "на", "но", "от", "по"}
        text = r'recapText\("((?:[^"\\]|\\.)*)", "((?:[^"\\]|\\.)*)"\)'
        pairs = re.findall(text, template)
        leads = re.findall(r"lead: " + text, template)       # a lead stands on the line of what follows it
        self.assertEqual(leads, [("in", "в")])
        self.assertGreater(len(pairs), 25)
        for en, ru in pairs:
            if (en, ru) in leads or en.endswith(" "):
                continue
            for words, short in ((en, lambda w: len(w) <= 2 or w == "the"), (ru, lambda w: w in russian)):
                self.assertFalse(short(words.rstrip(" .:").split(" ")[-1].lower()), words)

    def test_legacy_summary_including_saved_messages_cannot_be_shared(self):
        from unittest import mock
        root = self.home()
        old = dict(self.SUMMARY, by_kind={"saved": {"messages": 900, "chats": 1}})
        (root / "summary-fast-2026.json").write_text(json.dumps(old))
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness") as calls:
            for args in ([], ["--poster", "story"], ["--poster", "card"]):
                with self.assertRaisesRegex(SystemExit, "start --fast --year 2026"):
                    wrapped._widget(["--year", "2026", *args])
            calls.assert_not_called()
        (root / "run-fast-2026.pid").write_text("999999")
        (root / "run-fast-2026.log").write_text(json.dumps({"finished": True, "say": "Old count"}))
        self.assertNotIn("say", wrapped._runs(root)[0])

    def test_paper_blue_sparse_and_all_time(self):
        from unittest import mock
        root = self.home()
        with mock.patch.object(wrapped, "_extra_data", return_value={}):
            empty = wrapped._paper_data(root, {}, {}, None, None)
            self.assertEqual((empty["head"], empty["year"], empty["messages"], empty["pages"]),
                             ("", "", "0", ["sent", "final"]))
            f = dict(self.SUMMARY, messages=1000, by_kind={"bot": {"messages": 800}, "person": {"messages": 200}},
                     packs={"rows": [{"name": "Orbits", "uses": 10, "ever": 120}]})
            data = wrapped._paper_data(root, {}, f, None, None)
            self.assertEqual((data["largest"], data["percent"], data["uses"]), ("bot", 80, "120"))

    def test_the_live_recap_draws_profile_photos_as_pixels_art(self):
        """A message widget draws no image files and no vector art, but it draws pixel art from its own source:
        the user's photo and the top people's go in as that, at two pixels a point. A poster has the user's photo
        alone, cut to its own circle. Refused, the recap goes again as it was before them."""
        import base64
        import io
        import re
        from unittest import mock
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("needs Pillow")
        root = self.home()
        colours = {None: "#336699", "11": "#FF8800", "12": "#00AA55", "13": "#AA00AA"}
        refuse = []

        def harness(tool, arguments=None, service="telegram", timeout=0):
            asked.append((tool, arguments))
            if tool == "send_widget":
                if refuse:
                    raise RuntimeError(refuse.pop())
                return {"shown": True}
            out = io.BytesIO()
            Image.new("RGB", (120, 90), colours[(arguments or {}).get("chat")]).save(out, "PNG")   # cut square
            return {"data": base64.b64encode(out.getvalue()).decode(), "mime_type": "image/png", "kind": "photo"}

        def recap(*argv):
            with mock.patch.dict(os.environ, {"HOME": str(self.dir)}), mock.patch.object(wrapped, "harness", harness):
                got = wrapped._widget(["--year", "2026", *argv])
            return got, Path(got["file"]).read_text(encoding="utf-8")
        f = json.loads((root / "summary-fast-2026.json").read_text())
        f["top_people"] = [{"id": "11", "title": "Mira", "mine": 300}, {"id": "12", "title": "Tom H.", "mine": 200},
                           {"title": "Sam", "mine": 100}]             # a summary from before ids: found by name
        (root / "summary-fast-2026.json").write_text(json.dumps(f))
        (root / ".collect" / "fast-2026.json").write_text(json.dumps({"13": {"title": "Sam", "kind": "person"}}))
        asked = []
        got, source = recap()
        self.assertEqual([a for t, a in asked if t == "profile_photo"], [{}, {"chat": "11"}, {"chat": "12"},
                                                                         {"chat": "13"}])
        self.assertEqual([a["loom"] for t, a in asked if t == "send_widget"], [source])
        self.assertLessEqual(len(source.encode()), 65536)
        for sheet, px, colour in (("me", 92, "#336699"), ("p0", 60, "#FF8800"), ("p1", 60, "#00AA55"),
                                  ("p2", 60, "#AA00AA")):
            art = re.search(rf'^pixels {sheet}Art\(palette: \[(.*)\], size: \[{px}, {px}\], data: "(\w+)"\)$',
                            source, flags=re.M)
            self.assertIsNotNone(art, sheet)
            self.assertEqual(len(art.group(2)), px * px)                 # one character a pixel, on one line
            self.assertIn(f'": "{colour}"', art.group(1))
            self.assertIn(f'spritesheet {sheet}(image: "{sheet}Art", frame: {px}, ', source)
        self.assertIn('"faces": ["me": 92, "p0": 60, "p1": 60, "p2": 60]', source)
        self.assertIn("mask(path: planeOutline)", source)                 # Telegram's own plane
        self.assertIn('mask(path: d, stroke: thick, cap: "round", join: "round")', source)   # the flight lines
        self.assertIn("keyframes(strokeEnd: reduce ? [1, 1, 1] : [0, 0, 1]", source)       # draw themselves
        self.assertNotIn("trailBars", source)
        # Dictator refuses a palette of more colours: "pixels palette: has 1…60 colours".
        import random
        rng = random.Random(7)
        busy = Image.new("RGB", (120, 120))
        busy.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(120 * 120)])
        art = wrapped._pixels("me", busy, 92)[0]
        self.assertLessEqual(len(re.findall(r'"\w": "#[0-9A-F]{6}"', art)), 60)

        # Two chats called Sam: the photo could be either's, so neither is shown.
        (root / ".collect" / "fast.json").write_text(json.dumps({"14": {"title": "Sam", "kind": "person"}}))
        asked = []
        got, source = recap()
        self.assertIn('"faces": ["me": 92, "p0": 60, "p1": 60, "p2": 0]', source)
        self.assertEqual([a for t, a in asked if t == "profile_photo"], [{}, {"chat": "11"}, {"chat": "12"}])

        # Refused: sent again as before the photos and the plane, and kept so for a send by name.
        refused = 'Widget uses an unsupported view, effect or asset. Use procedural game art and SF Symbols.'
        asked, refuse = [], [refused]
        got, source = recap()
        sent = [a["loom"] for t, a in asked if t == "send_widget"]
        self.assertEqual((len(sent), got["shown"], got["plain"], got.get("next")), (2, True, refused, None))
        self.assertIn("Sprite(", sent[0])
        self.assertEqual(sent[1], source)
        for art in ("Sprite(", "pixels ", "spritesheet ", "mask(path:", "planeOutline", "trailPath", "strokeEnd"):
            self.assertNotIn(art, source)
        self.assertIn('Image("paperplane.fill")', source)
        self.assertIn("let trailBars = [[", source)
        self.assertIn('"faces": ["me": 0, "p0": 0, "p1": 0, "p2": 0]', source)

        # A poster is the user's own picture: their photo alone, cut to the circle it has on preview_widget's
        # canvas, and Telegram's plane, both as the chat draws them. A page preview shows no one's photo.
        for poster, points in (("story", 102), ("card", 60)):
            asked = []
            got, source = recap("--poster", poster)
            self.assertEqual(asked, [("profile_photo", {})])
            px = points * 2
            self.assertIn(f'"faces": ["me": {px}, "p0": 0, "p1": 0, "p2": 0]', source)
            self.assertIn(f'let faceSizes = ["me": {points}, "p0": 30, "p1": 30, "p2": 30]', source)
            self.assertRegex(source, rf'(?m)^pixels meArt\(palette: .*, size: \[{px}, {px}\], data: "\w{{{px * px}}}"\)$')
            self.assertIn('pixels p0Art(palette: ["a": "#00000000"], size: [1, 1], data: "a")', source)
            self.assertIn("mask(path: planeOutline)", source)
            self.assertNotIn("trailBars", source)
            self.assertIn('state poster = "%s"' % poster, source)
        with mock.patch.object(wrapped, "_photo", return_value=None):     # no photo: the silhouette, the plane
            source = recap("--poster", "card")[1]
        self.assertNotIn("Sprite(", source)
        self.assertIn("mask(path: planeOutline)", source)
        asked = []
        self.assertEqual(recap("--page", "people")[1].count("Sprite("), 0)
        self.assertEqual(asked, [])

        # No photo (an older Dictator, none set, no Pillow): the silhouettes, and no sheets at all.
        with mock.patch.object(wrapped, "_photo", return_value=None):
            got, source = recap()
        self.assertNotIn("Sprite(", source)
        self.assertIn("mask(path: planeOutline)", source)

        # A long recap leaves less room: the photos go in less sharp, then not at all.
        template = (Path(wrapped.__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
        me = {"me": Image.new("RGB", (50, 50), "#123456")}
        art = {px: sum(len(x.encode()) for x in wrapped._pixels("me", me["me"], px)) - 140 for px in (92, 69, 46)}
        base = wrapped._with_faces(template, {}, {"head": "Alex"})       # every sheet one pixel, the data in
        for room, px in ((art[92] + 50, 92), ((art[92] + art[69]) // 2, 69), ((art[69] + art[46]) // 2, 46),
                         (art[46] // 2, None)):
            padded = base + "// " + "x" * (65536 - 256 - len(base.encode()) - room - 4) + "\n"
            out = wrapped._with_faces(padded, me, {"head": "Alex"})
            if px:
                self.assertLessEqual(len(out.encode()), 65536)
                self.assertIn(f'"faces": ["me": {px}, "p0": 0, "p1": 0, "p2": 0]', out)
                scale = {92: "0.5", 69: "0.6667", 46: "1"}[px]                  # each sheet at 46 and 30 points
                self.assertEqual(set(re.findall(r'Sprite\("\w+", clip: "still", scale: ([\d.]+)\)', out)), {scale})
            else:
                self.assertIsNone(out)

    def test_loom_source_bounds_and_drawable_art(self):
        import re
        from unittest import mock
        root = self.home()
        title = '🏔"\\(page)\n' * 300
        many = [{"title": title, "mine": 52}] * 20
        f = dict(self.SUMMARY, top_people=many, top_groups=many, own_channels=many,
                 top_bots=many, packs={"rows": [{"name": title, "uses": 1300000}]})
        (root / "summary-fast-2026.json").write_text(json.dumps(f))
        data = wrapped._paper_data(root, {}, f, 2026, None)
        self.assertEqual([len(data[key]) for key in ("people", "groups", "channels")], [3, 5, 3])
        self.assertLess(len(json.dumps(data, ensure_ascii=False).encode()), 16 * 1024 - 512)
        with mock.patch.dict(os.environ, {"HOME": str(self.dir)}):
            source = Path(wrapped._widget(["--year", "2026", "--page", "people"])["file"]).read_text()
        self.assertLessEqual(len(source.encode()), 65536)
        self.assertIn(r'\"\\(page)', source)
        # Dictator refuses to send a message widget that draws vector art (Svg, Path) or calls what the shipped
        # Loom lacks (text.measure, kerning). A page preview lays its flight lines in bars along the same curves.
        for refused in ("Svg(", "Path(", "text.measure(", ".kerning("):
            self.assertNotIn(refused, source)
        for name, count in (("trailBars", 79), ("loopBars", 47)):
            rows = json.loads(re.search(rf"let {name} = (\[.*\])", source).group(1))
            self.assertEqual(len(rows), count)
            self.assertLessEqual(len(rows), 96)        # Bars draws slice(list, 0, 96)
            self.assertTrue(all(len(row) == 4 for row in rows))
            centres = [(x + length / 2, y) for x, y, length, _ in rows]     # 4 units apart: they meet
            self.assertTrue(all(math.dist(a, b) <= 4.3 for a, b in zip(centres, centres[1:])))
        # Dictator won't send a widget whose loop has no compile-time bound ("builds every row at once"):
        # check_widget passes it, send_widget refuses it. A list literal's length is known; send_widget took
        # the [page] loop in a probe Telegram drew.
        for loop in re.findall(r"^\s*for .+? in (.+?) key ", source, flags=re.M):
            self.assertTrue(loop.startswith("slice(") or re.fullmatch(r"\[[^\[\]]*\]", loop), loop)
        # Telegram may lay the card out at width 0 first: everything sized from the width goes through wide().
        self.assertIn("func wide() = box.width > 0 ? box.width : 360", source)
        self.assertEqual(source.count("box.width"), 2)


class Patience(unittest.TestCase):
    """What Telegram will never answer is not waited for; a bad network is waited out, then the run stops."""

    def collector(self, fail):
        self.tmp = tempfile.TemporaryDirectory()
        c = wrapped.Collector(2026, Path(self.tmp.name) / "m.jsonl", say=lambda t: None)
        self.calls, real = [], wrapped.harness
        def harness(tool, args=None, **k):
            self.calls.append(tool)
            raise fail
        wrapped.harness = harness
        self.addCleanup(lambda: setattr(wrapped, "harness", real))
        self.addCleanup(self.tmp.cleanup)
        return c

    def test_a_chat_that_is_gone_is_asked_once(self):
        c = self.collector(RuntimeError("PEER_ID_INVALID: no such chat"))
        self.assertIsNone(c.call("message_counts", chat=1))
        self.assertEqual((len(self.calls), c.failure), (1, "never"))

    def test_a_word_in_a_chat_name_is_not_a_bad_network(self):
        # Not an admin: a "no" that will not change, whatever the channel is called.
        c = self.collector(RuntimeError("Couldn't load recent actions of “Night Network”. Only its admins see "
                                        "them, and basic groups have none."))
        self.assertIsNone(c.call("admin_log", chat=1, limit=1))
        self.assertEqual((len(self.calls), c.failure, c.outage), (1, "never", 0))
        # A name Telegram writes without quotes is known from the chat list.
        c = self.collector(RuntimeError("Telegram didn't send the details of Busy Bees Club, so its "
                                        "statistics couldn't be checked"))
        c.named([{"id": 5, "title": "Busy Bees Club"}])
        self.assertIsNone(c.call("chat_info", chat=5))
        self.assertEqual((len(self.calls), c.failure), (1, "never"))
        # Telegram's own words still count, names or not.
        c = self.collector(RuntimeError("Telegram is busy with “Night Network”, try later"))
        self.assertIsNone(c.call("admin_log", chat=1, limit=1))
        self.assertEqual(c.failure, "later")
        self.assertGreater(len(self.calls), 3)

    def test_a_card_left_unanswered_is_asked_once(self):
        # Telegram held the card three minutes; a second call would put a second card under it.
        for fail in (RuntimeError("my_sticker_sets timed out"), TimeoutError("timed out")):
            c = self.collector(fail)
            self.assertIsNone(c.call("my_sticker_sets", action="list"))
            self.assertEqual((len(self.calls), c.failure, c.outage), (1, "never", 0))
        import urllib.error                                  # Dictator restarting: no card was shown, asked again
        c = self.collector(urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")))
        self.assertIsNone(c.call("my_bots"))
        self.assertGreater(len(self.calls), 3)
        seen = []
        real = wrapped.harness
        wrapped.harness = lambda tool, args=None, timeout=0, **k: seen.append(timeout) or {"sets": []}
        try:
            c.call("send_message", chat="@Stickers", text="/packtop 5")
            c.call("message_counts", chat=1)
        finally:
            wrapped.harness = real
        self.assertEqual(seen, [wrapped.CARD_WAIT, 75])     # waited past the card's three minutes, the rest not

    def test_dictator_restarting_is_waited_out_not_taken_as_a_no(self):
        import urllib.error
        c = self.collector(urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")))
        self.assertIsNone(c.call("message_counts", chat=1))
        self.assertEqual(c.failure, "later")
        self.assertGreater(len(self.calls), 3)

    def test_a_bad_network_is_waited_out_then_the_run_stops(self):
        import urllib.error
        c = self.collector(urllib.error.URLError(TimeoutError("timed out")))
        self.assertIsNone(c.call("message_counts", chat=1))
        self.assertEqual(c.failure, "later")
        self.assertGreater(len(self.calls), 3)
        c.call("message_counts", chat=2)
        with self.assertRaises(SystemExit):                  # three in a row: stop, what was counted is saved
            c.call("message_counts", chat=3)


class AccountSwitch(unittest.TestCase):
    def test_another_account_never_sees_the_last_ones_files(self):
        root = Path(tempfile.mkdtemp()) / "tg-wrapped"
        root.mkdir()
        (root / "profile.json").write_text(json.dumps({"id": 7}))
        (root / "summary-fast.json").write_text("{\"messages\": 5}")
        who, real = {"id": 9}, wrapped.harness
        wrapped.harness = lambda tool, args=None, **k: dict(who)
        try:
            wrapped.account(root)
            self.assertFalse((root / "summary-fast.json").exists())
            self.assertTrue((root / "accounts" / "7" / "summary-fast.json").exists())
            self.assertEqual((root / ".account").read_text(), "9")
            (root / "summary-fast.json").write_text("{\"messages\": 1}")
            who["id"] = 7
            wrapped.account(root)
            self.assertEqual(json.loads((root / "summary-fast.json").read_text())["messages"], 5)
            self.assertTrue((root / "accounts" / "9" / "summary-fast.json").exists())
            wrapped.account(root)
            self.assertEqual(json.loads((root / "summary-fast.json").read_text())["messages"], 5)
            (root / "run-fast.pid").write_text(str(os.getpid()))   # a run still writes here: nothing moves
            who["id"] = 9
            wrapped.account(root)
            self.assertEqual((root / ".account").read_text(), "7")
            (root / "run-fast.pid").unlink()
            who["id"] = 7
            (root / "summary-fast.json").write_text(json.dumps({"account": "9", "messages": 1}))
            home, os.environ["HOME"] = os.environ["HOME"], str(root.parent)
            try:
                with self.assertRaises(SystemExit):              # another account's summary is never drawn
                    wrapped.fast_card([])
            finally:
                os.environ["HOME"] = home
        finally:
            wrapped.harness = real

if __name__ == "__main__":
    unittest.main()
