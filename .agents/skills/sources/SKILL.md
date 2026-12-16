---
name: sources
description: Use when changing music/video download sources, metadata/catalog providers, playlist sources, ordering, credentials, cooldowns, or fallback.
---

# Sources

“Source” can mean a catalog/metadata provider, playlist/discovery adapter, or download client. Download plugins are in `core/download_plugins/` and `core/download_engine/`; provider clients/workers in `core/`; playlist adapters in `core/playlists/sources/`; video selection in `core/video/sources.py` and related modules. Find which contract is involved before editing.

Use the existing registry/interface. Normalize provider-specific shapes at the boundary. Preserve timeouts, rate limits/cooldowns, credential handling, order, quality eligibility, pinning, and provenance. Make failures explicit so fallback works; do not treat an unavailable source as a definitive empty result if that suppresses retries or loses data.

Test normalization, partial/empty/error responses, timeout, retry/cooldown, and fallback with recorded fixtures and mock transports. Avoid live accounts in default tests. Update source/settings docs when support or configuration changes.
