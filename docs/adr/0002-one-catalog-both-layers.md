# ADR 0002 — One catalog for both the React app and the legacy shell

- Status: accepted
- Date: 2026-11-30

## Context

The UI is two layers. The React app (`webui/src`, TanStack Router) renders the
current pages; the legacy shell (`webui/index.html`, 4437 lines, plus 33 files in
`webui/static/*.js`) still renders the sidebar, the header and older screens, and
React mounts inside it. Translating only React would leave the sidebar and the
shell pages in English.

## Decision

Both layers read **the same catalogs**. The React app uses `react-i18next`; the
legacy shell gets a thin `t()` over the same resource files, bootstrapped once at
page load. No second catalog format, no duplicated translations.

## Consequences

- One place to add, review and ship a translation.
- The shell's `innerHTML`-heavy code must go through `t()` call sites rather than
  a DOM-replacing overlay, so React reconciliation and data text stay untouched.
- The shell needs its own bootstrap (resources inlined or fetched before first paint)
  to avoid a flash of English.
