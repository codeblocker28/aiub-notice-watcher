# AIUB Notices watcher

Polls <https://www.aiub.edu/category/notices>, stores new notices in
Firestore (`notices`), and pushes to the FCM topic `all_notices` every
15 minutes via GitHub Actions.

## How it works

`scraper.py`:

1. Fetches the list page (`?pageNo=N&pageSize=20`) and reads each
   `div.notification` card (`div.date-custom`, `h2.title`, `p.desc`,
   `a.info-link[href]` — the Details URL).
2. Normalizes the Details URL (absolute, no fragment/trailing slash) and
   uses its SHA-256 hex digest as the Firestore document ID.
3. Skips IDs already present in `notices`. For each unseen notice it
   fetches the Details page and extracts, from the centre column
   (`div.col-md-8.col-lg-7.mt-2`): the full title (`h1#dynamicHeading`),
   a summary (body paragraphs, falling back to the list snippet for
   PDF-only notices), and PDF URLs (links under `/Files/Uploads/`).
4. Saves the document and sends an FCM message to topic `all_notices`:

   ```json
   {
     "title": "…", "summary": "…",
     "detailsUrl": "https://www.aiub.edu/…",
     "pdfUrls": ["https://www.aiub.edu/Files/Uploads/….pdf"],
     "attachmentUrls": ["…"],
     "dateRaw": "10 Dec 2026", "publishedDate": "2026-12-10",
     "publishedAt": <Timestamp>, "truncatedTitle": "…",
     "source": "https://www.aiub.edu/category/notices",
     "firstSeenAt": <server timestamp>
   }
   ```

## Setup

1. Create a Firebase project; enable **Cloud Firestore** and **Cloud
   Messaging**. Create a service account with Firestore write + FCM send
   permission (roles `Cloud Datastore User` / `Firebase Cloud Messaging
   Admin`) and download its JSON key.
2. Locally:

   ```bash
   python -m pip install -r requirements.txt
   export FIREBASE_SERVICE_ACCOUNT_JSON=/path/to/service-account.json  # or the raw JSON
   python scraper.py --dry-run --limit 5   # parser check, no Firebase needed
   python scraper.py --no-notify           # first run: seed without 20 pushes
   python scraper.py                       # normal run
   ```

3. In GitHub Actions add the repository secret
   `FIREBASE_SERVICE_ACCOUNT_JSON` (paste the whole JSON key). The
   workflow in `.github/workflows/watch.yml` assumes this folder is a
   repo root; see the comment at the top of that file for the monorepo
   variant. It runs every 15 minutes and can be triggered manually.
   Note: GitHub delays/skips scheduled runs on inactive forks and may
   deprioritize exact timing — expect "about every 15 minutes".

Options: `--pages N`, `--limit N`, `--no-notify`, `--topic NAME`,
`--dry-run`. `AIUB_MAX_PAGES` env var sets the default page count (1).

> Unofficial tool: this folder is not affiliated with AIUB. Notices are
> read from the public website linked above.
