# Runs in the daily workflow after pipeline.py and before enrich.py.
# 1. Picks up articles copied with the bookmark (Firestore "submissions"), fetches and cleans them,
#    and adds them to out/articles.json so enrich.py summarizes them like everything else.
# 2. Stores full text privately in Firestore "fulltext" for copied and liked articles (never published).
import json, os, time
import requests, trafilatura
import firebase_admin
from firebase_admin import credentials, firestore
import pipeline as P


def jshash(s):
    """Same id the phone page computes for a link."""
    h = 5381
    u = s.encode("utf-16-le")
    for i in range(0, len(u), 2):
        h = ((h << 5) + h + (u[i] | (u[i + 1] << 8))) & 0xFFFFFFFF
    return format(h, "x")


def fetch_text(url, selection):
    text = ""
    try:
        r = requests.get(url, headers=P.HEADERS, timeout=25)
        text = trafilatura.extract(r.content) or ""
    except Exception as e:
        print(f"   fetch failed: {type(e).__name__}")
    text = P.strip_trailing_junk(P.clean(text))
    if len(text.split()) < P.MIN_WORDS and len((selection or "").split()) >= 80:
        text = P.strip_trailing_junk(P.clean(selection))
    return text


def save_fulltext(db, link, title, source, text):
    db.collection("fulltext").document(jshash(link)).set(
        {"text": text, "title": title, "url": link, "source": source, "ts": firestore.SERVER_TIMESTAMP})


def main():
    sa = os.environ.get("FIREBASE_SERVICE_ACCOUNT")
    if not sa:
        print("No FIREBASE_SERVICE_ACCOUNT secret found; skipping copied articles and full text.")
        return
    firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
    db = firestore.client()
    with open("out/articles.json", encoding="utf-8") as f:
        articles = json.load(f)
    by_link = {a["link"]: a for a in articles}

    # 1. copied articles
    added = failed = 0
    for doc in db.collection("submissions").where("status", "==", "new").stream():
        d = doc.to_dict()
        url, who, title = d.get("url", ""), d.get("by", ""), d.get("title", "")
        if url in by_link:                      # already in today's feed: just mark it as copied
            by_link[url].update(copied=True, by=who)
            doc.reference.update({"status": "processed"})
            continue
        snap = db.collection("fulltext").document(jshash(url)).get()     # text the bookmark already captured from the page
        if snap.exists and len((snap.to_dict().get("text") or "").split()) >= P.MIN_WORDS:
            text = P.strip_trailing_junk(P.clean(snap.to_dict()["text"]))
        else:
            text = fetch_text(url, d.get("text", ""))
        words = len(text.split())
        if words < P.MIN_WORDS:
            print(f"COPIED too short or unreadable: {url[:70]}")
            doc.reference.update({"status": "failed"}); failed += 1
            continue
        why = P.blocked_reason(title, text)
        if why:
            print(f"COPIED blocked: {url[:70]} -> {why}")
            doc.reference.update({"status": "blocked"}); failed += 1
            continue
        a = dict(source=d.get("domain", ""), audience="all", title=title, link=url, published="", words=words,
                 minutes=max(1, round(words / 230)), topics=P.tag_topics(title, text, []), text=text,
                 ends=text[-120:], copied=True, by=who)
        articles.append(a); by_link[url] = a; added += 1
        print(f"COPIED added ({who}): {title[:60]}")
        doc.reference.update({"status": "processed"})
        time.sleep(1)
    with open("out/articles.json", "w", encoding="utf-8") as f:
        json.dump(articles, f, ensure_ascii=False, indent=1)

    # 2. private full text for copied and liked articles
    wanted = {a["link"] for a in articles if a.get("copied")}
    for ev in db.collection("events").where("action", "==", "like").stream():
        link = (ev.to_dict() or {}).get("link")
        if link:
            wanted.add(link)
    stored = 0
    for link in wanted:
        ref = db.collection("fulltext").document(jshash(link))
        if ref.get().exists:
            continue
        a = by_link.get(link)
        text = a["text"] if a else fetch_text(link, "")
        if len(text.split()) < P.MIN_WORDS:
            continue
        save_fulltext(db, link, (a or {}).get("title", ""), (a or {}).get("source", ""), text)
        stored += 1
        time.sleep(0.5)
    print(f"Copied articles added: {added}, failed: {failed}. Full texts stored: {stored}.")


if __name__ == "__main__":
    main()
