# ADR 0003 — Language preference is a per-profile server setting

- Status: accepted
- Date: 2026-11-30

## Context

SoulSync is multi-user: the app serves several profiles from one server, and a
person may open it from a browser, the player and the Android app. A
`localStorage`-only choice is per browser, so it silently resets on a new device
and is invisible to the server (which needs the language for server-rendered text
and notifications).

## Decision

The **source of truth is the profile's setting on the server**. `localStorage`
keeps a copy used only to paint the correct language before the profile loads
(no flash of English), and is refreshed from the server value on every load.

## Consequences

- The language follows the person across devices and reaches server-side text.
- Requires one settings field plus a small API surface; the first PR carries it.
- A logged-out visitor (login screen, PIN screen) has no profile, so those screens
  use the cached `localStorage` value and fall back to English.
