"""Clear old dev builds out of GitHub's image registry, and nothing else.

A push to dev leaves an image called dev-<date>-<commit>: one entry with the
tag and an untagged one per platform behind it. Only entries whose every tag
is such a name, and that are past their time, go, each with the parts no other
image uses. A release, latest, dev, nightly, or anything with a name this file
doesn't know stays for good.

GitHub's own "delete the oldest" action can't do this: it doesn't see tags, so
it took the oldest releases too.
"""

import datetime
import json
import os
import re
import sys
import time
import urllib.request

DEV_TAG = re.compile(r"^dev-\d{8}-[0-9a-f]{7,40}$")
KEEP_DAYS = 30
KEEP_NEWEST = 20
MOST_AT_ONCE = 400


def tags_of(version):
    return version.get("metadata", {}).get("container", {}).get("tags") or []


def pick(versions, parts_of, now):
    """the versions to delete, oldest build first. parts_of(digest) names the
    digests an image is made of, and raises when it can't tell: then nothing
    is picked at all, because a part of a release looks like any other part"""
    named = [v for v in versions if tags_of(v)]
    dev = sorted((v for v in named if all(DEV_TAG.match(t) for t in tags_of(v))),
                 key=lambda v: v["created_at"])
    before = (now - datetime.timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = [v for v in dev[:-KEEP_NEWEST] if v["created_at"] < before]
    going = {v["id"] for v in old}

    needed = set()
    if old:
        for v in named:
            if v["id"] not in going:
                needed |= {v["name"], *parts_of(v["name"])}
    untagged = {v["name"]: v for v in versions if not tags_of(v)}

    out = []
    for v in old:
        parts = [untagged.pop(d) for d in parts_of(v["name"]) if d in untagged and d not in needed]
        # a build goes whole or waits for the next run
        if len(out) + 1 + len(parts) > MOST_AT_ONCE:
            break
        out += [v, *parts]
    return out


def main():
    owner, name = os.environ["OWNER"], os.environ.get("PACKAGE", "soulsync")
    token = os.environ["GITHUB_TOKEN"]
    dry = os.environ.get("DRY_RUN", "").lower() == "true"
    api = f"https://api.github.com/users/{owner}/packages/container/{name}/versions"

    def ask(url, method="GET", **headers):
        request = urllib.request.Request(url, method=method, headers=headers)
        with urllib.request.urlopen(request, timeout=60) as answer:
            body = answer.read()
        return json.loads(body) if body else None

    github = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    versions, page = [], 1
    while got := ask(f"{api}?per_page=100&page={page}", **github):
        versions += got
        page += 1

    path = f"{owner.lower()}/{name}"
    pull = ask(f"https://ghcr.io/token?scope=repository:{path}:pull")["token"]
    kinds = ", ".join(("application/vnd.oci.image.index.v1+json",
                       "application/vnd.docker.distribution.manifest.list.v2+json",
                       "application/vnd.oci.image.manifest.v1+json",
                       "application/vnd.docker.distribution.manifest.v2+json"))
    seen = {}

    def parts_of(digest):
        if digest not in seen:
            manifest = ask(f"https://ghcr.io/v2/{path}/manifests/{digest}",
                           Authorization=f"Bearer {pull}", Accept=kinds)
            seen[digest] = [m["digest"] for m in manifest.get("manifests", [])]
        return seen[digest]

    going = pick(versions, parts_of, datetime.datetime.now(datetime.timezone.utc))
    print(f"{len(versions)} in the registry, {len(going)} to go{' (only looking)' if dry else ''}")
    for v in going:
        if tags_of(v):
            print("  ", " ".join(tags_of(v)), v["created_at"][:10])
        if not dry:
            ask(f"{api}/{v['id']}", "DELETE", **github)
            time.sleep(0.4)  # github slows a client down that deletes too fast
    return 0


if __name__ == "__main__":
    sys.exit(main())
