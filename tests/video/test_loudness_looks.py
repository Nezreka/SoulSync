"""a film's loudness from a few short looks (core/video/loudness): good enough
to level it long before the whole of it was measured."""

from __future__ import annotations

import math
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from core.video import loudness as VL


@pytest.fixture
def vdb(tmp_path):
    from database.video_database import VideoDatabase
    db = VideoDatabase(str(tmp_path / "video.db"))
    conn = db._get_connection()
    conn.execute("INSERT INTO movies (id, tmdb_id, title) VALUES (1, 11, 'Old Film'), (2, 12, 'New Film')")
    conn.execute("INSERT INTO media_files (id, movie_id, relative_path, size_bytes, runtime_seconds) VALUES "
                 "(1, 1, 'Movies/Old Film.mkv', 1000, 6000), (2, 2, 'Movies/New Film.mkv', 2000, 7000)")
    conn.commit()
    conn.close()
    return db


class Ctx:
    def __init__(self, db, stop_after=10 ** 6):
        self.db, self.settings, self.left = db, {}, stop_after

    def report(self, **kw):
        pass

    def check_stop(self):
        from core.video.repair.base import JobCancelled
        self.left -= 1
        if self.left < 0:
            raise JobCancelled()


def _one(db, sql, *args):
    conn = db._get_connection()
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


def _kept(db, name, size):
    conn = db._get_connection()
    try:
        return VL.lookup(conn, name, size)
    finally:
        conn.close()


WHOLE = {"integrated_lufs": -22.0, "true_peak_db": -2.0, "lra": 9.0}


def test_looks_are_spread_over_the_whole_film():
    at = []
    found = VL.looks("x.mkv", 6000, look=lambda p, s: at.append(s) or -23.0)
    assert found == {"integrated_lufs": -23.0, "true_peak_db": None, "lra": None, "looks": VL.LOOKS}
    assert at[0] == 150 and at[-1] == 5850 and len(at) == VL.LOOKS


def test_quiet_stretches_dont_make_a_film_quiet():
    """as the whole film is measured: 10 dB under the rest doesn't count"""
    loud = iter([-20.0] * 10 + [-50.0] * 10)
    assert VL.looks("x", 6000, look=lambda p, s: next(loud))["integrated_lufs"] == -20.0
    assert VL.together([-20.0, -26.0]) == pytest.approx(10 * math.log10((10 ** -2 + 10 ** -2.6) / 2), abs=0.05)


def test_a_clip_or_a_half_silent_film_says_too_little():
    assert VL.looks("x", 200, look=lambda p, s: -20.0) is None
    some = iter([-20.0] * 9 + [None] * 11)
    assert VL.looks("x", 6000, look=lambda p, s: next(some)) is None


def test_the_job_looks_at_everything_before_it_measures_anything_whole(vdb):
    from core.video.repair.loudness_job import LoudnessJob
    did = []

    def look(path, seconds, *, step):
        did.append(("look", path, seconds))
        return {"integrated_lufs": -25.0, "true_peak_db": None, "lra": None, "looks": 20}

    def whole(path):
        did.append(("whole", path))
        return WHOLE

    def run():
        return LoudnessJob().scan(Ctx(vdb), looker=look, measurer=whole, resolver=lambda r: r["relative_path"])
    assert run().auto_fixed == 2
    assert did == [("look", "Movies/New Film.mkv", 7000), ("look", "Movies/Old Film.mkv", 6000)]
    assert _kept(vdb, "New Film.mkv", 2000)["integrated_lufs"] == -25.0
    # nothing left to look at: now the whole of them, once
    did.clear()
    assert run().auto_fixed == 2
    assert did == [("whole", "Movies/New Film.mkv"), ("whole", "Movies/Old Film.mkv")]
    assert _kept(vdb, "New Film.mkv", 2000)["integrated_lufs"] == -22.0
    did.clear()
    assert run().scanned == 0 and did == []
    # a new file is looked at before the rest of the library is measured
    conn = vdb._get_connection()
    conn.execute("UPDATE video_file_loudness SET looks = 20 WHERE file_name LIKE '%Old%'")
    conn.execute("DELETE FROM video_file_loudness WHERE file_name LIKE '%New%'")
    conn.commit()
    conn.close()
    run()
    assert did == [("look", "Movies/New Film.mkv", 7000), ("whole", "Movies/Old Film.mkv")]


def test_looks_that_say_too_little_are_followed_by_the_whole_film(vdb):
    from core.video.repair.loudness_job import LoudnessJob
    res = LoudnessJob().scan(Ctx(vdb), looker=lambda p, s, step: None, measurer=lambda p: WHOLE,
                             resolver=lambda r: r["relative_path"])
    assert res.auto_fixed == 2 and not _one(vdb, "SELECT COUNT(*) FROM video_file_loudness WHERE looks > 0")[0]


def test_a_whole_measurement_that_fails_keeps_what_the_looks_found(vdb):
    from core.video.repair.loudness_job import LoudnessJob

    def run(measurer):
        return LoudnessJob().scan(Ctx(vdb), measurer=measurer, resolver=lambda r: r["relative_path"],
                                  looker=lambda p, s, step: {"integrated_lufs": -25.0, "looks": 20})

    def broken(path):
        raise RuntimeError("no")
    run(broken)
    assert [run(broken).errors for _ in range(4)] == [2, 2, 2, 0]     # three tries, then left
    assert _kept(vdb, "New Film.mkv", 2000)["integrated_lufs"] == -25.0


def test_stopping_the_job_in_the_middle_of_a_look_is_no_failure(vdb):
    from core.video.repair.base import JobCancelled
    from core.video.repair.loudness_job import LoudnessJob
    with pytest.raises(JobCancelled):
        LoudnessJob().scan(Ctx(vdb, stop_after=3), measurer=lambda p: WHOLE, resolver=lambda r: r["relative_path"],
                           looker=lambda p, s, step: VL.looks(p, s, look=lambda *a: -20.0, step=step))
    assert _one(vdb, "SELECT COUNT(*) FROM video_file_loudness")[0] == 0


def _film(path, size=5, **private):
    return SimpleNamespace(mode="file", path=path, private={"size_bytes": size, **private}, extra={})


def test_a_film_that_starts_is_looked_at_once(vdb, monkeypatch):
    found = {"integrated_lufs": -19.0, "true_peak_db": None, "lra": None, "looks": 20}
    asked = []

    def look(path):
        asked.append(path)
        return found
    assert VL.look_now(vdb, "/films/A.mkv", "A.mkv", 5, looker=look) is True
    assert VL.look_now(vdb, "/films/A.mkv", "A.mkv", 5, looker=look) is False
    assert asked == ["/films/A.mkv"] and _kept(vdb, "A.mkv", 5)["integrated_lufs"] == -19.0
    assert VL.look_now(vdb, "/films/B.mkv", "B.mkv", 6, looker=lambda p: None) is False


def test_only_a_file_that_is_here_is_looked_at(monkeypatch):
    import queue
    waiting = queue.Queue(maxsize=2)
    monkeypatch.setattr(VL, "_soon", waiting)
    monkeypatch.setattr(VL, "_db", None)
    VL.soon(_film("/films/A.mkv"))
    assert waiting.empty()              # no server running: nobody would look
    monkeypatch.setattr(VL, "_db", object())
    VL.soon(SimpleNamespace(mode="relay", path=None, private={"size_bytes": 5}, extra={}))
    VL.soon(_film("/films/A.mkv", size=None))
    assert waiting.empty()
    for _ in range(3):                  # a full list never holds up a film
        VL.soon(_film("/films/A.mkv", file_name="server name.mkv"))
    assert waiting.qsize() == 2 and waiting.get() == ("/films/A.mkv", "server name.mkv", 5)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg isn't installed")
def test_a_real_file_is_as_loud_from_its_looks_as_from_the_whole_of_it(tmp_path):
    f = tmp_path / "film.flac"
    # five minutes: louder and quieter every 40 seconds
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                    "aevalsrc='(0.1+0.07*sin(2*PI*t/40))*sin(2*PI*997*t)':s=8000:d=300", "-c:a", "flac", str(f)],
                   check=True, timeout=60)
    whole = VL.measure(str(f))["integrated_lufs"]
    assert VL.looks(str(f))["integrated_lufs"] == pytest.approx(whole, abs=1.0)
    with pytest.raises(RuntimeError):
        VL.looks(str(tmp_path / "gone.flac"), 6000)
