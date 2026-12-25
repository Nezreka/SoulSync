"""A release names its version in five files. One that is forgotten shows the
old number in the app, or tags the docker image with it.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ".github/workflows/docker-publish.yml"


def _version(path, pattern):
    found = re.search(pattern, (ROOT / path).read_text(encoding="utf-8"), re.M)
    assert found, f"{path}: no version found"
    return found.group(1)


def test_every_place_a_release_names_its_version_agrees():
    app = _version("web_server.py", r'^_SOULSYNC_BASE_VERSION = "([\d.]+)"')
    assert _version(WORKFLOW, r"Version tag \(e\.g\. ([\d.]+)\)") == app
    assert _version(WORKFLOW, r"default: '([\d.]+)'") == app

    # the notes may be there before the version is raised, never after it
    notes = _version("webui/src/features/help/release-notes.ts", r"^    version: '([\d.]+)'")
    assert [int(n) for n in notes.split(".")] >= [int(n) for n in app.split(".")]
    assert _version("pr.md", r"^# soulsync ([\d.]+):") == notes
    assert _version("pr discord.md", r"^\*\*SoulSync ([\d.]+) is out\*\*") == notes
