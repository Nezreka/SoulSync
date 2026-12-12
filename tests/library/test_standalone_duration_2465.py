"""#2465: the standalone import never stored a track's length.

lib2_tracks.duration stayed NULL for every scanned song, and neither a refresh
nor "Use File Tags" filled it. the import now gives a new track its file's
length, Refresh & Scan (rescan_files) fills an empty one, and the daily
Quality Info Backfill picks up the rows that are still empty. a length that's
already there is never replaced."""

import struct
import wave
from contextlib import closing
from types import SimpleNamespace

import pytest
from mutagen import File as MutagenFile
from mutagen.id3 import TALB, TIT2, TPE1

from core.audio_length import file_length_ms


def _audio(tmp_path, suffix):
    """100 ms of silence, tagged so the import can name it"""
    path = tmp_path / ("Track" + suffix)
    if suffix == ".flac":
        streaminfo = bytearray(34)
        streaminfo[0:4] = struct.pack(">HH", 4096, 4096)
        streaminfo[10:18] = ((44100 << 44) | (1 << 41) | (15 << 36) | 4410).to_bytes(8, "big")
        path.write_bytes(b"fLaC\x80\x00\x00\x22" + streaminfo)
    else:
        with wave.open(str(path), "wb") as audio:
            audio.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
            audio.writeframes(bytes(4410 * 4))
    audio = MutagenFile(path)
    if audio.tags is None:
        audio.add_tags()
    if suffix == ".flac":
        audio["title"], audio["artist"], audio["album"] = ["Track"], ["Artist"], ["Album"]
    else:
        for frame in (TIT2(text=["Track"]), TPE1(text=["Artist"]), TALB(text=["Album"])):
            audio.tags.add(frame)
    audio.save()
    return path


@pytest.fixture(params=[".flac", ".wav"])
def library(tmp_path, monkeypatch, request):
    from api import database_admin as da
    from database.music_database import MusicDatabase

    path = _audio(tmp_path, request.param)
    db = MusicDatabase(str(tmp_path / "library.db"))
    monkeypatch.setattr(da, "get_database", lambda: db)
    monkeypatch.setattr("database.music_database.get_database", lambda: db, raising=False)
    monkeypatch.setattr(da, "config_manager", SimpleNamespace(get=lambda *args: str(tmp_path)))
    monkeypatch.setattr(da, "docker_resolve_path", lambda p: p)
    monkeypatch.setattr(da, "_db_update_phase_callback", lambda *args: None)
    monkeypatch.setattr(da, "_db_update_error_callback", pytest.fail)
    monkeypatch.setattr(da, "_db_update_finished_callback", lambda *args: None)
    da._run_soulsync_full_refresh()
    return SimpleNamespace(db=db, path=path)


def _durations(db):
    with closing(db._get_connection()) as conn:
        return [r[0] for r in conn.execute("SELECT duration FROM lib2_tracks")]


def _set_duration(db, value):
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET duration=?", (value,))
        conn.commit()


def test_the_length_reader_measures_and_refuses_junk(tmp_path):
    assert abs(file_length_ms(_audio(tmp_path, ".wav")) - 100) <= 2
    junk = tmp_path / "junk.mp3"
    junk.write_bytes(b"not audio at all")
    assert file_length_ms(junk) is None
    assert file_length_ms(tmp_path / "gone.flac") is None


def test_the_standalone_import_stores_the_length(library):
    [duration] = _durations(library.db)
    assert duration is not None and abs(duration - 100) <= 2


def test_refresh_fills_an_empty_length_and_keeps_one_that_is_there(library):
    from core.library2.scan import rescan_files

    _set_duration(library.db, None)
    rescan_files(library.db)
    assert abs(_durations(library.db)[0] - 100) <= 2
    # a catalogue's own length is never replaced by the file's
    _set_duration(library.db, 245000)
    rescan_files(library.db)
    assert _durations(library.db) == [245000]


def test_the_daily_backfill_picks_up_tracks_without_a_length(library):
    from core.repair_jobs.quality_info_backfill import _candidate_file_ids
    from core.library2.scan import rescan_files

    with closing(library.db._get_connection()) as conn:
        assert _candidate_file_ids(conn) == []
    _set_duration(library.db, None)
    with closing(library.db._get_connection()) as conn:
        ids = _candidate_file_ids(conn)
    assert len(ids) == 1
    rescan_files(library.db, file_ids=ids)
    with closing(library.db._get_connection()) as conn:
        assert _candidate_file_ids(conn) == []


def test_an_unreadable_file_is_not_probed_every_day(library):
    from core.repair_jobs import quality_info_backfill as job

    _set_duration(library.db, None)
    library.path.write_bytes(b"damaged")
    with closing(library.db._get_connection()) as conn:
        ids = job._candidate_file_ids(conn)
        conn.execute("UPDATE lib2_track_files SET size=?", (len(b"damaged"),))
        conn.commit()
    job._record_misses(library.db, ids)
    with closing(library.db._get_connection()) as conn:
        assert job._candidate_file_ids(conn) == []


def test_the_import_link_fills_an_empty_length_without_a_scan(library):
    """a download links its file without a rescan after it: the link itself
    must give a new track its length, and never replace one"""
    from core.library2.autolink import _fill_track_length

    _set_duration(library.db, None)
    with closing(library.db._get_connection()) as conn:
        track_id = conn.execute("SELECT id FROM lib2_tracks").fetchone()[0]
        _fill_track_length(conn, track_id, str(library.path))
        conn.commit()
    assert abs(_durations(library.db)[0] - 100) <= 2
    _set_duration(library.db, 245000)
    with closing(library.db._get_connection()) as conn:
        _fill_track_length(conn, track_id, str(library.path))
        conn.commit()
    assert _durations(library.db) == [245000]
