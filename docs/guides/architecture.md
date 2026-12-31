# Architecture

| Layer | What it is |
|---|---|
| **Backend** | Python 3.11, Flask + Flask-SocketIO on Gunicorn, SQLite in WAL mode (separate music, video, player and audiobook databases). Settings live in the database, and secrets are encrypted at rest. |
| **Frontend** | A React 19 + TypeScript app (TanStack Router and Query, Vite) running alongside the original vanilla-JS shell, which is being migrated page by page. The player and chat are React end to end. Live updates arrive over WebSockets. |
| **Player app** | A native Android and Android TV client (Kotlin, Jetpack Compose, Media3 ExoPlayer) in [soulsync-mobile-app](https://github.com/Nezreka/soulsync-mobile-app). |

**Core pieces**

- **Matching engine**: version-aware fuzzy matching, aliases, cross-script names, and manual overrides that always win.
- **Download orchestrator**: a dozen sources, a hybrid chain, quality-profile ranking, album bundles, retries.
- **Import pipeline**: verification, quarantine, MusicBrainz preflight, tagging, art, lyrics, ReplayGain, atomic publish. A clean-up for what finished imports left in the import folder.
- **Enrichment workers**: 14 music and 15 video, each yielding to user activity.
- **Automation engine**: event bus, signal chains, cycle guards.
- **SoulID**: deterministic cross-instance IDs for artists, albums and tracks.
- **SoulSync Connect**: the server's own Ed25519 identity, one-time device codes, sealed pairing answers through a blind relay, an automatic certificate, and play-only device tokens.

---

[All guides](README.md) · [Back to the front page](../../README.md)
