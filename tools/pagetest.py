"""How far list_chats reaches at each page size (python3 tools/pagetest.py [SIZES], inside the VM)."""
import json, sys
sys.path.insert(0, __import__("os").path.expanduser("~/tg-wrapped/scripts"))
from wrapped import harness, _records, _get

def pagetest(argv):
    """tg-wrapped pagetest [SIZES]: how far list_chats reaches at each page size, main list and archive.
    Prints one line per list and size: calls, distinct chats, oldest last message, seconds, last note."""
    import time
    sizes = [int(x) for x in argv] or [5, 10, 20, 50]
    for archived in (False, True):
        for size in sizes:
            cursor, ids, calls, oldest, began, result, kinds = "start", set(), 0, "", time.time(), {}, {}
            while cursor and calls < 2000:
                arguments = {"limit": size, "cursor": cursor, **({"archived": True} if archived else {})}
                try:
                    result = harness("list_chats", arguments) or {}
                except Exception as error:
                    result = {"note": str(error)}
                    break
                calls += 1
                for chat in _records(result, "chats", "items"):
                    key = str(_get(chat, "id", "chat_id"))
                    if key not in ids:
                        kinds[str(_get(chat, "type", "kind") or "?")] = kinds.get(str(_get(chat, "type", "kind") or "?"), 0) + 1
                    ids.add(key)
                    last = _get(chat, "last_message")
                    day = str(_get(last, "date") if isinstance(last, dict) else last or "")
                    oldest = day if day and (not oldest or day < oldest) else oldest
                cursor = None if result.get("done") else result.get("next_cursor")
            print(json.dumps({"list": "archive" if archived else "main", "page": size, "calls": calls,
                              "chats": len(ids), "kinds": kinds, "oldest": oldest, "seconds": int(time.time() - began),
                              "note": str(result.get("note") or "")[:120]}, ensure_ascii=False), flush=True)
    return 0



if __name__ == "__main__":
    pagetest(sys.argv[1:])
