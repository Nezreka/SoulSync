---
name: library-maintenance-tools
description: Use when changing library repair, cleanup, retagging, reorganization, metadata healing, or maintenance jobs.
---

# Library maintenance tools

Maintenance spans `core/repair_jobs/`, `core/repair_worker.py`, `core/maintenance/`, `core/library/`, and `core/library2/`, with routes such as `api/repair.py`, `api/library.py`, and `api/library_v2.py`. First determine whether the change detects a finding, heals catalogue state, or writes files. Read `docs/library-v2-data-flow.md` and `docs/library-v2-job-map.md`.

Use the repair-job framework and preserve dry-run, finding/apply, pause, progress, scope, and lock conventions. Respect user edits and album/artist locks. Catalogue healers should request Re-tag/Reorganize projection jobs rather than write tags or move files directly. File changes go through the projection writers/path resolver. Preserve previews, approval, and recovery for delete/rename/replace actions.

Test findings and apply, dry run, locks, idempotency, scoped jobs, and filesystem errors as relevant. Use temporary directories and isolated DBs; follow neighboring repair-job tests.
