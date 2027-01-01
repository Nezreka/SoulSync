"""the notification pane's live strip: three lanes, what each is on, why it
waits, and pause/resume reaching the jobs."""

from __future__ import annotations

import pytest

pytest.importorskip("flask")

from flask import Flask  # noqa: E402

import api.background_work as bw  # noqa: E402


class FakeJob:
    def __init__(self, status):
        self._status = status
        self.calls = []

    def status(self):
        return self._status

    def pause(self):
        self.calls.append("pause")

    def resume(self):
        self.calls.append("resume")


@pytest.fixture()
def client(monkeypatch):
    import core.profile_context as pc
    monkeypatch.setattr(pc, "is_admin", lambda: True, raising=False)
    app = Flask(__name__)
    app.register_blueprint(bw.bp)

    @app.before_request
    def _admin():
        from flask import g
        g.profile_id = 1
        g.is_admin = True
    return app.test_client()


def test_a_lane_leads_with_what_is_working_and_says_why_the_rest_waits():
    lane = bw._lane("music", "Music", [
        {"key": "loudness", "label": "Loudness", "state": "waiting", "why": "a scan or a sync is running"},
        {"key": "music-analysis", "label": "Song analysis", "state": "working", "done": 100, "total": 1100,
         "per_hour": 2000, "item": {"title": "Song"}},
    ])
    assert lane["active"] and lane["lead"]["key"] == "music-analysis"
    assert lane["lead"]["eta_s"] == int(1000 / 2000 * 3600)
    idle = bw._lane("video", "Video", [{"key": "markers", "label": "x", "state": "idle"}])
    assert not idle["active"] and idle["lead"] is None


def test_job_states_read_from_a_status():
    assert bw._job_state({"paused": True}) == "paused"
    assert bw._job_state({"enabled": False}) == "off"
    assert bw._job_state({"current": {"track_id": 1}}) == "working"
    assert bw._job_state({"waiting": "streams need the cpu"}) == "waiting"
    assert bw._job_state({"waiting": "all caught up"}) == "idle"


@pytest.mark.parametrize("numbers, state", [
    ({"done": 8501, "failed": 0, "total": 8501}, "idle"),       # #2936: stood there as waiting, a full bar
    ({"done": 8499, "failed": 2, "total": 8501}, "idle"),
    ({"done": 8500, "failed": 0, "total": 8501}, "waiting"),
    ({"done": 40, "failed": 2, "files": 42}, "idle"),           # the video jobs' word for it
    ({"done": None, "failed": None, "total": None}, "waiting"),  # not counted yet
    ({"done": 0, "failed": 0, "total": 0}, "waiting"),
])
def test_a_finished_job_does_not_wait_for_a_quiet_server(numbers, state):
    class Job:
        def status(self, max_age=0, counts=True):
            return {"waiting": "the server is busy", **(numbers if counts else {})}
    assert bw._job_state(bw._live_status(Job())) == state


def test_live_returns_three_lanes_and_the_machine(client, monkeypatch):
    monkeypatch.setattr(bw, "music_lane", lambda: bw._lane("music", "Music", []))
    monkeypatch.setattr(bw, "video_lane", lambda: bw._lane("video", "Video", []))
    monkeypatch.setattr(bw, "enrichment_lane", lambda: bw._lane("enrichment", "Enrichment", []))
    body = client.get("/api/background-work/live").get_json()
    assert [lane["key"] for lane in body["lanes"]] == ["music", "video", "enrichment"]
    assert "foreground_cpu" in body["pressure"]


@pytest.mark.parametrize("more, shown", [
    ({"authenticated": False}, False),                        # tidal without an account
    ({"authenticated": True}, True),
    ({}, True),                                               # a service that needs no login
    ({"authenticated": False, "using_free": True}, True),     # spotify without one still looks up
    ({"authenticated": False, "current_item": "A song"}, True),
])
def test_a_service_nobody_connected_is_not_waiting(monkeypatch, more, shown):
    from types import SimpleNamespace

    from core.enrichment import api as enrichment, services
    monkeypatch.setattr(services, "all_services", lambda: [SimpleNamespace(id="tidal", display_name="Tidal")])
    monkeypatch.setattr(enrichment, "stats_at_hand", lambda svc: {
        "running": True, "idle": False, "progress": {"tracks": {"matched": 0, "total": 11675}}, **more})
    lane = bw.enrichment_lane()
    assert [j["label"] for j in lane["jobs"]] == (["Tidal"] if shown else [])
    assert lane["active"] is shown


def test_no_video_lane_while_that_side_is_off(client, monkeypatch):
    """#2973: "the status menu always has a video monitoring process idle". the
    strip said "intros and credits, the server is busy" on a server that runs
    music only, and its jobs were loaded for the asking"""
    from core import sides

    def never(*_a, **_k):
        raise AssertionError("an off side was asked")

    monkeypatch.setattr(sides, "_check", lambda side: side == "video")
    sides.forget()
    monkeypatch.setattr(bw, "music_lane", lambda: bw._lane("music", "Music", []))
    monkeypatch.setattr(bw, "enrichment_lane", lambda: bw._lane("enrichment", "Enrichment", []))
    monkeypatch.setattr(bw, "video_lane", never)
    monkeypatch.setattr(bw, "_library_estimates", never)
    monkeypatch.setitem(bw._LANE_JOBS, "video", ("core.no_such_module:never",))
    try:
        body = client.get("/api/background-work/live").get_json()
        assert [lane["key"] for lane in body["lanes"]] == ["music", "enrichment"]
        res = client.post("/api/background-work/video/pause")
        assert res.status_code == 409 and res.get_json()["side_off"] == "video"
        # the settings beside it answer without opening the video database
        body = client.get("/api/background-work/settings").get_json()
        assert body["success"] and body["libraries"] == []
    finally:
        monkeypatch.undo()
        sides.forget()


def test_pause_and_resume_reach_every_job_in_the_lane(client, monkeypatch):
    import core.analysis.worker as aw
    import core.hear.worker as hw
    import core.library2.loudness_worker as lw
    a, b, c = FakeJob({}), FakeJob({}), FakeJob({})
    monkeypatch.setattr(aw, "get_worker", lambda: a)
    monkeypatch.setattr(lw, "get_worker", lambda: b)
    monkeypatch.setattr(hw, "get_worker", lambda: c)
    assert client.post("/api/background-work/music/pause").get_json()["jobs"] == 3
    assert a.calls == ["pause"] and b.calls == ["pause"] and c.calls == ["pause"]
    client.post("/api/background-work/music/resume")
    assert a.calls == ["pause", "resume"] and c.calls == ["pause", "resume"]
    assert client.post("/api/background-work/enrichment/pause").status_code == 404
    assert client.post("/api/background-work/music/explode").status_code == 404


def test_only_an_admin_sees_it(monkeypatch):
    app = Flask(__name__)
    app.register_blueprint(bw.bp)

    @app.before_request
    def _member():
        from flask import g
        g.profile_id = 2
        g.is_admin = False
    res = app.test_client().get("/api/background-work/live")
    assert res.status_code in (401, 403)


def test_settings_put_takes_good_values_and_refuses_the_rest(client, monkeypatch):
    import core.settings as cs
    saved = {}
    monkeypatch.setattr(cs.config_manager, "set", lambda k, v: saved.__setitem__(k, v))
    assert client.put("/api/background-work/settings", json={"mode": "turbo"}).status_code == 400
    assert client.put("/api/background-work/settings", json={"location": "cloud"}).status_code == 400
    assert client.put("/api/background-work/settings", json={"folder": "relative/path"}).status_code == 400
    assert client.put("/api/background-work/settings", json={"youtube": "sometimes"}).status_code == 400
    assert not saved, "a refused change saves nothing"
    body = client.put("/api/background-work/settings", json={
        "mode": "night", "location": "data", "youtube": "all", "music_write_tags": "off"}).get_json()
    assert body["success"]
    assert saved == {"background_work.mode": "night", "video_thumbs.location": "data",
                     "video_thumbs.youtube": "all", "music_analysis.write_tags": "off"}


def test_the_live_strip_takes_counts_a_little_old_from_every_job(monkeypatch):
    """it polls every 3 s: each job's counts walk whole tables, so the strip
    takes them a little old, and only from a job that's doing something"""
    import core.analysis.worker as aw
    import core.library2.loudness_worker as lw
    import core.video.markers.job as mj
    from core.video import preview_thumbs_job as tj

    asked = {}

    class Job(FakeJob):
        def __init__(self, name, status):
            super().__init__(status)
            self.name = name

        def status(self, max_age=0, counts=True):
            if counts:
                asked[self.name] = max_age
            return dict(self._status)

    def run(status):
        asked.clear()
        monkeypatch.setattr(aw, "get_worker", lambda: Job("music", status))
        monkeypatch.setattr(lw, "get_worker", lambda: None)
        monkeypatch.setattr(mj, "peek_job", lambda: Job("markers", status))
        monkeypatch.setattr(tj, "_job", Job("thumbs", status))
        bw.music_lane()
        bw.video_lane()
        return dict(asked)

    # caught up or switched off: the bell open all day never counts
    assert run({"enabled": True}) == {}
    assert run({"enabled": False}) == {}
    # working: counts a little old from every job
    assert run({"enabled": True, "current": {"track_id": 1}}) == {
        "music": bw.LIVE_COUNTS_MAX_AGE, "markers": bw.LIVE_COUNTS_MAX_AGE,
        "thumbs": bw.LIVE_COUNTS_MAX_AGE}
    assert bw.LIVE_COUNTS_MAX_AGE >= 30


def test_music_enabled_false_as_text_switches_it_off(client, monkeypatch):
    import core.settings as cs
    saved = {}
    monkeypatch.setattr(cs.config_manager, "set", lambda k, v: saved.__setitem__(k, v))
    client.put("/api/background-work/settings", json={"music_enabled": "false"})
    assert saved == {"music_analysis.enabled": False}
    client.put("/api/background-work/settings", json={"music_enabled": True})
    assert saved == {"music_analysis.enabled": True}
