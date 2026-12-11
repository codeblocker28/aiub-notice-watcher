# Privacy Policy — AIUB Notices

_Last updated: 12 December 2026_

AIUB Notices is built to need as little of your data as possible. In short:
**no account, no login, and nothing you do in the app is uploaded anywhere.**

## What we do NOT collect

- No account, login, email address, phone number, name, or personal profile
  is required or collected — the app has no sign-in at all.
- No advertising, analytics, or tracking SDKs.
- No location, contacts, camera, microphone, or file-access permissions.
  The app requests only `INTERNET` (to fetch notices) and
  `POST_NOTIFICATIONS` on Android 13+ (to show push alerts you opt into).

## Data handling, exactly

| Data | Where it lives | Uploaded? |
|---|---|---|
| Public notices (title, summary, AIUB links) | Read from Cloud Firestore (read-only rules) and cached **on-device** in Android Room (SQLite) for offline use | No — the app only *reads* public notices; it never writes to Firestore |
| Your bookmarks (up to 5 saved notices) | **On-device only**, in the app's local Room database | **Never uploaded** — bookmarks exist only on your phone |
| Push subscription | The app subscribes **anonymously** to the FCM topic `all_notices` using a Firebase Installation ID (an installation-scoped identifier with no name, email, or account attached; it resets if you reinstall or clear app data) | Only the anonymous topic subscription handled by Google Firebase |
| External links | Taps open only allowlisted `https://www.aiub.edu/...` URLs in Chrome Custom Tabs (your browser handles that browsing under its own policy) | No — link handling is local allowlist validation |

Notes:

- Because bookmarks and the notice cache are stored locally, uninstalling
  the app or clearing its storage permanently deletes them. Clearing app
  data also resets the Firebase Installation ID.
- Android backup and device-to-device transfer of app data are disabled
  (`data_extraction_rules.xml` excludes everything; `allowBackup` /
  `fullBackupContent` are off), so local data is not copied to cloud backups
  or a new device.
- Network traffic is limited to Google Firebase endpoints (Firestore reads,
  FCM subscription) over HTTPS; cleartext traffic is denied. Google's
  handling of that traffic is governed by the
  [Google Privacy Policy](https://policies.google.com/privacy).

## The watcher (server side)

The companion poller in this repository runs on GitHub Actions, fetches only
the public AIUB notice board, and writes public notices to Firestore with a
service account. It collects no user data at all.

## Your choices & contact

- Decline the notification permission and the app still works — you simply
  won't get push alerts.
- Delete the app at any time to remove all locally stored data.
- For privacy questions or takedown requests, contact
  **codeblocker28@gmail.com** or <https://github.com/codeblocker28>.
