---
name: downloads-management
description: Use when changing queues, source selection, candidate ranking, acquisition lifecycle, post-processing, import, cancellation, or download status UI.
---

# Downloads management

Music acquisition is in `core/download_orchestrator.py`, `core/download_engine/`, and `core/downloads/` (candidates, lifecycle, staging, policy, history, import). Routes: `api/downloads.py`; UI: `webui/src/features/downloads/`. Video uses `core/video/download_pipeline.py`; audiobooks/podcasts have separate flows. Read `docs/download-engine-refactor-plan.md` for engine contract changes.

Trace request → source/quality policy → candidate → client handoff → monitor → staging → verification/quarantine → import/publish → history. Preserve pinned choices, album bundles, ownership/quality checks, pacing, free-space guards, fallback/retry, and atomic publish. Cancellation and cleanup must reconcile the external client without deleting library-owned or actively seeding files. Keep requested-versus-got and failure reasons visible.

Test fallback, ownership, cancellation, failed import, cleanup scope, and atomicity under `tests/downloads/` or `tests/video/`. Use temporary filesystems and stubbed clients, never real download clients.
