"""A build step from somebody else is one exact commit, never a tag: a tag can
be moved, and whoever moves it runs in our builds with our keys. The version
stands beside it so a person (and dependabot) can read it."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.yml"))
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(\S+)(.*)$", re.M)


def _steps():
    for path in WORKFLOWS:
        for what, note in USES.findall(path.read_text(encoding="utf-8")):
            if not what.startswith("./"):
                yield path.name, what, note.strip()


def test_every_step_from_outside_is_an_exact_commit():
    steps = list(_steps())
    assert len(steps) > 50
    loose = [f"{name}: {what} {note}" for name, what, note in steps
             if not (re.search(r"@[0-9a-f]{40}$", what) and re.match(r"# v\d+\.\d+\.\d+$", note))]
    assert loose == []


def test_the_same_version_is_the_same_commit_everywhere():
    seen: dict[tuple[str, str], set[str]] = {}
    for _, what, note in _steps():
        name, commit = what.split("@")
        seen.setdefault((name, note), set()).add(commit)
    assert {k: v for k, v in seen.items() if len(v) > 1} == {}


def test_every_workflow_says_what_it_may_do():
    """without it a workflow gets whatever the repo's setting hands out"""
    silent = [p.name for p in WORKFLOWS if not re.search(r"^\s*permissions:", p.read_text(encoding="utf-8"), re.M)]
    assert silent == []
