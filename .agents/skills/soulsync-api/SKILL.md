---
name: soulsync-api
description: Use when adding, changing, documenting, or debugging SoulSync HTTP APIs, including /api/v1, web UI APIs, authentication, response contracts, and compatibility routes.
---

# SoulSync API

SoulSync has several API families: versioned external REST at `/api/v1`; first-party UI routes under `/api/`; video routes in `api/video/`; Subsonic/OpenSubsonic at `/rest`; compatibility APIs for Lidarr and Seerr; MCP at `/mcp` (see its separate skill). Start with `Support/API.md`, route modules in `api/`, registration in `web_server.py`, and `docs/api-response-shapes.md`.

Trace route → validation/auth → `core/` service → database/client → serializer. Keep domain behavior out of handlers. Preserve status codes, response shapes, profile scope, and compatibility. Reuse existing auth helpers; enforce permissions server-side, validate and bound inputs, preserve rate limits, and never log tokens or secrets. Update the API guide when a public contract changes.

Add focused route/service tests for auth boundaries, profile isolation, errors, and side effects. Run relevant pytest tests and `python -m ruff check .`.
