"""The schedule the TV and phone apps fetch (GET /api/player/guide/schedule):
its inputs gathered by the routes the web page reads, the build cached and
refreshed in the background, windows paged by channel."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from core.player.guide import service
from core.player.guide.schedule import MAX_SECONDS

HERE = Path(__file__).parent


@pytest.fixture()
def src():
    return json.loads((HERE / "fixture.json").read_text(encoding="utf-8"))


def _fetch_from(inputs, calls=None):
    """the routes, answering with the fixture's pieces"""
    wire = dict(inputs["catalog_wire"], clock=inputs["clock"])
    routes = {
        "/api/player/video-catalog?guide=1": wire,
        "/api/player/playlists": {"yours": [{"id": p["id"], "name": p["name"], "track_count": len(p["songs"])}
                                            for p in inputs["playlists"]]},
        "/api/player/collections": {"collections": inputs["collections"]},
        "/api/player/commercials/config?guide=1": inputs["commercials"],
        "/api/player/guide/premieres": {"premieres": inputs["premieres"]},
        "/api/player/guide/lineup": {"entries": inputs["lineup"]},
        "/api/player/guide/channels": {"server": [m for m in inputs["made_list"] if m["scope"] == "server"],
                                       "mine": [m for m in inputs["made_list"] if m["scope"] == "mine"]},
        "/api/player/music-channels": {"channels": inputs["music_channels"]},
        "/api/player/guide/seasons": {"channels": inputs["seasons"]},
    }
    for p in inputs["playlists"]:
        routes[f"/api/player/playlists/{p['id']}"] = {"playlist": {"songs": p["songs"]}}
    for sid, show in inputs["shows"].items():
        routes[f"/api/video/detail/show/{sid}"] = show
    for pid, titles in inputs["people"].items():
        routes[f"/api/player/guide/people/{pid}"] = titles

    def fetch(path):
        if calls is not None:
            calls.append(path)
        if path.startswith("/api/library/v2/songs/shuffle?count=300&seed=music%7C"):
            return {"songs": inputs["music_pool"]}
        return routes.get(path)
    return fetch


def test_the_inputs_come_from_the_routes_the_page_reads(src):
    got = service.gather_inputs(_fetch_from(src["inputs"]))
    assert got["lineup"] == src["inputs"]["lineup"]          # 'entries', not 'lineup'
    assert [p["id"] for p in got["playlists"]] == [101]      # three songs or more make a channel
    assert set(got["people"]) == {77}
    assert got["music_pool"] == src["inputs"]["music_pool"]


def test_music_off_leaves_no_channel_of_it(src, monkeypatch):
    """#3051: the reads still answer while music is off, the guide doesn't ask further"""
    monkeypatch.setattr(service.sides, "is_off", lambda side: side == "music")
    calls = []
    got = service.gather_inputs(_fetch_from(src["inputs"], calls))
    assert got["playlists"] == got["music_channels"] == got["music_pool"] == []
    assert not [c for c in calls if c.startswith(("/api/library/", "/api/player/playlists/"))]
    assert not set(calls).intersection({"/api/player/playlists", "/api/player/music-channels"})
    assert got["catalog_wire"]
    monkeypatch.setattr(service.sides, "is_off", lambda side: side == "video")
    assert service.gather_inputs(_fetch_from(src["inputs"]))["music_pool"]


def test_a_window_is_compact_and_pages_by_channel(src):
    built = service.build(src["inputs"], src["now"])
    whole = service.window(built, src["from"], src["to"])
    page = service.window(built, src["from"], src["to"], offset=5, limit=10)
    assert whole["total"] == len(whole["channels"]) == page["total"]
    assert [c["id"] for c in page["channels"]] == [c["id"] for c in whole["channels"][5:15]]
    row = next(c for c in whole["channels"] if c["id"] == "type-movies")["programs"][0]
    assert len(row) == len(whole["fields"])
    start, end, kind, item_id, detail_id = row[:5]
    assert end > start and kind in ("movie", "commercial") and item_id
    # seconds after base_s: small, exact as a 32-bit float on a Roku
    assert int(whole["base_s"]) == src["from"] // 1000
    assert -86400 < start < 86400 and abs(end) < 2 * 86400
    tv = next(c for c in whole["channels"] if c["id"] == "type-tv")
    assert tv["name"] == "Television"                        # the lineup's own name
    assert not any(c["id"] == "pick-late" for c in whole["channels"])   # hidden


def test_a_window_of_some_channels(src):
    built = service.build(src["inputs"], src["now"])
    picked = service.window(built, src["from"], src["to"], only={"kids", "type-tv"})
    assert {c["id"] for c in picked["channels"]} == {"kids", "type-tv"}


def test_the_first_build_answers_building_then_the_guide(src, monkeypatch):
    service.reset()
    slow = _fetch_from(src["inputs"])

    def fetch(path):
        time.sleep(0.05)
        return slow(path)
    assert service.guide_for("p1", fetch, wait=0.0) is None          # still being made
    built = service.guide_for("p1", fetch, wait=30.0)
    assert built is not None and built["channels"]
    # inside five minutes: the same build, no inputs read again
    calls = []
    assert service.guide_for("p1", _fetch_from(src["inputs"], calls)) is built
    assert calls == []
    service.reset()


def test_a_failed_build_leaves_the_apps_to_schedule_themselves(monkeypatch):
    service.reset()

    def broken(path):
        raise RuntimeError("down")
    assert service.guide_for("p2", broken, wait=5.0) is None
    assert service.failed("p2") == "down"          # the route answers 500: the apps fall back now
    service.reset()


def test_an_unreadable_catalog_is_no_guide_not_an_empty_one(src):
    """signed out or an error: every read answers None. that fails the build
    (the apps schedule themselves) rather than keeping zero channels for
    five minutes; and the next good read replaces the failure"""
    service.reset()
    assert service.guide_for("p3", lambda path: None, wait=5.0) is None
    assert "catalog" in service.failed("p3")
    built = service.guide_for("p3", _fetch_from(src["inputs"]), wait=30.0)
    assert built is not None and built["channels"]
    assert service.failed("p3") is None
    service.reset()


def test_the_inputs_are_read_with_the_callers_own_cookie_and_token():
    """the in-process reads carry the caller's session cookie and device
    token: a test client with its own cookie jar dropped the cookie, and a
    signed-in browser's guide came back with no channels"""
    from flask import Flask, jsonify, request

    from api import player as player_api

    app = Flask(__name__)

    @app.route("/echo")
    def echo():
        return jsonify({"cookie": request.cookies.get("session"),
                        "auth": request.headers.get("Authorization"),
                        "addr": request.remote_addr})

    with app.test_request_context("/api/player/guide/schedule",
                                  headers={"Cookie": "session=abc", "Authorization": "Bearer tok"},
                                  environ_base={"REMOTE_ADDR": "10.0.0.7"}):
        fetch = player_api._guide_fetch()
    assert fetch("/echo") == {"cookie": "abc", "auth": "Bearer tok", "addr": "10.0.0.7"}


def test_the_inputs_are_read_side_by_side(src):
    """a slow read (the songs page) no longer waits behind every other: the
    reads overlap, and the gathered inputs are the same as one by one"""
    base = _fetch_from(src["inputs"])
    live = {"now": 0, "most": 0}
    import threading
    lock = threading.Lock()

    def fetch(path):
        with lock:
            live["now"] += 1
            live["most"] = max(live["most"], live["now"])
        time.sleep(0.05)
        with lock:
            live["now"] -= 1
        return base(path)
    got = service.gather_inputs(fetch)
    assert live["most"] > 1
    assert got == service.gather_inputs(base)
    assert [p["id"] for p in got["playlists"]] == [101]


def test_a_rebuild_keeps_the_schedules_of_unchanged_channels(src):
    """the five-minute refresh rebuilt every channel's day from nothing:
    channels whose pool and options didn't change keep their schedules"""
    first = service.build(src["inputs"], src["now"])
    assert service.carry_days(None, first) == 0
    whole = service.window(first, src["from"], src["to"])
    second = service.build(src["inputs"], src["now"])
    kept = service.carry_days(first, second)
    assert kept == len(second["channels"])
    assert second["days"]["type-movies"] is first["days"]["type-movies"]
    assert service.window(second, src["from"], src["to"]) == whole
    # a channel whose pool changed schedules again
    changed = service.build(src["inputs"], src["now"])
    target = next(c for c in changed["channels"] if c["id"] == "type-movies")
    target["pool"] = list(target["pool"])[1:]
    service.carry_days(second, changed)
    assert "type-movies" not in changed["days"]
    assert "type-tv" in changed["days"]


def test_a_day_points_at_the_pools_items_and_a_rebuild_keeps_them(src):
    """every program was a full copy of its item, a quarter of a million of
    them for one profile (#2936)"""
    first = service.build(src["inputs"], src["now"])
    service.carry_days(None, first)
    service.window(first, src["from"], src["to"])

    def items(built):
        ads = {id(c) for ch in built["channels"]
               for c in ((ch.get("schedule") or {}).get("commercials") or {}).get("clips") or []}
        first_airings = {id(p["item"]) for ch in built["channels"]
                         for p in (ch.get("schedule") or {}).get("premieres") or []}
        return {id(i) for ch in built["channels"] for i in ch["pool"]} | ads | first_airings
    # a film over six hours airs cut to that, so it is its own item
    slots = [s for days in first["days"].values() for day in days.values() for s in day
             if s[0].get("seconds") != MAX_SECONDS]
    assert slots and {id(s[0]) for s in slots} <= items(first)
    # the five-minute rebuild reads everything anew: the kept days and the
    # channels share one set of items, not two
    second = service.build(json.loads(json.dumps(src["inputs"])), src["now"])
    assert service.carry_days(first, second) == len(second["channels"])
    pools = {c["id"]: c["pool"] for c in first["channels"]}
    assert all(c["pool"] is pools[c["id"]] for c in second["channels"])


def test_a_guide_nobody_opens_is_let_go(src, monkeypatch):
    service.reset()
    for who in ("away", "daily"):
        assert service.guide_for(who, _fetch_from(src["inputs"]), now_ms=src["now"], wait=30.0)
    real, later = time.time, [service.IDLE_SECONDS - 60]
    monkeypatch.setattr(service.time, "time", lambda: real() + later[0])
    built = service.guide_for("daily", _fetch_from(src["inputs"]), now_ms=src["now"])
    assert built and "away" in service._state
    later[0] = service.IDLE_SECONDS + 60
    assert service.guide_for("daily", _fetch_from(src["inputs"]), now_ms=src["now"])
    assert set(service._state) == {"daily"}
    for st in list(service._state.values()):
        st["thread"].join(30)
    service.reset()


def test_a_published_build_warms_the_days_without_holding_the_answer(src, monkeypatch):
    """the build answers as soon as it's made; the day's schedules are then
    worked out in the background, so the pages come back cached"""
    service.reset()
    gate = __import__("threading").Event()
    real = service.warm_days

    def slow_warm(who, built, now_ms=None):
        gate.wait(10)
        return real(who, built, now_ms)
    monkeypatch.setattr(service, "warm_days", slow_warm)
    started = time.monotonic()
    built = service.guide_for("p4", _fetch_from(src["inputs"]), now_ms=src["now"], wait=30.0)
    assert built is not None and time.monotonic() - started < 8   # not waiting on the warm
    assert not built["days"]
    gate.set()
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and len(built["days"]) < len(built["channels"]):
        time.sleep(0.05)
    assert len(built["days"]) == len(built["channels"])
    frm, to = service.default_window(src["now"])
    cold = service.window(service.build(src["inputs"], src["now"]), frm, to)
    assert service.window(built, frm, to) == cold
    service.reset()


def test_the_days_songs_are_never_a_page_deep_in_the_list(src):
    # a page 957 deep in 300k songs took up to 80 s, and every build waited for it
    calls = []
    service.gather_inputs(_fetch_from(src["inputs"], calls))
    songs = [c for c in calls if "/songs" in c]
    assert len(songs) == 1 and songs[0].startswith("/api/library/v2/songs/shuffle?count=300&seed=")


def test_busy_music_rechecks_early_and_keeps_only_playlist_fields_used_by_the_guide(src, monkeypatch):
    song = src["inputs"]["playlists"][0]["songs"][0]
    song.update(image_url="large-cover", key="edit-key")
    calls = []
    read = _fetch_from(src["inputs"], calls)

    def fetch(path):
        return {"busy": True} if path == "/api/player/music-channels" else read(path)

    state = {"built": None, "thread": None, "dirty": 0}
    monkeypatch.setattr(service, "_state", {"one": state})
    service._build_once("one", fetch, src["now"])
    inputs = state["inputs"]
    assert inputs["music_pending"] and not inputs["music_channels"]
    assert "view=guide" in next(p for p in calls if "/songs/shuffle" in p)
    assert "image_url" not in inputs["playlists"][0]["songs"][0]
    assert 0 < state["at"] + service.INPUTS_TTL - service.time.time() <= 30
    assert service.cache_counts()["guides"] == 1
    service._build_once("one", read, src["now"])
    assert state["inputs"]["music_channels"]
    assert "music_pending" not in state["inputs"]
    assert state["at"] + service.INPUTS_TTL - service.time.time() > 30

def test_a_year_of_browsing_keeps_only_a_week_plus_the_overnight_and_replays_identically():
    from core.player.guide import schedule

    clock = schedule.GuideClock("UTC")
    days = {}
    pool = [{"key": str(i), "title": str(i), "seconds": 3600} for i in range(8)]

    def browse(day):
        start = (20000 + day) * schedule.DAY_MS
        return schedule.programs_in_window("channel", pool, start, start + 3600000, {}, clock, days)

    first = browse(0)
    assert first
    for day in range(1, 366):
        browse(day)
        assert len(days) <= 8
    assert browse(0) == first


def test_wire_revisions_skip_reencoding_and_invalidate_on_lost_access(src, monkeypatch):
    import json
    state = {"built": None, "thread": None, "dirty": 0}
    monkeypatch.setattr(service, "_state", {"one": state})
    read = _fetch_from(src["inputs"])
    allowed = True

    def fetch(path):
        if not allowed and path == "/api/player/playlists":
            return None
        value = read(path)
        return service.WireInput(value, json.dumps(value).encode()) if value is not None else None

    assert service._build_once("one", fetch, src["now"])
    assert service._build_once("one", fetch, src["now"]) is None
    assert state["inputs"]["playlists"]
    allowed = False
    assert service._build_once("one", fetch, src["now"])
    assert not state["inputs"]["playlists"]


def test_the_time_in_an_answer_is_no_change(src, monkeypatch):
    """premieres carry the clock and a playlist its edit date. with their bytes in the
    fingerprint every look at the guide built all of it again"""
    state = {"built": None, "thread": None, "dirty": 0}
    monkeypatch.setattr(service, "_state", {"one": state})
    read = _fetch_from(src["inputs"])
    ticks = iter(range(1000))
    more = {}

    def fetch(path):
        value = read(path)
        if value is None:
            return None
        if path == "/api/player/guide/premieres":
            value = {**value, "now": next(ticks), **more}
        if path == "/api/player/playlists":
            value = {"yours": [{**p, "updated_at": next(ticks)} for p in value["yours"]]}
        return service.WireInput(value, json.dumps(value).encode())

    assert service._build_once("one", fetch, src["now"])
    assert service._build_once("one", fetch, src["now"]) is None
    more["premieres"] = src["inputs"]["premieres"][1:]
    assert service._build_once("one", fetch, src["now"])


def test_input_pool_does_not_carry_context_across_reads():
    from contextvars import ContextVar
    key = ContextVar("profile", default=None)

    def fetch(path):
        previous = key.get()
        key.set(path)
        return previous

    assert service._fetch_all(fetch, ["one", "two"] * 20) == [None] * 40
