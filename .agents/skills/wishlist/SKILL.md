---
name: wishlist
description: Use when changing music, audiobook, or video wishlist entries, request intake, matching, approval, acquisition, or processing.
---

# Wishlist

Music wishlist logic is in `core/wishlist/` and `api/wishlist*.py`; audiobook processing in `core/audiobook_wishlist_worker.py`; video in `core/video/` and `api/video/wishlist.py`. Automation handlers often initiate processing. Follow the relevant media type end to end; the stores and lifecycles are not interchangeable.

Trace identity/deduplication, owned-library checks, profile permissions, approval, source/quality selection, retry/backoff, and removal guards. Manual API runs must retain ownership and safety checks from scheduled runs. A request is not permission to force-download every candidate. Preserve manual release selection, ignored entries, and retryable failures.

Test owned/duplicate cases, profile scope, approval, retries, and manual versus scheduled processing. Use `tests/wishlist/`, `tests/downloads/`, and matching video/audiobook suites with fake clients and isolated databases.
