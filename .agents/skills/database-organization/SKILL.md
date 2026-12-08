---
name: database-organization
description: Use when changing SoulSync database ownership, SQLite schemas, migrations, connections, transactions, indexes, or persistence boundaries.
---

# Database organization

Database modules live in `database/`; primary stores include music (`music_database.py`), video (`video_database.py` and `video_schema.sql`), player (`player_database.py`), and audiobook (`core/audiobook_database.py`). Library v2 schema and behavior live in `core/library2/`; read `docs/library-v2-data-flow.md` and `docs/library-v2-job-map.md` before changing it. Identify the owning database before writing SQL.

Keep schema and migrations with the owning store. Follow established connection, transaction, WAL, and initialization patterns. Use parameterized SQL; preserve constraints and indexes. These are separate SQLite files, so do not assume cross-file transactions. Reuse database accessors instead of duplicating query logic.

For Library v2, providers/importers ingest evidence, healers correct catalogue state, and projection writers update tags/paths. Keep those roles separate. Test migrations against existing rows, rollback, idempotency, and preservation using isolated databases, never a live user database.
