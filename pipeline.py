"""Reel Reading, Phase 1 pipeline.
Reads each source's feed, fetches the newest articles, extracts the text,
strips leftover junk at the end, tags topics and audience, applies the
blocked-topics check, and writes out/articles.json plus a printed report.
It does not call Claude and needs no API key."""
import json
import os
import re
import time

import feedparser
import requests
import trafilatura

# audience: "all" = fine for the 14-year-old; "adult" = adult profile only.
# tested: True = fetched fine from GitHub on Dec 6; False = not tried yet.
SOURCES = [
    dict(name="NPR", url="https://feeds.npr.org/1001/rss.xml", audience="all", topics=[], tested=True),
    dict(name="NPR Politics", url="https://feeds.npr.org/1014/rss.xml", audience="all", topics=["politics"], tested=False),
    dict(name="NPR Business", url="https://feeds.npr.org/1006/rss.xml", audience="adult", topics=["money"], tested=False),
    dict(name="BBC News", url="https://feeds.bbci.co.uk/news/rss.xml", audience="all", topics=[], tested=True),
    dict(name="PBS NewsHour", url="https://www.pbs.org/newshour/feeds/rss/headlines", audience="all", topics=[], tested=False),
    dict(name="The Guardian", url="https://www.theguardian.com/world/rss", audience="all", topics=[], tested=False),
    dict(name="Axios", url="https://api.axios.com/feed/", audience="all", topics=["politics"], tested=False),
    dict(name="Quanta", url="https://www.quantamagazine.org/feed/", audience="all", topics=["science"], tested=True),
    dict(name="Smithsonian", url="https://www.smithsonianmag.com/rss/latest_articles/", audience="all", topics=["science", "history"], tested=True),
    dict(name="NASA", url="https://www.nasa.gov/feed/", audience="all", topics=["science", "space"], tested=True),
    dict(name="Mental Floss", url="https://www.mentalfloss.com/rss.xml", audience="all", topics=["funny", "trivia"], tested=True),
    dict(name="McSweeney's", url="https://www.mcsweeneys.net/feed", audience="all", topics=["funny"], tested=False),
    dict(name="Vulture", url="https://www.vulture.com/rss/index.xml", audience="all", topics=["movies-tv"], tested=False),
    dict(name="RogerEbert.com", url="https://www.rogerebert.com/feed", audience="all", topics=["movies-tv"], tested=False),
    dict(name="Washingtonian", url="https://www.washingtonian.com/feed/", audience="all", topics=["dc"], tested=False),
    dict(name="Marketplace", url="https://www.marketplace.org/feed/", audience="adult", topics=["money"], tested=False),
    dict(name="Ars Technica", url="https://feeds.arstechnica.com/arstechnica/index", audience="adult", topics=["tech"], tested=True),
    dict(name="The Verge", url="https://www.theverge.com/rss/index.xml", audience="adult", topics=["tech"], tested=True),
    dict(name="MIT Tech Review", url="https://www.technologyreview.com/feed/", audience="adult", topics=["tech", "ai"], tested=True),
]

PER_SOURCE = 5      # newest articles to try from each feed
MIN_WORDS = 150     # shorter than this is not worth a card
HEADERS = {"User-Agent": "ReelReadingTest/0.1 (personal project)"}

# Topic words used for mixed sources (NPR, BBC, PBS, Guardian...).
TOPIC_WORDS = {
    "sports": ["nfl", "quarterback", "touchdown", "titans", "nba", "playoff", "coach", "season", "championship"],
    "politics": ["congress", "senate", "white house", "election", "president", "democrat", "republican", "governor", "supreme court"],
    "science": ["scientist", "researchers", "study", "species", "climate", "fossil", "physics", "biology"],
    "space": ["nasa", "rocket", "orbit", "astronaut", "telescope", "planet", "moon", "mars"],
    "cooking": ["recipe", "bake", "baking", "dough", "simmer", "chef", "flavor"],
    "movies-tv": ["film", "movie", "director", "box office", "streaming", "episode", "series", "actor"],
    "tech": ["software", "app", "chip", "startup", "smartphone", "cybersecurity", "robot"],
    "ai": ["artificial intelligence", "ai model", "chatbot", "machine learning", "openai", "anthropic"],
    "money": ["inflation", "tariff", "stocks", "economy", "interest rate", "wages", "prices", "market"],
    "teen-culture": ["teen", "teenagers", "students", "school", "social media", "gaming", "tiktok"],
}

# Blocked-topic check (first pass: simple words; Claude does a better check in Phase 2).
BLOCKED_WORDS = {
    "gambling": ["sportsbook", "parlay", "betting odds", "place a bet", "casino", "online betting", "prop bet"],
    "adult-content": ["porn", "pornography", "onlyfans", "explicit sexual"],
    "self-harm-detail": ["suicide method", "how to self-harm"],
}

JUNK_LINE = re.compile(
    r"(related|read more|read next|more from|sign up|subscribe|newsletter|follow us|share this|"
    r"copyright|all rights reserved|advertisement|support our|donate|image credit|photo:|"
    r"this story originally|contributed to this|editor'?s note|click here|listen to|watch:)",
    re.I,
)


def strip_trailing_junk(text):
    """Remove short, non-sentence lines at the end (credits, promos, 'Related')."""
    lines = [l for l in text.split("\n") if l.strip()]
    while lines:
        last = lines[-1].strip()
        words = len(last.split())
        looks_like_sentence = last[-1:] in ".?!\"'”’)"
        if words < 25 and (JUNK_LINE.search(last) or not looks_like_sentence):
            lines.pop()
        elif words < 40 and JUNK_LINE.search(last) and words < 18:
            lines.pop()
        else:
            break
    return "\n".join(lines)


def tag_topics(title, text, base):
    tags = list(base)
    blob = (title + " " + text[:1500]).lower()
    scores = []
    for topic, words in TOPIC_WORDS.items():
        n = sum(blob.count(w) for w in words)
        if n >= 2 and topic not in tags:
            scores.append((n, topic))
    for _, topic in sorted(scores, reverse=True)[:2]:
        tags.append(topic)
    return tags


def blocked_reason(title, text):
    blob = (title + " " + text).lower()
    for reason, words in BLOCKED_WORDS.items():
        for w in words:
            if w in blob:
                return f"{reason} ('{w}')"
    return None


def feed_text(entry):
    html = entry.content[0].value if "content" in entry else entry.get("summary", "")
    return re.sub(r"<[^>]+>", " ", html or "")


def main():
    os.makedirs("out", exist_ok=True)
    articles, report = [], []
    seen = set()
    for src in SOURCES:
        counts = dict(tried=0, kept=0, short=0, blocked=0, failed=0)
        try:
            r = requests.get(src["url"], headers=HEADERS, timeout=20)
            feed = feedparser.parse(r.content)
            if not feed.entries:
                report.append(f"{src['name']}: FEED EMPTY (HTTP {r.status_code})")
                continue
        except Exception as e:
            report.append(f"{src['name']}: FEED FAILED ({type(e).__name__}: {e})")
            continue
        for entry in feed.entries[:PER_SOURCE]:
            link = entry.get("link", "")
            if not link or link in seen:
                continue
            seen.add(link)
            counts["tried"] += 1
            try:
                ft = feed_text(entry)
                if len(ft.split()) > 300:
                    text = ft  # the feed itself carries the article
                else:
                    p = requests.get(link, headers=HEADERS, timeout=20)
                    text = trafilatura.extract(p.text) or ""
                text = strip_trailing_junk(text)
                title = entry.get("title", "").strip()
                words = len(text.split())
                if words < MIN_WORDS:
                    counts["short"] += 1
                    continue
                why = blocked_reason(title, text)
                if why:
                    counts["blocked"] += 1
                    report.append(f"   BLOCKED {src['name']}: {title[:60]} -> {why}")
                    continue
                counts["kept"] += 1
                articles.append(dict(
                    source=src["name"], audience=src["audience"], title=title, link=link,
                    published=entry.get("published", ""), words=words,
                    minutes=max(1, round(words / 230)),
                    topics=tag_topics(title, text, src["topics"]), text=text,
                    ends=text[-120:],
                ))
            except Exception as e:
                counts["failed"] += 1
                report.append(f"   FAILED {src['name']}: {link[:70]} ({type(e).__name__})")
            time.sleep(1)
        flag = "" if src["tested"] else " [first test]"
        report.append(f"{src['name']}{flag}: tried {counts['tried']}, kept {counts['kept']}, "
                      f"too short {counts['short']}, blocked {counts['blocked']}, failed {counts['failed']}")

    with open("out/articles.json", "w", encoding="utf-8") as f:
        json.dump(articles, f, ensure_ascii=False, indent=1)
    teen = [a for a in articles if a["audience"] == "all"]
    print("\n".join(report))
    print(f"\nTotal kept: {len(articles)} (teen feed {len(teen)}, adult-only {len(articles) - len(teen)})")
    print("\nHow each kept article ends (check for junk):")
    for a in articles:
        print(f"- {a['source']} | {a['title'][:50]} | {a['words']}w | {','.join(a['topics'])}\n    ends: {a['ends']!r}")


if __name__ == "__main__":
    main()
