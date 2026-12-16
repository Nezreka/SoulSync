---
name: watchlist
description: Use when changing music artist, video title/person, channel, playlist, podcast, or audiobook watchlists and scheduled scans.
---

# Watchlist

Watchlists are profile-scoped and media-specific. Music artist routes use `core/watchlist/` and `api/artist_watchlist.py`; general routes use `api/watchlist.py`. Video routes are in `api/video/watchlist.py` and video services; podcast/audiobook scans have dedicated services and handlers in `core/automation/handlers/`. Identify the precise kind before editing.

Preserve following versus requesting/acquiring, profile ownership, library presence, notifications, scan cursors/history, deduplication, and permissions. Scans should be incremental and retry-safe. A missing or renamed provider entity must not silently erase user intent or expose one profile's list to another.

Test add/remove, profile isolation, owned filtering, scan resume/deduplication, and retry behavior in `tests/watchlist/`, `tests/video/`, or relevant podcast/audiobook tests. Use provider fakes.
