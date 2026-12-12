# ADR 0001 — i18next with semantic keys, English as fallback

- Status: accepted
- Date: 2026-11-30

## Context

SoulSync has no localization layer: ~14k unique UI strings live inline in React
components and in the legacy `index.html` shell. A community discussion asked for
translation support; a contributor recommended semantic keys over English-as-key,
plus incremental PRs and English as the fallback language.

## Decision

Use **i18next** (with `react-i18next`) and **semantic, namespaced keys**
(`settings.appearance.language.title`), not English sentences as keys.
English is the source locale and the runtime fallback: a missing key renders the
English string, never a raw key.

## Consequences

- Keys survive copy edits; renaming an English sentence does not orphan a translation.
- TypeScript can type the resource tree, so a missing key is a compile error.
- A full key-naming pass is required up front — the main cost of this choice.
- Plurals and interpolation come from i18next's own formatter; no second library.
