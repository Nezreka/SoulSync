"""Every place that runs Playwright runs the same one. The browsers in the
mcr.microsoft.com/playwright image only fit the npm package of the same
version, and Soul City's pack is baked in that image by both CI
(screensaver-pack.yml) and the Docker build (Dockerfile roku-city-bake): a
drift between them would bake two different cities under one pack version."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = re.compile(r"mcr\.microsoft\.com/playwright:v([0-9][0-9.]*)-")
USERS = (
    "Dockerfile",
    ".github/workflows/build-and-test.yml",
    ".github/workflows/visual-baselines.yml",
    ".github/workflows/screensaver-pack.yml",
)


def _npm_version() -> str:
    pkg = json.loads((ROOT / "webui/package.json").read_text(encoding="utf-8"))
    pinned = pkg["devDependencies"]["@playwright/test"]
    assert re.fullmatch(r"[0-9.]+", pinned), f"@playwright/test must be pinned exactly, not {pinned}"
    lock = json.loads((ROOT / "webui/package-lock.json").read_text(encoding="utf-8"))
    for name in ("node_modules/@playwright/test", "node_modules/playwright"):
        assert lock["packages"][name]["version"] == pinned, name
    return pinned


def test_every_playwright_image_matches_the_npm_package():
    want = _npm_version()
    for rel in USERS:
        found = IMAGE.findall((ROOT / rel).read_text(encoding="utf-8"))
        assert found, f"{rel} no longer names a playwright image"
        assert set(found) == {want}, f"{rel} runs playwright {sorted(set(found))}, webui has {want}"
