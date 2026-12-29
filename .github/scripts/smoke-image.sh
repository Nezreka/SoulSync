#!/usr/bin/env bash
# starts a fresh SoulSync from an image, the way somebody trying it would, and
# asks for its pages. the tests run the source; this runs the image: a file
# that didn't make it in, or a library that's missing, only shows here (#3142)
set -euo pipefail

image="${1:?usage: smoke-image.sh <image>}"
port="${SMOKE_PORT:-18008}"
name="soulsync-smoke-$$"
base="http://127.0.0.1:${port}"

docker run -d --name "$name" -p "127.0.0.1:${port}:8008" "$image" >/dev/null
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT

give_up() {
  echo "::error::$1"
  docker logs "$name" 2>&1 | tail -n 80
  exit 1
}

state=""
for _ in $(seq 1 90); do
  state="$(curl -s -m 5 "$base/api/startup-status" | python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])' 2>/dev/null || true)"
  case "$state" in
    ready) break ;;
    failed|unresponsive) give_up "SoulSync says $state" ;;
  esac
  [ "$(docker inspect -f '{{.State.Running}}' "$name")" = true ] || give_up "the container stopped by itself"
  sleep 2
done
[ "$state" = ready ] || give_up "SoulSync wasn't ready after three minutes (last: ${state:-no answer})"

for page in / /player; do
  html="$(curl -fsS -m 20 "$base$page")" || give_up "$page doesn't answer"
  # the page is only as good as the script it names
  script="$(grep -o '/static/dist/[^"]*\.js' <<<"$html" | head -n 1)"
  [ -n "$script" ] || give_up "$page has no web app in it"
  curl -fsS -m 20 -o /dev/null "$base$script" || give_up "$page names $script, which isn't there"
done
echo "$image starts and shows its pages"
