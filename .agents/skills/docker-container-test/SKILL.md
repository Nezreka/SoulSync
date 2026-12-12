---
name: docker-container-test
description: Build SoulSync's Docker image from the current checkout and run it locally for requested validation. Use when a user asks to verify changes in a container on their machine.
---

# Build and test SoulSync in Docker

Use the repository's `Dockerfile` to build the current checkout. Read it and the relevant Docker guidance in `README.md` before choosing build arguments or runtime settings. A local image build tests the source at the checked-out revision; the published image and default `docker-compose.yml` use a release image and are not suitable as-is for testing local changes.

## Build

From the repository root, tag the image with the current revision so it is clear which source was tested:

```sh
IMAGE="soulsync:local-test-$(git rev-parse --short HEAD)"
docker build --build-arg COMMIT_SHA="$(git rev-parse HEAD)" -t "$IMAGE" .
```

Use optional Docker build arguments such as `WHISPER_CUDA` or `INTEL_NONFREE` only when the requested behavior needs them. Report build failures with the failing stage and relevant log excerpt.

## Run an isolated local container

Run only when the user asks for container validation. Before using Docker, check `docker context show` and `docker info`; use only the intended local Docker Engine. If Docker is unavailable or the active context is remote or unexpected, report that and stop rather than installing software, starting a daemon, or building on another host. Keep the test separate from any installed SoulSync instance:

- Use a unique container name and an unused loopback host port, such as `18008:8008`. Check for conflicts; do not stop another service to free a port.
- Create fresh, disposable config, database, logs, and download directories outside the repository, for example under the system temporary directory. Bind only those directories to `/app/config`, `/app/data`, `/app/logs`, and `/app/downloads`.
- Do not mount the user's existing SoulSync config, databases, downloads, media library, scripts, or production folders. Do not use the default compose file unchanged: it declares a fixed container name, standard ports, and host bind mounts that can reach real data.
- For a feature that reads or writes media, make small disposable fixtures under the temporary test directory and mount only those fixtures at the required container paths. Never point a write-capable test at the user's real library.
- Keep integration credentials and external download clients disconnected unless the user specifically requests that integration test and its environment is configured for it.

Example Linux/macOS shell setup (choose a different name or port when occupied):

```sh
TEST_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/soulsync-docker-test.XXXXXX")"
NAME="soulsync-test-$$"
mkdir -p "$TEST_ROOT"/{config,data,logs,downloads}

docker run -d --rm --name "$NAME" \
  -p 127.0.0.1:18008:8008 \
  -e PUID="$(id -u)" -e PGID="$(id -g)" \
  -v "$TEST_ROOT/config:/app/config" \
  -v "$TEST_ROOT/data:/app/data" \
  -v "$TEST_ROOT/logs:/app/logs" \
  -v "$TEST_ROOT/downloads:/app/downloads" \
  "$IMAGE"
```

The exact command can vary by host shell and Docker runtime. Preserve the isolation above when adapting it for Windows, Podman, or another local setup. Do not edit the user's production compose file to make a test container work.

## Verify and clean up

Inspect `docker logs "$NAME"`, the container's state, and the app's startup endpoint at `http://127.0.0.1:18008/api/startup-status`. For behavior beyond a smoke test, use the app or API against only the disposable test data and exercise the requested path. Distinguish an image build, a successful container start, and a successful feature check in the report.

When finished, stop only the test container and remove only the temporary directory created for this run. Keep the built image unless the user asks to remove it. Never use broad cleanup commands such as `docker system prune`, `docker volume prune`, or commands that stop or remove unrelated containers or volumes.
