# ADR 0005 — Key naming: namespace.feature.element

- Status: accepted
- Date: 2026-11-30

## Context

Two shapes were on the table: `namespace.feature.element`
(`settings.appearance.language.title`) and `namespace.screen.textKey`. The app
moves shared components between screens constantly (cards, tables, sheets), and a
screen-based key has to be renamed — losing its translation — every time that
happens.

## Decision

`namespace.feature.element`, where the first segment names the catalog file, the
second the feature or component, the third the element's role (`title`, `hint`,
`label`, `button`, `empty`, `option`). Shared primitives live under `common.*`.

## Consequences

- Keys are stable when a component moves; only the catalog file changes.
- A key reads as its own documentation in a diff.
- Roles are a small closed vocabulary — an element without a natural role gets
  `text` rather than an invented one.
