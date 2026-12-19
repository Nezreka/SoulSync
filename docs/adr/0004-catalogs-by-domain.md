# ADR 0004 — Catalogs split by domain

- Status: accepted
- Date: 2026-11-30

## Context

A single `en.json` for ~14k keys is unreviewable: every PR touches one file, and
merge conflicts are guaranteed while several pages are migrated in parallel.

## Decision

One file per **domain** (namespace): `common`, `nav`, `settings`, `library`,
`player`, `downloads`, `discover`, `automations`, `audiobooks`, `podcasts`,
`video`, `help`. Layout: `webui/src/i18n/locales/<lang>/<namespace>.json`.

## Consequences

- A PR that migrates one page touches one or two files.
- Missing-key checks run per namespace, so a gap is reported where it lives.
- Namespaces are a review surface: adding one is a deliberate act, not a side effect.

## Runtime shape

The split is on disk only. At runtime every domain file is merged into **one key
space**, and a key is its whole dotted path — `settings.page.title`. The first
segment names the file the key lives in, so `t('settings.page.title')` needs no
`ns:` prefix and no second lookup rule. `core/i18n.merged()` builds that tree for
both consumers; i18next sees it as a single `translation` bundle.
