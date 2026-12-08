"""Reel Reading, Phase 1 pipeline (version 3).
Reads each source's feed, fetches the newest articles, extracts the text,
strips leftover junk at the end, tags topics and audience, applies the
blocked-topics check, and writes out/articles.json plus a printed report.
It does not call Claude and needs no API key."""
import html
import json
import os
import re
import time

import feedparser
import requests
import trafilatura

# audience: "all" = fine for the 14-year-old; "adult" = adult profile only.
# tested: True = fetched fine from GitHub already; False = not tried yet.
SOURCES = [
    dict(name="NPR", url="https://feeds.npr.org/1001/rss.xml", audience="all", topics=[], tested=True),
    dict(name="NPR Politics", url="https://feeds.npr.org/1014/rss.xml", audience="all", topics=["politics"], tested=True),
    dict(name="NPR Business", url="https://feeds.npr.org/1006/rss.xml", audience="adult", topics=["money"], tested=True),
    dict(name="BBC News", url="https://feeds.bbci.co.uk/news/rss.xml", audience="all", topics=[], tested=True),
    dict(name="PBS NewsHour", url="https://www.pbs.org/newshour/feeds/rss/headlines", audience="all", topics=[], tested=True),
    dict(name="The Guardian", url="https://www.theguardian.com/world/rss", audience="all", topics=[], tested=True),
    dict(name="Axios", url="https://api.axios.com/feed/", audience="all", topics=[], tested=True),
    dict(name="Quanta", url="https://www.quantamagazine.org/feed/", audience="all", topics=["science"], tested=True),
    dict(name="Smithsonian", url="https://www.smithsonianmag.com/rss/latest_articles/", audience="all", topics=["science", "history"], tested=True),
    dict(name="NASA", url="https://www.nasa.gov/feed/", audience="all", topics=["science", "space"], tested=True),
    dict(name="Mental Floss", url="https://www.mentalfloss.com/rss.xml", audience="all", topics=["funny", "trivia"], tested=True),
    dict(name="McSweeney's", url="https://feeds.feedburner.com/mcsweeneys", audience="all", topics=["funny"], tested=True),
    dict(name="Vulture", url="https://feeds.feedburner.com/nymag/vulture", audience="all", topics=["movies-tv"], tested=True),
    dict(name="RogerEbert.com", url="https://www.rogerebert.com/feed", audience="all", topics=["movies-tv"], tested=True),
    dict(name="Washingtonian", url="https://www.washingtonian.com/feed/", audience="all", topics=["dc"], tested=True),
    # Marketplace answered 403 on Dec 7, so it is left out for now.
    dict(name="Ars Technica", url="https://feeds.arstechnica.com/arstechnica/index", audience="adult", topics=["tech"], tested=True),
    dict(name="The Verge", url="https://www.theverge.com/rss/index.xml", audience="adult", topics=["tech"], tested=True),
    dict(name="MIT Tech Review", url="https://www.technologyreview.com/feed/", audience="adult", topics=["tech", "ai"], tested=True),
]

PER_SOURCE = 5      # newest articles to try from each feed
MIN_WORDS = 150     # shorter than this is not worth a card
HEADERS = {"User-Agent": "ReelReadingTest/0.1 (personal project)"}

# Topic words used for mixed sources (NPR, BBC, PBS, Guardian...).
TOPIC_WORDS = {
    "sports": ["nfl", "quarterback", "touchdown", "titans", "nba", "playoffs", "head coach", "championship game", "super bowl"],
    "politics": ["congress", "senate", "white house", "election", "democrats", "republicans", "supreme court", "legislature"],
    "science": ["scientists", "researchers", "species", "climate", "fossil", "physics", "biology", "genome"],
    "space": ["nasa", "rocket", "orbit", "astronaut", "telescope", "spacecraft", "mars"],
    "cooking": ["recipe", "baking", "dough", "simmer", "ingredients", "oven"],
    "movies-tv": ["film", "movie", "director", "box office", "streaming", "episode", "actor", "actress"],
    "tech": ["software", "chip", "startup", "smartphone", "cybersecurity", "robot", "laptop"],
    "ai": ["artificial intelligence", "chatbot", "machine learning", "openai", "anthropic", "language model"],
    "money": ["inflation", "tariff", "stock market", "economy", "interest rates", "wages", "unemployment"],
    "teen-culture": ["teenagers", "high school", "social media", "video game", "tiktok", "gen z"],
}

# Blocked-topic check (first pass: simple words; Claude does a better check in Phase 2).
# (words, how many mentions it takes to block). One passing "casino" in a film
# review should not block it, but an article full of betting talk should.
BLOCKED_WORDS = {
    "gambling": (["sportsbook", "parlay", "betting odds", "place a bet", "casino", "online betting", "prop bet"], 3),
    "adult-content": (["porn", "pornography", "onlyfans", "explicit sexual"], 1),
    "self-harm-detail": (["suicide method", "how to self-harm"], 1),
}

# Titles that are digests, listicles or shopping, not real articles.
SKIP_TITLES = re.compile(r"^the download|gift guide|holiday gifts|gifts that|best .{0,30}deals|things to do in the dc", re.I)

# Everything after these markers is page furniture, not article.
CUT_MARKERS = ["Keep Exploring", "Discover More Topics", "Related Stories", "More from "]

# If one of these appears near the end, cut from the start of its line.
TAIL_PHRASES = ["NPR cannot guarantee transcripts", "in the Guardian app for more", "The article has been updated",
                "Go deeper:", "This is breaking news", "Copyright ©"]

# PBS segments are TV transcripts ("Amna Nawaz:" on its own line), which read badly.
TRANSCRIPT = re.compile(r"^[A-Z][\w.']+( [A-Z][\w.']+)?:$", re.M)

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
    blob = (title + " " + text[:2000]).lower()
    scores = []
    for topic, words in TOPIC_WORDS.items():
        n = sum(len(re.findall(r"\b" + re.escape(w) + r"\b", blob)) for w in words)
        if n >= 3 and topic not in tags:
            scores.append((n, topic))
    for _, topic in sorted(scores, reverse=True)[:2]:
        tags.append(topic)
    return tags


def blocked_reason(title, text):
    blob = (title + " " + text).lower()
    for reason, (words, needed) in BLOCKED_WORDS.items():
        hits = sum(blob.count(w) for w in words)
        if hits >= needed:
            return f"{reason} ({hits} mentions)"
    return None


def clean(text):
    """Tidy characters and cut page furniture from the end."""
    text = html.unescape(text or "").replace("\xa0", " ")
    if "â€" in text or "Ã" in text or "Â" in text:
        try:
            text = text.encode("latin-1").decode("utf-8")
        except Exception:
            pass
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    text = re.sub(r"\s*The post .{0,250}? first appeared on .*$", "", text, flags=re.S)
    for marker in CUT_MARKERS:
        i = text.rfind(marker)
        if i > len(text) * 0.6:
            text = text[:i]
    m = re.search(r"\n\s*Related\s*\n", text)
    if m and m.start() > len(text) * 0.6:
        text = text[:m.start()]
    for phrase in TAIL_PHRASES:
        i = text.rfind(phrase)
        if i > len(text) * 0.7:
            j = text.rfind("\n", 0, i)
            text = text[:j] if j > 0 else text[:i]
    return text.strip()


def feed_text(entry):
    raw = entry.content[0].value if "content" in entry else entry.get("summary", "")
    return re.sub(r"<[^>]+>", " ", raw or "")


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
                    text = trafilatura.extract(p.content) or ""
                text = strip_trailing_junk(clean(text))
                title = html.unescape(entry.get("title", "")).strip()
                if SKIP_TITLES.search(title):
                    counts["short"] += 1
                    continue
                if len(TRANSCRIPT.findall(text)) >= 4:
                    counts["short"] += 1  # transcript, skipped
                    continue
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
        mine = [a for a in articles if a["source"] == src["name"]]
        flag = "" if src["tested"] else " [first test]"
        if mine:
            report.append(f"   ends: {mine[0]['ends'][-90:]!r}")
        report.append(f"{src['name']}{flag}: tried {counts['tried']}, kept {counts['kept']}, "
                      f"too short {counts['short']}, blocked {counts['blocked']}, failed {counts['failed']}")

    with open("out/articles.json", "w", encoding="utf-8") as f:
        json.dump(articles, f, ensure_ascii=False, indent=1)
    teen = [a for a in articles if a["audience"] == "all"]
    print("\n".join(report))
    print(f"\nTotal kept: {len(articles)} (teen feed {len(teen)}, adult-only {len(articles) - len(teen)})")


if __name__ == "__main__":
    main()
