"""A stand-in for Dictator's tool endpoint: made-up chats, served in two plausible result shapes.

Nobody knows the exact shape of the real results from outside Dictator, so the collector is tested
against two spellings of the same data and has to count both the same way."""
import datetime as dt, http.server, json, os, random, sys, threading

DELAY = float(os.environ.get("FAKE_DELAY") or 0)

def build(seed=3):
    rnd = random.Random(seed)
    chats = [
        {"id": 100, "title": "Saved Messages", "type": "saved", "unread": 0},
        {"id": 201, "title": "Mira", "type": "user", "unread": 0},
        {"id": 202, "title": "Tom H.", "type": "user", "unread": 2},
        {"id": -301, "title": "Ship It Crew", "type": "supergroup", "unread": 14},
        {"id": -302, "title": "Flat 12", "type": "group", "unread": 0},
        {"id": 401, "title": "Weather Bot", "type": "bot", "unread": 0},
        {"id": -501, "title": "Pixel Weather", "type": "channel", "unread": 4},
        {"id": -502, "title": "Tiny Deploys", "type": "channel", "unread": 30},
        {"id": -503, "title": "Alex Ships", "type": "channel", "unread": 0},
        {"id": 203, "title": "Old Friend", "type": "user", "unread": 0},     # quiet since 2024
    ]
    history = {}
    for c in chats:
        n = {100: 40, 201: 900, 202: 120, -301: 1500, -302: 200, 401: 30, -501: 300, -502: 500, -503: 46, 203: 50}[c["id"]]
        msgs, t = [], dt.datetime(2025 if c["id"] != 203 else 2023, 11, 1, 9, 0, tzinfo=dt.timezone.utc)
        for i in range(1, n + 1):
            if not (c["id"] == -301 and i % 50 in (1, 2, 3)):    # an album now and then: same second, same text
                t += dt.timedelta(minutes=rnd.randint(20, 60 * 24 * 400 // n))
            mine = c["type"] == "saved" or (c["type"] not in ("channel",) and rnd.random() < (0.5 if c["id"] > 0 else 0.25))
            m = {"id": i, "date": t, "from_me": mine, "text": rnd.choice(["ok", "private words 🔥", "ship it", ""])}
            if c["id"] == -301 and i % 50 in (0, 1, 2, 3):
                m.update(from_me=True, text="[video]")
            if c["id"] in (-301, 201) and i % 97 == 5:              # a pin or a join: not a message
                m.update(text="[service message]")
            r = rnd.random()
            if r < .08: m["media"] = {"type": "voice", "duration": rnd.randint(3, 90)}
            elif r < .2: m["media"] = {"type": "sticker", "emoji": rnd.choice("🫡😂")}
            if rnd.random() < .2: m["reactions"] = [{"emoji": "🔥", "count": rnd.randint(1, 3), "mine": not mine and rnd.random() < .5}]
            if c["id"] == -503: m["from_me"] = i % 7 != 3          # your channel; every seventh post by another admin
            if c["type"] == "channel": m.update(views=rnd.randint(100, 9000), forwards=rnd.randint(0, 20), comments=rnd.randint(0, 9))
            msgs.append(m)
        history[c["id"]] = msgs
    return chats, history

class Fake:
    def __init__(self, variant="a", offset=0):
        self.variant, self.offset, (self.chats, self.history) = variant, offset, build()
        self.calls = []
    def date(self, t):
        return int(t.timestamp()) if self.variant == "b" else t.isoformat().replace("+00:00", "Z")
    def msg(self, m):
        out = dict(m, date=self.date(m["date"]))
        if self.variant == "b":
            out["out"] = out.pop("from_me")
            out["message_id"] = out.pop("id")
            if "media" in out:
                md = out["media"]
                out["media"] = ("voice message, 0:%02d" % md["duration"]) if md["type"] == "voice" else "sticker " + md["emoji"]
            if "reactions" in out:
                out["reactions"] = {r["emoji"]: r["count"] for r in out["reactions"]}
        return out
    def between(self, cid, a):
        off = dt.timedelta(hours=self.offset)
        lo = dt.datetime.fromisoformat(a["since"]).replace(tzinfo=dt.timezone.utc) - off if a.get("since") else None
        hi = dt.datetime.fromisoformat(a["until"]).replace(tzinfo=dt.timezone.utc) - off if a.get("until") else None
        who = a.get("from")
        for m in self.history[cid]:
            if (lo and m["date"] < lo) or (hi and m["date"] >= hi): continue
            if who is not None and (m["from_me"] != (str(who) == "42")): continue
            yield dict(m, date=m["date"] + off) if a.get("by") else m
    def tool(self, name, a):
        v = self.variant
        if name == "my_profile": return {"id": 42, "username": "secret_handle", "first_name": "Alex"}
        if name == "list_chats":
            if a.get("archived") or a.get("folder"): return {"chats": []}
            rows = [dict(c, last_message={"from_me": False, "date": self.history[c["id"]][-1]["date"].isoformat()})
                    for c in self.chats]
            if v == "b": rows = [{"chat_id": c["id"], "name": c["title"], "kind": c["type"], "unread_count": c["unread"]} for c in self.chats]
            return {"chats": rows} if v == "a" else rows
        if name == "list_folders": return {"folders": []}
        if name == "message_counts":
            cid = a["chat"]; kind = next(c["type"] for c in self.chats if c["id"] == cid)
            if a.get("from") is None and kind not in ("channel", "supergroup"): raise KeyError("Telegram's search needs query, type or from")
            ms = list(self.between(cid, a))
            if a.get("from") is None and kind == "supergroup": ms = self.history[cid]      # ignores the dates
            by = a.get("by")
            if not by: return {"count": len(ms)} if v == "a" else {"total": len(ms)}
            tally = {}
            for m in ms:
                key = m["date"].strftime("%Y-%m-%d" if by == "day" else "%Y-%m-01")
                tally[key] = tally.get(key, 0) + 1
            return {"count": len(ms), "periods": [{"start": k, "count": n} for k, n in sorted(tally.items())]} if v == "a" else {"total": len(ms), "by_" + by: tally}
        if name == "my_sticker_sets":
            return {"sets": [{"title": "Gram", "short_name": "gramset", "stickers": 10, "kind": "emoji",
                              "link": "https://t.me/addemoji/gramset"},
                             {"title": "Rarely used", "short_name": "rare", "stickers": 2, "kind": "stickers"},
                             {"title": "Quotes", "short_name": "Quotes_by_fStikBot", "stickers": 3, "kind": "stickers"}]}
        if name == "send_message" and a.get("chat") == "@Stickers":
            box = self.__dict__.setdefault("stickers_chat", [])
            text = a["text"]
            box.append({"id": 1000 + len(box), "text": text, "outgoing": True, "from": "me"})
            if text.startswith("/packtop"):
                reply = ("#1 Gram\nInstalled today: 11\nRemoved today: 1\n\n#2 Not mine\nInstalled today: 1\n\n#3 Rarely used\nInstalled today: 0\n\n"
                         "You can use '/packtop N' to get N results (max. 100).")
            elif text == "/packstats":
                reply = "Choose a sticker set."
            elif text == "gramset":
                reply = ("Stats for the emoji set Gram:\n\nUsage today: 10246\nInstalled today: 8\nRemoved today: 1\n\n"
                         "Total usage: 4249427\nTotal installed: 3500\nTotal removed: 168")
            elif text == "rare":
                reply = "Stats for the sticker set Rarely used:\n\nTotal usage: 12\nTotal installed: 7\nTotal removed: 1"
            elif text.isdigit():
                reply = (f"Stats for the emoji set Gram for {text}:\n\nUsage: {4000000 if text == '2026' else 249427}\n"
                         f"Installed: {3000 if text == '2026' else 500}\nRemoved: 100")
            else:
                reply = "Invalid set selected."
            box.append({"id": 1000 + len(box), "text": reply, "outgoing": False, "from": "Stickers"})
            return {"message_id": box[-2]["id"]}
        if name == "read_messages" and a.get("chat") == "@Stickers":
            return {"messages": self.__dict__.get("stickers_chat", [])[-a.get("limit", 5):]}
        if name == "search_messages" and not a.get("chat"):           # across chats: is there any message of mine?
            lo = dt.datetime.fromisoformat(a["since"]).replace(tzinfo=dt.timezone.utc)
            hi = dt.datetime.fromisoformat(a["until"]).replace(tzinfo=dt.timezone.utc)
            hits = [self.msg(m) for c in self.chats for m in self.history[c["id"]] if m["from_me"] and lo <= m["date"] < hi]
            return {"results": hits[:a.get("limit", 20)]}
        if name == "read_messages":
            hole = getattr(self, "hole", None)                       # older history not loaded yet, a few times
            if hole and a.get("chat") == hole[0] and a.get("before") and a["before"] <= hole[1] and self.hole_left > 0:
                self.hole_left -= 1
                return {"messages": [], "older_not_loaded": "Older messages are not loaded yet."}
            ms = self.history[a["chat"]]
            if a.get("before"): ms = [m for m in ms if m["id"] < a["before"]]
            elif a.get("date"):
                end = dt.datetime.fromisoformat(a["date"]).replace(tzinfo=dt.timezone.utc) + dt.timedelta(days=1) \
                    - dt.timedelta(hours=self.offset)                # the end of the day on the user's Mac
                ms = [m for m in ms if m["date"] < end]
            page = ms[-a.get("limit", 20):]
            out = {"messages": [self.msg(m) for m in page]}
            if len(page) == a.get("limit", 20) and len(ms) > len(page): out["next_before"] = page[0]["id"]
            return out
        if name == "search_messages":                                 # since/until are UTC days, like Dictator's
            ms = [m for m in self.history[a["chat"]]
                  if str(a.get("from")) == "42" and m["from_me"]
                  and (not a.get("since") or m["date"] >= dt.datetime.fromisoformat(a["since"]).replace(tzinfo=dt.timezone.utc))
                  and (not a.get("until") or m["date"] < dt.datetime.fromisoformat(a["until"]).replace(tzinfo=dt.timezone.utc))]
            ms = ms[::-1]
            off, lim = a.get("offset", 0), a.get("limit", 20)
            page = ms[off:off + lim]
            out = {"results": [self.msg(m) for m in page]}
            if getattr(self, "stop_early", False) and len(ms) > off + lim:   # Dictator's scan ran out
                out["paging_note"] = "The search stopped before the end"
                return out
            if len(ms) > off + lim:
                out["more"] = True
                if off + lim <= int(getattr(self, "search_cap", 1000)): out["next_offset"] = off + len(page)
            return out
        if name == "admin_log":
            if a["chat"] != -503: raise KeyError("you are not an admin there")
            return {"events": []}
        if name == "recent_calls":
            return {"calls": [{"name": "Mira", "date": self.date(dt.datetime(2026, 3, 3, 20, 0, tzinfo=dt.timezone.utc)), "duration": 3047, "direction": "outgoing"},
                              {"name": "Tom H.", "date": self.date(dt.datetime(2026, 5, 3, 20, 0, tzinfo=dt.timezone.utc)), "duration": 600},
                              {"name": "Tom H.", "date": self.date(dt.datetime(2026, 6, 3, 20, 0, tzinfo=dt.timezone.utc)), "status": "missed"}]}
        if name == "profile_gifts":
            return {"gifts": [{"title": "Plush", "sender": {"name": "Mira"}, "date": "2026-03-08", "stars": 500},
                              {"title": "Old", "sender": {"name": "Mira"}, "date": "2025-03-08", "stars": 50}]}
        if name == "stars_history":
            return {"transactions": [{"amount": -250, "date": "2026-04-01T10:00:00Z", "kind": "gift", "with": "Tom H."},
                                     {"amount": -15, "date": "2026-04-02T10:00:00Z", "kind": "paid reaction", "with": "X"}], "more": False}
        if name == "story_archive": return {"stories": [{"id": 1, "date": "2026-02-02T08:00:00Z", "views": 312}]}
        if name == "profile_photo": return {"path": "/nonexistent/me.jpg"}
        raise KeyError("no such tool " + name)

def serve(variant="a", port=0, offset=0):
    fake = Fake(variant, offset)
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
            tool = self.path.rsplit("/", 1)[-1]
            fake.calls.append((tool, body))
            if DELAY:                                    # FAKE_DELAY=0.3: seconds per Telegram search, like the real one
                import time
                spans = {"day": 31, "week": 5, "month": 12}
                time.sleep(DELAY * (spans.get(body.get("by"), 1) if tool == "message_counts" else 1))
            try: reply = {"ok": True, "result": fake.tool(tool, body)}
            except KeyError as e: reply = {"ok": False, "error": str(e)}
            data = json.dumps(reply).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        def log_message(self, *a): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, fake

if __name__ == "__main__":
    srv, fake = serve(sys.argv[1] if len(sys.argv) > 1 else "a", int(sys.argv[2]) if len(sys.argv) > 2 else 8765)
    print(srv.server_address[1], flush=True)
    threading.Event().wait()
