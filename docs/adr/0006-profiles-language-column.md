# ADR 0006 — profiles.language column

- Status: accepted
- Date: 2026-11-30

## Context

Language must follow the person across devices and be available to server-rendered
text. `profiles` already stores per-person preferences as explicit columns
(`home_page`, `allowed_pages`, `discover_adventurousness`); it has no generic
preferences JSON.

## Decision

Add a `language` column to `profiles` (nullable; `NULL` means "not chosen yet").
It is read and written through the existing profile settings API.

## Consequences

- One column, one migration, no new storage concept.
- `NULL` is meaningful: it lets the client apply browser detection on first visit
  and only persist once the person actually picks.
- Server-rendered text (the legacy shell, notifications) can resolve a language
  for the current profile without a browser hint.
