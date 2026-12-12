---
name: audiobooks
description: Use when changing audiobook catalog, matching, import, downloads, organization, watchlist/wishlist, playback, progress, or recycle behavior.
---

# Audiobooks

Audiobook services live in top-level `core/audiobook_*.py`; persistence is `core/audiobook_database.py`; routes are `api/audiobooks.py` and `api/audiobook_routes.py`. Player source: `core/player/sources/audiobook.py`; UI: `webui/src/features/audiobook-routes/`. Scanning, acquisition, wishlist, and watchlist have dedicated workers/handlers.

Preserve book/author/series identity, multipart and chapter structure, part order, duration/progress units, profile access, and resume. Follow completeness/matching rules; incomplete multipart books are not complete. Use existing staging, metadata, quality, organizer, and recycle workflows. Avoid coupling audiobook persistence to music tables without an explicit contract.

Test duplicate/matching releases, part completeness, organization, chapter/progress continuity, permissions, and interrupted imports using audiobook tests, isolated audiobook DBs, and fake providers/clients.
