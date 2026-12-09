# Working in SoulSync

## What this repository contains

SoulSync is a self-hosted media manager and player. It is primarily a Python 3.11 application, with a React/TypeScript web UI and a small legacy JavaScript shell that is being migrated page by page. The player UI is React. The Android client lives in a separate repository.

- `web_server.py` creates and wires the Flask/Flask-SocketIO application. It is a large integration module; look for an existing service, route, or feature module before adding more behavior there.
- `api/` contains HTTP API blueprints and route handlers. Video routes are grouped under `api/video/`.
- `core/` contains domain logic, integrations, matching, acquisition and import workflows, background workers, and feature services. Feature areas are generally grouped into subpackages.
- `database/` contains SQLite database access and schemas. Music, video, player, and audiobook data are stored separately; SQLite uses WAL mode.
- `webui/src/` contains the React and TypeScript frontend, organized mainly by feature. Vite and TanStack Router build and route it. `webui/static/` contains the legacy shell and static assets.
- `tests/` contains the Python pytest suite organized by feature; `webui/src/` also contains Vitest tests. `scripts/run_tests_chunked.sh` runs Python test groups in separate processes because shared workers and async state can leak between test files.
- `config/`, `storage/`, and runtime database/media paths are for local state. Do not commit credentials, personal configuration, databases, logs, or generated runtime data.

The typical request path is: Flask routes in `api/` validate and dispatch work to `core/`; domain services use the relevant database module and external clients; the web UI calls those APIs and receives live updates over Socket.IO where applicable. Keep API, service, and UI changes consistent, including error behavior and persisted settings.

## Local development and checks

The repository documents Python 3.11. Install backend development dependencies with `python -m pip install -r requirements-dev.txt`. For the frontend, use Node 24 and run `cd webui && npm ci`.

For development, `python dev.py` starts the backend and Vite together. The README also documents running Gunicorn with `gunicorn.dev.conf.py` and Vite in separate terminals. A production-style local web UI build is `cd webui && npm run build`.

Run the checks relevant to your change:

- Python tests: `python -m pytest <focused test path>`; the default configuration excludes opt-in live SoundCloud and YouTube tests. Run the full CI-style suite with `./scripts/run_tests_chunked.sh`.
- Python lint: `python -m ruff check .` (configuration is in `pyproject.toml`; keep changes consistent with the existing lenient rules).
- Frontend checks: from `webui/`, run `npm run check`, `npm test`, and, when relevant, `npm run build`.
- When a frontend route changes, build the web UI and commit the resulting `webui/src/routeTree.gen.ts` update. CI checks for route-tree drift.

Do not run live or deployment acceptance tests against external services unless the change requires them and the environment is configured for that test. Follow the opt-in test markers and instructions in `pyproject.toml` and the relevant test documentation.

## Contribution practices

The project uses `dev` for integration and `main` for releases. Branch from `dev` and target pull requests at `dev`, not `main`. Keep a change focused, add or update a regression test for behavior changes, and wait for the relevant CI checks to pass. Ruff is intentionally configured to catch likely bugs rather than enforce a strict style; avoid broad formatting or unrelated cleanup.

Use existing issues and feature behavior as context before changing a subsystem. Preserve established safeguards, settings defaults, compatibility, and user data unless the issue explicitly calls for a change. In particular, acquisition, matching, importing, library ownership, and media deletion behavior can affect user files or trigger downloads; trace the full path and test both the requested case and nearby failure/safety cases.

## Reporting bugs and proposing changes

The repository's issue history shows what makes a report actionable:

- State the observed behavior and the expected behavior separately. Include the exact error or a short, relevant log excerpt when available.
- Give minimal steps to reproduce, plus SoulSync version/build, platform, deployment type, and relevant client or service versions.
- Narrow down the affected route, feature, or code path when you can, and explain user impact. A small runnable reproduction or focused regression test is especially useful.
- For a proposed fix, explain edge cases and existing settings or workflows it must preserve. Link follow-up issues when symptoms share a root cause.
- For UI and API behavior, check the whole interaction. A value displayed by the UI may not be persisted or sent to the backend; a callback or option may be lost at an integration boundary.
- Treat diagnostic bundles and logs as sensitive. Review and redact them before sharing; do not include secrets or private media paths unnecessarily.

Examples from prior reports: [#2453](https://github.com/Nezreka/SoulSync/issues/2453) gives a repeatable settings flow and a confirmed workaround; [#2440](https://github.com/Nezreka/SoulSync/issues/2440) documents a client-specific form-POST reproduction and a regression test; [#2463](https://github.com/Nezreka/SoulSync/issues/2463) traces a follow-up bug across an integration boundary; [#2450](https://github.com/Nezreka/SoulSync/issues/2450) describes the false rejection and calls out preserving safeguards while fixing it.

Before changing code, read the closest tests and feature documentation, then follow the relevant API/service/database/UI path. Prefer a small fix with a focused regression test over a broad refactor. Update documentation when behavior, settings, or setup instructions change.
