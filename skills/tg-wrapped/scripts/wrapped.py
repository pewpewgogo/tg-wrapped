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

__version__ = "0.5.6"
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


def _saved_input(record, owner=None):
    """Identify Saved Messages from chat metadata alone, before touching its messages."""
    def key(value):
        return str(value or "").strip().casefold().lstrip("@").replace(" ", "_")

    aliases = ("me", "self", "saved", "saved_messages", "savedmessages", "self_chat", "saved_chat", "избранное")
    kind = key(record.get("chat_type") or record.get("type") or record.get("kind"))
    flags = ("is_self", "is_me", "is_saved", "is_saved_messages", "is_self_chat", "is_saved_chat")
    if kind in aliases or "saved" in kind or any(record.get(flag) is True for flag in flags):
        return True
    ref = key(record.get("chat_id") or record.get("id"))
    if ref in aliases or (owner and ref in (key(owner), "user" + key(owner))):
        return True
    # A group or channel can legitimately be called “Saved Messages”.
    title = record.get("title") or record.get("name")
    if not title and not record.get("chat_id"):
        title = record.get("chat")
    return kind in ("", "private", "personal_chat", "person", "user", "dm", "direct") and key(title) in aliases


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
    m["me"] = sender in me or raw.get("from") in me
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
    else:
        side = "sent" if str(row["gift"]).lower() in ("sent", "out", "outgoing", "given") else "received"
        who = row.get("to") if side == "sent" else row.get("from")
        m.update(x="gift", side=side, stars=num("stars"), who=str(who or row.get("with") or ""),
                 collectible=bool(row.get("collectible")))
    return m


def _row_message(row):
    """One line of the JSONL format (see SKILL.md) -> the dict Year.add() expects."""
    if any(row.get(key) is not None for key in ("channel", "post", "story", "gift", "stars_tx")):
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
        me=bool(row.get("from_me", True)), text=text,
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
                if prefix in ("name", "type", "id", "title", "kind", "chat_id", "chat_type", "is_self", "is_me",
                              "is_saved", "is_saved_messages", "is_self_chat", "is_saved_chat") and \
                        event in ("string", "number", "integer", "boolean", "null"):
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
        if _saved_input(chat):
            continue
        ids = collections.Counter(raw["from_id"] for raw in chat.get("messages") or [] if raw.get("from_id"))
        if not ids:
            continue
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
        saved, owner = path.parent / "profile.json", None
        if saved.is_file():
            try:
                info = json.loads(saved.read_text(encoding="utf-8"))
                owner = info.get("id") or info.get("user_id")
                profile.update(name=info.get("name") or None, username=info.get("username") or None,
                               avatar=info.get("avatar") or None)
            except ValueError:
                pass
        # A JSONL row's id can be a message ID. Only compare chat_id with the account.
        return profile, (_row_message(row) for row in rows()
                         if not _saved_input(row, owner if row.get("chat_id") else None))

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
            if _saved_input(chat, info.get("user_id")):
                continue
            kind = CHAT_KIND.get(chat.get("type"), "group")
            name = chat.get("name") or "Deleted account"
            c = {"cid": chat.get("id") or name, "name": str(name), "kind": kind}
            if not me:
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


def summary(argv):
    """tg-wrapped summary FILE... [--year Y]: the numbers behind the cards, as JSON, drawing nothing."""
    ap = argparse.ArgumentParser(prog="tg-wrapped summary")
    ap.add_argument("input", nargs="+", help="messages-YEAR.jsonl files from collect (globs work), or an export")
    ap.add_argument("--year", type=int)
    ap.add_argument("--lang", choices=sorted(TEXT), default="en")
    ap.add_argument("--out", help="also write the JSON here")
    a = ap.parse_args(argv)
    import glob, itertools
    paths = [p for pattern in a.input for p in (sorted(glob.glob(os.path.expanduser(pattern))) or [pattern])]
    messages = itertools.chain.from_iterable(read(p)[1] for p in paths)
    s = count(messages, a.year)[0]
    name, emoji, why = Words(a.lang).persona(s)
    s["persona"].update(name=name, emoji=emoji, reason=why)
    text = json.dumps(s, ensure_ascii=False, default=str)
    if a.out:
        _keep(Path(a.out).expanduser(), text=text)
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
           "comment": ("comment", "comments"), "person": ("person", "people"), "person_to": ("person", "people"),
           "group": ("group", "groups"), "group_in": ("group", "groups"),
           "sentmsg": ("message sent", "messages sent"), "peer": ("person you wrote to", "people you wrote to"),
           "groupw": ("group you wrote in", "groups you wrote in"), "botw": ("bot you messaged", "bots you messaged"),
           "postw": ("post in your channels", "posts in your channels"),
           "chatw": ("chat you wrote in", "chats you wrote in"), "madebot": ("bot you made", "bots you made"),
           "app": ("mini app", "mini apps"), "set": ("sticker set", "sticker sets"), "time": ("time", "times"),
           "spentstar": ("Star spent", "Stars spent"), "view": ("view", "views")},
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
           "comment": ("комментарий", "комментария", "комментариев"),
           "person": ("человек", "человека", "человек"), "person_to": ("человеку", "людям", "людям"),
           "group": ("группа", "группы", "групп"), "group_in": ("группе", "группах", "группах"),
           "sentmsg": ("сообщение отправлено", "сообщения отправлено", "сообщений отправлено"),
           "peer": ("собеседник", "собеседника", "собеседников"),
           "groupw": ("группа, где вы писали", "группы, где вы писали", "групп, где вы писали"),
           "botw": ("бот в переписке", "бота в переписке", "ботов в переписке"),
           "postw": ("пост в ваших каналах", "поста в ваших каналах", "постов в ваших каналах"),
           "chatw": ("чат, где вы писали", "чата, где вы писали", "чатов, где вы писали"),
           "madebot": ("бот создан", "бота создано", "ботов создано"),
           "app": ("мини-приложение", "мини-приложения", "мини-приложений"),
           "set": ("набор стикеров", "набора стикеров", "наборов стикеров"), "time": ("раз", "раза", "раз"),
           "spentstar": ("звезда потрачена", "звезды потрачено", "звёзд потрачено"),
           "view": ("просмотр", "просмотра", "просмотров")},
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
        texts = globals().get("TEXT", RECAP)            # the Dictator plugin carries no card texts, only RECAP
        self.lang = lang if lang in texts else "en"
        self.t = texts[self.lang]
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
    png = Path(png_path).resolve()
    for exe in _browsers():
        png.unlink(missing_ok=True)
        try:   # no keychain: on a Mac a browser in another HOME would ask for one in a window
            subprocess.run(
                [exe, "--headless", "--disable-gpu", "--no-sandbox", "--hide-scrollbars", "--use-mock-keychain",
                 "--password-store=basic", "--disable-background-networking", "--disable-component-update",
                 "--disable-sync", "--no-first-run", "--disable-default-apps", "--disable-extensions",
                 f"--force-device-scale-factor={scale}", f"--window-size={W},{H}",
                 "--virtual-time-budget=4000", f"--screenshot={png}", url],
                timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
        if png.is_file() and png.stat().st_size:        # the shot is what counts, not how the browser quit
            return os.path.basename(exe)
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


def _keep(path, value=None, indent=None, text=None, at=None):
    """Write a file whole or not at all (JSON of value, or text). A full disk stops the run with a plain
    message; what was saved stays. at: the time the file is dated, when its contents are older than the save
    (_load goes by the date)."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")   # two runs never write one tmp
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=indent) if text is None else text, encoding="utf-8")
        os.replace(tmp, path)
        if at is not None:
            os.utime(path, (at, at))
    except OSError as error:
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"tg-wrapped: could not save {path.name} ({error.strerror or error}). If the VM's disk is "
                         "full, free some space and run the same command again: it goes on from the last save.")


def _load(path, hours=12):
    """A saved pass to go on from: a recent one only (an old one holds old counts), and a readable one."""
    import time
    try:
        if time.time() - path.stat().st_mtime < hours * 3600:
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {}


def _pause(seconds):
    """Wait for Telegram. TG_WRAPPED_WAIT scales every wait (the tests set 0); read now, not at import."""
    import time
    time.sleep(seconds * float(os.environ.get("TG_WRAPPED_WAIT") or 1))


def _alive(pid_file):
    """The run a pid file names is still going: the pid lives and is ours (a restarted VM reuses pids)."""
    try:
        pid = int(pid_file.read_text())
        os.kill(pid, 0)
        cmd = Path(f"/proc/{pid}/cmdline")
        return not cmd.exists() or b"wrapped" in cmd.read_bytes()
    except (OSError, ValueError):
        return False


def _my_id():
    """The id of the account Telegram is on now; "" if it does not say."""
    try:
        got = harness("my_profile", timeout=30)
        return str(_get(got.get("user") if isinstance(got.get("user"), dict) else got, "id", "user_id") or "")
    except Exception:
        return ""


def _same_account(ref):
    """Stop a run whose Telegram account changed under it: what it counts next would be another account's."""
    now = _my_id()
    if now and str(ref).lstrip("-").isdigit() and now != str(ref):
        raise SystemExit("tg-wrapped: Telegram switched to another account during the count. Switch back and run "
                         "the same start again.")


def account(root=None):
    """Each Telegram account keeps its own ~/tg-wrapped: on a switch the last account's files go to
    accounts/<id>/ and this one's come back, so no card ever shows another account's counts."""
    import shutil
    root = Path(root or "~/tg-wrapped").expanduser()
    if any(_alive(p) for p in root.glob("run-*.pid")):   # a run writes here: its files move once it stops
        return
    now = _my_id()
    mark, shelf = root / ".account", root / "accounts"
    was = mark.read_text().strip() if mark.exists() else ""
    if not was:
        was = str(_load(root / "profile.json", 1e6).get("id") or "")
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


def _contacts(call):
    """Every contact and the total Telegram gives: list_contacts returns at most 500 and has no cursor; its
    query matches names and usernames, so past 500 the rest come in one letter or digit at a time."""
    rows, total = {}, None
    for query in [None, *"aeiouyнаоеиктсрлвмдп", *"bcdfghjklmnpqrstvwxzбгжзйфхцчшщъыьэюяё", *"0123456789_. "]:
        got = call("list_contacts", limit=500, **({"query": query} if query else {}))
        page = [c for c in _records(got, "contacts", "users", "items") if isinstance(c, dict)]
        total = _int(_get(got, "total")) if isinstance(got, dict) and total is None else total
        rows.update((str(_get(c, "id", "chat_id")), c) for c in page)
        if not total or len(rows) >= total or (query is None and len(page) < 500):
            break
    return list(rows.values()), total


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


def _eligible_chats(rows, me):
    """Exclude Saved Messages before any per-chat request, even across duplicate listings."""
    allowed, excluded = {}, set()
    for row in rows:
        ref = _get(row, "id", "chat_id")
        if ref is None:
            continue
        key = str(ref)
        if _chat_kind(row, me) == "saved":
            excluded.add(key)
            allowed.pop(key, None)
        elif key not in excluded:
            allowed.setdefault(key, row)
    return list(allowed.values())


def _eligible_counts(store, eligible):
    """Old runs can include Saved Messages, even after the chat list has been refreshed."""
    return {key: row for key, row in _load(store).items() if key in eligible and not _saved_input(row)}


def _chat_kind(chat, me):
    t = str(_get(chat, "type", "kind", "chat_type") or "").lower()
    ref = str(_get(chat, "id", "chat_id")).strip().lstrip("@")
    if ref in me or (ref.startswith("user") and ref[4:] in me) or _saved_input(chat):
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


CHAT_PAGE = 10           # list_chats page size: 100 stops at the loaded part (100 chats); 10 reaches all
CHATS = "chats-3.json"   # the chat list, shared by every run for a few hours
# Tools Telegram asks the user about first, with a card that waits three minutes for Allow. A call given up
# sooner and made again put a new card under the old one: on 20.12 one list of sticker packs left eight
# cards, and an Allow on an old one went to a call already given up. These get one call, waited out.
ASKS_USER = {"my_sticker_sets", "my_bots", "send_message"}
CARD_WAIT = 200          # seconds: the card's three minutes, then Telegram's own answer
# What the agent tells the user while such a card waits (status's asking). The agent cannot see the card,
# and without a word from it the user did not see it either: the count looked stalled for 19 minutes.
ASKING = {
    "en": {"my_sticker_sets": "Telegram is asking you here to let me see the sticker and emoji sets you made: "
                              "Allow adds your packs to the recap, Cancel skips them.",
           "my_bots": "Telegram is asking you here to let me list your bots: Allow adds them to the recap, "
                      "Cancel skips them.",
           "send_message": "Telegram is asking you here to let me message @Stickers for your packs' statistics, "
                           "one card per message: Allow adds them to the recap, Cancel skips them."},
    "ru": {"my_sticker_sets": "Telegram спрашивает здесь, можно ли посмотреть ваши наборы стикеров и эмодзи: "
                              "разрешите, и паки попадут в итоги, откажите, и посчитаю без них.",
           "my_bots": "Telegram спрашивает здесь, можно ли посмотреть список ваших ботов: разрешите, и они "
                      "попадут в итоги, откажите, и посчитаю без них.",
           "send_message": "Telegram спрашивает здесь, можно ли написать @Stickers за статистикой ваших паков, "
                           "по карточке на сообщение: разрешите, и она попадёт в итоги, откажите, и посчитаю "
                           "без неё."},
}


class Collector:
    """One resumable pass over the year. Everything it learns is cached per chat, so a run that hits
    its time limit loses nothing and the next run carries on."""

    def __init__(self, year, out, tz=None, minutes=2.5, say=None, since=None, cache=None):
        import time
        self.year, self.tz = year, tz
        self.out = Path(out).expanduser()
        self.cache = self.out.parent / ".collect" / (cache or str(year) + (f"-{since}" if since else ""))
        self.cache.mkdir(parents=True, exist_ok=True)
        self.clock, self.deadline = time.monotonic, time.monotonic() + minutes * 60
        self.warnings, self.shapes, self.calls_made = [], {}, 0
        self.outage, self.failure = 0, None              # calls in a row Telegram did not answer; why the last failed
        self.titles = {}                                 # chat id -> title, to read Telegram's answers without them
        self.say = say or (lambda text: print(text, file=sys.stderr, flush=True))
        today = dt.date.today()
        self.last_day = min(today, dt.date(year, 12, 31)).isoformat()
        self.since, self.until = since or f"{year}-01-01", f"{year + 1}-01-01"

    # -- plumbing
    def left(self):
        return self.clock() < self.deadline

    def call(self, tool, **arguments):
        """One tool call (_call). For one Telegram asks the user about, the run's log says so while its card
        waits: status shows it as asking, and the agent tells the user what to press (_asking)."""
        if tool not in ASKS_USER:
            return self._call(tool, arguments)
        import time
        print(json.dumps({"asking": tool, "at": round(time.time(), 1)}), flush=True)
        try:
            return self._call(tool, arguments)
        finally:
            print(json.dumps({"asked": tool}), flush=True)

    def _call(self, tool, arguments):
        """One tool call. A slow network, a flood wait or a busy Telegram is waited out (up to ~4 min a call);
        an answer that will not change (no such chat, not allowed) comes back as None at once. A tool that asks
        the user first (ASKS_USER) is not asked again when its card went unanswered: that is a no."""
        import time
        import urllib.error
        self.calls_made += 1
        wait, asks = 2, tool in ASKS_USER
        while True:
            try:
                result = harness(tool, arguments, timeout=CARD_WAIT if asks else 75)
                self.outage = 0
                break
            except Exception as error:
                text = str(error)
                if asks and re.search(r"time ?out|timed out", text, re.I):
                    self.shapes.setdefault(tool + " error", text[:160])
                    self.failure = "never"
                    return None
                # Telegram's answer can name the chat ("Couldn't load recent actions of “Busy Bees”. Only its
                # admins see them"), and a word in a name is not Telegram saying it is busy: a "no" about a
                # channel called "… Network" was waited on for four minutes, three times, and then stopped
                # the whole count as a network outage. The names come out before the answer is read.
                name = self.titles.get(str(arguments.get("chat")), "")
                text = re.sub(r"“[^”]*”|«[^»]*»", "“”", text.replace(name, "“”") if len(name) > 2 else text)
                flood = re.search(r"FLOOD_WAIT_(\d+)|retry after (\d+)", text, re.I)
                gone = isinstance(error, urllib.error.HTTPError) and error.code < 500 and error.code != 429
                passing = flood or (isinstance(error, OSError) and not gone) or re.search(
                    r"time ?out|timed out|temporar|network|connection|unavailable|too many|busy|internal", text, re.I)
                if not passing or wait > 128 or not self.left():
                    self.shapes.setdefault(tool + " error", text[:160])
                    self.failure = "later" if passing or self.failure == "later" else "never"   # never: a chat gone
                    self.outage += bool(passing and wait > 128)  # cut short by the clock is not the network
                    if self.outage >= 3:
                        raise SystemExit(f"{QUIET} for over ten minutes (the network?). "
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

    def shift(self, talk, done_ids):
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
            path = self.cache / f"full_{chat['id']}.jsonl"
            if chat["id"] in done_ids and path.exists():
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
            tried, probes, heard = set(), 0, 0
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
                if got is None:                          # no answer is no verdict
                    continue
                msgs = _records(got, "messages", "results", "items")
                last = max((self.when(_get(m, "date", "time")) for m in msgs if _get(m, "date", "time")), default=None)
                times = stamps[cid]
                if last is not None and last.tzinfo is None and times[0].tzinfo is not None:
                    last = last.replace(tzinfo=times[0].tzinfo)
                if last is not None and last not in times:   # a message not read (a service one): no verdict
                    continue
                heard += 1
                alive = [h for h in alive if before(times, midnight - dt.timedelta(hours=h)) == last]
            if alive and heard:                          # nothing answered is no verdict, not UTC
                whole = [h for h in alive if h == int(h)] or alive
                by_month[month] = min(whole, key=abs)
        if not by_month:
            return {}
        overall = collections.Counter(by_month.values()).most_common(1)[0][0]
        hours = {"all": overall, **{m: h for m, h in by_month.items() if h != overall}}
        if self.left():                                  # probing cut short by the clock: again next run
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
        if got and got.get("id"):
            return got
        mine = self.call("my_profile")
        if not isinstance(mine, dict):
            raise SystemExit("tg-wrapped: Dictator's Telegram tools did not answer (" + str(self.shapes.get("my_profile error"))
                             + "). This command runs inside Dictator's VM, with Telegram connected.")
        user = mine.get("user") if isinstance(mine.get("user"), dict) else mine
        name = " ".join(str(x) for x in (_get(user, "first_name"), _get(user, "last_name")) if x) or _get(user, "name")
        got = {"id": _get(user, "id", "user_id"), "username": str(_get(user, "username") or "").lstrip("@"),
               "name": name or "", "avatar": None}
        if not got["id"]:
            raise SystemExit("tg-wrapped: Telegram did not return your account ID. Cannot safely exclude Saved Messages.")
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
                _pause(2)
        return pages or [self.call("list_chats", limit=100, **arguments)]

    def chats(self, me):
        """Every chat the account has, with the day of its last message. Shared by all years and both
        modes, and refreshed after six hours."""
        shared, mark = self.cache.parent / CHATS, self.cache.parent / (CHATS + ".complete")
        # A list Telegram cut short (a main list ending on a round hundred) is kept only briefly, so the
        # next run asks for it again.
        got = _load(shared, 6 if mark.exists() else 1 / 6)
        if "chats" in got:
            return self.named(_eligible_chats(got["chats"], me))
        main = self.listing()
        shown = sum(len(_records(page, "chats", "items")) for page in main)
        lists = main + self.listing(archived=True)
        mark.touch() if not (shown and shown % 100 == 0 and shown <= 100) else mark.unlink(missing_ok=True)
        for folder in _records(self.call("list_folders"), "folders"):   # chats the main list may not have loaded
            ref = _get(folder, "id", "title", "name")
            if ref is not None:
                lists.append(self.call("list_chats", limit=100, folder=str(ref)))
        # list_chats pages only the chats this client has loaded (often ~100 plus folders). Telegram's own
        # server lists reach further: every contact (a private chat to look in) and the groups and channels
        # the account has gone quiet in. Their last message is unknown, so every year looks in them.
        # list_contacts returns at most 500 and has no cursor; its query matches names and usernames, so past
        # 500 the rest come in by one letter or digit at a time (2026-12-17: 50 contacts with 5k messages lost).
        lists.append({"chats": [dict(c, type=c.get("type") or "private", last_message=None)
                                for c in _contacts(self.call)[0]]})
        # last_active is the account's own last activity there: no outgoing message is newer.
        lists.append({"chats": [dict(c, last_message=c.get("last_active")) for c in
                                _records(self.call("inactive_chats"), "chats", "items") if isinstance(c, dict)]})
        rows = [chat for listing in lists for chat in _records(listing, "chats", "items")]
        if not any(_get(row, "id", "chat_id") is not None for row in rows):
            raise SystemExit("tg-wrapped: Telegram listed no chats. Follow "
                             "~/.harness/plugins/tg-wrapped/references/collect.md by hand.")
        got = []
        for chat in _eligible_chats(rows, me):
            last = _get(chat, "last_message", "last_message_date", "last_date")
            last = _get(last, "date", "time") if isinstance(last, dict) else last
            got.append({"id": _get(chat, "id", "chat_id"), "title": str(_get(chat, "title", "name") or "Unknown"),
                        "kind": _chat_kind(chat, me), "unread": _int(_get(chat, "unread", "unread_count")) or 0,
                        "last": _local(last).date().isoformat() if last and _local(last) else None})
        _keep(shared, {"chats": got})
        return self.named(got)

    def named(self, chats):
        self.titles = {str(ch.get("id")): str(ch.get("title") or "") for ch in chats}
        return chats

    def in_year(self, chats):
        """Chats that can hold a message from this year: a chat whose last message is older cannot."""
        return [c for c in chats if not c.get("last") or c["last"] >= self.since]

    # -- counting without reading
    def total(self, **arguments):
        result = self.call("message_counts", **arguments)
        if result is None:
            return None
        return _int(result) if not isinstance(result, dict) else _int(_get(result, "count", "total", "matches", "messages"))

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
                if not give_up and result is None and self.failure == "never":
                    break                               # a denied read cannot load on a retry
                if isinstance(result, (dict, list)) and (_records(result, "messages", "items") or
                                                         not _get(result if isinstance(result, dict) else {}, "older_not_loaded")):
                    break
                tries += 1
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

    def read_chat(self, chat, me):
        """Every message of the year in one chat as rows; False if time ran out first.

        A chat too long for one run is kept as far as it got and picked up from there next time."""
        state = self.load(f"part_{chat['id']}.json") or {}
        part = self.cache / f"part_{chat['id']}.jsonl"
        rows = [json.loads(line) for line in part.read_text(encoding="utf-8").splitlines()] \
            if state.get("before") and part.exists() else []
        for page, cursor in self.pages(chat["id"], before=state.get("before") if rows else None):
            if page is None:
                _keep(part, text="".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
                self.save(f"part_{chat['id']}.json", {"before": cursor})
                return False
            for when, m in page:
                if _service(m):
                    continue
                rows.append(self.row(chat, when, m, me))
        rows.sort(key=lambda r: r["date"])
        _keep(self.cache / f"full_{chat['id']}.jsonl", text="".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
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

    def channel(self, chat):
        """A followed channel: posts this year and how many are still unread. An own channel: its posts."""
        name = f"channel2_{chat['id']}.json"
        if self.load(name) is not None:
            return True
        self.failure = None
        own = self.call("admin_log", chat=chat["id"], limit=1) is not None   # admins only: the user runs it
        if self.failure == "later":                      # no answer: ask next run, never take it for someone else's
            return False
        if own:
            rows = []
            for page, _cursor in self.pages(chat["id"], limit=3000):
                if page is None:
                    return False
                for when, m in page:
                    if _service(m):
                        continue
                    if _get(m, "outgoing", "out", "from_me") is False:   # an admin's channel: only your own posts
                        continue
                    rows.append({"post": chat["title"], "date": when.isoformat(timespec="seconds"),
                                 "views": _int(_get(m, "views")) or 0, "forwards": _int(_get(m, "forwards", "shares")) or 0,
                                 "comments": _int(_get(m, "comments", "comment_count", "replies")) or 0,
                                 "reactions": sum(r["count"] for r in _reactions(m))})
            self.save(name, rows)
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
        _same_account(me_info["id"])                     # kept from the last run: still this account?
        me = {str(x).lstrip("@") for x in (me_info["id"], me_info["username"], me_info["name"], "me") if x}
        everything = self.chats(me)
        chats = self.in_year(everything)
        talk = [c for c in chats if c["kind"] != "channel"]
        channels = [c for c in chats if c["kind"] == "channel"]
        self.say(f"{len(chats)} of {len(everything)} chats were active in {self.year}, {len(channels)} of them channels")
        todo = {"channels": 0, "reading": 0}
        if self.left():
            self.small_extras()                          # 1. calls, gifts, stories
        for chat in channels:                            # 2. channels read, own posts
            if not self.left() or not self.channel(chat):
                todo["channels"] += 1
        # 3. every chat read in full: in private chats Telegram's counts ignore dates, so only messages count
        done_ids = {c["id"] for c in talk if (self.cache / f"full_{c['id']}.jsonl").exists()}
        for chat in talk:
            if chat["id"] in done_ids:
                continue
            if not self.left() or not self.read_chat(chat, me):
                todo["reading"] += 1
                break
            done_ids.add(chat["id"])
            self.say(f"read {chat['kind']} chat {len(done_ids)} of {len(talk)}")
        return self.assemble(me_info, talk, channels, done_ids, todo)

    def assemble(self, me_info, talk, channels, done_ids, todo):
        lines, sent = [], 0
        hours = self.shift(talk, done_ids)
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
            full = self.cache / f"full_{chat['id']}.jsonl"
            if chat["id"] in done_ids and full.exists():
                text = local(full.read_text(encoding="utf-8"))
                lines.append(text)
                sent += text.count('"from_me": true')
        for row in self.load("extras-2.json") or []:
            lines.append(local(json.dumps(row, ensure_ascii=False)))
        posts = followed = 0
        for chat in channels:
            for row in self.load(f"channel2_{chat['id']}.json") or []:
                lines.append(local(json.dumps(row, ensure_ascii=False)))
                posts += "post" in row
                followed += "channel" in row
        _keep(self.out, text="".join(lines))
        _keep(self.out.parent / "profile.json", me_info)
        _keep(self.out.parent / "shapes.json", self.shapes, 1)
        done = not any(todo.values())
        report = {"out": str(self.out), "done": done, "year": self.year, "chats": len(talk), "messages": sent,
                  "channels": followed, "own_posts": posts,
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


def collect(argv):
    ap = argparse.ArgumentParser(prog="tg-wrapped collect",
                                 description="Collect a year from Dictator's Telegram tools into messages.jsonl.")
    ap.add_argument("--year", type=int, default=None, help="default: this year (last year when run in January)")
    ap.add_argument("--out", help="default: ~/tg-wrapped/messages-YEAR.jsonl")
    ap.add_argument("--tz", help="the user's time zone, e.g. Europe/London or +03:00; default: this machine's")
    ap.add_argument("--minutes", type=float, default=0.75, help="stop after this long (the agent's terminal cuts at 60 s); run again to continue")
    ap.add_argument("--fresh", action="store_true", help="forget what earlier runs collected")
    ap.add_argument("--since", help="start on this day (YYYY-MM-DD) instead of January 1: a short test run")
    a = ap.parse_args(argv)
    today = dt.date.today()
    year = a.year or _recap_year()
    out = Path(a.out or f"~/tg-wrapped/messages-{year}.jsonl").expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    run_name = str(year) + (f"-{a.since}" if a.since else "")
    mark = out.parent / ".collect" / f"fresh-{run_name}-{out.stem}"
    import time as _time
    if a.fresh and not (mark.exists() and _time.time() - mark.stat().st_mtime < 3600):
        # An agent repeats the very same command to continue: a fresh start counts once an hour.
        import shutil
        shutil.rmtree(out.parent / ".collect" / run_name, ignore_errors=True)
        (out.parent / ".collect" / CHATS).unlink(missing_ok=True)
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.touch()
    report = Collector(year, out, _zone(a.tz), a.minutes, since=a.since).run()
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["messages"] else 1


def _run_name(args):
    year = args[args.index("--year") + 1] if "--year" in args else None
    if "--fast" in args:
        return "fast" + (f"-{year}" if year else "")
    return year or str(dt.date.today().year)


def fast(argv):
    """tg-wrapped _fast [--year Y]: the whole history in one pass, counts only, one call per chat. With --year,
    the pass asks only the chats that can hold a message from Y, and fast_year then counts Y in them.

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
    c = Collector(dt.date.today().year, root / "fast.jsonl", minutes=600, cache="fast")
    me_info = c.profile()
    me = {str(x).lstrip("@") for x in (me_info["id"], me_info["username"], me_info["name"], "me") if x}
    me_ref = me_info["id"]
    _same_account(me_ref)                              # the profile is kept from the last run
    _keep(root / "profile.json", me_info)              # the card's header
    chats = c.chats(me)
    year = int(argv[argv.index("--year") + 1]) if "--year" in argv else None
    if year is not None:
        # A year's count asks only the chats that can hold a message from it: one whose last message is older
        # than the year's January 1 has none of it. Undated ones (contacts, most of them) are asked. The whole
        # account is all time's (--all): a year's count used to ask every chat first, half an hour on a big account.
        chats = [ch for ch in chats if not ch.get("last") or ch["last"] >= f"{year}-01-01"]
    store = root / ".collect" / "fast.json"
    done = _eligible_counts(store, {str(ch["id"]) for ch in chats})
    # The all-time counts a year's count did not ask stay for the next count of all time.
    others = {k: r for k, r in _load(store).items()
              if k not in done and _chat_kind(dict(r, id=k), me) != "saved"} if year else {}
    # Saved with the counts' own date, not the save's: a run that only took them up would make them look
    # new, and runs less than 12 hours apart would keep a count from days ago.
    at = store.stat().st_mtime if done or others else time.time()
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
                    _keep(store, {**others, **done}, at=at)
                    _same_account(me_ref)
                    report()
            pending = missed
            if not missed or attempt == 3:
                break
            _keep(store, {**others, **done}, at=at)
            _pause(30 * (attempt + 1))
    finally:                                             # stopped for any reason: what was counted stays
        _keep(store, {**others, **done}, at=at)

    def top(kind, n=10, by="mine"):
        rows = [(key, r) for key, r in done.items() if r["kind"] in kind and (r.get(by) or 0) > 0]
        rows.sort(key=lambda kr: -(kr[1].get(by) or 0))
        return [{"id": key, "title": r["title"], "mine": r.get("mine"), "posts": r.get("posts"),
                 "last": r.get("last")} for key, r in rows[:n]]

    by_kind = {}
    for r in done.values():
        if r.get("mine") and r["kind"] != "channel":
            k = by_kind.setdefault(r["kind"], {"chats": 0, "messages": 0})
            k["chats"] += 1
            k["messages"] += r["mine"]
    out = {"mode": "fast", "messages": sum(v["messages"] for v in by_kind.values()), "by_kind": by_kind,
           "chats_listed": len(chats), "chats_with_mine": sum(v["chats"] for v in by_kind.values()),
           "incomplete": len(pending), "no_answer": sum(ch["kind"] != "channel" for ch in refused),
           "account": str(me_ref),
           "top_people": top(("person",)), "top_groups": top(("group",)), "top_bots": top(("bot",), 5),
           "own_channels": top(("channel",), 10),
           "seconds": int(time.time() - began), "calls": c.calls_made - calls0}
    out["posts"] = sum(r.get("mine") or 0 for r in done.values() if r["kind"] == "channel")
    packs = year or dt.date.today().year
    extra = {}
    for key, get in (("made", lambda: _made(c, me)), (f"packs-{packs}", lambda: _packs(c, packs))):
        path = root / ".collect" / f"{key}.json"         # once a day: @Stickers is asked by message
        kept = _load(path, hours=24)
        if key == "made" and kept and "owned" not in kept:         # kept before the owned bots were asked
            kept = None
        extra[key[:5]] = kept or get()
        # A new answer only: saving a kept one again would date it today and never ask again. Unanswered
        # sticker stats are not kept: asked next time. A message the user refused is, for the day: Dictator
        # asks for each one every time, and a user who said no got the same two cards on every recap.
        if not kept and (key == "made" or extra[key[:5]]["rows"] or not extra[key[:5]]["sets"]
                         or extra[key[:5]].get("refused")):
            _keep(path, extra[key[:5]])
    out.update(extra)
    # A year's count is "finished" only once the year is done too. It asked the year's chats only, so it
    # leaves the all-time summary as it was.
    if year is not None:
        return fast_year(year, done, me, me_ref, root, extra, pending, refused)
    _keep(root / "summary-fast.json", out, 1)
    report(final=True)
    print(json.dumps({"finished": True, "run": "fast", "summary": str(root / "summary-fast.json"),
                      "incomplete": len(pending)}), flush=True)
    return 0


def fast_year(year, done, me, me_ref, root, extra=None, pending=(), refused=()):
    """One year on top of fast's pass over the year's chats. A chat with none of the user's messages ever, or quiet since
    before the year, has none in it either. Groups and channels count by date on Telegram's side; private
    chats ignore dates in search, so the year's part of them is read, newest first, down to January 1."""
    import time
    c = Collector(year, root / f"fast-{year}.jsonl", minutes=600, cache=f"fast-{year}")
    store = root / ".collect" / f"fast-{year}.json"
    eligible = set(done) | {str(ch["id"]) for ch in (*pending, *refused)}
    got = _eligible_counts(store, eligible)
    at = store.stat().st_mtime if got else time.time()       # the counts' own date, as in fast
    began, calls0 = time.time(), c.calls_made
    todo = [k for k, r in done.items() if r.get("mine")
            and (r.get("last") or "9999") >= c.since and (k not in got or "cursor" in got[k])]

    # A chat missed on the first pass never reaches todo. An existing complete count for this year
    # still covers it. Keep denied chats separate from retryable ones so the agent won't loop.
    def missing(chats):
        return sum(1 for ch in chats if ch["kind"] != "channel" and (ch.get("last") or "9999") >= c.since
                   and (str(ch["id"]) not in got or "cursor" in got[str(ch["id"])]))

    incomplete, no_answer = missing(pending), missing(refused)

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
                if row is None or "cursor" in row:
                    if c.failure == "later" or (row is not None and c.failure != "never"):
                        missed.append(key)
                    elif done[key]["kind"] != "channel":
                        no_answer += 1
                if row is not None:
                    got[key] = dict(row, title=done[key]["title"], kind=done[key]["kind"])
                if n % 20 == 0:
                    _keep(store, got, at=at)
                    _same_account(me_ref)
                    print(json.dumps({"done": False, "current": {"run": f"fast-{year}", "left": {"chats": len(todo) - n}},
                                      "calls": c.calls_made - calls0, "seconds": int(time.time() - began)}), flush=True)
            todo = missed
            if not missed or attempt == 3:
                break
            _keep(store, got, at=at)
            _pause(30 * (attempt + 1))
    finally:
        _keep(store, got, at=at)

    # The views of the year's posts in the user's own channels: Telegram's stats keep three months only.
    seen = root / ".collect" / f"views-{year}.json"
    views = _load(seen, hours=24)
    if not views:
        for key, r in done.items():
            if r.get("kind") == "channel" and r.get("own"):
                total = 0
                for page, _cursor in c.pages(int(key) if key.lstrip("-").isdigit() else key, give_up=False):
                    if page is None:
                        total = None
                        break
                    total += sum(_int(_get(m, "views", "view_count")) or 0 for _when, m in page)
                if total is not None:
                    views[key] = total
        _keep(seen, views)

    def top(kinds, n=10):
        rows = sorted(((key, r) for key, r in got.items() if r["kind"] in kinds and r.get("mine")),
                      key=lambda kr: -kr[1]["mine"])
        return [{"id": key, **{k: r.get(k) for k in ("title", "mine", "theirs")}} for key, r in rows[:n]]
    by_kind = {}
    for r in got.values():
        if r.get("mine") and r["kind"] != "channel":
            k = by_kind.setdefault(r["kind"], {"chats": 0, "messages": 0})
            k["chats"], k["messages"] = k["chats"] + 1, k["messages"] + r["mine"]
    out = {"mode": "fast", "year": year, "messages": sum(v["messages"] for v in by_kind.values()), "by_kind": by_kind,
           "posts": sum(r["mine"] or 0 for r in got.values() if r["kind"] == "channel"),
           "top_people": top(("person",)), "top_groups": top(("group",)), "top_bots": top(("bot",), 5),
           "own_channels": top(("channel",)), "seconds": int(time.time() - began), "calls": c.calls_made - calls0,
           "incomplete": incomplete + len(todo), "no_answer": no_answer,
           "account": str(me_ref), "views": sum(views.values()), **(extra or {})}
    path = root / f"summary-fast-{year}.json"
    _keep(path, out, 1)
    print(json.dumps({"finished": True, "run": f"fast-{year}", "summary": str(path), "incomplete": out["incomplete"]}),
          flush=True)
    return 0


def _fast_summary(root, year, needed=True):
    """(summary of a fast run, profile) for a year or all time; None for a summary that is not there or is
    another account's, unless it is needed: then a plain stop that says what to run."""
    path = root / f"summary-fast{f'-{year}' if year else ''}.json"
    f = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    mark = root / ".account"
    if f and f.get("account") and mark.exists() and mark.read_text().strip() not in ("", f["account"]):
        if needed:
            raise SystemExit("tg-wrapped: this summary is another Telegram account's. Run tg-wrapped start for this one.")
        f = None
    # A pre-upgrade summary can bypass chat discovery when sharing or replaying a recap.
    if f and (f.get("by_kind") or {}).get("saved"):
        f = None
    if f is None and needed:
        raise SystemExit(f"tg-wrapped: nothing counted to draw yet. Run tg-wrapped start --fast"
                         f"{f' --year {year}' if year else ''} and wait for finished.")
    me = json.loads((root / "profile.json").read_text(encoding="utf-8")) if (root / "profile.json").exists() else {}
    return f, me


# The live recap: the user's numbers and words go into one line of widget/recap.loom.
RECAP = {
    "en": {"recap": "Telegram Recap", "sent": "You sent", "in": "in {year}", "in_ever": "in total",
           "partial": "Totals are partial: {n} {chats} couldn't be read.",
           "stopped": "The recap card didn't come: Dictator's widget compiler stopped. Quit Dictator (⌘Q), "
                      "open it again and send /wrapped: what was counted is kept.",
           "allTime": "all time", "wrote": "You wrote to", "posted": "You posted",
           "postsIn": "in your channels", "views": "views in your channels",
           "stars": "Stars on balance", "worth": "worth {n} Stars", "since": "since {d}",
           "bot": "favorite bot", "contacts": "contacts", "allOn": "all {what}",
           "spentOn": {"gift": "on gifts", "reaction": "on reactions", "subscription": "on subscriptions",
                       "message": "on messages", "payment": "on purchases"}, "strangers": "people outside contacts you wrote to",
           "packsTop": "Your stickers and emoji were used", "new": "{n} new in {year}",
           "h": "h", "min": "min", "s": "s",
           "months": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]},
    "ru": {"recap": "Итоги Telegram", "sent": "Вы отправили", "in": "за {year} год", "in_ever": "за всё время",
           "partial": "Итоги неполные: {n} {chats} не удалось прочитать.",
           "stopped": "Карточка итогов не пришла: у Dictator остановился компилятор виджетов. Закройте Dictator "
                      "(⌘Q), откройте снова и отправьте /wrapped: посчитанное сохранено.",
           "allTime": "за всё время", "wrote": "Вы написали", "posted": "Вы опубликовали",
           "postsIn": "в своих каналах", "views": "просмотры в каналах", "stars": "звёзды на балансе",
           "worth": "на {n} звёзд", "since": "с {d}", "bot": "любимый бот",
           "contacts": "контакты", "allOn": "всё {what}",
           "spentOn": {"gift": "на подарки", "reaction": "на реакции", "subscription": "на подписки",
                       "message": "на сообщения", "payment": "на покупки"},
           "strangers": "не из контактов, кому вы писали", "packsTop": "Ваши стикеры и эмодзи отправили",
           "new": "{n} новых за {year}", "sep": "\u202f",
           "h": "ч", "min": "мин", "s": "с",
           "months": ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]},
}


def _loom(value):
    """A JSON-like value as a Loom literal."""
    if value is None:
        return "nil"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else repr(float(value))
    if isinstance(value, str):
        return '"' + re.sub(r"[\x00-\x1f]", " ", value.replace("\\", "\\\\").replace('"', '\\"')) + '"'
    if isinstance(value, dict):
        return "[" + ", ".join(f"{_loom(str(k))}: {_loom(v)}" for k, v in value.items()) + "]" if value else "[:]"
    return "[" + ", ".join(_loom(v) for v in value) + "]"


def _walk(x, key=""):
    """Every (key, value) in a tool's answer, depth first; a list's items come under the list's key."""
    for k, v in x.items() if isinstance(x, dict) else ((key, v) for v in x) if isinstance(x, list) else ():
        yield str(k).lower(), v
        yield from _walk(v, str(k).lower())


def _number(x, *keys):
    """The first number under one of keys, in that order, anywhere in an answer."""
    for key in keys:
        for k, v in _walk(x):
            if k == key and not isinstance(v, (list, bool)) and _int(v) is not None:
                return _int(v)
    return None


def _views(x):
    """The total of the views series in an audience_stats answer."""
    for k, v in _walk(x):
        if isinstance(v, dict) and (k == "views" or str(v.get("name")).lower() == "views") and _int(v.get("total")):
            return _int(v["total"])
    return None


def _made(c, me):
    """Bots and mini apps made through @BotFather and sets started in @Stickers, by year: both chats read
    whole (a few calls), nothing sent. A bot made in @BotFather's chat is dated by its "Congratulations on
    your new bot" there; one made in @BotFather's mini app leaves nothing in the chat, so the bots the user
    owns (my_bots, one approval) are added, dated by their ids (_bot_days)."""
    out, dated = {"bots": {}, "apps": {}, "sets": {}}, []
    for bot in ("@BotFather", "@Stickers"):
        before = None
        for _ in range(80):
            got = c.call("read_messages", chat=bot, limit=100, **({"before": before} if before else {}))
            msgs = _records(got, "messages", "items")
            for m in msgs:
                text, mine = str(_get(m, "text", "message") or ""), _from_me(m, me)
                kind = ("bots" if not mine and "Congratulations on your new bot" in text else
                        "apps" if mine and text.startswith("/newapp") else
                        "sets" if mine and re.match(r"/new(pack|emojipack|video|animated|masks)\b", text) else "")
                when = c.when(_get(m, "date", "time", "timestamp"))
                if kind and when:
                    out[kind][str(when.year)] = out[kind].get(str(when.year), 0) + 1
                if kind == "bots" and when:            # its link, and its id from its token: the token is not kept
                    link, token = re.search(r"t\.me/(\w+)", text), re.search(r"\b(\d{5,}):[\w-]{30,}", text)
                    dated.append({"name": link.group(1).lower() if link else "", "day": when.date(),
                                  "id": int(token.group(1)) if token else None})
            ids = [i for i in (_int(_get(m, "id", "message_id")) for m in msgs) if i]
            before = _get(got, "next_before") if isinstance(got, dict) else None
            before = before or (min(ids) if len(msgs) >= 100 else None)
            if not before:
                break
    owned = [{"name": str(_get(b, "username", "bot", "handle") or "").lstrip("@").lower(),
              "id": _int(_get(b, "id", "user_id", "bot_id"))} for b in _records(c.call("my_bots"), "bots", "items")]
    for b in owned:                                     # a list without ids: the id from the bot's profile
        if not b["id"] and b["name"]:                   # (chat_info needs no approval)
            b["id"] = _int(_get(c.call("chat_info", chat="@" + b["name"]), "id", "user_id", "chat_id"))
    for day in _bot_days(owned, dated, dt.date.today()):
        y = str(day.year) if day else "?"
        out["bots"][y] = out["bots"].get(y, 0) + 1
    out["owned"] = len(owned)
    return out


def _bot_days(owned, dated, today):
    """The day each owned bot that @BotFather's chat does not date was made: owned is [{name, id}], dated
    [{name, id, day}] from the chat, where a renamed bot is known by its id. Telegram hands out ids in order,
    so such a bot's day goes in proportion to its id between the dated bots around it, and past them at their
    own pace (ids a day, oldest to newest). None where nothing dates it."""
    ids = {b["name"]: b["id"] for b in owned if b["name"] and b["id"]}
    known = sorted({(d["id"] or ids[d["name"]], d["day"]) for d in dated if d["id"] or d["name"] in ids})
    names, seen = {d["name"] for d in dated if d["name"]}, {k[0] for k in known}
    pace = (known[-1][0] - known[0][0]) / (known[-1][1] - known[0][1]).days \
        if len(known) > 1 and known[-1][1] > known[0][1] and known[-1][0] > known[0][0] else None
    days = []
    for b in owned:
        if b["name"] in names or b["id"] in seen:
            continue
        if not b["id"]:
            days.append(None)
            continue
        lo = max((k for k in known if k[0] < b["id"]), default=None)
        hi = min((k for k in known if k[0] > b["id"]), default=None)
        if lo and hi:
            day = lo[1] + (hi[1] - lo[1]) * ((b["id"] - lo[0]) / (hi[0] - lo[0]))
        elif pace and (lo or hi):
            day = (lo or hi)[1] + dt.timedelta(days=(b["id"] - (lo or hi)[0]) / pace)
        else:                                           # one dated bot: newer than it is its day or later
            day = lo[1] if lo and lo[1].year == today.year else None
        days.append(min(day, today) if day else None)
    return days


def _ask_stickers(c, texts, wanted):
    """Say texts to @Stickers one by one; its answer to the last, if it holds wanted. Only replies newer than
    the newest message before each text count. Dictator asks the user to allow each message."""
    def newer(than):                                    # the bot's messages after id than, and the newest id
        got = _records(c.call("read_messages", chat="@Stickers", limit=10), "messages", "items")
        top = max([_int(_get(m, "id", "message_id")) or 0 for m in got] or [0])
        return [m for m in got if (_int(_get(m, "id", "message_id")) or 0) > than
                and not _get(m, "outgoing", "out", "from_me")], top
    reply = None
    for text in texts:
        top = newer(0)[1]
        if c.call("send_message", chat="@Stickers", text=text) is None:    # not allowed: no more asking
            print(json.dumps({"stickers": "not sent", "why": c.shapes.get("send_message error")}), flush=True)
            c.stickers_refused = True
            return None
        reply = None
        for _ in range(20):
            _pause(1.5)
            got, _top = newer(top)
            if got:
                _pause(2)                                # a long answer comes in several messages
                got, _top = newer(top)
                got.sort(key=lambda m: _int(_get(m, "id", "message_id")) or 0)
                reply = "\n".join(str(_get(m, "text", "message") or "") for m in got)
                break
        if reply is None:
            return None
    return reply if wanted.lower() in reply.lower() else None


def _packs(c, year):
    """The user's own sticker and emoji sets: how many, and for @Stickers' top five (/packtop) the uses and
    installs in the year and ever. @Stickers answers messages only: 1 + 3 per set, each allowed by the user;
    refused says the user did not allow one."""
    sets = _records(c.call("my_sticker_sets", action="list"), "sets", "items")
    out = {"sets": len(sets), "rows": []}
    by = {str(_get(x, "title") or "").strip(): x for x in sets}
    top = _ask_stickers(c, ["/packtop 5"], "#1") if sets else None

    def num(text, label):
        hit = re.search(label + r":\s*([\d,. \u202f]+)", text or "")
        return int(re.sub(r"\D", "", hit.group(1)) or 0) if hit else 0
    for title in re.findall(r"^#\d+\s+(.+)$", top or "", re.M)[:5]:
        x = by.get(title.strip())
        short = _get(x or {}, "short_name", "name")
        total = _ask_stickers(c, ["/packstats", short], "Total usage") if short else None
        part = total and _ask_stickers(c, [str(year)], str(year))
        if total:
            out["rows"].append({"name": title.strip(), "kind": _get(x, "kind") or "stickers",
                                "uses": num(part, "Usage"), "installs": num(part, "Installed"),
                                "ever": num(total, "Total usage"), "ever_installs": num(total, "Total installed")})
    if getattr(c, "stickers_refused", False):
        out["refused"] = True
    return out


SPENT_ON = (("gift", "gift"), ("reaction", "reaction"), ("subscri", "subscription"), ("message", "message"),
            ("payment", "payment"), ("purchase", "payment"), ("media", "payment"), ("bot", "payment"))


def _spent(ask, year):
    """The Stars the user spent in the year (or ever): the outgoing transactions of stars_history, a page of
    100 at a time, by what they went on (SPENT_ON; the rest is "other"). A withdrawal is not spending. None if
    Telegram did not answer."""
    stars, kinds, offset = 0, collections.Counter(), 0
    dates = {"from_date": f"{year}-01-01", "until_date": f"{year}-12-31"} if year else {}
    for _ in range(30):
        page = ask("stars_history", direction="outgoing", limit=100, offset=offset, **dates)
        if page is None:
            return {"stars": stars, "kinds": dict(kinds)} if stars else None
        for x in _records(page, "transactions", "items"):
            kind, amount = str(_get(x, "kind", "type") or "").lower(), _int(_get(x, "amount", "stars")) or 0
            if amount < 0 and "withdraw" not in kind:
                stars += -amount
                kinds[next((name for word, name in SPENT_ON if word in kind), "other")] += -amount
        offset = _get(page, "next_offset") if isinstance(page, dict) else None
        if not offset or not _get(page, "more"):
            break
    return {"stars": stars, "kinds": dict(kinds)}


def _extra_data(root, f, year):
    """Fetch once for both languages. Cache successful Telegram replies for a day."""
    path = root / ".collect" / f"extras-{year or 'all'}.json"
    raw = _load(path, hours=24)

    def ask(tool, **arguments):
        try:
            return harness(tool, arguments, timeout=90)
        except Exception:
            return None
    if not raw:
        done = _load(root / ".collect" / "fast.json", hours=24 * 366)
        ids = {r.get("title"): k for k, r in done.items() if r.get("kind") == "channel"}
        own = [ids[c["title"]] for c in f.get("own_channels") or [] if c.get("mine") and c.get("title") in ids][:3]
        contacts, total = _contacts(ask)
        raw = {"stars": ask("stars_balance"), "gifts": ask("profile_gifts", limit=50), "spent": _spent(ask, year),
               "views": [ask("audience_stats", chat=int(k) if k.lstrip("-").isdigit() else k, graphs=["views"],
                             from_date=f"{year}-01-01") for k in own] if year else [],
               "contacts": {"total": total or len(contacts), "ids": [str(_get(c, "id", "chat_id")) for c in contacts]},
               "calls": ask("recent_calls", limit=100), "stories": ask("story_archive", limit=100)}
        if raw["stars"] is not None or raw["gifts"] is not None:      # Telegram answered
            path.parent.mkdir(parents=True, exist_ok=True)
            _keep(path, raw)
    else:                                                # kept before some of them were asked: ask those
        late = {"spent": lambda: _spent(ask, year), "calls": lambda: ask("recent_calls", limit=100),
                "stories": lambda: ask("story_archive", limit=100)}
        got = {k: late[k]() for k in late if k not in raw}
        raw.update({k: v for k, v in got.items() if v is not None})
        if any(v is not None for v in got.values()):
            _keep(path, raw)
    return raw


def _more(root, me, f, year, w, t, raw=None):
    """Up to six additional facts from a single snapshot, in the requested language."""
    if raw is None:
        raw = _extra_data(root, f, year)
    out = []

    def year_of(x):                                     # Unix seconds (calls) or an ISO date (stories), local
        when = _local(_get(x, "date", "time", "timestamp"))
        return when.year if when else None

    def cut(listed, whole=None):
        """The newest 100 come, not the year's: a full list whose oldest one is of the year holds only some
        of them, and their counts get a +. In January the newest are partly this year's."""
        years = [y for y in map(year_of, listed) if y]
        return len(listed) >= 100 and (whole is None or whole > len(listed)) and (
            not year or min(years, default=0) >= year)

    def fact(v, label, i, sub=""):
        out.append({"v": v, "l": label, "s": sub, "i": i})
    answers = [v for v in raw.get("views") or [] if _views(v)]
    views = sum(_views(v) for v in answers)
    start = min((g["from"][:10] for v in answers for k, g in _walk(v) if k == "views" and isinstance(g, dict)
                 and str(g.get("from"))[:2] == "20"), default="")          # Telegram keeps only the last months
    if f.get("views"):                                   # the year's posts, counted by the year's run
        fact(w.num(f["views"]), t["views"], "eye.fill")
    elif views:
        fact(w.num(views), t["views"], "eye.fill",
             t["since"].format(d=w.day(start)) if year and start > f"{year}-01-01" else "")
    told = _records(raw.get("stories"), "stories", "items")      # the newest 100, with their views
    stories = [x for x in told if not year or year_of(x) == year]
    whole = _int(_get(raw.get("stories"), "total")) or 0
    n = len(stories) if year else max(len(stories), whole)
    if n:
        views = sum(_int(_get(x, "views")) or 0 for x in stories)
        more = bool(year) and cut(told, whole or None)
        fact(w.num(n) + "+" * more, w.plural("story", n), "circle.dashed",
             f'{w.num(views)}{"+" * more} {w.plural("view", views)}' if views and n == len(stories) else "")
    made = f.get("made") or {}

    def mine(kind):                                     # made in the year, or ever
        got = made.get(kind) or {}
        return int(got.get(str(year)) or 0) if year else sum(got.values())
    bots, apps, ever = mine("bots"), mine("apps"), sum((made.get("bots") or {}).values())
    if bots:
        fact(w.num(bots), w.plural("madebot", bots), "hammer.fill",
             f'{w.num(apps)} {w.plural("app", apps)}' if apps else
             f'{w.num(ever)} {t["allTime"]}' if year and ever > bots else "")
    gifts = _records(raw.get("gifts"), "gifts", "items")
    count = _int(_get(raw.get("gifts"), "count", "total")) or len(gifts)
    worth = sum(_number(g, "stars", "stars_value", "value", "star_count") or 0 for g in gifts)
    if count:
        label = w.plural("gift", count) + (" received" if w.lang == "en" else " в профиле")
        fact(w.num(count), label, "gift.fill", t["worth"].format(n=w.num(worth)) * bool(worth))
    spent = raw.get("spent") or {}
    if spent.get("stars"):
        on, most = max((spent.get("kinds") or {}).items(), key=lambda kv: kv[1], default=("", 0))
        what = t["spentOn"].get(on, "")
        fact(w.num(spent["stars"]), w.plural("spentstar", spent["stars"]), "cart.fill",
             (t["allOn"].format(what=what) if most >= spent["stars"] else f"{w.num(most)} {what}") if what else "")
    listed = _records(raw.get("calls"), "calls", "items")       # the newest 100; calls in a row come as one, with a count

    def took(x):                                        # Dictator's duration_seconds, or what the full mode reads too
        return _int(_get(x, "duration_seconds", "duration", "seconds", "length")) or 0
    talked = [x for x in listed if (not year or year_of(x) == year) and took(x) > 0]
    if talked:
        n = sum(_int(_get(x, "count")) or 1 for x in talked)
        more = cut(listed)
        fact(w.num(n) + "+" * more, w.plural("call", n), "phone.fill",
             w.span(sum(took(x) for x in talked)) + "+" * more)
    stars = _number(raw.get("stars"), "balance", "stars", "amount")
    if stars:
        fact(w.num(stars), t["stars"], "star.fill")
    bot = (f.get("top_bots") or [{}])[0]
    if bot.get("mine"):
        fact(bot.get("title") or "?", t["bot"], "heart.fill",
             f'{w.num(bot["mine"])} {w.plural("message", bot["mine"])}')
    sets, new = int((f.get("packs") or {}).get("sets") or 0), mine("sets")
    if sets:
        fact(w.num(sets), w.plural("set", sets), "face.smiling.inverse",
             t["new"].format(n=w.num(new), year=year) if year and new else "")
    c = raw.get("contacts") or {}
    if c.get("total"):
        fact(w.num(c["total"]), t["contacts"], "person.crop.circle.fill")
    known = set(c.get("ids") or [])
    if known and len(known) >= c["total"]:
        store = _load(root / ".collect" / (f"fast-{year}.json" if year else "fast.json"), hours=24 * 366)
        strangers = sum(1 for k, r in store.items() if r.get("kind") == "person" and r.get("mine") and k not in known)
        if strangers:
            fact(w.num(strangers), t["strangers"], "hand.wave.fill")
    return out[:6]


def _short(value, limit=56):
    """Bound user-controlled text before it goes in the 16 KiB initial state."""
    value = " ".join((value or "").split())
    return value if len(value) <= limit else value[:limit - 1] + "…"


def _paper_data(root, me, f, year, poster):
    """The public result is shared by all three layouts. Only the live widget needs the rankings."""
    kinds = f.get("by_kind") or {}
    chats = {k: int((kinds.get(k) or {}).get("chats") or 0) for k in ("person", "group", "bot")}
    n, posts = int(f.get("messages") or 0), int(f.get("posts") or 0)
    first = (me.get("name") or "").split()
    handle = str(me.get("username") or "").strip().lstrip("@")
    data = {"head": _short(first[0], 24) if first else "", "handle": "@" + handle if handle else "",
            "year": str(year or ""), "messages": fmt(n),
            # each row with the emoji of Telegram's own folder for it, which the posters put before it
            "stats": [{"e": e, "en": en, "ru": ru, "v": fmt(value)} for e, en, ru, value in (
                ("👤", "People", "Собеседники", chats["person"]), ("👥", "Groups", "Группы", chats["group"]),
                ("🤖", "Bots", "Боты", chats["bot"]), ("📢", "Channel posts", "Посты в каналах", posts))]}
    for lang, t in RECAP.items():
        data[lang] = {"recap": t["recap"], "sent": Words(lang).plural("sentmsg", n)}
    if poster:
        return data

    def top(key, limit):
        rows = [r for r in f.get(key) or [] if r.get("mine")]
        return [{"name": _short(r.get("title")) or "?", "v": fmt(r["mine"])} for r in rows[:limit]]

    people, groups, channels = top("top_people", 3), top("top_groups", 5), top("own_channels", 3)
    split = []
    for key, en, ru, color in (("person", "Private chats", "Личные чаты", "#077BD7"),
                               ("group", "Groups", "Группы", "#70C1FA"), ("bot", "Bots", "Боты", "#B5DEFC")):
        amount = int((kinds.get(key) or {}).get("messages") or 0)
        if amount:
            split.append({"kind": key, "en": en, "ru": ru, "n": amount, "v": fmt(amount), "color": color})
    other = n - sum(x["n"] for x in split)
    if other > 0:
        split.append({"kind": "other", "en": "Other", "ru": "Другое", "n": other, "v": fmt(other), "color": "#50677F"})
    largest = max(split, key=lambda x: x["n"], default={"n": 0, "kind": ""})
    key = "uses" if year else "ever"
    sets = sorted((r for r in (f.get("packs") or {}).get("rows") or [] if r.get(key)), key=lambda r: -r[key])[:5]
    uses = sum(r[key] for r in sets)
    installs = sum(int(r.get("installs" if year else "ever_installs") or 0) for r in sets)   # of the same packs
    raw = _extra_data(root, f, year)
    for lang, t in RECAP.items():
        w = Words(lang)
        more = _more(root, me, f, year, w, t, raw)
        # Lead with gifts when present. Keep the date/coverage notes alongside the other facts.
        more.sort(key=lambda x: x["i"] != "gift.fill")
        data[lang].update(message=w.plural("message", n), group=w.plural("group_in", chats["group"]),
                          person=w.plural("person", chats["person"]), post=w.plural("post", posts),
                          times=w.plural("time", uses), more=[{**x, "v": _short(x["v"])} for x in more])
    pages = [("sent", True), ("split", len(split) > 1), ("people", people), ("groups", groups),
             ("channels", posts and channels), ("stickers", sets), ("more", data["en"]["more"]), ("final", True)]
    data.update(thisYear=year == dt.date.today().year, pages=[p for p, keep in pages if keep],
                split=split, largest=largest["kind"],
                percent=round(100 * largest["n"] / n) if n else 0, people=people, groups=groups, channels=channels,
                uses=fmt(uses), installs=fmt(installs) if installs else "", pack=_short(sets[0]["name"]) if sets else "",
                share=round(100 * sets[0][key] / uses) if uses else 0)
    return data


# Profile photos in the live recap. A message widget draws no image files and no vector art, but it draws pixel
# art declared in its own source (Loom's game art), so the photos go in as that: cut square, shrunk to twice the
# points they are drawn at (sharp on a Retina screen), in at most 60 colours, one character a pixel. recap.loom
# keeps a one-pixel sheet for each and draws a silhouette where data.faces has 0.
FACES = {"me": 46, "p0": 30, "p1": 30, "p2": 30}         # sheet: the points it is drawn at
FACE_KEYS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
FACE_COLOURS = 60          # Dictator refuses a palette of more: "pixels palette: has 1…60 colours"
FACE_TIME = 10      # seconds the photos may take, all of them: the send that follows needs the rest
# A poster is the user's own picture, so it has their photo (and no one else's) and Telegram's plane, as the chat
# has: preview_widget draws both as Telegram does (seen in Telegram), and a silhouette in the photo's place read as
# a stand-in. preview_widget lays a widget out as wide as it is asked (200 to 600 pt) and draws two pixels a
# point: at its default 360 a Story was 720 × 1280 and looked soft full screen, so a Story is laid out 540 wide
# (1080 × 1920) and a chat's picture 600 (1200 × 676). The photo is cut to the points its circle has there: a
# Story's 68 at one and a half times its design size, a chat card's 72 at 600/720 of its own.
POSTER_WIDTH = {"story": 540, "card": 600}
POSTER_FACE = {"story": 102, "card": 60}


def _bare(source):
    """A poster's source without its comment lines, the blocks' markers kept: the room lets the photo in at two
    pixels a point. The template keeps them; they are for whoever reads it, not for the renderer."""
    return "".join(line for line in source.splitlines(keepends=True)
                   if not line.lstrip().startswith("//") or re.match(r"// </?\w+>", line))
POSTER_FACE_TIME = 5   # seconds the photo may take: drawing the picture and sending it need the rest of the tap's
# The flight lines without vector art, for page previews and a recap Telegram refused its vector art in: bars with
# round ends laid along the template's own curves, 4 units apiece and as long again as the line is thick, so
# they meet, in the colour the see-through line has over the paper (blue at 0.45 on #FCFDFF).
PLAIN_PLANE = """component Plane(size) {
    Image("paperplane.fill").color("#2FA6F7").frame(width: size, height: size * 166 / 200)
}
component Bars(list, unit, thick, w, h) {
    ZStack(alignment: .topLeading) {
        for d, i in slice(list, 0, 96) key i {
            Rect().fill("#8EC2ED").frame(width: d[2] * unit, height: thick * unit).cornerRadius(thick * unit / 2)
                .rotation(d[3]).offset(x: d[0] * unit, y: d[1] * unit)
        }
    }.frame(width: w * unit, height: h * unit)
}
let trailBars = TRAIL_BARS
let loopBars = LOOP_BARS
component Trail(size) {
    Bars(list: trailBars, unit: size / 146, thick: 2.2, w: 146, h: 74)
}
component Loop(size) {
    Bars(list: loopBars, unit: size / 120, thick: 1.9, w: 120, h: 42)
}"""


def _bars(d, thick, step=4.0):
    """[left, top, length, degrees] of bars along an SVG path of M and C commands, in its own units."""
    n = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", d)]
    line = [(n[0], n[1])]
    for i in range(2, len(n) - 5, 6):
        (x0, y0), (x1, y1, x2, y2, x3, y3) = line[-1], n[i:i + 6]
        for k in range(1, 201):
            t, u = k / 200, 1 - k / 200
            line.append((u ** 3 * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t ** 3 * x3,
                         u ** 3 * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * y3))
    marks, walked, due = [line[0]], 0.0, step
    for a, b in zip(line, line[1:]):
        gap = math.dist(a, b)
        while walked + gap >= due:
            f = (due - walked) / gap
            marks.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
            due += step
        walked += gap
    if math.dist(marks[-1], line[-1]) > 0.05:
        marks.append(line[-1])
    rows = []
    for (ax, ay), (bx, by) in zip(marks, marks[1:]):
        length = math.dist((ax, ay), (bx, by)) + thick
        rows.append([round((ax + bx - length) / 2, 1), round((ay + by - thick) / 2, 1), round(length, 1),
                     round(math.degrees(math.atan2(by - ay, bx - ax)), 1)])
    return rows


def _plain_plane(block):
    paths = dict(re.findall(r'^let (trail|loop)Path = "([^"]+)"$', block, flags=re.M))
    return (PLAIN_PLANE.replace("TRAIL_BARS", _loom(_bars(paths["trail"], 2.2)))
            .replace("LOOP_BARS", _loom(_bars(paths["loop"], 1.9))))


# What the script cuts the template's blocks down to: a recap without photos, a page preview (shared, so no one's
# photo and nothing Telegram might draw only in the chat) and a recap Telegram refused them in; and for a poster,
# the live pages it never draws.
CUT = {"faces": "component Face(sheet, size) {\n    Rect().fill(paper).frame(width: size, height: size)\n}",
       "plane": _plain_plane,
       "live": "component Recap(s, t) {\n    Rect().fill(paper).frame(width: 1, height: 1)\n}"}


def _cut(source, *blocks):
    """The source with each block, from its // <block> line to its // </block> line, cut to the plain part."""
    for block in blocks:
        plain = CUT[block]
        source, hits = re.subn(rf"^// <{block}>.*?^// </{block}>$",
                               lambda m: plain(m.group(0)) if callable(plain) else plain, source, count=1,
                               flags=re.M | re.S)
        if hits != 1:
            raise SystemExit("tg-wrapped: the widget template is damaged; install the plugin again.")
    return source


def _photo(ref=None, timeout=10):
    """A profile photo as an RGB picture: the user's own without ref, else that chat's. None without one,
    without Pillow, or when Telegram says no: the recap keeps its silhouette."""
    import base64
    import io
    try:
        from PIL import Image
        got = harness("profile_photo", {"chat": ref} if ref else {}, timeout=timeout)
        return Image.open(io.BytesIO(base64.b64decode(got["data"]))).convert("RGB")
    except Exception:
        return None


def _pixels(sheet, picture, px):
    """A photo as Loom pixel art px × px and the sheet that shows it, each on one line (pixel data ignores
    whitespace, so the rows need no breaks)."""
    from PIL import Image
    w, h = picture.size
    side = min(w, h)
    square = picture.crop(((w - side) // 2, (h - side) // 2, (w - side) // 2 + side, (h - side) // 2 + side))
    small = square.resize((px, px), getattr(Image, "Resampling", Image).LANCZOS)
    indexed = small.quantize(colors=FACE_COLOURS, method=0)          # median cut, Floyd–Steinberg dithering
    pixels, rgb = indexed.tobytes(), indexed.getpalette()
    keys = {i: FACE_KEYS[n] for n, i in enumerate(sorted(set(pixels)))}
    palette = ", ".join(f'"{keys[i]}": "#{rgb[3 * i]:02X}{rgb[3 * i + 1]:02X}{rgb[3 * i + 2]:02X}"' for i in keys)
    data = "".join(keys[i] for i in pixels)
    return (f'pixels {sheet}Art(palette: [{palette}], size: [{px}, {px}], data: "{data}")',
            f'spritesheet {sheet}(image: "{sheet}Art", frame: {px}, clips: ["still": ["frames": [0]]])')


def _people_ids(root, f, year):
    """The chat ids of the recap's people, in its order. A summary from before ids were kept finds them by name
    in the count's chat lists, and only where one chat has that name: a photo of someone else is worse than none."""
    rows = [r for r in f.get("top_people") or [] if r.get("mine")][:3]
    named = {}
    if not all(r.get("id") for r in rows):
        for store in {f"fast-{year}.json" if year else "fast.json", "fast.json"}:
            for key, r in _load(root / ".collect" / store, hours=24 * 366).items():
                if r.get("kind") == "person":
                    named.setdefault(r.get("title"), set()).add(key)
    ids = []
    for r in rows:
        same = named.get(r.get("title")) or set()
        ids.append(r.get("id") or (next(iter(same)) if len(same) == 1 else None))
    return ids


def _faces(root, f, year, until):
    """{sheet: picture}: the user's own photo and the top people's, asked until the time.time() given; a sheet
    without a photo is left out."""
    import time
    pictures = {}
    for sheet, ref in [("me", None), *((f"p{i}", ref) for i, ref in enumerate(_people_ids(root, f, year)))]:
        left = until - time.time()
        if left < 1:
            break
        if sheet == "me" or ref:
            pictures[sheet] = _photo(ref, timeout=left)
    return {sheet: picture for sheet, picture in pictures.items() if picture is not None}


def _with_faces(source, pictures, data, points=None):
    """The recap's source with the photos in, as sharp as fits Loom's 64 KiB: two pixels a point, else one and
    a half, else one. None when even that does not fit. A sprite's scale is a constant, so the sheets' density is
    written into them: each draws at the points it was cut for (points, else FACES; faceSizes says so to Face),
    and nothing scales it after."""
    points = {**FACES, **(points or {})}
    source = re.sub(r"^let faceSizes = .*$", lambda m: f"let faceSizes = {_loom(points)}", source, count=1,
                    flags=re.M)
    for density in (2, 1.5, 1):
        sized = {sheet: max(8, round(points[sheet] * density)) for sheet in pictures}
        out = re.sub(r'(Sprite\("\w+", clip: "still", scale: )[\d.]+\)', lambda m: f"{m.group(1)}{1 / density:.4g})",
                     source)
        for sheet, px in sized.items():
            art, sheetline = _pixels(sheet, pictures[sheet], px)
            out = re.sub(rf"^pixels {sheet}Art\(.*$", lambda m: art, out, count=1, flags=re.M)
            out = re.sub(rf"^spritesheet {sheet}\(.*$", lambda m: sheetline, out, count=1, flags=re.M)
        faces = {sheet: sized.get(sheet, 0) for sheet in FACES}
        out = re.sub(r"^state data = .*$", lambda m: f"state data = {_loom({**data, 'faces': faces})}", out,
                     count=1, flags=re.M)
        if len(out.encode()) <= 65536 - 256:
            return out
    return None


def widget(argv):
    """tg-wrapped widget [--year Y] [--lang ru] [--poster story|card]: the recap as a live widget in the
    assistant chat, ~/widgets/tg-recap/widget.loom, from the fast run; send_widget shows it. --poster writes the
    last page standing still (tg-recap-story 9:16, tg-recap-card 16:9) for preview_widget to draw as a picture.
    The live one prints `say`: the recap's first facts in its own words, for the agent's message under it."""
    got = _widget(argv)
    run = got.pop("run")
    if "say" in got:                                     # shown: status says it again, and sends no second one
        _note(Path("~/tg-wrapped").expanduser(), run, got)
    print(json.dumps(got, ensure_ascii=False))
    return 0


def share(argv):
    """tg-wrapped share story|chat YEAR|all [ru|en]: what the recap's share buttons ask for, in the language the
    recap showed. The poster of that count, written for preview_widget to draw (a Story's 9:16 or a chat's 16:9),
    and what to do with its png (then): both go into this chat, and a Story's the user posts in Telegram's own
    editor. The tap carries the command: told only "To Story", the agent made up commands of its own and an
    older tg-wrapped's."""
    if len(argv) < 2 or argv[0] not in ("story", "chat") or \
            not (argv[1] == "all" or re.fullmatch(r"(19|20)[0-9]{2}", argv[1])):
        raise SystemExit("usage: tg-wrapped share story|chat YEAR|all [ru|en]")
    story = argv[0] == "story"
    lang = argv[2] if len(argv) > 2 and argv[2] in RECAP else _lang(Path("~/tg-wrapped").expanduser())
    got = _widget(["--poster", "story" if story else "card", *([] if argv[1] == "all" else ["--year", argv[1]]),
                   "--lang", lang])
    got.pop("run")
    got["then"] = "send_file its png here"
    print(json.dumps(got, ensure_ascii=False))
    return 0


# A share button's tap, as the recap's handler gets it from emit("request") (1 to 64 bytes): what to make, of
# which count (a year or all), in the language the recap shows.
TAP = re.compile(r"(story|chat) ((?:19|20)[0-9]{2}|all) (ru|en)")
TAP_TIME = 24          # Dictator gives a handler 30 s; the rest is python starting and the answer's way back
TAPPED = {"ru": {"sent": "В чате ✓", "wait": "Отправляю…", "no": "Не вышло: "},
          "en": {"sent": "In the chat ✓", "wait": "Sending…", "no": "Couldn't share: "}}


def tap(argv):
    """tg-wrapped tap "story|chat YEAR|all ru|en": a share button's tap, with no agent in between. Telegram's
    Loom runs ~/widgets/tg-recap/handler (setup writes it) with what the button emits, and the handler runs
    this. The count's poster is drawn by Dictator's own renderer (preview_widget) and sent through the same
    bridge the recap came by, into this chat: «В чат» the 16:9 picture, which forwards like any photo, and
    «Для сторис» the 9:16 one, which the user posts in Telegram's own editor. Nothing is posted for them: the
    user asked for the picture. Dictator can't open that editor with one (post_story posts once allowed, and
    tg://addstory opens nothing). Prints the button's new words (the handler's answer); a failure goes to
    stderr, which the recap shows. Each tap is noted in share.log."""
    import base64
    import select
    import time
    begun = time.time()
    got = TAP.fullmatch(" ".join(argv).strip())
    if not got:
        raise SystemExit("tg-wrapped: usage: tg-wrapped tap \"story|chat YEAR|all ru|en\"")
    kind, span, lang = got.groups()
    words, story = TAPPED[lang], kind == "story"
    root = Path("~/tg-wrapped").expanduser()

    def note(**fields):
        try:
            with open(root / "share.log", "a", encoding="utf-8") as out:
                out.write(json.dumps({"at": round(time.time()), "tap": " ".join(got.groups()), **fields},
                                     ensure_ascii=False) + "\n")
        except OSError:
            pass

    def fail(why):
        note(error=why, seconds=round(time.time() - begun, 1))
        raise SystemExit(words["no"] + why)

    try:
        poster = _widget(["--poster", kind if story else "card", *([] if span == "all" else ["--year", span]),
                          "--lang", lang])
        asked = {"name": poster["widget"], "loom": Path(poster["file"]).read_text(encoding="utf-8"),
                 "width": POSTER_WIDTH["story" if story else "card"]}
        try:
            drawn = harness("preview_widget", asked, service="widgets",
                            timeout=max(5.0, TAP_TIME - 6 - (time.time() - begun)))
        except RuntimeError:                                  # a Dictator that lays it out at 360 only
            drawn = harness("preview_widget", {k: v for k, v in asked.items() if k != "width"}, service="widgets",
                            timeout=max(5.0, TAP_TIME - 6 - (time.time() - begun)))
    except SystemExit as error:                               # no count yet, a damaged template
        fail(str(error.code).removeprefix("tg-wrapped: "))
    except Exception as error:
        fail((str(error) or type(error).__name__)[:200])
    picture = base64.b64decode((drawn or {}).get("data") or "") if isinstance(drawn, dict) else b""
    if picture[:8] != b"\x89PNG\r\n\x1a\n":
        fail("Dictator drew no picture")
    size = int.from_bytes(picture[16:20], "big"), int.from_bytes(picture[20:24], "big")
    png = root / "share" / f"{poster['widget']}-{span}.png"
    png.parent.mkdir(parents=True, exist_ok=True)
    tmp = png.with_name(f"{png.name}.{os.getpid()}.tmp")
    tmp.write_bytes(picture)
    os.replace(tmp, png)
    # The send goes on in a process of its own, so a slow one outlives the handler's 30 s; the handler answers
    # with what it knows by then. Its own session: Dictator stops the handler's.
    # Nothing of it may hold the handler's output open, or Dictator waits for it to the end.
    r, w = os.pipe()
    child = os.fork()
    if child == 0:
        try:
            os.close(r)
            os.setsid()
            null = os.open(os.devnull, os.O_RDWR)
            for fd in (0, 1, 2):
                os.dup2(null, fd)
            args = {"path": str(png), "name": png.name, "data": base64.b64encode(picture).decode()}
            try:
                harness("send_file", args, service="widgets", timeout=120)
                outcome = "ok"
            except Exception as error:
                outcome = "no " + ((str(error) or type(error).__name__)[:200])
            note(sent=outcome == "ok", error=None if outcome == "ok" else outcome[3:], png=list(size),
                 seconds=round(time.time() - begun, 1))
            try:
                os.write(w, outcome.encode()[:1000])
            except OSError:                                   # the handler is gone: share.log has it
                pass
        finally:
            os._exit(0)
    os.close(w)
    ready, _, _ = select.select([r], [], [], max(1.0, TAP_TIME - (time.time() - begun)))
    outcome = os.read(r, 1024).decode(errors="replace") if ready else ""
    os.close(r)
    if outcome.startswith("no "):
        raise SystemExit(words["no"] + outcome[3:])
    print(words["sent"] if outcome == "ok" else words["wait"])
    return 0


def _note(root, run, got):
    """What the recap's send said, kept in its count's log (status reads it from there)."""
    log = root / f"run-{run}.log"
    if log.exists():
        with open(log, "a", encoding="utf-8") as out:
            out.write(json.dumps({k: got.get(k) for k in TOLD}, ensure_ascii=False) + "\n")


def _widget(argv, by=None):
    """widget's work: what it says, and the count it is of (run). by: when the send must be over, in time.time();
    by default SEND seconds after the command began."""
    ap = argparse.ArgumentParser(prog="tg-wrapped widget")
    ap.add_argument("--year", type=int)
    ap.add_argument("--lang", choices=sorted(RECAP))      # without it: Telegram's own, as start saw it
    preview = ap.add_mutually_exclusive_group()
    preview.add_argument("--poster", choices=("story", "card"))
    preview.add_argument("--page", help=argparse.SUPPRESS)    # one page standing open, for preview_widget
    a = ap.parse_args(argv)
    root = Path("~/tg-wrapped").expanduser()
    a.lang = a.lang or _lang(root)
    f, me = _fast_summary(root, a.year)
    data = _paper_data(root, me, f, a.year, a.poster)
    data["faces"] = {sheet: 0 for sheet in FACES}          # the silhouettes, until the photos are in
    name = "tg-recap" + (f"-{a.poster}" if a.poster else "") + (f"-{a.page}" if a.page else "")
    lines = {"state data": data, "state poster": a.poster or "", "state russian": a.lang == "ru"}
    if a.page:
        pages = data.get("pages", [])
        if a.page in pages:
            lines["state page"] = pages.index(a.page)
        elif a.page.isdigit() and int(a.page) < len(pages):
            lines["state page"] = int(a.page)
        else:
            ap.error("page unavailable for this recap")
    source = (Path(__file__).resolve().parent.parent / "widget" / "recap.loom").read_text(encoding="utf-8")
    for slot, value in lines.items():
        source, hits = re.subn(rf"^{slot} = .*$", lambda m: f"{slot} = {_loom(value)}", source, flags=re.M)
        if hits != 1:
            raise SystemExit("tg-wrapped: the widget template is damaged; install the plugin again.")
    import time
    now = time.time()
    deadline = by or (_BEGUN or now) + SEND
    # The recap as it was before the photos and Telegram's own plane: what page previews draw (preview_widget
    # makes their pictures), and what is sent again if Telegram refuses the photos or the plane.
    plain = _cut(source, "faces", "plane")
    if not (a.poster or a.page):
        # The photos take at most FACE_TIME, and none are asked when the send would be left less than the
        # least time start gives a send of its own.
        room = min(FACE_TIME, deadline - now - SEND_LEAST)
        pictures = _faces(root, f, a.year, now + room) if room >= 1 else {}
        source = (pictures and _with_faces(source, pictures, data)) or _cut(source, "faces")
    elif a.poster:
        source = _bare(_cut(source, "live"))
        room = min(POSTER_FACE_TIME, deadline - now - SEND_LEAST)
        me = _photo(timeout=room) if room >= 1 else None
        source = (me and _with_faces(source, {"me": me}, data, {"me": POSTER_FACE[a.poster]})) or \
            _cut(source, "faces")
    else:
        source = plain
    if len(source.encode()) > 65536:
        raise SystemExit("tg-wrapped: the widget exceeds Loom's 64 KiB limit.")
    out = Path(f"~/widgets/{name}/widget.loom").expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    _keep(out, text=source)
    run = "fast" + (f"-{a.year}" if a.year else "")
    if a.poster:
        return {"widget": name, "file": str(out), "run": run,
                "next": f'preview_widget {{"name": "{name}", "width": {POSTER_WIDTH[a.poster]}}}'}
    if a.page:
        return {"widget": name, "file": str(out), "next": f'preview_widget {{"name": "{name}"}}', "run": run}

    # Keep the agent's short reply in the language selected at launch.
    w, t = Words(a.lang), RECAP[a.lang]
    n, posts = int(f.get("messages") or 0), int(f.get("posts") or 0)
    people = ((f.get("by_kind") or {}).get("person") or {}).get("chats") or 0
    period = t["in"].format(year=a.year) if a.year else t["in_ever"]
    say = [f'{t["sent"]} {w.num(n)} {w.plural("message", n)} {period}.']
    # How many chats are missing, not only that some are: 21.12 a recap opened with "partial" for a few chats
    # of many, and the agent was asked what was missing.
    missing = int(f.get("no_answer") or 0) + int(f.get("incomplete") or 0)
    if missing:
        say.insert(0, t["partial"].format(n=w.num(missing), chats=w.plural("chat", missing)))
    if people:
        say.append(f'{t["wrote"]} {w.num(people)} {w.plural("person_to", people)}.')
    if posts:
        say.append(f'{t["posted"]} {w.num(posts)} {w.plural("post", posts)} {t["postsIn"]}.')
    elif data["pack"]:
        uses = data["uses"].replace(",", w.sep)
        say.append(f'{t["packsTop"]} {uses} {data[a.lang]["times"]} {period}.')
    # The recap goes into the chat from here, through the bridge the agent's own send_widget takes. An agent
    # that sent it read send_widget's answer, "Reply with exactly NO_REPLY", and after its own lines in the
    # turn Dictator showed NO_REPLY under the recap as text. When Dictator can't send it (it can't tell which
    # chat, with two at work at once), the agent is told to: next. Any answer but an error means it is there.
    # No answer in time (a Telegram reconnecting) is not a no: the recap may still come, and a second send
    # would put two in the chat. shown is null then, with no next.
    # Dictator's own words come with a no (unsent): a widget it refused to compile says which line, so the agent
    # and whoever reads the log see why, not only that it is missing (0.4.1's recap: "unknown function").
    import socket

    def send(loom):
        try:
            # width: the message as wide as the card. Without it (0, "fits the bubble") it is ~600 pt on a Mac,
            # and the ring Telegram draws around a focused widget went round that, not the 360 pt card.
            got = harness("send_widget", {"name": name, "loom": loom, "width": 360}, service="widgets",
                          timeout=max(10.0, deadline - time.time()))
            shown = not (isinstance(got, dict) and got.get("shown") is False)
            return shown, None if shown else str(got.get("error") or got.get("message") or "")[:400] or None
        except Exception as error:
            shown = None if isinstance(getattr(error, "reason", error), (TimeoutError, socket.timeout)) else False
            return shown, (str(error) or type(error).__name__)[:400] if shown is False else None

    shown, unsent = send(source)
    if _stopped(shown, unsent) and deadline - time.time() >= STOPPED_PAUSE + 15:
        _pause(STOPPED_PAUSE)                            # Dictator's compiler restarting: the same recap again
        shown, unsent = send(source)
    plainly = {}
    if shown is False and source != plain and \
            deadline - time.time() >= (STOPPED_PAUSE if _stopped(shown, unsent) else 0) + 15:
        # Refused with the photos or Telegram's plane (a Dictator or Telegram that won't draw them): the recap
        # goes as it did before them, and stays so on disk for a send by name. Dictator's words are kept.
        if _stopped(shown, unsent):
            _pause(STOPPED_PAUSE)
        _keep(out, text=plain)
        plainly = {"plain": unsent or "refused"}
        shown, unsent = send(plain)
    stopped = _stopped(shown, unsent)
    if stopped:                                          # no send by name: it would only stop the compiler again
        say.append(t["stopped"])
    after = {"next": f'send_widget {{"name": "{name}"}}'} if shown is False and not stopped else {}
    why = {"unsent": unsent} if unsent else {}
    return {"widget": name, "file": str(out), "shown": shown, **why, **after, **plainly, "say": " ".join(say),
            "run": run}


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
    f, me = _fast_summary(root, a.year)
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


# The agent gives a command the time the guide names, and stops it then with nothing said: "up to 2.5 minutes"
# (it gave widget 30 seconds when the guide named none; with only "2 to 15 minutes" in view, start 900, past
# Hermes's 600-second cap, and Hermes ran it in the background). Each ends well before, counted from when
# the command began (main sets _BEGUN): its own calls to Telegram come out of the same time.
WAIT = 100   # how long start and status --wait wait for a count: one done by then is sent by them, in time
SEND = 100   # by when widget has sent the recap: Dictator waits up to 90 seconds for a reconnecting Telegram
SHOWN = 140  # by when start or status --wait has, when they send it themselves (the guide gives them 2.5 minutes)
SEND_LEAST = 30   # the least time they give a send of their own; with less left, the agent runs widget
TOLD = ("shown", "say")   # what a recap's send printed, kept in its count's log for status to say again
_BEGUN = None
# Dictator builds widgets in a helper app beside it, and its words when that helper is down say nothing of the
# recap's source: "the Loom compiler service stopped: Couldn't communicate with a helper application" (21.12),
# restarting, unavailable, timed out. A helper restarting is back in seconds: the same recap goes once more
# after a pause, then as it was before the photos. One that kept stopping came back only with Dictator: the
# agent, told to send the recap by name, sent it again and again until Dictator paused it. So the say tells
# the user to reopen Dictator, and there is no next.
STOPPED = re.compile(r"compiler service|helper application", re.I)
STOPPED_PAUSE = 8


def _stopped(shown, unsent):
    """A send that Dictator's compiler helper, not the recap, failed."""
    return shown is False and bool(STOPPED.search(unsent or ""))


def _wait_for(root, name=None, proc=None):
    """Wait until the run (without a name, every run) is over, at most WAIT seconds from when the command
    began, scaled like every wait. The agent waiting in its turn needs nothing to wake it: a job left in
    the background wakes nobody when it ends."""
    import time
    end = (_BEGUN or time.time()) + WAIT * float(os.environ.get("TG_WRAPPED_WAIT") or 1)
    pids = [root / f"run-{name}.pid"] if name else sorted(root.glob("run-*.pid"))
    told = root / ".asking-told"
    while time.time() < end:
        if (proc.poll() is not None) if proc else not any(_alive(p) for p in pids):
            return
        # A card Telegram shows the user: said at once, while it still waits, and once a kind a run. Its three
        # minutes used to pass in a wait, with nobody told, and the agent took the count for stalled (20.12).
        card = _asking(root / f"run-{name}.log") if name else None
        said = told.read_text(encoding="utf-8").split() if told.exists() else []
        if card and card not in said:
            _keep(told, text=" ".join([*said, card]))
            return
        time.sleep(1)


def _asking(log):
    """The tool whose card a run waits on now, or None. Collector.call writes "asking" before a tool
    Telegram asks the user about, and "asked" once it has its answer."""
    try:
        with open(log, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 16384))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if line.startswith(('{"asking"', '{"asked"', '{"started"')):
            try:
                row = json.loads(line)
            except ValueError:
                return None
            return row.get("asking")
    return None


def _lang(root):
    """The recap's language when none is asked for: Telegram's own, as start last saw it, else English."""
    try:
        saved = (root / "lang").read_text(encoding="utf-8").strip()
    except OSError:
        saved = ""
    return saved if saved in RECAP else "en"


def _app_lang(root, asked=None):
    """The recap's language, kept for widget and status: the one the agent asked for (the user's), else
    Telegram's interface language from Dictator's app_language (allowed: no card), English when the recap
    has no words for it, the last one known when Dictator does not say."""
    lang = asked if asked in RECAP else None
    if lang is None:
        try:
            code = str((harness("app_language", timeout=10) or {}).get("language") or "").lower()[:2]
            lang = code if code in RECAP else "en"
        except Exception:
            lang = _lang(root)
    _keep(root / "lang", text=lang)
    return lang


def _recap_year():
    """The year a recap is for when none is named: this one; in January, the one just over."""
    today = dt.date.today()
    return today.year - 1 if today.month == 1 else today.year


def _next(root, row):
    """The agent's next command for a fast count: wait while it counts; once it is done, its widget. None for
    a full run: it reads for hours, far longer than a turn."""
    if not row["run"].startswith("fast") or "say" in row:  # a full run, or a recap in the chat already
        return None
    if row.get("running"):
        return "tg-wrapped status --wait"
    if row.get("finished"):
        year = row["run"][5:]
        return f"tg-wrapped widget{f' --year {year}' if year else ''} --lang {_lang(root)}"
    return None


def _told(root, name, **head):
    """What start says: the run as status shows it, the recap once it is done, and the next command."""
    row = next((r for r in _runs(root) if r["run"] == name), {"run": name})
    now = _recap_now(root, row)
    after = now.get("next") if now else _next(root, row)
    return json.dumps({**head, **row, **now, **({"next": after} if after else {})}, ensure_ascii=False)


def _send_recap(root, row, by, alone=False):
    """Send a finished fast count's recap, by the time by, and keep what the send said in the count's log.
    Not a send the count made alone that Dictator refused: nobody was told to send it by name then, and kept,
    it told the agent the recap was in the chat. Not kept, start or status --wait send it again. A recap its
    compiler stopped on is kept: its say tells the user to reopen Dictator, and a send again would stop it again."""
    year = row["run"][5:]
    got = _widget([*(["--year", year] if year else []), "--lang", _lang(root)], by=by)
    run = got.pop("run")
    if not (alone and got.get("shown") is False and "next" in got):
        _note(root, run, got)
    return got


def _recap_now(root, row):
    """A finished fast count's recap, sent by start or status --wait themselves: one command less for the
    agent, and one line less it writes before a command. The count sends it first, as it ends (_recap_alone):
    these send it only once its process is over and nothing was sent, and while it lives they wait on. A count
    left incomplete is over only after its last round (_fast_run): its recap then says it is partial first.
    Only soon enough after the command began for the send to end before the agent stops it; else, and when it
    fails, the next is widget, as before. Its log keeps what it said: asked again, it says it again, with no
    second recap."""
    import time
    if "say" in row:
        return {k: row[k] for k in TOLD if k in row}
    begun = _BEGUN or time.time()
    if not (row["run"].startswith("fast") and row.get("finished") and not row.get("running")
            and not row.get("error") and begun + SHOWN - time.time() >= SEND_LEAST):
        return {}
    try:
        got = _send_recap(root, row, by=begun + SHOWN)
    except (Exception, SystemExit):
        return {}                                        # the agent runs widget, and it says what is wrong
    return {k: got[k] for k in (*TOLD, "unsent", "next") if k in got}


def _recap_alone(root, name):
    """A finished count sends its recap itself, as its last step: the agent waiting on it may be gone. On
    20.12 the agent wrote a card's words to the user, stopped to let them answer, and its turn ended with the
    count 10 minutes in. The count went on once the user kept it running, and ended with nobody to send the
    recap: only a second /wrapped brought it. It runs after the count's last round (_fast_run), so a count
    Telegram left incomplete sends its partial recap too. When the send fails, start or status --wait send
    it, as before, or say what is wrong."""
    import time
    row = next((r for r in _runs(root) if r["run"] == name), None)
    if not row or "say" in row or not row.get("finished") or row.get("error"):
        return
    try:
        _send_recap(root, row, by=time.time() + SEND, alone=True)
    except (Exception, SystemExit):
        pass


def start(argv):
    """tg-wrapped start [--year Y | --all] [--lang ru] [collect options]: collect in the background until
    done, then write the summary. Without a year or --all it counts nothing yet: the user picks the year on a
    card (_ask_year). --all counts all time, which only the fast count can. It waits for the count up to WAIT seconds and
    says how it went; a fast count done by then has its recap sent to the chat (shown, say), else it
    says the next command. The count goes on by itself after. The language is the one
    asked for, else Telegram's."""
    import subprocess
    if "_loop" not in globals() and "--fast" not in argv:     # the plugin's copy has the fast count only
        argv = ["--fast", *argv]
    root = Path("~/tg-wrapped").expanduser()
    root.mkdir(parents=True, exist_ok=True)
    asked = argv[argv.index("--lang") + 1] if "--lang" in argv[:-1] else None
    if "--lang" in argv:
        i = argv.index("--lang")
        argv = argv[:i] + argv[i + 2:]
    if "--all" in argv:                                        # all time wins over a year asked with it
        if "--year" in argv[:-1]:
            i = argv.index("--year")
            argv = argv[:i] + argv[i + 2:]
        argv = [x for x in argv if x != "--all"]
        argv = argv if "--fast" in argv else ["--fast", *argv]
    elif "--year" not in argv:                                 # no year named: the user picks one
        print(json.dumps(_ask_year(_app_lang(root, asked)), ensure_ascii=False))
        return 0
    name, lang = _run_name(argv), _app_lang(root, asked)
    if "--fast" not in argv:                                   # the full mode words its summary in it
        argv = [*argv, "--lang", lang]
    # This very count going already: wait for it, don't start it twice. Another one going (the year's, and
    # all time is asked): this one starts and waits its turn (_fast_run), so what start and status say, and
    # the widget they name, are this one's.
    if _alive(root / f"run-{name}.pid"):
        _wait_for(root, name)
        print(_told(root, name, started=False, lang=lang))
        return 0
    pid_file, log = root / f"run-{name}.pid", root / f"run-{name}.log"
    (root / ".asking-told").unlink(missing_ok=True)            # a new run's cards are said again (_wait_for)
    with open(log, "a", encoding="utf-8") as out:
        out.write(json.dumps({"started": True}) + "\n")         # status reads from here: the last run's end is not this one's
        out.flush()
        proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "_fast" if "--fast" in argv else "_loop",
                                 *argv], stdout=out,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    pid_file.write_text(str(proc.pid))
    _wait_for(root, name, proc)
    print(_told(root, name, started=True, pid=proc.pid, log=str(log), lang=lang))
    return 0


# The year card's words: the question, the count button, the agent's line under the card, the question in
# words when there is no card, a year's answer and all time's button and answer.
ASK_YEAR = {
    "en": ("Which year should I count?", "Count", "Pick the year on the card.",
           "Which year should I count: {a}, {b} or all time?", "Recap {year}: tg-wrapped recap {year}", "All time",
           "All time: tg-wrapped recap all"),
    "ru": ("За какой год считаем?", "Посчитать", "Выберите год на карточке.",
           "За какой год считаем: {a}, {b} или за всё время?", "Итоги {year}: tg-wrapped recap {year}",
           "За всё время", "За всё время: tg-wrapped recap all"),
}
FIRST_YEAR = 2013                                        # Telegram's first: no chat holds a message from before


# The year card: Dictator's own review card (MIT, Telegram Messenger LLP), drawn as a widget of our own.
# show_review sends that card's state beside its source, with no name, and Telegram for macOS showed nothing
# in the chat (18.12). The same card with its state written into the source, sent by name like the recap, it
# draws. A tap comes back as the user's message, through emit("ask"), with the command it stands for:
# "Recap 2026: tg-wrapped recap 2026". A bare "Recap 2026" reached the agent with no word of the plugin, and
# Haiku ran a command Dictator's lessons kept from an older tg-wrapped. A message can't be /wrapped itself:
# emit("ask") takes no text that starts with /, and 60 bytes at most.
# One year at a time between two arrows, newest first: ‹ goes back a year, down to Telegram's first, › comes
# forward again, and the button under them counts the year shown. 220 pt wide and the rest of the row left
# clear: a message widget is as wide as the chat, and the card stretched to it was three times wider than
# its buttons needed. Of the arrows, a grid of every year and a drop-down list, the owner chose the arrows
# (18.12); the drop-down opened empty inside the message and covered the buttons.
# The year has lineHeight(1): a Text's box is its line plus the interline spacing under it, so the box centred
# between the arrows put the digits 3 pt above them (filmed 21.12). A line height makes the box the line itself.
YEAR_CARD = r"""title "Year"
state head = ""
state question = ""
state years = []
state asks = []
state go = ""
state every = ""
state askAll = ""
state at = 0
state chosen = 0

func shown() = years[at]
func oldest() = count(years) - 1

HStack(spacing: 0) {
    VStack(spacing: 10, alignment: .leading) {
        HStack(spacing: 8) {
            ZStack {
                Rect().frame(width: 28, height: 28).background(.accent).cornerRadius(8)
                Image("calendar").frame(width: 14, height: 14).color(.accentText)
            }
            Text(head).font(size: 14, weight: .semibold).lineLimit(1)
        }
        Text(question).font(size: 13).color(.secondary)
        HStack(spacing: 0) {
            ZStack {
                Image("chevron.left").frame(width: 14, height: 14).color(at < oldest() ? .accent : .secondary)
            }.frame(width: 40, height: 40).onTap { if chosen == 0 && at < oldest() { at = at + 1 } }.id("older")
            Text("\(shown())").font(size: 22, weight: .semibold).lineHeight(1).textAlign(.center).fillWidth()
            ZStack {
                Image("chevron.right").frame(width: 14, height: 14).color(at > 0 ? .accent : .secondary)
            }.frame(width: 40, height: 40).onTap { if chosen == 0 && at > 0 { at = at - 1 } }.id("newer")
        }.fillWidth().background(.card).cornerRadius(10)
        Button(go) {
            if chosen == 0 {
                chosen = 1
                emit("ask", asks[at])
            }
        }.fillWidth().opacity(chosen >= 0 ? 1 : 0.45).id("go")
        Button(every) {
            if chosen == 0 {
                chosen = -1
                emit("ask", askAll)
            }
        }.fillWidth().background(.clear).color(.accent).opacity(chosen <= 0 ? 1 : 0.45).id("all")
    }.padding(12).frame(width: 220).background(.surface).cornerRadius(16)
    Spacer()
}.fillWidth()
"""


def _ask_year(lang):
    """/wrapped with no year: which one, on a card in the chat, a year between two arrows (newest first, back
    to Telegram's first) and all time. A tap comes back as the user's message, "Recap 2025: tg-wrapped recap
    2025", and the agent runs it. Asked, not guessed: a year counts its own chats only, so a wrong guess is a
    second count. With no card (an older Dictator, two chats at work at once) the agent asks in words."""
    year = _recap_year()
    question, go, pick, plain, said, every, said_all = ASK_YEAR[lang if lang in ASK_YEAR else "en"]
    years = list(range(year, FIRST_YEAR - 1, -1))
    slots = {"state head": RECAP[lang if lang in RECAP else "en"]["recap"], "state question": question,
             "state years": years, "state asks": [said.format(year=y) for y in years], "state go": go,
             "state every": every, "state askAll": said_all}
    source = YEAR_CARD
    for slot, value in slots.items():
        source = re.sub(rf"^{slot} = .*$", lambda m: f"{slot} = {_loom(value)}", source, count=1, flags=re.M)
    try:
        got = harness("send_widget", {"name": "tg-recap-year", "loom": source, "width": 220},   # the card's own,
                      service="widgets", timeout=60)                                         # as the recap's
        if isinstance(got, dict) and got.get("shown") is False:
            raise RuntimeError(str(got.get("error") or got.get("message") or "not shown"))
        return {"asked": "year", "reply": pick}
    except Exception as error:
        return {"asked": "year", "reply": plain.format(a=year, b=year - 1), "card": str(error)[:200] or "no card"}


def recap(argv):
    """tg-wrapped recap YEAR|all [--lang ru|en]: what a tap on the year card asks for. The fast count of that
    year, or of all time, in the language the card was asked in (start keeps it), as start would."""
    pick = argv[0] if argv else ""
    if pick != "all" and not re.fullmatch(r"(19|20)[0-9]{2}", pick):
        raise SystemExit("usage: tg-wrapped recap YEAR|all [--lang ru|en]")
    rest = list(argv[1:])
    if "--lang" not in rest[:-1]:
        rest += ["--lang", _lang(Path("~/tg-wrapped").expanduser())]
    return start(["--fast", *(["--all"] if pick == "all" else ["--year", pick]), *rest])


ROUNDS = (60, 180)   # pauses before a count left incomplete, or stopped by a Telegram gone quiet, goes on again
QUIET = "tg-wrapped: Telegram has not answered"


def _fast_run(argv):
    """The background fast count, one at a time: two would ask Telegram everything twice. One asked for
    while another goes on waits for it, then takes up what that one kept. A count left incomplete, or
    stopped by a Telegram gone quiet, goes on again by itself after a pause (ROUNDS), from what it kept: up
    to 0.5.3 the agent ran start again for that, and with its turn over nobody did until a second /wrapped.
    Done, it sends its recap, a partial one after the last round: the next count need not wait for that."""
    import fcntl
    root = Path("~/tg-wrapped").expanduser()
    root.mkdir(parents=True, exist_ok=True)
    name = _run_name(argv)
    year = argv[argv.index("--year") + 1] if "--year" in argv else None
    with open(root / ".fast.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for again, pause in enumerate((*ROUNDS, None), 1):
            try:
                code = fast(argv)
            except SystemExit as stop:
                if pause is None or not str(stop.code).startswith(QUIET):
                    raise
                print(stop.code, flush=True)                 # in the log, as when it ends the count
            else:
                if pause is None or not (_fast_summary(root, year, needed=False)[0] or {}).get("incomplete"):
                    break
            print(json.dumps({"again": again, "pause": pause}), flush=True)   # status: going on, not finished
            _pause(pause)
    _recap_alone(root, name)
    return code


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
        if "tg-wrapped:" in done.stderr:                 # it stopped and said why, and status shows it
            return 1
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
    args = [report.get("out")] + (["--year", argv[argv.index("--year") + 1]] if "--year" in argv else [])
    summary_path = root / f"summary-{name}.json"
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            summary([a for a in args if a] + ["--lang", lang, "--out", str(summary_path)])
        except SystemExit as e:
            print(json.dumps({"summary_failed": str(e)}))
    print(json.dumps({"finished": True, "run": name, "summary": str(summary_path)}))
    return 0


def status(argv):
    """tg-wrapped status [--wait]: the latest run (the one started last) on top: whether it is still going,
    its progress, how it ended, and `next`, the command for it; every run under runs. --wait first waits for
    the latest one, up to WAIT seconds: not for an older one (a full run reads for hours), and an older
    one's error is not on top. With --wait, a fast count done by then has its recap sent, as start does."""
    ap = argparse.ArgumentParser(prog="tg-wrapped status")
    ap.add_argument("--wait", action="store_true")
    root = Path("~/tg-wrapped").expanduser()
    started = sorted(root.glob("run-*.pid"), key=lambda p: p.stat().st_mtime)
    latest = started[-1].stem[4:] if started else None
    wait = ap.parse_args(argv).wait
    if wait and latest:
        _wait_for(root, latest)
    runs = _runs(root)
    last = next((r for r in runs if r["run"] == latest), None)
    now = _recap_now(root, last) if wait and last else {}     # the agent's status: the recap, once it is done
    after = now.get("next") if now else last and _next(root, last)
    print(json.dumps({**(last or {}), **now, "runs": runs, **({"next": after} if after else {})}, ensure_ascii=False))
    return 0


def _runs(root):
    """Every background run: whether it is still going, how it ended, and its latest progress."""
    import time
    runs = []
    for pid_file in sorted(root.glob("run-*.pid")):
        name, alive = pid_file.stem[4:], _alive(pid_file)
        log = root / f"run-{name}.log"
        last, incomplete, error, tail = None, None, None, None
        finished, told, again = False, {}, False
        if log.exists():
            for line in log.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]:
                if line.startswith("tg-wrapped:"):              # what a run stopped with, in its own words
                    error = line
                elif line.strip() and not line.startswith("{"):
                    tail = line.strip()                         # a crash's last word, if it said nothing else
                if line.startswith("{"):
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if row.get("started"):
                        finished, last, incomplete, error, tail, told, again = False, None, None, None, None, {}, False
                    again = "again" in row or again and not row.get("finished")   # going on again, till a round ends
                    if "say" in row:                     # its recap, sent: what the send said
                        told = {k: row[k] for k in TOLD if k in row}
                    finished = finished or bool(row.get("finished"))
                    incomplete = row.get("incomplete", incomplete) if row.get("finished") else incomplete
                    if "done" in row:
                        last = row
        # A count going on again (_fast_run) is not done while it lives: what it left is still being asked. One stopped
        # in a pause, or in a later round, is done with the round it finished: its summary is that round's, and its
        # recap still comes.
        if alive and again:
            finished, incomplete = False, None
        if finished and told and name.startswith("fast"):
            # Never replay a pre-upgrade total containing Saved Messages.
            if _fast_summary(root, name[5:] or None, needed=False)[0] is None:
                told = {}
        cur = (last or {}).get("current") or last or {}
        # How far it got, until it is done: then the last progress line is stale (posts in, chats it had left),
        # and an agent quoted it next to the recap's own count.
        # A year's count first counts all time: until its own pass, the messages so far are all time's.
        # And how long it has run: through a long flood wait two answers a wait apart were the same, and Hermes
        # showed the second as a note that nothing had changed.
        card = _asking(log) if alive else None
        progress = {} if finished else {"messages": cur.get("messages") if cur.get("run") in (None, name) else None,
                                         "left": cur.get("left"),
                                         **({"seconds": round(time.time() - pid_file.stat().st_mtime)} if alive else {}),
                                         **({"asking": ASKING.get(_lang(root), ASKING["en"]).get(card, card)} if card else {})}
        runs.append({"run": name, "running": alive, "finished": finished,
                     "summary": str(root / f"summary-{name}.json") if finished else None,
                     **progress, "incomplete": incomplete, "error": None if alive or finished else error or tail,
                     **told})
    return runs


# --------------------------------------------------------------------------- cli

def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    # Telegram's text field turns -- into a long dash, and the agent copies what it was sent: —year is --year
    argv = ["--" + x[1:] if len(x) > 1 and x[0] in "\u2014\u2013" else x for x in argv]
    global _BEGUN
    import time
    _BEGUN = time.time()
    names = {"collect": "collect", "summary": "summary", "start": "start", "card": "fast_card", "widget": "widget",
             "_fast": "_fast_run", "_loop": "_loop", "status": "status", "recap": "recap", "share": "share",
             "tap": "tap"}
    commands = {k: globals()[f] for k, f in names.items() if f in globals()}   # the plugin's copy has fewer
    if argv[:1] and argv[0] in commands:
        # The run's own steps: start already did this. A tap draws the count on screen, quickly, outside a turn.
        if argv[0] not in ("_loop", "tap"):
            account()
        return commands[argv[0]](argv[1:])
    if argv[:1] == ["--version"]:
        print(__version__)
        return 0
    if argv[:1] == ["call"]:
        args = json.loads(argv[2]) if len(argv) > 2 else {}
        if "chat" in args:
            owner = _my_id()
            target = str(args["chat"]).strip()
            if not owner or not re.fullmatch(r"-?[0-9]+", target) or str(int(target)) == owner:
                raise SystemExit("tg-wrapped: use a numeric chat ID other than Saved Messages.")
        print(json.dumps(harness(argv[1], args), ensure_ascii=False))
        return 0
    if "export_cards" not in globals():
        raise SystemExit("tg-wrapped: this copy counts in Dictator only. Cards from a Telegram export: the full "
                         "script at github.com/pewpewgogo/tg-wrapped.")
    return globals()["export_cards"](argv)


def export_cards(argv):
    """Cards from a Telegram Desktop export (result.json, its folder or a .zip) and/or .jsonl rows."""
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
