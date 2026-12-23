"""#2838: a failed import made the wishlist re-grab the same episodes every hour.

Shogun S01: the season pack downloaded fully, its files weren't found (the
#2824 folder-name bug), and after half an hour the row was marked failed. The
episodes were still wanted, so the hourly "Auto-Process Episode Wishlist" run
grabbed them again at 17:42, 18:42, 19:53 and 20:54 (another season pack, then
single episodes, then the same episodes again) until the download drive was
nearly full. In the same log qBittorrent's ``pending_count: 1`` answer was read
as a refusal, so the next release was added while the first one still went in.

These tests walk that timeline and pin each guard:
- a finished download whose import failed is parked: its episodes aren't
  searched, and its IMPORT is tried again (bounded) before any new grab
- a release grabbed for an episode is never grabbed for it again
- each episode has an attempt budget and a doubling wait between grabs
- a global breaker pauses automatic video grabs
- qBittorrent's pending answer is an accepted add, tracked until it has a hash
- the disk guard counts what's still downloading
"""

from __future__ import annotations

import json

import pytest

import core.automation.handlers.video_process_wishlist as vpw
from core.video import acq_guard, disk_guard
from core.video import download_monitor as monitor
from database.video_database import VideoDatabase

SHOW = 1000           # the show's tmdb id
HOUR = 3600.0
T0 = 1_800_000_000.0  # 17:42, the first run


class _Deps:
    def __init__(self):
        self.progress = []

    def update_progress(self, _id, **kw):
        self.progress.append(kw)

    def logs(self):
        return " | ".join(p.get("log_line") or "" for p in self.progress)


@pytest.fixture()
def world(tmp_path, monkeypatch):
    vdb = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    clock = [T0]
    monkeypatch.setattr(acq_guard, "_clock", lambda: clock[0])
    bells = []
    monkeypatch.setattr(acq_guard, "_bell", lambda event, title, sub, data: bells.append((event, sub)))
    import api.video as video_api
    monkeypatch.setattr(video_api, "get_video_db", lambda: vdb)
    import core.video.download_events as events
    monkeypatch.setattr(events, "publish", lambda *a, **k: None)
    return {"db": vdb, "clock": clock, "bells": bells}


def _episodes(numbers=range(1, 11)):
    return [{"show_tmdb_id": SHOW, "show_title": "Shogun", "season_number": 1,
             "episode_number": n, "air_date": "2024-02-27"} for n in numbers]


def _cand(title, size_gb=2.0):
    return {"title": title, "filename": title, "accepted": True, "resolution": "1080p",
            "source": "torrent", "size_bytes": int(size_gb * 1024 ** 3),
            "download_url": "http://prowlarr/4/download?file=" + title}


def _releases(key):
    """what the indexers return for each search, the same every hour: two
    season packs, and three releases of every episode"""
    if key[0] == "season":
        return [_cand("Shogun.2024.S01.1080p.WEB-DL", 40), _cand("Shogun.2024.S01.1080p.HULU.WEB", 38)]
    ep = key[3]
    return [_cand("Shogun.2024.S01E%02d.1080p.WEB-%s" % (ep, grp)) for grp in ("FLUX", "NTb", "EDITH")]


class _Client:
    """the grab seam, shaped like _default_enqueue: the guards, then a row"""

    def __init__(self, db, guarded=True):
        self.db = db
        self.guarded = guarded
        self.grabs = []     # (wish keys, release)

    def __call__(self, item, best, cands, media_type, folder):
        held = vpw.guard_grab(self.db, item, best, media_type) if self.guarded else None
        if held:
            return held
        members = item.get("_pack_members")
        ctx = {"scope": "season" if members else "episode", "title": "Shogun", "season": 1,
               "episode": None if members else item.get("episode_number")}
        self.db.add_video_download({
            "kind": "show" if members else "episode", "title": "Shogun", "status": "downloading",
            "source": "torrent", "username": "Prowlarr", "filename": best["title"],
            "release_title": best["title"], "media_id": str(SHOW), "media_source": "tmdb",
            "search_ctx": json.dumps(ctx), "client_ref": "hash%d" % len(self.grabs),
            "size_bytes": best["size_bytes"], "candidates": "[]", "tried_files": "[]",
            "tried_queries": "[]"})
        vpw.note_grab(self.db, item, best, media_type)
        self.grabs.append((vpw.wish_keys(item, media_type), best["title"]))
        return {"ok": True, "error": None}


def _run(world, client, items=None, max_downloads=3):
    """one hourly run of the episode wishlist, over the real active/parked
    keys and the real guards"""
    searched = []

    def search(it, mt):
        key = vpw.item_key(it, mt)
        searched.append(key)
        return [dict(c) for c in _releases(key)]

    deps = _Deps()
    res = vpw.auto_video_process_wishlist(
        {"_automation_id": "a", "max_concurrent": 1, "max_simultaneous_downloads": max_downloads},
        deps, media_type="episode",
        fetch_items=lambda mt: [dict(i) for i in (items if items is not None else _episodes())],
        active_keys=vpw._default_active_keys, target_dir=lambda mt: "/tv",
        search=search, enqueue=client, record_outcome=lambda *a, **k: None,
        record_note=lambda *a, **k: None, guard=vpw.WishGuard(lambda: world["db"]))
    return res, searched, deps


def _finish_unimported(world, release):
    """the monitor's stall-at-completion: the download finished, its files
    weren't found. what used to fail the row and re-wish its episodes"""
    db = world["db"]
    row = next(r for r in db.get_active_video_downloads() if r["release_title"] == release)
    db.update_video_download(row["id"], progress=100.0)
    assert monitor._park_for_import(db, db.get_video_download(row["id"]),
                                    "Finished downloading, but the file couldn't be found")
    return db.get_video_download(row["id"])


def _fail(world, release):
    db = world["db"]
    row = next(r for r in db.get_active_video_downloads() if r["release_title"] == release)
    db.update_video_download(row["id"], status="failed", error="stalled")


# ── the timeline ────────────────────────────────────────────────────────

def test_the_shogun_timeline_stops_regrabbing(world):
    db, clock = world["db"], world["clock"]
    client = _Client(db)

    # 17:42: the season pack is grabbed for all ten episodes
    res, searched, _ = _run(world, client)
    assert [g[1] for g in client.grabs] == ["Shogun.2024.S01.1080p.WEB-DL"]
    assert len(client.grabs[0][0]) == 10

    # 18:12: it finished, but the import couldn't find the files
    clock[0] = T0 + 0.5 * HOUR
    row = _finish_unimported(world, "Shogun.2024.S01.1080p.WEB-DL")
    assert row["status"] == "import_failed"
    assert "tried again" in row["error"]

    # 18:42: the old code grabbed another season pack here. now nothing is
    # searched: the finished pack is waiting on its import
    clock[0] = T0 + 1 * HOUR
    res, searched, deps = _run(world, client)
    assert searched == [] and len(client.grabs) == 1, deps.logs()
    assert db.get_video_download(row["id"])["status"] == "import_failed"   # retry not due yet

    # 19:53: the import retry is due before any grab: the row goes back to
    # the monitor, still nothing is searched
    clock[0] = T0 + 2.2 * HOUR
    res, searched, deps = _run(world, client)
    again = db.get_video_download(row["id"])
    assert again["status"] == "downloading" and "Trying the import again (1 of 3)" in again["error"]
    assert searched == [] and len(client.grabs) == 1

    # 20:25: the retried import still can't find the files: parked again
    clock[0] = T0 + 2.7 * HOUR
    _finish_unimported(world, "Shogun.2024.S01.1080p.WEB-DL")
    # 20:54 and 21:54: nothing grabbed, nothing searched
    for hours in (3.2, 4.2):
        clock[0] = T0 + hours * HOUR
        res, searched, _ = _run(world, client)
        assert searched == [] and len(client.grabs) == 1

    # the retries are bounded: three, then it waits for a hand
    for _ in range(4):
        clock[0] += 13 * HOUR
        _run(world, client)
        current = db.get_video_download(row["id"])
        if current["status"] == "downloading":
            _finish_unimported(world, "Shogun.2024.S01.1080p.WEB-DL")
    parked = acq_guard.overview(db)["parked"][0]
    assert parked["retries"] == 3 and parked["next_retry_at"] is None
    assert db.get_video_download(row["id"])["status"] == "import_failed"
    assert len(client.grabs) == 1, "still nothing grabbed while the finished pack waits"


def test_after_the_parked_download_is_dismissed_the_same_release_is_never_grabbed_again(world):
    db, clock = world["db"], world["clock"]
    client = _Client(db)
    _run(world, client)
    clock[0] = T0 + 0.5 * HOUR
    row = _finish_unimported(world, "Shogun.2024.S01.1080p.WEB-DL")
    # the user removes it from the list: the files are gone
    conn = db.connect()
    conn.execute("DELETE FROM video_downloads WHERE id = ?", (row["id"],))
    conn.commit()
    conn.close()

    # an hour later the episodes are still in their wait after the pack grab
    clock[0] = T0 + 1 * HOUR
    res, searched, deps = _run(world, client)
    assert searched == [] and len(client.grabs) == 1
    assert "not searched" in deps.logs()

    # past the wait: the pack already tried is skipped, the other pack is grabbed
    clock[0] = T0 + 2.1 * HOUR
    res, searched, deps = _run(world, client)
    assert [g[1] for g in client.grabs] == ["Shogun.2024.S01.1080p.WEB-DL",
                                             "Shogun.2024.S01.1080p.HULU.WEB"]


def test_an_episode_never_repeats_a_release_and_waits_between_grabs(world):
    db, clock = world["db"], world["clock"]
    client = _Client(db)
    items = _episodes([5])
    hours = 0.0
    for _ in range(40):          # forty hourly-ish runs, every grab failing
        clock[0] = T0 + hours * HOUR
        _run(world, client, items=items)
        for r in db.get_active_video_downloads():
            _fail(world, r["release_title"])
        hours += 1
    # three releases turn up every hour; each is grabbed once, two hours, then four, apart
    grabbed = [g[1] for g in client.grabs]
    assert len(grabbed) == len(set(grabbed)), "a release was grabbed twice: %s" % grabbed
    assert len(grabbed) == 3, grabbed            # three distinct releases, then nothing left
    gaps = [b - a for a, b in zip(_grab_times(db), _grab_times(db)[1:])]
    assert all(g >= 2 * HOUR for g in gaps), gaps


def test_the_drain_itself_skips_a_release_already_grabbed(world):
    """the drain's own filter, with a grab seam that checks nothing"""
    db, clock = world["db"], world["clock"]
    acq_guard.record_grab(db, ["episode:%d:1:5" % SHOW], _cand("Shogun.2024.S01E05.1080p.WEB-FLUX"),
                          auto=True)
    clock[0] += 10 * HOUR
    client = _Client(db, guarded=False)
    _run(world, client, items=_episodes([5]))
    assert [g[1] for g in client.grabs] == ["Shogun.2024.S01E05.1080p.WEB-NTb"]


def test_the_grab_itself_refuses_a_release_already_grabbed(world):
    """the backstop every grab path goes through (RSS, a manual search)"""
    db = world["db"]
    item = _episodes([5])[0]
    acq_guard.record_grab(db, ["episode:%d:1:5" % SHOW], _cand("Shogun.S01E05.1080p.WEB-FLUX"), auto=False)
    held = vpw.guard_grab(db, dict(item, _manual=True), _cand("shogun s01e05 1080p web flux"), "episode")
    assert held and held["skip"]
    assert vpw.guard_grab(db, dict(item, _manual=True), _cand("Shogun.S01E05.2160p.WEB-FLUX"), "episode") is None


def test_the_budget_stops_a_wish_with_a_bell(world):
    db, clock = world["db"], world["clock"]
    key = "episode:%d:1:5" % SHOW
    item = _episodes([5])[0]
    for n in range(acq_guard.WISH_ATTEMPT_BUDGET):
        acq_guard.record_grab(db, [key], _cand("Rel.%d" % n), auto=True)
        clock[0] += 200 * HOUR
    held = vpw.guard_grab(db, item, _cand("Rel.new"), "episode")
    assert held and held["stop"] and "Stopped after 5 downloads" in held["error"]
    assert [e for e, _ in world["bells"]] == ["video_wish_stopped"]
    # it stays stopped (one bell) until a person searches it
    assert vpw.guard_grab(db, item, _cand("Rel.new"), "episode")["stop"]
    assert len(world["bells"]) == 1
    assert vpw.guard_grab(db, dict(item, _user_initiated=True), _cand("Rel.new"), "episode") is None


def test_the_backoff_doubles(world):
    assert [acq_guard.grab_delay_hours(n) for n in range(0, 9)] == [0, 2, 4, 8, 16, 32, 64, 128, 168]
    db, clock = world["db"], world["clock"]
    key = "episode:%d:1:5" % SHOW
    acq_guard.record_grab(db, [key], _cand("A"), auto=True)
    acq_guard.record_grab(db, [key], _cand("B"), auto=True)
    clock[0] += 3.9 * HOUR
    assert acq_guard.gate(db, [key])["wait"]
    clock[0] += 0.2 * HOUR
    assert acq_guard.gate(db, [key]) is None
    # a person's search skips the wait, never the stop
    clock[0] -= 0.2 * HOUR
    assert acq_guard.gate(db, [key], backoff=False) is None


def test_the_backoff_survives_a_restart(world, tmp_path):
    db = world["db"]
    key = "episode:%d:1:5" % SHOW
    acq_guard.record_grab(db, [key], _cand("A"), auto=True)
    reopened = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    assert acq_guard.gate(reopened, [key])["wait"]
    assert acq_guard.ref_blocked(acq_guard.blocked_entries(reopened, [key]), _cand("A"))


def _grab_times(db):
    conn = db.connect()
    try:
        return [r["at"] for r in conn.execute("SELECT at FROM video_grab_log ORDER BY at").fetchall()]
    finally:
        conn.close()


# ── the breaker ─────────────────────────────────────────────────────────

def test_the_breaker_pauses_automatic_grabs_with_a_bell(world):
    db, clock = world["db"], world["clock"]
    for n in range(acq_guard.BREAKER_MAX_GRABS):
        acq_guard.record_grab(db, ["movie:%d" % n], _cand("M.%d" % n), auto=True)
        clock[0] += 60
    item = {"tmdb_id": 999, "title": "Next"}
    held = vpw.guard_grab(db, item, _cand("Next.2024"), "movie")
    assert held and held["paused"]
    assert [e for e, _ in world["bells"]] == ["video_downloads_paused"]
    # the drain doesn't even search while paused
    assert vpw.WishGuard(lambda: db).hold(item, "movie")["paused"]
    # a person's grab isn't held
    assert vpw.guard_grab(db, dict(item, _manual=True), _cand("Next.2024"), "movie") is None
    acq_guard.resume(db)
    assert vpw.WishGuard(lambda: db).hold(item, "movie") is None


def test_the_breaker_lets_go_on_its_own(world):
    db, clock = world["db"], world["clock"]
    acq_guard.trip_breaker(db, 25)
    assert acq_guard.breaker_state(db)
    clock[0] += acq_guard.BREAKER_PAUSE_HOURS * HOUR + 1
    assert acq_guard.breaker_state(db) is None


def test_manual_grabs_dont_count_toward_the_breaker(world):
    db = world["db"]
    for n in range(acq_guard.BREAKER_MAX_GRABS + 5):
        acq_guard.record_grab(db, ["movie:%d" % n], _cand("M.%d" % n), auto=False)
    assert acq_guard.breaker_check(db) is None


# ── in flight ───────────────────────────────────────────────────────────

def test_an_episode_is_in_flight_while_its_season_pack_downloads():
    active = vpw.active_download_keys([{"kind": "show", "media_id": str(SHOW),
                                        "search_ctx": json.dumps({"season": 1, "episode": None})}])
    assert vpw.in_flight(_episodes([3])[0], "episode", active)
    assert not vpw.in_flight(dict(_episodes([3])[0], season_number=2), "episode", active)


def test_a_context_reject_is_not_parked(world):
    """an import_failed row for a wrong episode or a sample isn't parked: the
    episode is still searched (another release may be right)"""
    db = world["db"]
    db.add_video_download({"kind": "episode", "title": "Shogun", "status": "import_failed",
                           "source": "torrent", "media_id": str(SHOW), "media_source": "tmdb",
                           "search_ctx": json.dumps({"season": 1, "episode": 4}),
                           "filename": "x", "release_title": "x", "candidates": "[]",
                           "tried_files": "[]", "tried_queries": "[]"})
    assert acq_guard.parked_keys(db) == set()


def test_a_soulseek_row_isnt_parked(world):
    db = world["db"]
    dl_id = db.add_video_download({"kind": "episode", "title": "Shogun", "status": "downloading",
                                   "source": "soulseek", "media_id": str(SHOW), "media_source": "tmdb",
                                   "search_ctx": json.dumps({"season": 1, "episode": 4}),
                                   "username": "u", "filename": "f", "candidates": "[]",
                                   "tried_files": "[]", "tried_queries": "[]"})
    assert not monitor._park_for_import(db, db.get_video_download(dl_id), "not found")


def test_a_landed_download_clears_its_attempts(world):
    db = world["db"]
    keys = ["episode:%d:1:%d" % (SHOW, e) for e in (1, 2)]
    acq_guard.record_grab(db, keys, _cand("Pack"), auto=True)
    acq_guard.clear_landed(db, ["season:%d:1" % SHOW])
    assert acq_guard.gate(db, keys) is None
    assert acq_guard.blocked_entries(db, keys) == set()


# ── auto search off ─────────────────────────────────────────────────────

def test_the_next_release_retry_respects_manual_search_only(world):
    from core.video import libraries
    db = world["db"]
    main = next(lib for lib in libraries.list_libraries(db, "show") if lib["builtin"] == "main")
    libraries.update_library(db, main["id"], {"auto_search": False})
    dl_id = db.add_video_download({"kind": "episode", "title": "Shogun", "status": "downloading",
                                   "source": "torrent", "media_id": str(SHOW), "media_source": "tmdb",
                                   "search_ctx": json.dumps({"season": 1, "episode": 4}),
                                   "username": "Prowlarr", "filename": "Shogun.S01E04",
                                   "release_title": "Shogun.S01E04", "candidates": "[]",
                                   "tried_files": "[]", "tried_queries": "[]"})
    plan = monitor._next_release_plan(db, db.get_video_download(dl_id), "stalled")
    assert plan and "gave_up" in plan and "only when you ask" in plan["gave_up"]
    libraries.update_library(db, main["id"], {"auto_search": True})
    assert monitor._next_release_plan(db, db.get_video_download(dl_id), "stalled") == {"retry": True}


# ── a refused grab is not a grab ─────────────────────────────────────────

def test_a_refused_manual_grab_is_not_counted(monkeypatch):
    import core.video.wishlist_search as ws
    monkeypatch.setattr(vpw, "_default_search", lambda it, mt: [_cand("A.2024")])
    monkeypatch.setattr(vpw, "grab_target_dir", lambda it, mt, t: "/movies")
    monkeypatch.setattr(vpw, "_default_enqueue", lambda *a: {"ok": False, "error": "client said no"})
    budget = ws._Budget(3)
    assert ws._one({"tmdb_id": 1, "title": "A"}, "movie", "/movies", budget=budget) is False
    assert budget.used == 0


# ── qBittorrent's pending answer ─────────────────────────────────────────

class _Resp:
    def __init__(self, text="Ok.", ok=True, status=200, payload=None):
        self.text, self.ok, self.status_code = text, ok, status
        self._payload = payload

    def json(self):
        if self._payload is not None:
            return self._payload
        return json.loads(self.text)


_PENDING = '{"added_torrent_ids":[],"failure_count":0,"pending_count":1,"success_count":0}'


def _qbit(monkeypatch, add_answer, appears_after=1):
    """an adapter whose qBittorrent takes the add and makes the torrent
    ``appears_after`` hash reads later, tagged the way the add asked"""
    from core.torrent_clients import qbittorrent as qb
    monkeypatch.setattr(qb, "ADD_POLL_SECONDS", 0)
    a = qb.QBittorrentAdapter()
    state = {"tag": None, "reads": 0, "calls": []}

    def _call(method, path, **kw):
        state["calls"].append(path)
        if path.endswith("/torrents/add"):
            state["tag"] = (kw.get("data") or {}).get("tags")
            return add_answer() if callable(add_answer) else add_answer
        if path.endswith("/torrents/info"):
            params = kw.get("params") or {}
            state["reads"] += 1
            made = state["tag"] and state["reads"] > appears_after
            rows = [{"hash": "aaa"}]
            if made:
                rows.append({"hash": "NEWHASH", "tags": state["tag"]})
            if params.get("tag"):
                rows = [r for r in rows if params["tag"] in str(r.get("tags") or "")]
            return _Resp(payload=rows)
        return _Resp()

    a._call = _call
    a._state = state
    return a


def test_a_pending_add_is_accepted_and_its_hash_found(monkeypatch):
    a = _qbit(monkeypatch, _Resp(text=_PENDING))
    got = a._add_torrent_sync("http://host.docker.internal:9696/4/download", "tv", None)
    assert got == "newhash"
    assert a._state["tag"].startswith("soulsync-")
    assert "/api/v2/torrents/removeTags" in a._state["calls"], "the add's tag comes off again"


def test_a_pending_add_that_takes_longer_is_tracked_by_its_tag(monkeypatch):
    from core.torrent_clients import qbittorrent as qb
    monkeypatch.setattr(qb, "ADD_PENDING_WAIT", 0)
    a = _qbit(monkeypatch, _Resp(text=_PENDING), appears_after=10)
    got = a._add_torrent_sync("http://prowlarr/4/download", "tv", None)
    assert got and got.startswith("tag:soulsync-"), got
    assert isinstance(got, qb.PendingRef)
    # later, the torrent shows up: every call that takes a ref finds it
    a._state["reads"] = 100
    assert a._hash_for(got) == "newhash"


def test_an_add_with_no_answer_is_not_a_refusal(monkeypatch):
    a = _qbit(monkeypatch, None)
    assert a._add_torrent_sync("http://prowlarr/4/download", "tv", None) == "newhash"


def test_a_real_refusal_still_refuses(monkeypatch):
    refused = '{"added_torrent_ids":[],"failure_count":1,"pending_count":0,"success_count":0}'
    a = _qbit(monkeypatch, _Resp(text=refused))
    assert a._add_torrent_sync("http://prowlarr/4/download", "tv", None) is None
    a = _qbit(monkeypatch, _Resp(text="Fails."))
    assert a._add_torrent_sync("http://prowlarr/4/download", "tv", None) is None


def test_the_grab_reports_a_pending_add_as_accepted(monkeypatch):
    from core.torrent_clients import qbittorrent as qb
    import core.torrent_clients as tc
    import core.torrent_clients.base as base

    class _Adapter:
        def is_configured(self):
            return True

    async def smart(*a, **k):
        return qb.PendingRef("tag:soulsync-abc")

    monkeypatch.setattr(tc, "get_adapter_for_client", lambda cid=None: _Adapter())
    monkeypatch.setattr(base, "add_torrent_smart", smart)
    from core.video.client_grab import grab_torrent
    res = grab_torrent("http://prowlarr/4/download", category="tv")
    assert res["ok"] and res["ref"] == "tag:soulsync-abc"


def test_the_monitor_swaps_a_pending_ref_for_the_hash(monkeypatch):
    import core.video.client_download as cd
    monkeypatch.setattr(cd, "resolve_pending_ref", lambda dl: "newhash")
    seen = {}

    def process(dl, **kw):
        seen["ref"] = dl["client_ref"]
        return {"status": "downloading", "progress": 5.0}

    monkeypatch.setattr(cd, "process_client_download", process)
    patch = cd.process_active_client_download({"source": "torrent", "client_ref": "tag:soulsync-abc"})
    assert seen["ref"] == "newhash" and patch["client_ref"] == "newhash"


def test_a_pending_torrent_gets_the_new_job_grace():
    assert monitor._grace_key({"id": 1, "source": "torrent", "client_ref": "tag:soulsync-abc"})
    assert monitor._grace_key({"id": 1, "source": "torrent", "client_ref": "abcdef"}) is None


# ── the disk guard counts what's still coming ────────────────────────────

def test_in_flight_counts_what_is_left_to_download():
    rows = [{"status": "downloading", "source": "torrent", "size_bytes": 40 * 1024 ** 3, "progress": 25},
            {"status": "queued", "source": "usenet", "size_bytes": 10 * 1024 ** 3, "progress": 0},
            {"status": "import_failed", "source": "torrent", "size_bytes": 99 * 1024 ** 3},
            {"status": "downloading", "source": "youtube", "size_bytes": 5 * 1024 ** 3}]
    assert disk_guard.in_flight_gb(rows) == pytest.approx(40.0)


def test_the_disk_guard_refuses_when_in_flight_downloads_use_the_room(monkeypatch):
    monkeypatch.setattr(disk_guard, "free_gb", lambda p: 100.0)
    monkeypatch.setattr(disk_guard, "_same_volume", lambda a, b: True)
    settings = {"min_free_disk_gb": 50}
    assert disk_guard.check_room("/tv", settings)["ok"]
    res = disk_guard.check_room("/tv", settings, needed_gb=2, in_flight_gb=60)
    assert not res["ok"]
    assert "still downloading" in disk_guard.shortfall_message(res, "/tv")
    assert disk_guard.check_room("/tv", settings, needed_gb=2, in_flight_gb=40)["ok"]


def test_the_floor_off_still_turns_the_whole_guard_off(monkeypatch):
    monkeypatch.setattr(disk_guard, "free_gb", lambda p: 30.0)
    assert disk_guard.check_room("/tv", {}, needed_gb=40, in_flight_gb=10)["ok"]


# ── the monitor parks it at the timeout ──────────────────────────────────

def test_the_monitor_parks_a_finished_download_it_cant_find(world, monkeypatch):
    """the stall at completion, through the monitor's own tick: before, this
    failed the row and re-wished its episodes"""
    import time as _time

    import core.video.client_download as cd
    db = world["db"]
    ago = _time.strftime("%Y-%m-%d %H:%M:%S", _time.gmtime(_time.time() - 31 * 60))
    dl_id = db.add_video_download({
        "kind": "show", "title": "Shogun", "status": "downloading", "source": "torrent",
        "username": "Prowlarr", "filename": "Shogun.2024.S01.1080p.WEB-DL",
        "release_title": "Shogun.2024.S01.1080p.WEB-DL", "media_id": str(SHOW),
        "media_source": "tmdb", "search_ctx": json.dumps({"scope": "season", "season": 1, "episode": None}),
        "client_ref": "hash0", "candidates": "[]", "tried_files": "[]", "tried_queries": "[]"})
    db.update_video_download(dl_id, progress=100.0, progress_at=ago)
    failed = []
    monkeypatch.setattr(monitor, "_make_organizer", lambda db: None)
    monkeypatch.setattr(monitor, "_make_pack_importer", lambda db, organizer: None)
    monkeypatch.setattr(monitor, "_misses", {})
    monkeypatch.setattr(monitor, "_fail_or_retry", lambda db, dl, err, **kw: failed.append(err))
    monkeypatch.setattr(cd, "process_active_client_download",
                        lambda dl, organizer=None, import_pack=None: {"progress": 100.0})
    monitor._tick(db)
    row = db.get_video_download(dl_id)
    assert failed == [] and row["status"] == "import_failed", (failed, row["status"])
    assert acq_guard.parked_keys(db) == {("season", str(SHOW), 1)}


def test_one_release_is_the_same_whichever_way_its_hash_is_written():
    """a magnet with a base32 hash wasn't recognised as the release already tried"""
    import base64
    raw = bytes.fromhex("d880c485f7655d4122619a9a8fe6a82f0044fe1e")
    base32 = base64.b32encode(raw).decode()
    want = "hash:" + raw.hex()
    for cand in ({"info_hash": raw.hex().upper()}, {"info_hash": base32}, {"magnet_uri": f"magnet:?xt=urn:btih:{base32}&dn=x"},
                 {"download_url": f"magnet:?xt=urn:btih:{raw.hex()}"}):
        assert acq_guard.ref_entries({"source": "torrent", **cand}) == [want]
    # an indexer's own id is kept as it is
    assert acq_guard.ref_entries({"source": "torrent", "info_hash": "ABC123"}) == ["hash:abc123"]
