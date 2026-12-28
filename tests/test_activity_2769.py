"""#2769: one Activity view of running jobs and recent history.

the registry (core/activity) lists every source's jobs in one shape, a
member sees only their own and an admin every one, a control is offered and
carried out only when the viewer may (authorization) and the job can, now
(capability). games jobs are read from their durable rows: a restart leaves
the same job, by the same id, resumable, and listing never submits one. the
jobs with no history of their own are kept in a bounded table."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

from core import activity
from core.activity import Source, Viewer, job
from core.activity.store import ActivityHistory

ADMIN = Viewer(profile_id=1, is_admin=True)
ALICE = Viewer(profile_id=2, is_admin=False)
BOB = Viewer(profile_id=3, is_admin=False)


def _hooks():
    from core import backup_bundle
    from core.video.collections.job_channel import JobChannel
    from core.video.overlays import service

    return (JobChannel.on_start, JobChannel.on_finish, service.on_finish, backup_bundle.on_export_finished)


def _set_hooks(saved):
    from core import backup_bundle
    from core.video.collections.job_channel import JobChannel
    from core.video.overlays import service

    JobChannel.on_start, JobChannel.on_finish, service.on_finish, backup_bundle.on_export_finished = saved


@pytest.fixture(autouse=True)
def _clean_registry():
    # the class and module hooks install() sets go back to what they were:
    # a test (or the real app's import) never leaves them on for the next
    saved = _hooks()
    activity.reset()
    yield
    activity.reset()
    _set_hooks(saved)


class FakeSource:
    """a source whose jobs and controls a test sets"""

    def __init__(self, key, *, per_profile=False, actions=("cancel",), member_controls=False):
        self.jobs = []
        self.done = []
        self.calls = []
        self.source = Source(key, key.title(), lambda: list(self.jobs), lambda since, limit, ask=None: list(self.done),
                             self._control, actions, per_profile=per_profile, member_controls=member_controls)
        activity.register(self.source)

    def _control(self, job_id, action):
        self.calls.append((job_id, action))
        return None


# ── who sees what ───────────────────────────────────────────────────────────

def test_a_member_sees_only_their_own_jobs_and_never_the_servers():
    server = FakeSource("server")
    server.jobs = [job("server", "s1", type="Scan", title="Scan", state="running", actions=("cancel",))]
    mine = FakeSource("mine", per_profile=True)
    mine.jobs = [
        job("mine", "a", type="Download", title="Alice's", state="running", owner=2),
        job("mine", "b", type="Download", title="Bob's", state="running", owner=3),
        job("mine", "c", type="Download", title="nobody's", state="running"),
    ]
    assert [j["id"] for j in activity.active_jobs(ALICE)] == ["a"]
    assert [j["id"] for j in activity.active_jobs(BOB)] == ["b"]
    assert sorted(j["id"] for j in activity.active_jobs(ADMIN)) == ["a", "b", "c", "s1"]


def test_a_finished_job_is_history_not_active_and_history_is_bounded_to_the_window():
    src = FakeSource("src")
    now = time.time()
    src.jobs = [job("src", "old", type="T", title="t", state="done", started_at=now - 60)]
    src.done = [
        job("src", "recent", type="T", title="t", state="failed", started_at=now - 120, finished_at=now - 60,
            error="it broke"),
        job("src", "ancient", type="T", title="t", state="done", started_at=now - 9 * 86400,
            finished_at=now - 8 * 86400),
        job("src", "still", type="T", title="t", state="running", started_at=now - 10),
    ]
    assert activity.active_jobs(ADMIN) == []
    hist = activity.history(ADMIN, now=now)
    assert [j["id"] for j in hist] == ["recent"]
    assert hist[0]["error"] == "it broke" and hist[0]["controls"] == []
    assert activity.history(ADMIN, days=1, now=now + 86400) == []
    # a member never reads the server's history
    assert activity.history(ALICE, now=now) == []


def test_one_source_that_fails_leaves_its_rows_out_not_the_view():
    ok = FakeSource("ok")
    ok.jobs = [job("ok", "1", type="T", title="t", state="running")]

    def boom():
        raise RuntimeError("down")

    activity.register(Source("bad", "Bad", boom))
    assert [j["id"] for j in activity.active_jobs(ADMIN)] == ["1"]


# ── controls: authorization and capability ──────────────────────────────────

def test_controls_are_offered_only_when_the_job_can_and_the_viewer_may():
    src = FakeSource("src", per_profile=True, actions=("cancel", "pause"))
    src.jobs = [job("src", "x", type="T", title="t", state="running", owner=2, actions=("cancel", "resume"))]
    # resume: the job says it could, the source can't. pause: the reverse
    assert activity.active_jobs(ADMIN)[0]["controls"] == ["cancel"]
    # the owner sees it, but this source's controls are an admin's
    assert activity.active_jobs(ALICE)[0]["controls"] == []


def test_the_owner_may_control_their_own_job_where_the_source_lets_members():
    src = FakeSource("src", per_profile=True, member_controls=True)
    src.jobs = [job("src", "x", type="T", title="t", state="running", owner=2, actions=("cancel",))]
    assert activity.active_jobs(ALICE)[0]["controls"] == ["cancel"]
    activity.control(ALICE, "src", "x", "cancel")
    assert src.calls == [("x", "cancel")]
    # someone else's: not theirs to see, so not there
    with pytest.raises(activity.ControlError) as err:
        activity.control(BOB, "src", "x", "cancel")
    assert err.value.status == 404


def test_the_authorization_guard_refuses_a_member_on_a_job_they_may_only_watch():
    src = FakeSource("src", per_profile=True)
    src.jobs = [job("src", "x", type="T", title="t", state="running", owner=2, actions=("cancel",))]
    with pytest.raises(activity.ControlError) as err:
        activity.control(ALICE, "src", "x", "cancel")
    assert err.value.status == 403
    assert src.calls == []


def test_the_capability_guard_refuses_what_the_job_cant_do_now():
    src = FakeSource("src", actions=("cancel", "pause"))
    src.jobs = [job("src", "x", type="T", title="t", state="running", actions=("cancel",))]
    with pytest.raises(activity.ControlError) as err:
        activity.control(ADMIN, "src", "x", "pause")
    assert err.value.status == 409
    with pytest.raises(activity.ControlError) as err:
        activity.control(ADMIN, "src", "x", "resume")
    assert err.value.status == 409
    with pytest.raises(activity.ControlError) as err:
        activity.control(ADMIN, "src", "x", "explode")
    assert err.value.status == 400
    assert src.calls == []
    activity.control(ADMIN, "src", "x", "cancel")
    assert src.calls == [("x", "cancel")]


def test_a_member_cant_reach_a_server_job_at_all():
    src = FakeSource("server")
    src.jobs = [job("server", "x", type="T", title="t", state="running", actions=("cancel",))]
    with pytest.raises(activity.ControlError) as err:
        activity.control(ALICE, "server", "x", "cancel")
    assert err.value.status == 404
    assert src.calls == []


def test_a_control_nudges_the_open_views():
    heard = []
    activity.configure(emit=heard.append)
    src = FakeSource("src")
    src.jobs = [job("src", "x", type="T", title="t", state="running", actions=("cancel",))]
    activity.control(ADMIN, "src", "x", "cancel")
    assert heard == [None]


# ── the API ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def client(monkeypatch):
    import api.activity as api_activity

    who = {"v": ADMIN}
    monkeypatch.setattr(api_activity, "viewer", lambda: who["v"])
    app = Flask(__name__)
    app.register_blueprint(api_activity.create_blueprint())
    c = app.test_client()
    c.who = who
    return c


def test_the_api_lists_and_guards_every_control(client):
    src = FakeSource("src", per_profile=True, actions=("cancel",))
    src.jobs = [job("src", "x", type="T", title="t", state="running", owner=2, actions=("cancel",))]
    body = client.get("/api/jobs").get_json()
    assert body["running"] == 1 and body["active"][0]["controls"] == ["cancel"]
    assert "actions" not in body["active"][0]
    assert client.get("/api/jobs?history=0").get_json().get("history") is None

    client.who["v"] = ALICE
    assert client.get("/api/jobs").get_json()["active"][0]["controls"] == []
    assert client.post("/api/jobs/src/x/cancel").status_code == 403
    client.who["v"] = BOB
    assert client.get("/api/jobs").get_json()["active"] == []
    assert client.post("/api/jobs/src/x/cancel").status_code == 404
    client.who["v"] = ADMIN
    assert client.post("/api/jobs/src/x/pause").status_code == 409
    assert client.post("/api/jobs/src/nope/cancel").status_code == 404
    res = client.post("/api/jobs/src/x/cancel")
    assert res.status_code == 200 and src.calls == [("x", "cancel")]
    client.who["v"] = Viewer(profile_id=None, is_admin=False)
    assert client.get("/api/jobs").status_code == 401


def test_the_routes_declare_who_may_call_them():
    from api.activity import activity_control, activity_list
    from core.permissions import declared_access

    assert declared_access(activity_list) == ("signed_in", None)
    assert declared_access(activity_control) == ("signed_in", None)


# ── games jobs, from their durable rows ─────────────────────────────────────

@pytest.fixture()
def games(tmp_path):
    from core.activity import sources
    from core.games import jobs
    from database.games_jobs import GameJobsStore

    db = tmp_path / "games.db"
    store = GameJobsStore(lambda: sqlite3.connect(db))
    lib = SimpleNamespace(db=SimpleNamespace(jobs=store))
    sources._getters.clear()
    sources._getters["games_library"] = lambda: lib
    activity.register(sources.games_source())
    yield lib, store, db
    jobs._live.clear()
    sources._getters.clear()


def _index_row(store, job_id="job1", cid=None, root="/nowhere/at/all"):
    progress = {"root": root, "counted": True, "files_total": 10, "files_done": 4, "bytes_total": 100,
                "bytes_done": 40, "systems": [{"folder": "snes", "system": "snes", "verified": 3, "failed": 1}]}
    return store.create_job(job_id, kind="index", scope=f"collection:{cid or 0}", collection_id=cid,
                            title="Index Batocera", params={"root": root}, progress=progress)


def _rows(db):
    conn = sqlite3.connect(db)
    try:
        return conn.execute("SELECT id, state FROM game_jobs ORDER BY id").fetchall()
    finally:
        conn.close()


def test_a_games_index_cut_off_by_a_restart_is_the_same_job_resumable(games):
    lib, store, db = games
    col = store.create_collection("/roms", "Batocera", {})
    _index_row(store, cid=col["id"])
    # no thread runs it: the server restarted under it
    first = activity.active_jobs(ADMIN)
    assert len(first) == 1
    j = first[0]
    assert j["key"] == "games:job1" and j["type"] == "Game indexing"
    assert j["scope"] == "Batocera" and j["state"] == "interrupted"
    assert j["progress"] == {"done": 4.0, "total": 10.0, "unit": "files"}
    assert j["summary"] == "3 verified, 1 failed"
    assert j["link"]["href"] == "/games/import"
    assert sorted(j["controls"]) == ["cancel", "resume"]
    # a refresh (another read) finds the same job and submits nothing
    again = activity.active_jobs(ADMIN)
    assert [x["key"] for x in again] == ["games:job1"]
    # and a read never writes: the row is put right by the next control or
    # the games page, not by a status poll
    assert _rows(db) == [("job1", "running")]
    # a member never sees the server's games jobs
    assert activity.active_jobs(ALICE) == []


def test_resume_from_the_activity_view_keeps_the_job_when_the_folder_is_away(games):
    lib, store, db = games
    _index_row(store)
    out = activity.control(ADMIN, "games", "job1", "resume")
    assert out["state"] == "paused" and "isn't reachable" in (out["error"] or "")
    assert _rows(db) == [("job1", "paused")]


def test_cancel_from_the_activity_view_moves_the_job_to_history(games):
    lib, store, db = games
    _index_row(store)
    activity.control(ADMIN, "games", "job1", "cancel")
    assert activity.active_jobs(ADMIN) == []
    hist = activity.history(ADMIN)
    assert [(h["key"], h["state"]) for h in hist] == [("games:job1", "cancelled")]
    assert _rows(db) == [("job1", "cancelled")]
    # a finished job can't be controlled again
    with pytest.raises(activity.ControlError) as err:
        activity.control(ADMIN, "games", "job1", "cancel")
    assert err.value.status == 404


def test_a_games_side_never_set_up_has_no_jobs():
    from core.activity import sources

    sources._getters.clear()
    sources._getters["games_library"] = lambda: None
    activity.register(sources.games_source())
    assert activity.active_jobs(ADMIN) == [] and activity.history(ADMIN) == []
    sources._getters.clear()


# ── the history table ───────────────────────────────────────────────────────

def _connect(path: Path):
    def go():
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn
    return go


def test_reading_before_any_run_finds_nothing_and_makes_no_table(tmp_path):
    path = tmp_path / "music.db"
    store = ActivityHistory(_connect(path))
    assert store.since(0, 10) == []
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'activity_history'").fetchone() is None
    conn.close()


def test_a_run_recorded_twice_is_kept_once_and_old_runs_go(tmp_path):
    store = ActivityHistory(_connect(tmp_path / "music.db"))
    now = time.time()
    item = job("video", "collections:sync@1", type="Collection sync", title="Collection sync",
               state="done", started_at=now - 30, finished_at=now - 10, summary="3 synced")
    store.record(item)
    store.record({**item, "summary": "4 synced"})
    store.record(job("video", "old@1", type="T", title="t", state="done", started_at=now - 9 * 86400,
                     finished_at=now - 9 * 86400))
    rows = store.since(0, 10)
    assert [(r["key"], r["summary"]) for r in rows] == [("video:collections:sync@1", "4 synced")]
    assert "actions" not in rows[0]


def test_recorded_runs_reach_the_history_for_admins_only(tmp_path):
    store = ActivityHistory(_connect(tmp_path / "music.db"))
    activity.configure(recorder=store.record, history_reader=store.since)
    activity.register(Source("video", "Video", lambda: []))
    activity.record_finished(job("video", "v@1", type="Bulk edit", title="Bulk edit", state="done",
                                 started_at=time.time() - 5, finished_at=time.time()))
    # a running job is never recorded as history
    activity.record_finished(job("video", "v@2", type="Bulk edit", title="Bulk edit", state="running"))
    assert activity.drain()
    assert [r["key"] for r in store.since(0, 10)] == ["video:v@1"]
    assert [h["key"] for h in activity.history(ADMIN)] == ["video:v@1"]
    assert activity.history(ALICE) == []


# ── video: every JobChannel job ─────────────────────────────────────────────

def test_a_job_channel_reports_its_runs_start_and_finish():
    from core.activity import sources
    from core.video.collections.job_channel import JobChannel

    heard = []
    recorded = []
    activity.configure(emit=heard.append, recorder=recorded.append)
    activity.register(sources.video_source())
    before = (JobChannel.on_start, JobChannel.on_finish)
    JobChannel.on_start, JobChannel.on_finish = sources._channel_started, sources._channel_finished
    try:
        ch = JobChannel("test:activity-2769", {"done": 0, "total": 0, "synced": 0, "failed": 0, "error": None})
        assert ch in JobChannel.channels()
        assert ch.acquire()
        ch.job.update(phase="running", done=2, total=5)
        live = [j for j in activity.active_jobs(ADMIN) if j["type"] == "Activity 2769"]
        assert len(live) == 1 and live[0]["progress"]["done"] == 2 and live[0]["started_at"]
        ch.job.update(phase="done", done=5, synced=4, failed=1)
        ch.release()
        assert [j for j in activity.active_jobs(ADMIN) if j["type"] == "Activity 2769"] == []
        assert activity.drain()
        assert recorded and recorded[-1]["state"] == "done"
        assert recorded[-1]["summary"] == "4 synced, 1 failed"
        assert recorded[-1]["key"] == live[0]["key"]
        assert len(heard) >= 2
    finally:
        JobChannel.on_start, JobChannel.on_finish = before


def test_a_failing_hook_never_breaks_the_job():
    from core.video.collections.job_channel import JobChannel

    def boom(_ch):
        raise RuntimeError("hook down")

    before = (JobChannel.on_start, JobChannel.on_finish)
    JobChannel.on_start = JobChannel.on_finish = boom
    try:
        ch = JobChannel("test:activity-2769-boom", {"done": 0})
        assert ch.acquire()
        ch.release()
        assert ch.job["running"] is False and ch.job["finished_at"]
    finally:
        JobChannel.on_start, JobChannel.on_finish = before


# ── automations, from their progress and run history ────────────────────────

def test_a_members_automation_run_is_theirs_and_a_system_one_the_servers(monkeypatch):
    from core.activity import sources
    from core.automation import progress as ap

    activity.register(sources.automations_source())
    monkeypatch.setattr(ap, "progress_states", {})
    monkeypatch.setattr(ap, "progress_owners", {})
    ap.init_progress(7, "Alice's mix", "refresh_mix", owner_profile_id=2)
    ap.init_progress(8, "Nightly backup", "backup", owner_profile_id=None)
    ap.update_progress(7, processed=3, total=6, phase="Fetching")
    assert [j["title"] for j in activity.active_jobs(ALICE)] == ["Alice's mix"]
    mine = activity.active_jobs(ALICE)[0]
    assert mine["progress"] == {"done": 3.0, "total": 6.0, "unit": "items"} and mine["controls"] == []
    assert sorted(j["title"] for j in activity.active_jobs(ADMIN)) == ["Alice's mix", "Nightly backup"]
    assert activity.active_jobs(BOB) == []


# ── the library upgrade: the bell has what used to be a bar over every page ─

@pytest.fixture
def upgrade(monkeypatch):
    """the upgrade's own state, and the work it leaves for later, as a test sets them"""
    from core.activity import sources
    from core.library2 import bootstrap, post_import

    lib = SimpleNamespace(
        has_old_library=True,
        state={"status": "done", "attempts": 2, "stage": None, "current": 0, "total": 0, "last_error": None,
               "started_at": None, "finished_at": None},
        after={"active": False, "full": False, "stage": None, "current": 0, "total": 0, "started_at": None})
    monkeypatch.setitem(sources._getters, "database", object)
    monkeypatch.setattr(bootstrap, "get_state", lambda db: dict(lib.state))
    monkeypatch.setattr(bootstrap, "legacy_source_present", lambda db: lib.has_old_library)
    monkeypatch.setattr(post_import, "preparation_state", lambda: dict(lib.after))
    activity.register(sources.library_upgrade_source())
    return lib


def test_everyone_sees_a_running_upgrade_and_what_waits_for_it(upgrade):
    upgrade.state.update(status="running", stage="wanted", current=1234, total=5000, started_at=time.time() - 60)
    for viewer in (ADMIN, ALICE):
        only, = activity.active_jobs(viewer)
        assert (only["title"], only["phase"]) == ("Upgrading your library", "Wanted tracks")
        assert only["progress"] == {"done": 1234.0, "total": 5000.0, "unit": ""}
        assert only["summary"] == "Downloads, sync and automations resume when it finishes."
        assert only["owner"] is None and only["controls"] == []
        assert activity.counts([only]) == {"running": 1, "waiting": 0}
    for stage, words in (("finalize:links", "Finishing"), ("finalizing", "Finishing"),
                         ("files", "Checking your files")):
        upgrade.state.update(stage=stage)
        assert activity.active_jobs(ADMIN)[0]["phase"] == words


def test_a_failed_upgrade_waits_for_someone_and_says_why(upgrade):
    upgrade.state.update(status="failed", stage="tracks", current=5, total=10, last_error="disk full")
    for viewer in (ADMIN, ALICE):
        only, = activity.active_jobs(viewer)
        assert (only["title"], only["error"]) == ("The library upgrade failed", "disk full")
        assert only["phase"] == "Downloads, sync and automations stay paused until it completes."
        assert activity.counts([only]) == {"running": 0, "waiting": 1}
    # an install without an older library has nothing that could fail (#2062)
    upgrade.has_old_library = False
    assert activity.active_jobs(ADMIN) == []


def test_the_work_after_an_upgrade_is_everyones_and_a_restarts_credit_pass_the_admins(upgrade):
    upgrade.after.update(active=True, full=True)
    for viewer in (ADMIN, ALICE):
        only, = activity.active_jobs(viewer)
        assert only["title"] == "Finishing your library upgrade" and only["progress"] is None
        assert only["summary"] == "Everything works; some pages are slower until it's done."
    upgrade.after.update(stage="artists", current=3, total=9)
    assert activity.active_jobs(ADMIN)[0]["phase"] == "Artist credits"
    upgrade.after.update(full=False, stage="artists", current=43, total=1131)
    only, = activity.active_jobs(ADMIN)
    assert (only["title"], only["phase"]) == ("Matching new artist credits", "")
    assert only["progress"] == {"done": 43.0, "total": 1131.0, "unit": ""}
    assert only["summary"] == "Everything works meanwhile."
    assert activity.active_jobs(ALICE) == []
    # most restarts find nothing to match, and that is no news
    upgrade.after.update(current=0, total=0)
    assert activity.active_jobs(ADMIN) == []


def test_a_finished_upgrade_is_under_recent(upgrade):
    now = time.time()
    upgrade.state.update(started_at=now - 90, finished_at=now - 30)
    only, = activity.history(ADMIN, now=now)
    assert (only["title"], only["state"], only["elapsed_s"]) == ("Upgraded your library", "done", 60.0)


def test_the_bell_hears_when_the_work_after_an_upgrade_starts_counts_and_ends(monkeypatch):
    from core.library2 import post_import

    heard = []
    activity.configure(emit=lambda owner: heard.append((owner, post_import.preparation_state())))

    def credits(database, config_manager=None, *, progress=None):
        progress("artists", 0, 0)
        for n in range(3):
            progress("artists", n, 3)

    monkeypatch.setattr(post_import, "prepare_imported_artists", credits)
    post_import.start_background_preparation(object(), None, full=False).join(5)
    assert {owner for owner, _ in heard} == {activity.EVERYONE}
    assert [(st["active"], st["total"]) for _, st in heard] == [(True, 0), (True, 3), (False, 3)]
    assert heard[0][1]["started_at"]


def test_the_bell_hears_when_an_upgrade_starts_fails_and_ends(tmp_path):
    from core.library2 import bootstrap
    from database.music_database import MusicDatabase

    db = MusicDatabase(str(tmp_path / "m.db"))
    heard = []
    activity.configure(emit=lambda owner: heard.append((owner, bootstrap.get_state(db)["status"])))
    owner = bootstrap.try_claim(db)
    assert bootstrap.try_claim(db) is None  # a run is on: nothing started, nothing to say
    assert bootstrap.mark_failed(db, owner, "disk full")
    assert bootstrap.mark_done(db, bootstrap.try_claim(db))
    everyone = activity.EVERYONE
    assert heard == [(everyone, "running"), (everyone, "failed"), (everyone, "running"), (everyone, "done")]


def test_a_nudge_for_everyone_reaches_every_page(monkeypatch):
    web_server = pytest.importorskip("web_server")
    sent = []
    monkeypatch.setattr(web_server.socketio, "emit", lambda event, data=None, **to: sent.append((event, data, to)))
    web_server._activity_nudge(activity.EVERYONE)
    assert sent == [("jobs:changed", {}, {})]
    sent.clear()
    web_server._activity_nudge(2)
    assert [to["to"] for _, _, to in sent] == [web_server.ADMIN_SOCKET_ROOM, "member:2"]


def test_the_real_app_sends_the_routes_here_and_nowhere_else():
    # /api/activity was already the dashboard's feed: a second rule on the
    # same path is never reached. the real url map must answer with these
    web_server = pytest.importorskip("web_server")
    adapter = web_server.app.url_map.bind("localhost")
    assert adapter.match("/api/jobs", method="GET")[0] == "activity_api.activity_list"
    assert adapter.match("/api/jobs/games/abc/cancel", method="POST")[0] == "activity_api.activity_control"
    sources = {s.key for s in activity.all_sources()}
    if sources:  # the app registered its adapters (a reset in this file may have cleared them)
        assert {"games", "automations", "repair", "downloads", "video"} <= sources


# ── review of aa1733365 ─────────────────────────────────────────────────────

def _migration_index_sql() -> str:
    """the CREATE INDEX the boot migration runs, from its own source"""
    import inspect
    import re

    from database.music_database import MusicDatabase

    src = inspect.getsource(MusicDatabase._initialize_database)
    found = re.search(r'"(CREATE INDEX IF NOT EXISTS idx_arh_automation_started "\s*"[^"]*)"', src)
    assert found, "the boot migration no longer makes idx_arh_automation_started"
    return re.sub(r'"\s*"', "", found.group(1))


_ARH_INDEX_SQL = _migration_index_sql()


def _automations_db(path: Path):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE automations (id INTEGER PRIMARY KEY, name TEXT, profile_id INTEGER,
                                  is_system INTEGER DEFAULT 0, action_type TEXT);
        CREATE TABLE automation_run_history (id INTEGER PRIMARY KEY AUTOINCREMENT, automation_id INTEGER,
                                             started_at TEXT, finished_at TEXT, duration_seconds REAL,
                                             status TEXT, summary TEXT);
        CREATE INDEX idx_arh_automation_id ON automation_run_history(automation_id);
        CREATE INDEX idx_arh_started_at ON automation_run_history(started_at);
    """)
    # the index the boot migration makes for the Activity view
    conn.execute(_ARH_INDEX_SQL)
    conn.commit()
    conn.close()

    def connect():
        c = sqlite3.connect(path)
        c.row_factory = sqlite3.Row
        return c

    return SimpleNamespace(_get_connection=connect)


def _iso(ts):
    from datetime import datetime, timezone

    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


@pytest.fixture()
def flood(tmp_path):
    """a week like the live one: a system cleanup every minute (10k runs), a
    repair job run as an automation, a member's mix, an admin's sync"""
    from core.activity import sources

    db = _automations_db(tmp_path / "music.db")
    now = time.time()
    conn = db._get_connection()
    conn.executemany("INSERT INTO automations (id, name, profile_id, is_system, action_type) VALUES (?, ?, ?, ?, ?)", [
        (1, "Clean Completed Downloads", None, 1, "clean_downloads"),
        (2, "Dead file scan", None, 0, "run_repair_job"),
        (3, "Alice's mix", 2, 0, "refresh_mix"),
        (4, "Nightly sync", 1, 0, "sync_playlists"),
    ])
    rows = [(1, _iso(now - 60 * i), _iso(now - 60 * i + 1), 1, "completed", "nothing to clean")
            for i in range(10000)]
    rows += [(2, _iso(now - 3600 * i), _iso(now - 3600 * i + 5), 5, "completed", "") for i in range(1, 40)]
    rows += [(3, _iso(now - 86400 * i), _iso(now - 86400 * i + 9), 9, "completed", f"mix {i}") for i in (1, 2, 3)]
    rows += [(4, _iso(now - 7200), _iso(now - 7100), 100, "error", "no source answered")]
    conn.executemany("INSERT INTO automation_run_history (automation_id, started_at, finished_at, "
                     "duration_seconds, status, summary) VALUES (?, ?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()
    sources._getters.clear()
    sources._getters["database"] = lambda: db
    activity.register(sources.automations_source())
    # a source with an older run: a busy one must never push it out
    games = FakeSource("games")
    games.done = [job("games", "g1", type="Game indexing", title="Index Batocera", state="done",
                      started_at=now - 5 * 86400, finished_at=now - 5 * 86400 + 60)]
    yield now
    sources._getters.clear()


def test_a_flood_of_system_runs_never_pushes_the_rest_out(flood):
    hist = activity.history(ADMIN)
    titles = [h["title"] for h in hist]
    # one row per automation, its last run; no system run, no repair-job run
    assert sorted(t for t in titles if t != "Index Batocera") == ["Alice's mix", "Nightly sync"]
    assert "Index Batocera" in titles
    mix = next(h for h in hist if h["title"] == "Alice's mix")
    assert mix["summary"] == "mix 1"
    assert next(h for h in hist if h["title"] == "Nightly sync")["state"] == "failed"


def test_show_system_adds_the_system_automation_once(flood):
    hist = activity.history(ADMIN, show_system=True)
    clean = [h for h in hist if h["title"] == "Clean Completed Downloads"]
    assert len(clean) == 1 and clean[0]["owner"] is None
    assert "Dead file scan" not in [h["title"] for h in hist]  # the repair source has those
    assert "Index Batocera" in [h["title"] for h in hist]


def test_a_member_reads_only_their_own_automations_and_never_the_system(flood):
    assert [h["title"] for h in activity.history(ALICE)] == ["Alice's mix"]
    assert [h["title"] for h in activity.history(ALICE, show_system=True)] == ["Alice's mix"]
    assert activity.history(BOB) == []


def test_the_member_filter_is_in_the_query(flood, monkeypatch):
    from core.activity import sources

    seen = []
    real = sources._getters["database"]()

    class Spy:
        def _get_connection(self):
            conn = real._get_connection()
            conn.set_trace_callback(seen.append)
            return conn

    sources._getters["database"] = lambda: Spy()
    activity.history(ALICE)
    # the trace has the values filled in
    assert any("a.profile_id = 2" in q and "is_system" in q and "run_repair_job" in q for q in seen)


def test_the_limit_is_per_source():
    now = time.time()
    busy = FakeSource("busy")
    busy.done = [job("busy", f"b{i}", type="Busy", title=f"b{i}", state="done", finished_at=now - i)
                 for i in range(500)]
    quiet = FakeSource("quiet")
    quiet.done = [job("quiet", "q", type="Quiet", title="q", state="done", finished_at=now - 86400)]
    hist = activity.history(ADMIN, now=now)
    assert sum(1 for h in hist if h["source"] == "busy") == activity.HISTORY_LIMIT
    assert [h["key"] for h in hist if h["source"] == "quiet"] == ["quiet:q"]


def test_paused_and_interrupted_jobs_wait_and_do_not_count_as_running(client):
    src = FakeSource("games")
    src.jobs = [job("games", "a", type="T", title="a", state="paused"),
                job("games", "b", type="T", title="b", state="interrupted"),
                job("games", "c", type="T", title="c", state="queued")]
    body = client.get("/api/jobs?history=0").get_json()
    assert body["running"] == 1 and body["waiting"] == 2 and len(body["active"]) == 3
    src.jobs = src.jobs[:2]
    body = client.get("/api/jobs?history=0").get_json()
    assert body["running"] == 0 and body["waiting"] == 2


def test_recording_never_runs_on_the_jobs_thread():
    import threading

    gate = threading.Event()
    wrote = []

    def slow(item):
        gate.wait(10)
        wrote.append((item["key"], threading.current_thread().name))

    activity.configure(recorder=slow)
    started = time.time()
    activity.record_finished(job("video", "v@9", type="T", title="t", state="done", finished_at=started))
    assert time.time() - started < 1 and wrote == []
    gate.set()
    assert activity.drain()
    assert wrote == [("video:v@9", "activity-history")]


def test_a_backup_cancel_never_discards_a_download_that_went_ready(monkeypatch):
    from core import backup_bundle
    from core.activity import sources

    discarded = []
    monkeypatch.setattr(backup_bundle, "discard_export", lambda: discarded.append(1) or True)
    monkeypatch.setattr(backup_bundle, "export_status", lambda: {"id": "abc", "state": "ready"})
    src = sources.backup_source()
    with pytest.raises(activity.ControlError) as err:
        src.control("abc", "cancel")
    assert err.value.status == 409 and discarded == []
    monkeypatch.setattr(backup_bundle, "export_status", lambda: {"id": "new", "state": "preparing"})
    with pytest.raises(activity.ControlError):
        src.control("abc", "cancel")
    assert discarded == []
    src.control("new", "cancel")
    assert discarded == [1]


def test_an_overlay_cancel_only_stops_the_run_it_was_asked_about(monkeypatch):
    from core.activity import sources
    from core.video.overlays import service

    stopped = []
    monkeypatch.setattr(service, "cancel", lambda: stopped.append(1) or True)
    monkeypatch.setattr(service, "status", lambda: {"running": True, "started_at": 200.0, "phase": "applying"})
    src = sources.overlays_source()
    with pytest.raises(activity.ControlError):
        src.control("overlays@100", "cancel")
    assert stopped == []
    src.control("overlays@200", "cancel")
    assert stopped == [1]


def test_finished_overlay_and_backup_runs_are_recorded(monkeypatch, tmp_path):
    from core import backup_bundle
    from core.activity import sources
    from core.video.overlays import service

    store = ActivityHistory(_connect(tmp_path / "music.db"))
    activity.configure(recorder=store.record, history_reader=store.since)
    activity.register(sources.overlays_source())
    activity.register(sources.backup_source())
    sources.install()
    # the overlay run ends (its last-run file goes to a tmp folder)
    monkeypatch.setattr(service, "AssetStore", SimpleNamespace(default=lambda: SimpleNamespace(root=tmp_path)))
    saved = dict(service._JOB)
    try:
        service._JOB.update(running=True, phase="done", mode="apply", started_at=time.time() - 30,
                            applied=12, skipped=3, failed=0, done=15, total=15)
        service._finish()
    finally:
        service._JOB.clear()
        service._JOB.update(saved)
    # the download that could not be prepared
    monkeypatch.setitem(backup_bundle._export, "id", "exp1")
    backup_bundle._export.update(state="preparing", created=_iso(time.time() - 10), dir=None)
    try:
        backup_bundle._fail_export("exp1", "no room")
    finally:
        backup_bundle._export.clear()
    assert activity.drain()
    rows = {r["source"]: r for r in store.since(0, 10)}
    assert rows["overlays"]["state"] == "done" and rows["overlays"]["summary"] == "12 updated, 3 unchanged"
    assert rows["backup"]["state"] == "failed" and rows["backup"]["error"] == "no room"
    monkeypatch.setattr(service, "status", lambda: {"running": False, "phase": "idle"})
    monkeypatch.setattr(backup_bundle, "export_status", lambda: None)
    assert {h["source"] for h in activity.history(ADMIN)} == {"overlays", "backup"}


def test_a_held_download_leaves_recent_once_it_is_claimed(monkeypatch):
    from core import backup_bundle
    from core.activity import sources

    activity.register(sources.backup_source())
    st = {"id": "exp2", "state": "ready", "created": _iso(time.time() - 60)}
    monkeypatch.setattr(backup_bundle, "export_status", lambda: st)
    [held] = activity.history(ADMIN)
    assert held["summary"] == "ready to download"
    st["state"] = "sending"
    assert activity.history(ADMIN) == []


def test_repair_runs_are_pruned_and_indexed_for_the_history(tmp_path):
    from core.repair_jobs.base import JobResult
    from core.repair_worker import RUN_HISTORY_KEEP, RepairWorker
    from database.music_database import MusicDatabase

    path = tmp_path / "music.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE repair_findings (id INTEGER PRIMARY KEY);
        CREATE TABLE repair_job_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, started_at TIMESTAMP,
            finished_at TIMESTAMP, duration_seconds REAL, items_scanned INTEGER, findings_created INTEGER,
            auto_fixed INTEGER, errors INTEGER, status TEXT);
    """)
    MusicDatabase._migrate_repair_worker_columns(None, conn.cursor())
    conn.commit()
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'idx_rjr_started'").fetchone()
    conn.executemany("INSERT INTO repair_job_runs (job_id, started_at, status) VALUES (?, datetime('now', ?), ?)",
                     [("dead", "-90 days", "completed")] * 150 + [("dead", "-1 days", "completed")] * 3
                     + [("other", "-90 days", "completed")] * 5)
    conn.execute("INSERT INTO repair_job_runs (job_id, started_at, status) VALUES ('dead', datetime('now'), 'running')")
    run_id = conn.execute("SELECT MAX(id) FROM repair_job_runs").fetchone()[0]
    conn.commit()
    conn.close()
    worker = RepairWorker.__new__(RepairWorker)
    worker.db = SimpleNamespace(_get_connection=lambda: sqlite3.connect(path))
    worker._record_job_finish(run_id, "dead", JobResult(scanned=3), 1.0)
    conn = sqlite3.connect(path)
    try:
        dead = conn.execute("SELECT COUNT(*), MAX(id) FROM repair_job_runs WHERE job_id = 'dead'").fetchone()
        other = conn.execute("SELECT COUNT(*) FROM repair_job_runs WHERE job_id = 'other'").fetchone()[0]
        status = conn.execute("SELECT status FROM repair_job_runs WHERE id = ?", (run_id,)).fetchone()[0]
    finally:
        conn.close()
    assert dead == (RUN_HISTORY_KEEP, run_id) and other == 5 and status == "completed"


def test_the_latest_run_read_seeks_the_new_index_per_automation(flood):
    from core.activity.sources import LATEST_RUNS_SQL, _getters

    conn = _getters["database"]()._get_connection()
    try:
        where = "COALESCE(a.action_type, '') != 'run_repair_job' AND COALESCE(a.is_system, 0) = 0"
        plan = [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + LATEST_RUNS_SQL.format(where=where),
                                            ("2000-01-01", 50))]
    finally:
        conn.close()
    # driven from the automations table, one seek per automation, never a
    # walk over the whole run history
    assert any(p.startswith("SCAN a") for p in plan), plan
    assert any("USING INDEX idx_arh_automation_started (automation_id=? AND started_at>?)" in p for p in plan), plan
    assert not any(p.startswith("SCAN h") for p in plan), plan
