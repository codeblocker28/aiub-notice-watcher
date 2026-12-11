#!/usr/bin/env python3
"""AIUB notices watcher.

Fetches https://www.aiub.edu/category/notices, derives a stable SHA-256 ID
from each normalized Details URL, checks the Firestore ``notices``
collection, and for every unseen notice:

  1. fetches its Details page and extracts the full title, a summary and
     the PDF attachment URLs (links under ``/Files/Uploads/``),
  2. saves the notice to Firestore (document ID = the SHA-256 ID), and
  3. sends an FCM push notification to the ``all_notices`` topic.

Live-verified CSS selectors (checked against the real site):

  List page (``/category/notices?pageNo=N&pageSize=20``)
    card          div.notification            (20 per page)
    date          div.date-custom             -> "10 Dec 2026"
    title         h2.title                    -> truncated on the list page
    snippet       p.desc
    details link  a.info-link[href]           (same href as the outer <a>)

  Details page
    full title    h1#dynamicHeading           (inside div.qa >
                                                div.question-column.notice-sticky-header)
    content scope div.col-md-8.col-lg-7.mt-2  (centre column only; this
                    excludes the left date-box and the right-hand
                    "Active Notice" sidebar in div.col-lg-3, whose links
                    are other notices, not attachments of this one)
    attachments   a[href] inside the centre column whose href contains
                    "/files/uploads/" (case-insensitive; live hrefs use
                    "/Files/Uploads/")

Credentials (never commit these):
  FIREBASE_SERVICE_ACCOUNT_JSON   raw service-account JSON, or a path to it
  GOOGLE_APPLICATION_CREDENTIALS  path to a service-account JSON file
  (otherwise Application Default Credentials are used)

Usage:
  python scraper.py                    # live run (Firestore + FCM)
  python scraper.py --dry-run --limit 5  # parser test only, no Firebase needed
  python scraper.py --no-notify        # seed Firestore without pushing
  python scraper.py --pages 2          # also scan list page 2 (default: 1)

Tip: on the very first run against an empty Firestore collection every
notice on page 1 is "unseen", which would send one push per notice.
Seed the collection once with ``--no-notify`` first.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.aiub.edu"
LIST_URL = f"{BASE_URL}/category/notices"
COLLECTION = "notices"
TOPIC = "all_notices"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

# --- CSS selectors (see module docstring) ---
CARD_SELECTOR = "div.notification"
DATE_SELECTOR = "div.date-custom"
TITLE_SELECTOR = "h2.title"  # truncated, list page only
DESC_SELECTOR = "p.desc"
DETAILS_LINK_SELECTOR = "a.info-link[href]"
FULL_TITLE_SELECTOR = "h1#dynamicHeading"
CENTRE_COLUMN_SELECTORS = ("div.col-md-8.col-lg-7", "div.col-lg-7", "main")
UPLOADS_PATH_FRAGMENT = "/files/uploads/"
# Only ever store/notify links on the real AIUB host (http is upgraded to https).
ALLOWED_HOSTS = {"www.aiub.edu"}
MAX_SUMMARY_CHARS = 10_000  # stay far below the Firestore 1 MiB document limit


@dataclass(frozen=True)
class NoticeRef:
    """One row from the list page, before the Details page is fetched."""

    notice_id: str
    details_url: str
    date_raw: str
    published_date: str  # ISO date "2026-12-10", "" if unparsable
    truncated_title: str
    list_summary: str


def normalize_details_url(url: str) -> str:
    """Absolute URL with fragment and trailing slash removed.

    Scheme/host are lower-cased; the path keeps its case (the site's slugs
    are lowercase anyway). This string is the input to the SHA-256 ID, so
    it must be perfectly stable for a given notice.
    """
    absolute = urljoin(BASE_URL, url).split("#", 1)[0]
    parsed = urlparse(absolute)
    path = parsed.path.rstrip("/") or "/"
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}"


def notice_id_for(details_url: str) -> str:
    return hashlib.sha256(normalize_details_url(details_url).encode("utf-8")).hexdigest()


def sanitize_text(text: str) -> str:
    """Make scraped text safe to store and display.

    NFC-normalizes, drops control/bidi/format characters (category Cc/Cf,
    e.g. the U+200E marks littered through AIUB copy) and collapses all
    whitespace runs (including NBSP) to single spaces.
    """
    normalized = unicodedata.normalize("NFC", text or "")
    cleaned = "".join(
        ch for ch in normalized if unicodedata.category(ch) not in ("Cc", "Cf")
    )
    return " ".join(cleaned.split())


def collapse(text: str) -> str:
    return sanitize_text(text)


def aiub_https_url(url: str, base: str = BASE_URL) -> str | None:
    """Resolve [url] against [base]; return it only if it is an AIUB URL.

    http://www.aiub.edu is upgraded to https; every other scheme/host
    (javascript:, file:, intent:, look-alike domains, URLs with userinfo)
    returns None and must be dropped by callers.
    """
    parsed = urlparse(urljoin(base, url))
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    if parsed.hostname is None or parsed.hostname.lower() not in ALLOWED_HOSTS:
        return None
    if parsed.username or parsed.password:
        return None
    return urlunparse(("https", parsed.netloc, parsed.path, parsed.params, parsed.query, ""))


def parse_list_date(date_raw: str) -> str:
    """'10 Dec 2026' -> '2026-12-10' ('' when it does not parse)."""
    try:
        return datetime.strptime(date_raw, "%d %b %Y").strftime("%Y-%m-%d")
    except ValueError:
        return ""


def fetch(session: requests.Session, url: str, *, retries: int = 3) -> str:
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            response = session.get(url, timeout=30, verify=True)  # always verify TLS
            response.raise_for_status()
            return response.text
        except requests.RequestException as exc:  # retry transient failures
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(2**attempt)
    raise RuntimeError(f"GET failed after {retries} attempts: {url}") from last_exc


def parse_list_page(html: str, page_url: str) -> list[NoticeRef]:
    soup = BeautifulSoup(html, "lxml")
    refs: list[NoticeRef] = []
    seen: set[str] = set()
    for card in soup.select(CARD_SELECTOR):
        link = card.select_one(DETAILS_LINK_SELECTOR)
        if link is None:  # fall back to the outer <a> wrapping the card
            outer = card.find_parent("a", href=True)
            link = outer
        if link is None or not link.get("href"):
            continue
        resolved = aiub_https_url(link["href"], page_url)
        if resolved is None:  # off-allowlist link: never store or notify it
            continue
        details_url = normalize_details_url(resolved)
        nid = notice_id_for(details_url)
        if nid in seen:
            continue
        seen.add(nid)
        date_el = card.select_one(DATE_SELECTOR)
        title_el = card.select_one(TITLE_SELECTOR)
        desc_el = card.select_one(DESC_SELECTOR)
        date_raw = collapse(date_el.get_text(" ", strip=True)) if date_el else ""
        refs.append(
            NoticeRef(
                notice_id=nid,
                details_url=details_url,
                date_raw=date_raw,
                published_date=parse_list_date(date_raw),
                truncated_title=collapse(title_el.get_text(" ", strip=True)) if title_el else "",
                list_summary=collapse(desc_el.get_text(" ", strip=True)) if desc_el else "",
            )
        )
    return refs


def parse_detail_page(html: str, ref: NoticeRef) -> dict:
    """Extract full title, summary and attachment URLs from a Details page."""
    soup = BeautifulSoup(html, "lxml")

    title_el = soup.select_one(FULL_TITLE_SELECTOR) or soup.select_one("h1")
    if title_el is not None and title_el.get_text(" ", strip=True):
        full_title = collapse(title_el.get_text(" ", strip=True))
    elif soup.title is not None:  # e.g. "Notice title | AIUB"
        full_title = collapse(soup.title.get_text(" ", strip=True)).removesuffix("| AIUB").strip()
    else:
        full_title = ref.truncated_title

    centre = None
    for selector in CENTRE_COLUMN_SELECTORS:
        centre = soup.select_one(selector)
        if centre is not None:
            break
    scope = centre if centre is not None else soup

    # Summary: real body paragraphs in the centre column, i.e. paragraphs
    # that are not just a big PDF button. Many notices are PDF-only (title
    # + buttons, no body text) -- for those, fall back to the list snippet.
    paragraphs: list[str] = []
    for p in scope.select("p"):
        if p.select_one("a.btn, a.btn-primary"):
            continue
        text = collapse(p.get_text(" ", strip=True))
        if text and text != full_title and text not in paragraphs:
            paragraphs.append(text)
    summary = "\n\n".join(paragraphs) or ref.list_summary
    if len(summary) > MAX_SUMMARY_CHARS:
        summary = summary[:MAX_SUMMARY_CHARS].rstrip() + "…"

    # Attachments: every /Files/Uploads/ link in the centre column,
    # order-preserving dedupe. pdf_urls is the .pdf subset.
    attachments: list[str] = []
    for a in scope.select("a[href]"):
        href = a["href"]
        if UPLOADS_PATH_FRAGMENT in href.lower():
            absolute = aiub_https_url(href, ref.details_url)
            if absolute is not None and absolute not in attachments:
                attachments.append(absolute)
    pdf_urls = [u for u in attachments if urlparse(u).path.lower().endswith(".pdf")]

    if ref.published_date:
        published_at = datetime.strptime(ref.published_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        published_at = datetime.now(timezone.utc)

    return {
        "id": ref.notice_id,
        "title": full_title,
        "summary": summary,
        "detailsUrl": ref.details_url,
        "pdfUrls": pdf_urls,
        "attachmentUrls": attachments,
        "dateRaw": ref.date_raw,
        "publishedDate": ref.published_date,
        "publishedAt": published_at,
        "truncatedTitle": ref.truncated_title,
        "source": LIST_URL,
    }


def collect_refs(session: requests.Session, pages: int, limit: int | None) -> list[NoticeRef]:
    refs: list[NoticeRef] = []
    seen: set[str] = set()
    for page_no in range(1, pages + 1):
        if page_no == 1:
            page_url = LIST_URL
        else:
            page_url = f"{LIST_URL}?pageNo={page_no}&pageSize=20"
        page_refs = parse_list_page(fetch(session, page_url), page_url)
        print(f"list page {page_no}: {len(page_refs)} notices ({page_url})")
        for ref in page_refs:
            if ref.notice_id not in seen:
                seen.add(ref.notice_id)
                refs.append(ref)
        if limit is not None and len(refs) >= limit:
            refs = refs[:limit]
            break
    return refs


def init_firebase():
    """Import firebase-admin lazily so --dry-run works without it."""
    import firebase_admin
    from firebase_admin import credentials, firestore, messaging

    if not firebase_admin._apps:
        raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
        cred = None
        if raw.startswith("{"):
            cred = credentials.Certificate(json.loads(raw))
        elif raw and os.path.isfile(raw):
            cred = credentials.Certificate(raw)
        elif os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
            cred = credentials.Certificate(os.environ["GOOGLE_APPLICATION_CREDENTIALS"])
        # else: Application Default Credentials (gcloud / workload identity)
        firebase_admin.initialize_app(cred)
    return firestore.client(), messaging, firestore


def send_topic_push(messaging, notice: dict, topic: str) -> str:
    message = messaging.Message(
        notification=messaging.Notification(
            title=notice["title"][:100],
            body=(notice.get("summary") or notice["title"])[:200],
        ),
        # Heads-up banner reliability: high-priority delivery + the
        # IMPORTANCE_HIGH channel "notices_high_v2" (see android-app).
        # channel_id here is what the system uses when the app is
        # backgrounded/killed and the tray renders the payload itself.
        android=messaging.AndroidConfig(
            priority="high",
            notification=messaging.AndroidNotification(
                channel_id="notices_high_v2",
                default_sound=True,
                default_vibrate_timings=True,
                # NOTE: firebase-admin (Python) 6.x has no
                # messaging.NotificationPriority enum / notification_priority
                # kwarg; the equivalent is AndroidNotification(priority="high")
                # ("default|min|low|high|max|normal"), verified against 6.9.
                priority="high",
            ),
        ),
        data={
            "noticeId": notice["id"],
            "detailsUrl": notice["detailsUrl"],
            "title": notice["title"][:100],
        },
        topic=topic,
    )
    return messaging.send(message)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="fetch + parse only; print what would be saved/sent (no Firebase)")
    parser.add_argument("--pages", type=int, default=int(os.environ.get("AIUB_MAX_PAGES", "1")),
                        help="list pages to scan (default: 1; env AIUB_MAX_PAGES)")
    parser.add_argument("--limit", type=int, default=None, help="stop after N notices (testing)")
    parser.add_argument("--no-notify", action="store_true",
                        help="save to Firestore without sending FCM pushes (first-run seeding)")
    parser.add_argument("--topic", default=TOPIC, help=f"FCM topic (default: {TOPIC})")
    parser.add_argument("--delay-seconds", type=float, default=0.5,
                        help="pause between Details-page fetches (default: 0.5)")
    args = parser.parse_args(argv)

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"})

    refs = collect_refs(session, pages=max(1, args.pages), limit=args.limit)
    print(f"{len(refs)} unique notices on the scanned page(s)")
    if not refs:
        # A healthy page always has notices: 0 means the DOM changed (or the
        # site is down). Fail loudly so the GitHub Actions run goes red.
        print("ERROR: 0 notices parsed from the list page - AIUB DOM likely changed; "
              "re-verify the selectors in this file.", file=sys.stderr)
        return 1

    if args.dry_run:
        for ref in refs:
            notice = parse_detail_page(fetch(session, ref.details_url), ref)
            print(json.dumps({**notice, "publishedAt": notice["publishedAt"].isoformat()},
                             ensure_ascii=False, indent=2))
            if args.delay_seconds:
                time.sleep(args.delay_seconds)
        print("[dry-run] nothing written to Firestore, no pushes sent")
        return 0

    db, messaging, firestore_module = init_firebase()
    collection = db.collection(COLLECTION)
    saved = skipped = pushed = 0
    for ref in refs:
        if collection.document(ref.notice_id).get().exists:
            skipped += 1
            continue
        try:
            notice = parse_detail_page(fetch(session, ref.details_url), ref)
        except Exception as exc:  # one bad page must not kill the run; it stays unseen
            print(f"ERROR fetching details for {ref.details_url}: {exc}", file=sys.stderr)
            continue
        doc = dict(notice)
        doc["firstSeenAt"] = firestore_module.SERVER_TIMESTAMP
        collection.document(ref.notice_id).set(doc)
        saved += 1
        print(f"saved {ref.notice_id[:12]}… {notice['title'][:80]}")
        if not args.no_notify:
            try:
                message_id = send_topic_push(messaging, notice, args.topic)
                pushed += 1
                print(f"  pushed -> topic {args.topic}: {message_id}")
            except Exception as exc:  # doc is saved; a missed push is logged, not retried
                print(f"  ERROR sending FCM push for {ref.notice_id}: {exc}", file=sys.stderr)
        if args.delay_seconds:
            time.sleep(args.delay_seconds)

    print(f"done: {saved} saved, {skipped} already known, {pushed} pushes sent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
