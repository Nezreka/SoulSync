"""a side you don't use doesn't load at all (#2783).

core.sides: the server-wide on/off per side, the worker registry that
starts and stops a side's workers live, and the 409 for work sent to an off
side. then every worker that registers: off, it doesn't start (even when a
route asks it to), and its stop really ends its thread so the side can come
back on with no restart."""

from __future__ import annotations

import threading
import time

import pytest

from core import sides


@pytest.fixture(autouse=True)
def _clean_sides():
    # the app's own registrations (web_server imported by another test in
    # this process) come back afterwards, untouched
    saved, workers = sides._check, list(sides._workers)
    sides._reset_for_tests()
    yield
    sides._reset_for_tests()
    sides._workers.extend(workers)
    sides.set_check(saved)


def _off(*names):
    sides.set_check(lambda side: side in names)


def _wait(pred, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


# ── the switch ───────────────────────────────────────────────────────────────

def test_no_check_means_every_side_runs():
    assert sides.off_sides() == []
    assert sides.is_on("video")


def test_music_is_a_side_like_the_rest():
    """#3051: what keeps one side on is ui_features, not this module"""
    sides.set_check(lambda side: True)
    assert sides.is_off("music")
    assert sides.off_sides() == list(sides.SIDES)
    assert "music" not in sides.EXTRA_SIDES


def test_a_failing_check_never_turns_a_side_off():
    def boom(side):
        raise RuntimeError("db gone")
    sides.set_check(boom)
    assert not sides.is_off("video")


def test_the_answer_is_cached_until_forget():
    calls = []

    def check(side):
        calls.append(side)
        return True
    sides.set_check(check)
    assert sides.is_off("video") and sides.is_off("video")
    assert calls == ["video"]
    sides.forget()
    sides.is_off("video")
    assert calls == ["video", "video"]


# ── the registry ─────────────────────────────────────────────────────────────

class _Fake:
    def __init__(self):
        self.on = False
        self.starts = 0
        self.stops = 0

    def start(self):
        self.starts += 1
        self.on = True

    def stop(self):
        self.stops += 1
        self.on = False


def test_an_off_side_starts_nothing_at_boot_and_an_on_side_does():
    _off("video")
    v, g = _Fake(), _Fake()
    sides.register("video", "v", v.start, v.stop, alive=lambda: v.on)
    sides.register("games", "g", g.start, g.stop, alive=lambda: g.on)
    assert (v.starts, g.starts) == (0, 1)


def test_apply_starts_a_side_that_came_on_and_stops_one_that_went_off():
    state = {"off": {"video"}}
    sides.set_check(lambda side: side in state["off"])
    v = _Fake()
    sides.register("video", "v", v.start, v.stop, alive=lambda: v.on)
    assert not v.on
    state["off"] = set()
    sides.forget()
    did = sides.apply()
    assert v.on and did["video"]["started"] == ["v"]
    state["off"] = {"video"}
    sides.forget()
    did = sides.apply()
    assert not v.on and did["video"]["stopped"] == ["v"]
    # nothing to do: nothing done
    assert sides.apply()["video"] == {"off": True, "started": [], "stopped": []}


def test_apply_restarts_a_worker_that_died_while_its_side_is_on():
    v = _Fake()
    sides.register("video", "v", v.start, v.stop, alive=lambda: v.on)
    v.on = False   # its thread died
    sides.apply()
    assert v.on and v.starts == 2


def test_a_worker_that_wont_start_doesnt_stop_the_others():
    def bad():
        raise RuntimeError("no")
    good = _Fake()
    sides.register("video", "bad", bad)
    sides.register("video", "good", good.start, good.stop, alive=lambda: good.on)
    assert good.on
    st = sides.state()["video"]["workers"]
    assert {"name": "bad", "running": False, "error": "no"} in st


def test_changed_applies_now_when_asked():
    state = {"off": True}
    sides.set_check(lambda side: state["off"] and side == "games")
    g = _Fake()
    sides.register("games", "g", g.start, g.stop, alive=lambda: g.on)
    state["off"] = False
    sides.changed(wait=True)
    assert g.on


def test_the_reconciler_notices_a_change_nobody_announced():
    state = {"off": True}
    sides.set_check(lambda side: state["off"] and side == "games")
    g = _Fake()
    sides.register("games", "g", g.start, g.stop, alive=lambda: g.on)
    sides.CACHE_S, saved = 0.0, sides.CACHE_S
    try:
        sides.start_reconciler(interval=0.05)
        state["off"] = False
        assert _wait(lambda: g.on)
    finally:
        sides.CACHE_S = saved
        sides.stop_reconciler()


def test_register_refuses_what_is_no_side():
    with pytest.raises(ValueError):
        sides.register("radio", "x", lambda: None)


# ── routes ───────────────────────────────────────────────────────────────────

def test_work_sent_to_an_off_side_gets_a_409_body_and_reads_pass():
    _off("video", "audiobooks")
    body = sides.refuse("POST", "/api/video/scan")
    assert body["side_off"] == "video" and body["success"] is False
    assert "Movies & TV is off" in body["error"]
    assert sides.refuse("GET", "/api/video/library") is None
    # review M3: which music artists file as audiobooks lives in the music
    # database and is a music artist page's switch: never refused
    assert sides.refuse("DELETE", "/api/audiobook-routes/x") is None
    assert sides.refuse("POST", "/api/audiobook-routes") is None
    assert sides.refuse("POST", "/api/audiobooks/grab")["side_off"] == "audiobooks"
    # games is on; and a lookalike path belongs to no side
    assert sides.refuse("POST", "/api/games/scan") is None
    assert sides.refuse("POST", "/api/videos-of-artist") is None
    assert sides.refuse("POST", "/api/profiles/me/features") is None


def test_side_for_path():
    assert sides.side_for_path("/api/video") == "video"
    assert sides.side_for_path("/api/podcasts/refresh") == "podcasts"
    assert sides.side_for_path("/api/music-videos") is None
    assert sides.side_for_path("/api/games-something") is None


def test_shared_routes_of_an_off_side_are_closed_reads_and_all():
    """the public api's video routes and the seerr api live in blueprints that
    are always loaded: while video is off they answer turned off, every
    method, and a cors preflight still passes"""
    assert sides.closed("GET", "/api/v1/video/library") is None   # no check: all on
    _off("video")
    body, status = sides.closed("GET", "/api/v1/video/library")
    assert status == 404 and body["side_off"] == "video" and body["success"] is False
    body, status = sides.closed("POST", "/api/v1/video/wishlist")
    assert status == 409 and "turn it back on" in body["error"]
    assert sides.closed("GET", "/seerr/api/v1/request")[1] == 404
    assert sides.closed("OPTIONS", "/api/v1/video/library") is None
    # music's own public api never
    assert sides.closed("GET", "/api/v1/library/artists") is None
    assert sides.closed("GET", "/api/v1/videos") is None
    _off("games")
    assert sides.closed("GET", "/api/v1/video/library") is None


def test_mcp_offers_no_tools_of_an_off_side():
    import api.mcp as mcp_api
    from api.auth import SCOPE_ADMIN
    every = [t.name for t in mcp_api.visible_tools(SCOPE_ADMIN)]
    assert every == [t.name for t in mcp_api.TOOLS]
    assert any(n.startswith("video_") for n in every)
    _off("video")
    left = [t.name for t in mcp_api.visible_tools(SCOPE_ADMIN)]
    assert not [n for n in left if n.startswith("video_")]
    assert set(left) == {n for n in every if not n.startswith("video_")}
    assert "search_library_artists" in left


# ── the real workers: gated, and their stop stops ────────────────────────────

def test_games_download_monitor_wont_start_off_and_stops_cleanly():
    from core.games import download_monitor as gdm
    gdm.stop()
    _off("games")
    assert gdm.ensure_started(tick_fn=lambda: {"active": 0}) is False
    assert not gdm.is_running()
    sides.set_check(None)
    assert gdm.ensure_started(tick_fn=lambda: {"active": 0}) is True
    assert gdm.is_running()
    gdm.stop()
    assert not gdm.is_running()


def test_video_download_monitor_and_its_subtitle_loops_stop_and_come_back():
    from core.video import download_monitor as vdm
    from core.video.subtitles import worker as subs
    from core.video.subtitles.ai import queue as ai
    vdm.stop(timeout=5)
    _off("video")
    vdm.ensure_started(lambda: None, wake=False)
    assert not vdm.is_running() and not subs.is_running() and not ai.is_running()
    sides.set_check(None)
    vdm.ensure_started(lambda: None, wake=False)
    assert vdm.is_running() and subs.is_running() and ai.is_running()
    assert vdm.stop(timeout=8)
    assert _wait(lambda: not (vdm.is_running() or subs.is_running() or ai.is_running()))
    # and on again, no restart
    vdm.ensure_started(lambda: None, wake=False)
    assert vdm.is_running()
    assert vdm.stop(timeout=8)


def test_video_import_folder_stops_and_starts_again():
    from core.video import import_folder as imf
    imf.stop()
    _off("video")
    imf.ensure_started(lambda: None)
    assert not imf.is_running()
    sides.set_check(None)
    imf.ensure_started(lambda: None)
    assert imf.is_running()
    assert imf.stop(timeout=5)
    imf.ensure_started(lambda: None)
    assert imf.is_running()
    assert imf.stop(timeout=5)


def test_video_folder_watch_stops_and_starts_again(monkeypatch):
    from core.video import folder_watch as fw
    monkeypatch.setattr(fw.VideoFolderWatch, "roots", lambda self: [])
    fw.stop()
    _off("video")
    fw.ensure_started(lambda: None)
    assert not fw.is_running()
    sides.set_check(None)
    fw.ensure_started(lambda: None)
    assert fw.is_running()
    assert fw.stop(timeout=10)
    fw.ensure_started(lambda: None)
    assert fw.is_running()
    assert fw.stop(timeout=10)


def test_chapter_pictures_dont_start_off_and_stop_and_restart(monkeypatch):
    from core.player import chapter_thumbs as ct
    monkeypatch.setattr(ct.ChapterThumbWorker, "run_pass", lambda self, limit=None: True)
    monkeypatch.setattr(ct, "_worker", None)
    _off("video")
    w = ct.ensure_started(lambda: None)
    assert not w.running
    sides.set_check(None)
    ct.ensure_started(lambda: None)
    assert w.running
    ct.stop()
    assert not w.running
    w.start()   # what sides.apply does when video comes back on
    assert w.running
    ct.stop()
    assert not w.running


def test_readmeabook_poller_is_the_audiobook_sides(monkeypatch):
    from core.readmeabook import sync
    sync.stop()
    monkeypatch.setattr(sync, "settings", lambda config: {"interval": 3600, "enabled": False})
    _off("audiobooks")
    sync.start(lambda: None, None)
    assert not sync.is_running()
    sides.set_check(None)
    sync.start(lambda: None, None)
    assert sync.is_running()
    assert sync.stop(timeout=5)
    sync.start(lambda: None, None)
    assert sync.is_running()
    assert sync.stop(timeout=5)


def test_audiobook_download_monitor_wont_start_off(monkeypatch):
    from core import audiobook_download_monitor as abm
    started = []
    monkeypatch.setattr(abm.AudiobookDownloadMonitor, "start", lambda self: started.append(1) or True)
    _off("audiobooks")
    assert abm.ensure_started(force=True) is False
    assert started == []
    sides.set_check(None)
    assert abm.ensure_started(force=True) is True


def test_video_repair_worker_stop_waits_for_its_thread():
    from core.video.repair.worker import VideoRepairWorker

    class _Db:
        def repair_sweep_stale_runs(self):
            return 0

    w = VideoRepairWorker.__new__(VideoRepairWorker)
    w._thread = None
    w._stop_event = threading.Event()
    w._wake = threading.Event()
    w._cancel_current = threading.Event()
    w.db = _Db()
    w._run = lambda: w._stop_event.wait(30)
    w.start()
    assert w.running
    w.stop(timeout=5)
    assert not w.running


def test_the_video_gate_follows_the_side():
    from core.video import background_gate
    saved = background_gate._check
    try:
        background_gate.set_check(lambda: sides.is_off("video"))
        _off("video")
        background_gate.forget()
        assert background_gate.paused()
        sides.set_check(None)
        background_gate.forget()
        assert not background_gate.paused()
    finally:
        background_gate.set_check(saved)


def test_asking_if_a_worker_runs_never_imports_its_module():
    """an off side's worker module isn't loaded: asking whether it runs must
    not load it either (a games monitor got imported by the reconcile)"""
    import sys
    asked = []

    def alive():
        asked.append(1)
        import importlib
        importlib.import_module("json")   # stands in for the worker's module
        return True
    _off("games")
    sides.register("games", "g", lambda: None, lambda: None, alive=alive,
                   module="core.games.not_a_module_2783")
    assert "core.games.not_a_module_2783" not in sys.modules
    sides.apply()
    assert asked == [] and sides.state()["games"]["workers"][0]["running"] is False
