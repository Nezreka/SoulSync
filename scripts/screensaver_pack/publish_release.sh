#!/usr/bin/env bash
# publish_release.sh <tag> <pack version> <folder with the two release files>
#
# Puts Soul City's pack on its release (screensaver-pack.yml's publish job;
# tests/test_screensaver_publish_release.py drives it with a fake gh). Safe to
# repeat:
#   - no release yet: made as a draft, filled, checked, then published
#   - a draft left by a cut-off run: filled, checked, published
#   - a release missing a file: both files uploaded, checked
#   - a file that's there but broken (a half-failed upload): the check fails,
#     both files go up again and are checked once more before giving up
#   - a complete, good release: left alone
# Only "release not found" counts as no release. Any other error reading it
# (a rate limit, the network) fails the job, to be re-run, rather than make a
# second draft for the same tag.
set -euo pipefail

TAG=$1
V=$2
DIR=$3
REPO=${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is not set}
ZIP=soulsync-roku-city.zip
JSON=soulsync-roku-city.json
R=(--repo "$REPO")

# draft | published | missing; any other failure returns non-zero
release_state() {
  local err out
  err=$(mktemp)
  if out=$(gh release view "$TAG" "${R[@]}" --json isDraft --jq 'if .isDraft then "draft" else "published" end' 2>"$err"); then
    rm -f "$err"
    echo "$out"
    return 0
  fi
  if grep -qi "release not found" "$err"; then
    rm -f "$err"
    echo missing
    return 0
  fi
  cat "$err" >&2
  rm -f "$err"
  return 1
}

upload() {
  gh release upload "$TAG" "${R[@]}" --clobber "$DIR/$ZIP" "$DIR/$JSON"
}

# what's on the release, not what was sent: the json names this version and
# the zip matches the json's sha256
verify() {
  local d rc
  d=$(mktemp -d)
  rc=0
  if gh release download "$TAG" "${R[@]}" -D "$d" --clobber -p "$ZIP" -p "$JSON"; then
    python3 - "$V" "$d" "$ZIP" "$JSON" <<'PY' || rc=$?
import hashlib, json, sys
v, d, zname, jname = sys.argv[1:5]
try:
    man = json.load(open(f"{d}/{jname}"))
    h = hashlib.sha256(open(f"{d}/{zname}", "rb").read()).hexdigest()
except (OSError, ValueError) as exc:
    sys.exit(f"release files unreadable: {exc}")
if man.get("version") != v:
    sys.exit(f"release json is for {man.get('version')}, not {v}")
if (man.get("zip") or {}).get("sha256") != h:
    sys.exit("release zip doesn't match its json")
print("release checks out:", v, h)
PY
  else
    rc=1
  fi
  rm -rf "$d"
  return "$rc"
}

if ! state=$(release_state); then
  echo "couldn't read release $TAG (not a missing release); re-run the job" >&2
  exit 1
fi
echo "release $TAG: $state"

if [ "$state" = missing ]; then
  sum=$(sha256sum "$DIR/$ZIP" | cut -d' ' -f1)
  gh release create "$TAG" "${R[@]}" --draft --prerelease --target "${GITHUB_SHA:?GITHUB_SHA is not set}" \
    --title "Soul City pack $V" \
    --notes "Soul City's art for the TV apps (Roku, Shield), pack version $V, built from commit $GITHUB_SHA. A SoulSync server installed from source downloads it the first time an app asks; Docker images have it built in. $JSON is its manifest: every file's sha256 and the zip's ($sum)."
  state=draft
fi

have=" $(gh release view "$TAG" "${R[@]}" --json assets --jq '[.assets[].name] | join(" ")') "
if [[ "$have" != *" $ZIP "* || "$have" != *" $JSON "* ]]; then
  upload
fi

if ! verify; then
  echo "the release's files don't check out: uploading both again" >&2
  upload
  if ! verify; then
    echo "release $TAG still doesn't check out after a second upload" >&2
    exit 1
  fi
fi

if [ "$state" = draft ]; then
  gh release edit "$TAG" "${R[@]}" --draft=false --prerelease
fi
echo "release $TAG is complete"
