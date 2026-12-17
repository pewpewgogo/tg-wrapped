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

__version__ = "0.4.0"
CREDIT = "github.com/pewpewgogo/tg-wrapped"

W, H = 720, 1280                       # card size in CSS px (9:16, fits a Story)
QUICK_COVERAGE, QUICK_ROWS = 0.6, 15000  # quick mode reads the biggest chats until this share or this many rows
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
            m["dir"] = "out" if raw.get("actor_id") in me or raw.get("actor") in me else "in"
            m["missed"] = raw.get("discard_reason") in ("missed", "busy") and not m["call"]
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


def _row_extra(row):
    """Rows about the rest of Telegram: channels you follow, your own posts and stories, gifts."""
    def num(key):
        value = row.get(key)
        if isinstance(value, (list, tuple)):               # reactions as [{"emoji": .., "count": ..}]
            return sum(int((r.get("count") if isinstance(r, dict) else r[1]) or 0) for r in value)
        if isinstance(value, dict):
            return sum(int(v or 0) for v in value.values())
        return max(0, int(value or 0))

    m = {"dt": _when(row["date"]) if row.get("date") else None}
    if row.get("channel") is not None:
        posts = num("posts") if row.get("posts") is not None else None
        if row.get("read") is not None:
            read = num("read")
        else:
            read = None if posts is None else max(0, posts - num("unread"))
        m.update(x="channel", name=str(row["channel"]), posts=posts, read=read)
    elif row.get("post") is not None:
        m.update(x="post", chat=str(row["post"]), views=num("views"), reactions=num("reactions"),
                 comments=num("comments"), forwards=num("forwards"))
    elif row.get("story") is not None:
        m.update(x="story", views=num("views"), reactions=num("reactions"))
    elif row.get("stars_tx") is not None:
        m.update(x="stars", kind=str(row["stars_tx"] or "other"), amount=int(row.get("amount") or 0),
                 who=str(row.get("with") or ""))
    elif row.get("pack") is not None:
        m.update(x="pack", name=str(row["pack"]), kind=str(row.get("kind") or "stickers"),
                 **{k: num(k) for k in ("stickers", "usage", "installed", "removed", "total_usage", "total_installed")})
    else:
        side = "sent" if str(row["gift"]).lower() in ("sent", "out", "outgoing", "given") else "received"
        who = row.get("to") if side == "sent" else row.get("from")
        m.update(x="gift", side=side, stars=num("stars"), who=str(who or row.get("with") or ""),
                 collectible=bool(row.get("collectible")))
    return m


def _row_message(row):
    """One line of the JSONL format (see SKILL.md) -> the dict Year.add() expects."""
    if any(row.get(key) is not None for key in ("channel", "post", "story", "gift", "stars_tx", "pack")):
        return _row_extra(row)
    when = _when(row["date"])
    chat = str(row.get("chat") or "Unknown")
    kind = row.get("chat_type") or "person"
    kind = kind if kind in KINDS else CHAT_KIND.get(kind, "group")
    m = {"dt": when, "ts": int(row.get("ts") or when.timestamp()),
         "cid": row.get("chat_id") or chat, "chat": chat, "kind": kind}
    if row.get("call_duration") is not None or row.get("missed"):
        m["call"] = int(row.get("call_duration") or 0)
        way = str(row.get("direction") or "").lower()
        m["dir"] = "out" if way.startswith("out") else "in" if way.startswith("in") else None
        m["video"] = bool(row.get("video"))
        m["missed"] = bool(row.get("missed")) and not m["call"]
        return m
    if row.get("count") is not None:                     # a day's tally instead of the messages themselves
        m.update(me=bool(row.get("from_me", True)), n=max(0, int(row["count"])), reactions=[],
                 undated=bool(row.get("undated")))
        return m
    rx = row.get("reactions") or []
    if isinstance(rx, (int, float)):
        rx = [(None, int(rx), False)]
    elif isinstance(rx, dict):
        rx = [(k, int(v), False) for k, v in rx.items()]
    else:
        rx = [(r.get("emoji"), int(r.get("count") or 0), bool(r.get("mine"))) if isinstance(r, dict)
              else (r[0], int(r[1]), False) for r in rx]
    text, media, sticker = str(row.get("text") or ""), row.get("media"), row.get("sticker_emoji")
    tag = re.match(r"\[([^\]\n]{1,40})\](?::?\s*)", text) if not media else None
    if tag:                                              # Dictator writes media as text: "[photo] caption"
        label = tag.group(1).lower()
        found = next((name for word, name in _MEDIA if word in label), None)
        if found:
            media, text = found, text[tag.end():]
            if found == "sticker" and not sticker:
                sticker = (EMOJI.findall(tag.group(1)) or [None])[0]
    links = int(row.get("links") or 0) or len(re.findall(r"https?://|(?<![\w.])t\.me/", text))
    m.update(
        me=bool(row.get("from_me", True)) or kind == "saved", text=text,
        media=media, dur=int(row.get("duration") or 0), sticker=sticker,
        fwd=bool(row.get("forwarded")), edited=bool(row.get("edited")), reply=bool(row.get("reply")),
        links=links, reactions=rx,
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
        saved = path.parent / "profile.json"
        if saved.is_file():
            try:
                info = json.loads(saved.read_text(encoding="utf-8"))
                profile.update(name=info.get("name") or None, username=info.get("username") or None,
                               avatar=info.get("avatar") or None)
            except ValueError:
                pass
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
        self.call_max = (0, None, None)                  # seconds, who, day
        self.call_who = {}                               # name -> [calls, seconds]
        self.call_days = set()
        self.call_kind = collections.Counter()           # in, out, missed, video
        self.commands = collections.Counter()            # /start and friends, sent to bots
        self.gift_list = []                              # (stars, who, collectible) received
        self.days = collections.defaultdict(set)         # cid -> days with a message from either side
        self.reply_secs, self._waiting, self._last_mine = [], {}, {}
        self.channels = {}                               # name -> (posts this year or None, read or None)
        self.posts = collections.Counter()               # count, views, reactions, comments, forwards
        self.post_chats, self.top_post, self.post_months = collections.Counter(), None, [0] * 12
        self.stories = collections.Counter()             # count, views, reactions
        self.gifts = {side: {"n": 0, "stars": 0, "collectibles": 0, "who": collections.Counter()}
                      for side in ("received", "sent")}
        self.stars = collections.Counter()               # spent, earned, and spent by kind
        self.stars_kinds = collections.Counter()
        self.packs = []                                  # your sticker and emoji sets with @Stickers' numbers
        self.made = collections.Counter()                # bots, mini apps and sets made this year

    def extra(self, m):
        kind = m["x"]
        if kind == "channel":
            self.channels[m["name"]] = (m["posts"], m["read"])
        elif kind == "post":
            self.posts["count"] += 1
            for key in ("views", "reactions", "comments", "forwards"):
                self.posts[key] += m[key]
            self.post_chats[m["chat"]] += 1
            if m["dt"]:
                self.post_months[m["dt"].month - 1] += 1
            if self.top_post is None or m["views"] > self.top_post["views"]:
                self.top_post = {"chat": m["chat"], "date": m["dt"].date().isoformat() if m["dt"] else None,
                                 "views": m["views"], "reactions": m["reactions"]}
        elif kind == "stars":
            if m["amount"] < 0:
                self.stars["spent"] += -m["amount"]
                self.stars_kinds[m["kind"]] += -m["amount"]
            else:
                self.stars["earned"] += m["amount"]
            self.stars["count"] += 1
        elif kind == "pack":
            self.packs.append(m)
        elif kind == "story":
            self.stories["count"] += 1
            self.stories["views"] += m["views"]
            self.stories["reactions"] += m["reactions"]
        else:
            g = self.gifts[m["side"]]
            if m["side"] == "received":
                self.gift_list.append((m["stars"], m["who"], m["collectible"]))
            g["n"] += 1
            g["stars"] += m["stars"]
            g["collectibles"] += m["collectible"]
            if m["who"]:
                g["who"][m["who"]] += 1

    def _channels(self):
        rows = [(name, posts, read) for name, (posts, read) in self.channels.items()]
        if not rows:                                     # an export that includes channels: posts, but not what was read
            rows = [(c[0], c[3], None) for c in self.chats.values() if c[1] == "channel" and c[3]]
        known = [r for r in rows if r[2] is not None]
        ranked = sorted(rows, key=lambda r: -(r[2] if r[2] is not None else r[1] or 0))
        return {"followed": len(rows), "posts": sum(r[1] or 0 for r in rows),
                "read": sum(r[2] for r in known) if known else None,
                "top": [{"name": r[0], "posts": r[1], "read": r[2]} for r in ranked[:5]]}

    def add(self, m):
        chat = self.chats.setdefault(m["cid"], [m["chat"], m["kind"], 0, 0])
        if "call" in m:
            if m.get("missed"):
                self.call_kind["missed"] += 1
            if m["call"] > 0:
                self.calls += 1
                self.call_sec += m["call"]
                self.call_days.add(m["dt"].date())
                who = self.call_who.setdefault(chat[0], [0, 0])
                who[0] += 1
                who[1] += m["call"]
                if m.get("dir"):
                    self.call_kind[m["dir"]] += 1
                self.call_kind["video"] += bool(m.get("video"))
                if m["call"] > self.call_max[0]:
                    self.call_max = (m["call"], chat[0], m["dt"].date().isoformat())
            return
        if "n" in m and m.get("undated"):                # a year's total with no days (quick mode)
            if m["me"]:
                self.sent += m["n"]
                chat[2] += m["n"]
            else:
                self.received += m["n"]
                chat[3] += m["n"]
            return
        self.days[m["cid"]].add(m["dt"].date())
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
        text = (m.get("text") or "").strip()
        if not m["me"] and chat[0] == "BotFather" and "Congratulations on your new bot" in text:
            self.made["bots"] += 1
        if m["me"] and text.startswith("/"):
            command = text.split()[0].split("@")[0].lower()
            if chat[0] == "BotFather" and command == "/newapp":
                self.made["apps"] += 1
            if chat[0] == "Stickers" and command in ("/newpack", "/newemojipack", "/newvideo", "/newanimated", "/newmasks"):
                self.made["sets"] += 1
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
        if text and m["kind"] == "bot" and text.startswith("/"):
            self.commands[text.split()[0].split("@")[0][:24]] += 1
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
        days = sorted(d for d, n in self.by_day.items() if n) or [dt.date(self.year, 1, 1)]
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
        busiest = max(self.by_day, key=self.by_day.get) if self.by_day else first
        mine = sorted((c for c in self.chats.values() if c[2]), key=lambda c: -c[2])
        by_kind = {k: sum(c[2] for c in mine if c[1] == k) for k in KINDS}
        letters = self.cyr + self.lat
        def card(cid, c):
            return {"name": c[0], "kind": c[1], "sent": c[2], "messages": c[2] + c[3],
                    "days": len(self.days[cid]), "share": round(c[2] / self.sent, 4)}
        people = [card(cid, c) for cid, c in self.chats.items() if c[1] == "person" and c[2]]
        groups = [card(cid, c) for cid, c in self.chats.items() if c[1] == "group" and c[2] + c[3]]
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
            "calls": {"count": self.calls, "seconds": self.call_sec, "longest_sec": self.call_max[0],
                      "longest_with": self.call_max[1], "longest_day": self.call_max[2],
                      "days": len(self.call_days), "incoming": self.call_kind["in"],
                      "outgoing": self.call_kind["out"], "missed": self.call_kind["missed"],
                      "video": self.call_kind["video"],
                      "people": [{"name": name, "count": v[0], "seconds": v[1]} for name, v in
                                 sorted(self.call_who.items(), key=lambda kv: -kv[1][1])[:4]]},
            "bots": {"count": sum(1 for c in mine if c[1] == "bot"), "messages": by_kind["bot"],
                     "share": round(by_kind["bot"] / self.sent, 4),
                     "top": [{"name": c[0], "sent": c[2]} for c in mine if c[1] == "bot"][:4],
                     "commands": _top(self.commands, 3), "command_count": sum(self.commands.values()),
                     "replies": sum(c[3] for c in self.chats.values() if c[1] == "bot"),
                     "days": len(set().union(*[self.days[cid] for cid, c in self.chats.items() if c[1] == "bot"]))},
            # the person you talked to on the most days, and the group with the most messages from everyone
            "top_person": max(people, key=lambda c: (c["days"], c["messages"])) if people else None,
            "top_group": max(groups, key=lambda c: (c["messages"], c["sent"])) if groups else None,
            "reply_median_sec": int(statistics.median(self.reply_secs)) if len(self.reply_secs) >= 30 else None,
            "reply_samples": len(self.reply_secs),
            "new_chats": new_chats,
            "channels": self._channels(),
            "posts": {"count": self.posts["count"], "views": self.posts["views"],
                      "reactions": self.posts["reactions"], "comments": self.posts["comments"],
                      "forwards": self.posts["forwards"], "channels": len(self.post_chats),
                      "top": self.top_post, "months": self.post_months},
            "stories": {"count": self.stories["count"], "views": self.stories["views"],
                        "reactions": self.stories["reactions"]},
            "gifts": {side: {"count": g["n"], "stars": g["stars"], "collectibles": g["collectibles"],
                             "top": _top(g["who"], 1)[0] if g["who"] else None}
                      for side, g in self.gifts.items()},
        }
        s["stars"] = {"spent": self.stars["spent"], "earned": self.stars["earned"],
                      "transactions": self.stars["count"], "spent_on": _top(self.stars_kinds, 3)}
        by_name = {}
        for p in self.packs:                             # all time: one row per set, the latest totals
            by_name[p["name"]] = {**p, "usage": by_name.get(p["name"], {}).get("usage", 0) + p["usage"],
                                  "installed": by_name.get(p["name"], {}).get("installed", 0) + p["installed"],
                                  "total_usage": max(p["total_usage"], by_name.get(p["name"], {}).get("total_usage", 0))}
        packs = sorted(by_name.values(), key=lambda p: -p["usage"])
        s["packs"] = {"count": len(packs), "usage": sum(p["usage"] for p in packs),
                      "installed": sum(p["installed"] for p in packs),
                      "total_usage": sum(p["total_usage"] for p in packs),
                      "top": [{"name": p["name"], "kind": p["kind"], "usage": p["usage"], "installed": p["installed"],
                               "total_usage": p["total_usage"]} for p in packs[:5]]}
        s["made"] = {"bots": self.made["bots"], "apps": self.made["apps"], "sets": self.made["sets"]}
        s["gifts"]["received"]["list"] = [{"stars": stars, "from": who, "collectible": bool(rare)} for stars, who, rare
                                          in sorted(self.gift_list, key=lambda g: (-g[2], -g[0]))[:6]]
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
        "reader": (s["channels"]["read"] or 0) / n / 2,
        "author": s["posts"]["count"] / 100,
        "gifter": (s["gifts"]["received"]["count"] + s["gifts"]["sent"]["count"]) / 25,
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
    undated = []
    for m in messages:
        if "x" in m:                                     # channels, posts, stories, gifts
            if m["dt"] is None:
                undated.append(m)
            elif not year or m["dt"].year == year:
                years.setdefault(m["dt"].year, Year(m["dt"].year)).extra(m)
            continue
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
    if not with_data or (year and year not in with_data):
        raise SystemExit(f"No messages from you{f' in {year}' if year else ''} in this data.")
    if not year:
        year = with_data[-1]
        acc = years[year]
        # In January the year people want is the one that just ended.
        if len(with_data) > 1 and max(acc.by_day).month == 1 and years[with_data[-2]].sent > acc.sent:
            year = with_data[-2]
    for m in undated:                                    # rows with no date describe the year being drawn
        years[year].extra(m)
    return years[year].result(first_seen, has_older=oldest is not None and oldest < year), with_data


def all_time(messages):
    """Every year at once: the same counters over the whole history, plus one row per year."""
    messages = list(messages)
    years = sorted({m["dt"].year for m in messages if "x" not in m and m.get("dt") is not None})
    if not years:
        raise SystemExit("No dated messages in this data.")
    rows = []
    for y in years:
        try:
            s_y, _ = count(messages, y)
        except SystemExit:
            continue
        rows.append({"year": y, "messages": s_y["messages"], "received": s_y["received"],
                     "active_days": s_y["active_days"], "top_person": (s_y.get("top_person") or {}).get("name"),
                     "top_group": (s_y.get("top_group") or {}).get("name"),
                     "posts": s_y["posts"]["count"], "stars_spent": s_y["stars"]["spent"],
                     "persona": s_y["persona"]["key"]})
    acc = Year(years[-1])
    for m in messages:
        if "x" in m:
            acc.extra(m)
        else:
            acc.add(m)
    s = acc.result()
    if s is None:
        raise SystemExit("No messages from you in this data.")
    first, last = (dt.date.fromisoformat(d) for d in s["range"])
    s.update(year="all", span_days=(last - first).days + 1, years=rows, first_message=s["range"][0],
             best_year=max(rows, key=lambda r: r["messages"])["year"] if rows else None)
    s.pop("weeks", None)
    s.pop("new_chats", None)
    return s


def summary(argv):
    """tg-wrapped summary FILE... [--year Y | --all]: the numbers behind the cards, as JSON, drawing nothing."""
    ap = argparse.ArgumentParser(prog="tg-wrapped summary")
    ap.add_argument("input", nargs="+", help="messages-YEAR.jsonl files from collect (globs work), or an export")
    ap.add_argument("--year", type=int)
    ap.add_argument("--all", action="store_true", help="the whole history: every file given, every year in them")
    ap.add_argument("--lang", choices=sorted(TEXT), default="en")
    ap.add_argument("--out", help="also write the JSON here")
    a = ap.parse_args(argv)
    import glob, itertools
    paths = [p for pattern in a.input for p in (sorted(glob.glob(os.path.expanduser(pattern))) or [pattern])]
    messages = itertools.chain.from_iterable(read(p)[1] for p in paths)
    s = all_time(messages) if a.all else count(messages, a.year)[0]
    name, emoji, why = Words(a.lang).persona(s)
    s["persona"].update(name=name, emoji=emoji, reason=why)
    text = json.dumps(s, ensure_ascii=False, default=str)
    if a.out:
        Path(a.out).expanduser().write_text(text, encoding="utf-8")
    print(text)
    return 0


# --------------------------------------------------------------------------- wording

PLURAL = {
    "en": {"day": ("day", "days"), "chat_in": ("chat", "chats"), "chat": ("chat", "chats"), "voice": ("voice note", "voice notes"),
           "sticker": ("sticker", "stickers"), "message": ("message", "messages"), "call": ("call", "calls"),
           "circle": ("video circle", "video circles"), "forward": ("forward", "forwards"),
           "newchat": ("new chat", "new chats"), "gif": ("GIF", "GIFs"), "note": ("note", "notes"),
           "reaction": ("reaction", "reactions"), "word": ("word", "words"),
           "channel": ("channel", "channels"), "post": ("post", "posts"), "story": ("story", "stories"),
           "gift": ("gift", "gifts"), "bot": ("bot", "bots"), "command": ("command", "commands"),
           "comment": ("comment", "comments")},
    "ru": {"day": ("день", "дня", "дней"), "chat_in": ("чате", "чатах", "чатах"), "chat": ("чат", "чата", "чатов"),
           "voice": ("голосовое", "голосовых", "голосовых"), "sticker": ("стикер", "стикера", "стикеров"),
           "message": ("сообщение", "сообщения", "сообщений"), "call": ("звонок", "звонка", "звонков"),
           "circle": ("кружок", "кружка", "кружков"), "forward": ("пересылка", "пересылки", "пересылок"),
           "newchat": ("новый чат", "новых чата", "новых чатов"), "gif": ("гифка", "гифки", "гифок"),
           "note": ("заметка", "заметки", "заметок"), "reaction": ("реакция", "реакции", "реакций"),
           "word": ("слово", "слова", "слов"), "channel": ("канал", "канала", "каналов"),
           "post": ("пост", "поста", "постов"), "story": ("история", "истории", "историй"),
           "gift": ("подарок", "подарка", "подарков"), "bot": ("бот", "бота", "ботов"),
           "command": ("команда", "команды", "команд"),
           "comment": ("комментарий", "комментария", "комментариев")},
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
        "long_call": "longest call {dur}", "tag_person": "most frequent · {n} {day}",
        "tag_group": "most popular · {k} messages",
        "gave": "gave {k}", "channels": "{n} {channel}, {read} posts read", "channels0": "{n} {channel}",
        "posts": "{n} {post}, {views} views", "posts0": "{n} {post}",
        "stories": "{n} {story}, {views} views", "stories0": "{n} {story}",
        "gifts_in": "{n} {gift} received", "gifts_out": "{n} {gift} sent", "gifts_both": "{n} {gift} in, {m} out",
        "x": {
            "fast": "Telegram {year}", "fast_all": "All my Telegram", "pin_fast": "your main conversation",
            "fa_people": "People", "fa_people_sub": "Your messages, and theirs", "fa_theirs": "{k} to you",
            "fa_mine": "your messages", "fa_groups": "Groups", "fa_groups_sub": "Where you wrote the most",
            "channels": "Channels {year}", "calls": "Calls {year}", "gifts": "Gifts {year}", "bots": "Bots {year}",
            "posts": "Posts {year}",
            "st_channels": "{n} {channel} followed", "st_calls": "{n} {call}", "st_gifts": "{n} {gift}",
            "st_bots": "{n} {bot}", "st_posts": "{n} {post}",
            "pin_channels": "your most read channel", "pin_calls": "your longest call",
            "pin_gifts": "in gifts received", "pin_gifts_out": "in gifts sent", "pin_bots": "your busiest bot",
            "pin_posts": "views on your best post", "a_channel": "A channel", "a_bot": "A bot", "someone": "Someone",
            "ch_lbl": "Posts read", "ch_sub": "of {k} published in {n} {channel}", "ch_sub0": "{n} {channel} followed",
            "ch_seen": "you saw {p}% of what they posted", "ch_list": "Most read channels",
            "ch_list_sub": "Posts read this year, and what is still unread", "ch_row": "{a} of {b} posts read",
            "ch_row0": "{b} posts this year", "ch_day": "about {k} posts a day", "ch_unread": "{k} still unread",
            "ca_lbl": "Time on calls", "ca_sub": "{n} {call}, about {dur} each", "ca_in": "{k} in", "ca_out": "{k} out",
            "ca_missed": "{k} missed", "ca_long": "Longest call", "ca_long_with": "{dur} with {name}, {date}",
            "ca_long_solo": "{dur}, {date}", "ca_list": "Who you talked to", "ca_list_sub": "By time on calls",
            "ca_row": "{n} {call}", "t_call_days": "days with calls", "t_call_avg": "average call",
            "t_call_video": "video calls", "t_call_missed": "missed",
            "gi_lbl": "Gifts received", "gi_lbl_out": "Gifts sent", "gi_sub": "worth {k} Stars",
            "gi_rare": "{k} collectible", "gi_tag": "collectible", "gi_sent": "You sent {n} {gift}",
            "gi_sent_sub": "{k} Stars, most often to {name}", "gi_sent_sub0": "{k} Stars",
            "gi_top": "most generous: {name}", "gi_net": "{k} Stars gifted in total",
            "bo_lbl": "Messages to bots", "bo_sub": "{p}% of everything you sent, to {n} {bot}",
            "bo_list": "Your most used bots", "bo_list_sub": "By messages you sent them",
            "bo_cmds": "Top commands", "bo_cmds_sub": "What you ask them for", "bo_times": "{k} times",
            "t_bot_days": "days with a bot", "t_commands": "commands sent", "t_replies": "bot replies",
            "t_views": "views", "t_avg": "views a post", "t_reactions": "reactions", "t_shares": "shares",
            "t_stories": "stories", "t_story_views": "story views",
            "po_lbl": "Posts published", "po_in": "in {name}", "po_in_n": "in {n} {channel}",
            "po_comments": "{n} {comment}", "po_best": "Best post", "po_best_sub": "{k} views, {r} reactions, {date}",
            "po_best_sub0": "{k} views, {date}",
        },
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
            "reader": ("Channel Surfer", "📡", "{n} {post} read"),
            "author": ("Channel Author", "📣", "{n} {post} published"),
            "gifter": ("Gift Exchange", "🎁", "{n} {gift} given and received"),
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
        "long_call": "звонок-рекорд {dur}", "tag_person": "чаще всего · {n} {day}",
        "tag_group": "самый популярный · {k} сообщ.",
        "gave": "от вас {k}", "channels": "{n} {channel}, {read} постов прочитано", "channels0": "{n} {channel}",
        "posts": "{n} {post}, {views} просмотров", "posts0": "{n} {post}",
        "stories": "{n} {story}, {views} просмотров", "stories0": "{n} {story}",
        "gifts_in": "подарков получено: {n}", "gifts_out": "подарков отправлено: {n}",
        "gifts_both": "подарки: {n} вам, {m} от вас",
        "x": {
            "fast": "Telegram {year}", "fast_all": "Весь мой Telegram", "pin_fast": "твой главный собеседник",
            "fa_people": "Люди", "fa_people_sub": "Твои сообщения и их", "fa_theirs": "{k} тебе",
            "fa_mine": "твоих сообщений", "fa_groups": "Группы", "fa_groups_sub": "Где ты писал больше всего",
            "channels": "Каналы {year}", "calls": "Звонки {year}", "gifts": "Подарки {year}", "bots": "Боты {year}",
            "posts": "Посты {year}",
            "st_channels": "{n} {channel} в подписках", "st_calls": "{n} {call}", "st_gifts": "{n} {gift}",
            "st_bots": "{n} {bot}", "st_posts": "{n} {post}",
            "pin_channels": "самый читаемый канал", "pin_calls": "самый долгий звонок",
            "pin_gifts": "в полученных подарках", "pin_gifts_out": "в отправленных подарках",
            "pin_bots": "самый нужный бот", "pin_posts": "просмотров у лучшего поста", "a_channel": "Канал",
            "a_bot": "Бот", "someone": "Кто-то",
            "ch_lbl": "Прочитано постов", "ch_sub": "из {k} в {n} каналах", "ch_sub0": "{n} {channel} в подписках",
            "ch_seen": "вы увидели {p}% всего, что там вышло", "ch_list": "Самые читаемые каналы",
            "ch_list_sub": "Прочитано за год и сколько ещё не открыто", "ch_row": "{a} из {b} постов прочитано",
            "ch_row0": "{b} постов за год", "ch_day": "около {k} постов в день", "ch_unread": "{k} ещё не прочитано",
            "ca_lbl": "Время в звонках", "ca_sub": "{n} {call}, в среднем по {dur}", "ca_in": "{k} вх.",
            "ca_out": "{k} исх.", "ca_missed": "{k} пропущено", "ca_long": "Самый долгий звонок",
            "ca_long_with": "{dur}, {name}, {date}", "ca_long_solo": "{dur}, {date}", "ca_list": "С кем вы говорили",
            "ca_list_sub": "По времени в звонках", "ca_row": "{n} {call}", "t_call_days": "дней со звонками",
            "t_call_avg": "средний звонок", "t_call_video": "видеозвонков", "t_call_missed": "пропущено",
            "gi_lbl": "Получено подарков", "gi_lbl_out": "Отправлено подарков", "gi_sub": "на {k} звёзд",
            "gi_rare": "коллекционных: {k}", "gi_tag": "коллекция", "gi_sent": "Вы отправили: {n} {gift}",
            "gi_sent_sub": "{k} звёзд, чаще всего — {name}", "gi_sent_sub0": "{k} звёзд",
            "gi_top": "самый щедрый: {name}", "gi_net": "всего подарено звёзд: {k}",
            "bo_lbl": "Сообщений ботам", "bo_sub": "{p}% всего отправленного, ботов: {n}",
            "bo_list": "Ваши главные боты", "bo_list_sub": "Сколько раз вы им писали",
            "bo_cmds": "Любимые команды", "bo_cmds_sub": "О чём вы их просите", "bo_times": "{k} раз",
            "t_bot_days": "дней с ботами", "t_commands": "команд", "t_replies": "ответов ботов",
            "t_views": "просмотров", "t_avg": "на пост", "t_reactions": "реакций", "t_shares": "репостов",
            "t_stories": "историй", "t_story_views": "просмотров историй",
            "po_lbl": "Опубликовано постов", "po_in": "в канале {name}", "po_in_n": "каналов: {n}",
            "po_comments": "{n} {comment}", "po_best": "Лучший пост", "po_best_sub": "{k} просмотров, {r} реакций, {date}",
            "po_best_sub0": "{k} просмотров, {date}",
        },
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
            "reader": ("Читатель каналов", "📡", "{n} {post} прочитано"),
            "author": ("Автор канала", "📣", "{n} {post} за год"),
            "gifter": ("Обмен подарками", "🎁", "{n} {gift} за год"),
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
            "reader": dict(n=s["channels"]["read"] or 0), "author": dict(n=s["posts"]["count"]),
            "gifter": dict(n=s["gifts"]["received"]["count"] + s["gifts"]["sent"]["count"]),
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
    "eye": '<svg viewBox="0 0 22 14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M1.5 7S5 1.5 11 1.5 20.5 7 20.5 7 17 12.5 11 12.5 1.5 7 1.5 7z"/><circle cx="11" cy="7" r="2.6"/></svg>',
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


def _fonts(style="chat"):
    faces = []
    ranges = {
        "latin": "U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,"
                 "U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD",
        "cyrillic": "U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116",
    }
    families = [("Unbounded", "200 900"), ("Onest", "100 900")]
    if style == "wire":                                  # the teleprinter look brings its own face
        families = [("Martian Mono", "100 800"), ("Onest", "100 900")]
    for family, weights in families:
        for subset, urange in ranges.items():
            f = FONT_DIR / f"{family.replace(' ', '')}-{subset}.woff2"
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
.rx small{align-self:center;margin-left:4px;font:600 15px/1 var(--o);color:var(--out-meta);white-space:nowrap}
.rx small em{font-size:16px}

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

.more{display:flex;flex-wrap:wrap;justify-content:center;gap:8px}
.more .chip{align-self:auto}

.poll{width:606px;padding:17px 22px 13px}
.poll h3{font:700 21px/1.15 var(--o)}
.poll .q{font:500 15px/1 var(--o);color:var(--in-meta);margin-top:6px}
.opt{display:grid;grid-template-columns:62px 1fr;align-items:center;column-gap:12px;margin-top:12px}
.opt b{font:700 18px/1 var(--u);letter-spacing:-.03em;text-align:right}
.opt span{display:flex;align-items:baseline;gap:10px;min-width:0;font:600 19px/1.15 var(--o);white-space:nowrap}
.opt span em{font-style:normal;min-width:0;overflow:hidden;text-overflow:ellipsis}
.opt span i{margin-left:auto;flex:none;font:600 13px/1 var(--o);font-style:normal;color:var(--in-meta)}
.opt u{grid-column:2;display:block;height:6px;border-radius:3px;background:var(--track);margin-top:7px;overflow:hidden}
.opt u s{display:block;height:100%;border-radius:3px}
.poll .ft{display:flex;justify-content:space-between;margin-top:12px}

.x .chat{justify-content:flex-start;gap:15px;padding-top:15px}
.x .push{margin-top:auto}
.eye{display:inline-flex;align-items:center;gap:5px}
.eye svg{width:20px;height:14px}
.b.in.hero .lbl{color:var(--accent)}
.b.in.hero .rx span{background:var(--track);color:var(--ink)}
.b.in.hero .rx small{color:var(--in-meta)}
.bar2{height:8px;border-radius:4px;background:var(--track);overflow:hidden;margin-top:12px}
.bar2 s{display:block;height:100%;background:var(--accent);border-radius:4px}
.hero .cap{margin-top:8px;font:500 15px/1.2 var(--o);color:var(--in-meta)}
.note{display:flex;align-items:center;gap:14px;padding:13px 20px 13px 14px;max-width:620px}
.note .ic{width:48px;height:48px;border-radius:50%;background:var(--disc);display:grid;place-items:center;font-size:23px;line-height:1;flex:none}
.note h4{font:700 19px/1.15 var(--o)}
.note p{font:500 16px/1.25 var(--o);color:var(--in-meta);margin-top:3px}
.b.out.note p{color:var(--out-meta)}
.b.out.note .ic{background:var(--out-soft)}
.list{position:relative;align-self:stretch;background:var(--in);border-radius:24px;padding:16px 20px 6px}
.list h3{font:700 21px/1.15 var(--o)}
.list .q{font:500 15px/1 var(--o);color:var(--in-meta);margin:6px 0 4px}
.row{display:flex;align-items:center;gap:14px;padding:10px 0;border-top:1px solid var(--line)}
.row.f{border-top:0}
.row .a{width:50px;height:50px;border-radius:50%;display:grid;place-items:center;font:800 20px/1 var(--u);color:#fff;flex:none}
.row .t{flex:1;min-width:0}
.row .t b{display:block;font:700 19px/1.15 var(--o);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .t span{display:block;font:500 15px/1.2 var(--o);color:var(--in-meta);margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .t u{display:block;height:5px;border-radius:3px;background:var(--track);margin-top:7px;overflow:hidden}
.row .t u s{display:block;height:100%;border-radius:3px}
.row .r{text-align:right;flex:none;display:flex;flex-direction:column;align-items:flex-end;gap:6px}
.row .r b{font:700 17px/1 var(--u);letter-spacing:-.03em}
.row .r i{min-width:24px;padding:4px 8px;border-radius:99px;background:var(--accent);color:#fff;font:700 13px/1 var(--o);font-style:normal;text-align:center}
.row .r i.z{background:var(--track);color:var(--in-meta)}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;align-self:stretch}
.tile{position:relative;overflow:hidden;background:var(--in);border-radius:22px;padding:14px 10px 13px;display:flex;flex-direction:column;align-items:center;gap:7px}
.tile .e{font-size:66px;line-height:1.12}
.tile .s{display:inline-flex;gap:4px;align-items:center;background:var(--track);border-radius:99px;padding:5px 11px;font:700 14px/1 var(--o)}
.tile small{max-width:100%;font:500 13px/1.1 var(--o);color:var(--in-meta);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tile .rb{position:absolute;top:16px;right:-38px;width:130px;transform:rotate(45deg);background:var(--accent);color:#fff;font:700 10px/1 var(--o);padding:4px 0;text-align:center}
.tile.st{padding:17px 8px 15px;gap:9px}
.tile.st .e{font-size:30px;line-height:1}
.tile.st b{font:800 29px/1 var(--u);letter-spacing:-.035em}
.tile.st small{font-size:14px}
.mon{display:flex;align-items:flex-end;gap:7px;height:50px;margin-top:14px}
.mon i{flex:1;min-height:4px;border-radius:4px;background:var(--accent)}
.mon i.un{opacity:.28}
.monl{display:flex;gap:7px;margin-top:5px;font:600 11px/1 var(--o);color:var(--in-meta)}
.monl span{flex:1;text-align:center}
.kb{display:grid;grid-template-columns:1fr 1fr;gap:8px;width:606px;margin-top:-7px}
.kb span{display:flex;justify-content:center;gap:8px;background:var(--chip);color:#fff;border-radius:12px;padding:14px 12px;font:600 16px/1.15 var(--o);white-space:nowrap;overflow:hidden}
.kb span em{font-style:normal;min-width:0;overflow:hidden;text-overflow:ellipsis}
.kb span b{font-weight:700;opacity:.75;flex:none}
.kb span.w{grid-column:1/-1}
.cm{align-self:flex-start;width:590px;margin-top:-9px;display:flex;justify-content:space-between;align-items:center;background:var(--in);border-radius:14px;padding:12px 18px;font:600 16px/1 var(--o);color:var(--accent)}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-weight:700}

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


def render(s, handle="", avatar=None, theme="day", lang="en", private=False, credit=CREDIT, style="chat"):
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
    rx = s["reactions"]
    if rx["given"]:                                      # the pills are what you got; this is what you gave
        best = f' <em>{esc(rx["given_top"][0][0])}</em>' if rx["given_top"] else ""
        pills += f'<small>{esc(w("gave", k=compact(rx["given"])))}{best}</small>'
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
    if s["calls"]["longest_sec"]:
        chips.append(("☎️", w("long_call", dur=w.span(s["calls"]["longest_sec"]))))
        extras = [e for e in extras if e[0] != "☎️"]
        chips += extras[:4 - len(chips)]
    else:
        chips += extras[:3 - len(chips)]
    mid = "".join(f'<span class="chip"><em>{e}</em>{esc(t)}</span>' for e, t in chips)

    # circle: a 24-hour clock of when you write
    if peak is None:
        mood, clock_cap = "💬", w("online", s["active_days"])
    else:
        mood = "🌙" if peak < 5 else "🌅" if peak < 11 else "☀️" if peak < 18 else "🌆"
        clock_cap = w("peak", h=f"{peak:02d}")
    disc = f'<img src="{avatar}" alt="">' if avatar else mood

    # service chips for the rest of Telegram: channels read, your posts, gifts
    more = []
    ch, po, so, gi = s["channels"], s["posts"], s["stories"], s["gifts"]
    if ch["followed"]:
        more.append(("📢", w("channels", ch["followed"], read=compact(ch["read"])) if ch["read"]
                     else w("channels0", ch["followed"])))
    if po["count"]:
        more.append(("✍️", w("posts", po["count"], views=compact(po["views"])) if po["views"]
                     else w("posts0", po["count"])))
    got_gifts, sent_gifts = gi["received"]["count"], gi["sent"]["count"]
    if got_gifts and sent_gifts:
        more.append(("🎁", w("gifts_both", got_gifts, m=w.num(sent_gifts))))
    elif got_gifts or sent_gifts:
        more.append(("🎁", w("gifts_in", got_gifts) if got_gifts else w("gifts_out", sent_gifts)))
    if so["count"] and len(more) < 3:
        more.insert(2 if po["count"] else 1 if ch["followed"] else 0,
                    ("📸", w("stories", so["count"], views=compact(so["views"])) if so["views"]
                     else w("stories0", so["count"])))
    more_row = ('<div class="more">' + "".join(f'<span class="chip"><em>{e}</em>{esc(t)}</span>' for e, t in more)
                + "</div>") if more else ""

    # poll: top chats (one fewer when the row above takes its place)
    opts = []
    rows = list(s["top_chats"][:3 if more else 4])
    person, group = s["top_person"], s["top_group"]
    same = lambda a, b: (a["name"], a["kind"]) == (b["name"], b["kind"])
    missing = [c for c in (group, person) if c and c["sent"] and not any(same(c, r) for r in rows)]
    keep = [c for c in (person, group) if c]
    free = [i for i in range(len(rows) - 1, 0, -1) if not any(same(rows[i], c) for c in keep)]
    for slot, c in zip(free, missing):                   # they always get a row; the top chat keeps its own
        rows[slot] = c
    rows.sort(key=lambda c: -c["sent"])
    for i, c in enumerate(rows):
        name = w.t["kinds"][c["kind"]] if private or c["kind"] == "saved" else c["name"]
        pct = round(100 * c["share"])
        label = f"{pct}%" if pct else "&lt;1%"
        tag = ""
        if person and same(c, person) and person["days"] > 1:
            tag = f'<i>{esc(w("tag_person", person["days"]))}</i>'
        elif group and same(c, group):
            tag = f'<i>{esc(w("tag_group", k=compact(group["messages"])))}</i>'
        opts.append(f'<div class="opt"><b>{label}</b><span><em>{esc(name)}</em>{tag}</span>'
                    f'<u><s style="width:{max(2, pct)}%;background:{COLORS[i % len(COLORS)]}"></s></u></div>')
    bd, bn = s["busiest_day"]
    busiest = w("busiest", bn, date=w.day(bd))

    return f"""<!DOCTYPE html>
<html lang="{w.lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=720">
<title>{esc(w("title", year=year))} · tg-wrapped</title>
<style>{_fonts(style)}{CSS}{STYLE_CSS[style]}
.day{{--doodle:url({_doodle("rgba(21,32,43,.075)")})}}
.night{{--doodle:url({_doodle("rgba(255,255,255,.05)")})}}
</style></head>
<body class="{theme} s-{style}">
<main class="card {theme} s-{style}">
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
  {more_row}
  <div class="b in poll"><h3>{w("poll")}</h3><div class="q">{w("poll_sub")}</div>
   {"".join(opts)}
   <div class="ft"><div class="meta">{esc(busiest)}</div><div class="meta">{stamp}</div></div>{ICON["tail"]}</div>
 </section>
 <footer class="inp">{ICON["clip"]}<div>{esc(credit)}</div><span class="mic">{ICON["mic"]}</span></footer>
</main>
</body></html>
"""


# --------------------------------------------------------------------------- looks
#
# Four ways to draw the same cards. "chat" is Telegram's own chat. The others restyle the same
# markup: a sheet of die-cut stickers, a teleprinter telegram glued to its form, and the flight
# log of a paper plane. One is picked at random unless --style names it.

STYLES = ("chat", "stickers", "wire", "plane")

STYLE_CSS = {"chat": "", "stickers": """
.s-stickers{--pi:#17120A;--blobs:none;--bar:transparent;--line:transparent;--accent:#1F6BFF;
 --out:#FF6FAE;--out-tail:#FF6FAE;--out-ink:#17120A;--out-meta:rgba(23,18,10,.78);--out-soft:#fff;--play:#17120A;--play-ink:#fff;
 --in:#fff;--in-meta:#6A6355;--track:rgba(23,18,10,.13);--disc:#2A8CFF;--cut:6px 8px 0 rgba(23,18,10,.3)}
.s-stickers.day{--page:#E0B420;--wall:#FFD23F;--ink:#17120A;--muted:#5E4C10;--chip:#17120A;--chip-ink:#fff;--field:#fff;
 --ring:rgba(23,18,10,.34);--ring-hi:#17120A;--dot:rgba(23,18,10,.11)}
.s-stickers.night{--page:#120C33;--wall:#261B63;--ink:#FFF8E7;--muted:#BDB3EE;--chip:#FFF8E7;--chip-ink:#17120A;--field:#fff;
 --ring:rgba(255,248,231,.4);--ring-hi:#FFF8E7;--dot:rgba(255,255,255,.08);--cut:6px 8px 0 rgba(0,0,0,.5)}
.s-stickers.card::after{background-image:radial-gradient(var(--dot) 2.3px,transparent 2.8px);background-size:22px 22px}
.s-stickers .tail{display:none}
.s-stickers .b,.s-stickers .list,.s-stickers .tile,.s-stickers .cm{border:5px solid #fff;border-radius:26px;box-shadow:var(--cut);color:var(--pi)}
.s-stickers .b.out{transform:rotate(-1.3deg)}
.s-stickers .b.in,.s-stickers .list{transform:rotate(.8deg)}
.s-stickers .voice{background:#3EDDB2;transform:rotate(1.1deg)}
.s-stickers .b.in.hero{background:#8CCBFF}
.s-stickers .b.in.hero .lbl,.s-stickers .hero .cap{color:var(--pi)}
.s-stickers .rx span,.s-stickers .b.in.hero .rx span{background:#fff;color:var(--pi)}
.s-stickers .rx small,.s-stickers .b.in.hero .rx small{color:var(--pi)}
.s-stickers .bar2{background:#fff}
.s-stickers .bar2 s,.s-stickers .mon i{background:var(--pi)}
.s-stickers .hd{border:0}
.s-stickers .who h1{font-weight:900}
.s-stickers .av{border:5px solid #fff;box-shadow:5px 6px 0 rgba(23,18,10,.3)}
.s-stickers .av::after{border-color:#fff}
.s-stickers .pin{margin:0 24px;height:58px;border:0;border-radius:18px;background:#17120A;color:#fff;transform:rotate(-.5deg)}
.s-stickers .pin i{background:#FFD23F}
.s-stickers .pin small{color:#FFD23F}
.s-stickers .pin svg{color:#fff}
.s-stickers.night .pin{background:#FFD23F;color:#17120A}
.s-stickers.night .pin i{background:#17120A}
.s-stickers.night .pin small,.s-stickers.night .pin svg{color:#17120A}
.s-stickers .chip{color:var(--chip-ink);font-weight:700;border:3px solid #fff;box-shadow:3px 4px 0 rgba(23,18,10,.28)}
.s-stickers.night .chip{border-color:#17120A}
.s-stickers .mid .chip:nth-child(odd),.s-stickers .more .chip:nth-child(odd){transform:rotate(-1.6deg)}
.s-stickers .mid .chip:nth-child(even),.s-stickers .more .chip:nth-child(even){transform:rotate(1.4deg)}
.s-stickers .circ .disc{border:5px solid #fff;box-shadow:var(--cut)}
.s-stickers .opt u{height:10px;border-radius:5px}
.s-stickers .row{border-top:2px dashed rgba(23,18,10,.18)}
.s-stickers .row.f{border-top:0}
.s-stickers .tile:nth-child(3n+1){background:#A9DAFF}
.s-stickers .tile:nth-child(3n+2){background:#FFC4DD}
.s-stickers .tile:nth-child(3n){background:#AEF3DF}
.s-stickers .tile .s{background:#fff}
.s-stickers .tile small{color:rgba(23,18,10,.7)}
.s-stickers .tile .rb{background:#17120A}
.s-stickers .note .ic{background:#FFD23F}
.s-stickers .kb span{background:#17120A;border:3px solid #fff;border-radius:16px;box-shadow:3px 4px 0 rgba(23,18,10,.28)}
.s-stickers .inp{border:0}
.s-stickers .inp div{border:3px solid #17120A;color:#17120A}
.s-stickers .inp>svg{color:var(--ink)}
.s-stickers .inp .mic{background:#17120A}
.s-stickers.night .inp .mic{background:#FF6FAE}
""", "wire": """
.s-wire{--u:'Martian Mono',ui-monospace,'SF Mono',Menlo,Consolas,monospace;--m:'Martian Mono',ui-monospace,'SF Mono',Menlo,Consolas,monospace;
 --tape:#FAF8EF;--pi:#1B1B1F;--pm:#5B6470;--blobs:none;--bar:transparent;
 --out:var(--tape);--out-tail:var(--tape);--out-ink:var(--pi);--out-meta:#5B6470;--out-soft:transparent;--play:#1B1B1F;--play-ink:#FAF8EF;
 --in:var(--tape);--in-meta:#5B6470;--track:rgba(27,27,31,.14);--chip:transparent;--field:transparent;--disc:transparent}
.s-wire.day{--page:#BECAD1;--wall:#DAE4E8;--ink:#1B1B1F;--muted:#4D6076;--accent:#1F4E8C;--line:rgba(31,78,140,.45);--rule:rgba(31,78,140,.17);
 --stamp:#C4301C;--ring:rgba(196,48,28,.42);--ring-hi:#C4301C}
.s-wire.night{--page:#08111E;--wall:#0F1C30;--tape:#EEE8D5;--ink:#E4ECF7;--muted:#8DA2BD;--accent:#86B4F2;--line:rgba(134,180,242,.5);--rule:rgba(134,180,242,.13);
 --stamp:#FF7B5E;--ring:rgba(255,123,94,.45);--ring-hi:#FF7B5E}
.s-wire.card::before{background:repeating-linear-gradient(180deg,transparent 0 43px,var(--rule) 43px 44px),
 linear-gradient(90deg,transparent 0 13px,var(--rule) 13px 14px,transparent 14px 17px,var(--rule) 17px 18px,transparent 18px)}
.s-wire.card::after{background-image:none}
.s-wire .tail,.s-wire .av::after{display:none}
.s-wire .hd{border-bottom:4px double var(--accent)}
.s-wire .av{border-radius:5px;background:var(--tape);box-shadow:0 0 0 2px var(--accent);font:800 36px/1 var(--m);color:#1F4E8C}
.s-wire .av img{border-radius:3px}
.s-wire .who h1{font:800 34px/1 var(--m);letter-spacing:.01em;text-transform:uppercase;color:var(--accent)}
.s-wire .who p{font-size:18px}
.s-wire .pin{border-bottom:1px solid var(--line)}
.s-wire .pin i{width:0}
.s-wire .pin small{text-transform:uppercase;letter-spacing:.08em;font-size:12px}
.s-wire .pin p{font:500 15px/1.15 var(--m);text-transform:uppercase}
.s-wire .b,.s-wire .list,.s-wire .tile,.s-wire .cm{border-radius:2px;color:var(--pi);font-family:var(--m);text-transform:uppercase;
 box-shadow:0 1px 0 rgba(0,0,0,.1),0 10px 16px -12px rgba(0,0,0,.55)}
.s-wire .b.out{transform:rotate(-.55deg)}
.s-wire .b.in,.s-wire .list{transform:rotate(.4deg)}
.s-wire .hero .lbl,.s-wire .b.in.hero .lbl,.s-wire .list .q,.s-wire .poll .q{font-family:var(--o);text-transform:none;color:var(--pm)}
.s-wire .hero .num{font-weight:800;letter-spacing:-.07em;transform:scaleX(.86);transform-origin:left;margin-left:0}
.s-wire .hero .sub{font:500 15px/1.35 var(--m)}
.s-wire .hero .sub::after,.s-wire .note p::after{content:" STOP";color:var(--stamp);font-weight:700}
html[lang=ru] .s-wire .hero .sub::after,html[lang=ru] .s-wire .note p::after{content:" ТЧК"}
.s-wire .hero .cap{font:500 12px/1.3 var(--m);color:var(--pm)}
.s-wire .rx span,.s-wire .b.in.hero .rx span{background:transparent;border:1.5px solid var(--pi);border-radius:3px;color:var(--pi);font:600 12px/1 var(--m);padding:5px 8px}
.s-wire .rx small,.s-wire .b.in.hero .rx small,.s-wire .meta{font:500 12px/1 var(--m);color:var(--pm)}
.s-wire .bar2,.s-wire .opt u,.s-wire .row .t u{border-radius:0;background:repeating-linear-gradient(90deg,var(--track) 0 2px,transparent 2px 6px)}
.s-wire .bar2 s,.s-wire .opt u s,.s-wire .row .t u s,.s-wire .mon i{background:var(--pi)!important;border-radius:0}
.s-wire .play{border-radius:6px}
.s-wire .wave i{border-radius:0;width:4px}
.s-wire .voice .ft p,.s-wire .poll h3,.s-wire .list h3,.s-wire .note h4{font:700 15px/1.25 var(--m)}
.s-wire .voice .ft p{font-size:13px}
.s-wire .voice .len,.s-wire .mons,.s-wire .monl{font-family:var(--m)}
.s-wire .note p{font:500 12px/1.4 var(--m);color:var(--pm)}
.s-wire .note .ic{border-radius:6px;border:1.5px solid var(--pi)}
.s-wire .chip{color:var(--stamp);border:2px solid var(--stamp);border-radius:4px;font:700 12px/1 var(--m);text-transform:uppercase;letter-spacing:.04em;padding:7px 10px}
.s-wire .chat>.chip{transform:rotate(-1.2deg)}
.s-wire .mid .chip:nth-child(odd),.s-wire .more .chip:nth-child(odd){transform:rotate(-1.4deg)}
.s-wire .mid .chip:nth-child(even),.s-wire .more .chip:nth-child(even){transform:rotate(1.1deg)}
.s-wire .circ .disc{border:3px solid var(--stamp);box-shadow:none}
.s-wire .opt b,.s-wire .row .r b{font:700 15px/1 var(--m);letter-spacing:-.03em}
.s-wire .opt span{font:600 15px/1.2 var(--m)}
.s-wire .opt span i{font:500 10px/1 var(--m);color:var(--pm)}
.s-wire .poll .ft{font-family:var(--m);font-size:11px}
.s-wire .row{border-top:1px dashed rgba(27,27,31,.3)}
.s-wire .row.f{border-top:0}
.s-wire .row .a{border-radius:4px;background:transparent!important;color:var(--pi);border:2px solid var(--pi);font-family:var(--m)}
.s-wire .row .t b{font:700 15px/1.2 var(--m)}
.s-wire .row .t span{font:500 11px/1.3 var(--m);color:var(--pm)}
.s-wire .row .r i{border-radius:3px;background:var(--stamp);font-family:var(--m);font-size:11px}
.s-wire .row .r i.z{background:transparent;border:1.5px solid var(--pi);color:var(--pi)}
.s-wire .tile .s{background:transparent;border:1.5px solid var(--pi);border-radius:3px;font:600 11px/1 var(--m)}
.s-wire .tile small{font:500 10px/1.2 var(--m);color:var(--pm)}
.s-wire .tile.st b{font:800 22px/1 var(--m);letter-spacing:-.05em}
.s-wire .tile .rb{background:var(--stamp);font-family:var(--m);font-size:8px}
.s-wire .kb span{background:var(--tape);color:var(--pi);border-radius:2px;border:1.5px dashed var(--pi);font:600 12px/1.2 var(--m);text-transform:uppercase}
.s-wire .cm{color:var(--pi);font:600 12px/1 var(--m)}
.s-wire .mono{font-family:var(--m)}
.s-wire .inp{border-top:4px double var(--accent)}
.s-wire .inp div{font:600 13px/1 var(--m);text-transform:uppercase;color:var(--accent);padding-left:0}
.s-wire .inp>svg{color:var(--accent)}
.s-wire .inp .mic{border-radius:8px}
.s-wire.night .inp .mic svg{color:#0F1C30}
""", "plane": """
.s-plane{--blobs:none;--bar:transparent;--fold:34px}
.s-plane.day{--page:#1E8AC6;--wall:#38A9E6;--ink:#fff;--muted:rgba(255,255,255,.82);--accent:#FF7A1A;--line:rgba(255,255,255,.28);
 --pi:#0B2A3F;--in:#fff;--in-meta:#5C7B91;--track:rgba(11,42,63,.11);--flap:rgba(11,42,63,.16);
 --out:#0B2A3F;--out-tail:#0B2A3F;--out-ink:#fff;--out-meta:rgba(255,255,255,.76);--out-soft:rgba(255,255,255,.15);--oflap:rgba(255,255,255,.2);
 --play:#FF7A1A;--play-ink:#fff;--chip:#fff;--chip-ink:#0B2A3F;--field:#fff;--field-ink:#0B2A3F;--ring:rgba(255,255,255,.5);--ring-hi:#fff;--disc:#0B2A3F;
 --lead:#0B2A3F;--path:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%20720%201280%22%20fill%3D%22none%22%3E%3Cpath%20transform%3D%22translate%280%2092%29%22%20d%3D%22M-30%201210C150%201150%20190%20980%20330%20940s330-70%20250-230-300-90-250-250%20300-130%20400-330%22%20stroke%3D%22rgba%28255%2C255%2C255%2C.62%29%22%20stroke-width%3D%223.5%22%20stroke-linecap%3D%22round%22%20stroke-dasharray%3D%221%2015%22/%3E%3Cpath%20transform%3D%22translate%28-6%2092%29%22%20d%3D%22M686%2098l46%2014-34%2012-4%2030z%22%20fill%3D%22rgba%28255%2C255%2C255%2C.62%29%22/%3E%3C/svg%3E")}
.s-plane.night{--page:#041521;--wall:#08263B;--ink:#EAF6FF;--muted:#8FB3CC;--accent:#FFB02E;--line:rgba(143,179,204,.22);
 --pi:#EAF6FF;--in:#123A57;--in-meta:#8FB3CC;--track:rgba(255,255,255,.12);--flap:rgba(0,0,0,.28);
 --out:#EAF6FF;--out-tail:#EAF6FF;--out-ink:#0B2A3F;--out-meta:#4E7088;--out-soft:rgba(11,42,63,.09);--oflap:rgba(11,42,63,.14);
 --play:#FF8A1F;--play-ink:#fff;--chip:#123A57;--chip-ink:#EAF6FF;--field:#123A57;--field-ink:#EAF6FF;--ring:rgba(143,179,204,.5);--ring-hi:#EAF6FF;--disc:#123A57;
 --lead:#6FB6E6;--path:url("data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A//www.w3.org/2000/svg%22%20viewBox%3D%220%200%20720%201280%22%20fill%3D%22none%22%3E%3Cpath%20transform%3D%22translate%280%2092%29%22%20d%3D%22M-30%201210C150%201150%20190%20980%20330%20940s330-70%20250-230-300-90-250-250%20300-130%20400-330%22%20stroke%3D%22rgba%28111%2C182%2C230%2C.42%29%22%20stroke-width%3D%223.5%22%20stroke-linecap%3D%22round%22%20stroke-dasharray%3D%221%2015%22/%3E%3Cpath%20transform%3D%22translate%28-6%2092%29%22%20d%3D%22M686%2098l46%2014-34%2012-4%2030z%22%20fill%3D%22rgba%28111%2C182%2C230%2C.42%29%22/%3E%3C/svg%3E")}
.s-plane.card::before{background:var(--path) center/cover no-repeat}
.s-plane.card::after{background-image:none}
.s-plane .tail,.s-plane .av::after{display:none}
.s-plane .b,.s-plane .list,.s-plane .tile{border-radius:8px;color:var(--pi);
 clip-path:polygon(0 0,calc(100% - var(--fold)) 0,100% var(--fold),100% 100%,0 100%)}
.s-plane .b::before,.s-plane .list::before,.s-plane .tile::before{content:"";position:absolute;top:0;right:0;width:var(--fold);height:var(--fold);
 background:linear-gradient(225deg,transparent 50%,var(--flap) 50%);border-bottom-left-radius:8px}
.s-plane .b.out{color:var(--out-ink)}
.s-plane .b.out::before{background:linear-gradient(225deg,transparent 50%,var(--oflap) 50%)}
.s-plane .tile{clip-path:none}
.s-plane .tile::before{display:none}
.s-plane .b.in.hero .rx span{color:var(--pi)}
.s-plane .b.in.hero .rx small{color:var(--in-meta)}
.s-plane .hero .lbl,.s-plane .b.in.hero .lbl{color:var(--accent)}
.s-plane .hero .num{font-weight:800}
.s-plane .hd{border-bottom:1px solid var(--line)}
.s-plane .av{background:#fff;color:#38A9E6}
.s-plane.night .av{background:#123A57;color:var(--accent)}
.s-plane .who p b{color:#fff;font-weight:700}
.s-plane.night .who p b{color:var(--accent)}
.s-plane .pin{background:rgba(11,42,63,.16);border:0}
.s-plane .pin small{color:var(--muted)}
.s-plane .chip{color:var(--chip-ink);font-weight:700;border-radius:6px}
.s-plane .circ .disc{box-shadow:none}
.s-plane .opt u s,.s-plane .row .t u s,.s-plane .mon i{background:var(--lead)!important}
.s-plane .q+.opt u s,.s-plane .row.f .t u s,.s-plane .bar2 s{background:var(--accent)!important}
.s-plane .row .a{background:var(--lead)!important}
.s-plane.night .row .a{color:#08263B}
.s-plane .row.f .a{background:var(--accent)!important}
.s-plane .row .r i{background:var(--accent)}
.s-plane .row .r i.z{background:var(--track)}
.s-plane .note .ic{background:var(--accent)}
.s-plane .tile .rb{background:var(--accent)}
.s-plane .kb span{background:#0B2A3F;border-radius:6px}
.s-plane.night .kb span{background:#EAF6FF;color:#0B2A3F}
.s-plane .cm{border-radius:6px;color:var(--pi)}
.s-plane .inp{background:rgba(11,42,63,.16);border:0}
.s-plane .inp div{color:var(--field-ink)}
.s-plane .inp>svg{color:var(--muted)}
"""}


def pick_style(name="random"):
    import random
    return random.choice(STYLES) if name in (None, "random") else name


# --------------------------------------------------------------------------- the other cards
#
# The first card is for everyone. These are drawn only for people who have something to put on them:
# channels they read, calls, gifts, bots, posts of their own. Same chat, different conversation.

CARDS = ("channels", "calls", "gifts", "bots", "posts")
GIFT_EMOJI = ((1000, "💎"), (350, "🏆"), (100, "💍"), (50, "🚀"), (25, "🌹"), (0, "🧸"))


def cards_for(s):
    """Which of the extra cards this year has enough for."""
    gifts = s["gifts"]["received"]["count"] + s["gifts"]["sent"]["count"]
    have = {
        "channels": s["channels"]["followed"] >= 3,
        "calls": s["calls"]["count"] >= 5 or s["calls"]["seconds"] >= 1800,
        "gifts": gifts >= 2,
        "bots": s["bots"]["messages"] >= 100 or (s["bots"]["messages"] >= 30 and s["bots"]["share"] >= 0.05),
        "posts": s["posts"]["count"] >= 3 or s["stories"]["count"] >= 5,
    }
    return [name for name in CARDS if have[name]]


def _fit(text, width=540, top=112):
    """Font size at which `text` in the display face is `width` px wide."""
    units = sum(0.71 if c.isdigit() else 0.3 if c.isspace() else 0.27 if c in ".,: " else 0.8 for c in text)
    return min(top, int(width / max(units, 1)))


def _shell(w, theme, title, face, status, pin, chat, credit, extra="", style="chat"):
    esc = html.escape
    return f"""<!DOCTYPE html>
<html lang="{w.lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=720">
<title>{esc(title)} · tg-wrapped</title>
<style>{_fonts(style)}{CSS}{STYLE_CSS[style]}
.day{{--doodle:url({_doodle("rgba(21,32,43,.075)")})}}
.night{{--doodle:url({_doodle("rgba(255,255,255,.05)")})}}
</style></head>
<body class="{theme} s-{style}">
<main class="card {theme}{extra} s-{style}">
 <header class="hd"><div class="av">{face}</div>
  <div class="who"><h1>{esc(title)}</h1><p>{status}</p></div></header>
 <div class="pin"><i></i><div><small>{w("pinned")}</small><p>{pin}</p></div>{ICON["pin"]}</div>
 <section class="chat">
{chat}
 </section>
 <footer class="inp">{ICON["clip"]}<div>{esc(credit)}</div><span class="mic">{ICON["mic"]}</span></footer>
</main>
</body></html>
"""


def render_card(kind, s, handle="", theme="day", lang="en", private=False, credit=CREDIT, style="chat"):
    """One of the extra cards (see CARDS) as a self-contained page."""
    w = Words(lang)
    x = w.t["x"]
    esc = html.escape
    year = s["year"]
    peak = s["peak_hour"]
    stamp = f"{peak:02d}:00" if peak is not None else "23:59"
    d1, d2 = s["range"]
    period = f'<span class="chip">{w.day(d1)} – {w.day(d2)} {year}</span>'
    meta = f'<div class="meta">{stamp}{ICON["ticks"]}</div>'
    seen = lambda n: f'<span class="eye">{ICON["eye"]}{compact(n)}</span>'

    def say(key, n=None, **kw):                          # the same plural rules as the first card
        template = x[key]
        if n is not None:
            kw["n"] = w.num(n)
            for word in PLURAL[w.lang]:
                if "{" + word + "}" in template:
                    kw[word] = w.plural(word, n)
        return template.format(**kw)

    def hero(side, label, number, sub, foot="", cap=""):
        tail = ICON["tail"]
        return (f'  <div class="b {side} hero"><div class="lbl">{esc(label)}</div>'
                f'<div class="num" style="font-size:{_fit(number)}px">{esc(number)}</div>'
                f'<div class="sub">{esc(sub)}</div>{cap}'
                f'<div class="ft"><div class="rx">{foot}</div>{meta}</div>{tail}</div>')

    def note(side, icon, title, text):
        return (f'  <div class="b {side} note"><div class="ic">{icon}</div><div><h4>{esc(title)}</h4>'
                f'<p>{esc(text)}</p></div>{ICON["tail"]}</div>')

    def rows(title, sub, items):
        out = [f'  <div class="list"><h3>{esc(title)}</h3><div class="q">{esc(sub)}</div>']
        for i, (name, detail, right, badge, share) in enumerate(items):
            bar = f'<u><s style="width:{max(2, round(100 * share))}%;background:{COLORS[i % len(COLORS)]}"></s></u>' \
                if share is not None else ""
            out.append(f'<div class="row{" f" if i == 0 else ""}"><div class="a" style="background:{COLORS[i % len(COLORS)]}">'
                       f'{esc((name.strip() or "?")[0].upper())}</div><div class="t"><b>{esc(name)}</b>'
                       f'<span>{esc(detail)}</span>{bar}</div><div class="r"><b>{esc(right)}</b>{badge}</div></div>')
        return "".join(out) + "</div>"

    def chips(items):
        return ('  <div class="more push">' + "".join(f'<span class="chip"><em>{e}</em>{esc(t)}</span>' for e, t in items)
                + "</div>") if items else ""

    def tiles(items):
        cells = "".join(f'<div class="tile st"><div class="e">{e}</div><b>{esc(n)}</b><small>{esc(t)}</small></div>'
                        for e, n, t in items[:6])
        return f'  <div class="grid push">{cells}</div>' if cells else ""

    pill = lambda emoji, text: f"<span><em>{emoji}</em>{esc(text)}</span>"
    dot = " "
    parts = [f"  {period}"]

    if kind == "fast":
        f, bk = s["fast"], s["fast"]["by_kind"]
        people, groups = f["top_people"][:4], f["top_groups"][:2]
        meta = f'<div class="meta">{ICON["ticks"]}</div>'          # no times in a fast run: no clock
        name = lambda r, i, k: w.t["kinds"][k] + f" {i + 1}" if private else r["title"]
        chats = sum(v["chats"] for v in bk.values())
        icon, status = "💬", w.num(chats) + " " + w.plural("chat", chats)
        pin = f'💬 <b>{esc(name(people[0], 0, "person"))}</b>, {esc(x["pin_fast"])}' if people else f"💬 <b>{esc(status)}</b>"
        foot = "".join(pill(e, compact(bk[k]["messages"])) for e, k in (("👤", "person"), ("👥", "group"), ("🤖", "bot"))
                       if k in bk) + (pill("✍️", compact(f["posts"])) if f.get("posts") else "")
        parts.append(hero("out", w("sent"), w.num(f["messages"]), w("sent_sub_low", chats=w.num(chats),
                          chat_in=w.plural("chat_in", chats)), foot))
        if people:
            most = people[0]["mine"]
            parts.append(rows(x["fa_people"], x["fa_people_sub"], [
                (name(r, i, "person"), say("fa_theirs", k=w.num(r["theirs"])) if r.get("theirs") else x["fa_mine"],
                 compact(r["mine"]), "", r["mine"] / most) for i, r in enumerate(people)]))
        if groups:
            most = groups[0]["mine"]
            parts.append(rows(x["fa_groups"], x["fa_groups_sub"], [
                (name(r, i, "group"), x["fa_mine"], compact(r["mine"]), "", r["mine"] / most) for i, r in enumerate(groups)]))
        if not s.get("year_known", True):
            kind, parts[0] = "fast_all", ""

    elif kind == "channels":
        ch = s["channels"]
        icon, status = "📢", say("st_channels", ch["followed"])
        top = ch["top"]
        names = [say("a_channel") + f" {i + 1}" if private else c["name"] for i, c in enumerate(top)]
        pin = f'📢 <b>{esc(names[0])}</b>, {esc(x["pin_channels"])}' if top else f"📢 <b>{esc(status)}</b>"
        if ch["read"]:
            share = min(1.0, ch["read"] / ch["posts"]) if ch["posts"] else 0
            cap = (f'<div class="bar2"><s style="width:{max(2, round(100 * share))}%"></s></div>'
                   f'<div class="cap">{esc(say("ch_seen", p=round(100 * share)))}</div>')
            parts.append(hero("in", x["ch_lbl"], w.num(ch["read"]),
                              say("ch_sub", ch["followed"], k=w.num(ch["posts"])), seen(ch["posts"]), cap))
        else:
            parts.append(hero("in", x["channels"].format(year=year), w.num(ch["followed"]),
                              say("ch_sub0", ch["followed"]), seen(ch["posts"]) if ch["posts"] else ""))
        items = []
        for name, c in zip(names, top):
            if c["read"] is not None and c["posts"]:
                left = c["posts"] - c["read"]
                badge = f'<i{"" if left else " class=z"}>{compact(left) if left else "✓"}</i>'
                items.append((name, say("ch_row", a=w.num(c["read"]), b=w.num(c["posts"])),
                              f'{round(100 * c["read"] / c["posts"])}%', badge, c["read"] / c["posts"]))
            else:
                items.append((name, say("ch_row0", b=w.num(c["posts"] or 0)), compact(c["posts"] or 0), "", None))
        parts.append(rows(x["ch_list"], x["ch_list_sub"], items))
        extra = []
        if ch["read"]:
            extra.append(("📚", say("ch_day", k=w.num(max(1, round(ch["read"] / s["span_days"]))))))
            if ch["posts"] > ch["read"]:
                extra.append(("🔔", say("ch_unread", k=compact(ch["posts"] - ch["read"]))))
        parts.append(chips(extra))

    elif kind == "calls":
        ca = s["calls"]
        icon, status = "☎️", say("st_calls", ca["count"])
        pin = f'☎️ <b>{esc(w.span(ca["longest_sec"]))}</b>, {esc(x["pin_calls"])}'
        foot = "".join(pill(e, say(key, k=w.num(ca[field]))) for e, key, field in
                       (("↙️", "ca_in", "incoming"), ("↗️", "ca_out", "outgoing"), ("📵", "ca_missed", "missed"))
                       if ca[field])
        parts.append(hero("out", x["ca_lbl"], w.span(ca["seconds"]),
                          say("ca_sub", ca["count"], dur=w.span(ca["seconds"] // max(1, ca["count"]))), foot))
        when = w.day(ca["longest_day"]) if ca["longest_day"] else ""
        who = ca["longest_with"] if not private else None
        text = say("ca_long_with", dur=w.span(ca["longest_sec"]), name=who, date=when) if who and who != "Call" \
            else say("ca_long_solo", dur=w.span(ca["longest_sec"]), date=when)
        parts.append(note("in", "📞", x["ca_long"], text.rstrip(", ")))
        people = [p for p in ca["people"] if p["name"] != "Call"]
        if people:
            most = people[0]["seconds"] or 1
            parts.append(rows(x["ca_list"], x["ca_list_sub"], [
                (w.t["kinds"]["person"] + f" {i + 1}" if private else p["name"], say("ca_row", p["count"]),
                 w.span(p["seconds"], short=True), "", p["seconds"] / most) for i, p in enumerate(people)]))
        parts.append(tiles([(e, n, x[key]) for e, n, key in (
            ("📅", compact(ca["days"]), "t_call_days"),
            ("⏱️", w.span(ca["seconds"] // max(1, ca["count"]), short=True), "t_call_avg"),
            ("📹", compact(ca["video"]), "t_call_video") if ca["video"] else ("📵", compact(ca["missed"]), "t_call_missed"))
            if n not in ("0", "")]))

    elif kind == "gifts":
        got, sent = s["gifts"]["received"], s["gifts"]["sent"]
        icon, status = "🎁", say("st_gifts", got["count"] + sent["count"])
        main = got if got["count"] else sent
        pin = f'🎁 <b>{compact(main["stars"])}{dot}⭐</b> {esc(x["pin_gifts" if got["count"] else "pin_gifts_out"])}'
        sub = say("gi_sub", k=w.num(main["stars"]))
        if main["collectibles"]:
            sub += ", " + say("gi_rare", k=w.num(main["collectibles"]))
        parts.append(hero("out", x["gi_lbl" if got["count"] else "gi_lbl_out"], w.num(main["count"]), sub,
                          pill("⭐", compact(main["stars"]))))
        tiles = []
        for g in got["list"]:
            emoji = next(e for floor, e in GIFT_EMOJI if g["stars"] >= floor)
            who = (x["someone"] if private else g["from"]) or x["someone"]
            ribbon = f'<span class="rb">{esc(x["gi_tag"])}</span>' if g["collectible"] else ""
            tiles.append(f'<div class="tile">{ribbon}<div class="e">{emoji}</div><span class="s">⭐ {w.num(g["stars"])}</span>'
                         f'<small>{esc(who)}</small></div>')
        if tiles:
            parts.append('  <div class="grid">' + "".join(tiles) + "</div>")
        if got["count"] and sent["count"]:
            to = sent["top"][0] if sent["top"] and not private else None
            parts.append(note("in", "💝", say("gi_sent", sent["count"]),
                              say("gi_sent_sub", k=w.num(sent["stars"]), name=to) if to
                              else say("gi_sent_sub0", k=w.num(sent["stars"]))))
        extra = []
        if got["top"] and not private:
            extra.append(("👑", say("gi_top", name=got["top"][0])))
        if got["count"] and sent["count"]:
            extra.append(("✨", say("gi_net", k=w.num(got["stars"] + sent["stars"]))))
        parts.append(chips(extra))

    elif kind == "bots":
        bo = s["bots"]
        icon, status = "🤖", say("st_bots", bo["count"])
        names = [x["a_bot"] + f" {i + 1}" if private else b["name"] for i, b in enumerate(bo["top"])]
        pin = f'🤖 <b>{esc(names[0])}</b>, {esc(x["pin_bots"])}' if names else f"🤖 <b>{esc(status)}</b>"
        foot = "".join(f'<span class="mono">{esc(c)}<em>×{compact(n)}</em></span>' for c, n in bo["commands"])
        parts.append(hero("out", x["bo_lbl"], w.num(bo["messages"]),
                          say("bo_sub", bo["count"], p=max(1, round(100 * bo["share"]))), foot))
        parts.append(note("in", "🤖", x["bo_list"], x["bo_list_sub"]))
        keys = "".join(f'<span{" class=w" if len(names) % 2 and i == len(names) - 1 else ""}><em>{esc(name)}</em>'
                       f'<b>{compact(b["sent"])}</b></span>' for i, (name, b) in enumerate(zip(names, bo["top"])))
        parts.append(f'  <div class="kb">{keys}</div>')
        if bo["commands"]:
            most = bo["commands"][0][1]
            parts.append(rows(x["bo_cmds"], x["bo_cmds_sub"], [
                (c, say("bo_times", k=w.num(n)), compact(n), "", n / most) for c, n in bo["commands"]]))
        parts.append(tiles([(e, compact(n), x[key]) for e, n, key in (
            ("📅", bo["days"], "t_bot_days"), ("⌨️", bo["command_count"], "t_commands"),
            ("💬", bo["replies"], "t_replies")) if n]))

    else:
        po, so = s["posts"], s["stories"]
        icon, status = "📣", say("st_posts", po["count"])
        best = po["top"]
        pin = f'📣 <b>{compact(best["views"])}</b> {esc(x["pin_posts"])}' if best else f"📣 <b>{esc(status)}</b>"
        where = say("po_in", name=best["chat"]) if best and po["channels"] == 1 and not private \
            else say("po_in_n", po["channels"]) if po["channels"] else ""
        foot = (pill("❤️", compact(po["reactions"])) if po["reactions"] else "") + \
            f'<small>{seen(po["views"])}</small>'
        top_month = max(po["months"]) or 1
        last = dt.date.fromisoformat(d2).month
        cap = ('<div class="mon">' + "".join(f'<i{"" if m < last else " class=un"} style="height:{4 + 46 * n / top_month:.0f}px"></i>'
                                             for m, n in enumerate(po["months"])) + "</div>"
               + '<div class="monl">' + "".join(f"<span>{c}</span>" for c in w.t["initials"]) + "</div>") \
            if po["count"] else ""
        parts.append(hero("in", x["po_lbl"], w.num(po["count"]), where, foot, cap))
        if po["comments"]:
            parts.append(f'  <div class="cm"><span>{esc(say("po_comments", po["comments"]))}</span><span>›</span></div>')
        if best:
            when = w.day(best["date"]) if best["date"] else ""
            text = say("po_best_sub", k=w.num(best["views"]), r=w.num(best["reactions"]), date=when) if best["reactions"] \
                else say("po_best_sub0", k=w.num(best["views"]), date=when)
            parts.append(note("in", "🏆", x["po_best"], text.rstrip(", ")))
        parts.append(tiles([(e, compact(n), x[key]) for e, n, key in (
            ("👀", po["views"], "t_views"), ("📈", po["views"] // max(1, po["count"]), "t_avg"),
            ("❤️", po["reactions"], "t_reactions"), ("↪️", po["forwards"], "t_shares"),
            ("📸", so["count"], "t_stories"), ("✨", so["views"], "t_story_views")) if n]))

    title = x[kind].format(year=year)
    line = f"{esc(handle)}, <b>{esc(status)}</b>" if handle else f"<b>{esc(status)}</b>"
    return _shell(w, theme, title, icon, line, pin, "\n".join(p for p in parts if p), credit, " x", style)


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
                 "--disable-background-networking", "--disable-component-update", "--disable-sync",
                 "--no-first-run", "--disable-default-apps", "--disable-extensions",
                 f"--force-device-scale-factor={scale}", f"--window-size={W},{H}",
                 "--virtual-time-budget=4000", f"--screenshot={Path(png_path).resolve()}", url],
                check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if Path(png_path).is_file():
                return os.path.basename(exe)
        except Exception:
            continue
    return None


# --------------------------------------------------------------------------- dictator

def stats(argv):
    """tg-wrapped stats [FILE]: what a collect run gathered, without drawing anything."""
    path = Path(argv[0] if argv else "~/tg-wrapped/messages-%d-quick.jsonl" % dt.date.today().year).expanduser()
    mine, others, undated, months, chats = 0, 0, 0, collections.Counter(), collections.Counter()
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        n = int(r.get("count") or 1)
        if not r.get("from_me"):
            others += n
            continue
        mine += n
        chats[r.get("chat") or "?"] += n
        if r.get("undated"):
            undated += n
        else:
            months[str(r.get("date"))[:7]] += n
    print(json.dumps({"file": str(path), "sent": mine, "received_read": others, "sent_undated": undated,
                      "sent_by_month": dict(sorted(months.items())), "top_chats": chats.most_common(15)},
                     ensure_ascii=False))
    return 0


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


def _keep(path, value, indent=None):
    """Write JSON whole or not at all. A full disk stops the run with a plain message; what was saved stays."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=indent), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as error:
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"tg-wrapped: could not save {path.name} ({error.strerror or error}). If the VM's disk is "
                         "full, free some space and run the same command again: it goes on from the last save.")


def _pause(seconds):
    """Wait for Telegram. TG_WRAPPED_WAIT scales every wait (the tests set 0); read now, not at import."""
    import time
    time.sleep(seconds * float(os.environ.get("TG_WRAPPED_WAIT") or 1))

def account(root=None):
    """Each Telegram account keeps its own ~/tg-wrapped: on a switch the last account's files go to
    accounts/<id>/ and this one's come back, so no card ever shows another account's counts."""
    import shutil
    root = Path(root or "~/tg-wrapped").expanduser()
    try:
        got = harness("my_profile", timeout=30)
        now = str(_get(got.get("user") if isinstance(got.get("user"), dict) else got, "id", "user_id") or "")
    except Exception:
        return
    mark, prof, shelf = root / ".account", root / "profile.json", root / "accounts"
    was = mark.read_text().strip() if mark.exists() else ""
    if not was and prof.exists():
        was = str(json.loads(prof.read_text(encoding="utf-8") or "{}").get("id") or "")
    if not now or was == now:
        return mark.write_text(now) if now and root.exists() else None
    mine = [p for p in root.iterdir() if p.name != "accounts"] if root.exists() else []
    if mine:
        old = shelf / (was or "unknown")
        old.mkdir(parents=True, exist_ok=True)
        for p in mine:
            shutil.move(str(p), str(old / p.name))
    back = shelf / now
    if back.is_dir():
        for p in list(back.iterdir()):
            shutil.move(str(p), str(root / p.name))
        back.rmdir()
    root.mkdir(parents=True, exist_ok=True)
    mark.write_text(now)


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


def _first(value, test):
    """First dict for which test(dict) holds, searching dicts and lists depth first."""
    if isinstance(value, dict):
        if test(value):
            return value
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            found = _first(item, test) if isinstance(item, (dict, list)) else None
            if found is not None:
                return found
    return None


# --------------------------------------------------------------------------- collecting in dictator
#
# `tg-wrapped collect` gathers the year through Dictator's own Telegram tools and writes the rows
# this script counts. It runs inside the VM, so message text goes from Telegram to a file and never
# passes through the model. The tools' results are read by key name, with several spellings tried
# for each, because their exact shape is not published.

def _get(d, *keys):
    if isinstance(d, dict):
        for k in keys:
            if d.get(k) not in (None, "", [], {}):
                return d[k]
    return None


def _records(result, *prefer):
    """The list of records inside a tool result, whatever it is wrapped in."""
    if isinstance(result, list):
        return [r for r in result if isinstance(r, dict)]
    if isinstance(result, dict):
        for key in prefer:
            if isinstance(result.get(key), list):
                return [r for r in result[key] if isinstance(r, dict)]
        lists = [v for v in result.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
        if lists:
            return max(lists, key=len)
        for value in result.values():
            found = _records(value, *prefer) if isinstance(value, dict) else []
            if found:
                return found
    return []


def _int(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, dict):
        return _int(_get(value, "count", "total", "value", "messages", "amount"))
    text = str(value).strip().replace(",", "").replace(" ", "").replace(" ", "")
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return int(float(text))
    clock_like = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d\d)", text)           # 1:02:03 or 4:05
    if clock_like:
        h, m, sec = (int(x or 0) for x in clock_like.groups())
        return h * 3600 + m * 60 + sec
    return None


def _zone(name):
    if not name:
        return None
    fixed = re.fullmatch(r"(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d\d))?", name.strip())
    if fixed:
        sign = 1 if fixed.group(1) == "+" else -1
        return dt.timezone(sign * dt.timedelta(hours=int(fixed.group(2)), minutes=int(fixed.group(3) or 0)))
    try:
        import zoneinfo
        return zoneinfo.ZoneInfo(name.strip())
    except Exception:
        raise SystemExit(f"Unknown time zone {name!r}. Use a name like Europe/London or an offset like +03:00.")


def _local(value, tz=None):
    """A tool's date (ISO text or unix seconds) as local wall-clock time."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)) or re.fullmatch(r"\d{9,13}", str(value).strip()):
            n = float(value)
            when = dt.datetime.fromtimestamp(n / 1000 if n > 1e11 else n, dt.timezone.utc)
        else:
            text = str(value).strip().replace("Z", "+00:00").replace(" ", "T", 1)
            text = re.sub(r"\.\d+", "", text)
            text = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", text)
            when = dt.datetime.fromisoformat(text)
    except (ValueError, OverflowError, OSError):
        return None
    if when.tzinfo is None:
        return when
    if tz is not None:
        when = when.astimezone(tz)
    elif not when.utcoffset():                           # UTC: show it in the machine's zone
        when = when.astimezone()
    return when.replace(tzinfo=None)                     # an offset of its own: already local


def _chat_kind(chat, me):
    t = str(_get(chat, "type", "kind", "chat_type") or "").lower()
    if str(_get(chat, "id", "chat_id")) in me or "saved" in t or t in ("self", "me"):
        return "saved"
    if "channel" in t or "broadcast" in t:
        return "channel"
    if "bot" in t:
        return "bot"
    if any(word in t for word in ("group", "forum", "communit")):
        return "group"
    return "person" if any(word in t for word in ("user", "person", "private", "contact", "direct", "dm")) else "group"


_MEDIA = (("voice", "voice_message"), ("round", "video_message"), ("video_note", "video_message"),
          ("video note", "video_message"), ("video message", "video_message"), ("sticker", "sticker"),
          ("gif", "animation"), ("animation", "animation"), ("photo", "photo"), ("image", "photo"),
          ("video", "video_file"), ("poll", "poll"), ("audio", "file"), ("music", "file"), ("file", "file"),
          ("document", "file"))


def _media(msg):
    media = _get(msg, "media", "attachment", "attachments", "content")
    if isinstance(media, list):
        media = media[0] if media else None
    info = media if isinstance(media, dict) else {}
    label = _get(info, "type", "kind", "media_type") or (media if isinstance(media, str) else None) \
        or _get(msg, "media_type", "type", "kind") or ""
    label = str(label).lower()
    kind = next((name for word, name in _MEDIA if word in label), None)
    seconds = _int(_get(info, "duration", "seconds", "length") or _get(msg, "duration"))
    if seconds is None and isinstance(media, str):
        stamp = re.search(r"\b(?:\d+:)?\d{1,2}:\d\d\b", media)
        seconds = _int(stamp.group(0)) if stamp else None
    emoji = _get(info, "emoji", "sticker_emoji", "alt") or _get(msg, "sticker_emoji")
    if not emoji and kind == "sticker" and isinstance(media, str):
        found = EMOJI.findall(media)
        emoji = found[0] if found else None
    return kind, seconds or 0, emoji


def _reactions(msg):
    rx = _get(msg, "reactions")
    if isinstance(rx, str):                              # Dictator: "👍 3, ❤️ 1, custom 2, ⭐️ 5"
        rx = [part for part in rx.split(", ") if part.strip()]
    if isinstance(rx, dict):
        rx = _records(rx, "reactions", "items") or [{"emoji": k, "count": v} for k, v in rx.items()
                                                    if isinstance(v, (int, float)) and not isinstance(v, bool)]
    out = []
    for r in rx if isinstance(rx, list) else []:
        if isinstance(r, dict):
            emoji = _get(r, "emoji", "reaction", "emoticon", "value")
            out.append({"emoji": emoji if isinstance(emoji, str) else None,
                        "count": max(1, _int(_get(r, "count", "total", "n")) or 1),
                        "mine": bool(_get(r, "mine", "chosen", "from_me", "by_me", "is_chosen", "you"))})
        elif isinstance(r, str) and r.strip():
            n = re.search(r"\d+", r)
            out.append({"emoji": (EMOJI.findall(r) or [None])[0], "count": int(n.group(0)) if n else 1, "mine": False})
    return out


def _from_me(msg, me):
    flag = _get(msg, "from_me", "out", "outgoing", "is_outgoing", "is_out", "mine")
    if isinstance(flag, bool):
        return flag
    sender = _get(msg, "sender", "from", "author", "sender_id", "from_id", "user")
    if isinstance(sender, dict):
        if isinstance(sender.get("me"), bool):
            return sender["me"]
        sender = _get(sender, "id", "user_id", "username", "name")
    return sender is not None and str(sender).lstrip("@") in me


def _service(msg):
    """A join, a pin, a title change: Dictator gives these as "[service message]", not as a message."""
    return bool(_get(msg, "service", "action", "is_service")) or \
        str(_get(msg, "text", "message") or "").strip() == "[service message]"


def _who(record):
    who = _get(record, "name", "title", "with", "user", "peer", "contact", "sender", "from", "counterparty", "chat")
    if isinstance(who, dict):
        who = _get(who, "name", "title", "first_name", "username")
    return str(who) if who not in (None, "") else ""


def _line_count(path):
    with open(path, encoding="utf-8") as f:
        return sum(1 for _ in f)


CHAT_PAGE = 10           # list_chats page size: 100 stops at the loaded part (100 chats); 10 reaches all
PACK_TOP = 100           # /packtop's maximum: some people have hundreds of popular sets
PACK_MIN_INSTALLS = 100  # a set installed fewer times than this, ever, is not worth three messages


class Collector:
    """One resumable pass over the year. Everything it learns is cached per chat, so a run that hits
    its time limit loses nothing and the next run carries on."""

    def __init__(self, year, out, tz=None, minutes=2.5, coverage=0.8, max_messages=60000, say=None, quick=False,
                 since=None, pack_stats=False):
        import time
        self.year, self.tz, self.quick, self.pack_stats_on = year, tz, quick, pack_stats
        self.out = Path(out).expanduser()
        self.cache = self.out.parent / ".collect" / ((f"{year}-quick" if quick else str(year)) + (f"-{since}" if since else ""))
        self.cache.mkdir(parents=True, exist_ok=True)
        self.clock, self.deadline = time.monotonic, time.monotonic() + minutes * 60
        if quick:                                        # the basic card only: the biggest chats, read in part
            coverage, max_messages = min(coverage, QUICK_COVERAGE), min(max_messages, QUICK_ROWS)
        self.coverage, self.max_messages = coverage, max_messages
        self.warnings, self.shapes, self.calls_made = [], {}, 0
        self.outage, self.failure = 0, None              # calls in a row Telegram did not answer; why the last failed
        self.say = say or (lambda text: print(text, file=sys.stderr, flush=True))
        today = dt.date.today()
        self.last_day = min(today, dt.date(year, 12, 31)).isoformat()
        self.since, self.until = since or f"{year}-01-01", f"{year + 1}-01-01"

    # -- plumbing
    def left(self):
        return self.clock() < self.deadline

    def call(self, tool, **arguments):
        """One tool call. A slow network, a flood wait or a busy Telegram is waited out (up to ~4 min a call);
        an answer that will not change (no such chat, not allowed) comes back as None at once."""
        import time
        import urllib.error
        self.calls_made += 1
        wait = 2
        while True:
            try:
                result = harness(tool, arguments, timeout=75)
                self.outage = 0
                break
            except Exception as error:
                text = str(error)
                flood = re.search(r"FLOOD_WAIT_(\d+)|retry after (\d+)", text, re.I)
                gone = isinstance(error, urllib.error.HTTPError) and error.code < 500 and error.code != 429 or \
                    isinstance(getattr(error, "reason", error), ConnectionRefusedError)   # no Dictator here at all
                passing = flood or (isinstance(error, OSError) and not gone) or re.search(
                    r"time ?out|timed out|temporar|network|connection|unavailable|too many|busy|internal", text, re.I)
                if not passing or wait > 128 or not self.left():
                    self.shapes.setdefault(tool + " error", text[:160])
                    self.failure = "later" if passing or self.failure == "later" else "never"   # never: a chat gone
                    self.outage += bool(passing and wait > 128)  # cut short by the clock is not the network
                    if self.outage >= 3:
                        raise SystemExit("tg-wrapped: Telegram has not answered for over ten minutes (the network?). "
                                         "Everything counted so far is saved: run the same command again later.")
                    return None
                _pause(min(int(next(g for g in flood.groups() if g)) + 1, 300) if flood else wait)
                wait *= 2
        self.shapes.setdefault(tool + (" by " + arguments["by"] if arguments.get("by") else ""), _shape(result))
        return result

    def when(self, value):
        text = str(value).strip()
        if isinstance(value, (int, float)) or text.isdigit() or text.endswith(("Z", "+00:00", "+0000")):
            if not getattr(self, "utc_source", False):   # times arrive in UTC, not in the user's zone
                self.utc_source = True
                self.save("utc.json", True)
        return _local(value, self.tz)

    def shift(self, talk, counts, done_ids):
        """Hours to add to UTC times so they match the user's days, per month (summer time).

        read_messages with date=D returns the newest message before midnight at the end of D on the
        user's Mac. Against the UTC times of the messages around it, that midnight pins the offset:
        a few probes per month in the chats read in full, no time zone asked."""
        if self.tz is not None or not (getattr(self, "utc_source", False) or self.load("utc.json")):
            return {}
        cached = self.load("offset.json")
        if cached:
            return {("all" if k == "all" else int(k)): v for k, v in cached.items()}
        stamps = {}                                      # chat -> sorted UTC times, chats read whole only
        for chat in talk:
            known = counts.get(str(chat["id"])) or {}
            path = self.cache / f"full_{chat['id']}.jsonl"
            if chat["id"] in done_ids and path.exists() and not known.get("mine_only"):
                times = sorted(dt.datetime.fromisoformat(json.loads(line)["date"])
                               for line in path.read_text(encoding="utf-8").splitlines())
                if len(times) >= 20:
                    stamps[chat["id"]] = times
        import bisect

        def before(times, instant):                      # the newest message before an instant
            k = bisect.bisect_left(times, instant)
            return times[k - 1] if k else None

        by_month = {}
        for month in sorted({t.month for times in stamps.values() for t in times}):
            alive = [h / 2 for h in range(-24, 29)]      # every offset, in half hours
            tried, probes = set(), 0
            while len(alive) > 1 and probes < 10 and self.left():
                best = None                              # the probe whose answer splits the offsets most
                for cid, times in stamps.items():
                    for day in sorted({t.date() for t in times if t.month == month}):
                        if (cid, day) in tried:
                            continue
                        midnight = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), times[0].tzinfo)
                        guess = collections.Counter(before(times, midnight - dt.timedelta(hours=h)) for h in alive)
                        split = len(alive) - max(guess.values())
                        if split and (best is None or split > best[0]):
                            best = (split, cid, day, midnight)
                if best is None:
                    break
                _split, cid, day, midnight = best
                tried.add((cid, day))
                probes += 1
                got = self.call("read_messages", chat=cid, date=day.isoformat(), limit=1)
                msgs = _records(got, "messages", "results", "items") if got is not None else []
                last = max((self.when(_get(m, "date", "time")) for m in msgs if _get(m, "date", "time")), default=None)
                times = stamps[cid]
                if last is not None and last.tzinfo is None and times[0].tzinfo is not None:
                    last = last.replace(tzinfo=times[0].tzinfo)
                if last is not None and last not in times:   # a message not read (a service one): no verdict
                    continue
                alive = [h for h in alive if before(times, midnight - dt.timedelta(hours=h)) == last]
            if len(alive) >= 1 and probes:
                whole = [h for h in alive if h == int(h)] or alive
                by_month[month] = min(whole, key=abs)
        if not by_month:
            return {}
        overall = collections.Counter(by_month.values()).most_common(1)[0][0]
        hours = {"all": overall, **{m: h for m, h in by_month.items() if h != overall}}
        self.save("offset.json", {str(k): v for k, v in hours.items()})
        return hours

    def warn(self, text):
        if text not in self.warnings:
            self.warnings.append(text)

    def load(self, name):
        path = self.cache / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def save(self, name, value):
        _keep(self.cache / name, value)

    # -- who and where
    def profile(self):
        got = self.load("profile.json")
        if got:
            return got
        mine = self.call("my_profile")
        if not isinstance(mine, dict):
            raise SystemExit("Dictator's Telegram tools did not answer (" + str(self.shapes.get("my_profile error"))
                             + "). This command runs inside Dictator's VM, with Telegram connected.")
        user = mine.get("user") if isinstance(mine.get("user"), dict) else mine
        name = " ".join(str(x) for x in (_get(user, "first_name"), _get(user, "last_name")) if x) or _get(user, "name")
        got = {"id": _get(user, "id", "user_id"), "username": str(_get(user, "username") or "").lstrip("@"),
               "name": name or "", "avatar": None}
        photo = self.call("profile_photo")
        path = _first_path(photo)
        if path:
            got["avatar"] = path
        self.save("profile.json", got)
        return got

    def listing(self, **arguments):
        """One whole chat list, page by page (list_chats with cursor). Falls back to one page of 100.

        Small pages: a page of 100 ends where the client stopped loading and says done, while pages of 10
        give Telegram time to load the next part of the list, so the list keeps going (100 vs 197 chats
        on a test account)."""
        pages, cursor = [], "start"
        for _page in range(1000):
            if not self.left():
                break
            result = self.call("list_chats", limit=CHAT_PAGE, cursor=cursor, **arguments)
            if result is None:
                break
            pages.append(result)
            cursor = _get(result, "next_cursor") if isinstance(result, dict) else None
            if not cursor or (isinstance(result, dict) and result.get("done")):
                break
            if isinstance(result, dict) and result.get("note") and "still loading" in str(result["note"]):
                import time
                time.sleep(2)
        return pages or [self.call("list_chats", limit=100, **arguments)]

    def chats(self, me):
        """Every chat the account has, with the day of its last message. Shared by all years and both
        modes, and refreshed after six hours."""
        import time
        shared = self.cache.parent / "chats-3.json"            # -3: remembers how far back the list reaches
        # A list Telegram cut short is kept only briefly, so the next run scrolls it in again. A list scrolled
        # only down to this year's start serves this year and later ones, never an earlier year.
        keep = 6 * 3600 if (self.cache.parent / "chats-3.complete").exists() else 10 * 60
        if shared.exists() and time.time() - shared.stat().st_mtime < keep:
            got = json.loads(shared.read_text(encoding="utf-8"))
            if got.get("chats") and got.get("reach", "9999") <= self.since:
                return got["chats"]
        self.reach = "0000"
        found = {}
        main = self.listing()
        # Telegram pages only the chats it has loaded: a main list ending on a round hundred was cut there.
        # Scrolling its chat list to the bottom loads the rest.
        shown = sum(len(_records(page, "chats", "items")) for page in main)
        # Small list_chats pages reach the whole list (CHAT_PAGE), so the chat list on screen is never
        # scrolled: that drove the user's Telegram window while they used it.
        lists = main + self.listing(archived=True)
        complete = not (shown and shown % 100 == 0 and shown <= 100)
        self.save("paged.json", complete)
        mark = self.cache.parent / "chats-3.complete"
        mark.touch() if complete else mark.unlink(missing_ok=True)
        if True:                                         # folders hold chats the main list may not have loaded
            for folder in _records(self.call("list_folders"), "folders"):
                ref = _get(folder, "id", "title", "name")
                if ref is not None:
                    lists.append(self.call("list_chats", limit=100, folder=str(ref)))
        # list_chats pages only the chats this client has loaded (often ~100 plus folders). Telegram's own
        # server lists reach further: every contact (a private chat to look in) and the groups and channels
        # the account has gone quiet in. Their last message is unknown, so every year looks in them.
        # list_contacts returns at most 500 and has no cursor; its query matches names and usernames, so past
        # 500 the rest come in by one letter or digit at a time (2026-12-17: 50 contacts with 5k messages lost).
        seen, total = set(), None
        for query in [None, *"aeiouyнаоеиктсрлвмдп", *"bcdfghjklmnpqrstvwxzбгжзйфхцчшщъыьэюяё", *"0123456789_. "]:
            got = self.call("list_contacts", limit=500, **({"query": query} if query else {}))
            rows = [c for c in _records(got, "contacts", "users", "items") if isinstance(c, dict)]
            total = _int(_get(got, "total")) if isinstance(got, dict) and total is None else total
            lists.append({"chats": [dict(c, type=c.get("type") or "private", last_message=None) for c in rows]})
            seen.update(str(_get(c, "id", "chat_id")) for c in rows)
            if not total or len(seen) >= total or (query is None and len(rows) < 500):
                break
        # last_active is the account's own last activity there: no outgoing message is newer.
        lists.append({"chats": [dict(c, last_message=c.get("last_active")) for c in
                                _records(self.call("inactive_chats"), "chats", "items") if isinstance(c, dict)]})
        for listing in lists:
            for chat in _records(listing, "chats", "items"):
                cid = _get(chat, "id", "chat_id")
                if cid is None or str(cid) in found:
                    continue
                last = _get(chat, "last_message", "last_message_date", "last_date")
                last = _get(last, "date", "time") if isinstance(last, dict) else last
                found[str(cid)] = {"id": cid, "title": str(_get(chat, "title", "name") or "Unknown"),
                                   "kind": _chat_kind(chat, me), "unread": _int(_get(chat, "unread", "unread_count")) or 0,
                                   "last": _local(last).date().isoformat() if last and _local(last) else None}
        if not found:
            raise SystemExit("list_chats returned no chats. Run tools/probe.py to see what the tools return, "
                             "then follow references/collect.md by hand.")
        got = list(found.values())
        shared.write_text(json.dumps({"reach": self.reach, "chats": got}, ensure_ascii=False), encoding="utf-8")
        return got

    def in_year(self, chats):
        """Chats that can hold a message from this year: a chat whose last message is older cannot."""
        return [c for c in chats if not c.get("last") or c["last"] >= self.since]

    # -- counting without reading
    def total(self, **arguments):
        result = self.call("message_counts", **arguments)
        if result is None:
            return None
        return _int(result) if not isinstance(result, dict) else _int(_get(result, "count", "total", "matches", "messages"))

    def by_period(self, by, **arguments):
        result = self.call("message_counts", by=by, **arguments)
        out = {}
        for rec in _records(result, "periods", "days", "months", "counts", "buckets", "by_" + by):
            day = _get(rec, "date", "day", "period", "start", "since", "from", "month")
            n = _int(_get(rec, "count", "total", "messages"))
            if day is not None and n:
                out[str(day)[:10]] = out.get(str(day)[:10], 0) + n
        if not out and isinstance(result, dict):          # {"2026-03-01": 12, ...}, possibly one level down
            for value in [result] + [v for v in result.values() if isinstance(v, dict)]:
                for key, n in value.items():
                    if re.match(r"\d{4}-\d\d", str(key)) and _int(n):
                        out[str(key)[:10]] = _int(n)
        return out

    def dateless(self, chat, me_ref, mine):
        """True when Telegram answers this chat's counts without its dates: in private chats its search
        gives the whole history's total for any range that holds a message, and 0 for the rest."""
        if not mine or mine < 30:
            return False
        if self.total(chat=chat["id"], **{"from": me_ref}) != mine:
            return False
        # Months that hold the user's messages all answer with the same total when the dates are ignored.
        months = self.by_period("month", chat=chat["id"], since=self.since, until=self.until, **{"from": me_ref})
        counts = [n for n in months.values() if n]
        return len(counts) >= 2 and len(set(counts)) == 1 and counts[0] == mine

    def newest_id(self, chat_id, day):
        msgs = _records(self.call("read_messages", chat=chat_id, date=day, limit=1), "messages", "items")
        return max((_int(_get(m, "id", "message_id")) or 0 for m in msgs), default=None)

    def id_span(self, chat_id):
        """How many message ids a channel or supergroup handed out this year: an upper bound on its posts."""
        last = self.newest_id(chat_id, self.last_day)
        return max(0, last - (self.newest_id(chat_id, f"{self.year - 1}-12-31") or 0)) if last else None

    # -- reading a chat in full
    def pages(self, chat_id, limit=None, before=None, give_up=True):
        """Messages of the year, newest page first, as (page, cursor): page is a list of (when, message)
        and cursor is where the next page starts. When time runs out it yields (None, cursor) and stops."""
        arguments = {"chat": chat_id, "limit": 100, "before": before} if before else \
            {"chat": chat_id, "limit": 100, "date": self.last_day}
        seen, n = set(), 0
        while True:
            if not self.left():
                yield None, arguments.get("before")
                return
            result, tries = None, 0
            while tries < 7:                             # Telegram loads older history from its servers: ~2 min
                result = self.call("read_messages", **arguments)
                if isinstance(result, (dict, list)) and (_records(result, "messages", "items") or
                                                         not _get(result if isinstance(result, dict) else {}, "older_not_loaded")):
                    break
                tries += 1
                import time
                _pause(min(2 ** tries, 60))
            if result is None or (isinstance(result, dict) and result.get("older_not_loaded")
                                  and not _records(result, "messages", "items")):
                # not loaded yet: not the start of the chat. Keep the place; a later run tries again,
                # and after a few runs the chat is taken as far as it loaded, with a warning
                if not give_up:                          # the caller keeps the place and never cuts it short
                    yield None, arguments.get("before")
                    return
                misses = self.load("unloaded.json") or {}
                key = str(chat_id)
                misses[key] = misses.get(key, 0) + 1
                self.save("unloaded.json", misses)
                if misses[key] < 4:
                    yield None, arguments.get("before")
                    return
                self.warn(f"Telegram did not load the older history of one chat (id {chat_id}): it may count short")
                return
            msgs = _records(result, "messages", "items")
            ids = [_int(_get(m, "id", "message_id")) for m in msgs]
            fresh = [(m, i) for m, i in zip(msgs, ids) if i is None or i not in seen]
            if not fresh:
                return
            seen.update(i for i in ids if i is not None)
            page, oldest = [], None
            for m, _i in fresh:
                when = self.when(_get(m, "date", "time", "timestamp", "sent_at"))
                if when is None:
                    continue
                oldest = when if oldest is None or when < oldest else oldest
                if when.year == self.year and when.date().isoformat() >= self.since:
                    page.append((when, m))
            n += len(page)
            before = _get(result, "next_before") if isinstance(result, dict) else None
            known = [i for i in ids if i is not None]
            before = before if before is not None else (min(known) if known else None)
            yield page, before
            if before is None or oldest is None or oldest.date().isoformat() < self.since or (limit and n >= limit):
                return
            arguments = {"chat": chat_id, "limit": 100, "before": before}

    def read_chat(self, chat, me, limit=None):
        """Every message of the year in one chat as rows; False if time ran out first.

        A chat too long for one run is kept as far as it got and picked up from there next time.
        With limit, only that many of the newest messages are read (quick mode)."""
        state = self.load(f"part_{chat['id']}.json") or {}
        part = self.cache / f"part_{chat['id']}.jsonl"
        rows = [json.loads(line) for line in part.read_text(encoding="utf-8").splitlines()] \
            if state.get("before") and part.exists() else []
        cap = max(100, limit - len(rows)) if limit else None
        for page, cursor in self.pages(chat["id"], limit=cap, before=state.get("before") if rows else None):
            if page is None:
                part.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
                self.save(f"part_{chat['id']}.json", {"before": cursor})
                return False
            for when, m in page:
                if _service(m):
                    continue
                rows.append(self.row(chat, when, m, me))
        rows.sort(key=lambda r: r["date"])
        path = self.cache / f"full_{chat['id']}.jsonl"
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        for name in (part, self.cache / f"part_{chat['id']}.json"):
            if name.exists():
                name.unlink()
        return True

    def row(self, chat, when, m, me):
        kind, seconds, emoji = _media(m)
        row = {"date": when.isoformat(timespec="seconds"), "chat": chat["title"], "chat_id": chat["id"],
               "chat_type": chat["kind"], "from_me": _from_me(m, me)}
        text = _get(m, "text", "caption", "message")
        if isinstance(text, str):
            row["text"] = text
        if kind:
            row["media"] = kind
        if seconds:
            row["duration"] = seconds
        if emoji:
            row["sticker_emoji"] = emoji
        for key, names in (("forwarded", ("forwarded", "forward", "forwarded_from", "forward_from", "fwd_from")),
                           ("edited", ("edited", "edit_date", "edited_at")),
                           ("reply", ("reply_to", "reply", "reply_to_message_id", "replies_to"))):
            if _get(m, *names):
                row[key] = True
        rx = _reactions(m)
        if rx:
            row["reactions"] = rx
        return row

    def read_mine(self, chat, me, me_ref):
        """The user's own messages in a group, every one of them, through Telegram's search by sender:
        real messages with their times, a month at a time (search pages stop at 1000), no totals trusted.
        False if time ran out; the months done are kept."""
        state = self.load(f"mine_{chat['id']}.json") or {"done": [], "rows": []}
        start = dt.date.fromisoformat(self.since)
        end = min(dt.date.fromisoformat(self.last_day) + dt.timedelta(days=2), dt.date(self.year + 1, 1, 1))
        windows, day = [], start
        while day < end:
            nxt = min(dt.date(day.year + (day.month == 12), day.month % 12 + 1, 1), end)
            windows.append((day.isoformat(), nxt.isoformat()))
            day = nxt
        while windows:
            since, until = windows.pop(0)
            if f"{since}/{until}" in state["done"]:
                continue
            if not self.left():
                self.save(f"mine_{chat['id']}.json", state)
                return False
            got, offset, capped, short = [], 0, False, 0
            while True:
                result = self.call("search_messages", chat=chat["id"], **{"from": me_ref}, since=since, until=until,
                                   limit=50, offset=offset)
                if not isinstance(result, dict):
                    self.save(f"mine_{chat['id']}.json", state)
                    return False
                page = result.get("results") or []
                got += page
                if result.get("more") and result.get("next_offset"):
                    offset = result["next_offset"]
                    continue
                capped = bool(result.get("more"))
                # Dictator stops a page early when its scan or time runs out: that is not the end
                if not capped and result.get("paging_note") and page and short < 20:
                    short += 1
                    offset += len(page)
                    continue
                break
            a, b = dt.date.fromisoformat(since), dt.date.fromisoformat(until)
            if capped and (b - a).days > 1:              # over 1000 in the window: halve it
                mid = (a + (b - a) / 2).isoformat()
                windows[:0] = [(since, mid), (mid, until)]
                continue
            if capped:
                self.warn(f"over 1000 messages of yours in {chat['title']} on {since}: the rest of that day is not counted")
            for m in got:
                when = self.when(_get(m, "date", "time", "timestamp"))
                if when and when.year == self.year and when.date().isoformat() >= self.since and \
                        not _service(m) and _from_me(m, me):
                    # a linked channel's posts come up under its owner too, but outgoing is false on them
                    row = self.row(chat, when, m, me)
                    state["rows"].append([_get(m, "id", "message_id"), row])
            state["done"].append(f"{since}/{until}")
            self.save(f"mine_{chat['id']}.json", state)
        # one row per message id: an album's parts share their second and their text
        by_id = {}
        for n, (mid, row) in enumerate(state["rows"]):
            by_id[mid if mid is not None else ("?", n)] = row
        rows = sorted(by_id.values(), key=lambda r: r["date"])
        (self.cache / f"full_{chat['id']}.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        self.save(f"count2_{chat['id']}.json", {"sent": len(rows), "days": {}, "others": None, "mine_only": True})
        return True

    # -- the rest of Telegram
    def small_extras(self):
        if self.load("extras-2.json") is not None:
            return
        rows = []
        calls = self.call("recent_calls", limit=100) or self.call("recent_calls")
        for c in _records(calls, "calls", "items"):
            when = self.when(_get(c, "date", "time", "timestamp", "started_at"))
            seconds = _int(_get(c, "duration", "seconds", "duration_seconds", "length")) or 0
            words = " ".join(str(v) for v in c.values() if isinstance(v, (str, bool, int))).lower()
            words += " " + " ".join(k for k, v in c.items() if v is True)
            if when and when.year == self.year:
                row = {"date": when.isoformat(timespec="seconds"), "chat": _who(c) or "Call", "chat_type": "person",
                       "call_duration": seconds, "video": "video" in words}
                if "outgoing" in words or "incoming" in words:
                    row["direction"] = "out" if "outgoing" in words else "in"
                if not seconds:
                    row["missed"] = "missed" in words or "busy" in words
                    if not row["missed"]:
                        continue
                rows.append(row)
        for g in _records(self.call("profile_gifts", limit=50), "gifts", "items"):
            when = self.when(_get(g, "date", "time", "received_at"))
            if when and when.year == self.year:
                label = " ".join(str(_get(g, key) or "") for key in ("type", "kind", "link")).lower()
                rows.append({"gift": "received", "date": when.date().isoformat(),
                             "stars": _int(_get(g, "stars", "stars_value", "value", "price", "star_count")) or 0,
                             "from": _who({k: g.get(k) for k in ("sender", "from", "user")}),
                             "collectible": bool(_get(g, "collectible", "unique", "nft")) or "collectible" in label
                             or "unique" in label or "t.me/nft" in label})
        offset = 0
        for _page in range(30):
            page = self.call("stars_history", direction="all", from_date=self.since,
                             until_date=f"{self.year}-12-31", limit=100, offset=offset)
            for t in _records(page, "transactions", "items"):
                when = self.when(_get(t, "date", "time"))
                if not when or when.year != self.year:
                    continue
                kind = str(_get(t, "kind", "type") or "other").lower()
                amount = _int(_get(t, "amount", "stars")) or 0
                rows.append({"stars_tx": kind, "amount": amount, "date": when.date().isoformat(), "with": _who(t)})
                if "gift" in kind and amount < 0:
                    rows.append({"gift": "sent", "date": when.date().isoformat(), "stars": -amount, "to": _who(t)})
            offset = _get(page, "next_offset") if isinstance(page, dict) else None
            if not offset or not _get(page, "more"):
                break
        for st in _records(self.call("story_archive", limit=100), "stories", "items"):
            when = self.when(_get(st, "date", "time", "posted_at"))
            if when and when.year == self.year:
                rows.append({"story": True, "date": when.date().isoformat(), "views": _int(_get(st, "views")) or 0,
                             "reactions": _int(_get(st, "reactions")) or 0})
        self.save("extras-2.json", rows)

    def pack_stats(self):
        """Usage of the user's own sticker and emoji sets, from @Stickers: /packstats, the set, then the
        year. It sends three messages per set to @Stickers, so it runs only when asked (--pack-stats)."""
        done = self.load("packs.json") or {"rows": [], "sets": []}
        import time
        shared = self.cache.parent / "sticker-sets.json"    # one listing a day for every year and run
        if shared.exists() and time.time() - shared.stat().st_mtime < 86400:
            listed = json.loads(shared.read_text(encoding="utf-8"))
        else:
            listed = self.call("my_sticker_sets", action="list")
            if listed is None:
                return True
            shared.write_text(json.dumps(listed, ensure_ascii=False), encoding="utf-8")
        sets = _records(listed, "sets", "items")
        # Only the user's top sets: @Stickers ranks them itself (/packtop), so a few messages, not three per set.
        if "ranked" not in done:
            ranked = self.ask_stickers([f"/packtop {PACK_TOP}"], "#1")
            done["ranked"] = [t.strip() for t in re.findall(r"^#\d+\s+(.+)$", ranked or "", re.M)]
            self.save("packs.json", done)
        if done["ranked"]:
            by_title = {(_get(st, "title") or "").strip(): st for st in sets}
            sets = [by_title[t] for t in done["ranked"] if t in by_title]
        else:                                   # no ranking: only a handful, not every set
            sets = sets[:10]
        for st in sets:
            short = _get(st, "short_name", "name")
            if not short or short in done["sets"]:
                continue
            if re.search(r"_by_\w+bot$", short, re.I):   # made through another bot: @Stickers has no stats for it
                continue
            if not self.left():
                self.save("packs.json", done)
                return False
            if done.get("small", 0) >= 3:      # the ranking went below the threshold three times running: stop
                break
            total = self.ask_stickers(["/packstats", short], "Total usage")
            if total is None:
                self.warn(f"@Stickers gave no numbers for the set {short}")
                done["sets"].append(short)
                continue

            def num(text, label):
                hit = re.search(label + r":\s*([\d,\s]+)", text or "")
                return int(re.sub(r"\D", "", hit.group(1))) if hit and re.sub(r"\D", "", hit.group(1)) else 0
            if num(total, "Total installed") < PACK_MIN_INSTALLS:
                done["small"] = done.get("small", 0) + 1
                done["sets"].append(short)
                self.save("packs.json", done)
                continue
            done["small"] = 0
            year = self.ask_stickers([str(self.year)], str(self.year))
            done["rows"].append({"pack": _get(st, "title") or short, "kind": _get(st, "kind") or "stickers",
                                 "stickers": _int(_get(st, "stickers", "count")) or 0,
                                 "usage": num(year, "Usage"), "installed": num(year, "Installed"),
                                 "removed": num(year, "Removed"), "total_usage": num(total, "Total usage"),
                                 "total_installed": num(total, "Total installed"),
                                 "date": f"{self.year}-12-31"})
            done["sets"].append(short)
            self.save("packs.json", done)
        self.save("packs.json", done)
        return True

    def ask_stickers(self, texts, wanted):
        """Send texts to @Stickers one by one; return the bot's answer to the last one if it contains wanted.
        Only replies newer than the newest message before sending count, so an old answer is never reused."""
        import time
        def newest():
            got = _records(self.call("read_messages", chat="@Stickers", limit=10), "messages", "items")
            return max([_int(_get(m, "id", "message_id")) or 0 for m in got] or [0]), got
        reply = None
        for text in texts:
            before, _ = newest()
            if self.call("send_message", chat="@Stickers", text=text) is None:
                return None
            reply = None
            for _ in range(15):
                time.sleep(1.5)
                _top_id, got = newest()
                later = [m for m in got if not _get(m, "outgoing") and (_int(_get(m, "id", "message_id")) or 0) > before]
                if later:                        # a long answer (/packtop 100) comes as several messages
                    time.sleep(2)
                    _top_id, got = newest()
                    later = [m for m in got if not _get(m, "outgoing") and (_int(_get(m, "id", "message_id")) or 0) > before]
                    later.sort(key=lambda m: _int(_get(m, "id", "message_id")) or 0)
                    reply = "\n".join(str(_get(m, "text") or "") for m in later)
                    break
            if reply is None:
                return None
        return reply if wanted.lower() in reply.lower() else None

    def channel(self, chat, own_only=False):
        """A followed channel: posts this year and how many are still unread. An own channel: its posts."""
        name = f"channel2_{chat['id']}.json"
        if self.load(name) is not None:
            return True
        if self.call("admin_log", chat=chat["id"], limit=1) is not None:          # the user runs this channel
            rows = []
            for page, _cursor in self.pages(chat["id"], limit=3000):
                if page is None:
                    return False
                for when, m in page:
                    if _get(m, "service", "action", "is_service") or _service(m):
                        continue
                    if _get(m, "outgoing", "out", "from_me") is False:   # an admin's channel: only your own posts
                        continue
                    rows.append({"post": chat["title"], "date": when.isoformat(timespec="seconds"),
                                 "views": _int(_get(m, "views")) or 0, "forwards": _int(_get(m, "forwards", "shares")) or 0,
                                 "comments": _int(_get(m, "comments", "comment_count", "replies")) or 0,
                                 "reactions": sum(r["count"] for r in _reactions(m))})
            self.save(name, rows)
            return True

        if own_only:                                     # quick mode leaves followed channels out
            self.save(name, [])
            return True
        row = {"channel": chat["title"], "unread": chat["unread"]}
        span = self.id_span(chat["id"])
        if span is not None:
            counted = self.total(chat=chat["id"], since=self.since, until=self.until) if span else 0
            row["posts"] = min(span, counted) if counted is not None else span
        self.save(name, [row])
        return True

    # -- the whole run
    def run(self):
        me_info = self.profile()
        me = {str(x).lstrip("@") for x in (me_info["id"], me_info["username"], me_info["name"], "me") if x}
        me_ref = me_info["id"] if me_info["id"] is not None else (me_info["username"] or "me")
        self.me_ref = me_ref
        everything = self.chats(me)
        chats = self.in_year(everything)
        talk = [c for c in chats if c["kind"] != "channel"]
        channels = [c for c in chats if c["kind"] == "channel"]   # quick mode: only the user's own
        self.say(f"{len(chats)} of {len(everything)} chats were active in {self.year}, "
                 f"{sum(c['kind'] == 'channel' for c in chats)} of them channels")

        todo = {"counting": 0, "channels": 0, "reading": 0}
        counts = {}
        for chat in talk:                                # 1. exact counts from real messages only
            counts[str(chat["id"])] = self.load(f"count2_{chat['id']}.json") or \
                {"sent": None, "days": {}, "others": None, "dateless": True}
        if self.quick:                                   # groups: the user's own messages by search, not read whole
            for chat in talk:
                if chat["kind"] in ("person", "bot", "saved") or (self.cache / f"full_{chat['id']}.jsonl").exists():
                    continue
                if not self.read_mine(chat, me, me_ref):
                    todo["counting"] += 1
                    break
                counts[str(chat["id"])] = self.load(f"count2_{chat['id']}.json")
                self.say(f"searched group {chat['title']}: {counts[str(chat['id'])]['sent']} of yours")
        if self.left():
            self.small_extras()                          # 2. calls, gifts, stories
        for chat in channels:                            # 3. channels read, own posts
            if not self.left() or not self.channel(chat, own_only=self.quick):
                todo["channels"] += 1

        # 4. full reads, biggest chats first, until enough of the year is covered
        sized = sorted(talk, key=lambda c: -((counts.get(str(c["id"])) or {}).get("sent") or 0))
        unknown = [c for c in talk if str(c["id"]) in counts and counts[str(c["id"])]["sent"] is None]
        sent_total = sum((c.get("sent") or 0) for c in counts.values())
        done_ids = {c["id"] for c in talk if (self.cache / f"full_{c['id']}.jsonl").exists()}

        def covered():
            return sum((counts.get(str(i)) or {}).get("sent") or 0 for i in done_ids)

        for chat in talk:                                # read in an earlier run: count what was read
            known = counts.get(str(chat["id"]))
            if chat["id"] in done_ids and known and known.get("dateless") and known["sent"] is None:
                sent_total += self.count_read(chat, known)
        read_rows = sum(_line_count(self.cache / f"full_{i}.jsonl")
                        for i in done_ids) if self.quick else 0
        for chat in unknown + [c for c in sized if c not in unknown]:
            known = counts.get(str(chat["id"]))
            if chat["id"] in done_ids or known is None or known["sent"] == 0:
                continue
            enough = sent_total and covered() >= self.coverage * sent_total
            if known["sent"] is not None and (self.quick or enough or read_rows >= self.max_messages):
                continue                                 # counted exactly; quick mode reads only what it must
            limit = self.max_messages - read_rows if self.quick else None
            if known.get("dateless"):                    # no count to trust: read it all, however long
                limit = None
            if not self.left() or not self.read_chat(chat, me, limit=limit):
                todo["reading"] += 1
                break
            done_ids.add(chat["id"])
            if known.get("dateless"):
                sent_total += self.count_read(chat, known)
            if self.quick:
                read_rows += _line_count(self.cache / f"full_{chat['id']}.jsonl")
            else:
                read_rows += (known["sent"] or 0) + (known["others"] or 0)
            self.say(f"read {chat['kind']} chat {len(done_ids)}: {covered()} of {sent_total} messages covered")
        # 5. @Stickers' numbers for the user's own sets: last, since each message waits for the user's approval
        if self.pack_stats_on and not todo["reading"] and self.left():
            if not self.pack_stats():
                todo["channels"] += 1

        return self.assemble(me_info, talk, channels, counts, done_ids, todo)

    def count_read(self, chat, known):
        """A chat whose counts Telegram can't give: what it holds, from its messages as read."""
        rows = [json.loads(line) for line in
                (self.cache / f"full_{chat['id']}.jsonl").read_text(encoding="utf-8").splitlines()]
        known["sent"] = sum(1 for r in rows if r.get("from_me"))
        known["others"] = len(rows) - known["sent"]
        known["days"] = dict(collections.Counter(r["date"][:10] for r in rows if r.get("from_me")))
        self.save(f"count2_{chat['id']}.json", known)
        return known["sent"]

    def assemble(self, me_info, talk, channels, counts, done_ids, todo):
        lines, sent, detailed = [], 0, 0
        hours = self.shift(talk, counts, done_ids)
        moved = bool(hours) and any(hours.values())

        def local(text):
            """Rows written in UTC, moved to the user's clock."""
            if not moved:
                return text if text.endswith("\n") or not text else text + "\n"
            out = []
            for line in text.splitlines():
                row = json.loads(line)
                if "T" in str(row.get("date")):
                    t = dt.datetime.fromisoformat(row["date"])
                    t += dt.timedelta(hours=hours.get((t + dt.timedelta(hours=hours["all"])).month, hours["all"]))
                    row["date"] = t.isoformat(timespec="seconds")
                out.append(json.dumps(row, ensure_ascii=False))
            return "\n".join(out) + "\n" if out else ""
        for chat in talk:
            known = counts.get(str(chat["id"]))
            full = self.cache / f"full_{chat['id']}.jsonl"
            if chat["id"] in done_ids and full.exists():
                text = local(full.read_text(encoding="utf-8"))
                lines.append(text)
                mine = text.count('"from_me": true')
                sent += mine
                detailed += mine
                rest = ((known or {}).get("sent") or 0) - mine
                if self.quick and rest > 0:                # read only in part: the rest of the year as a total
                    lines.append(json.dumps({"chat": chat["title"], "chat_id": chat["id"], "chat_type": chat["kind"],
                                             "date": self.since, "from_me": True, "count": rest, "undated": True},
                                            ensure_ascii=False) + "\n")
                    sent += rest
                continue
            if not known or not known["sent"]:
                if known and known["sent"] is None:
                    self.warn("message_counts gave no number for some chats; they are left out until they are read")
                continue
            base = {"chat": chat["title"], "chat_id": chat["id"], "chat_type": chat["kind"]}
            if self.quick:                               # counted, not read: a total with no days
                lines.append(json.dumps(dict(base, date=self.since, from_me=True, count=known["sent"], undated=True),
                                        ensure_ascii=False) + "\n")
                sent += known["sent"]
                continue
            if known["days"]:
                for day, n in sorted(known["days"].items()):
                    lines.append(json.dumps(dict(base, date=day, from_me=True, count=n), ensure_ascii=False) + "\n")
                sent += sum(known["days"].values())
            else:
                self.warn("no day-by-day counts for some chats; their messages are left out until they are read")
                continue
            if known["others"]:
                first = min(known["days"])
                lines.append(json.dumps(dict(base, date=first, from_me=False, count=known["others"]),
                                        ensure_ascii=False) + "\n")
        for row in self.load("extras-2.json") or []:
            lines.append(local(json.dumps(row, ensure_ascii=False)))
        for row in (self.load("packs.json") or {}).get("rows", []):
            lines.append(local(json.dumps(row, ensure_ascii=False)))
        posts = followed = 0
        for chat in channels:
            for row in self.load(f"channel2_{chat['id']}.json") or []:
                lines.append(local(json.dumps(row, ensure_ascii=False)))
                posts += "post" in row
                followed += "channel" in row
        self.out.write_text("".join(lines), encoding="utf-8")
        (self.out.parent / "profile.json").write_text(json.dumps(me_info, ensure_ascii=False), encoding="utf-8")
        (self.out.parent / "shapes.json").write_text(json.dumps(self.shapes, ensure_ascii=False, indent=1), encoding="utf-8")
        done = not any(todo.values())
        report = {"out": str(self.out), "done": done, "year": self.year, "mode": "quick" if self.quick else "full",
                  "chats": len(talk), "messages": sent,
                  "detail_coverage": round(detailed / sent, 4) if sent else 0, "channels": followed, "own_posts": posts,
                  "handle": "@" + me_info["username"] if me_info["username"] else "", "avatar": me_info["avatar"],
                  "tool_calls": self.calls_made, "warnings": self.warnings}
        if hours:
            report["utc_offset_hours"] = hours["all"]
        if not done:
            report["left"] = {k: v for k, v in todo.items() if v}
            report["next"] = "Run the same command again; it continues where it stopped."
        if not sent:
            report["next"] = ("Nothing was counted. Look at shapes.json beside the output for what the tools "
                              "returned, then follow references/collect.md by hand.")
        return report


def _first_path(value):
    """A path to an existing image file anywhere in a tool result."""
    if isinstance(value, str):
        return value if value.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) and os.path.isfile(value) else None
    for item in (value.values() if isinstance(value, dict) else value if isinstance(value, list) else []):
        found = _first_path(item)
        if found:
            return found
    return None


def _minutes(seconds):
    return max(1, int(math.ceil(seconds / 60)))


def _say_estimate(e, lang):
    q, f = e["quick"], e["full"]
    def span(m):
        lo, hi = m["minutes_low"], m["minutes_high"]
        return f"{lo}" if lo == hi else f"{lo}–{hi}"
    if lang == "ru":
        return (f"В {e['year']} году переписка шла в {e['chats_active']} чатах, вы отправили примерно "
                f"{_round_up(e['messages_guess'])} сообщений. Быстрые итоги (главная карточка) — около {span(q)} мин. "
                f"Подробные (все карточки, точные дни и серии) — около {span(f)} мин: можно заниматься своими "
                f"делами, я пришлю, когда будет готово. Всё считается на этом Маке, наружу ничего не уходит.")
    return (f"In {e['year']} {e['chats_active']} of your chats had messages, and you sent roughly "
            f"{_round_up(e['messages_guess'])} messages. Quick wrapped (the main card) takes about {span(q)} min. "
            f"The full one (every card, exact days and streaks) about {span(f)} min: carry on with your day, "
            f"I will send it when it is ready. Everything is counted on this Mac and nothing is uploaded.")


def _round_up(n):
    if n < 100:
        return str(n)
    digits = len(str(int(n))) - 2
    return f"{int(round(n, -digits)):,}".replace(",", "\u202f")


def estimate(argv):
    """How long `collect` will take, in both modes, from about ten tool calls."""
    import time
    ap = argparse.ArgumentParser(prog="tg-wrapped estimate", description="Say how long collecting a year will take.")
    ap.add_argument("--year", type=int, default=None)
    ap.add_argument("--out", default="~/tg-wrapped/messages.jsonl")
    ap.add_argument("--lang", default="en")
    ap.add_argument("--fresh", action="store_true", help="read the chat list again")
    a = ap.parse_args(argv)
    today = dt.date.today()
    year = a.year or (today.year - 1 if today.month == 1 else today.year)
    out = Path(a.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    if a.fresh:
        (out.parent / ".collect" / "chats-2.json").unlink(missing_ok=True)
    c = Collector(year, out, minutes=3, say=lambda text: None)
    started = time.monotonic()
    me_info = c.profile()
    me = {str(x).lstrip("@") for x in (me_info["id"], me_info["username"], me_info["name"], "me") if x}
    me_ref = me_info["id"] if me_info["id"] is not None else (me_info["username"] or "me")
    everything = c.chats(me)
    active = c.in_year(everything)
    talk = [ch for ch in active if ch["kind"] != "channel"]
    channels = len(active) - len(talk)

    # A handful of chats along the list (it is sorted by the last message): exact counts and timings.
    n = len(talk)
    picks = sorted(({0, 1, 2, 3, 4, 6, 9} | {n * k // 16 for k in range(1, 16)}) & set(range(n)))
    sample, spent = [], []
    for i in picks:
        t0 = time.monotonic()
        n = c.total(chat=talk[i]["id"], since=c.since, until=c.until, **{"from": me_ref})
        spent.append(time.monotonic() - t0)
        if c.dateless(talk[i], me_ref, n):              # the whole history's count: share it by active months
            months = c.by_period("month", chat=talk[i]["id"], since=f"{year - 1}-01-01", **{"from": me_ref})
            this = sum(1 for k in months if k.startswith(str(year)))
            n = int(n * this / max(1, len(months)) * 0.7)
        sample.append((i, n or 0))
    per_call = statistics.median(spent) if spent else 1.0
    busiest = max(sample, key=lambda x: x[1], default=None)
    per_month_call = per_call * 12
    page_call = per_call
    if busiest and busiest[1]:
        t0 = time.monotonic()
        c.by_period("month", chat=talk[busiest[0]]["id"], since=c.since, until=c.until, **{"from": me_ref})
        per_month_call = time.monotonic() - t0
        t0 = time.monotonic()
        c.call("read_messages", chat=talk[busiest[0]]["id"], limit=100, date=c.last_day)
        page_call = time.monotonic() - t0
    per_search = max(per_call, per_month_call / 12)

    # Messages sent per chat: the sampled counts, joined along the list (it runs from the latest chat).
    sizes = [0.0] * len(talk)
    if sample:
        points = sample + ([(len(talk) - 1, 0)] if sample[-1][0] < len(talk) - 1 else [])
        for (i0, n0), (i1, n1) in zip(points, points[1:]):
            for i in range(i0, i1 + 1):
                sizes[i] = n0 + (n1 - n0) * (i - i0) / max(1, i1 - i0)
        for i, n in sample:
            sizes[i] = n
    guess = sum(sizes)
    busy_share = sum(1 for _i, n in sample if n) / len(sample) if sample else 0.5
    busy = len(talk) * busy_share
    # A chat's day counts take one call per month it has messages in; small chats have few such months.
    day_months = busy_share * sum(min(12.0, 1 + n / 25) for n in sizes)
    rows_full = min(60000, 0.8 * guess * 2.5)
    rows_quick = guess * 2          # private chats are read in full: both sides of the year
    lists = 2 + len(everything) // 100
    quick = (lists + len(talk)) * per_call + 6 * per_call + rows_quick / 100 * page_call + 2 * 31 * per_search
    full = (lists + len(talk)) * per_call + busy * (per_month_call + per_call) + day_months * 31 * per_search \
        + channels * 3 * per_call + 6 * per_call + rows_full / 100 * page_call
    turn = 25                                            # the agent's own turn between runs
    def mode(seconds):
        runs = max(1, int(math.ceil(seconds / 150)))
        wall = seconds + (runs - 1) * turn
        return {"runs": runs, "minutes_low": _minutes(wall * 0.7), "minutes_high": _minutes(wall * 1.4)}
    e = {"year": year, "chats_total": len(everything), "chats_active": len(talk), "channels_active": channels,
         "messages_guess": int(guess), "seconds_per_call": round(per_call, 2), "quick": mode(quick), "full": mode(full),
         "took_seconds": round(time.monotonic() - started, 1)}
    e["chat_list_complete"] = bool(c.load("paged.json"))
    e["say"] = _say_estimate(e, a.lang)
    if not e["chat_list_complete"]:
        e["say"] += (" Telegram отдал не все чаты, поэтому итог может выйти чуть меньше настоящего."
                     if a.lang == "ru" else
                     " Telegram didn't list every chat, so the total may come out a little low.")
    print(json.dumps(e, ensure_ascii=False))
    return 0


def collect(argv):
    ap = argparse.ArgumentParser(prog="tg-wrapped collect",
                                 description="Collect a year from Dictator's Telegram tools into messages.jsonl.")
    ap.add_argument("--year", type=int, default=None, help="default: this year (last year when run in January)")
    ap.add_argument("--out", help="default: ~/tg-wrapped/messages-YEAR.jsonl (messages-YEAR-quick.jsonl with --quick)")
    ap.add_argument("--tz", help="the user's time zone, e.g. Europe/London or +03:00; default: this machine's")
    ap.add_argument("--minutes", type=float, default=0.75, help="stop after this long (the agent's terminal cuts at 60 s); run again to continue")
    ap.add_argument("--coverage", type=float, default=0.8, help="share of sent messages to read in full")
    ap.add_argument("--fresh", action="store_true", help="forget what earlier runs collected")
    ap.add_argument("--since", help="start on this day (YYYY-MM-DD) instead of January 1: a short test run")
    ap.add_argument("--pack-stats", action="store_true",
                    help="ask @Stickers for the numbers of the user's own sets (sends it three messages per set)")
    ap.add_argument("--quick", action="store_true",
                    help="exact counts sooner: your messages in groups found by search, private chats read whole")
    ap.add_argument("--all-years", action="store_true",
                    help="every year with your messages, newest first, one file per year; run again to continue")
    a = ap.parse_args(argv)
    today = dt.date.today()
    if a.all_years:
        return collect_all(a, today)
    year = a.year or (today.year - 1 if today.month == 1 else today.year)
    out = Path(a.out or f"~/tg-wrapped/messages-{year}{'-quick' if a.quick else ''}.jsonl").expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    run_name = (f"{year}-quick" if a.quick else str(year)) + (f"-{a.since}" if a.since else "")
    mark = out.parent / ".collect" / f"fresh-{run_name}-{out.stem}"
    import time as _time
    if a.fresh and not (mark.exists() and _time.time() - mark.stat().st_mtime < 3600):
        # An agent repeats the very same command to continue: a fresh start counts once an hour.
        import shutil
        shutil.rmtree(out.parent / ".collect" / run_name, ignore_errors=True)
        (out.parent / ".collect" / "chats-2.json").unlink(missing_ok=True)
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.touch()
    report = Collector(year, out, _zone(a.tz), a.minutes, a.coverage, quick=a.quick, since=a.since,
                       pack_stats=a.pack_stats).run()
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["messages"] else 1


def _run_name(args):
    if "--fast" in args:
        return "fast" + ("-" + args[args.index("--year") + 1] if "--year" in args else "")
    if "--all-years" in args:
        return "all-years" + ("-quick" if "--quick" in args else "")
    year = args[args.index("--year") + 1] if "--year" in args else str(dt.date.today().year)
    return year + ("-quick" if "--quick" in args else "")



def fast(argv):
    """tg-wrapped _fast: the whole history in one pass, counts only, one call per chat.

    Telegram's search counts the user's messages in a chat on the server without sending them, and in private
    chats it ignores dates anyway, so one count per chat is the all-time total. No reading, so no hours, words
    or peak day: the totals, the top contacts and groups, and own channels' posts. Resumable: every answer is
    kept in .collect/fast.json."""
    import time
    import shutil
    root = Path("~/tg-wrapped").expanduser()
    root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free < 50 * 2 ** 20:
        raise SystemExit("tg-wrapped: under 50 MB free on the VM's disk. Free some space and start again.")
    c = Collector(dt.date.today().year, root / "fast.jsonl", quick=True, minutes=600)
    me_info = c.profile()
    me = {str(x).lstrip("@") for x in (me_info["id"], me_info["username"], me_info["name"], "me") if x}
    me_ref = me_info["id"] if me_info["id"] is not None else (me_info["username"] or "me")
    (root / "profile.json").write_text(json.dumps(me_info, ensure_ascii=False), encoding="utf-8")  # the card's header
    chats = c.chats(me)
    store = root / ".collect" / "fast.json"
    done = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    order = sorted(chats, key=lambda ch: ch.get("last") or "", reverse=True)   # recent chats first, channels last
    order.sort(key=lambda ch: ch["kind"] == "channel")
    began, calls0, asked = time.time(), c.calls_made, 0

    def report(final=False):
        mine = sum((r.get("mine") or 0) for r in done.values())
        left = sum(1 for ch in order if str(ch["id"]) not in done)
        took = time.time() - began
        print(json.dumps({"done": final, "current": {"run": "fast", "messages": mine, "left": {"chats": left}},
                          "chats_asked": asked, "calls": c.calls_made - calls0, "seconds": int(took),
                          "per_second": round((c.calls_made - calls0) / took, 2) if took else None},
                         ensure_ascii=False), flush=True)

    def ask(chat):
        got = {"title": chat["title"], "kind": chat["kind"], "last": chat.get("last")}
        if chat["kind"] != "channel":
            got["mine"] = c.total(chat=chat["id"], **{"from": me_ref})
            return got if got["mine"] is not None else None
        # Telegram gives the admin log to admins only: an answer means the user runs the channel.
        # chat_info's is_owner is only the creator, and misses channels the user posts in as admin.
        got["admin"] = c.call("admin_log", chat=chat["id"], limit=1) is not None
        if got["admin"]:
            # posts signed by the user: concept channels with many admins count 0 here
            got["own"], got["posts"] = True, c.total(chat=chat["id"])
            got["mine"] = c.total(chat=chat["id"], **{"from": me_ref})
        return got

    def needed(chat):
        r = done.get(str(chat["id"]))
        return r is None or chat["kind"] == "channel" and (
            "admin" not in r or r.get("admin") and "mine" not in r)

    pending, refused = [ch for ch in order if needed(ch)], []
    try:
        for attempt in range(4):                         # chats that did not answer get three more tries
            missed = []
            for chat in pending:
                c.failure = None
                got = ask(chat)
                if got is None or c.failure == "later":  # no answer now: again later; never: not waited for
                    (missed if c.failure == "later" else refused).append(chat)
                    continue
                done[str(chat["id"])] = got
                asked += 1
                if asked % 50 == 0:
                    _keep(store, done)
                    report()
            pending = missed
            if not missed or attempt == 3:
                break
            _keep(store, done)
            _pause(30 * (attempt + 1))
    finally:                                             # stopped for any reason: what was counted stays
        _keep(store, done)

    def top(kind, n=10, by="mine"):
        rows = [r for r in done.values() if r["kind"] in kind and (r.get(by) or 0) > 0]
        rows.sort(key=lambda r: -(r.get(by) or 0))
        return [{"title": r["title"], "mine": r.get("mine"), "posts": r.get("posts"),
                 "last": r.get("last")} for r in rows[:n]]

    by_kind = {}
    for r in done.values():
        if r.get("mine") and r["kind"] != "channel":
            k = by_kind.setdefault(r["kind"], {"chats": 0, "messages": 0})
            k["chats"] += 1
            k["messages"] += r["mine"]
    out = {"mode": "fast", "messages": sum(v["messages"] for v in by_kind.values()), "by_kind": by_kind,
           "chats_listed": len(chats), "chats_with_mine": sum(v["chats"] for v in by_kind.values()),
           "incomplete": len(pending), "no_answer": len(refused), "account": str(me_ref),
           "top_people": top(("person",)), "top_groups": top(("group",)), "top_bots": top(("bot",), 5),
           "own_channels": top(("channel",), 10),
           "seconds": int(time.time() - began), "calls": c.calls_made - calls0}
    out["posts"] = sum(r.get("mine") or 0 for r in done.values() if r["kind"] == "channel")
    _keep(root / "summary-fast.json", out, 1)
    if "--year" in argv:                                 # "finished" only once the year is done too
        return fast_year(int(argv[argv.index("--year") + 1]), done, me, me_ref, root)
    report(final=True)
    print(json.dumps({"finished": True, "run": "fast", "summary": str(root / "summary-fast.json"),
                      "incomplete": len(pending)}), flush=True)
    return 0


def fast_year(year, done, me, me_ref, root):
    """One year on top of the all-time pass. A chat with none of the user's messages ever, or quiet since
    before the year, has none in it either. Groups and channels count by date on Telegram's side; private
    chats ignore dates in search, so the year's part of them is read, newest first, down to January 1."""
    import time
    c = Collector(year, root / f"fast-{year}.jsonl", quick=True, minutes=600)
    store = root / ".collect" / f"fast-{year}.json"
    got = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    began, calls0 = time.time(), c.calls_made
    todo = [k for k, r in done.items() if r.get("mine")
            and (r.get("last") or "9999") >= c.since and (k not in got or "cursor" in got[k])]

    def one(key):
        """The year in one chat. A private chat read part way keeps its counts and its place (cursor): the next
        try goes on from there, so a slow network or Telegram still loading old history never loses a chat."""
        r, ref = done[key], int(key) if key.lstrip("-").isdigit() else key
        if r["kind"] in ("group", "channel"):
            mine = c.total(chat=ref, since=c.since, until=c.until, **{"from": me_ref})
            return None if mine is None else {"mine": mine}
        row = dict(got.get(key) or {"mine": 0, "theirs": 0})
        cursor, newest = row.pop("cursor", None), row.pop("newest", None)
        for page, cursor in c.pages(ref, before=cursor, give_up=False):
            if page is None:
                return dict(row, cursor=cursor, newest=newest)
            for when, m in page:
                if not _service(m):
                    row["mine" if _from_me(m, me) else "theirs"] += 1
                    newest = max(newest or when.isoformat(), when.isoformat())
        return dict(row, last=newest and newest[:10])

    try:
        for attempt in range(4):                         # what stopped part way gets three more tries
            missed = []
            for n, key in enumerate(todo):
                c.failure = None
                row = one(key)
                if row is None and c.failure == "later" or row is not None and "cursor" in row:
                    missed.append(key)
                if row is not None:
                    got[key] = dict(row, title=done[key]["title"], kind=done[key]["kind"])
                if n % 20 == 0:
                    _keep(store, got)
                    print(json.dumps({"done": False, "current": {"run": f"fast-{year}", "left": {"chats": len(todo) - n}},
                                      "calls": c.calls_made - calls0, "seconds": int(time.time() - began)}), flush=True)
            todo = missed
            if not missed or attempt == 3:
                break
            _keep(store, got)
            _pause(30 * (attempt + 1))
    finally:
        _keep(store, got)

    def top(kinds, n=10):
        rows = sorted((r for r in got.values() if r["kind"] in kinds and r.get("mine")), key=lambda r: -r["mine"])
        return [{k: r.get(k) for k in ("title", "mine", "theirs")} for r in rows[:n]]
    by_kind = {}
    for r in got.values():
        if r.get("mine") and r["kind"] != "channel":
            k = by_kind.setdefault(r["kind"], {"chats": 0, "messages": 0})
            k["chats"], k["messages"] = k["chats"] + 1, k["messages"] + r["mine"]
    out = {"mode": "fast", "year": year, "messages": sum(v["messages"] for v in by_kind.values()), "by_kind": by_kind,
           "posts": sum(r["mine"] or 0 for r in got.values() if r["kind"] == "channel"),
           "top_people": top(("person",)), "top_groups": top(("group",)), "top_bots": top(("bot",), 5),
           "own_channels": top(("channel",)), "seconds": int(time.time() - began), "calls": c.calls_made - calls0,
           "incomplete": len(todo), "account": str(me_ref)}
    path = root / f"summary-fast-{year}.json"
    _keep(path, out, 1)
    print(json.dumps({"finished": True, "run": f"fast-{year}", "summary": str(path), "incomplete": len(todo)}),
          flush=True)
    return 0


def fast_card(argv):
    """tg-wrapped card [--year Y] [--lang ru] [--theme night] [--style S] [--private] [--png]: the card of a
    fast run, from summary-fast(-Y).json. Without --year, the all-time one."""
    ap = argparse.ArgumentParser(prog="tg-wrapped card")
    ap.add_argument("--year", type=int)
    ap.add_argument("--lang", choices=sorted(TEXT), default="en")
    ap.add_argument("--theme", choices=("day", "night"), default="day")
    ap.add_argument("--style", choices=("random",) + STYLES, default="random")
    ap.add_argument("--private", action="store_true")
    ap.add_argument("--png", action="store_true")
    a = ap.parse_args(argv)
    root = Path("~/tg-wrapped").expanduser()
    name = f"fast-{a.year}" if a.year else "fast"
    f = json.loads((root / f"summary-{name}.json").read_text(encoding="utf-8"))
    mark = root / ".account"
    if f.get("account") and mark.exists() and mark.read_text().strip() not in ("", f["account"]):
        raise SystemExit("tg-wrapped: this summary is another Telegram account's. Run tg-wrapped start for this one.")
    me = json.loads((root / "profile.json").read_text(encoding="utf-8")) if (root / "profile.json").exists() else {}
    today = dt.date.today()
    year = a.year or today.year
    s = {"fast": f, "year": year, "year_known": bool(a.year), "peak_hour": None,
         "range": (f"{year}-01-01", min(today, dt.date(year, 12, 31)).isoformat())}
    handle = "@" + me["username"] if me.get("username") else me.get("name") or ""
    out = root / f"card-{name}.html"
    style = pick_style(a.style)
    out.write_text(render_card("fast", s, handle, a.theme, a.lang, a.private, CREDIT, style), encoding="utf-8")
    report = {"html": str(out), "style": style}
    if a.png:
        png = out.with_suffix(".png")
        report["png"] = str(png) if to_png(out, png) else None
    print(json.dumps(report, ensure_ascii=False))
    return 0


def start(argv):
    """tg-wrapped start [collect options]: collect in the background until done, then write the summary.
    The agent's terminal stops a command after a minute; this keeps going on its own."""
    import subprocess
    root = Path("~/tg-wrapped").expanduser()
    root.mkdir(parents=True, exist_ok=True)
    name = _run_name(argv)
    pid_file, log = root / f"run-{name}.pid", root / f"run-{name}.log"
    if pid_file.exists():
        try:
            os.kill(int(pid_file.read_text()), 0)
            print(json.dumps({"started": False, "running": True, "run": name, "log": str(log),
                              "next": "tg-wrapped status"}))
            return 0
        except (OSError, ValueError):
            pass
    with open(log, "a", encoding="utf-8") as out:
        out.write(json.dumps({"started": True}) + "\n")         # status reads from here: the last run's end is not this one's
        out.flush()
        proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "_fast" if "--fast" in argv else "_loop",
                                 *argv], stdout=out,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    pid_file.write_text(str(proc.pid))
    print(json.dumps({"started": True, "run": name, "pid": proc.pid, "log": str(log),
                      "next": "tg-wrapped status (any time; the run keeps going by itself)"}))
    return 0


def _loop(argv):
    import subprocess, time
    root = Path("~/tg-wrapped").expanduser()
    name = _run_name(argv)
    report, fails = None, 0
    lang = argv[argv.index("--lang") + 1] if "--lang" in argv else "en"
    if "--lang" in argv:
        i = argv.index("--lang")
        argv = argv[:i] + argv[i + 2:]
    while True:
        done = subprocess.run([sys.executable, os.path.abspath(__file__), "collect", "--minutes", "10", *argv],
                              capture_output=True, text=True)
        sys.stdout.write(done.stderr[-2000:] + done.stdout)
        sys.stdout.flush()
        lines = [l for l in done.stdout.splitlines() if l.startswith("{")]
        try:
            report = json.loads(lines[-1])
        except (IndexError, ValueError):
            fails += 1
            if fails > 20:
                print(json.dumps({"stopped": "collect kept failing", "run": name}))
                return 1
            time.sleep(min(60, 5 * fails))
            continue
        fails = 0
        if report.get("done"):
            break
        time.sleep(2)
    if "--all-years" in argv:
        files = report.get("files") or []
        args = files + ["--all"]
    else:
        args = [report.get("out")] + (["--year", argv[argv.index("--year") + 1]] if "--year" in argv else [])
    summary_path = root / f"summary-{name}.json"
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            summary([a for a in args if a] + ["--lang", lang, "--out", str(summary_path)])
        except SystemExit as e:
            print(json.dumps({"summary_failed": str(e)}))
    listed = root / ".collect" / "chats-3.json"
    if "--all-years" in argv and summary_path.exists() and listed.exists():
        try:   # all-time extras: how many chats the account lists, scrolled back to the oldest year read
            card = json.loads(summary_path.read_text(encoding="utf-8"))
            chats = json.loads(listed.read_text(encoding="utf-8")).get("chats") or []
            card["chats_listed"] = len(chats)
            card["chats_listed_reach"] = json.loads(listed.read_text(encoding="utf-8")).get("reach")
            summary_path.write_text(json.dumps(card, ensure_ascii=False, indent=1), encoding="utf-8")
        except (ValueError, OSError):
            pass
    print(json.dumps({"finished": True, "run": name, "summary": str(summary_path)}))
    return 0


def status(_argv):
    """tg-wrapped status: every background run, whether it is still going, and its latest progress."""
    root = Path("~/tg-wrapped").expanduser()
    runs = []
    for pid_file in sorted(root.glob("run-*.pid")):
        name = pid_file.stem[4:]
        try:
            os.kill(int(pid_file.read_text()), 0)
            alive = True
        except (OSError, ValueError):
            alive = False
        log = root / f"run-{name}.log"
        last, incomplete, error = None, None, None
        finished = False
        if log.exists():
            for line in log.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]:
                if line.startswith("tg-wrapped:"):              # what a run stopped with, in its own words
                    error = line
                if line.startswith("{"):
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if row.get("started"):
                        finished, last, incomplete, error = False, None, None, None
                    finished = finished or bool(row.get("finished"))
                    incomplete = row.get("incomplete", incomplete) if row.get("finished") else incomplete
                    if "done" in row:
                        last = row
        cur = (last or {}).get("current") or last or {}
        runs.append({"run": name, "running": alive, "finished": finished,
                     "summary": str(root / f"summary-{name}.json") if finished else None,
                     "years_done": (last or {}).get("years"), "year": (last or {}).get("year") or cur.get("year"),
                     "messages": cur.get("messages"), "left": cur.get("left"), "incomplete": incomplete,
                     "error": None if alive or finished else error})
    print(json.dumps({"runs": runs}, ensure_ascii=False))
    return 0


def collect_all(a, today):
    """Collect year after year, newest first, until two years in a row hold nothing of yours.
    A year Telegram's search finds no message of yours in is skipped without reading."""
    import time as _time
    root = Path("~/tg-wrapped").expanduser()
    suffix = "-quick" if a.quick else ""
    state_path = root / ".collect" / f"all-years{suffix}.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state = json.loads(state_path.read_text()) if state_path.exists() else {"done": {}, "empty": []}
    started, budget = _time.time(), a.minutes * 60
    report = {"done": False, "mode": "quick" if a.quick else "full"}
    year, quiet = today.year, 0
    while True:
        if year < 2013 or quiet >= 2:
            report["done"] = True
            break
        key = str(year)
        if key in state["done"] or year in state["empty"]:
            quiet = 0 if state["done"].get(key) else quiet + 1
            year -= 1
            continue
        left = budget - (_time.time() - started)
        if left < 15:
            break
        try:
            hit = harness("search_messages", {"from": "me", "since": f"{year}-01-01", "until": f"{year}-12-31", "limit": 1})
        except Exception:
            hit = None
        if hit is not None and not _records(hit, "results", "messages", "items"):
            state["empty"].append(year)
            state_path.write_text(json.dumps(state))
            continue
        out = root / f"messages-{year}{suffix}.jsonl"
        r = Collector(year, out, _zone(a.tz), max(0.25, left / 60), a.coverage, quick=a.quick,
                      pack_stats=a.pack_stats and year == today.year).run()   # set totals are all-time: ask once
        if not r["done"]:
            report.update(year=year, current=r)
            break
        state["done"][key] = r["messages"]
        state_path.write_text(json.dumps(state))
    report["years"] = state["done"]
    report["files"] = [str(root / f"messages-{y}{suffix}.jsonl") for y, n in sorted(state["done"].items()) if n]
    report["next"] = (f"tg-wrapped summary ~/tg-wrapped/messages-*{suffix}.jsonl --all" if report["done"]
                      else "Run the same command again; it continues where it stopped.")
    print(json.dumps(report, ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- cli

def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] in (["collect"], ["estimate"], ["summary"], ["start"], ["card"], ["_fast"], ["status"]):
        account()
    if argv[:1] == ["collect"]:
        return collect(argv[1:])
    if argv[:1] == ["estimate"]:
        return estimate(argv[1:])
    if argv[:1] == ["stats"]:
        return stats(argv[1:])
    if argv[:1] == ["summary"]:
        return summary(argv[1:])
    if argv[:1] == ["start"]:
        return start(argv[1:])
    if argv[:1] == ["card"]:
        return fast_card(argv[1:])
    if argv[:1] == ["_fast"]:
        return fast(argv[1:])
    if argv[:1] == ["_loop"]:
        return _loop(argv[1:])
    if argv[:1] == ["status"]:
        return status(argv[1:])
    if argv[:1] == ["call"]:                             # tg-wrapped call message_counts '{"chat": "me"}'
        print(json.dumps(harness(argv[1], json.loads(argv[2]) if len(argv) > 2 else {}), ensure_ascii=False))
        return 0
    ap = argparse.ArgumentParser(description="A year of your Telegram on one card.")
    ap.add_argument("input", nargs="+", help="Telegram Desktop export (result.json, its folder, or a .zip of it) "
                    "and/or .jsonl rows; several files are counted together")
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
    ap.add_argument("--style", choices=("random",) + STYLES, default="random",
                    help="the look of the cards; random picks one of chat, stickers, wire, plane for the whole set")
    ap.add_argument("--cards", choices=("all", "basic"), default="all",
                    help="all: also draw the channels, calls, gifts, bots and posts cards when there is data for them")
    ap.add_argument("--version", action="version", version=__version__)
    a = ap.parse_args(argv)

    import itertools
    profile, parts = {"name": None, "username": None, "avatar": None}, []
    for path in a.input:
        found, messages = read(path, a.me)
        profile = {key: profile[key] or found[key] for key in profile}
        parts.append(messages)
    s, years = count(itertools.chain.from_iterable(parts), a.year)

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
    style = pick_style(a.style)
    out.write_text(render(s, handle, avatar, a.theme, a.lang, a.private, a.credit, style), encoding="utf-8")
    w = Words(a.lang)
    name, emoji, why = w.persona(s)
    s["persona"].update(name=name, emoji=emoji, reason=why)
    out.with_suffix(".json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")

    pages = [("basic", out)]
    for kind in cards_for(s) if a.cards == "all" else []:
        page = out.with_name(f"{out.stem}-{kind}.html")
        page.write_text(render_card(kind, s, handle, a.theme, a.lang, a.private, a.credit, style), encoding="utf-8")
        pages.append((kind, page))

    report = {"html": str(out), "json": str(out.with_suffix(".json")), "year": s["year"],
              "years_in_data": years, "messages": s["messages"], "persona": name,
              "detail_coverage": s["detail_coverage"], "style": style,
              "cards": [{"name": kind, "html": str(page)} for kind, page in pages]}
    if a.png:
        png = Path(a.png) if isinstance(a.png, str) else out.with_suffix(".png")
        used = to_png(out, png, a.scale)
        report["png"] = str(png) if used else None
        report["cards"][0]["png"] = report["png"]
        for card, (kind, page) in list(zip(report["cards"], pages))[1:]:
            shot = png.with_name(f"{png.stem}-{kind}.png")
            card["png"] = str(shot) if used and to_png(page, shot, a.scale) else None
        if not used:
            report["png_hint"] = ("No headless browser in the VM: call mcp__harness__install_packages with apt "
                                  "[\"chromium\", \"fonts-noto-color-emoji\"], then draw again. Not pip or playwright.")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
