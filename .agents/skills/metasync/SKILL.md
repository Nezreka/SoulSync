---
name: metasync
description: Use when changing SoulSync's MetaSync node integration, pairing, privacy controls, taste signals, chart retrieval, or Charts presentation.
---

# MetaSync

SoulSync integration is in `api/metasync*.py`, supporting core modules, and `core/automation/handlers/metasync_charts.py`; UI is `webui/src/features/metasync/`. Read the README's “MetaSync & SoulSync Charts” section, Help content, and MetaSync's data map before changing protocol or privacy claims.

Sharing must remain opt-in across installation, pairing, pool membership, and Dry run. Minimize outgoing data to documented anonymous signals; never send titles, paths, library inventories, account identifiers, or raw listening history. Preserve key rotation/revocation, dry-run previews, per-signal controls, and clear data-flow status. Browsing/matching charts must not download or change a server library without explicit sync/download.

Test disabled/unpaired/dry-run states, payload minimization, pairing/revocation, remote errors, chart matching, and no-side-effect browsing with fake responses. Update privacy docs when payload or consent behavior changes.
