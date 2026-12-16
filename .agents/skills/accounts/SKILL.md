---
name: accounts
description: Use when changing profiles, account creation, authentication, sign-in, invitations, roles, permissions, API keys, OIDC/Plex sign-in, or profile deletion.
---

# Accounts and profiles

Profile administration uses `api/profiles.py`, `api/user_profiles.py`, `api/profile_admin.py`, and `api/profile_keys.py`; authentication includes `api/auth.py` and `api/login.py`. Shared rules live in `core/security/`, `core/permissions.py`, and `core/permission_store.py`. People/settings UI is under `webui/src/features/settings/`. Read `Support/API.md` and the README Profiles & access section.

Distinguish server identity, login identity, and profile identity. Enforce access in every backend route and background workflow; profile data must never bleed between users. Preserve roles, disabled-account handling, sign-in-mode validation, session invalidation, step-up confirmation, key scope/revocation, and OIDC/Plex flows. Never log passwords, keys, recovery answers, or bearer tokens. Avoid defaults that can lock users out without clear intent and migration coverage.

Test admin/member boundaries, cross-profile access, disabled/guest profiles, login modes, key scope/revocation, step-up, and session invalidation with isolated app/database fixtures and mock identity providers.
