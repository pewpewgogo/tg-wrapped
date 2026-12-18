"""What each tool a no-export collection needs returns, as shapes (python3 tools/probe.py, inside the VM)."""
import json, sys
sys.path.insert(0, __import__("os").path.expanduser("~/tg-wrapped/scripts"))
from wrapped import *  # noqa: F401,F403
from wrapped import _shape, _records, _get, _eligible_chats, _chat_kind, harness, dt  # noqa: F401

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
    profile = step("my_profile", "my_profile") or {}
    me = _get(_get(profile, "user") or profile, "id", "user_id")
    listed = step("list_chats", "list_chats", limit=100)
    chats = _eligible_chats(_records(listed, "chats", "items"), {str(me)}) if me else []
    chat = _get(chats[0], "id", "chat_id") if chats else None
    if chat is not None:
        mine = {"from": me} if me is not None else {}
        step("message_counts", "message_counts", chat=chat, since=f"{today.year}-01-01", **mine)
        step("message_counts by day", "message_counts", chat=chat, since=today.replace(day=1).isoformat(),
             by="day", **mine)
        step("message_counts by type", "message_counts", chat=chat, since=f"{today.year}-01-01", by="type", **mine)
        step("read_messages", "read_messages", chat=chat, limit=5)
    step("recent_calls", "recent_calls", limit=3)
    step("profile_photo", "profile_photo")
    # the rest of Telegram: a channel the user follows, their stories, gifts and Stars spent on gifts
    channel = next((_get(c, "id", "chat_id") for c in chats if _chat_kind(c, {str(me)}) == "channel"), None)
    if channel is not None:
        step("message_counts channel", "message_counts", chat=channel, since=f"{today.year}-01-01",
             until=f"{today.year + 1}-01-01")
        step("read_messages channel", "read_messages", chat=channel, limit=3)
        step("read_messages channel before the year", "read_messages", chat=channel,
             date=f"{today.year - 1}-12-31", limit=1)
        step("admin_log channel", "admin_log", chat=channel, limit=1)
    step("list_folders", "list_folders")
    step("story_archive", "story_archive", limit=3)
    step("profile_gifts", "profile_gifts", limit=3)
    step("stars_history outgoing", "stars_history", direction="outgoing", from_date=f"{today.year}-01-01", limit=5)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(probe())
