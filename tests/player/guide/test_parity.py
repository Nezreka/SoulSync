"""The server's guide (core/player/guide) against the web guide's TypeScript.

expected.json is what the TypeScript schedules for fixture.json
(webui/src/routes/player/-lib/guide-parity.test.ts writes it and checks
it too): every channel's number, name, blurb, mosaic and every program in a
twelve-hour window across midnight. The two must agree exactly, so the TV
and phone apps (scheduled here) air what the web guide airs, at the minute.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.player.guide import channels as C
from core.player.guide import service
from core.player.guide.schedule import hash_seed, programs_in_window, seeded_random

HERE = Path(__file__).parent


def _python_guide(src):
    built = service.build(src["inputs"], src["now"])
    out = []
    for c in built["channels"]:
        opts = dict(c.get("schedule") or {})
        opts["ordered"] = c.get("ordered")
        programs = programs_in_window(c["id"], c["pool"], src["from"], src["to"], opts, built["clock"])
        out.append({"id": c["id"], "number": c.get("number"), "name": c["name"], "kind": c["kind"],
                    "blurb": c.get("blurb"), "music": bool(c.get("music")), "ordered": bool(c.get("ordered")),
                    "art": C.channel_art(c),
                    "programs": [[p["start"], p["end"], p["key"], p.get("title"), p.get("subtitle"),
                                  p.get("art"), bool(p.get("premiere"))] for p in programs]})
    return out


@pytest.fixture(scope="module")
def guides():
    src = json.loads((HERE / "fixture.json").read_text(encoding="utf-8"))
    expected = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
    return _python_guide(src), expected


def test_the_same_channels_in_the_same_order(guides):
    mine, theirs = guides
    assert [c["id"] for c in mine] == [c["id"] for c in theirs]


@pytest.mark.parametrize("field", ["number", "name", "kind", "blurb", "music", "ordered", "art"])
def test_every_channel_reads_the_same(guides, field):
    mine, theirs = guides
    assert {c["id"]: c[field] for c in mine} == {c["id"]: c[field] for c in theirs}


def test_every_program_airs_at_the_same_minute(guides):
    mine, theirs = guides
    by_id = {c["id"]: c["programs"] for c in mine}
    for channel in theirs:
        assert by_id[channel["id"]] == channel["programs"], channel["id"]


def test_the_javascript_arithmetic():
    """FNV-1a over UTF-16 code units and mulberry32, as the browser computes them"""
    assert hash_seed("") == 0x811C9DC5
    assert hash_seed("type-tv|2026-12-13") == hash_seed("type-tv|2026-12-13")
    # an emoji is two UTF-16 code units to charCodeAt: 0xD83C then 0xDFAC
    h = 0x811C9DC5
    for unit in (0xD83C, 0xDFAC):
        h = ((h ^ unit) * 0x01000193) & 0xFFFFFFFF
    assert hash_seed("🎬") == h
    # the values the Android and Roku schedulers are pinned to (soulsync-roku
    # tests/test_utility.brs): the same seeds, the same numbers
    assert hash_seed("a") == 3826002220
    assert hash_seed("type-movies|2026-12-10") == 1615248179
    rand = seeded_random(42)
    assert [round(rand(), 10) for _ in range(3)] == [0.6011037519, 0.448290559, 0.8524657935]
    assert round(seeded_random(0)(), 10) == 0.2664292087
