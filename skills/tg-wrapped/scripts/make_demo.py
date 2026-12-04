#!/usr/bin/env python3
"""Write a made-up Telegram Desktop export, so you can try tg-wrapped without real chats.

  python3 make_demo.py demo/result.json
  python3 wrapped.py demo demo/extras.jsonl --png

extras.jsonl holds what an export does not: channels followed, your own posts and stories, gifts.

Everyone in it is invented. Same seed, same file.
"""
import datetime as dt
import json
import random
import sys
from pathlib import Path

ME = 100200300
CHATS = [  # name, export type, weight, other members
    ("Ship It Crew", "private_supergroup", 26, ["Noor", "Lev", "Ines", "Параг"]),
    ("Mira", "personal_chat", 19, ["Mira"]),
    ("Катя", "personal_chat", 13, ["Катя"]),
    ("Flat 12", "private_group", 9, ["Tom H.", "Yuki"]),
    ("Tom H.", "personal_chat", 7, ["Tom H."]),
    ("Мама", "personal_chat", 6, ["Мама"]),
    ("Sunday Football", "private_group", 5, ["Deniz", "Oleg", "Sam"]),
    (None, "saved_messages", 5, []),
    ("Expense Tracker", "bot_chat", 4, ["Expense Tracker"]),
    ("Дача 2026", "private_group", 3, ["Катя", "Мама", "дядя Витя"]),
    ("Weather Bot", "bot_chat", 2, ["Weather Bot"]),
    ("Dan (landlord)", "personal_chat", 1, ["Dan"]),
]
HOURS = [2, 1, .5, .3, .2, .3, 1, 3, 6, 9, 11, 10, 8, 8, 9, 9, 8, 8, 9, 10, 11, 12, 11, 6]
MONTHS = [.9, .85, 1, 1.05, 1.1, 1.5, 1.15, .8, 1, 1.05, 1.1, 1]
TEXTS = [
    "ok", "да", "lol 😂", "on my way", "щас гляну", "deploy is green 🚀", "ship it", "ахах", "gm",
    "can you check the PR?", "созвон в 15?", "buying milk, need anything?", "🔥🔥", "звучит как план",
    "running 10 min late", "nice one 👏", "не, давай завтра", "who's bringing the ball?", "спасибо ❤️",
    "that build took 14 minutes, I timed it", "ну такое 😅", "sent you the doc", "перезвоню",
    "okay but hear me out: we rewrite nothing and just fix the one bug", "договорились 🤝", "👀",
    "rent is paid", "I'll be at the station around seven if the train behaves", "погнали",
]
STICKERS = ["🫡"] * 30 + ["😂"] * 22 + ["😭"] * 14 + ["🐸"] * 9 + ["👍"] * 8 + ["🥲"] * 6
REACTIONS = ["🔥"] * 34 + ["❤️"] * 26 + ["👍"] * 20 + ["😂"] * 12 + ["🤝"] * 5 + ["👀"] * 3


CHANNELS = [  # title, posts this year, still unread
    ("Pixel Weather", 365, 4), ("Tiny Deploys", 1240, 310), ("Кот дня", 338, 0), ("Night Trains", 96, 2),
    ("Soup Reviews", 51, 0), ("Maps Nobody Asked For", 212, 40), ("Standup Jokes, Daily", 730, 505),
    ("Дачный вестник", 143, 12), ("Bug of the Week", 48, 0), ("Synth Sale Alerts", 2890, 2440),
    ("One Good Photo", 330, 21), ("Keyboard Corner", 174, 60),
]


def extras(year=2026, until=None, seed=7):
    """Rows for the rest of Telegram, in tg-wrapped's JSONL format."""
    rnd = random.Random(seed)
    until = until or dt.date(year, 12, 4)
    span = (until - dt.date(year, 1, 1)).days

    def day():
        return (dt.date(year, 1, 1) + dt.timedelta(days=rnd.randrange(span))).isoformat()

    rows = [{"channel": name, "posts": posts, "unread": unread} for name, posts, unread in CHANNELS]
    for _ in range(46):
        views = int(rnd.lognormvariate(8.3, .7))
        rows.append({"post": "Alex Ships", "date": day() + "T19:30:00", "views": views,
                     "reactions": views // rnd.randint(18, 60), "comments": rnd.randint(0, 24),
                     "forwards": views // rnd.randint(60, 300)})
    rows += [{"story": True, "date": day(), "views": rnd.randint(60, 420)} for _ in range(11)]
    rows += [{"gift": "received", "date": day(), "stars": rnd.choice([15, 25, 50, 100, 350]),
              "from": rnd.choice(["Mira", "Катя", "Tom H."]), "collectible": i == 0} for i in range(7)]
    rows += [{"gift": "sent", "date": day(), "stars": rnd.choice([15, 25, 50]),
              "to": rnd.choice(["Mira", "Мама", "Noor"])} for _ in range(4)]
    return rows


def build(year=2026, until=None, seed=7):
    rnd = random.Random(seed)
    until = until or dt.date(year, 12, 4)
    ids = {}
    chats = [{"name": n, "type": t, "id": 5000 + i, "messages": []} for i, (n, t, _w, _o) in enumerate(CHATS)]
    weights = [c[2] for c in CHATS]
    extra = random.Random(seed + 1)                      # its own dice, so the chats above stay as they were

    def uid(name):
        return ids.setdefault(name, f"user{700000 + len(ids)}")

    def message(chat, when, mine, who=None):
        m = {"id": 0, "type": "message", "date": when.isoformat(timespec="seconds"),
             "date_unixtime": str(int(when.timestamp())),
             "from": "Alex" if mine else who, "from_id": f"user{ME}" if mine else uid(who)}
        roll = rnd.random()
        if roll < .14:
            m.update(media_type="sticker", sticker_emoji=rnd.choice(STICKERS), text="")
        elif roll < .18:
            m.update(media_type="voice_message", duration_seconds=int(rnd.gammavariate(2.2, 16)) + 3, text="")
        elif roll < .21:
            m.update(photo="(File not included. Change data exporting settings to download.)", text="")
        elif roll < .23:
            m.update(media_type="animation", text="")
        elif roll < .237:
            m.update(media_type="video_message", duration_seconds=rnd.randint(6, 58), text="")
        else:
            m["text"] = rnd.choice(TEXTS)
            if mine and chat["type"] == "bot_chat" and extra.random() < .45:
                m["text"] = extra.choice(["/today"] * 5 + ["/add 12.50 lunch"] * 3 + ["/week", "/start", "/help"])
            if rnd.random() < .03:
                m["text"] = [m["text"] + " ", {"type": "link", "text": "https://example.com/a"}]
                m["text_entities"] = [{"type": "plain", "text": "x "}, {"type": "link", "text": "https://example.com/a"}]
        if rnd.random() < .035:
            m["forwarded_from"] = rnd.choice(["Noor", "Daily Digest", None])
        if rnd.random() < .05:
            m["edited"] = m["date"]
        if rnd.random() < .18:
            m["reply_to_message_id"] = 1
        big = chat["type"].endswith("group")
        if mine and rnd.random() < (.16 if big else .07):
            m["reactions"] = [{"type": "emoji", "emoji": rnd.choice(REACTIONS),
                               "count": rnd.randint(1, 5 if big else 1), "recent": []}]
        if not mine and rnd.random() < .06:
            m["reactions"] = [{"type": "emoji", "emoji": rnd.choice(REACTIONS), "count": 1,
                               "recent": [{"from": "Alex", "from_id": f"user{ME}", "date": m["date"]}]}]
        chat["messages"].append(m)

    day = dt.date(year - 1, 12, 20)
    while day <= until:
        quiet = dt.date(year, 8, 9) <= day <= dt.date(year, 8, 15) or rnd.random() < .012
        n = 0 if quiet else max(0, int(rnd.gauss(72, 20) * MONTHS[day.month - 1] * (.8 if day.weekday() > 4 else 1)))
        if day == dt.date(year, 6, 13):
            n = 431
        for _ in range(n):
            i = rnd.choices(range(len(CHATS)), weights)[0]
            if CHATS[i][0] == "Дача 2026" and day < dt.date(year, 4, 20):
                i = 0
            chat, others = chats[i], CHATS[i][3]
            when = dt.datetime.combine(day, dt.time(rnd.choices(range(24), HOURS)[0], rnd.randint(0, 59), rnd.randint(0, 59)))
            if others and rnd.random() < (.75 if len(others) > 1 else .6):
                wait = min(6 * 3600, int(rnd.lognormvariate(4.9, 1.3)))
                message(chat, when - dt.timedelta(seconds=wait), False, rnd.choice(others))
            message(chat, when, True)
            if len(others) > 1 and rnd.random() < .5:
                message(chat, when + dt.timedelta(seconds=rnd.randint(20, 900)), False, rnd.choice(others))
        if not quiet and rnd.random() < .3:
            chat = chats[rnd.choice([1, 2, 4, 5])]
            when = dt.datetime.combine(day, dt.time(rnd.randint(9, 22), rnd.randint(0, 59)))
            seconds = int(rnd.gammavariate(1.6, 420)) + 20
            them = chat["name"] if seconds % 5 < 2 else None          # two calls in five are incoming
            chat["messages"].append({
                "id": 0, "type": "service", "date": when.isoformat(timespec="seconds"),
                "date_unixtime": str(int(when.timestamp())), "actor": them or "Alex",
                "actor_id": uid(them) if them else f"user{ME}",
                "action": "phone_call", "duration_seconds": seconds, "discard_reason": "hangup"})
            if extra.random() < .12:
                chat["messages"].append({
                    "id": 0, "type": "service", "date": (when + dt.timedelta(hours=1)).isoformat(timespec="seconds"),
                    "date_unixtime": str(int(when.timestamp()) + 3600), "actor": chat["name"],
                    "actor_id": uid(chat["name"]), "action": "phone_call", "discard_reason": "missed"})
        day += dt.timedelta(days=1)

    for chat in chats:
        chat["messages"].sort(key=lambda m: m["date"])
        for i, m in enumerate(chat["messages"], 1):
            m["id"] = i
    return {
        "about": "Made-up data from tg-wrapped's make_demo.py. Nobody here is real.",
        "personal_information": {"user_id": ME, "first_name": "Alex", "last_name": "", "username": "@yourname"},
        "chats": {"about": "", "list": chats},
    }


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "demo/result.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(build(), ensure_ascii=False, indent=1), encoding="utf-8")
    more = out.with_name("extras.jsonl")
    more.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in extras()) + "\n", encoding="utf-8")
    print(out)
    print(more)
