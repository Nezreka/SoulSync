"""#2864: FLACs converted to Opus in place after import. The record still
named 'Song.flac', the dead file tool listed 800 of them, and a rescan never
followed them: path drift only took a file in the same format. Now the exact
same name in another audio format is followed, and the row's facts are read
from the new file."""

from __future__ import annotations

import pytest

from core.library2 import path_drift as PD
from core.library2.schema import ensure_library_v2_schema
from tests.lib2_seed import row_conn


def test_the_same_name_in_another_format_is_followed():
    match = PD.match_drifted_filename("03 - Song.flac", ["03 - Song.opus", "cover.jpg"], converted=True)
    assert match.status == "proposed" and match.basename == "03 - Song.opus"


def test_the_same_format_still_wins():
    # a rename in the same format is the stronger match: the converted rule
    # is only asked when nothing else qualifies
    match = PD.match_drifted_filename("01-03 - Song.flac", ["03 - Song.flac", "01-03 - Song.opus"],
                                 converted=True)
    assert match.status == "proposed" and match.basename == "03 - Song.flac"


def test_two_converted_copies_are_left_for_a_person():
    match = PD.match_drifted_filename("03 - Song.flac", ["03 - Song.opus", "03 - Song.mp3"], converted=True)
    assert match.status == "ambiguous" and match.basename is None
    assert sorted(match.alternatives) == ["03 - Song.mp3", "03 - Song.opus"]


@pytest.mark.parametrize("listing", [
    ["03 - Song (live).opus"],        # another song
    ["03 - Song.opus.part"],          # not finished
    ["03 - Song.txt", "03 - Song.lrc"],  # not audio
    ["04 - Other.opus"],
])
def test_nothing_else_is_taken_for_it(listing):
    assert PD.match_drifted_filename("03 - Song.flac", listing, converted=True).status == "no_candidate"


def test_only_a_caller_that_checks_ownership_asks():
    # the "is this a drift, not a miss" probe has no row to check against: a
    # lossy copy with its own row must not keep a dead FLAC from going missing
    assert PD.match_drifted_filename("03 - Song.flac", ["03 - Song.mp3"]).status == "no_candidate"


def test_the_scan_follows_a_converted_file_and_skips_an_owned_copy(converted, monkeypatch):
    db, conn, file_id, real = converted
    import os
    monkeypatch.setattr("core.library2.paths.resolve_lib2_directory",
                        lambda path, config_manager=None: os.path.dirname(real))
    report = PD.scan_path_drift(db, file_ids=[file_id], limit=5)
    assert [e["file_id"] for e in report["proposals"]] == [file_id]
    # a lossy copy SoulSync made has a row of its own: never taken for this one
    conn.execute("INSERT INTO lib2_track_files(track_id, path) SELECT track_id, ? FROM lib2_track_files"
                 " WHERE id=?", (real, file_id))
    conn.commit()
    report = PD.scan_path_drift(db, file_ids=[file_id], limit=5)
    assert report["proposals"] == []
    assert [e["status"] for e in report["unresolved"]] == ["claimed"]


@pytest.fixture
def converted(tmp_path, monkeypatch):
    album = tmp_path / "music" / "Artist" / "Album"
    album.mkdir(parents=True)
    real = album / "03 - Song.opus"
    real.write_bytes(b"o" * 4321)
    stored = str(album / "03 - Song.flac")
    db_path = str(tmp_path / "lib2.db")
    conn = row_conn(db_path)
    ensure_library_v2_schema(conn)
    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists(name) VALUES('Artist')")
    cur.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'Album')", (cur.lastrowid,))
    cur.execute("INSERT INTO lib2_tracks(album_id, title, track_number) VALUES(?, 'Song', 3)", (cur.lastrowid,))
    cur.execute(
        "INSERT INTO lib2_track_files(track_id, path, size, format, bitrate, bit_depth, sample_rate,"
        " quality_tier, content_hash, file_state) VALUES(?,?,?,?,?,?,?,?,?,'missing_confirmed')",
        (cur.lastrowid, stored, 30_000_000, "flac", 1000, 24, 96000, "lossless", "abc"))
    file_id = cur.lastrowid
    conn.commit()

    class _DB:
        database_path = db_path

        def _get_connection(self):
            return row_conn(db_path)

    monkeypatch.setattr("core.library2.paths.resolve_lib2_path",
                        lambda path, config_manager=None: path if path == str(real) else None)
    yield _DB(), conn, file_id, str(real)
    conn.close()


def test_the_repoint_reads_the_new_files_facts(converted, monkeypatch):
    db, conn, file_id, real = converted
    from core.quality.model import AudioQuality
    monkeypatch.setattr("core.imports.file_ops.probe_audio_quality",
                        lambda p: AudioQuality(format="opus", bitrate=160, sample_rate=48000))
    assert PD.apply_path_drift_fix(db, file_id, real)["success"] is True
    row = conn.execute("SELECT * FROM lib2_track_files WHERE id=?", (file_id,)).fetchone()
    assert row["path"] == real and row["file_state"] == "active"
    assert row["format"] == "opus" and row["bitrate"] == 160 and row["sample_rate"] == 48000
    assert row["bit_depth"] is None and row["size"] == 4321
    assert row["quality_tier"] != "lossless" and row["content_hash"] is None


def test_an_unreadable_new_file_still_says_its_format(converted, monkeypatch):
    db, conn, file_id, real = converted
    monkeypatch.setattr("core.imports.file_ops.probe_audio_quality", lambda p: None)
    assert PD.apply_path_drift_fix(db, file_id, real)["success"] is True
    row = conn.execute("SELECT format, bitrate, quality_tier FROM lib2_track_files WHERE id=?",
                       (file_id,)).fetchone()
    assert row["format"] == "opus" and row["bitrate"] is None and row["quality_tier"] != "lossless"


def test_a_same_format_repoint_keeps_its_facts(tmp_path, monkeypatch):
    # the old rename case is untouched: no probe, the row keeps what it had
    album = tmp_path / "a"
    album.mkdir()
    real = album / "03 - Song.flac"
    real.write_bytes(b"f")
    db_path = str(tmp_path / "l.db")
    conn = row_conn(db_path)
    ensure_library_v2_schema(conn)
    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists(name) VALUES('A')")
    cur.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'B')", (cur.lastrowid,))
    cur.execute("INSERT INTO lib2_tracks(album_id, title, track_number) VALUES(?, 'Song', 3)", (cur.lastrowid,))
    cur.execute("INSERT INTO lib2_track_files(track_id, path, format, bitrate) VALUES(?,?,?,?)",
                (cur.lastrowid, str(album / "01-03 - Song.flac"), "flac", 1000))
    file_id = cur.lastrowid
    conn.commit()

    class _DB:
        def _get_connection(self):
            return row_conn(db_path)

    monkeypatch.setattr("core.library2.paths.resolve_lib2_path",
                        lambda path, config_manager=None: path if path == str(real) else None)
    monkeypatch.setattr("core.imports.file_ops.probe_audio_quality",
                        lambda p: (_ for _ in ()).throw(AssertionError("probed")))
    assert PD.apply_path_drift_fix(_DB(), file_id, str(real))["success"] is True
    row = conn.execute("SELECT format, bitrate FROM lib2_track_files WHERE id=?", (file_id,)).fetchone()
    assert row["format"] == "flac" and row["bitrate"] == 1000
    conn.close()
