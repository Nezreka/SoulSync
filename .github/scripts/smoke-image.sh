#!/usr/bin/env bash
# Post-build Docker image smoke check for SoulSync (Phase 8.4).
# Boots the image in an isolated ephemeral container, verifies
# GET /api/health/bootstrap returns api.version == 1 and non-empty api.features,
# and always cleans up the container on exit.
set -euo pipefail

IMAGE="${1:?Usage: smoke-image.sh <docker-image-ref>}"
CONTAINER="soulsync-smoke-$$"
PORT="${SMOKE_PORT:-18008}"

cleanup() {
  docker rm -f "${CONTAINER}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker run -d --rm \
  --name "${CONTAINER}" \
  -p "127.0.0.1:${PORT}:8008" \
  -e SOULSYNC_SAFE_MODE=true \
  "${IMAGE}" >/dev/null

for _ in $(seq 1 40); do
  if BODY="$(curl -fsS "http://127.0.0.1:${PORT}/api/health/bootstrap" 2>/dev/null)"; then
    echo "${BODY}" | python3 -c '
import json, sys
data = json.load(sys.stdin)
assert data.get("ok") is True, data
assert data.get("api", {}).get("version") == 1, data
assert len(data.get("api", {}).get("features") or []) > 0, data
print("SoulSync bootstrap smoke check OK:", len(data["api"]["features"]), "features")
'
    exit 0
  fi
  sleep 1
done

echo "ERROR: SoulSync container failed to answer /api/health/bootstrap in time" >&2
docker logs "${CONTAINER}" | tail -n 80 >&2 || true
exit 1
