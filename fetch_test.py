import os
import re
import time

import feedparser
import requests
import trafilatura

SOURCES = [
    ("NPR", "https://feeds.npr.org/1001/rss.xml"),
    ("BBC News", "https://feeds.bbci.co.uk/news/rss.xml"),
    ("Quanta", "https://www.quantamagazine.org/feed/"),
    ("Smithsonian", "https://www.smithsonianmag.com/rss/latest_articles/"),
    ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index"),
    ("The Verge", "https://www.theverge.com/rss/index.xml"),
    ("NASA", "https://www.nasa.gov/feed/"),
    ("Mental Floss", "https://www.mentalfloss.com/rss.xml"),
    ("MIT Tech Review", "https://www.technologyreview.com/feed/"),
]

HEADERS = {"User-Agent": "ReelReadingTest/0.1 (personal project)"}

os.makedirs("out", exist_ok=True)


def count_words(html):
    return len(re.sub(r"<[^>]+>", " ", html or "").split())


for name, feed_url in SOURCES:
    try:
        r = requests.get(feed_url, headers=HEADERS, timeout=20)
        feed = feedparser.parse(r.content)
        if not feed.entries:
            print(f"{name}: FEED EMPTY (HTTP {r.status_code})")
            continue
        entry = feed.entries[0]
        if "content" in entry:
            feed_text = entry.content[0].value
        else:
            feed_text = entry.get("summary", "")
        start = time.time()
        p = requests.get(entry.link, headers=HEADERS, timeout=20)
        text = trafilatura.extract(p.text) or ""
        print(
            f"{name}: feed text {count_words(feed_text)} words | "
            f"page HTTP {p.status_code}, {len(text.split())} words extracted "
            f"in {time.time() - start:.1f}s"
        )
        print(f"   link:   {entry.link}")
        print(f"   starts: {text[:150]!r}")
        print(f"   ends:   {text[-150:]!r}")
        with open(f"out/{name}.txt", "w", encoding="utf-8") as f:
            f.write(entry.link + "\n\n" + text)
    except Exception as e:
        print(f"{name}: FAILED ({type(e).__name__}: {e})")
