# AIUB Notices

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Latest Release](https://img.shields.io/github/v/release/codeblocker28/aiub-notice-watcher)](https://github.com/codeblocker28/aiub-notice-watcher/releases)
[![Scraper Workflow Status](https://img.shields.io/github/actions/workflow/status/codeblocker28/aiub-notice-watcher/watch.yml?branch=main)](https://github.com/codeblocker28/aiub-notice-watcher/actions/workflows/watch.yml)

Unofficial, student-built alerts for AIUB's public notice board — a decoupled
**GitHub Actions scraper → Firestore + FCM backend → offline-first Android
app**. New notices land on your phone in ~15 minutes, and everything works
offline once synced.

> 📱 **Download the Android app:**
> **[AIUB-Notices-v1.1.0-release.apk](https://github.com/codeblocker28/aiub-notice-watcher/releases/latest/download/AIUB-Notices-v1.1.0-release.apk)**
> (Android 8.0 / API 26 or later) — or browse the
> [Releases page](https://github.com/codeblocker28/aiub-notice-watcher/releases).
> Verify the download with `AIUB-Notices-v1.1.0-release.apk.sha256`.

## How to Install (Android)

1. **Download the APK** from the link above (on your phone).
2. Tap **Allow from this source** when Android asks about installing from
   the browser/files app (one-time permission for sideloaded apps).
3. Tap **Install**, then open **AIUB Notices** from your app drawer.

> 💡 **Xiaomi / Realme / Vivo users:** if pushes seem delayed, set this
> app's Battery Saver to **No restrictions** in phone Settings
> (Settings → Apps → AIUB Notices → Battery → No restrictions) so
> Android doesn't defer the ~15-minute alerts.

## Key features

- **~15-minute push alerts** — high-priority, heads-up FCM notifications the moment a new notice is indexed
- **Offline-first** — Room (SQLite) cache; the feed renders instantly with no network
- **Up to 5 local bookmarks** (`Saved` filter) — stored only on your device, never uploaded
- **Instant search & category pills** — `Exams`, `Admission`, `Scholarship`, `Convocation`, `PDFs`
- **PDFs & pages in Chrome Custom Tabs** — no in-app WebView attack surface
- **Strict URL allowlisting** — only `https://www.aiub.edu/...` links are ever opened (plain-`http` AIUB links are upgraded to https; anything else is dropped)

No account, no login, no ads or analytics. See [PRIVACY.md](PRIVACY.md).

## Architecture & security

```mermaid
flowchart LR
    A["AIUB Portal<br/>aiub.edu/category/notices"] --> B["GitHub Actions scraper<br/>cron ~15 min (watch.yml)"]
    B --> C[("Cloud Firestore<br/>notices collection")]
    B --> D[("FCM topic<br/>all_notices")]
    C --> E["Android app<br/>Room cache → Compose UI"]
    D --> E
    E -->|"allowlisted https links only"| A
```

How it fits together:

1. The scraper (`scraper.py`) polls the public notice board every ~15
   minutes, derives a stable SHA-256 document ID from each normalized
   Details URL, and skips notices already stored.
2. For new notices it extracts the full title, a summary, and PDF
   attachments (centre column only), writes them to Firestore, then sends a
   high-priority push to the `all_notices` topic.
3. The Android app reads Firestore **read-only**, atomically replaces its
   Room cache, and renders from Room — offline cold starts are instant and a
   failed refresh never blanks the feed.

Security posture:

- **Read-only Firestore rules** — public read on `notices`, `allow write: if
  false` for all clients, deny-all catch-all (`firestore.rules`). The only
  writer is the watcher's service account (Admin SDK), whose key lives only
  in the GitHub Actions secret `FIREBASE_SERVICE_ACCOUNT_JSON` — never in
  this repo.
- **Ingestion sanitization at both boundaries** — scraped URLs must pass the
  `www.aiub.edu` https allowlist (http upgraded; redirects re-validated;
  bodies capped at 5 MiB); text has control/format (incl. bidi) characters
  stripped and fields capped; the app re-sanitizes everything again before
  caching it in Room.
- **Client hardening** — backup/device-transfer of app data disabled
  (`data_extraction_rules.xml`), cleartext traffic denied, links opened
  only via Chrome Custom Tabs through a single allowlist choke point.
- **API-key restrictions (manual, one-time)** — restrict the Android key in
  Google Cloud Console to package `com.aiub.notices` with your debug +
  release SHA-1 fingerprints and only the Firebase APIs the app uses.

## Self-hosting

### 1. Firebase

Create a Firebase project and enable **Cloud Firestore** and **Cloud
Messaging**. Create a service account with Firestore write + FCM send
(roles `Cloud Datastore User` / `Firebase Cloud Messaging Admin`) and
download its JSON key. Deploy the rules from this folder:

```bash
firebase deploy --only firestore:rules
```

### 2. Scraper (GitHub Actions)

Add the service-account JSON as the repository secret
`FIREBASE_SERVICE_ACCOUNT_JSON` (Settings → Secrets and variables →
Actions). The workflow in `.github/workflows/watch.yml` then runs every
~15 minutes (GitHub may delay scheduled runs — expect "about every
15 minutes") and can be triggered manually via *Run workflow*.

Locally (optional, e.g. to seed an empty collection first):

```bash
python3 -m pip install -r requirements.txt   # Windows: python3 -m pip, not bare pip
export FIREBASE_SERVICE_ACCOUNT_JSON=/path/to/service-account.json  # or raw JSON; see .env.example
python3 scraper.py --dry-run --limit 5   # parser check, no Firebase needed
python3 scraper.py --no-notify           # first run: seed without ~20 pushes
python3 scraper.py                       # normal run
```

Options: `--pages N` (default 1, env `AIUB_MAX_PAGES`), `--limit N`,
`--no-notify`, `--topic NAME`, `--dry-run`. A run that parses 0 notices
exits non-zero on purpose — that is the "AIUB markup changed" alarm.

### 3. Android app

The app lives in the sibling `android-app/` project (Kotlin/Compose,
compile/target SDK 35, minSdk 26). To build your own signed release:

1. Download your project's `google-services.json` into `android-app/app/`
   (git-ignored by design; `google-services.json.example` there is a dummy
   shape only) — the Firebase plugin activates automatically when the file
   is present.
2. Keep your release keystore and `keystore.properties` **outside** the
   project tree (template: `keystore.properties.example`).
3. Build with JDK 17 and Android SDK 35:

   ```bash
   ./gradlew assembleRelease
   ```

Firestore document shape written by the watcher: `title`, `summary`,
`detailsUrl`, `pdfUrls[]`, `attachmentUrls[]`, `dateRaw`, `publishedDate`,
`publishedAt` (Timestamp, sort key), `truncatedTitle`, `source`,
`firstSeenAt`. Document ID = SHA-256 of the normalized Details URL.

## Legal & privacy

This is an **unofficial** project, not affiliated with, endorsed by, or
connected to American International University-Bangladesh (AIUB). Notices
are mirrored from AIUB's public board for convenience — always verify
critical deadlines directly on the official portal,
<https://www.aiub.edu>.

- License: [LICENSE](LICENSE) (MIT)
- Disclaimer & terms: [LEGAL.md](LEGAL.md)
- Privacy policy: [PRIVACY.md](PRIVACY.md)
- Feedback / privacy / takedown: codeblocker28@gmail.com ·
  <https://github.com/codeblocker28>

---

*Notices belong to AIUB and their respective authors; this tool links back
to the official portal for every entry.*
