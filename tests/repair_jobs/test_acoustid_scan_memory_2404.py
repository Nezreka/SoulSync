"""#2404: the acoustid scanner was oom-killed a minute into every daily run.

two things made that a loop. the scan read every catalogue subject up front
(artist bio, lyrics, tag json, metadata contexts: tens of KB a track) and held
them for the whole pass, and it saved its checkpoint only every 200
fingerprinted tracks, so a run killed before then lost everything and the next
day started from the same track.

now the catalogue is read a page at a time, progress is saved every few
tracks, and a run that keeps getting killed on one file passes over it.
"""

from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace

import pytest

from core.repair_jobs import acoustid_scanner as scanner
from core.repair_jobs.acoustid_scanner import AcoustIDScannerJob

KEY = "repair.jobs.acoustid_scanner."


# ── the catalogue is read in pages, with the same result ─────────────────────

@pytest.fixture()
def db(tmp_path):
    from database.music_database import MusicDatabase
    return MusicDatabase(str(tmp_path / "m.db"))


def _seed(db, n_tracks):
    with closing(db._get_connection()) as conn:
        conn.execute("INSERT INTO lib2_artists(id, name, summary) VALUES(1, 'Artist', ?)", ("bio " * 500,))
        conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title) VALUES(1, 1, 'Album')")
        for t in range(1, n_tracks + 1):
            conn.execute("INSERT INTO lib2_tracks(id, album_id, title, track_number, genius_lyrics) "
                         "VALUES(?, 1, ?, ?, ?)", (t, f"Song {t}", t, "la " * 300))
            conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(?, ?, 1)",
                         (t, f"/music/{t:05d}.flac"))
        # a second primary file of track 3: the lower file id owns the key
        conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(3, '/music/dup.flac', 1)")
        # a kept twin of track 4: its own key
        conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(4, '/music/twin.flac', 0)")
        # a lossy copy soulsync made from track 5's file: never walked
        conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary, derived_from_file_id) "
                     "VALUES(5, '/music/copy.mp3', 0, 5)")
        # deleted files are not walked
        conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary, file_state) "
                     "VALUES(6, '/music/gone.flac', 0, 'deleted')")
        conn.commit()


def _context(db):
    return SimpleNamespace(db=db, config_manager=None, scope=None)


def _whole_library_read(db):
    """what the scan built before #2404: every subject, read at once"""
    tracks = {}
    for subject in scanner.active_file_subjects(db, None):
        if subject.get("derived_from_file_id"):
            continue
        key = scanner._track_key(subject["track_id"], subject["file_id"], subject.get("is_primary"))
        if key not in tracks:
            tracks[key] = scanner._track_info(subject)
    return tracks


def test_the_paged_read_walks_the_same_tracks_in_the_same_order(db):
    n = scanner.SUBJECT_PAGE_SIZE * 2 + 17          # three pages
    _seed(db, n)
    paged = AcoustIDScannerJob()._load_db_tracks(_context(db))
    whole = _whole_library_read(db)

    walked = list(paged.walk_after(None)[1])
    assert [k for k, _v in walked] == sorted(whole, key=str)
    assert dict(walked) == whole
    assert dict(paged) == whole                       # and as a plain mapping
    # resuming walks exactly what the old string filter kept
    cp = sorted(whole)[100]
    assert [k for k, _v in paged.walk_after(cp)[1]] == sorted(k for k in whole if k > cp)


def test_no_read_ever_holds_more_than_a_page(db, monkeypatch):
    """the whole library used to be read in one call and held for the pass"""
    _seed(db, scanner.SUBJECT_PAGE_SIZE * 3)
    reads = []
    real = scanner.active_file_subjects

    def counting(database, config_manager, **kw):
        reads.append(kw.get("file_ids"))
        return real(database, config_manager, **kw)

    monkeypatch.setattr(scanner, "active_file_subjects", counting)
    job = AcoustIDScannerJob()
    tracks = job._load_db_tracks(_context(db))
    assert reads == []                                # building the list reads no subjects
    for _key, _info in tracks.walk_after(None)[1]:
        pass
    assert reads and all(ids is not None for ids in reads), "a read of the whole library"
    assert max(len(ids) for ids in reads) <= scanner.SUBJECT_PAGE_SIZE + 2
    assert job.estimate_scope(_context(db)) == scanner.SUBJECT_PAGE_SIZE * 3 + 2


# ── progress survives a kill ────────────────────────────────────────────────

class _Killed(BaseException):
    """the oom killer: nothing after it runs, so what was saved is all there is"""


class _Lib:
    def __init__(self, tmp_path, n):
        self.cfg = {}
        self.tracks = {}
        for i in range(1, n + 1):
            f = tmp_path / f"{i:03d}.flac"
            f.write_bytes(b"x")
            self.tracks[f"{i:03d}"] = {"title": f"Song {i}", "artist": "A", "file_path": str(f)}

    def run(self, monkeypatch, kill_on=None, on_scan=None):
        """one run. a kill freezes the saved state at that moment, like the
        process dying, and returns what was scanned"""
        state = {"dead": False}

        def _set(key, value):
            if not state["dead"]:
                self.cfg[key] = value

        context = SimpleNamespace(
            db=None, transfer_folder="/music", scope=None, manual=True,
            config_manager=SimpleNamespace(get=lambda k, d=None: self.cfg.get(k, d), set=_set),
            acoustid_client=object(), create_finding=None,
            report_progress=lambda **k: None, update_progress=lambda *a, **k: None,
            check_stop=lambda: False, wait_if_paused=lambda: False,
            sleep_or_stop=lambda *a, **k: False,
        )
        job = AcoustIDScannerJob()
        monkeypatch.setattr(job, "_load_db_tracks", lambda _c: dict(self.tracks))
        monkeypatch.setattr(job, "_resolve_path", lambda p, _c: p)
        scanned = []

        def _scan_file(fpath, track_id, *a, **k):
            if track_id == kill_on:
                state["dead"] = True
                raise _Killed()
            scanned.append(track_id)
            if on_scan:
                on_scan(track_id)

        monkeypatch.setattr(job, "_scan_file", _scan_file)
        try:
            result = job.scan(context)
        except _Killed:
            return scanned, None
        return scanned, result


def test_a_kill_loses_a_few_tracks_not_the_run(tmp_path, monkeypatch):
    lib = _Lib(tmp_path, 60)
    scanned, _ = lib.run(monkeypatch, kill_on="045")
    assert len(scanned) == 44
    cp = lib.cfg.get(KEY + "checkpoint_id")
    # saved every CHECKPOINT_EVERY_TRACKS: at most that many get done again.
    # it used to stay None until 200 tracks were fingerprinted
    assert cp is not None and int(cp) >= 44 - scanner.CHECKPOINT_EVERY_TRACKS

    scanned, result = lib.run(monkeypatch)
    assert scanned[0] == f"{int(cp) + 1:03d}"
    assert result is not None and lib.cfg[KEY + "checkpoint_id"] is None
    assert lib.cfg.get(KEY + "inflight") is None       # a run that ended says so


def test_a_file_that_kills_every_run_is_passed_over(tmp_path, monkeypatch):
    """the same track killing the worker every day used to mean the scan never
    got past it. after two kills on it, it's skipped this pass"""
    lib = _Lib(tmp_path, 30)
    runs = 0
    while True:
        runs += 1
        assert runs <= 4, "the scan restarts at the same track forever"
        scanned, result = lib.run(monkeypatch, kill_on="013")
        if result is not None:
            break
    assert "013" not in scanned and scanned[-1] == "030"
    assert result.skipped == 1
    assert lib.cfg[KEY + "pass_dirty"] is True          # the skipped track keeps the pass from counting clean
    assert lib.cfg[KEY + "checkpoint_id"] is None


def test_an_ordinary_run_never_passes_a_track_over(tmp_path, monkeypatch):
    lib = _Lib(tmp_path, 25)
    scanned, result = lib.run(monkeypatch)
    assert len(scanned) == 25 and result.skipped == 0
    scanned, result = lib.run(monkeypatch)
    assert len(scanned) == 25 and result.skipped == 0


# ── #2891: near the container's limit the scan stops at its checkpoint ───────

def _cgroup(tmp_path, monkeypatch, limit, anon):
    from core.diagnostics import memory_guard
    lim, stat = tmp_path / "memory.max", tmp_path / "memory.stat"
    lim.write_text(f"{limit}\n" if limit else "max\n")
    stat.write_text(f"anon {anon}\nfile 123\n")
    monkeypatch.setattr(memory_guard, "LIMIT_FILES", (str(lim),))
    monkeypatch.setattr(memory_guard, "STAT_FILES", (str(stat),))
    return stat


def test_the_guard_trips_near_the_limit_only_when_the_job_grew_it_2891(tmp_path, monkeypatch):
    from core.diagnostics import memory_guard
    gb = 1024 ** 3
    stat = _cgroup(tmp_path, monkeypatch, 3 * gb, int(0.5 * gb))
    guard = memory_guard.Guard()
    assert guard.tripped() is None
    stat.write_text(f"anon {int(2.9 * gb)}\n")
    assert "memory limit" in guard.tripped()
    # a container that sits near its limit anyway isn't the job's doing
    busy = memory_guard.Guard()
    assert busy.tripped() is None
    # no limit, no guard
    _cgroup(tmp_path, monkeypatch, None, int(2.9 * gb))
    assert memory_guard.Guard().tripped() is None
    assert memory_guard.limit_bytes() is None


def test_cgroup_v1_numbers_read_too_2891(tmp_path, monkeypatch):
    from core.diagnostics import memory_guard
    lim, stat = tmp_path / "limit", tmp_path / "stat"
    lim.write_text("9223372036854771712\n")   # v1's "no limit"
    stat.write_text("cache 5\nrss 700\ntotal_rss 900\n")
    monkeypatch.setattr(memory_guard, "LIMIT_FILES", (str(lim),))
    monkeypatch.setattr(memory_guard, "STAT_FILES", (str(stat),))
    assert memory_guard.limit_bytes() is None
    assert memory_guard.anon_bytes() == 900
    lim.write_text("2147483648\n")
    assert memory_guard.limit_bytes() == 2147483648


def test_the_scan_stops_cleanly_before_the_kernel_kills_it_2891(tmp_path, monkeypatch):
    gb = 1024 ** 3
    stat = _cgroup(tmp_path, monkeypatch, 3 * gb, int(0.5 * gb))
    lib = _Lib(tmp_path, 60)

    def grow(track_id):
        if track_id == "020":
            stat.write_text(f"anon {int(2.95 * gb)}\n")

    scanned, result = lib.run(monkeypatch, on_scan=grow)
    assert result is not None                      # stopped, not killed
    assert 20 <= len(scanned) < 20 + scanner.MEMORY_CHECK_EVERY
    assert lib.cfg[KEY + "checkpoint_id"] == scanned[-1]
    assert lib.cfg.get(KEY + "inflight") is None   # a clean stop: the next run is an ordinary one

    stat.write_text(f"anon {int(0.5 * gb)}\n")
    rest, result = lib.run(monkeypatch)
    assert rest[0] == f"{len(scanned) + 1:03d}" and rest[-1] == "060"


def test_with_memory_tracking_on_the_scan_logs_where_memory_grew_2891(tmp_path, monkeypatch):
    """#2891's debug option: /api/debug/memory/start, then every 25 tracks the
    log says the process and container memory and the top growth sites"""
    from core.diagnostics import memory_tracker
    _cgroup(tmp_path, monkeypatch, None, 0)
    lines = []
    monkeypatch.setattr(scanner.logger, "info", lambda msg, *a: lines.append(msg % a))
    monkeypatch.setattr(memory_tracker, "is_tracking", lambda: False)
    _Lib(tmp_path, 60).run(monkeypatch)
    assert not [line for line in lines if "memory at" in line]

    monkeypatch.setattr(memory_tracker, "is_tracking", lambda: True)
    monkeypatch.setattr(memory_tracker, "report", lambda top=25: {"top_growth": [
        {"location": "audioread/ffdec.py:120", "size_diff_mb": 812.5}]})
    lines.clear()
    (tmp_path / "b").mkdir()
    _Lib(tmp_path / "b", 60).run(monkeypatch)
    logged = [line for line in lines if "memory at" in line]
    assert [line.split(" memory at ")[1].split(":")[0] for line in logged] == ["25/60", "50/60"]
    assert "audioread/ffdec.py:120 +812.5 MB" in logged[0] and "process" in logged[0]
