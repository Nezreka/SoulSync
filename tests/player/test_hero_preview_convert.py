"""the hero preview, converted: a Continue Watching card whose file the tv
can't play as it is (a 4K AV1 youtube download on a shield or a roku) gets
just its clip converted, at 720p H.264. the converter's ?preview=1 keeps it
light, short, out of Server Activity, and out of everyone's way: refused
while a game streams or every slot is someone watching, never taking a
watcher's slot, and the first to give its own up."""

from __future__ import annotations

import pytest

pytest.importorskip("flask")

import api.player_stream as PS  # noqa: E402
from core.player import hls_cast as H  # noqa: E402
from core.player import transcode as T  # noqa: E402
from tests.player.test_token_stream import _converting, _hls, _hls_url, _stream_url, route  # noqa: E402,F401


def _plan(**kw):
    return T.plan("av1", "opus", quality=kw.pop("quality", "720p"), height=2160, **kw)


# ── the fragmented mp4 converter (android) ───────────────────────────────

def test_a_preview_build_stops_at_the_clip_end():
    job = T.build("ffmpeg", "/v.mkv", _plan(), 120.0, ("libx264", "CPU", [], ""), duration=30.0)
    assert "-t" in job.cmd
    i = job.cmd.index("-t")
    assert job.cmd[i + 1] == "30.000"
    # an output option: after the input, before the muxer
    assert i > job.cmd.index("-i") and i < job.cmd.index("-movflags")
    plain = T.build("ffmpeg", "/v.mkv", _plan(), 120.0, ("libx264", "CPU", [], ""))
    assert "-t" not in plain.cmd


class _FakeProc:
    def __init__(self, *a, **k):
        self.killed = False
        self.stdout = None

    def poll(self):
        return 0 if self.killed else None

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


class _Slots:
    def __init__(self, limit):
        self.limit, self.in_use = limit, 0

    def acquire(self, blocking=False):
        if self.in_use >= self.limit:
            return False
        self.in_use += 1
        return True

    def release(self):
        self.in_use = max(0, self.in_use - 1)


@pytest.fixture()
def slots(monkeypatch):
    s = _Slots(1)
    monkeypatch.setattr(T, "_slots", s)
    monkeypatch.setattr(T.subprocess, "Popen", _FakeProc)
    monkeypatch.setattr(T, "_live", set())
    monkeypatch.setattr(T, "_owners", {})
    return s


def test_a_preview_takes_a_free_slot_or_none(slots, monkeypatch):
    """every slot is someone watching: the preview is Busy (the art), and no
    stalled viewer is reclaimed for it"""
    reclaimed = []
    monkeypatch.setattr(T, "_reclaim", lambda full=False: reclaimed.append(full) or 1)
    watcher = T.stream(["ffmpeg"])
    with pytest.raises(T.Busy):
        T.stream(["ffmpeg"], preview=True)
    assert reclaimed == []
    assert not watcher.closed
    watcher.close()


def test_someone_watching_gets_a_previews_slot(slots):
    """the only slot is a preview's: Play (any screen) ends it and plays"""
    prev = T.stream(["ffmpeg"], preview=True)
    assert T.previews_running() == 1
    real = T.stream(["ffmpeg"])
    assert prev.closed and not real.closed
    assert T.previews_running() == 0
    real.close()


def test_the_next_cards_preview_ends_the_last_one(slots):
    """the same screen (ps=): its new preview stops its old one first"""
    a = T.stream(["ffmpeg"], owner="1:hero-tv", preview=True)
    b = T.stream(["ffmpeg"], owner="1:hero-tv", preview=True)
    assert a.closed and not b.closed and a.proc.killed
    b.close()
    assert slots.in_use == 0


def _client(route):
    client, state, _ = route
    return client, state


def _capture(monkeypatch):
    """the converter's build and stream, recorded"""
    seen = {}

    def build(ffmpeg, origin, p, start, enc=None, can_tonemap=False, duration=None):
        seen.update(plan=p, start=start, duration=duration)
        return T.Job(["ffmpeg"], None, None, None, ffmpeg)

    def stream(job, owner=None, preview=False):
        seen.update(owner=owner, preview=preview)
        return iter([b"mp4"])
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda ff: ("libx264", "CPU", [], ""))
    monkeypatch.setattr(T, "has_filter", lambda ff, name: False)
    monkeypatch.setattr(T, "build", build)
    monkeypatch.setattr(T, "stream", stream)
    noted = []
    monkeypatch.setattr(PS, "_note_served", lambda *a, **k: noted.append(a))
    return seen, noted


def _four_k_av1(state):
    import core.player.playable as P_
    src = P_.resolve("movie", "5")
    src.verdict = {"verdict": "no"}
    src.private.update({"video_codec": "av1", "audio_codec": "opus", "height": 2160})
    return src


@pytest.fixture()
def calm(monkeypatch):
    """no game, a free slot"""
    import core.background_work.governor as G
    from core.player import hwaccel
    monkeypatch.setattr(G, "games_streaming", lambda: 0)
    monkeypatch.setattr(hwaccel, "settings", lambda: {"slots": 2, "gpu": "auto", "device": "auto", "four_k": "ask"})
    monkeypatch.setattr(T, "slots_in_use", lambda: 0)
    monkeypatch.setattr(T, "previews_running", lambda: 0)
    monkeypatch.setattr(H, "watching_sessions", lambda: 0)


def test_a_preview_conversion_is_720p_h264_just_the_clip_and_unlisted(route, monkeypatch, calm):
    client, state = _client(route)
    _four_k_av1(state)
    seen, noted = _capture(monkeypatch)
    r = client.get("/api/player/transcode/movie/5?q=original&vout=hevc&t=1170&end=1200&ps=hero-abc123&preview=1")
    assert r.status_code == 200, r.get_data()
    assert seen["preview"] is True
    assert seen["plan"].quality == "720p" and seen["plan"].out_codec == "h264"
    assert seen["start"] == 1170.0 and seen["duration"] == 30.0
    assert seen["owner"] and seen["owner"].endswith(":hero-abc123")
    assert noted == []


def test_without_preview_the_converter_is_untouched(route, monkeypatch, calm):
    """negative: the same address without preview=1 converts as asked, the
    whole rest, listed"""
    client, state = _client(route)
    _four_k_av1(state)
    seen, noted = _capture(monkeypatch)
    r = client.get("/api/player/transcode/movie/5?q=1080p&t=1170&end=1200")
    assert r.status_code == 200
    assert seen["preview"] is False and seen["duration"] is None
    assert seen["plan"].quality == "1080p"
    assert len(noted) == 1


@pytest.mark.parametrize("end,want", [(None, 30.0), ("junk", 30.0), ("1100", 30.0), ("5000", 60.0), ("1185", 15.0)])
def test_a_preview_runs_to_its_end_and_never_long(route, monkeypatch, calm, end, want):
    client, state = _client(route)
    _four_k_av1(state)
    seen, _ = _capture(monkeypatch)
    q = f"&end={end}" if end is not None else ""
    assert client.get(f"/api/player/transcode/movie/5?q=720p&t=1170{q}&preview=1").status_code == 200
    assert seen["duration"] == want


def test_a_preview_never_converts_above_720p(route, monkeypatch, calm):
    client, state = _client(route)
    _four_k_av1(state)
    seen, _ = _capture(monkeypatch)
    client.get("/api/player/transcode/movie/5?q=480p&preview=1")
    assert seen["plan"].quality == "480p"
    client.get("/api/player/transcode/movie/5?q=4k&preview=1")
    assert seen["plan"].quality == "720p"


def test_no_preview_conversion_while_a_game_streams(route, monkeypatch, calm):
    import core.background_work.governor as G
    client, state = _client(route)
    _four_k_av1(state)
    seen, _ = _capture(monkeypatch)
    monkeypatch.setattr(G, "games_streaming", lambda: 1)
    r = client.get("/api/player/transcode/movie/5?q=720p&preview=1")
    assert r.status_code == 503 and r.get_json()["error"] == "busy"
    assert seen == {}
    # negative: someone watching isn't held back by the game rule
    assert client.get("/api/player/transcode/movie/5?q=720p").status_code == 200


def test_no_preview_conversion_when_every_slot_is_someone_watching(route, monkeypatch, calm):
    client, state = _client(route)
    _four_k_av1(state)
    seen, _ = _capture(monkeypatch)
    monkeypatch.setattr(T, "slots_in_use", lambda: 1)
    monkeypatch.setattr(H, "watching_sessions", lambda: 1)
    assert client.get("/api/player/transcode/movie/5?q=720p&preview=1").status_code == 503
    assert seen == {}
    # a slot a preview holds doesn't count: previews give way to each other
    monkeypatch.setattr(T, "previews_running", lambda: 1)
    assert client.get("/api/player/transcode/movie/5?q=720p&preview=1").status_code == 200


def test_the_game_check_is_the_governors_count(monkeypatch):
    import sys
    import types

    import core.background_work.governor as G
    fake = types.SimpleNamespace(streaming_session_count=lambda: 2)
    monkeypatch.setitem(sys.modules, "core.games.sessions", fake)
    assert G.games_streaming() == 2


# ── the HLS converter (roku) ─────────────────────────────────────────────

def _hls_preview(monkeypatch, state):
    import tempfile
    from pathlib import Path
    calls, segs, closed = _hls(monkeypatch, state, dur=3600.0)
    asked = []
    td = Path(tempfile.mkdtemp(prefix="ss_test_hp_"))

    def fake_segment(session_key, seg_idx, ffmpeg, source_origin, plan, enc=None, can_tonemap=False, t0=0.0,
                     preview_end_seg=None):
        asked.append((session_key, seg_idx, plan, preview_end_seg))
        p = td / f"seg_{seg_idx}.ts"
        p.write_bytes(b"TS%d" % seg_idx)
        return p
    monkeypatch.setattr(H, "get_segment_path", fake_segment)
    noted = []
    monkeypatch.setattr(PS, "_note_served", lambda *a, **k: noted.append(a))
    return asked, closed, noted


def test_a_roku_preview_converts_its_clip_in_its_own_session(route, monkeypatch, calm):
    client, state = _client(route)
    asked, closed, noted = _hls_preview(monkeypatch, state)
    url = _hls_url(client) + "&preview=1&end=1200&q=original"
    text = client.get(url).get_data(as_text=True)
    seg = next(ln for ln in text.splitlines() if ln.startswith("seg/195.ts"))
    assert "preview=1" in seg and "end=1200" in seg
    base = url.split("/index.m3u8", 1)[0]
    r = client.get(f"{base}/{seg}")
    assert r.status_code == 200 and r.get_data() == b"TS195"
    key, idx, plan, end_seg = asked[-1]
    assert key.startswith("token-hls-preview:1:movie:5:")
    assert plan.quality == "720p" and plan.out_codec == "h264"
    # the clip ends at 1200 s: segment 200 holds it, the session stops after it
    assert end_seg == 201
    # the next card's preview (any item) ends this profile's last one
    assert closed[-1] == ("token-hls-preview:1:", key)
    assert noted == []


def test_a_roku_preview_asks_nothing_past_its_clip(route, monkeypatch, calm):
    client, state = _client(route)
    asked, _, _ = _hls_preview(monkeypatch, state)
    url = _hls_url(client) + "&preview=1&end=60"
    base, query = url.split("/index.m3u8", 1)
    assert client.get(f"{base}/seg/10.ts{query}").status_code == 200
    assert client.get(f"{base}/seg/11.ts{query}").status_code == 404
    assert [a[1] for a in asked] == [10]


def test_a_roku_watcher_keeps_its_own_session_and_is_listed(route, monkeypatch, calm):
    """negative: without preview=1 the segment is the watcher's session, the
    full window, listed in Server Activity"""
    client, state = _client(route)
    asked, closed, noted = _hls_preview(monkeypatch, state)
    url = _hls_url(client) + "&end=60"
    base, query = url.split("/index.m3u8", 1)
    assert client.get(f"{base}/seg/11.ts{query}").status_code == 200
    key, _, _, end_seg = asked[-1]
    assert key.startswith("token-hls:1:movie:5:") and end_seg is None
    assert len(noted) == 1


def test_a_roku_preview_waits_for_a_game_and_a_full_converter(route, monkeypatch, calm):
    import core.background_work.governor as G
    client, state = _client(route)
    asked, _, _ = _hls_preview(monkeypatch, state)
    url = _hls_url(client) + "&preview=1&end=60"
    base, query = url.split("/index.m3u8", 1)
    monkeypatch.setattr(G, "games_streaming", lambda: 1)
    assert client.get(url).status_code == 503
    assert client.get(f"{base}/seg/5.ts{query}").status_code == 503
    monkeypatch.setattr(G, "games_streaming", lambda: 0)
    monkeypatch.setattr(H, "watching_sessions", lambda: 2)
    assert client.get(f"{base}/seg/5.ts{query}").status_code == 503
    assert asked == []


def test_a_busy_session_store_is_a_503_not_a_504(route, monkeypatch, calm):
    client, state = _client(route)
    _hls_preview(monkeypatch, state)

    def busy(*a, **k):
        raise H.Busy()
    monkeypatch.setattr(H, "get_segment_path", busy)
    url = _hls_url(client) + "&preview=1&end=60"
    base, query = url.split("/index.m3u8", 1)
    r = client.get(f"{base}/seg/5.ts{query}")
    assert r.status_code == 503 and r.get_json()["preview"] is True


# ── the HLS sessions: a preview is bounded and gives way ─────────────────

class _Sess:
    def __init__(self, preview, last):
        self.preview, self.last_access, self.closed = preview, last, False

    def close(self):
        self.closed = True


@pytest.fixture()
def sessions(monkeypatch):
    store = {}
    monkeypatch.setattr(H, "_sessions", store)
    monkeypatch.setattr(H, "_max_sessions", lambda: 2)
    return store


def test_a_preview_session_never_takes_a_watchers_slot(sessions):
    sessions["a"] = _Sess(False, 1.0)
    sessions["b"] = _Sess(False, 2.0)
    assert not H._room_for_preview_locked("p")
    with pytest.raises(H.Busy):
        H._make_room_locked(preview=True)
    assert not sessions["a"].closed and not sessions["b"].closed


def test_a_watcher_takes_a_previews_slot_first(sessions):
    sessions["old"] = _Sess(False, 1.0)
    sessions["prev"] = _Sess(True, 9.0)
    gone = sessions["prev"]
    H._make_room_locked()
    assert gone.closed and "prev" not in sessions and not sessions["old"].closed


def test_a_preview_may_take_another_previews_slot(sessions):
    sessions["w"] = _Sess(False, 1.0)
    sessions["p1"] = _Sess(True, 2.0)
    assert H._room_for_preview_locked("p2")
    gone = sessions["p1"]
    H._make_room_locked(preview=True)
    assert gone.closed and not sessions["w"].closed


def test_a_scrolled_past_preview_stops_soon(sessions):
    sessions["p"] = _Sess(True, 100.0)
    sessions["w"] = _Sess(False, 100.0)
    p, w = sessions["p"], sessions["w"]
    H._prune_locked(100.0 + H.PREVIEW_IDLE_SEC + 1)
    assert p.closed and not w.closed
    assert H.PREVIEW_IDLE_SEC < H.IDLE_TIMEOUT_SEC


def test_a_preview_session_converts_its_clip_and_stops(monkeypatch, tmp_path):
    started = []

    class Proc(_FakeProc):
        def __init__(self, cmd, **k):
            super().__init__()
            started.append(cmd)
    monkeypatch.setattr(H.subprocess, "Popen", Proc)
    monkeypatch.setattr(H.tempfile, "mkdtemp", lambda prefix="": str(tmp_path))
    plan = _plan()
    sess = H._start("k", 195, "ffmpeg", "/v.mkv", plan, None, False, 0.0, preview_end_seg=201)
    assert sess.preview and sess.end_seg == 201
    cmd = started[-1]
    # ffmpeg reads to the clip's segment (and one past, for its last cut), not ten minutes
    assert float(cmd[cmd.index("-t") + 1]) == pytest.approx((201 + 2) * 6 - 195 * 6)
    sess.err_file.close()
    watch = H._start("k2", 195, "ffmpeg", "/v.mkv", plan, None, False, 0.0)
    assert not watch.preview and watch.end_seg == 195 + H.WINDOW_SEGMENTS
    watch.err_file.close()
