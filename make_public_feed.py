# Builds site/feed.json (public-safe) from out/feed.json. No article text is published.
import json, os
src = json.load(open("out/feed.json", encoding="utf-8"))
keep = []
for a in src:
    if not a.get("teen_ok") or not a.get("hook") or not a.get("summary"):
        continue
    words = a.get("words") or len((a.get("text") or "").split())
    keep.append({
        "source": a.get("source", ""), "link": a.get("link", ""),
        "hook": a["hook"], "summary": a["summary"],
        "topics": a.get("topics", [])[:3], "difficulty": a.get("difficulty", ""),
        "minutes": max(1, round(words / 200)) if words else 0,
    })
os.makedirs("site", exist_ok=True)
json.dump(keep, open("site/feed.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("public items:", len(keep))
