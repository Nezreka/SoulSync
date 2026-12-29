"""the weekly cleanup of the image registry takes old dev builds and nothing
else. its forerunner took the oldest hundred of whatever there was, releases
too (2.33 went that way)."""

from __future__ import annotations

import datetime
import importlib.util
import itertools
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/clean_dev_images.py"
_spec = importlib.util.spec_from_file_location("clean_dev_images", SCRIPT)
clean = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(clean)

NOW = datetime.datetime(2026, 12, 29, tzinfo=datetime.timezone.utc)
DAY = datetime.timedelta(days=1)


class Registry:
    def __init__(self):
        self.versions, self.parts, self._ids = [], {}, itertools.count(1)

    def _add(self, digest, tags, age):
        self.versions.append({
            "id": next(self._ids), "name": digest, "created_at": (NOW - age * DAY).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "metadata": {"container": {"tags": tags}}})

    def image(self, name, *tags, age, parts=None):
        parts = [f"{name}-amd", f"{name}-arm"] if parts is None else parts
        for digest in parts:
            if all(v["name"] != digest for v in self.versions):
                self._add(digest, [], age)
        self._add(name, list(tags), age)
        self.parts[name] = parts

    def dev(self, n, age, **more):
        self.image(f"d{n}", f"dev-20260101-{n:07x}", age=age, **more)

    def gone(self):
        return [v["name"] for v in clean.pick(self.versions, self.parts.__getitem__, NOW)]


@pytest.fixture
def registry():
    r = Registry()
    for n in range(100, 100 + clean.KEEP_NEWEST):  # the newest ones, always kept
        r.dev(n, age=1)
    return r


def test_an_old_dev_build_goes_with_its_parts(registry):
    registry.dev(1, age=90)
    registry.dev(2, age=60)
    assert registry.gone() == ["d1", "d1-amd", "d1-arm", "d2", "d2-amd", "d2-arm"]


@pytest.mark.parametrize("tags", [
    ["2.33"], ["3.7.5"], ["3.7.5", "latest"], ["dev", "dev-20260101-abcdef1"], ["nightly"],
    ["dev-20260101-abcdef1", "3.7.5"], ["v3.8.0-rc1"], ["dev-tools"], ["something-new"],
])
def test_anything_else_stays_however_old(registry, tags):
    registry.image("keep", *tags, age=900)
    assert registry.gone() == []


def test_a_month_and_the_newest_stay():
    r = Registry()
    r.dev(1, age=29)
    assert r.gone() == []
    # nobody pushed to dev for months: the last ones are still there
    r = Registry()
    for n in range(clean.KEEP_NEWEST):
        r.dev(n, age=200 - n)
    assert r.gone() == []


def test_a_part_a_release_uses_too_stays(registry):
    registry.dev(1, age=90, parts=["shared", "own"])
    registry.image("release", "3.7.5", age=80, parts=["shared"])
    assert registry.gone() == ["d1", "own"]


def test_loose_parts_nobody_names_are_left_alone(registry):
    registry._add("who-knows", [], 900)
    registry.dev(1, age=90)
    assert "who-knows" not in registry.gone()


def test_a_release_it_cant_read_stops_everything(registry):
    registry.dev(1, age=90)
    registry.image("release", "3.7.5", age=80)
    del registry.parts["release"]
    with pytest.raises(KeyError):
        registry.gone()


def test_a_run_ends_between_two_builds(registry, monkeypatch):
    monkeypatch.setattr(clean, "MOST_AT_ONCE", 5)
    registry.dev(1, age=90)
    registry.dev(2, age=80)
    assert registry.gone() == ["d1", "d1-amd", "d1-arm"]
