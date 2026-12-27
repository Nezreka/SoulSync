"""video preview thumbnails: where they go, which videos get them, in what
order, and that they travel with their video."""

from __future__ import annotations

import os
import shutil
from collections import namedtuple
from pathlib import Path

import pytest

from core.video import preview_thumbs as PT
from core.video import preview_thumbs_job as J
from core.video.markers import service, store
from database.video_database import VideoDatabase

GB = 1024 ** 3
Usage = namedtuple("Usage", "total used free")


@pytest.fixture()
def cfg(monkeypatch, tmp_path):
    values = {PT.FOLDER_KEY: str(tmp_path / "fallback")}

    def get(key, default=None):
        return values.get(key, default)
    monkeypatch.setattr(PT, "_cfg", get)
    monkeypatch.setattr(J, "_cfg", get)
    monkeypatch.setattr(J, "_set", lambda k, v: values.__setitem__(k, v))
    return values


def _disk(monkeypatch, free_by_root):
    """free space per path prefix"""
    def usage(path):
        for prefix, free in free_by_root.items():
            if str(path).startswith(str(prefix)):
                return Usage(1000 * GB, 1000 * GB - free, free)
        return Usage(1000 * GB, 500 * GB, 500 * GB)
    monkeypatch.setattr(PT.shutil, "disk_usage", usage)


# ── where they go ───────────────────────────────────────────────────────────

def test_beside_the_video_when_its_drive_has_room(cfg, tmp_path, monkeypatch):
    video = tmp_path / "media" / "Film.mkv"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"x" * 10)
    _disk(monkeypatch, {tmp_path / "media": 400 * GB})
    dest, where = PT.destination(str(video), 6000)
    assert (dest, where) == (tmp_path / "media" / "Film.trickplay", "beside")


def test_a_full_drive_sends_them_to_the_fallback_folder_and_says_why(cfg, tmp_path, monkeypatch):
    video = tmp_path / "media" / "Film.mkv"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"x" * 10)
    (tmp_path / "fallback").mkdir()
    _disk(monkeypatch, {tmp_path / "media": 30 * GB, tmp_path / "fallback": 400 * GB})
    dest, where = PT.destination(str(video), 6000)
    assert where == "data" and str(dest).startswith(str(tmp_path / "fallback"))
    # nowhere with room: nothing, and the reason
    _disk(monkeypatch, {tmp_path / "media": 30 * GB, tmp_path / "fallback": 10 * GB})
    dest, why = PT.destination(str(video), 6000)
    assert dest is None and "GB free" in why


def test_the_fallback_folder_keeps_to_its_cap(cfg, tmp_path, monkeypatch):
    cfg[PT.LOCATION_KEY] = "data"
    cfg[PT.CAP_GB_KEY] = 1
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"x" * 10)
    _disk(monkeypatch, {})
    assert PT.destination(str(video), 6000, fallback_used=0)[1] == "data"
    dest, why = PT.destination(str(video), 6000, fallback_used=GB)
    assert dest is None and "limit" in why


def test_the_player_finds_them_beside_or_in_the_fallback(cfg, tmp_path):
    from core.video import trickplay
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"x" * 10)
    fb = PT.fallback_folder(str(video))
    sheets = fb / "320 - 10x10"
    sheets.mkdir(parents=True)
    (sheets / "0.jpg").write_bytes(b"jpg")
    assert trickplay.get_trickplay_manifest(str(video))["folder"] == str(sheets)
    beside = tmp_path / "Film.trickplay" / "320 - 10x10"
    beside.mkdir(parents=True)
    (beside / "0.jpg").write_bytes(b"jpg")
    assert trickplay.get_trickplay_manifest(str(video))["folder"] == str(beside)


def test_they_are_built_aside_and_swapped_in_whole(tmp_path):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"x")
    dest = tmp_path / "Film.trickplay"
    (dest / "320 - 10x10").mkdir(parents=True)
    (dest / "320 - 10x10" / "0.jpg").write_bytes(b"old")

    class Res:
        def __init__(self, rc):
            self.returncode, self.stderr = rc, b"boom"
    tries = []

    def fail(cmd, timeout):
        tries.append(cmd[cmd.index("-skip_frame") + 1])
        return Res(1)
    with pytest.raises(RuntimeError):
        PT.generate(str(video), dest, runner=fail)
    assert tries == ["bidir", "nokey"], "a file that won't decode one way is tried keyframes only"
    assert (dest / "320 - 10x10" / "0.jpg").read_bytes() == b"old", "a failed run never touches the old set"

    def ok(cmd, timeout):
        out = Path(cmd[-1]).parent
        for i in range(3):
            (out / f"{i}.jpg").write_bytes(b"new" * 10)
        return Res(0)
    made = PT.generate(str(video), dest, runner=ok)
    assert made["sheets"] == 3
    assert (dest / "320 - 10x10" / "0.jpg").read_bytes() == b"new" * 10
    assert not (tmp_path / "Film.trickplay.part").exists()


def test_they_move_with_their_video(tmp_path):
    from core.video.file_ops import move_sidecars
    old = tmp_path / "a" / "Film.mkv"
    (tmp_path / "a" / "Film.trickplay" / "320 - 10x10").mkdir(parents=True)
    old.write_bytes(b"x")
    new = tmp_path / "b" / "Film (2026).mkv"
    new.parent.mkdir()
    assert move_sidecars(str(old), str(new)) == 1
    assert (tmp_path / "b" / "Film (2026).trickplay" / "320 - 10x10").is_dir()


# ── which videos, in what order ─────────────────────────────────────────────

@pytest.fixture()
def vdb(tmp_path):
    service.forget_libraries()
    d = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    yield d
    service.forget_libraries()


def _movie(db, tmp_path, title, *, added="2026-12-01 10:00:00", played=0):
    path = tmp_path / "Movies" / f"{title}.mkv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 64)
    with store.connect(db) as conn:
        mid = conn.execute("INSERT INTO movies (title, play_count) VALUES (?, ?)", (title, played)).lastrowid
        conn.execute("INSERT INTO media_files (movie_id, relative_path, size_bytes, runtime_seconds, added_at) "
                     "VALUES (?, ?, 64, 600, ?)", (mid, str(path), added))
    return str(path)


def _job(db, modes=None, now=None):
    made = []

    def make(local, dest, duration_s=None, hdr=False, keep_going=None):
        made.append(os.path.basename(local))
        return {"bytes": 100, "sheets": 1}
    from datetime import datetime
    clock = (lambda: now) if now else (lambda: datetime(2026, 12, 1, 12).timestamp())
    job = J.ThumbsJob(db, resolve=lambda row: row["relative_path"], make=make, gate=lambda: None,
                      modes=lambda: modes if modes is not None else {}, clock=clock)
    return job, made


def test_new_videos_only_by_default(cfg, vdb, tmp_path, monkeypatch):
    from datetime import datetime
    _disk(monkeypatch, {})
    cfg[J.SINCE_KEY] = datetime(2026, 11, 30).timestamp()
    _movie(vdb, tmp_path, "Old", added="2020-01-01 00:00:00")
    _movie(vdb, tmp_path, "New", added="2026-12-01 09:00:00")
    job, made = _job(vdb)
    while job.step():
        pass
    assert made == ["New.mkv"]
    assert job.waiting == "all caught up"


def test_everything_mode_does_the_library_newest_first_and_off_does_nothing(cfg, vdb, tmp_path, monkeypatch):
    _disk(monkeypatch, {})
    cfg[J.SINCE_KEY] = 0
    _movie(vdb, tmp_path, "A", added="2019-01-01 00:00:00")
    _movie(vdb, tmp_path, "B", added="2021-01-01 00:00:00")
    lib = service.library_for(vdb, "movie", None)["id"]
    job, made = _job(vdb, modes={lib: "all"})
    while job.step():
        pass
    assert made == ["B.mkv", "A.mkv"]
    with store.connect(vdb) as conn:
        conn.execute("DELETE FROM video_preview_thumbs")
    job, made = _job(vdb, modes={lib: "off"})
    while job.step():
        pass
    assert made == []


def test_played_mode_does_a_started_video_next_and_new_mode_doesnt(cfg, vdb, tmp_path, monkeypatch):
    from datetime import datetime
    _disk(monkeypatch, {})
    cfg[J.SINCE_KEY] = datetime(2026, 11, 30).timestamp()
    old = _movie(vdb, tmp_path, "Old", added="2020-01-01 00:00:00")
    lib = service.library_for(vdb, "movie", None)["id"]
    job, made = _job(vdb, modes={lib: "played"})
    job.bump(old)
    assert job.step() and made == ["Old.mkv"]
    with store.connect(vdb) as conn:
        conn.execute("DELETE FROM video_preview_thumbs")
    job, made = _job(vdb, modes={lib: "new"})
    job.bump(old)
    assert not job.step() and made == []


def test_done_is_kept_by_name_and_size_so_a_rescan_doesnt_redo_it(cfg, vdb, tmp_path, monkeypatch):
    _disk(monkeypatch, {})
    cfg[J.SINCE_KEY] = 0
    _movie(vdb, tmp_path, "Film")
    job, made = _job(vdb)
    while job.step():
        pass
    assert made == ["Film.mkv"]
    # a server scan rewrites media_files: new ids, same file
    with store.connect(vdb) as conn:
        conn.execute("UPDATE media_files SET id = id + 1000")
    job, made = _job(vdb)
    while job.step():
        pass
    assert made == []


def test_no_room_is_skipped_and_looked_at_again_a_day_later(cfg, vdb, tmp_path, monkeypatch):
    cfg[J.SINCE_KEY] = 0
    cfg[PT.LOCATION_KEY] = "data"
    _disk(monkeypatch, {tmp_path: 1 * GB})
    _movie(vdb, tmp_path, "Film")
    job, made = _job(vdb)
    assert job.step() and made == []
    with store.connect(vdb) as conn:
        row = conn.execute("SELECT status, error FROM video_preview_thumbs").fetchone()
    assert row[0] == "skipped" and "GB free" in row[1]
    _disk(monkeypatch, {})
    job, made = _job(vdb)
    assert not job.step(), "not straight away"
    later = job._clock() + J.RETRY_AFTER_S + 5
    job, made = _job(vdb, now=later)
    stepped = job.step()
    assert stepped and made == ["Film.mkv"], (job.waiting, job.stats)


def test_status_counts_are_kept_a_little_while_for_the_live_strip(cfg, vdb, tmp_path, monkeypatch):
    from core.video.markers import job as MJ
    job, _ = _job(vdb)
    # the live strip never waits on the count: no numbers on the first ask,
    # the count runs in the background
    assert job.status(max_age=45)["done"] is None
    job._counts.settle()
    assert job.status(max_age=45)["done"] == 0
    job._record("film.mkv", 64, "done", location="data", nbytes=100)
    assert job.status(max_age=45)["done"] == 0, "it counted again"
    assert job.status()["done"] == 1 and job.status()["fallback_bytes"] == 100

    markers = MJ.MarkerJob(vdb, ffmpeg="", fpcalc="")
    assert markers.status(max_age=45)["files"] is None
    markers._counts.settle()
    opened = []
    real = MJ.store.connect
    monkeypatch.setattr(MJ.store, "connect", lambda db: opened.append(1) or real(db))
    markers.status(max_age=45)
    assert not opened, "it counted again"
    markers.status()
    assert opened


# ── jellyfin's own set, and a drive that's gone ────────────────────────────

class _Res:
    def __init__(self, rc):
        self.returncode, self.stderr = rc, b"boom"


def _ok(cmd, timeout):
    out = Path(cmd[-1]).parent
    for i in range(2):
        (out / f"{i}.jpg").write_bytes(b"new")
    return _Res(0)


def test_making_ours_never_touches_jellyfins_other_widths(tmp_path):
    """the whole .trickplay folder was renamed away and deleted, taking
    jellyfin's 480 - 10x10 with it"""
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"x")
    dest = tmp_path / "Film.trickplay"
    (dest / "480 - 10x10").mkdir(parents=True)
    (dest / "480 - 10x10" / "0.jpg").write_bytes(b"jellyfin")
    (dest / "320 - 10x10").mkdir()
    (dest / "320 - 10x10" / "7.jpg").write_bytes(b"stale")
    PT.generate(str(video), dest, runner=_ok)
    assert (dest / "480 - 10x10" / "0.jpg").read_bytes() == b"jellyfin"
    assert sorted(p.name for p in (dest / "320 - 10x10").iterdir()) == ["0.jpg", "1.jpg"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Film.mkv", "Film.trickplay"]


def test_a_run_that_blows_up_leaves_no_part_folder_behind(tmp_path):
    import subprocess
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"x")

    def timeout(cmd, t):
        raise subprocess.TimeoutExpired(cmd, t)
    with pytest.raises(subprocess.TimeoutExpired):
        PT.generate(str(video), tmp_path / "Film.trickplay", runner=timeout)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Film.mkv"]


def test_a_video_jellyfin_already_did_is_counted_done_not_made_again(cfg, vdb, tmp_path, monkeypatch):
    _disk(monkeypatch, {})
    cfg[J.SINCE_KEY] = 0
    path = _movie(vdb, tmp_path, "Film")
    theirs = Path(path).with_suffix(".trickplay") / "480 - 10x10"
    theirs.mkdir(parents=True)
    from PIL import Image
    Image.new("RGB", (4800, 2700)).save(theirs / "0.jpg", "JPEG")
    job, made = _job(vdb)
    while job.step():
        pass
    assert made == []
    with store.connect(vdb) as conn:
        row = conn.execute("SELECT status, location FROM video_preview_thumbs").fetchone()
    assert tuple(row) == ("done", "beside")
    assert (theirs / "0.jpg").exists()


def test_a_file_that_cant_be_reached_isnt_a_failure_and_a_run_of_them_rests(cfg, vdb, tmp_path, monkeypatch):
    """a nas that's off: each was a failed attempt, three passes and the whole
    library was parked for good"""
    _disk(monkeypatch, {})
    cfg[J.SINCE_KEY] = 0
    for i in range(5):
        _movie(vdb, tmp_path, f"Film{i}")
    job, made = _job(vdb)
    job._resolve = lambda row: None
    steps = 0
    while job.step():
        steps += 1
    assert steps == J.UNREACHABLE_STREAK and "reachable" in job.waiting
    with store.connect(vdb) as conn:
        assert conn.execute("SELECT COUNT(*) FROM video_preview_thumbs").fetchone()[0] == 0
    # back again: they're made
    job._resolve = lambda row: row["relative_path"]
    job._rest_until = 0
    job._unreachable.clear()
    while job.step():
        pass
    assert len(made) == 5


def test_a_run_of_failures_rests_the_job(cfg, vdb, tmp_path, monkeypatch):
    _disk(monkeypatch, {})
    cfg[J.SINCE_KEY] = 0
    for i in range(J.FAIL_STREAK + 2):
        _movie(vdb, tmp_path, f"Film{i}")
    job, _ = _job(vdb)

    def boom(local, dest, duration_s=None, hdr=False):
        raise RuntimeError("bad")
    job._make = boom
    n = 0
    while job.step():
        n += 1
    assert n == J.FAIL_STREAK and "in a row failed" in job.waiting


# ── switched off mid video (#2533) ──────────────────────────────────────────

def test_switched_off_between_tries_never_starts_the_keyframes_retry(tmp_path):
    from core.background_work.proc import Cancelled
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"x")
    tries = []
    wanted = {"on": True}

    class Res:
        returncode, stderr = 1, b"boom"

    def fail_then_switch_off(cmd, timeout):
        tries.append(cmd[cmd.index("-skip_frame") + 1])
        wanted["on"] = False  # the library is switched off while this runs
        return Res()
    with pytest.raises(Cancelled):
        PT.generate(str(video), tmp_path / "Film.trickplay", runner=fail_then_switch_off,
                    keep_going=lambda: wanted["on"])
    assert tries == ["bidir"], "no fallback ffmpeg once it's off"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Film.mkv"], "no .part left behind"


def test_already_off_starts_nothing(tmp_path):
    from core.background_work.proc import Cancelled
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"x")
    ran = []
    with pytest.raises(Cancelled):
        PT.generate(str(video), tmp_path / "Film.trickplay", runner=lambda c, t: ran.append(c),
                    keep_going=lambda: False)
    assert ran == []


def test_a_running_ffmpeg_is_ended_when_switched_off(monkeypatch):
    """the governed run asks cancel() while the process runs and kills it"""
    import sys
    import time as _time
    from core.background_work import proc as P

    class Gov:
        stopped = False
        def register(self, *a): pass
        def unregister(self, *a): pass
        def is_suspended(self, pid): return False

    monkeypatch.setattr(P, "CANCEL_EVERY", 0.1)
    asked = {"n": 0}

    def cancel():
        asked["n"] += 1
        return asked["n"] >= 2
    started = _time.monotonic()
    with pytest.raises(P.Cancelled):
        P.run([sys.executable, "-c", "import time; time.sleep(30)"], job="t", governor=Gov(),
              capture_output=True, cancel=cancel)
    assert _time.monotonic() - started < 10, "ended, not waited out"


def test_a_broken_cancel_check_never_ends_the_work():
    import sys
    from core.background_work import proc as P

    class Gov:
        stopped = False
        def register(self, *a): pass
        def unregister(self, *a): pass
        def is_suspended(self, pid): return False

    def boom():
        raise RuntimeError("config gone")
    res = P.run([sys.executable, "-c", "print('hi')"], job="t", governor=Gov(),
                capture_output=True, cancel=boom)
    assert res.returncode == 0


def test_the_job_counts_a_switch_off_as_cancelled_not_failed(cfg, vdb, tmp_path, monkeypatch):
    from core.background_work.proc import Cancelled
    _disk(monkeypatch, {})
    cfg[J.SINCE_KEY] = 0
    _movie(vdb, tmp_path, "Film")
    lib = service.library_for(vdb, "movie", None)["id"]
    modes = {lib: "all"}
    seen = {}

    def make(local, dest, duration_s=None, hdr=False, keep_going=None):
        seen["before"] = keep_going()
        modes[lib] = "off"  # switched off in Player Extras mid video
        seen["after"] = keep_going()
        raise Cancelled("switched off")
    from datetime import datetime
    job = J.ThumbsJob(vdb, resolve=lambda row: row["relative_path"], make=make, gate=lambda: None,
                      modes=lambda: modes, clock=lambda: datetime(2026, 12, 1, 12).timestamp())
    assert job.step() is True
    assert seen == {"before": True, "after": False}
    assert job.stats["failed"] == 0 and job.stats.get("cancelled") == 1
    with store.connect(vdb) as conn:
        assert conn.execute("SELECT COUNT(*) FROM video_preview_thumbs").fetchone()[0] == 0,             "nothing recorded: turned back on, it's made then"
    assert job.step() is False and job.waiting == "all caught up", "off: nothing more is made"


def test_the_whole_job_switched_off_stops_the_video_too(cfg, vdb, tmp_path):
    cfg[J.ENABLED_KEY] = True
    job = J.ThumbsJob(vdb, modes=lambda: {}, gate=lambda: None)
    row = {"movie_id": 1, "library_id": 5}
    assert job.still_wanted({**row}) is True
    cfg[J.ENABLED_KEY] = False
    assert job.still_wanted(row) is False


def test_caught_up_pages_retry_without_new_arrivals(cfg, vdb, tmp_path, monkeypatch):
    cfg[J.SINCE_KEY] = 0
    monkeypatch.setattr(J, "BATCH", 2)
    job, _ = _job(vdb)
    calls = []
    ordered = job._ordered

    def track(conn, offset, limit):
        calls.append((offset, limit))
        return ordered(conn, offset, limit)

    monkeypatch.setattr(job, "_ordered", track)
    for i in range(9):
        _movie(vdb, tmp_path, str(i))
        job._record(f"{i}.mkv", 64, "failed" if i == 8 else "done")
    assert job.next_item() is None
    assert calls == [(0, 2), (2, -1)]
    now = job._clock()
    job._clock = lambda: now + J.RETRY_AFTER_S
    assert os.path.basename(job.next_item()["relative_path"]) == "8.mkv"
    assert calls[-1] == (0, 2)
