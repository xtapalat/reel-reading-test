"""Reel Reading, Phase 2 (version 2): ask Claude to judge and summarize each article.
Reads out/articles.json (made by pipeline.py) and writes out/feed.json.
The API key comes from the ANTHROPIC_API_KEY secret and is never printed."""
import json
import os
import re
import time

import requests

MODEL = "claude-haiku-5-5"
API = "https://api.anthropic.com/v1/messages"
MAX_WORDS_SENT = 3500   # long articles are trimmed before sending

TOPICS = ["current-events", "politics", "sports", "cooking", "funny", "teen-culture",
          "movies-tv", "science", "space", "tech", "ai", "money", "history", "dc", "arts", "health", "other"]

SYSTEM = """You help build a reading feed for a curious 14-year-old boy who likes news, sports, cooking, humor and science. You are given one article. Reply with a single JSON object and nothing else.

Fields:
- "teen_ok": true or false. False if the article is mainly about gambling or betting, sexual content, graphic violence or gore, self-harm or suicide detail, drugs as a how-to, conspiracy or misinformation, rage-bait or outrage-farming, or gateway content to those. Also false if it is adult-only in a way a 14-year-old would not follow or benefit from (for example a wedding gown shop review or a fertility-clinic story). Serious news about war, crime or politics is fine when reported straight.
- "teen_reason": one short sentence saying why.
- "hook": a headline of at most 12 words that is honest and curious, with no clickbait and no outrage.
- "summary": 2 to 4 sentences, at most 70 words, in plain direct language for a 14-year-old. Use only facts stated in the article. Add nothing from outside it. If the article is opinion or satire, say so in the summary.
- "topics": 1 or 2 values from this list: """ + ", ".join(TOPICS) + """.
- "difficulty": "easy", "medium" or "hard" for reading level.
- "flags": a list of short strings, only for a real concern a parent would want to know about (graphic detail, strong language, one-sided opinion, sexual references). Ordinary news, business or product content gets an empty list []."""


def ask(article):
    words = article["text"].split()
    body = " ".join(words[:MAX_WORDS_SENT])
    user = f"Source: {article['source']}\nTitle: {article['title']}\n\nArticle:\n{body}"
    payload = {"model": MODEL, "max_tokens": 2500, "system": SYSTEM,
               "messages": [{"role": "user", "content": user}]}
    headers = {"x-api-key": os.environ["ANTHROPIC_API_KEY"],
               "anthropic-version": "2023-06-01", "content-type": "application/json"}
    last = ""
    for attempt in range(5):
        r = requests.post(API, headers=headers, json=payload, timeout=90)
        if r.status_code in (429, 500, 502, 503, 529):
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        data = r.json()
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        try:
            return parse(text), data.get("usage", {})
        except Exception:
            last = f"stop_reason={data.get('stop_reason')} reply={text[:150]!r}"
            payload["messages"] = [{"role": "user", "content": user + "\n\nReply with only the JSON object, starting with { and ending with }."}]
    raise RuntimeError("no usable JSON: " + last)


def parse(text):
    m = re.search(r"\{.*\}", text, re.S)
    obj = json.loads(m.group(0))
    obj["teen_ok"] = bool(obj.get("teen_ok"))
    obj["topics"] = [t for t in obj.get("topics", []) if t in TOPICS][:2] or ["other"]
    obj["flags"] = obj.get("flags") or []
    return obj


def main():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("No ANTHROPIC_API_KEY secret found. Add it under Settings > Secrets and variables > Actions.")
        return
    with open("out/articles.json", encoding="utf-8") as f:
        articles = json.load(f)
    feed, tin, tout, errors = [], 0, 0, 0
    for a in articles:
        try:
            result, usage = ask(a)
        except Exception as e:
            errors += 1
            print(f"ERROR {a['source']} | {a['title'][:50]} ({type(e).__name__}: {str(e)[:250]})")
            continue
        tin += usage.get("input_tokens", 0)
        tout += usage.get("output_tokens", 0)
        a.update(result)
        feed.append(a)
        mark = "OK  " if a["teen_ok"] else "NO  "
        print(f"{mark}{a['source']} | {a['title'][:60]}")
        print(f"     hook: {a['hook']}")
        print(f"     summary: {a['summary']}")
        if not a["teen_ok"] or a["flags"]:
            print(f"     why/flags: {a['teen_reason']} {a['flags']}")
    with open("out/feed.json", "w", encoding="utf-8") as f:
        json.dump(feed, f, ensure_ascii=False, indent=1)
    ok = sum(1 for a in feed if a["teen_ok"])
    print(f"\nDone: {len(feed)} judged ({ok} fine for teen, {len(feed) - ok} not), {errors} errors.")
    print(f"Tokens used: {tin} in, {tout} out")


if __name__ == "__main__":
    main()
