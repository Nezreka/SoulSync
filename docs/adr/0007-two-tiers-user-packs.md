# ADR 0007 — Two tiers of user-supplied translations

- Status: accepted
- Date: 2026-11-30

## Context

Language packs are files on disk. If any profile could write them, one person's
edit would change the interface for everyone who picks that language — an
unannounced, unmoderated change to a shared resource.

## Decision

Two tiers, resolved in this order (later wins):

1. **Built-in** catalogs shipped in the repo (`webui/src/i18n/locales/<lang>/`).
2. **Instance packs** — admin-uploaded, `config/i18n/<lang>/<namespace>.json`,
   affect every profile that selects that language.
3. **Personal pack** — any profile, `config/i18n/profiles/<profile_id>/<lang>/<namespace>.json`,
   affects only that profile.

## Consequences

- A person can translate for themselves without asking anyone.
- An admin can ship a corrected pack for the whole instance, and it survives
  application updates because it lives under `config/`.
- Resolution stays a deep merge of three sources; the API returns the merged tree,
  so the client never merges.
