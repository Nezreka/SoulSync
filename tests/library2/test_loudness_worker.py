"""the background loudness measurer (core/library2/loudness_worker.py):
files whose tags carry ReplayGain are read, never measured; the rest are
measured an album at a time and the album gets its album gain; failures
are counted and given up on; a played song's album jumps the queue."""

from __future__ import annotations

from core import loudness as L
from core.library2 import loudness_worker as W


def _views(conn):
    """Views' two tracks with a file each: (album_id, [(track_id, file_id, path)])"""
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


def _no_tags(monkeypatch, tagged=None):
    tagged = tagged or {}
    monkeypatch.setattr("core.replaygain.read_replaygain_tags", lambda path: tagged.get(path, {}))


def test_an_album_is_measured_and_given_its_album_gain(legacy_db, imported_conn, monkeypatch):
    album, files = _views(imported_conn)
    _no_tags(monkeypatch)
    loud = {"/m/01.flac": {"integrated_lufs": -10.0, "true_peak_db": -1.0},
            "/m/02.flac": {"integrated_lufs": -14.0, "true_peak_db": -3.0}}
    out = W.measure_album(legacy_db, album, measure=lambda p: loud[p], resolve=lambda p: p, reference=-18.0)
    assert out["measured"] == 2 and out["failed"] == 0
    got = L.for_files(imported_conn, [f[1] for f in files], reference=-18.0)
    first, second = got[files[0][1]], got[files[1][1]]
    assert first["track_gain"] == -8.0 and second["track_gain"] == -4.0
    assert first["source"] == "measured"
    # one album gain for both, from the energy mean, and the album's loudest peak
    assert first["album_gain"] == second["album_gain"]
    assert -7.0 < first["album_gain"] < -6.0
    assert first["album_peak"] == second["album_peak"] == round(10 ** (-1 / 20), 6)


def test_a_file_whose_tags_have_gain_is_never_measured(legacy_db, imported_conn, monkeypatch):
    album, files = _views(imported_conn)
    _no_tags(monkeypatch, {"/m/01.flac": {"track_gain": "-6.00 dB", "track_peak": "0.9"}})
    measured = []

    def measure(p):
        measured.append(p)
        return {"integrated_lufs": -16.0, "true_peak_db": -2.0}

    out = W.measure_album(legacy_db, album, measure=measure, resolve=lambda p: p, reference=-18.0)
    assert measured == ["/m/02.flac"] and out["from_tags"] == 1
    got = L.for_files(imported_conn, [f[1] for f in files], reference=-18.0)
    assert got[files[0][1]]["track_gain"] == -6.0 and got[files[0][1]]["album_gain"] is not None
    # the file read is kept: the next pass skips it
    assert W.next_backlog_file(imported_conn, 0) is None or \
        W.next_backlog_file(imported_conn, 0)["id"] not in {f[1] for f in files}


def test_failures_are_counted_then_left_alone(legacy_db, imported_conn, monkeypatch):
    album, files = _views(imported_conn)
    _no_tags(monkeypatch)

    def broken(p):
        raise RuntimeError("ffmpeg couldn't read it")

    for _ in range(W.MAX_ATTEMPTS):
        W.measure_album(legacy_db, album, measure=broken, resolve=lambda p: p, reference=-18.0)
    row = imported_conn.execute(f"SELECT attempts, source, error FROM {L.TABLE} WHERE file_id=?",
                                (files[0][1],)).fetchone()
    assert (row["attempts"], row["source"]) == (W.MAX_ATTEMPTS, "failed") and "ffmpeg" in row["error"]
    calls = []
    W.measure_album(legacy_db, album, measure=lambda p: calls.append(p), resolve=lambda p: p, reference=-18.0)
    assert calls == []
    # a failure isn't loudness: the player gets nothing for it
    assert L.for_files(imported_conn, [files[0][1]], reference=-18.0) == {}


def test_a_file_out_of_reach_is_skipped_for_the_next_pass(legacy_db, imported_conn, monkeypatch):
    album, files = _views(imported_conn)
    _no_tags(monkeypatch)
    out = W.measure_album(legacy_db, album, measure=lambda p: {"integrated_lufs": -9.0, "true_peak_db": 0.0},
                          resolve=lambda p: None, reference=-18.0)
    assert out == {"measured": 0, "from_tags": 0, "failed": 0, "album": 0}
    assert W.next_backlog_file(imported_conn, 0) is not None


def test_the_backlog_walks_by_id_and_skips_tagged_and_measured(imported_conn):
    rows = imported_conn.execute("SELECT id FROM lib2_track_files ORDER BY id").fetchall()
    ids = [r["id"] for r in rows]
    assert W.next_backlog_file(imported_conn, 0)["id"] == ids[0]
    imported_conn.execute("UPDATE lib2_track_files SET tags_json='{\"replaygain_track_gain\": \"-5 dB\"}' "
                          "WHERE id=?", (ids[0],))
    imported_conn.commit()
    nxt = W.next_backlog_file(imported_conn, 0)
    assert nxt is None or nxt["id"] != ids[0]
    assert W.next_backlog_file(imported_conn, ids[-1]) is None


def test_a_played_song_jumps_the_queue_and_the_worker_pauses(legacy_db):
    worker = W.LoudnessWorker(legacy_db, None, ffmpeg_ok=lambda: True)
    worker.bump(5, 50)
    worker.bump(6, 60)
    worker.bump(5, 51)
    assert worker._next() == (5, 51)
    assert worker._next() == (6, 60)
    worker.pause()
    assert worker.paused and worker.status()["paused"]
    worker.resume()
    assert not worker.paused


def test_the_worker_is_paused_by_a_scan_like_the_others(legacy_db, monkeypatch):
    from api import database_admin
    for name in [n for n in vars(database_admin) if n.startswith("_") and n.endswith("_worker")
                 and n != "_loudness_worker" and getattr(database_admin, n) is None]:
        monkeypatch.setattr(database_admin, name, lambda: None)
    worker = W.LoudnessWorker(legacy_db, None)
    monkeypatch.setattr(W, "_worker", worker)
    assert database_admin._background_workers()["loudness"] is worker


# ── the measurement also goes into the file, through Re-tag ──

_LOUD = {"/m/01.flac": {"integrated_lufs": -10.0, "true_peak_db": -1.0},
         "/m/02.flac": {"integrated_lufs": -14.0, "true_peak_db": -3.0}}


def _on_disk(monkeypatch, tmp_path, *, on=True):
    """the two files exist where the library says, so Re-tag, the one writer
    of a library file's tags, can reach them. ``on``: "Apply ReplayGain
    tags". returns {local path: stored path}"""
    local = {}
    for stored in _LOUD:
        path = tmp_path / stored.rsplit("/", 1)[1]
        path.write_bytes(b"fake")
        local[stored] = str(path)
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path",
                        lambda raw, config_manager=None: local.get(raw))
    monkeypatch.setattr("core.tag_writer.read_file_tags", lambda _p: {"error": None})
    monkeypatch.setattr(W, "writes_on", lambda config_manager=None: on)
    monkeypatch.setattr(L, "reference_lufs", lambda config_manager=None: -18.0)
    return {v: k for k, v in local.items()}


def _writes(monkeypatch, stored_of):
    """(writes, tag cache reads), by stored path: what was written into which
    file, and which files' tags were read back afterwards"""
    writes, reread = [], []
    monkeypatch.setattr("core.library2.tag_cache.read_and_persist_tag_cache",
                        lambda conn, fid, path: reread.append((fid, stored_of.get(path, path))) or True)

    def write(path, track_gain, track_peak_db, album_gain=None, album_peak_db=None):
        writes.append((stored_of.get(path, path), track_gain, track_peak_db, album_gain, album_peak_db))
        return True
    monkeypatch.setattr("core.replaygain.write_replaygain_tags", write)
    return writes, reread


def test_with_replaygain_on_the_measurement_is_written_into_the_file(legacy_db, imported_conn, monkeypatch,
                                                                    tmp_path):
    album, files = _views(imported_conn)
    _no_tags(monkeypatch)
    writes, reread = _writes(monkeypatch, _on_disk(monkeypatch, tmp_path))
    out = W.measure_album(legacy_db, album, measure=lambda p: _LOUD[p], resolve=lambda p: p,
                          reference=-18.0, write_tags=True)
    assert out["written"] == 2
    by_path = {w[0]: w for w in writes}
    assert by_path["/m/01.flac"][1:3] == (-8.0, -1.0) and by_path["/m/02.flac"][1:3] == (-4.0, -3.0)
    # the album gain goes in too, the same one the db keeps, with the loudest peak in dB
    got = L.for_files(imported_conn, [f[1] for f in files], reference=-18.0)
    assert by_path["/m/01.flac"][3] == got[files[0][1]]["album_gain"]
    assert abs(by_path["/m/02.flac"][4] - (-1.0)) < 1e-3
    # and the tags are read back into the tag cache, as a rescan would
    assert sorted(reread) == sorted((f[1], f[2]) for f in files)


def test_with_replaygain_off_nothing_is_written(legacy_db, imported_conn, monkeypatch, tmp_path):
    album, files = _views(imported_conn)
    _no_tags(monkeypatch)
    writes, reread = _writes(monkeypatch, _on_disk(monkeypatch, tmp_path, on=False))
    out = W.measure_album(legacy_db, album, measure=lambda p: _LOUD[p], resolve=lambda p: p,
                          reference=-18.0)
    assert out["measured"] == 2 and writes == [] and reread == [] and "written" not in out
    # the db still has it
    assert L.for_files(imported_conn, [files[0][1]], reference=-18.0)[files[0][1]]["track_gain"] == -8.0


def test_the_worker_follows_the_import_switch(legacy_db):
    class Cfg:
        def __init__(self, on):
            self.on = on

        def get(self, key, default=None):
            return self.on if key == W.WRITE_KEY else default
    assert W.LoudnessWorker(legacy_db, Cfg(True))._write_tags() is True
    assert W.LoudnessWorker(legacy_db, Cfg(False))._write_tags() is False
    assert W.LoudnessWorker(legacy_db, None)._write_tags() is False


def test_a_hand_tagged_file_is_never_written(legacy_db, imported_conn, monkeypatch, tmp_path):
    from database.music_database import MusicDatabase
    album, files = _views(imported_conn)
    _no_tags(monkeypatch)
    writes, reread = _writes(monkeypatch, _on_disk(monkeypatch, tmp_path))
    monkeypatch.setattr(legacy_db, "manual_path_keys",
                        lambda: {MusicDatabase.manual_path_key("/m/01.flac")}, raising=False)
    # only the file itself: its album is checked separately below
    monkeypatch.setattr("core.library2.validation.album_is_hand_tagged", lambda conn, tid: False)
    out = W.measure_album(legacy_db, album, measure=lambda p: _LOUD[p], resolve=lambda p: p,
                          reference=-18.0, write_tags=True)
    assert [w[0] for w in writes] == ["/m/02.flac"] and out["written"] == 1
    # the db keeps the hand-tagged file's measurement all the same
    assert L.for_files(imported_conn, [files[0][1]], reference=-18.0)[files[0][1]]["track_gain"] == -8.0


def test_an_album_with_a_hand_tagged_file_is_left_alone(legacy_db, imported_conn, monkeypatch, tmp_path):
    from database.music_database import MusicDatabase
    album, files = _views(imported_conn)
    _no_tags(monkeypatch)
    writes, reread = _writes(monkeypatch, _on_disk(monkeypatch, tmp_path))
    imported_conn.execute("CREATE TABLE IF NOT EXISTS manual_metadata_files (path_key TEXT PRIMARY KEY)")
    imported_conn.execute("INSERT INTO manual_metadata_files(path_key) VALUES(?)",
                          (MusicDatabase.manual_path_key("/m/01.flac"),))
    imported_conn.commit()
    monkeypatch.setattr(legacy_db, "manual_path_keys", lambda: set(), raising=False)
    out = W.measure_album(legacy_db, album, measure=lambda p: _LOUD[p], resolve=lambda p: p,
                          reference=-18.0, write_tags=True)
    assert writes == [] and out["written"] == 0 and out["measured"] == 2


def test_a_locked_album_is_measured_but_not_written(legacy_db, imported_conn, monkeypatch, tmp_path):
    """#2046: a reviewed and locked album keeps its files as they are. the
    worker wrote past the lock before it went through Re-tag"""
    from core.library2 import locks
    album, files = _views(imported_conn)
    _no_tags(monkeypatch)
    writes, _ = _writes(monkeypatch, _on_disk(monkeypatch, tmp_path))
    locks.set_lock(imported_conn, "album", album, ["tags"])
    imported_conn.commit()
    locks.reset_for_tests()
    try:
        out = W.measure_album(legacy_db, album, measure=lambda p: _LOUD[p], resolve=lambda p: p,
                              reference=-18.0, write_tags=True)
    finally:
        locks.reset_for_tests()
    assert writes == [] and out["written"] == 0 and out["measured"] == 2
    # measured all the same: unlocking it later writes from the db
    assert L.for_files(imported_conn, [files[0][1]], reference=-18.0)[files[0][1]]["track_gain"] == -8.0
