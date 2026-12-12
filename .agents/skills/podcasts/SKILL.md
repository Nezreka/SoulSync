---
name: podcasts
description: Use when changing podcast feeds, subscriptions, episode discovery, downloads, playback, retention, or automation.
---

# Podcasts

Core services include `core/podcast_client.py`, `podcast_download_client.py`, `podcast_post_processor.py`, `podcast_ingest_guard.py`, and `podcast_automation.py`; routes are in `api/podcasts.py`. Watchlist scanning uses `core/automation/handlers/scan_watchlist_podcasts.py`. Find player/UI integrations in `core/player/` and `webui/src/`; inspect database ownership before changing persistence.

Preserve feed identity and episode GUID semantics, refresh deduplication, per-profile subscriptions/visibility, download permissions, retention, and resume progress. Treat RSS content and enclosure URLs as untrusted; validate schemes and paths. Use existing staging/post-processing for naming, metadata, and recovery. Retries must not create duplicate episodes or files.

Test malformed feeds from fixtures, duplicate/updated GUIDs, subscription isolation, download/post-process failures, retention, and playback state with fake HTTP/download clients.
