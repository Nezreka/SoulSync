# ADR 0008 — The legacy shell is translated server-side

- Status: accepted
- Date: 2026-11-30

## Context

`webui/index.html` is a Jinja template (4437 lines) rendered by Flask, and React
mounts inside it. Fetching a catalog in the browser before first paint would show
a flash of English in the sidebar and header; an overlay pass would fight React
reconciliation.

## Decision

The shell is rendered **server-side**: Python reads the same catalog files
(`webui/src/i18n/locales/<lang>/`) and exposes a `t()` to the Jinja template.
Legacy JS files receive the resolved strings as one JSON blob in
`window.__I18N__`, so they call `t('nav.library.title')` with no fetch and no
flash.

The blob is a plain blocking script in the head, `/static/i18n/<lang>-<hash>.js`.
It used to be inline, which sent it again with every page (260 KB packed). The
hash is of its content, so a browser keeps it for good. A hash from before a pack
changed is answered with the current words and `no-store`.

## Consequences

- One catalog, two consumers (Vite bundle and Flask), no duplicated strings.
- The shell's language is the profile's language, resolved before the response is
  sent — correct on first paint, including for the PIN and login screens (which
  fall back to the cached value).
- A catalog edit needs a server restart for the shell (Flask caches templates and
  the catalog), while the React bundle needs a rebuild. The upload path therefore
  reloads catalogs on write.
