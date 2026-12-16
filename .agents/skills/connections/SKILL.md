---
name: connections
description: Use when changing configured service connections, credentials, remote access, notifications, device pairing, or connection checks.
---

# Connections

This area spans service clients/provider credentials, remote pairing under `core/connect/`, settings routes such as `api/clients.py`, `api/media_servers.py`, `api/devices.py`, and outbound notification connections/outbox. Trace the specific UI → API/settings → credential storage → test/use path. Sensitive helpers live in `core/credentials/` and `core/security/`; connection types do not all share one storage model.

Store secrets through existing encrypted/credential helpers; redact them from logs and responses. Preserve rotation and migration. Connection tests should give useful sanitized errors. Pairing/remote access depends on identity, one-time codes, scoped tokens, and signed addresses; do not weaken verification. Notifications must use the retrying outbox.

Test valid/invalid credentials, timeout, unavailable optional service, redaction, and auth boundaries with fakes. Pairing changes also need expiry, replay, revocation, and invalid-signature tests as applicable.
