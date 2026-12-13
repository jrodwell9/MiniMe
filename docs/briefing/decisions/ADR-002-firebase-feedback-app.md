# ADR-002: Host Mobile Feedback App on Firebase Hosting + Firebase Auth

- **Status:** Accepted (`2026-12-13`, amends [ADR-001](ADR-001-core-architecture.md))
- **Affected Issues / Modules:** `PER-2`, `PER-8`, `PER-13`, `PER-25`, `PER-47`, `packages/briefing/src/briefing/config.py`

## Context
Earlier plans hosted a FastAPI + HTMX feedback server on the Linux home server accessed over Tailscale or home Wi-Fi. Once we standardized persistence on **Cloud Firestore**, running a separate Python HTTP server on the home box became unnecessary friction—especially when scanning a printout QR code away from home Wi-Fi or without Tailscale active on the phone.

## Decision
Host the mobile feedback web app as a lightweight static app on **Firebase Hosting** (`https://<project>.web.app`) using **Firebase Auth (Google Sign-In)** and reading/writing **Cloud Firestore** directly from the Firebase Web SDK, locked down to your single owner UID/email via `firestore.rules` (authored via the `firestore-rules-author` subagent when `PER-8` is built).

## Alternatives Rejected
- **FastAPI + HTMX over Tailscale / Home Wi-Fi:** Requires keeping a web process alive on the home server, requires Tailscale connected on the phone away from home, and duplicates Firestore read/write endpoints.

## Consequences
- **Simpler ops:** Zero always-on Python web server to monitor or expose.
- **Anywhere access:** Scanning the printout QR code works on mobile data or any Wi-Fi network.
- **Config simplification:** `FeedbackConfig` only needs `base_url` (`BRIEFING_FEEDBACK_BASE_URL`, defaulting to `http://localhost:5000` for Firebase Hosting local emulation).
- **Security requirement:** Before deploying `PER-8`, `firestore.rules` must restrict all collections (`briefings`, `briefing_items`, `feedback_events`, `followup_queue`, `kb_reviews`, etc.) to the authenticated owner account.
