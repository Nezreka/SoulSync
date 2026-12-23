"""YouTube downloads that ran twice at once (Dec 17, Boulder's server).

The health tile said "175 recent YouTube failure(s), mostly postprocess: ... a
missing or broken ffmpeg". ffmpeg was fine. Two SoulSync processes were running
on one database, and each one's orphan reaper took the other's RUNNING rows back
to 'queued' (its in-memory "live workers" set can't see another process), then
claimed them again. Two yt-dlp runs wrote the same names on the NAS share:
row 15527 (qP7Xz47XyBs) failed with WinError 32 on its .part/.temp.mp4 renames
and twice with "Conversion failed!" a second apart. Every retry also added a new
row, so one video had 10 failed rows.

Pinned here:
* the claim is one conditional UPDATE: two claimers (two db handles = two
  processes) never both get a row, and a video with a running row is skipped;
* the reaper only takes back a row whose heartbeat went quiet;
* enqueue keeps one row per video and reuses a failed one (attempts + 1);
* the duplicate rows fold down and the collision failures get ONE retry;
* yt-dlp builds in a local work folder and only the finished file + sidecars
  move to the library;
* the classifier calls a file-in-use failure what it is, and only blames ffmpeg
  when ffmpeg is actually missing or broken.
"""

from __future__ import annotations

import errno
import json
import os
import threading

import pytest

import core.video.youtube_download as ytd
from core import ffmpeg_probe
from core import youtube_errors as ye
from core.video.youtube_quality import default_profile
from database.video_database import VideoDatabase

WINERR_PART = ("\x1b[0;31mERROR:\x1b[0m Unable to rename file: [WinError 32] The process cannot "
               "access the file because it is being used by another process: "
               "'\\\\nas\\share\\youtube\\GMM - s2026e1217 - Gadgets.f313.webm.part' -> "
               "'\\\\nas\\share\\youtube\\GMM - s2026e1217 - Gadgets.f313.webm'. Giving up after 3 retries")
WINERR_TEMP = ("[WinError 32] The process cannot access the file because it is being used by "
               "another process: 'x.temp.mp4' -> 'x.mp4'")
CONVERSION = "\x1b[0;31mERROR:\x1b[0m Postprocessing: Conversion failed!"


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _row(db, media_id, status="queued", **kw):
    rec = {"kind": "youtube", "source": "youtube", "media_source": "youtube",
           "media_id": media_id, "title": media_id, "status": status}
    extra = {k: kw.pop(k) for k in list(kw) if k not in db._DL_FIELDS}   # error, import_phase...
    rec.update(kw)
    rid = db.add_video_download(rec)
    if extra:
        _set(db, rid, **extra)
    return rid


def _set(db, dl_id, **cols):
    conn = db._get_connection()
    try:
        conn.execute("UPDATE video_downloads SET " + ", ".join(k + " = ?" for k in cols) +
                     " WHERE id = ?", (*cols.values(), dl_id))
        conn.commit()
    finally:
        conn.close()


def _status(db, dl_id):
    r = db.get_video_download(dl_id)
    return r["status"] if r else None


# ── 1. one worker per row, one running row per video ──────────────────────────
def test_two_processes_claiming_the_same_row_only_one_gets_it(db):
    """Two db handles on one file are two processes. Both race for the single
    queued row through a barrier; exactly one may win."""
    rid = _row(db, "qP7Xz47XyBs")
    other = VideoDatabase(database_path=str(db.database_path))
    barrier = threading.Barrier(2)
    got = []

    def claim(handle):
        barrier.wait()
        got.append(handle.claim_next_youtube_queued())

    ts = [threading.Thread(target=claim, args=(h,)) for h in (db, other)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    won = [g for g in got if g]
    assert len(got) == 2 and len(won) == 1
    assert won[0]["id"] == rid and won[0]["status"] == "downloading"


def test_claim_skips_a_video_that_is_already_running(db):
    """Two rows for one video must never run at once: they write the same names."""
    running = _row(db, "vidA", status="downloading")
    dup = _row(db, "vidA")
    other = _row(db, "vidB")
    first = db.claim_next_youtube_queued()
    assert first["id"] == other                     # vidA's queued row is skipped
    assert db.claim_next_youtube_queued() is None   # and stays skipped while vidA runs
    _set(db, running, status="completed")
    assert db.claim_next_youtube_queued()["id"] == dup


def test_reaper_leaves_a_row_another_process_is_running(db):
    """The bug itself: process B's reaper saw process A's running row (not in B's
    in-memory set) and took it back. A fresh heartbeat now protects it."""
    rid = _row(db, "qP7Xz47XyBs")
    assert db.claim_next_youtube_queued()["id"] == rid      # "process A" runs it
    ytd._active_worker_ids.discard(rid)                     # "process B" knows nothing of it
    assert ytd.requeue_orphaned_youtube(lambda: db) == 0
    assert _status(db, rid) == "downloading"
    assert db.claim_next_youtube_queued() is None           # nobody can claim it a second time


def test_reaper_takes_back_a_row_whose_heartbeat_went_quiet(db):
    """A restart still recovers: once nothing has touched the row for the lease."""
    rid = _row(db, "v1", status="importing", import_phase="merging")
    _set(db, rid, updated_at="2000-01-01 00:00:00")
    assert ytd.requeue_orphaned_youtube(lambda: db) == 1
    row = db.get_video_download(rid)
    assert row["status"] == "queued" and row["import_phase"] is None


def test_a_live_worker_in_this_process_is_never_reaped(db):
    rid = _row(db, "v1", status="downloading")
    _set(db, rid, updated_at="2000-01-01 00:00:00")
    ytd._active_worker_ids.add(rid)
    try:
        assert ytd.requeue_orphaned_youtube(lambda: db) == 0
    finally:
        ytd._active_worker_ids.discard(rid)
    assert _status(db, rid) == "downloading"


def test_heartbeat_keeps_an_in_flight_row_fresh_and_ignores_final_rows(db):
    rid = _row(db, "v1", status="downloading")
    done = _row(db, "v2", status="failed")
    for r in (rid, done):
        _set(db, r, updated_at="2000-01-01 00:00:00")
    beat = ytd._Heartbeat(lambda: db.touch_youtube_download(rid), every=0.01).start()
    try:
        for _ in range(200):
            if db.get_video_download(rid)["updated_at"] != "2000-01-01 00:00:00":
                break
            threading.Event().wait(0.01)
    finally:
        beat.stop()
    assert db.get_video_download(rid)["updated_at"] != "2000-01-01 00:00:00"
    assert not db.touch_youtube_download(done)
    assert db.get_video_download(done)["updated_at"] == "2000-01-01 00:00:00"
    # a fresh beat is exactly what the reaper respects
    assert not db.requeue_stale_youtube_download(rid, ytd._LEASE_S)


def test_a_second_row_for_a_running_video_goes_back_to_the_queue(db, monkeypatch):
    """In-process backstop: if a worker is handed a row for a video this process
    is already downloading, yt-dlp is never started for it."""
    rid = _row(db, "vidA", status="downloading")
    monkeypatch.setattr(ytd, "process_youtube_download",
                        lambda *a, **k: pytest.fail("a second yt-dlp run for one video"))
    monkeypatch.setattr(ytd, "start_next_queued", lambda provider: None)
    assert ytd._take_media("vidA")
    try:
        ytd.run_youtube_download(rid, lambda: db)
    finally:
        ytd._drop_media("vidA")
    assert _status(db, rid) == "queued"
    assert rid not in ytd._active_worker_ids


# ── 2. one row per video ──────────────────────────────────────────────────────
def _enqueue(db, vid, **kw):
    rec = {"kind": "youtube", "source": "youtube", "media_source": "youtube",
           "title": vid, "media_id": vid, "target_dir": "/yt", "status": "queued",
           "search_ctx": json.dumps({"channel": "Chan"})}
    rec.update(kw)
    return db.enqueue_youtube_download(rec)


def _rows(db, vid):
    conn = db._get_connection()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM video_downloads WHERE media_id=? ORDER BY id", (vid,))]
    finally:
        conn.close()


def test_a_duplicate_enqueue_returns_the_live_row(db):
    a = _enqueue(db, "ZGkzy1MMHFM")
    assert _enqueue(db, "ZGkzy1MMHFM") == a
    _set(db, a, status="downloading")
    assert _enqueue(db, "ZGkzy1MMHFM") == a
    assert len(_rows(db, "ZGkzy1MMHFM")) == 1


def test_a_retry_reuses_the_failed_row_and_counts_the_attempt(db):
    a = _enqueue(db, "AjXd2ZRRENQ")
    _set(db, a, status="failed", error="boom", completed_at="2026-12-17T00:00:00+00:00",
         progress=100)
    b = _enqueue(db, "AjXd2ZRRENQ", title="New title")
    assert b == a
    rows = _rows(db, "AjXd2ZRRENQ")
    assert len(rows) == 1
    r = rows[0]
    assert r["status"] == "queued" and r["error"] is None and r["completed_at"] is None
    assert r["progress"] == 0 and r["attempts"] == 1 and r["title"] == "New title"
    _set(db, a, status="failed")
    _enqueue(db, "AjXd2ZRRENQ")
    assert _rows(db, "AjXd2ZRRENQ")[0]["attempts"] == 2


def test_a_completed_row_is_never_reused(db):
    a = _enqueue(db, "W5okxecm54w")
    _set(db, a, status="completed", dest_path="/yt/x.mp4")
    b = _enqueue(db, "W5okxecm54w")
    assert b != a
    assert db.get_video_download(a)["status"] == "completed"


def test_reusing_a_row_keeps_every_failure_in_the_strike_count(db):
    """History is keyed (download_id, outcome, dest_path); reused ids must not
    swallow the second failure, or the retry backoff would forget attempts."""
    a = _enqueue(db, "v9")
    for _ in range(2):
        _set(db, a, status="failed")
        db.record_download_history({**db.get_video_download(a), "status": "failed",
                                    "error": "Connection reset by peer"})
        _enqueue(db, "v9")
    assert db.youtube_retry_state()["v9"]["attempts"] == 2


def test_the_drain_and_download_now_enqueue_through_the_one_row_path(db, monkeypatch):
    """Seam: the handler's _default_enqueue (used by the drain, download-now and
    download-all) must go through enqueue_youtube_download."""
    import api.video as videoapi
    import core.video.disk_guard as disk_guard
    import core.video.sources as sources
    from core.automation.handlers import video_process_youtube_wishlist as h
    monkeypatch.setattr(videoapi, "_video_db", db)
    monkeypatch.setattr(disk_guard, "check_room", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(sources, "resolve_video_server", lambda *a, **k: None)
    video = {"video_id": "dupe1", "video_title": "T", "channel_id": "UC1",
             "channel_title": "Chan", "published_at": "2026-12-01"}
    a = h._default_enqueue(video, "/yt")
    _set(db, a, status="failed")
    assert h._default_enqueue(video, "/yt") == a
    assert len(_rows(db, "dupe1")) == 1


# ── cleanup + one retry ───────────────────────────────────────────────────────
def test_collapse_keeps_one_row_per_video_and_never_touches_completed(db):
    f1 = _row(db, "v1", status="failed")
    f2 = _row(db, "v1", status="failed")
    q1 = _row(db, "v1", status="queued")
    run = _row(db, "v2", status="downloading")
    _row(db, "v2", status="failed")
    _row(db, "v2", status="queued")
    done = _row(db, "v3", status="completed")
    f3 = _row(db, "v3", status="failed")
    solo = _row(db, "v4", status="failed")
    n = db.collapse_duplicate_youtube_rows()
    assert n == 4
    assert [r["id"] for r in _rows(db, "v1")] == [q1]
    assert [r["id"] for r in _rows(db, "v2")] == [run]
    assert [r["id"] for r in _rows(db, "v3")] == [done, f3]
    assert [r["id"] for r in _rows(db, "v4")] == [solo]
    assert db.collapse_duplicate_youtube_rows() == 0      # idempotent
    assert f1 not in [r["id"] for r in _rows(db, "v1")] and f2 != q1


def test_collision_failures_get_exactly_one_retry(db):
    old_msg = _row(db, "a", status="failed", error=ye.OLD_POSTPROCESS_REASON)
    winerr = _row(db, "b", status="failed", error=ye.human_reason(WINERR_TEMP))
    conv = _row(db, "c", status="failed", error=CONVERSION)
    gone = _row(db, "d", status="failed", error="Private video")
    stale = _row(db, "e", status="failed", error=ye.OLD_POSTPROCESS_REASON)
    landed = _row(db, "f", status="failed", error=ye.OLD_POSTPROCESS_REASON)
    for r in (old_msg, winerr, conv, gone, landed):
        _set(db, r, completed_at="2099-01-01T00:00:00+00:00")
    _set(db, stale, completed_at="2000-01-01T00:00:00+00:00", updated_at="2000-01-01 00:00:00")
    db.record_download_history({"id": 999, "kind": "youtube", "source": "youtube",
                                "media_id": "f", "status": "completed", "dest_path": "/x.mp4"})

    collapsed, retried = ytd.collapse_and_retry(db)
    assert (collapsed, retried) == (0, 3)
    assert [_status(db, r) for r in (old_msg, winerr, conv)] == ["queued"] * 3
    assert [_status(db, r) for r in (gone, stale, landed)] == ["failed"] * 3

    # bounded: fail them again, and the next start does NOT retry them a second time
    for r in (old_msg, winerr, conv):
        _set(db, r, status="failed", completed_at="2099-01-01T00:00:00+00:00",
             error=ye.OLD_POSTPROCESS_REASON)
    assert ytd.collapse_and_retry(db) == (0, 0)


# ── 3. build locally, move the finished file ─────────────────────────────────
class _FakeYDL:
    """Does what yt-dlp does on disk: .part → rename, .temp.mp4 → rename, then a
    thumbnail + info json next to the video."""
    seen_dirs: list = []
    fail_with = None

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=True):
        home = self.opts["paths"]["home"]
        stem = self.opts["outtmpl"][: -len(".%(ext)s")]
        _FakeYDL.seen_dirs.append(home)
        base = os.path.join(home, stem)
        with open(base + ".f313.webm.part", "wb") as f:
            f.write(b"v" * 1000)
        os.replace(base + ".f313.webm.part", base + ".f313.webm")
        if _FakeYDL.fail_with:
            raise RuntimeError(_FakeYDL.fail_with)
        with open(base + ".temp.mp4", "wb") as f:
            f.write(_good_mp4(2000))       # a whole mp4: the pre-filing check passes it
        os.remove(base + ".f313.webm")
        os.replace(base + ".temp.mp4", base + ".mp4")
        with open(base + ".jpg", "wb") as f:
            f.write(b"jpg")
        with open(base + ".info.json", "w", encoding="utf-8") as f:
            json.dump({"description": "d", "duration": 600}, f)
        return {"title": "Ranking The Weirdest Office Gadgets", "upload_date": "20261217"}


@pytest.fixture()
def wired(db, tmp_path, monkeypatch):
    """run_youtube_download with every outside channel cut: fake yt-dlp, a temp
    scratch drive, a fake NAS staging folder, no pacing, no network art, no pump."""
    import types

    import core.settings as settings_mod
    import core.video.disk_guard as disk_guard
    import core.video.youtube as yt_mod
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    nas_stage = tmp_path / "nas" / "Downloaded"
    lib = tmp_path / "lib"
    db.set_setting("youtube_path", str(lib))
    _FakeYDL.seen_dirs, _FakeYDL.fail_with = [], None
    monkeypatch.setattr(ytd, "yt_dlp", types.SimpleNamespace(YoutubeDL=_FakeYDL))
    monkeypatch.setattr(ytd, "_pace", lambda delay: None)
    monkeypatch.setattr(ytd, "_ensure_channel_assets", lambda *a, **k: None)
    monkeypatch.setattr(ytd, "_publish_event", lambda *a, **k: None)
    monkeypatch.setattr(ytd, "start_next_queued", lambda provider: None)
    monkeypatch.setattr(disk_guard, "scratch_dir", lambda: str(scratch))
    monkeypatch.setattr(disk_guard, "free_gb", lambda p: 100.0)
    monkeypatch.setattr(yt_mod, "_cookie_opts", lambda: None)
    monkeypatch.setattr(settings_mod.config_manager, "get",
                        lambda k, d=None: str(nas_stage) if k == "soulseek.download_path" else d)
    monkeypatch.setattr(ffmpeg_probe, "ffmpeg_works", lambda **k: True)
    rid = _row(db, "qP7Xz47XyBs", target_dir=str(lib), search_ctx=json.dumps(
        {"channel": "Good Mythical MORE", "video_title": "Ranking The Weirdest Office Gadgets",
         "published_at": "2026-12-17"}))
    assert db.claim_next_youtube_queued()["id"] == rid
    return {"db": db, "rid": rid, "scratch": scratch, "nas": nas_stage, "lib": lib}


def test_yt_dlp_builds_in_the_local_work_folder_and_only_the_result_moves(wired):
    db, rid = wired["db"], wired["rid"]
    ytd.run_youtube_download(rid, lambda: db)

    work = os.path.join(str(wired["scratch"]), "soulsync-youtube", str(rid))
    assert _FakeYDL.seen_dirs == [work]                   # renames happened on local temp
    row = db.get_video_download(rid)
    assert row["status"] == "completed", row["error"]
    dest = row["dest_path"]
    assert dest.startswith(str(wired["lib"])) and os.path.isfile(dest)
    with open(dest, "rb") as f:
        assert f.read() == _good_mp4(2000)
    stem = os.path.splitext(dest)[0]
    assert os.path.isfile(stem + ".jpg") and os.path.isfile(stem + ".nfo")   # sidecars moved too
    assert not os.path.exists(work)                       # work folder cleared
    assert not os.path.exists(str(wired["nas"]))          # the NAS staging folder is not used
    assert not [p for p in os.listdir(os.path.dirname(dest)) if p.endswith((".part", ".temp.mp4"))]
    assert rid not in ytd._active_worker_ids and "qP7Xz47XyBs" not in ytd._running_media


def test_a_file_in_use_failure_is_named_honestly_and_the_work_folder_cleared(wired):
    db, rid = wired["db"], wired["rid"]
    _FakeYDL.fail_with = WINERR_PART
    ytd.run_youtube_download(rid, lambda: db)
    row = db.get_video_download(rid)
    assert row["status"] == "failed"
    assert "another program had its file open" in row["error"]
    assert "ffmpeg" not in row["error"].replace("Not an ffmpeg problem", "")
    assert not os.path.exists(os.path.join(str(wired["scratch"]), "soulsync-youtube", str(rid)))


def test_a_short_scratch_drive_falls_back_to_the_old_folder(tmp_path):
    d, local = ytd.local_work_dir(5, "/nas/youtube", scratch=str(tmp_path), free_gb=lambda p: 1.0)
    assert (d, local) == ("/nas/youtube", False)
    d, local = ytd.local_work_dir(5, "/nas/youtube", scratch=str(tmp_path), free_gb=lambda p: 50.0)
    assert local and d == os.path.join(str(tmp_path), "soulsync-youtube", "5") and os.path.isdir(d)


def test_clear_work_dir_only_removes_its_own_folders(tmp_path):
    mine = tmp_path / "soulsync-youtube" / "7"
    mine.mkdir(parents=True)
    theirs = tmp_path / "Downloaded" / "youtube"
    theirs.mkdir(parents=True)
    ytd._clear_work_dir(str(theirs))
    ytd._clear_work_dir(None)
    assert theirs.is_dir()
    ytd._clear_work_dir(str(mine))
    assert not mine.exists()


def test_the_library_rename_waits_out_a_briefly_held_file(tmp_path, monkeypatch):
    calls, waits = [], []
    real = os.replace

    def flaky(a, b):
        calls.append(a)
        if len(calls) < 3:
            raise OSError(errno.EBUSY, "Device or resource busy")
        return real(a, b)

    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")
    monkeypatch.setattr(ytd.os, "replace", flaky)
    ytd._replace(str(src), str(tmp_path / "b.mp4"), sleep=waits.append)
    assert (tmp_path / "b.mp4").read_bytes() == b"x" and len(waits) == 2

    def denied(a, b):
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(ytd.os, "replace", denied)
    with pytest.raises(PermissionError):
        ytd._replace("a", "b", sleep=lambda s: pytest.fail("a real error is not retried"))


# ── 4. honest classification ──────────────────────────────────────────────────
@pytest.mark.parametrize("text", [WINERR_PART, WINERR_TEMP,
                                  "[Errno 16] Device or resource busy: 'x.part'",
                                  "sharing violation on x.mp4"])
def test_file_in_use_is_its_own_kind(text):
    assert ye.classify(text) == ye.FILE_IN_USE
    reason = ye.human_reason(text)
    assert "another program" in reason and "missing or broken" not in reason
    assert ye.failure_weight(text, max_fail=3) == 0       # says nothing about the video
    assert not ye.needs_user_action(text)


def test_a_failed_ffmpeg_step_only_blames_ffmpeg_when_ffmpeg_is_broken():
    ok = ye.human_reason(CONVERSION, ffmpeg_ok=True)
    assert "installed and working" in ok and "missing or broken" not in ok
    assert "missing" in ye.human_reason(CONVERSION, ffmpeg_ok=False)
    assert ye.human_reason(CONVERSION) == ye.OLD_POSTPROCESS_REASON     # unknown: unchanged
    assert ye.needs_user_action(CONVERSION, ffmpeg_ok=True) is False
    assert ye.needs_user_action(CONVERSION, ffmpeg_ok=False) is True


def test_the_summary_of_175_merge_failures_does_not_send_you_to_fix_a_working_ffmpeg():
    errors = [CONVERSION] * 150 + [WINERR_TEMP] * 25
    s = ye.failure_summary(errors, ffmpeg_ok=True)
    assert "missing or broken" not in s["reason"] and not s["needs_user_action"]
    s = ye.failure_summary(errors, ffmpeg_ok=False)
    assert s["dominant"] == ye.POSTPROCESS and s["needs_user_action"]


def test_health_tile_asks_the_probe_before_blaming_ffmpeg(db, monkeypatch):
    from core.video.health import collect
    # hermetic, same stubs as tests/video/test_video_health.py
    monkeypatch.setattr("core.ytdlp_update.installed_version", lambda importer=None: "2026.12.14")
    monkeypatch.setattr("core.settings.config_manager.get", lambda key, default="": default)
    monkeypatch.setattr("core.video.disk_guard.free_gb", lambda path: 100.0)
    conn = db._get_connection()
    conn.execute("""INSERT INTO video_download_history (kind, source, media_id, title, outcome,
                    error, completed_at) VALUES ('youtube','youtube','a','A','failed',?,
                    datetime('now'))""", (CONVERSION,))
    conn.commit()
    conn.close()

    def tile():
        return next(c for c in collect(db)["checks"] if c["id"] == "youtube_health")

    monkeypatch.setattr(ffmpeg_probe, "ffmpeg_works", lambda **k: True)
    c = tile()
    assert "missing or broken" not in c["detail"] and c["status"] != "error"
    monkeypatch.setattr(ffmpeg_probe, "ffmpeg_works", lambda **k: False)
    c = tile()
    assert "ffmpeg is missing" in c["detail"] and c["status"] == "error"


def test_the_worker_message_asks_the_probe_too():
    rows = {}
    res = ytd.process_youtube_download(
        {"id": 1, "media_id": "v", "target_dir": "/yt", "search_ctx": "{}"},
        profile=default_profile(), settings={},
        download=lambda *a, **k: {"ok": False, "error": CONVERSION},
        update_row=lambda i, **kw: rows.update(kw), archive=lambda *a: None,
        clear_wishlist=lambda v: None, ffmpeg_ok=lambda: True)
    assert res["status"] == "failed" and "installed and working" in rows["error"]


def test_ffmpeg_probe_is_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(ffmpeg_probe, "_probe", lambda: calls.append(1) or True)
    ffmpeg_probe._reset_for_tests()
    try:
        t = [0.0]
        assert ffmpeg_probe.ffmpeg_works(now=lambda: t[0]) is True
        t[0] = 60.0
        assert ffmpeg_probe.ffmpeg_works(now=lambda: t[0]) is True
        assert len(calls) == 1
        t[0] = ffmpeg_probe._OK_TTL_S + 1
        ffmpeg_probe.ffmpeg_works(now=lambda: t[0])
        assert len(calls) == 2
    finally:
        ffmpeg_probe._reset_for_tests()


# ── 6. integrity check before filing ─────────────────────────────────────────
import struct  # noqa: E402

from core.video import media_integrity as mi  # noqa: E402


def _atom(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def _good_mp4(n=4000) -> bytes:
    return _atom(b"ftyp", b"isom" + b"\0" * 12) + _atom(b"moov", b"m" * 100) + _atom(b"mdat", b"d" * n)


def _gmm_broken_mp4() -> bytes:
    """Boulder's file: ftyp, moov, then an mdat with a 64-bit garbage size."""
    return (_atom(b"ftyp", b"isom" + b"\0" * 12) + _atom(b"moov", b"m" * 100) +
            struct.pack(">I4sQ", 1, b"mdat", 18446723289858725450) + b"d" * 4000)


def _vint_size(n: int) -> bytes:
    return bytes([0x01]) + n.to_bytes(7, "big")                    # 8-byte size vint


def _good_mkv(n=3000) -> bytes:
    head = bytes.fromhex("1A45DFA3") + _vint_size(4) + b"\x42\x86\x81\x01"
    return head + bytes.fromhex("18538067") + _vint_size(n) + b"s" * n


def test_structure_check_passes_whole_files_and_names_the_broken_ones(tmp_path):
    ok = tmp_path / "a.mp4"
    ok.write_bytes(_good_mp4())
    assert mi.check_structure(str(ok)) is None
    bad = tmp_path / "b.mp4"
    bad.write_bytes(_gmm_broken_mp4())
    assert "mdat" in mi.check_structure(str(bad))
    short = tmp_path / "c.mp4"
    short.write_bytes(_good_mp4()[:-10])                       # truncated
    assert mi.check_structure(str(short))
    mkv = tmp_path / "d.mkv"
    mkv.write_bytes(_good_mkv())
    assert mi.check_structure(str(mkv)) is None
    cut = tmp_path / "e.mkv"
    cut.write_bytes(_good_mkv()[:-100])
    assert mi.check_structure(str(cut))
    assert mi.check_structure(str(tmp_path / "x.txt")) is None   # not judged


def test_duration_must_agree_with_the_extractor():
    assert mi.duration_problem(3924, 1200)                     # the GMM file
    assert mi.duration_problem(1210, 1200) is None
    assert mi.duration_problem(900, 1200)                      # far shorter
    assert mi.duration_problem(900, 1200, cut=True) is None     # SponsorBlock removed parts
    assert mi.duration_problem(None, 1200) is None             # no ffprobe: structure only


def _broken_then(tmp_path, results):
    """A fake download that writes a broken file, then whatever comes next."""
    calls = []

    def dl(video_id, dest_dir, stem, profile, container, **kw):
        body = results[min(len(calls), len(results) - 1)]
        calls.append(dest_dir)
        os.makedirs(dest_dir, exist_ok=True)
        p = os.path.join(dest_dir, stem + "." + container)
        with open(p, "wb") as f:
            f.write(body)
        return {"ok": True, "dest_path": p, "duration": None}
    return dl, calls


def _process(tmp_path, dl):
    rows = {}
    res = ytd.process_youtube_download(
        {"id": 1, "media_id": "v", "target_dir": str(tmp_path / "lib"),
         "search_ctx": json.dumps({"channel": "Chan", "video_title": "T",
                                   "published_at": "2026-12-16"})},
        profile=default_profile(), settings={}, download=dl, stage_dir=str(tmp_path / "work"),
        update_row=lambda i, **kw: rows.update(kw), archive=lambda *a: None,
        clear_wishlist=lambda v: None, sidecars=lambda *a: None,
        channel_assets=lambda *a, **k: None)
    return res, rows


def test_a_broken_download_is_downloaded_again_once(tmp_path, monkeypatch):
    monkeypatch.setattr(ytd, "_publish_event", lambda *a, **k: None)
    dl, calls = _broken_then(tmp_path, [_gmm_broken_mp4(), _good_mp4()])
    res, rows = _process(tmp_path, dl)
    assert res["status"] == "completed" and len(calls) == 2
    assert mi.check_structure(res["dest_path"]) is None


def test_a_download_broken_twice_fails_and_is_never_filed(tmp_path, monkeypatch):
    monkeypatch.setattr(ytd, "_publish_event", lambda *a, **k: None)
    dl, calls = _broken_then(tmp_path, [_gmm_broken_mp4()])
    res, rows = _process(tmp_path, dl)
    assert res["status"] == "failed" and len(calls) == 2
    assert "broken" in rows["error"] and "mdat" in rows["error"]
    lib = tmp_path / "lib"
    assert not lib.exists() or not [p for p in lib.rglob("*") if p.is_file()]
    assert not [p for p in (tmp_path / "work").rglob("*.mp4")]
    assert ye.classify("broken download: x") == ye.BROKEN_FILE


def test_a_replaced_broken_file_goes_only_after_and_only_if_still_broken(tmp_path):
    new = tmp_path / "new.mp4"
    new.write_bytes(_good_mp4())
    old = tmp_path / "old.mp4"
    old.write_bytes(_gmm_broken_mp4())
    dl = {"id": 1, "search_ctx": json.dumps({"replace_path": str(old)})}
    ytd._drop_replaced_broken_file(dl, str(new))
    assert not old.exists()
    old.write_bytes(_good_mp4())                               # fixed by hand meanwhile
    ytd._drop_replaced_broken_file(dl, str(new))
    assert old.exists()


# ── 7. the repair job ─────────────────────────────────────────────────────────
def test_repair_job_flags_broken_library_files_and_downloads_them_again(db, tmp_path, monkeypatch):
    from core.automation.handlers import video_process_youtube_wishlist as h
    from core.video.repair.base import JobContext
    from core.video.repair.youtube_broken_files import YoutubeBrokenFilesJob
    lib = tmp_path / "YOUTUBE" / "Good Mythical Kitchen" / "Season 2026"
    lib.mkdir(parents=True)
    bad = lib / "GMK - s2026e1216 - Holiday Struggle Meals.mp4"
    bad.write_bytes(_gmm_broken_mp4())
    good = lib / "GMK - s2026e1215 - Fine.mp4"
    good.write_bytes(_good_mp4())
    db.set_setting("youtube_path", str(tmp_path / "YOUTUBE"))
    for i, (vid, p) in enumerate((("bad1", bad), ("good1", good)), 1):
        db.record_download_history({"id": 15334 + i, "kind": "youtube", "source": "youtube",
                                    "media_id": vid, "status": "completed", "title": vid,
                                    "dest_path": str(p)})
    found = []
    ctx = JobContext(db=db, create_finding=lambda **kw: found.append(kw) or True)
    YoutubeBrokenFilesJob().scan(ctx)
    assert [f["details"]["media_id"] for f in found] == ["bad1"]

    queued = []
    monkeypatch.setattr(h, "_default_enqueue",
                        lambda video, root, extra_ctx=None: queued.append((video, root, extra_ctx)) or 5)
    monkeypatch.setattr(ytd, "start_next_queued", lambda provider: None)
    out = YoutubeBrokenFilesJob().fix(ctx, found[0])
    assert out["success"] and out["action"] == "queued"
    assert queued[0][0]["video_id"] == "bad1" and queued[0][2] == {"replace_path": str(bad)}
    assert bad.exists()                                        # never deleted up front
    good_finding = {"details": {"media_id": "good1", "dest_path": str(good)}}
    assert not YoutubeBrokenFilesJob().fix(ctx, good_finding)["success"]


def test_a_nearly_full_system_drive_is_not_used_for_the_build(tmp_path):
    """8 GB free clears the 5 GB scratch floor but not a 4K video: build on the share"""
    d, local = ytd.local_work_dir(5, "/nas/youtube", scratch=str(tmp_path), free_gb=lambda p: 8.0)
    assert (d, local) == ("/nas/youtube", False)
