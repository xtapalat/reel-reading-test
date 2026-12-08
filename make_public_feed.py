# Builds site/feed.json (public-safe) from out/feed.json. No article text is published.
# Copied articles are remembered in data/copies_public.json so they stay in the feed after today's run.
import json, os

COPIES_FILE = "data/copies_public.json"
MAX_COPIES = 100


def card(a):
    words = a.get("words") or len((a.get("text") or "").split())
    return {
        "source": a.get("source", ""), "link": a.get("link", ""),
        "hook": a["hook"], "summary": a["summary"],
        "topics": a.get("topics", [])[:3], "difficulty": a.get("difficulty", ""),
        "minutes": max(1, round(words / 200)) if words else 0,
        "copied": bool(a.get("copied")), "by": a.get("by", ""), "adult": not a.get("teen_ok"),
    }


src = json.load(open("out/feed.json", encoding="utf-8"))
regular, new_copies = [], []
for a in src:
    if not a.get("hook") or not a.get("summary"):
        continue
    if a.get("copied"):
        new_copies.append(card(a))
    elif a.get("teen_ok"):
        regular.append(card(a))

old = json.load(open(COPIES_FILE, encoding="utf-8")) if os.path.exists(COPIES_FILE) else []
merged = {c["link"]: c for c in old}
merged.update({c["link"]: c for c in new_copies})
copies = list(merged.values())[-MAX_COPIES:]
os.makedirs("data", exist_ok=True)
json.dump(copies, open(COPIES_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

links = {c["link"] for c in copies}
public = copies + [r for r in regular if r["link"] not in links]
os.makedirs("site", exist_ok=True)
json.dump(public, open("site/feed.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("public items:", len(public), f"(copied: {len(copies)})")
