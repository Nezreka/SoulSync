"""Make a channel, hand-picked: shows (some seasons), films and YouTube
channels in any mix, how often each airs, what stays off, how it airs, and
a preview of what it would air before it is saved."""

from __future__ import annotations

import collections
import json
from pathlib import Path

import pytest

from core.player import lineup
from core.player.guide import channels as C
from core.player.guide import service
from core.player.guide.schedule import GuideClock, rotation_group, schedule_day

from .test_service import _fetch_from

HERE = Path(__file__).parent
CLOCK = GuideClock("America/Los_Angeles", -480)
DAY = 1797148800000  # a midnight on the guide's clock


@pytest.fixture()
def src():
    return json.loads((HERE / "fixture.json").read_text(encoding="utf-8"))


# ── the spec ────────────────────────────────────────────────────────────────

def test_a_channel_can_be_only_picks():
    spec = lineup.clean_spec({"name": "Mine", "picks": [
        {"type": "show", "id": 4, "seasons": [2, 1, 2], "weight": 3},
        {"type": "movie", "id": 9},
        {"type": "youtube", "id": " UCabc "},
        {"type": "show", "id": 4},                       # twice: kept once
    ], "exclude": [{"type": "movie", "id": 8}], "air": {"blocks": 2, "daypart": False}})
    assert spec["kinds"] == []
    assert spec["picks"] == [{"type": "show", "id": 4, "seasons": [1, 2], "weight": 3},
                             {"type": "movie", "id": 9, "weight": 2},
                             {"type": "youtube", "id": "UCabc", "weight": 2}]
    assert spec["exclude"] == [{"type": "movie", "id": 8}]
    assert spec["air"] == {"blocks": 2, "daypart": False}


def test_a_channel_made_before_picks_is_saved_as_it_was():
    spec = lineup.clean_spec({"name": "Old", "kinds": ["tv"]})
    assert "picks" not in spec and "exclude" not in spec and "air" not in spec


@pytest.mark.parametrize("bad", [
    {"name": "x"},                                                         # nothing on it
    {"name": "x", "picks": [{"type": "game", "id": 1}]},
    {"name": "x", "picks": [{"type": "show"}]},
    {"name": "x", "picks": [{"type": "youtube", "id": 5}]},
    {"name": "x", "picks": [{"type": "movie", "id": 1, "weight": 4}]},
    {"name": "x", "picks": [{"type": "movie", "id": 1, "weight": True}]},
    {"name": "x", "picks": "all of them"},
    {"name": "x", "kinds": ["tv"], "air": {"blocks": 9}},
    {"name": "x", "kinds": ["tv"], "air": {"daypart": "yes"}},
])
def test_a_bad_pick_is_refused(bad):
    with pytest.raises(lineup.LineupError):
        lineup.clean_spec(bad)


# ── what goes on it ─────────────────────────────────────────────────────────

def _catalog(src):
    return C.decode_catalog(dict(src["inputs"]["catalog_wire"], clock=src["inputs"]["clock"]))


def _full(src, sid):
    show = src["inputs"]["shows"][str(sid)]
    shown = dict(show, title=show.get("display_title") or show["title"])
    return {"title": shown["title"], "episodes": C.marathon_items(shown), "seasons": C.marathon_seasons(shown)}


def test_a_picked_show_airs_every_episode_of_the_seasons_chosen(src):
    catalog = _catalog(src)
    spec = lineup.clean_spec({"name": "x", "picks": [{"type": "show", "id": 3, "seasons": [1]}]})
    keys = [i["key"] for i in C.pick_items(spec, catalog, {}, {3: _full(src, 3)})]
    # season 1's owned episodes in order; the special (season 0) and the unowned one stay off
    assert keys == ["episode:90002", "episode:90003", "episode:90005"]
    all_seasons = C.pick_items(lineup.clean_spec({"name": "x", "picks": [{"type": "show", "id": 3}]}),
                               catalog, {}, {3: _full(src, 3)})
    assert [i["key"] for i in all_seasons][0] == "episode:90002" and len(all_seasons) == 4


def test_a_youtube_pick_is_its_channel_and_excludes_win_over_rules(src):
    catalog = _catalog(src)
    rule = {"name": "x", "kinds": ["movies"], "genres": ["comedy"]}
    comedy = C.spec_pool(lineup.clean_spec(rule), catalog, src["now"], None, {})[0]["key"]
    spec = lineup.clean_spec({**rule, "picks": [{"type": "youtube", "id": "UC1"}],
                              "exclude": [{"type": "movie", "id": int(comedy.split(":")[1])},
                                          {"type": "youtube", "id": "UC1"}]})
    pool = C.spec_pool(spec, catalog, src["now"], None, {})
    assert not any(i["kind"] == "youtube" for i in pool)          # excluded, though picked
    assert comedy not in {i["key"] for i in pool}                 # excluded, though the rule matches it
    assert any(i["kind"] == "movie" for i in pool)                # the rule still adds comedies
    kept = C.spec_pool({**spec, "exclude": []}, catalog, src["now"], None, {})
    assert {i["key"] for i in kept if i["kind"] == "youtube"} == {
        f"youtube:{y['id']}" for y in catalog["youtube"] if y["channel_id"] == "UC1"}


def test_an_old_channel_airs_by_the_guides_shared_options(src):
    saved = {"id": "old", "scope": "mine", "spec": lineup.clean_spec({"name": "Old", "kinds": ["tv"]})}
    channel = C.spec_channel(saved, _catalog(src), src["now"], None, None, {})
    assert channel is not None and "air" not in channel


# ── how often ───────────────────────────────────────────────────────────────

def _episodes(show, n=60):
    return [{"key": f"episode:{show}{i:03d}", "title": f"Show {show}", "subtitle": f"S1 E{i}",
             "seconds": 1800, "href": f"/player/tv/{show}", "art": None, "kind": "episode"} for i in range(n)]


def test_how_often_is_turns_a_round_and_nothing_airs_twice_running():
    pool = _episodes(1) + _episodes(2) + _episodes(3) + [
        {"key": f"movie:{i}", "title": f"Film {i}", "subtitle": None, "seconds": 1800,
         "href": f"/player/movies/{i}", "art": None, "kind": "movie"} for i in range(20)]
    weights = {"/player/tv/1": 3, "/player/tv/2": 2, "/player/tv/3": 1, "__movies__": 1}
    programs, days = [], []
    for d in range(4):
        day = schedule_day("made-x", pool, DAY + d * C.DAY_MS,
                           {"weights": weights, "rotateShows": True, "today": DAY}, CLOCK)
        days.append(day)
        programs += day
    counts = collections.Counter(rotation_group(p) for p in programs)
    more, normal, less = counts["/player/tv/1"], counts["/player/tv/2"], counts["/player/tv/3"]
    assert 1.7 < more / normal < 2.3 and 1.7 < normal / less < 2.3
    assert 0.8 < counts["__movies__"] / less < 1.25
    for day in days:                       # each day is laid out on its own
        groups = [rotation_group(p) for p in day]
        assert all(a != b for a, b in zip(groups, groups[1:], strict=False)), groups


def test_without_weights_the_shows_share_alike():
    pool = _episodes(1) + _episodes(2)
    programs = schedule_day("made-x", pool, DAY, {"rotateShows": True, "today": DAY}, CLOCK)
    counts = collections.Counter(rotation_group(p) for p in programs)
    assert abs(counts["/player/tv/1"] - counts["/player/tv/2"]) <= 1


# ── the preview ─────────────────────────────────────────────────────────────

def test_the_preview_is_the_schedule_the_guide_will_air(src, monkeypatch):
    service.reset()
    inputs = src["inputs"]
    fetch = _fetch_from(inputs)
    saved = next(m for m in inputs["made_list"] if m["id"] == "c-picks")
    spec = lineup.clean_spec(saved["spec"])
    now = src["now"]
    got = service.preview("7", fetch, spec, channel_id="made-c-picks", now_ms=now, hours=6)
    assert got["count"] > 0 and got["programs"]
    built = service.build(service.gather_inputs(fetch), now)
    real = service.window(built, now, now + 6 * 3_600_000, only={"made-c-picks"})["channels"][0]
    base = int(got["base_s"])
    rebased = [[r[0] + base - int(now // 1000), *r[1:]] for r in real["programs"]]
    assert [r[2:4] for r in got["programs"]] == [r[2:4] for r in rebased]


def test_the_preview_fetches_the_episodes_of_a_show_it_hasnt_got(src):
    service.reset()
    inputs = src["inputs"]
    calls: list = []
    fetch = _fetch_from(inputs, calls)
    spec = lineup.clean_spec({"name": "x", "picks": [{"type": "show", "id": 3}, {"type": "show", "id": 2}]})
    service.preview("8", fetch, spec, now_ms=src["now"])
    # show 3's episodes came with the guide's inputs; show 2 is asked for once
    assert calls.count("/api/video/detail/show/2") == 1


def test_the_preview_route_refuses_a_bad_spec(monkeypatch, tmp_path):
    from flask import Flask, g

    import api.player as player_api
    from database.player_database import PlayerDatabase
    db = PlayerDatabase(str(tmp_path / "player.db"))
    monkeypatch.setattr(player_api, "player_db", lambda: db)
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())

    @app.before_request
    def _who():
        g.is_admin = False
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["profile_id"] = 2
    bad = client.post("/api/player/guide/channels/preview", json={"spec": {"name": "x"}})
    assert bad.status_code == 400
    monkeypatch.setattr(service, "preview", lambda who, fetch, spec, channel_id=None: {
        "success": True, "count": 1, "who": who, "spec": spec, "channel_id": channel_id})
    ok = client.post("/api/player/guide/channels/preview",
                     json={"spec": {"name": "x", "picks": [{"type": "movie", "id": 3}]}, "channel_id": "made-9"})
    body = ok.get_json()
    assert ok.status_code == 200 and body["who"] == "2" and body["channel_id"] == "made-9"
    assert body["spec"]["picks"] == [{"type": "movie", "id": 3, "weight": 2}]


def test_saving_a_channel_makes_the_server_guide_read_it_again(monkeypatch, tmp_path):
    """the tv apps play the server-built guide: a channel made, changed or
    removed, or a lineup saved, must not wait out the five-minute build"""
    from flask import Flask, g

    import api.player as player_api
    from database.player_database import PlayerDatabase
    db = PlayerDatabase(str(tmp_path / "player.db"))
    monkeypatch.setattr(player_api, "player_db", lambda: db)
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())

    @app.before_request
    def _who():
        g.is_admin = False
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["profile_id"] = 2
    marked = []
    monkeypatch.setattr(service, "stale", lambda who=None: marked.append(who))
    spec = {"name": "mine", "picks": [{"type": "movie", "id": 3}]}
    made = client.post("/api/player/guide/channels", json={"scope": "mine", "spec": spec}).get_json()
    assert marked == ["2"]
    cid = made["channel"]["id"]
    assert client.put(f"/api/player/guide/channels/{cid}", json={"spec": {**spec, "name": "x"}}).status_code == 200
    assert client.put("/api/player/guide/lineup", json={"entries": []}).status_code == 200
    assert client.delete(f"/api/player/guide/channels/{cid}").status_code == 200
    assert marked == ["2", None, "2", None]
    # a refused spec changes nothing
    client.post("/api/player/guide/channels", json={"scope": "mine", "spec": {"name": "x"}})
    assert len(marked) == 4


def test_stale_makes_the_next_ask_read_the_inputs_again():
    service.reset()
    with service._lock:
        service._state["p1"] = {"built": {"channels": []}, "at": 9e18, "fingerprint": "f",
                                "thread": None, "error": None}
        service._state["p2"] = {"built": {"channels": []}, "at": 9e18, "fingerprint": "f",
                                "thread": None, "error": None}
    service.stale("p1")
    assert service._state["p1"]["at"] == 0.0 and service._state["p2"]["at"] == 9e18
    service.stale(None)
    assert service._state["p2"]["at"] == 0.0
    service.reset()


def _fake_guide(monkeypatch, version, warm_gate=None, build_gate=None):
    """the build machinery stubbed: the inputs are a version number the test moves"""
    import threading as _t
    monkeypatch.setattr(service, "gather_inputs", lambda fetch: {"v": version[0]})
    monkeypatch.setattr(service, "_fingerprint", lambda inputs: str(inputs["v"]))

    def fake_build(inputs, now_ms):
        if build_gate is not None:
            build_gate.wait(5)
        return {"channels": [{"v": inputs["v"]}]}
    monkeypatch.setattr(service, "build", fake_build)
    monkeypatch.setattr(service, "carry_days", lambda previous, built: 0)
    monkeypatch.setattr(service, "warm_days",
                        lambda who, built, now_ms=None: warm_gate.wait(5) if warm_gate else 0)
    return _t


def test_a_refresh_while_the_day_is_warming_builds_again(monkeypatch):
    import threading
    service.reset()
    warm = threading.Event()
    version = [1]
    _fake_guide(monkeypatch, version, warm_gate=warm)
    first = service.guide_for("p", lambda path: None, wait=5)
    assert first["channels"][0]["v"] == 1
    version[0] = 2          # a channel was saved; the day's schedules are still warming
    service.stale("p")      # the save route marks the change
    again = service.guide_for("p", lambda path: None, refresh=True, wait=5)
    warm.set()
    assert again["channels"][0]["v"] == 2
    service.reset()


def test_a_refresh_during_a_build_waits_for_the_one_after_it(monkeypatch):
    import threading
    service.reset()
    gate = threading.Event()
    version = [1]
    _fake_guide(monkeypatch, version, build_gate=gate)
    service.guide_for("p", lambda path: None, wait=0)      # a build starts, held at the gate
    version[0] = 2                                          # saved while it was reading
    service.stale("p")
    got = {}
    t = threading.Thread(target=lambda: got.update(b=service.guide_for("p", lambda path: None,
                                                                       refresh=True, wait=5)))
    t.start()
    import time as _time
    _time.sleep(0.2)
    gate.set()
    t.join(6)
    assert got["b"]["channels"][0]["v"] == 2
    service.reset()


def test_stale_during_a_build_builds_once_more(monkeypatch):
    import threading
    import time as _time
    service.reset()
    gate = threading.Event()
    version = [1]
    _fake_guide(monkeypatch, version, build_gate=gate)
    service.guide_for("p", lambda path: None, wait=0)
    version[0] = 2
    service.stale("p")
    gate.set()
    deadline = _time.monotonic() + 5
    while _time.monotonic() < deadline:
        with service._lock:
            b = service._state["p"]["built"]
        if b and b["channels"][0]["v"] == 2:
            break
        _time.sleep(0.05)
    assert b["channels"][0]["v"] == 2
    service.reset()


def test_after_a_change_a_slow_build_answers_building_not_the_old_guide(monkeypatch):
    import threading
    import time as _time
    service.reset()
    gate = threading.Event()
    gate.set()
    version = [1]
    _fake_guide(monkeypatch, version, build_gate=gate)
    assert service.guide_for("p", lambda path: None, wait=5)["channels"][0]["v"] == 1
    gate.clear()                     # the next build is slow
    version[0] = 2
    service.stale("p")               # the save marks the change
    assert service.guide_for("p", lambda path: None, refresh=True, wait=0.3) is None
    # the apps ask again on the 202, refresh still set: that moves nothing
    assert service.guide_for("p", lambda path: None, refresh=True, wait=0.3) is None
    gate.set()
    deadline = _time.monotonic() + 5
    got = None
    while _time.monotonic() < deadline:
        got = service.guide_for("p", lambda path: None, refresh=True, wait=1)
        if got is not None:
            break
    assert got["channels"][0]["v"] == 2
    # asked again with refresh, as an app's retry lands after the build: served, not rebuilt
    with service._lock:
        thread = service._state["p"]["thread"]
    thread.join(5)
    assert service.guide_for("p", lambda path: None, refresh=True, wait=0)["channels"][0]["v"] == 2
    with service._lock:
        assert not service._alive(service._state["p"])
    service.reset()


def test_a_failed_build_after_a_change_still_serves_the_last_guide(monkeypatch):
    service.reset()
    version = [1]
    _fake_guide(monkeypatch, version)
    assert service.guide_for("p", lambda path: None, wait=5)["channels"][0]["v"] == 1

    def boom(fetch):
        raise RuntimeError("inputs unreadable")
    monkeypatch.setattr(service, "gather_inputs", boom)
    service.stale("p")
    got = service.guide_for("p", lambda path: None, wait=5)
    assert got["channels"][0]["v"] == 1
    service.reset()
