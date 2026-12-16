---
name: library-metadata
description: Use when changing metadata ingestion, provider resolution, enrichment, canonical identity, tags, artwork, credits, or library metadata editing.
---

# Library metadata

Music metadata logic is in `core/metadata/`; provider workers/clients are also in `core/`. Library v2 canonical catalogue is in `core/library2/`; read `docs/library-v2-data-flow.md` and `docs/metadata-types-migration.md`. File tags and repair jobs are separate projections. Video metadata/enrichment is under `core/video/`. Identify the domain/entity/field owner before changing behavior.

For Library v2, catalogue data is canonical. Providers, tags, and server observations are evidence ingested into the catalogue; healers make identity/metadata decisions; projection writers update files. Do not add caller-specific provider fallback chains or let a tag writer infer identity. Preserve manual values, locks, provenance, aliases, provider IDs, units, and nullable semantics. Normalize provider wire formats at the adapter boundary.

Test realistic partial provider payloads, identity conflicts/script variants, overrides/locks, cache behavior, and file projections with deterministic fixtures, never live providers.
