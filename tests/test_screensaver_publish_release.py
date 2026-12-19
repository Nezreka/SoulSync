"""scripts/screensaver_pack/publish_release.sh, the screensaver-pack.yml
publish job, against a fake gh on PATH (no network). It runs for real only on
the dev and main merges, so every path is driven here: a new release, a
leftover draft, a complete one, a rate limit (never a second draft), and a
broken file on the release (uploaded again, checked again)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/screensaver_pack/publish_release.sh"
TAG, V = "roku-city-1111111111111111", "1111111111111111"
ZIP, JSON = "soulsync-roku-city.zip", "soulsync-roku-city.json"

pytestmark = pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="needs bash")

# the fake gh: the release lives in a json file; every call is logged
FAKE_GH = r"""
import json, os, sys
path = os.environ["FAKE_GH_STATE"]
st = json.load(open(path))
args = sys.argv[1:]
st["calls"].append(args)

def save():
    json.dump(st, open(path, "w"))

def opt(name):
    return args[args.index(name) + 1] if name in args else None

def fail(msg):
    save()
    sys.stderr.write(msg + "\n")
    sys.exit(1)

assert args[0] == "release", args
cmd, rel = args[1], st["release"]
if cmd == "view":
    if st.get("view_error"):
        fail(st["view_error"])
    if rel is None:
        fail("release not found")
    what = opt("--json")
    save()
    if what == "isDraft":
        print("draft" if rel["draft"] else "published")
    else:
        print(" ".join(sorted(rel["assets"])))
elif cmd == "create":
    if rel is not None:
        fail("a release with the same tag name already exists")
    st["release"] = {"draft": "--draft" in args, "assets": {}}
    save()
elif cmd == "upload":
    files = [a for a in args[3:] if os.path.isfile(a)]
    for f in files:
        name = os.path.basename(f)
        if name in rel["assets"] and "--clobber" not in args:
            fail("asset under the same name already exists")
        data = open(f, "rb").read()
        if st.get("corrupt_uploads", 0) > 0 and name.endswith(".zip"):
            st["corrupt_uploads"] -= 1
            data = data + b" broken"
        rel["assets"][name] = data.hex()
    save()
elif cmd == "download":
    d = opt("-D")
    os.makedirs(d, exist_ok=True)
    for i, a in enumerate(args):
        if a == "-p":
            name = args[i + 1]
            if name not in rel["assets"]:
                fail(f"no asset {name}")
            open(os.path.join(d, name), "wb").write(bytes.fromhex(rel["assets"][name]))
    save()
elif cmd == "edit":
    if "--draft=false" in args:
        rel["draft"] = False
    save()
else:
    fail(f"fake gh: no {cmd}")
"""


def _pack(folder: Path) -> tuple[bytes, bytes]:
    folder.mkdir(parents=True, exist_ok=True)
    zip_bytes = b"PK the city"
    man = json.dumps({"version": V, "files": {}, "zip": {"name": ZIP, "sha256": hashlib.sha256(zip_bytes).hexdigest()}}).encode()
    (folder / ZIP).write_bytes(zip_bytes)
    (folder / JSON).write_bytes(man)
    return zip_bytes, man


@pytest.fixture
def gh(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "fake_gh.py").write_text(FAKE_GH)
    fake = bin_dir / "gh"
    # a wrapper: a shebang can't hold a path with spaces
    fake.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tmp_path / "fake_gh.py"}" "$@"\n')
    fake.chmod(0o755)
    state = tmp_path / "gh.json"
    zip_bytes, man = _pack(tmp_path / "release")

    def run(release=None, **extra):
        state.write_text(json.dumps(dict({"release": release, "calls": []}, **extra)))
        env = dict(
            os.environ,
            PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            FAKE_GH_STATE=str(state),
            GITHUB_REPOSITORY="Nezreka/SoulSync",
            GITHUB_SHA="abc123",
            TMPDIR=str(tmp_path),
        )
        res = subprocess.run(["bash", str(SCRIPT), TAG, V, str(tmp_path / "release")], env=env, capture_output=True, text=True, timeout=60)
        return res, json.loads(state.read_text())

    run.zip, run.man = zip_bytes, man
    return run


def _cmds(st):
    return [c[1] for c in st["calls"]]


def _good(gh):
    return {ZIP: gh.zip.hex(), JSON: gh.man.hex()}


def test_a_new_release_is_drafted_filled_checked_and_published(gh):
    res, st = gh()
    assert res.returncode == 0, res.stderr
    assert _cmds(st).count("create") == 1
    assert "--draft" in next(c for c in st["calls"] if c[1] == "create")
    assert st["release"]["draft"] is False
    assert bytes.fromhex(st["release"]["assets"][ZIP]) == gh.zip


def test_a_rate_limit_fails_the_job_and_never_drafts_again(gh):
    res, st = gh(view_error="HTTP 403: API rate limit exceeded for installation")
    assert res.returncode != 0
    assert "create" not in _cmds(st) and "upload" not in _cmds(st)
    assert "re-run" in res.stderr


def test_a_complete_release_is_left_alone(gh):
    res, st = gh(release={"draft": False, "assets": _good(gh)})
    assert res.returncode == 0, res.stderr
    assert not {"create", "upload", "edit"} & set(_cmds(st))


def test_a_leftover_draft_is_finished(gh):
    res, st = gh(release={"draft": True, "assets": {}})
    assert res.returncode == 0, res.stderr
    assert "create" not in _cmds(st)
    assert st["release"]["draft"] is False and set(st["release"]["assets"]) == {ZIP, JSON}


def test_a_broken_file_on_the_release_is_uploaded_again(gh):
    broken = dict(_good(gh), **{ZIP: (gh.zip + b" half").hex()})
    res, st = gh(release={"draft": False, "assets": broken})
    assert res.returncode == 0, res.stderr
    ups = [c for c in st["calls"] if c[1] == "upload"]
    assert len(ups) == 1 and "--clobber" in ups[0]
    assert bytes.fromhex(st["release"]["assets"][ZIP]) == gh.zip


def test_a_release_that_stays_broken_fails_after_one_more_try(gh):
    res, st = gh(corrupt_uploads=5)
    assert res.returncode != 0
    assert _cmds(st).count("upload") == 2
    # never published broken
    assert st["release"]["draft"] is True
