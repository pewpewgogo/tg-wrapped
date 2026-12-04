#!/usr/bin/env python3
"""tg-wrapped: a year of your Telegram on one card.

Reads a Telegram Desktop export (result.json, the folder that holds it, or a zip
of either) or a JSONL dump of messages, and writes

  wrapped.html   the card, 720x1280, self-contained
  wrapped.json   every stat, for captions and fun facts
  wrapped.png    with --png, when a headless Chromium is around

Everything runs on your machine. Python 3.8+, standard library only
(`pip install ijson` is optional and keeps memory flat on very large exports).

  python3 wrapped.py ~/Downloads/Telegram\\ Desktop/DataExport_2026-12-04 --png
"""
from __future__ import annotations

import argparse
import base64
import calendar
import collections
import datetime as dt
import html
import json
import math
import mimetypes
import os
import re
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

__version__ = "0.1.0"
CREDIT = "github.com/pewpewgogo/tg-wrapped"

W, H = 720, 1280                       # card size in CSS px (9:16, fits a Story)
LIVE_GAP = 15 * 60                     # you wrote less than this ago: a live chat, not a reply to time
REPLY_WINDOW = 12 * 3600               # an answer later than this is a new conversation
FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

# --------------------------------------------------------------------------- reading

CHAT_KIND = {
    "saved_messages": "saved", "personal_chat": "person", "bot_chat": "bot", "replies": "group",
    "private_group": "group", "private_supergroup": "group", "public_supergroup": "group",
    "private_channel": "channel", "public_channel": "channel",
}
KINDS = ("person", "group", "bot", "channel", "saved")


def _text(t):
    if isinstance(t, str):
        return t
    if isinstance(t, list):
        return "".join(p if isinstance(p, str) else str(p.get("text", "")) for p in t)
    return ""


def _when(value):
    return dt.datetime.fromisoformat(str(value).replace("Z", "")[:19])


def _export_message(raw, chat, me):
    """One message of a Telegram Desktop export -> the dict Year.add() expects."""
    when = _when(raw["date"])
    ts = raw.get("date_unixtime")
    m = {"dt": when, "ts": int(ts) if ts else int(when.timestamp()),
         "cid": chat["cid"], "chat": chat["name"], "kind": chat["kind"]}
    if raw.get("type") != "message":
        if raw.get("action") == "phone_call":
            m["call"] = int(raw.get("duration_seconds") or 0)
            return m
        return None
    sender = raw.get("from_id")
    m["me"] = chat["kind"] == "saved" or sender in me or raw.get("from") in me
    media = raw.get("media_type")
    if not media:
        for key, name in (("photo", "photo"), ("poll", "poll"), ("location_information", "location"),
                          ("contact_information", "contact"), ("file", "file")):
            if key in raw:
                media = name
                break
    m.update(
        text=_text(raw.get("text")), media=media, dur=int(raw.get("duration_seconds") or 0),
        sticker=raw.get("sticker_emoji"), fwd="forwarded_from" in raw, edited="edited" in raw,
        reply="reply_to_message_id" in raw,
        links=sum(1 for e in raw.get("text_entities") or []
                  if isinstance(e, dict) and e.get("type") in ("link", "text_link")),
        reactions=[(r.get("emoji"), int(r.get("count") or 0),
                    any(x.get("from_id") in me for x in r.get("recent") or []))
                   for r in raw.get("reactions") or []],
    )
    return m


def _row_message(row):
    """One line of the JSONL format (see SKILL.md) -> the dict Year.add() expects."""
    when = _when(row["date"])
    chat = str(row.get("chat") or "Unknown")
    kind = row.get("chat_type") or "person"
    kind = kind if kind in KINDS else CHAT_KIND.get(kind, "group")
    m = {"dt": when, "ts": int(row.get("ts") or when.timestamp()),
         "cid": row.get("chat_id") or chat, "chat": chat, "kind": kind}
    if row.get("call_duration") is not None:
        m["call"] = int(row["call_duration"])
        return m
    if row.get("count") is not None:                     # a day's tally instead of the messages themselves
        m.update(me=bool(row.get("from_me", True)), n=max(0, int(row["count"])), reactions=[])
        return m
    rx = row.get("reactions") or []
    if isinstance(rx, (int, float)):
        rx = [(None, int(rx), False)]
    elif isinstance(rx, dict):
        rx = [(k, int(v), False) for k, v in rx.items()]
    else:
        rx = [(r.get("emoji"), int(r.get("count") or 0), bool(r.get("mine"))) if isinstance(r, dict)
              else (r[0], int(r[1]), False) for r in rx]
    m.update(
        me=bool(row.get("from_me", True)) or kind == "saved", text=str(row.get("text") or ""),
        media=row.get("media"), dur=int(row.get("duration") or 0), sticker=row.get("sticker_emoji"),
        fwd=bool(row.get("forwarded")), edited=bool(row.get("edited")), reply=bool(row.get("reply")),
        links=int(row.get("links") or 0), reactions=rx,
    )
    return m


def _export_chats(path):
    """(profile, chats) for a Telegram Desktop export; chats() can be called again for a second pass.

    Streams with ijson when it is installed, so a multi-gigabyte export does not have to fit in memory.
    """
    not_export = SystemExit("This JSON is not a Telegram export: no \"chats\" or \"messages\" inside.")
    try:
        import ijson
    except ImportError:
        ijson = None
    if ijson:
        root, head = None, {}
        with open(path, "rb") as f:
            for prefix, event, value in ijson.parse(f):
                if prefix == "" and event == "map_key" and value in ("chats", "messages"):
                    root = value
                    break
                if prefix in ("name", "type", "id") and event in ("string", "number", "integer", "null"):
                    head[prefix] = value
        if root is None:
            raise not_export

        def one(prefix, default):
            if root != "chats":
                return default
            with open(path, "rb") as f:
                return next(ijson.items(f, prefix), default)

        def chats():
            if root == "chats":
                for section in ("chats.list.item", "left_chats.list.item"):   # left chats hold your messages too
                    with open(path, "rb") as f:
                        yield from ijson.items(f, section)
            else:
                with open(path, "rb") as f:
                    yield dict(head, messages=ijson.items(f, "messages.item"))

        return {"info": one("personal_information", {}), "pictures": one("profile_pictures", [])}, chats

    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not ("chats" in data or "messages" in data):
        raise not_export
    profile = {"info": data.get("personal_information") or {}, "pictures": data.get("profile_pictures") or []}
    if "chats" in data:
        listing = ((data.get("chats") or {}).get("list") or []) + ((data.get("left_chats") or {}).get("list") or [])
    else:
        listing = [data]
    return profile, lambda: iter(listing)


def _guess_me(chats):
    """Without account info in the export: you are the one sender who shows up in every chat."""
    in_chats, total = collections.Counter(), 0
    for chat in chats():
        ids = collections.Counter(raw["from_id"] for raw in chat.get("messages") or [] if raw.get("from_id"))
        if not ids:
            continue
        if CHAT_KIND.get(chat.get("type")) == "saved":
            return ids.most_common(1)[0][0]
        in_chats.update(set(ids))
        total += 1
    ranked = in_chats.most_common(2)
    if total >= 2 and ranked and ranked[0][1] >= 2 and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
        return ranked[0][0]
    return None


def _unzip(path):
    """A zipped export: unpack result.json (and the profile pictures) next to the zip."""
    import zipfile
    target = path.with_suffix("")
    with zipfile.ZipFile(path) as archive:
        names = [n for n in archive.namelist() if not n.endswith("/") and "__MACOSX/" not in n]
        main = next((n for n in names if n.rsplit("/", 1)[-1] == "result.json"), None) \
            or next((n for n in names if n.lower().endswith((".jsonl", ".ndjson", ".json"))), None)
        if not main:
            raise SystemExit(f"No result.json inside {path.name}.")
        folder = main.rsplit("/", 1)[0] + "/" if "/" in main else ""
        for name in names:
            if name == main or name.startswith(folder + "profile_pictures/"):
                archive.extract(name, target)          # extract() drops absolute paths and ".." parts
    return target / main


def read(path, me_hint=None):
    """Normalised messages from an export file/folder/zip or a JSONL dump.

    Returns (profile, generator); profile carries name / username / avatar when the export has them.
    """
    path = Path(path).expanduser()
    if path.is_file() and path.suffix.lower() == ".zip":
        path = _unzip(path)
    if path.is_dir():
        found = path / "result.json"
        if not found.exists():
            raise SystemExit(f"No result.json in {path}. Export from Telegram Desktop in JSON format.")
        path = found
    if not path.exists():
        raise SystemExit(f"File not found: {path}")
    profile = {"name": None, "username": None, "avatar": None}

    with open(path, "rb") as f:
        start = f.read(65536).lstrip()
    is_rows = path.suffix.lower() in (".jsonl", ".ndjson") or start[:1] == b"["
    if not is_rows and start[:1] == b"{":
        first_line = start.split(b"\n", 1)[0].strip()
        is_rows = first_line.endswith(b"}") and b'"date"' in first_line and b'"messages"' not in first_line

    if is_rows:
        def rows():
            with open(path, encoding="utf-8") as f:
                if start[:1] == b"[":
                    yield from json.load(f)
                else:
                    for line in f:
                        if line.strip():
                            yield json.loads(line)
        return profile, (_row_message(row) for row in rows())

    exported, chats = _export_chats(path)
    info = exported["info"] or {}
    me = set()
    if info.get("user_id"):
        me.add(f"user{info['user_id']}")
    if me_hint:
        me.update({str(me_hint), f"user{me_hint}"})
    if not me:
        guess = _guess_me(chats)
        if guess:
            me.add(guess)
    profile["name"] = info.get("first_name") or None
    profile["username"] = info.get("username") or None
    pics = [p for p in exported["pictures"] if isinstance(p, dict) and p.get("photo")]
    for pic in sorted(pics, key=lambda p: str(p.get("date", "")), reverse=True):
        candidate = path.parent / str(pic["photo"])
        if candidate.is_file():
            profile["avatar"] = str(candidate)
            break

    def gen():
        for chat in chats():
            kind = CHAT_KIND.get(chat.get("type"), "group")
            name = chat.get("name") or ("Saved Messages" if kind == "saved" else "Deleted account")
            c = {"cid": chat.get("id") or name, "name": str(name), "kind": kind}
            if not me and kind != "saved":
                senders = collections.Counter(raw["from"] for raw in chat.get("messages") or [] if raw.get("from"))
                listing = ", ".join(f"{n} ({k})" for n, k in senders.most_common(6))
                raise SystemExit("Can't tell which messages are yours in this export. "
                                 f"Pass --me \"Your Name\". Senders here: {listing}")
            for raw in chat.get("messages") or []:
                m = _export_message(raw, c, me)
                if m:
                    yield m
    return profile, gen()


# --------------------------------------------------------------------------- counting

EMOJI = re.compile(
    "[\U0001F1E6-\U0001F1FF]{2}"                                   # flags
    "|[\u203C\u2049\u231A-\u23FF\u2600-\u27BF\u2934\u2935\u2B05-\u2B07\u2B1B\u2B1C\u2B50\u2B55"
    "\U0001F000-\U0001FAFF]"
    "\uFE0F?[\U0001F3FB-\U0001F3FF]?"                              # emoji style, skin tone
    "(?:\u200D[\u2640\u2642\u2695\u2696\u2708\u2764\U0001F000-\U0001FAFF]"   # joined sequences
    "\uFE0F?[\U0001F3FB-\U0001F3FF]?)*"
)
WORD = re.compile(r"[^\W\d_]{3,}", re.U)
CYR = re.compile("[\u0400-\u04FF]")
LAT = re.compile("[A-Za-z]")
STOP = set("""
the and for that this with you are was have not but just what can all get its it's i'm don't will
from they your about out like one how there yes yeah okay has had been were would could should
это что как так все уже там тут меня мне если только надо есть было когда где его она они нас вам
тебе тебя ещё еще или для чтобы может кто вот сейчас тоже очень вообще просто будет через потом
""".split())


def _top(counter, n):
    return [[key, value] for key, value in counter.most_common(n)]


class Year:
    """Everything counted for one calendar year. Feed it messages in chat order."""

    def __init__(self, year):
        self.year = year
        self.sent = self.received = self.typed = self.texts = self.detailed = 0
        self.by_day = collections.Counter()
        self.by_hour, self.by_wd, self.by_month = [0] * 24, [0] * 7, [0] * 12
        self.chats = {}                                  # cid -> [name, kind, sent, received]
        self.media = collections.Counter()
        self.voice_sec = self.circle_sec = 0
        self.stickers, self.emoji, self.words = (collections.Counter() for _ in range(3))
        self.n_words = self.n_chars = self.longest = self.links = self.cyr = self.lat = 0
        self.fwd = self.edited = self.replies = 0
        self.rx_got, self.rx_gave = collections.Counter(), collections.Counter()
        self.rx_got_n = self.rx_gave_n = 0
        self.calls = self.call_sec = 0
        self.reply_secs, self._waiting, self._last_mine = [], {}, {}

    def add(self, m):
        chat = self.chats.setdefault(m["cid"], [m["chat"], m["kind"], 0, 0])
        if "call" in m:
            if m["call"] > 0:
                self.calls += 1
                self.call_sec += m["call"]
            return
        if "n" in m:                                     # tallies carry no hour, text or media
            if m["me"]:
                self.sent += m["n"]
                chat[2] += m["n"]
                day = m["dt"].date()
                self.by_day[day] += m["n"]
                self.by_wd[day.weekday()] += m["n"]
                self.by_month[day.month - 1] += m["n"]
            else:
                self.received += m["n"]
                chat[3] += m["n"]
            return
        if not m["me"]:
            self.received += 1
            chat[3] += 1
            for emo, _n, mine in m["reactions"]:
                if mine:
                    self.rx_gave_n += 1
                    if emo:
                        self.rx_gave[emo] += 1
            # Reply time: from the first message that lands after a quiet spell to your first answer.
            cid = m["cid"]
            if m["kind"] == "person" and cid not in self._waiting \
                    and m["ts"] - self._last_mine.get(cid, 0) > LIVE_GAP:
                self._waiting[cid] = m["ts"]
            return

        self.sent += 1
        self.detailed += 1
        chat[2] += 1
        when = m["dt"]
        self.by_day[when.date()] += 1
        self.by_hour[when.hour] += 1
        self.by_wd[when.weekday()] += 1
        self.by_month[when.month - 1] += 1
        asked = self._waiting.pop(m["cid"], None)
        if asked is not None and 0 <= m["ts"] - asked <= REPLY_WINDOW:
            self.reply_secs.append(m["ts"] - asked)
        if m["kind"] == "person":
            self._last_mine[m["cid"]] = m["ts"]
        for emo, n, mine in m["reactions"]:
            got = n - (1 if mine else 0)
            if got > 0:
                self.rx_got_n += got
                if emo:
                    self.rx_got[emo] += got
        if m["fwd"]:                                     # forwards are not your words or your voice
            self.fwd += 1
            return

        self.typed += 1
        self.edited += m["edited"]
        self.replies += m["reply"]
        media = m["media"]
        if media:
            self.media[media] += 1
            if media == "voice_message":
                self.voice_sec += m["dur"]
            elif media == "video_message":
                self.circle_sec += m["dur"]
            elif media == "sticker" and m["sticker"]:
                self.stickers[m["sticker"]] += 1
        text = m["text"]
        if text:
            self.texts += 1
            words = text.split()
            self.n_chars += len(text)
            self.n_words += len(words)
            self.longest = max(self.longest, len(words))
            self.links += m["links"]
            for e in EMOJI.findall(text):
                self.emoji[e.replace("\uFE0F", "")] += 1
            self.cyr += len(CYR.findall(text))
            self.lat += len(LAT.findall(text))
            for w in WORD.findall(text.lower()):
                if w not in STOP:
                    self.words[w] += 1

    def result(self, first_seen=None, has_older=False):
        if not self.sent:
            return None
        days = sorted(d for d, n in self.by_day.items() if n)
        first, last = days[0], days[-1]
        timed = sum(self.by_hour)
        year_days = 366 if calendar.isleap(self.year) else 365
        span = (last - dt.date(self.year, 1, 1)).days + 1
        streak = run = 1
        for a, b in zip(days, days[1:]):
            run = run + 1 if (b - a).days == 1 else 1
            streak = max(streak, run)
        weeks = [0] * 52
        for day, n in self.by_day.items():
            weeks[min(51, (day.timetuple().tm_yday - 1) * 52 // year_days)] += n
        busiest = max(self.by_day, key=self.by_day.get)
        mine = sorted((c for c in self.chats.values() if c[2]), key=lambda c: -c[2])
        by_kind = {k: sum(c[2] for c in mine if c[1] == k) for k in KINDS}
        letters = self.cyr + self.lat
        new_chats = None
        if first_seen and has_older:
            new_chats = sum(1 for cid, c in self.chats.items()
                            if c[2] and first_seen.get(cid) and first_seen[cid].year == self.year)
        s = {
            "year": self.year, "range": [first.isoformat(), last.isoformat()],
            "messages": self.sent, "received": self.received,
            "per_day": round(self.sent / span, 1),
            "chats": len(mine),
            "chats_by_kind": {k: sum(1 for c in mine if c[1] == k) for k in KINDS},
            "messages_by_kind": by_kind,
            "active_days": len(days), "span_days": span, "streak": streak,
            "best_month": self.by_month.index(max(self.by_month)) + 1,
            "best_weekday": self.by_wd.index(max(self.by_wd)),
            "busiest_day": [busiest.isoformat(), self.by_day[busiest]],
            "peak_hour": self.by_hour.index(max(self.by_hour)) if timed else None,
            "hours": self.by_hour, "weeks": weeks,
            "played": round(min(1.0, last.timetuple().tm_yday / year_days), 4),
            "night_share": round(sum(self.by_hour[0:5]) / timed, 4) if timed else 0,
            "detail_coverage": round(self.detailed / self.sent, 4),
            "top_chats": [{"name": c[0], "kind": c[1], "sent": c[2], "share": round(c[2] / self.sent, 4)}
                          for c in mine[:4]],
            "voice": {"count": self.media["voice_message"], "seconds": self.voice_sec},
            "circles": {"count": self.media["video_message"], "seconds": self.circle_sec},
            "stickers": {"count": self.media["sticker"], "top": _top(self.stickers, 3)},
            "gifs": self.media["animation"], "photos": self.media["photo"],
            "videos": self.media["video_file"], "files": self.media["file"], "polls": self.media["poll"],
            "emoji": _top(self.emoji, 5),
            "words": self.n_words, "chars": self.n_chars,
            "avg_words": round(self.n_words / self.texts, 1) if self.texts else 0,
            "longest_message_words": self.longest, "links": self.links,
            "top_words": _top(self.words, 10),
            "script": {"cyrillic": round(self.cyr / letters, 3), "latin": round(self.lat / letters, 3)}
            if letters else None,
            "forwards": self.fwd, "edited": self.edited,
            "edit_share": round(self.edited / self.typed, 4) if self.typed else 0,
            "replies": self.replies,
            "reactions": {"received": self.rx_got_n, "received_top": _top(self.rx_got, 3),
                          "given": self.rx_gave_n, "given_top": _top(self.rx_gave, 3)},
            "calls": {"count": self.calls, "seconds": self.call_sec},
            "reply_median_sec": int(statistics.median(self.reply_secs)) if len(self.reply_secs) >= 30 else None,
            "reply_samples": len(self.reply_secs),
            "new_chats": new_chats,
        }
        s["persona"] = persona(s)
        return s


def persona(s):
    """The one thing your year says about how you use Telegram. Returns {key, score}."""
    n = s["messages"]
    by = s["messages_by_kind"]
    rm = s["reply_median_sec"]
    scores = {
        "voice": s["voice"]["count"] / n / 0.08,
        "circle": s["circles"]["count"] / n / 0.03,
        "sticker": s["stickers"]["count"] / n / 0.12,
        "gif": s["gifs"] / n / 0.06,
        "night": s["night_share"] / 0.18,
        "fwd": s["forwards"] / n / 0.15,
        "saved": by["saved"] / n / 0.12,
        "bot": by["bot"] / n / 0.25,
        "essay": s["avg_words"] / 22,
        "fast": min(2.0, 90 / rm) if rm else 0,
        "magnet": s["reactions"]["received"] / n / 0.5,
        "group": by["group"] / n / 0.65,
        "dm": by["person"] / n / 0.8,
    }
    key = max(scores, key=scores.get)
    if scores[key] < 1 or n < 200:
        pd = s["per_day"]
        key = "tier5" if pd >= 100 else "tier4" if pd >= 30 else "tier3" if pd >= 8 else "tier2" if pd >= 2 else "tier1"
    return {"key": key, "scores": {k: round(v, 2) for k, v in scores.items()}}


def count(messages, year=None):
    """Run every message through per-year counters; return (stats for the chosen year, years seen)."""
    years, first_seen = {}, {}
    oldest = None
    for m in messages:
        y = m["dt"].year
        seen = first_seen.get(m["cid"])
        if seen is None or m["dt"] < seen:
            first_seen[m["cid"]] = m["dt"]
        if oldest is None or y < oldest:
            oldest = y
        if year and y != year:
            continue
        if y not in years:
            years[y] = Year(y)
        years[y].add(m)
    with_data = sorted(y for y, acc in years.items() if acc.sent)
    if not with_data:
        raise SystemExit(f"No messages from you{f' in {year}' if year else ''} in this data.")
    if not year:
        year = with_data[-1]
        acc = years[year]
        # In January the year people want is the one that just ended.
        if len(with_data) > 1 and max(acc.by_day).month == 1 and years[with_data[-2]].sent > acc.sent:
            year = with_data[-2]
    return years[year].result(first_seen, has_older=oldest is not None and oldest < year), with_data


# --------------------------------------------------------------------------- wording

PLURAL = {
    "en": {"day": ("day", "days"), "chat_in": ("chat", "chats"), "voice": ("voice note", "voice notes"),
           "sticker": ("sticker", "stickers"), "message": ("message", "messages"), "call": ("call", "calls"),
           "circle": ("video circle", "video circles"), "forward": ("forward", "forwards"),
           "newchat": ("new chat", "new chats"), "gif": ("GIF", "GIFs"), "note": ("note", "notes"),
           "reaction": ("reaction", "reactions"), "word": ("word", "words")},
    "ru": {"day": ("день", "дня", "дней"), "chat_in": ("чате", "чатах", "чатах"),
           "voice": ("голосовое", "голосовых", "голосовых"), "sticker": ("стикер", "стикера", "стикеров"),
           "message": ("сообщение", "сообщения", "сообщений"), "call": ("звонок", "звонка", "звонков"),
           "circle": ("кружок", "кружка", "кружков"), "forward": ("пересылка", "пересылки", "пересылок"),
           "newchat": ("новый чат", "новых чата", "новых чатов"), "gif": ("гифка", "гифки", "гифок"),
           "note": ("заметка", "заметки", "заметок"), "reaction": ("реакция", "реакции", "реакций"),
           "word": ("слово", "слова", "слов")},
}

TEXT = {
    "en": {
        "title": "My {year}", "online": "online {n} {day}", "pinned": "Pinned message",
        "sent": "Messages sent", "sent_sub": "across {chats} {chat_in}, about {avg} a day",
        "sent_sub_low": "across {chats} {chat_in}",
        "voice": "<b>{n} {voice}</b>, {dur} of talking", "voice0": "No voice notes. Strictly a typist.",
        "stickers": "{n} {sticker}", "emoji_cap": "top emoji, {n}×", "peak": "peak hour {h}:00",
        "poll": "Where you talked most", "poll_sub": "Top chats by messages you sent",
        "streak": "{n} {day} in a row", "reply": "replies in {t}",
        "busiest": "busiest day: {date}, {n} {message}", "calls": "{n} {call}, {dur}",
        "circles": "{n} {circle}", "forwards": "{n} {forward}", "edited": "{p}% of messages edited",
        "new": "{n} {newchat}", "gifs": "{n} {gif}",
        "kinds": {"person": "A friend", "group": "A group chat", "bot": "A bot", "channel": "A channel",
                  "saved": "Saved Messages"},
        "months": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), "initials": "JFMAMJJASOND",
        "h": "h", "min": "min", "s": "s",
        "persona": {
            "voice": ("Voice Note Podcaster", "🎙️", "{dur} on air"),
            "circle": ("Circle Director", "🎬", "{n} {circle}"),
            "sticker": ("Sticker Dealer", "😼", "{n} {sticker} dealt"),
            "gif": ("GIF Librarian", "🎞️", "{n} {gif}"),
            "night": ("Night Shift", "🌙", "{p}% sent after midnight"),
            "fwd": ("Forward Machine", "📨", "{n} {forward}"),
            "saved": ("Note-to-Self Hoarder", "🔖", "{n} {note} in Saved Messages"),
            "bot": ("Bot Whisperer", "🤖", "{p}% of messages go to bots"),
            "essay": ("Essayist", "✍️", "{n} {word} per message"),
            "fast": ("Speed Replier", "⚡", "replies in {t}"),
            "magnet": ("Reaction Magnet", "💘", "{n} {reaction} received"),
            "group": ("Group Chat Glue", "🧲", "{p}% of messages in groups"),
            "dm": ("DM Diplomat", "🤝", "{p}% of messages in private chats"),
            "tier5": ("Always Online", "🟢", "{n} {message} a day"),
            "tier4": ("Last Seen Just Now", "👀", "{n} {message} a day"),
            "tier3": ("Last Seen Recently", "🕶️", "{n} {message} a day"),
            "tier2": ("Last Seen Within a Week", "🌿", "{n} {message} a day"),
            "tier1": ("Last Seen a Long Time Ago", "🫥", "{n} {message} all year"),
        },
    },
    "ru": {
        "title": "Мой {year}", "online": "в сети {n} {day}", "pinned": "Закреплённое сообщение",
        "sent": "Отправлено сообщений", "sent_sub": "в {chats} {chat_in}, около {avg} в день",
        "sent_sub_low": "в {chats} {chat_in}",
        "voice": "<b>{n} {voice}</b>, {dur} в эфире", "voice0": "Ни одного голосового. Только текст.",
        "stickers": "{n} {sticker}", "emoji_cap": "топ-эмодзи, {n}×", "peak": "пик в {h}:00",
        "poll": "Где вы общались больше всего", "poll_sub": "Топ чатов по вашим сообщениям",
        "streak": "{n} {day} подряд", "reply": "ответ за {t}",
        "busiest": "самый активный день: {date}, {n} {message}", "calls": "{n} {call}, {dur}",
        "circles": "{n} {circle}", "forwards": "{n} {forward}", "edited": "{p}% сообщений с правками",
        "new": "{n} {newchat}", "gifs": "{n} {gif}",
        "kinds": {"person": "Друг", "group": "Групповой чат", "bot": "Бот", "channel": "Канал",
                  "saved": "Избранное"},
        "months": "янв фев мар апр мая июн июл авг сен окт ноя дек".split(), "initials": "ЯФМАМИИАСОНД",
        "h": "ч", "min": "мин", "s": "с", "sep": "\u202f",
        "persona": {
            "voice": ("Подкастер голосовых", "🎙️", "{dur} в эфире"),
            "circle": ("Режиссёр кружков", "🎬", "{n} {circle}"),
            "sticker": ("Стикерный дилер", "😼", "{n} {sticker}"),
            "gif": ("Гиф-библиотекарь", "🎞️", "{n} {gif}"),
            "night": ("Ночная смена", "🌙", "{p}% сообщений после полуночи"),
            "fwd": ("Машина пересылок", "📨", "{n} {forward}"),
            "saved": ("Хранитель Избранного", "🔖", "{n} {note} в Избранном"),
            "bot": ("Заклинатель ботов", "🤖", "{p}% сообщений уходит ботам"),
            "essay": ("Эссеист", "✍️", "{n} {word} на сообщение"),
            "fast": ("Молниеносный ответ", "⚡", "ответ за {t}"),
            "magnet": ("Магнит для реакций", "💘", "{n} {reaction} получено"),
            "group": ("Душа групповых чатов", "🧲", "{p}% сообщений в группах"),
            "dm": ("Мастер личных чатов", "🤝", "{p}% сообщений в личных чатах"),
            "tier5": ("Всегда в сети", "🟢", "{n} {message} в день"),
            "tier4": ("Был(а) только что", "👀", "{n} {message} в день"),
            "tier3": ("Был(а) недавно", "🕶️", "{n} {message} в день"),
            "tier2": ("Был(а) на этой неделе", "🌿", "{n} {message} в день"),
            "tier1": ("Был(а) давно", "🫥", "{n} {message} за год"),
        },
    },
}


class Words:
    def __init__(self, lang):
        self.lang = lang if lang in TEXT else "en"
        self.t = TEXT[self.lang]
        self.sep = self.t.get("sep", ",")

    def num(self, n):
        return fmt(n, self.sep)

    def plural(self, key, n):
        forms = PLURAL[self.lang][key]
        n = abs(int(n))
        if self.lang == "ru":
            if n % 10 == 1 and n % 100 != 11:
                return forms[0]
            if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
                return forms[1]
            return forms[2]
        return forms[0] if n == 1 else forms[1]

    def __call__(self, key, n=None, **kw):
        template = self.t[key]
        if n is not None:
            kw["n"] = self.num(n)
            for word in PLURAL[self.lang]:
                if "{" + word + "}" in template:
                    kw[word] = self.plural(word, n)
        return template.format(**kw)

    def span(self, seconds, short=False):
        """4 h 12 min / 42 min / 38 s"""
        seconds = int(seconds)
        h, m = seconds // 3600, seconds % 3600 // 60
        if h:
            return f"{h} {self.t['h']}" + ("" if short or not m else f" {m} {self.t['min']}")
        if m:
            return f"{m} {self.t['min']}"
        return f"{seconds} {self.t['s']}"

    def day(self, iso):
        d = dt.date.fromisoformat(iso)
        return f"{d.day} {self.t['months'][d.month - 1]}"

    def persona(self, s):
        key = s["persona"]["key"]
        name, emoji, why = self.t["persona"][key]
        n = s["messages"]
        by = s["messages_by_kind"]
        value = {
            "voice": dict(dur=self.span(s["voice"]["seconds"])), "circle": dict(n=s["circles"]["count"]),
            "sticker": dict(n=s["stickers"]["count"]), "gif": dict(n=s["gifs"]),
            "night": dict(p=round(100 * s["night_share"])), "fwd": dict(n=s["forwards"]),
            "saved": dict(n=by["saved"]), "bot": dict(p=round(100 * by["bot"] / n)),
            "essay": dict(n=round(s["avg_words"])),
            "fast": dict(t=self.span(s["reply_median_sec"] or 0)),
            "magnet": dict(n=s["reactions"]["received"]), "group": dict(p=round(100 * by["group"] / n)),
            "dm": dict(p=round(100 * by["person"] / n)),
            "tier1": dict(n=n),
        }.get(key, dict(n=round(s["per_day"])))
        count_n = value.pop("n", None)
        template = why
        if count_n is not None:
            value["n"] = self.num(count_n)
            for word in PLURAL[self.lang]:
                if "{" + word + "}" in template:
                    value[word] = self.plural(word, count_n)
        return name, emoji, template.format(**value)


def fmt(n, sep=","):
    return f"{int(n):,}".replace(",", sep)


def compact(n):
    for limit, unit in ((1_000_000, "M"), (1_000, "K")):
        if n >= limit:
            v = n / limit
            return (f"{v:.1f}".rstrip("0").rstrip(".") if v < 100 else f"{v:.0f}") + unit
    return str(int(n))


def clock(seconds):
    """4:12:07 / 12:07, the way a voice message shows its length."""
    h, m, s = seconds // 3600, seconds % 3600 // 60, seconds % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# --------------------------------------------------------------------------- drawing

COLORS = ["#3E96F0", "#F0625D", "#8E79F2", "#F5A33B", "#35B67A"]

ICON = {
    "ticks": '<svg viewBox="0 0 22 14" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M1.5 7.5l4 4L14 2.5"/><path d="M10 11.5l1 1L20.5 2.5"/></svg>',
    "pin": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 3.5l6 6-2.2.6-3.5 3.5.4 4.2-1.6 1.6-9-9 1.6-1.6 4.2.4 3.5-3.5z"/><path d="M8.3 15.7L3.5 20.5"/></svg>',
    "clip": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11.5l-8.2 8.2a5 5 0 0 1-7.1-7.1l8.6-8.6a3.4 3.4 0 0 1 4.8 4.8l-8.5 8.5a1.8 1.8 0 0 1-2.5-2.5l7.6-7.6"/></svg>',
    "mic": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3"/></svg>',
    "play": '<svg viewBox="0 0 24 24"><path d="M8 5.2v13.6a1 1 0 0 0 1.5.9l11-6.8a1 1 0 0 0 0-1.8l-11-6.8A1 1 0 0 0 8 5.2z"/></svg>',
    "tail": '<svg class="tail" viewBox="0 0 18 20"><path d="M8 0c0 9 3 16.5 10 20H0V9z"/></svg>',
}

_DOODLES = [  # 24x24 line drawings, scattered behind the chat
    "M4 5h16a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-9l-5 4v-4H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z",
    "M12 20s-7-4.5-7-10a4 4 0 0 1 7-2.5A4 4 0 0 1 19 10c0 5.5-7 10-7 10z",
    "M12 3l2 7 7 2-7 2-2 7-2-7-7-2 7-2z",
    "M2 13l4 4 8-9M10 15l2 2 8-9",
    "M12 3a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3zM6 11a6 6 0 0 0 12 0M12 17v4",
    "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM10 8.5v7l6-3.5z",
    "M13 2L5 14h6l-1 8 8-12h-6z",
    "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM8.5 14a4 4 0 0 0 7 0M9 9.5v.5M15 9.5v.5",
    "M9 18V5l10-2v13M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM19 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
    "M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5z",
    "M9 3L7 21M17 3l-2 18M4 8h17M3 16h17",
    "M6 16v-5a6 6 0 0 1 12 0v5l2 2H4zM10 20.5a2 2 0 0 0 4 0",
]


def _doodle(stroke):
    spots = [(26, 22, -14, 1.0), (112, 40, 18, 0.85), (196, 16, -8, 1.1), (274, 52, 24, 0.9),
             (60, 96, 12, 0.9), (150, 112, -20, 1.05), (238, 104, 8, 0.85), (300, 150, -12, 1.0),
             (20, 170, 20, 1.05), (98, 184, -6, 0.9), (186, 190, 16, 1.0), (262, 200, -22, 0.9)]
    parts = [f'<path transform="translate({x} {y}) rotate({r} 12 12) scale({k})" d="{d}"/>'
             for (x, y, r, k), d in zip(spots, _DOODLES)]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="340" height="240" viewBox="0 0 340 240" fill="none" '
           f'stroke="{stroke}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">'
           + "".join(parts) + "</svg>")
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def _fonts():
    faces = []
    ranges = {
        "latin": "U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,"
                 "U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD",
        "cyrillic": "U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116",
    }
    for family, weights in (("Unbounded", "200 900"), ("Onest", "100 900")):
        for subset, urange in ranges.items():
            f = FONT_DIR / f"{family}-{subset}.woff2"
            if f.is_file():
                data = base64.b64encode(f.read_bytes()).decode()
                faces.append(f"@font-face{{font-family:'{family}';font-weight:{weights};font-display:block;"
                             f"src:url(data:font/woff2;base64,{data}) format('woff2');unicode-range:{urange}}}")
    return "".join(faces)


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html{-webkit-text-size-adjust:100%}
body{background:var(--page);font-family:var(--o);-webkit-font-smoothing:antialiased;text-rendering:geometricPrecision}
@media(min-width:760px){body{padding:28px 0}}
.card{--u:'Unbounded','Onest',system-ui,sans-serif;--o:'Onest',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
 position:relative;width:720px;height:1280px;margin:0 auto;overflow:hidden;display:flex;flex-direction:column;
 color:var(--ink);background:var(--wall);font-family:var(--o)}
.card::before,.card::after{content:"";position:absolute;inset:0}
.card::before{background:var(--blobs)}
.card::after{background-image:var(--doodle);background-size:340px 240px}
.card>*{position:relative;z-index:1}

.day{--page:#E4EADF;--wall:#BFDDAE;
 --blobs:radial-gradient(70% 46% at 8% 16%,#ECE9A4 0,rgba(236,233,164,0) 72%),radial-gradient(62% 42% at 96% 34%,#86C7A6 0,rgba(134,199,166,0) 72%),radial-gradient(70% 46% at 84% 96%,#E6E79B 0,rgba(230,231,155,0) 72%),radial-gradient(60% 40% at 4% 78%,#8DCBAE 0,rgba(141,203,174,0) 72%);
 --ink:#15202B;--muted:#72808D;--accent:#2B8DE6;--bar:#FFFFFF;--line:rgba(21,32,43,.09);
 --out:#E7FFD2;--out-tail:#E7FFD2;--out-ink:#15202B;--out-meta:#3F9A4E;--out-soft:rgba(63,154,78,.15);--play:#4BAE5B;--play-ink:#fff;
 --in:#FFFFFF;--in-meta:#8491A0;--track:rgba(21,32,43,.09);
 --chip:rgba(38,74,52,.46);--field:#EEF1F4;--ring:rgba(21,32,43,.34);--ring-hi:#15202B;--disc:linear-gradient(160deg,#63BEFF,#2B8DE6)}
.night{--page:#080C12;--wall:#0E1621;
 --blobs:radial-gradient(70% 46% at 6% 14%,#253470 0,rgba(37,52,112,0) 72%),radial-gradient(62% 42% at 98% 36%,#3B2777 0,rgba(59,39,119,0) 72%),radial-gradient(70% 46% at 80% 98%,#123F4B 0,rgba(18,63,75,0) 72%),radial-gradient(60% 40% at 2% 80%,#2B2468 0,rgba(43,36,104,0) 72%);
 --ink:#F3F6F9;--muted:#8596A8;--accent:#7DB9FF;--bar:#17212B;--line:rgba(255,255,255,.06);
 --out:linear-gradient(145deg,#9887FA 0%,#6A55DE 100%);--out-tail:#6A55DE;--out-ink:#fff;--out-meta:rgba(255,255,255,.8);--out-soft:rgba(255,255,255,.2);--play:#fff;--play-ink:#6A55DE;
 --in:#1D2A38;--in-meta:#8596A8;--track:rgba(255,255,255,.1);
 --chip:rgba(255,255,255,.14);--field:#243140;--ring:rgba(255,255,255,.36);--ring-hi:#fff;--disc:linear-gradient(160deg,#9887FA,#6A55DE)}

.hd{height:122px;flex:none;background:var(--bar);display:flex;align-items:center;gap:20px;padding:0 26px;border-bottom:1px solid var(--line)}
.av{width:82px;height:82px;border-radius:50%;flex:none;position:relative;background:var(--disc);display:grid;place-items:center;font:800 34px/1 var(--u);color:#fff}
.av img{width:100%;height:100%;border-radius:50%;object-fit:cover;display:block}
.av::after{content:"";position:absolute;right:0;bottom:0;width:17px;height:17px;border-radius:50%;background:#3FCB5B;border:4px solid var(--bar)}
.who{min-width:0}
.who h1{font:800 42px/1 var(--u);letter-spacing:-.025em;white-space:nowrap}
.who p{margin-top:10px;font:500 20px/1.15 var(--o);color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.who p b{color:var(--accent);font-weight:600}

.pin{height:62px;flex:none;background:var(--bar);display:flex;align-items:center;gap:14px;padding:0 26px;border-bottom:1px solid var(--line)}
.pin i{width:3px;height:40px;border-radius:2px;background:var(--accent);flex:none}
.pin div{flex:1;min-width:0}
.pin small{display:block;font:600 15px/1 var(--o);color:var(--accent)}
.pin p{margin-top:6px;font:500 19px/1.1 var(--o);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pin p b{font-weight:700}
.pin svg{width:24px;height:24px;color:var(--muted);flex:none}

.chat{flex:1;min-height:0;display:flex;flex-direction:column;justify-content:space-between;padding:13px 24px 12px}
.chip{align-self:center;display:inline-flex;align-items:center;gap:6px;background:var(--chip);color:#fff;font:600 15px/1 var(--o);padding:7px 13px;border-radius:99px;white-space:nowrap}
.chip em{font-style:normal;font-size:15px}
.b{position:relative;border-radius:24px}
.b.out{align-self:flex-end;background:var(--out);color:var(--out-ink);border-bottom-right-radius:5px}
.b.in{align-self:flex-start;background:var(--in);border-bottom-left-radius:5px}
.tail{position:absolute;bottom:0;width:18px;height:20px}
.out>.tail{right:-10px;fill:var(--out-tail)}
.in>.tail{left:-10px;fill:var(--in);transform:scaleX(-1)}
.meta{display:flex;align-items:center;gap:5px;font:500 15px/1 var(--o);color:var(--out-meta);white-space:nowrap}
.in .meta{color:var(--in-meta)}
.meta svg{width:22px;height:14px}

.hero{width:590px;padding:18px 24px 14px}
.hero .lbl{font:600 21px/1 var(--o);color:var(--out-meta)}
.hero .num{font:900 112px/1 var(--u);letter-spacing:-.04em;margin:7px 0 15px -5px;white-space:nowrap}
.hero .sub{font:500 20px/1.2 var(--o)}
.hero .ft{display:flex;align-items:center;justify-content:space-between;margin-top:13px}
.rx{display:flex;gap:7px}
.rx span{display:flex;align-items:center;gap:6px;background:var(--out-soft);color:var(--out-meta);font:700 16px/1 var(--o);padding:6px 11px 6px 8px;border-radius:99px}
.rx em{font-style:normal;font-size:18px;line-height:1}

.voice{width:526px;padding:15px 18px 12px}
.voice .row{display:flex;align-items:center;gap:14px}
.play{width:58px;height:58px;border-radius:50%;background:var(--play);display:grid;place-items:center;flex:none}
.play svg{width:24px;height:24px;fill:var(--play-ink);margin-left:2px}
.wave{flex:1;height:54px;display:flex;align-items:center;justify-content:space-between}
.wave i{width:5px;border-radius:3px;background:var(--play)}
.wave i.un{opacity:.32}
.mons{display:flex;justify-content:space-between;margin:5px 2px 0 73px;font:600 11px/1 var(--o);color:var(--out-meta);opacity:.85}
.voice .ft{display:flex;justify-content:space-between;align-items:flex-end;gap:12px;margin-top:9px}
.voice .ft p{font:500 19px/1.2 var(--o);min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.voice .ft p b{font-weight:700}
.voice .len{font:600 15px/1 var(--o);color:var(--out-meta);margin-right:8px}

.media{display:flex;align-items:center;justify-content:space-between;padding:0 2px}
.stk{width:190px;display:flex;flex-direction:column;align-items:center;gap:2px}
.stk .e{font-size:130px;line-height:1.16;transform:rotate(-9deg);
 filter:drop-shadow(4px 0 0 #fff) drop-shadow(-4px 0 0 #fff) drop-shadow(0 4px 0 #fff) drop-shadow(0 -4px 0 #fff) drop-shadow(0 8px 10px rgba(0,0,0,.22))}
.mid{display:flex;flex-direction:column;gap:9px;align-items:center}
.circ{width:190px;display:flex;flex-direction:column;align-items:center;gap:4px}
.circ .ring{position:relative;width:186px;height:186px}
.circ svg{position:absolute;inset:0;width:100%;height:100%}
.circ .disc{position:absolute;inset:30px;border-radius:50%;background:var(--disc);display:grid;place-items:center;font-size:62px;line-height:1;overflow:hidden;box-shadow:0 6px 14px rgba(0,0,0,.18)}
.circ .disc img{width:100%;height:100%;object-fit:cover;display:block}

.poll{width:606px;padding:17px 22px 13px}
.poll h3{font:700 21px/1.15 var(--o)}
.poll .q{font:500 15px/1 var(--o);color:var(--in-meta);margin-top:6px}
.opt{display:grid;grid-template-columns:62px 1fr;align-items:center;column-gap:12px;margin-top:12px}
.opt b{font:700 18px/1 var(--u);letter-spacing:-.03em;text-align:right}
.opt span{font:600 19px/1.15 var(--o);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.opt u{grid-column:2;display:block;height:6px;border-radius:3px;background:var(--track);margin-top:7px;overflow:hidden}
.opt u s{display:block;height:100%;border-radius:3px}
.poll .ft{display:flex;justify-content:space-between;margin-top:12px}

.inp{height:84px;flex:none;background:var(--bar);border-top:1px solid var(--line);display:flex;align-items:center;gap:16px;padding:0 22px}
.inp>svg{width:28px;height:28px;color:var(--muted);flex:none}
.inp div{flex:1;min-width:0;height:48px;border-radius:24px;background:var(--field);display:flex;align-items:center;padding:0 20px;font:500 19px/1 var(--o);white-space:nowrap;overflow:hidden}
.inp div::after{content:"";width:2px;height:24px;background:var(--accent);margin-left:3px;flex:none}
.inp .mic{width:48px;height:48px;border-radius:50%;background:var(--accent);display:grid;place-items:center;flex:none}
.inp .mic svg{width:24px;height:24px;color:#fff}
"""


def _hours_ring(hours, peak):
    top = max(hours) or 1
    lines = []
    for h, v in enumerate(hours):
        a = math.radians(h * 15 - 90)
        r1, r2 = 66, 66 + 3 + 13 * v / top
        cls = "var(--ring-hi)" if h == peak else "var(--ring)"
        lines.append(f'<line x1="{85 + r1 * math.cos(a):.1f}" y1="{85 + r1 * math.sin(a):.1f}" '
                     f'x2="{85 + r2 * math.cos(a):.1f}" y2="{85 + r2 * math.sin(a):.1f}" stroke="{cls}"/>')
    return ('<svg viewBox="0 0 170 170" fill="none" stroke-width="6.5" stroke-linecap="round" style="overflow:visible">'
            + "".join(lines) + "</svg>")


def render(s, handle="", avatar=None, theme="day", lang="en", private=False, credit=CREDIT):
    w = Words(lang)
    esc = html.escape
    ticks = ICON["ticks"]
    year = s["year"]
    peak = s["peak_hour"]
    stamp = f"{peak:02d}:00" if peak is not None else "23:59"

    # header + pinned
    initial = (handle.strip("@")[:1] or "T").upper()
    face = f'<img src="{avatar}" alt="">' if avatar else esc(initial)
    online = w("online", s["active_days"])
    status = f"{esc(handle)}, <b>{online}</b>" if handle else f"<b>{online}</b>"
    p_name, p_emoji, p_why = w.persona(s)

    # hero
    number = w.num(s["messages"])
    digits = sum(c.isdigit() for c in number)
    size = min(112, int(540 / (0.71 * digits + 0.27 * (len(number) - digits))))
    got = s["reactions"]["received_top"]
    if got:
        pills = "".join(f"<span><em>{esc(e)}</em>{compact(n)}</span>" for e, n in got)
    else:
        pills = "".join(f"<span><em>{esc(e)}</em>{compact(n)}</span>" for e, n in s["emoji"][:3])
    sub = w("sent_sub" if s["per_day"] >= 1 else "sent_sub_low", chats=w.num(s["chats"]),
            chat_in=w.plural("chat_in", s["chats"]), avg=w.num(round(s["per_day"])))
    d1, d2 = s["range"]
    period = f"{w.day(d1)} – {w.day(d2)} {year}"

    # voice bubble: the waveform is the year, week by week
    top = max(s["weeks"]) or 1
    played = round(s["played"] * 52)
    bars = "".join(f'<i{"" if i < played else " class=un"} style="height:{4 + 50 * (v / top) ** 0.8:.0f}px"></i>'
                   for i, v in enumerate(s["weeks"]))
    months = "".join(f"<span>{c}</span>" for c in w.t["initials"])
    v = s["voice"]
    voice_line = w("voice", v["count"], dur=w.span(v["seconds"])) if v["count"] else w("voice0")

    # sticker
    st = s["stickers"]
    if st["top"]:
        sticker, sticker_cap = st["top"][0][0], w("stickers", st["count"])
    elif s["emoji"]:
        sticker, sticker_cap = s["emoji"][0][0], w("emoji_cap", s["emoji"][0][1])
    else:
        sticker, sticker_cap = "💬", w("stickers", 0)

    # chips: streak, reply speed, then the most notable extra
    chips = [("🔥", w("streak", s["streak"]))]
    if s["reply_median_sec"] is not None:
        chips.append(("⚡", w("reply", t=w.span(s["reply_median_sec"]))))
    extras = [
        (s["calls"]["seconds"] / 3600, ("☎️", w("calls", s["calls"]["count"], dur=w.span(s["calls"]["seconds"], short=True)))),
        (s["circles"]["count"] / 20, ("📹", w("circles", s["circles"]["count"]))),
        (s["forwards"] / 300, ("↪️", w("forwards", s["forwards"]))),
        (s["gifs"] / 200, ("🎞️", w("gifs", s["gifs"]))),
        ((s["new_chats"] or 0) / 15, ("👋", w("new", s["new_chats"] or 0))),
        (s["edit_share"] / 0.08, ("✏️", w("edited", p=round(100 * s["edit_share"])))),
    ]
    extras = [e for score, e in sorted(extras, key=lambda x: -x[0]) if score > 0]
    chips += extras[:3 - len(chips)]
    mid = "".join(f'<span class="chip"><em>{e}</em>{esc(t)}</span>' for e, t in chips)

    # circle: a 24-hour clock of when you write
    if peak is None:
        mood, clock_cap = "💬", w("online", s["active_days"])
    else:
        mood = "🌙" if peak < 5 else "🌅" if peak < 11 else "☀️" if peak < 18 else "🌆"
        clock_cap = w("peak", h=f"{peak:02d}")
    disc = f'<img src="{avatar}" alt="">' if avatar else mood

    # poll: top chats
    opts = []
    for i, c in enumerate(s["top_chats"]):
        name = w.t["kinds"][c["kind"]] if private or c["kind"] == "saved" else c["name"]
        pct = round(100 * c["share"])
        label = f"{pct}%" if pct else "&lt;1%"
        opts.append(f'<div class="opt"><b>{label}</b><span>{esc(name)}</span>'
                    f'<u><s style="width:{max(2, pct)}%;background:{COLORS[i % len(COLORS)]}"></s></u></div>')
    bd, bn = s["busiest_day"]
    busiest = w("busiest", bn, date=w.day(bd))

    return f"""<!DOCTYPE html>
<html lang="{w.lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=720">
<title>{esc(w("title", year=year))} · tg-wrapped</title>
<style>{_fonts()}{CSS}
.day{{--doodle:url({_doodle("rgba(21,32,43,.075)")})}}
.night{{--doodle:url({_doodle("rgba(255,255,255,.05)")})}}
</style></head>
<body class="{theme}">
<main class="card {theme}">
 <header class="hd"><div class="av">{face}</div>
  <div class="who"><h1>{esc(w("title", year=year))}</h1><p>{status}</p></div></header>
 <div class="pin"><i></i><div><small>{w("pinned")}</small><p>{p_emoji} <b>{esc(p_name)}</b>, {esc(p_why)}</p></div>{ICON["pin"]}</div>
 <section class="chat">
  <span class="chip">{period}</span>
  <div class="b out hero"><div class="lbl">{w("sent")}</div>
   <div class="num" style="font-size:{size}px">{number}</div>
   <div class="sub">{sub}</div>
   <div class="ft"><div class="rx">{pills}</div><div class="meta">{stamp}{ticks}</div></div>{ICON["tail"]}</div>
  <div class="b out voice"><div class="row"><div class="play">{ICON["play"]}</div><div class="wave">{bars}</div></div>
   <div class="mons">{months}</div>
   <div class="ft"><p>{voice_line}</p><div class="meta"><span class="len">{clock(v["seconds"])}</span>{stamp}{ticks}</div></div>{ICON["tail"]}</div>
  <div class="media">
   <div class="stk"><div class="e">{esc(sticker)}</div><span class="chip">{esc(sticker_cap)}</span></div>
   <div class="mid">{mid}</div>
   <div class="circ"><div class="ring">{_hours_ring(s["hours"], peak)}<div class="disc">{disc}</div></div>
    <span class="chip">{clock_cap}</span></div>
  </div>
  <div class="b in poll"><h3>{w("poll")}</h3><div class="q">{w("poll_sub")}</div>
   {"".join(opts)}
   <div class="ft"><div class="meta">{esc(busiest)}</div><div class="meta">{stamp}</div></div>{ICON["tail"]}</div>
 </section>
 <footer class="inp">{ICON["clip"]}<div>{esc(credit)}</div><span class="mic">{ICON["mic"]}</span></footer>
</main>
</body></html>
"""


# --------------------------------------------------------------------------- png

def _browsers():
    if os.environ.get("TG_WRAPPED_CHROME"):
        yield os.environ["TG_WRAPPED_CHROME"]
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome",
                 "brave-browser", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            yield found
    for app in ("Google Chrome", "Chromium", "Brave Browser", "Microsoft Edge"):
        path = f"/Applications/{app}.app/Contents/MacOS/{app}"
        if os.path.exists(path):
            yield path


def to_png(html_path, png_path, scale=1.5):
    """Screenshot the card. Tries Playwright, then any Chromium-family browser on the machine."""
    url = Path(html_path).resolve().as_uri()
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=scale)
            page.goto(url)
            page.evaluate("document.fonts.ready")
            page.locator(".card").screenshot(path=str(png_path))
            browser.close()
        return "playwright"
    except Exception:
        pass
    for exe in _browsers():
        try:
            subprocess.run(
                [exe, "--headless", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                 f"--force-device-scale-factor={scale}", f"--window-size={W},{H}",
                 "--virtual-time-budget=4000", f"--screenshot={Path(png_path).resolve()}", url],
                check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if Path(png_path).is_file():
                return os.path.basename(exe)
        except Exception:
            continue
    return None


# --------------------------------------------------------------------------- dictator

def harness(tool, arguments=None, service="telegram", timeout=180):
    """Call one of Dictator's tools from inside its VM.

    This is the endpoint Dictator's own tool bridge posts to, so every call passes the same
    permission rules (Allow, Ask, Never) as a call the agent makes itself.
    """
    import urllib.request
    base = os.environ.get("HARNESS_URL", "http://127.0.0.1:8080/harness/").rstrip("/")
    request = urllib.request.Request(f"{base}/{service}/{tool}", data=json.dumps(arguments or {}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode() or "{}")
    if payload.get("ok") is False:
        raise RuntimeError(str(payload.get("error") or "failed"))
    return payload.get("result")


_PLAIN = {"type", "kind", "media", "media_type", "direction", "status", "role"}


def _shape(value, key=None):
    """The structure of a tool result with every value replaced by its type, so it is safe to share."""
    if isinstance(value, dict):
        return {k: _shape(v, k) for k, v in list(value.items())[:80]}
    if isinstance(value, list):
        dicts = [v for v in value[:30] if isinstance(v, dict)]
        if dicts:                                        # union of keys: messages of different kinds differ
            merged = {}
            for item in dicts:
                for k, v in item.items():
                    merged.setdefault(k, _shape(v, k))
            return [merged, f"{len(value)} items"]
        return [_shape(value[0], key), f"{len(value)} items"] if value else []
    if value is None or isinstance(value, bool):
        return None if value is None else "bool"
    if isinstance(value, (int, float)):
        return type(value).__name__
    text = str(value)
    if key in _PLAIN and len(text) <= 24:
        return text
    if re.match(r"^\d{4}-\d\d-\d\d", text):
        return "date" if len(text) == 10 else "datetime"
    return f"str[{len(text)}]"


def _find(value, keys):
    """First value stored under one of `keys`, searching dicts and lists depth first."""
    if isinstance(value, dict):
        for k in keys:
            if value.get(k) not in (None, ""):
                return value[k]
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            found = _find(item, keys) if isinstance(item, (dict, list)) else None
            if found is not None:
                return found
    return None


def probe():
    """Call each tool a no-export collection needs once, and print the shape of what comes back."""
    out = {}

    def step(label, tool, **arguments):
        try:
            result = harness(tool, arguments)
        except Exception as error:                       # the point is to see what works here
            out[label] = f"error: {str(error)[:200]}"
            return None
        out[label] = _shape(result)
        return result

    today = dt.date.today()
    me = _find(step("my_profile", "my_profile"), ("id", "user_id", "username"))
    chat = _find(step("list_chats", "list_chats", limit=5), ("id", "chat_id"))
    if chat is not None:
        mine = {"from": me} if me is not None else {}
        step("message_counts", "message_counts", chat=chat, since=f"{today.year}-01-01", **mine)
        step("message_counts by day", "message_counts", chat=chat, since=today.replace(day=1).isoformat(),
             by="day", **mine)
        step("message_counts by type", "message_counts", chat=chat, since=f"{today.year}-01-01", by="type", **mine)
        step("read_messages", "read_messages", chat=chat, limit=5)
    step("read_messages me", "read_messages", chat="me", limit=5)
    step("recent_calls", "recent_calls", limit=3)
    step("profile_photo", "profile_photo")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


# --------------------------------------------------------------------------- cli

def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["probe"]:
        return probe()
    if argv[:1] == ["call"]:                             # tg-wrapped call message_counts '{"chat": "me"}'
        print(json.dumps(harness(argv[1], json.loads(argv[2]) if len(argv) > 2 else {}), ensure_ascii=False))
        return 0
    ap = argparse.ArgumentParser(description="A year of your Telegram on one card.")
    ap.add_argument("input", help="Telegram Desktop export (result.json, its folder, or a .zip of it), or a .jsonl dump")
    ap.add_argument("--year", type=int, help="default: the latest year in the data")
    ap.add_argument("--handle", help="shown in the header; default: your username from the export")
    ap.add_argument("--avatar", help="square photo; default: your profile picture from the export")
    ap.add_argument("--theme", choices=("day", "night"), default="day")
    ap.add_argument("--lang", choices=sorted(TEXT), default="en")
    ap.add_argument("--private", action="store_true", help="hide chat names (\"A friend\", \"A group chat\")")
    ap.add_argument("--me", help="your name or user id, for single-chat exports")
    ap.add_argument("--credit", default=CREDIT, help="text in the message field at the bottom")
    ap.add_argument("--out", default="wrapped.html")
    ap.add_argument("--png", nargs="?", const=True, help="also write a PNG (optionally: its path)")
    ap.add_argument("--scale", type=float, default=1.5, help="PNG pixel ratio; 1.5 gives 1080x1920")
    ap.add_argument("--version", action="version", version=__version__)
    a = ap.parse_args(argv)

    profile, messages = read(a.input, a.me)
    s, years = count(messages, a.year)

    handle = a.handle or profile["username"] or ""
    if handle and not handle.startswith("@") and " " not in handle:
        handle = "@" + handle
    avatar = None
    avatar_path = a.avatar or profile["avatar"]
    if avatar_path and os.path.isfile(avatar_path):
        kind = mimetypes.guess_type(avatar_path)[0] or "image/jpeg"
        avatar = f"data:{kind};base64," + base64.b64encode(Path(avatar_path).read_bytes()).decode()

    out = Path(a.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(s, handle, avatar, a.theme, a.lang, a.private, a.credit), encoding="utf-8")
    w = Words(a.lang)
    name, emoji, why = w.persona(s)
    s["persona"].update(name=name, emoji=emoji, reason=why)
    out.with_suffix(".json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")

    report = {"html": str(out), "json": str(out.with_suffix(".json")), "year": s["year"],
              "years_in_data": years, "messages": s["messages"], "persona": name,
              "detail_coverage": s["detail_coverage"]}
    if a.png:
        png = Path(a.png) if isinstance(a.png, str) else out.with_suffix(".png")
        used = to_png(out, png, a.scale)
        report["png"] = str(png) if used else None
        if not used:
            report["png_hint"] = ("No headless browser found. Install one (pip install playwright && "
                                  "playwright install chromium), or open the HTML and screenshot the card.")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
