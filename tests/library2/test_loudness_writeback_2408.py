"""#2408: the loudness check can be turned off, and what it measured reaches
the files. with "Apply ReplayGain tags" off the worker measures and keeps it
in the db; turning the switch on later used to change nothing (the backlog
skips measured files), Write Tags never wrote ReplayGain, and the Filler ran
ffmpeg again on a file the db already had numbers for."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from core import loudness as L
from core.library2 import loudness_worker as W

_ROOT = Path(__file__).resolve().parents[2]
_LOUD = {"/m/01.flac": {"integrated_lufs": -10.0, "true_peak_db": -1.0},
         "/m/02.flac": {"integrated_lufs": -14.0, "true_peak_db": -3.0}}


def _views(conn):
    album = conn.execute("SELECT id FROM lib2_albums WHERE title='Views'").fetchone()[0]
    rows = conn.execute("SELECT id, title FROM lib2_tracks WHERE album_id=? ORDER BY track_number",
                        (album,)).fetchall()
    hotline = [r["id"] for r in rows if r["title"] == "Hotline Bling"][0]
    conn.execute("INSERT INTO lib2_track_files(track_id, path, format) VALUES(?, '/m/02.flac', 'flac')", (hotline,))
    conn.commit()
    files = []
    for r in rows:
        f = conn.execute("SELECT id, path FROM lib2_track_files WHERE track_id=? ORDER BY id LIMIT 1",
                         (r["id"],)).fetchone()
        files.append((r["id"], f["id"], f["path"]))
    return album, files


def _tags(monkeypatch, tagged=None):
    tagged = tagged or {}
    monkeypatch.setattr("core.replaygain.read_replaygain_tags", lambda path: tagged.get(path, {}))


def _writes(monkeypatch):
    writes, reread = [], []
    monkeypatch.setattr("core.library2.tag_cache.read_and_persist_tag_cache",
                        lambda conn, fid, path: reread.append((fid, path)) or True)

    def write(path, track_gain, track_peak_db, album_gain=None, album_peak_db=None):
        writes.append((path, track_gain, track_peak_db, album_gain, album_peak_db))
        return True
    monkeypatch.setattr("core.replaygain.write_replaygain_tags", write)
    return writes, reread


def _measured_with_writing_off(legacy_db, conn, monkeypatch):
    """the state the issue describes: measured, kept in the db, file untouched"""
    album, files = _views(conn)
    _tags(monkeypatch)
    out = W.measure_album(legacy_db, album, measure=lambda p: _LOUD[p], resolve=lambda p: p,
                          reference=-18.0)
    assert out["measured"] == 2 and "written" not in out
    return album, files


def _never_measure(p):
    raise AssertionError("ffmpeg ran again on a file the db already measured")


class _Cfg:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


# ── the worker catches up on what it measured earlier ──

def test_measured_files_still_missing_replaygain_are_queued(legacy_db, imported_conn, monkeypatch):
    _, files = _measured_with_writing_off(legacy_db, imported_conn, monkeypatch)
    queued = [r["file_id"] for r in W.next_unwritten(imported_conn, 0)]
    assert queued == sorted(f[1] for f in files)
    # once the tag cache has replaygain, the album's too, the file leaves the queue
    imported_conn.execute("UPDATE lib2_track_files SET tags_json='{\"replaygain_track_gain\": \"-8 dB\", "
                          "\"replaygain_album_gain\": \"-6 dB\"}' WHERE id=?", (files[0][1],))
    imported_conn.commit()
    assert [r["file_id"] for r in W.next_unwritten(imported_conn, 0)] == [files[1][1]]


def test_a_stored_measurement_is_written_without_measuring_again(legacy_db, imported_conn, monkeypatch):
    _, files = _measured_with_writing_off(legacy_db, imported_conn, monkeypatch)
    writes, reread = _writes(monkeypatch)
    for track_id, file_id, path in files:
        assert W.write_stored(legacy_db, file_id, track_id, path, resolve=lambda p: p, reference=-18.0)
    by_path = {w[0]: w for w in writes}
    assert by_path["/m/01.flac"][1:3] == (-8.0, -1.0)
    assert by_path["/m/02.flac"][1:3] == (-4.0, -3.0)
    # the album gain the db worked out goes in too
    got = L.for_files(imported_conn, [files[0][1]], reference=-18.0)[files[0][1]]
    assert by_path["/m/01.flac"][3] == got["album_gain"] is not None
    assert sorted(reread) == sorted((f[1], f[2]) for f in files)


def test_a_new_target_moves_the_stored_gain(legacy_db, imported_conn, monkeypatch):
    _, files = _measured_with_writing_off(legacy_db, imported_conn, monkeypatch)
    writes, _ = _writes(monkeypatch)
    track_id, file_id, path = files[0]
    assert W.write_stored(legacy_db, file_id, track_id, path, resolve=lambda p: p, reference=-14.0)
    assert writes[0][1] == -4.0


def test_a_file_that_has_replaygain_keeps_its_own(legacy_db, imported_conn, monkeypatch):
    _, files = _measured_with_writing_off(legacy_db, imported_conn, monkeypatch)
    writes, reread = _writes(monkeypatch)
    _tags(monkeypatch, {"/m/01.flac": {"track_gain": "-3.00 dB"}})
    track_id, file_id, path = files[0]
    assert W.write_stored(legacy_db, file_id, track_id, path, resolve=lambda p: p, reference=-18.0) is False
    assert writes == []
    # its tags are read into the cache, so it isn't looked at again
    assert reread == [(file_id, path)]


def test_a_file_never_measured_here_is_left_alone(legacy_db, imported_conn, monkeypatch):
    _, files = _views(imported_conn)
    _tags(monkeypatch)
    writes, _ = _writes(monkeypatch)
    track_id, file_id, path = files[0]
    assert W.write_stored(legacy_db, file_id, track_id, path, resolve=lambda p: p, reference=-18.0) is False
    assert writes == []


def test_turning_replaygain_on_later_writes_the_backlog_with_measuring_off(
        legacy_db, imported_conn, monkeypatch, tmp_path):
    """the loop itself: writing on, measuring off, ffmpeg must not run. Re-tag
    writes it, so the files are where the library says"""
    _, files = _measured_with_writing_off(legacy_db, imported_conn, monkeypatch)
    writes, _ = _writes(monkeypatch)
    local = {stored: tmp_path / stored.rsplit("/", 1)[1] for stored in _LOUD}
    for path in local.values():
        path.write_bytes(b"fake")
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path",
                        lambda raw, config_manager=None: str(local[raw]) if raw in local else None)
    monkeypatch.setattr("core.tag_writer.read_file_tags", lambda _p: {"error": None})
    monkeypatch.setattr(W, "BETWEEN_FILES_S", 0)
    monkeypatch.setattr(L, "reference_lufs", lambda config_manager=None: -18.0)
    cfg = _Cfg(**{W.WRITE_KEY: True, W.CONFIG_KEY: False})
    monkeypatch.setattr("core.metadata.common.get_config_manager", lambda: cfg)
    worker = W.LoudnessWorker(legacy_db, cfg, measure=_never_measure, resolve=lambda p: p,
                              ffmpeg_ok=lambda: True)
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) > 1:
            worker._stop.set()
    worker._sleep = sleep
    worker._run()
    assert sorted(w[0] for w in writes) == sorted(str(p) for p in local.values())
    assert worker.stats["written"] == 2


def test_measuring_off_measures_nothing(legacy_db, imported_conn, monkeypatch):
    _views(imported_conn)
    _tags(monkeypatch)
    cfg = _Cfg(**{W.WRITE_KEY: False, W.CONFIG_KEY: False})
    worker = W.LoudnessWorker(legacy_db, cfg, measure=_never_measure, resolve=lambda p: p,
                              ffmpeg_ok=lambda: True)
    calls = []

    def sleep(seconds):
        calls.append(seconds)
        if len(calls) > 2:
            worker._stop.set()
    worker._sleep = sleep
    worker._run()
    assert worker.stats["measured"] == 0 and worker.status()["enabled"] is False


def test_writes_on_reads_the_replaygain_switch():
    assert W.writes_on(_Cfg(**{"post_processing.replaygain_enabled": True})) is True
    assert W.writes_on(_Cfg()) is False


# ── the ReplayGain Filler uses what's stored ──

def test_the_filler_writes_the_stored_measurement_without_ffmpeg(legacy_db, imported_conn, monkeypatch, tmp_path):
    from core.repair_worker import RepairWorker
    _, files = _measured_with_writing_off(legacy_db, imported_conn, monkeypatch)
    track_id, file_id, path = files[0]
    local = tmp_path / "01.flac"
    local.write_bytes(b"\x00" * 64)
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path",
                        lambda raw, config_manager=None: str(local))
    monkeypatch.setattr("core.replaygain.analyze_track", _never_measure)
    monkeypatch.setattr("core.replaygain.is_ffmpeg_available", lambda: False)
    monkeypatch.setattr("core.replaygain.RG_REFERENCE_LUFS", -18.0)
    writes, _ = _writes(monkeypatch)
    worker = RepairWorker(database=legacy_db)
    worker._config_manager = None
    res = worker._fix_missing_replaygain(
        "track", f"lib2:{track_id}", path,
        {"file_path": path, "library_v2": {"file_id": file_id}})
    assert res["success"] is True, res
    assert writes[0][:3] == (str(local), -8.0, -1.0)
    assert writes[0][3] is not None  # the album gain too


def test_the_filler_still_measures_a_file_with_nothing_stored(legacy_db, imported_conn, monkeypatch, tmp_path):
    from core.repair_worker import RepairWorker
    _, files = _views(imported_conn)
    track_id, file_id, path = files[0]
    local = tmp_path / "01.flac"
    local.write_bytes(b"\x00" * 64)
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path",
                        lambda raw, config_manager=None: str(local))
    monkeypatch.setattr("core.replaygain.analyze_track", lambda p: (-12.0, -1.5))
    monkeypatch.setattr("core.replaygain.is_ffmpeg_available", lambda: True)
    monkeypatch.setattr("core.replaygain.RG_REFERENCE_LUFS", -18.0)
    writes, _ = _writes(monkeypatch)
    worker = RepairWorker(database=legacy_db)
    worker._config_manager = None
    res = worker._fix_missing_replaygain(
        "track", f"lib2:{track_id}", path,
        {"file_path": path, "library_v2": {"file_id": file_id}})
    assert res["success"] is True and writes[0][1:3] == (-6.0, -1.5)


def test_the_filler_leaves_a_hand_tagged_file_alone(legacy_db, imported_conn, monkeypatch, tmp_path):
    """the Filler wrote ReplayGain into any file its finding named, a
    hand-tagged one too, outside the file lock Reorganize's mover holds.
    through Re-tag a hand-tagged file keeps its tags; the finding says why"""
    from database.music_database import MusicDatabase
    from core.repair_worker import RepairWorker
    _, files = _measured_with_writing_off(legacy_db, imported_conn, monkeypatch)
    track_id, file_id, path = files[0]
    local = tmp_path / "01.flac"
    local.write_bytes(b"\x00" * 64)
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path",
                        lambda raw, config_manager=None: str(local))
    monkeypatch.setattr("core.replaygain.analyze_track", _never_measure)
    monkeypatch.setattr("core.replaygain.RG_REFERENCE_LUFS", -18.0)
    monkeypatch.setattr(legacy_db, "manual_path_keys",
                        lambda: {MusicDatabase.manual_path_key(path)}, raising=False)
    writes, _ = _writes(monkeypatch)
    worker = RepairWorker(database=legacy_db)
    worker._config_manager = None
    res = worker._fix_missing_replaygain(
        "track", f"lib2:{track_id}", path,
        {"file_path": path, "library_v2": {"file_id": file_id}})
    assert res["success"] is False and "hand-tagged" in res["error"]
    assert writes == []


# ── Write Tags includes it ──

def _one_file_track(conn):
    track = conn.execute("SELECT id FROM lib2_tracks ORDER BY id LIMIT 1").fetchone()[0]
    conn.execute("DELETE FROM lib2_track_files WHERE track_id=?", (track,))
    conn.execute("INSERT INTO lib2_track_files(track_id, path, format) VALUES(?, '/m/t.flac', 'flac')", (track,))
    fid = conn.execute("SELECT id FROM lib2_track_files WHERE track_id=?", (track,)).fetchone()[0]
    conn.execute(f"""INSERT INTO {L.TABLE}(file_id, track_id, analyzed_at, integrated_lufs, true_peak_db,
                        track_gain, track_peak, reference_lufs, source)
                     VALUES(?, ?, 0, -12.0, -2.0, -6.0, 0.79, -18.0, 'measured')""", (fid, track))
    conn.commit()
    return track, fid


def _write_tags_setup(monkeypatch, tmp_path, *, on=True):
    from core.library2 import retag
    path = tmp_path / "t.flac"
    path.write_bytes(b"fake")
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path", lambda _p: str(path))
    monkeypatch.setattr("core.tag_writer.read_file_tags", lambda _p: {"error": None})
    monkeypatch.setattr("core.tag_writer.build_tag_diff", lambda *_a, **_kw: [])
    monkeypatch.setattr("core.metadata.common.get_config_manager",
                        lambda: _Cfg(**{W.WRITE_KEY: on}))
    monkeypatch.setattr(L, "reference_lufs", lambda config_manager=None: -18.0)
    _tags(monkeypatch)
    return retag, path


def test_write_tags_adds_the_stored_replaygain(legacy_db, imported_conn, monkeypatch, tmp_path):
    track, fid = _one_file_track(imported_conn)
    retag, path = _write_tags_setup(monkeypatch, tmp_path)
    writes, _ = _writes(monkeypatch)
    stats = retag.write_tags(legacy_db, [track], embed_cover=False)
    assert [w[:3] for w in writes] == [(str(path), -6.0, -2.0)]
    # nothing else changed, but the file was written: it isn't "already up to date"
    assert stats["written"] == 1 and stats["replaygain"] == 1


def test_write_tags_leaves_replaygain_alone_with_the_switch_off(legacy_db, imported_conn, monkeypatch, tmp_path):
    track, _ = _one_file_track(imported_conn)
    retag, _ = _write_tags_setup(monkeypatch, tmp_path, on=False)
    writes, _ = _writes(monkeypatch)
    stats = retag.write_tags(legacy_db, [track], embed_cover=False)
    assert writes == [] and stats["skipped"] == 1


def test_write_tags_never_overwrites_a_files_replaygain(legacy_db, imported_conn, monkeypatch, tmp_path):
    track, _ = _one_file_track(imported_conn)
    retag, path = _write_tags_setup(monkeypatch, tmp_path)
    _tags(monkeypatch, {str(path): {"track_gain": "-1.00 dB"}})
    writes, _ = _writes(monkeypatch)
    retag.write_tags(legacy_db, [track], embed_cover=False)
    assert writes == []


# ── the off switch is in Settings and is saved ──

def test_the_loudness_switch_is_on_the_settings_page_and_saved():
    import re
    ws = (_ROOT / "web_server.py").read_text(encoding="utf-8")
    line = next(ln for ln in ws.splitlines() if "for service in [" in ln)
    assert "loudness" in set(re.findall(r"'([a-z0-9_]+)'", line))
    tsx = (_ROOT / "webui/src/features/settings/tabs/library-processing.tsx").read_text(encoding="utf-8")
    assert "store.set('loudness', 'measure_missing', event.target.checked)" in tsx
    assert W.CONFIG_KEY == "loudness.measure_missing"


def test_the_tasks_row_says_when_its_off(monkeypatch):
    from core import tasks
    monkeypatch.setattr(tasks, "_getters", {})
    worker = SimpleNamespace(paused=False, current=None, _enabled=lambda: False)
    monkeypatch.setattr(W, "_worker", worker)
    row = [r for r in tasks._simple_workers(0.0) if r["id"] == "loudness"][0]
    assert row["detail"] == "turned off in Settings"
    worker._enabled = lambda: True
    row = [r for r in tasks._simple_workers(0.0) if r["id"] == "loudness"][0]
    assert row["detail"] == "nothing to do"
