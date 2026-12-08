---
name: discovery
description: Use when changing music or video discovery, recommendations, shelves, matching, taste inputs, explainability, or discovery-to-playlist flows.
---

# Discovery

Music discovery is primarily in `core/discovery/` and `api/discover*.py`; mixes/recipes also use `core/personalized/`. Video discovery uses `core/video/discovery_*.py` and `api/video/discover.py`. Read the README Discover section and topic-specific docs under `docs/`. Tests are in `tests/discovery/` and `tests/video/`.

Trace taste/profile inputs, blocks, history, library ownership, provider candidates, matching, scoring, filtering, explanation, and presentation. Preserve profile isolation and blocked-content rules across entry points. Filter owned items where the surface promises new/missing content. Suggestions must not become downloads or mutate server playlists without an explicit sync/request step. Treat ranking changes as behavior changes and preserve useful provenance/explanations.

Test cold start and established profiles, blocked/owned items, partial provider data, canonical duplicates, ordering, and API/UI shape. Use deterministic fixtures and provider fakes.
