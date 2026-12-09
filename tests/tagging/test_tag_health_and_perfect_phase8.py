"""Phase 8 tests: Library Tag Health score, per-album badges, and resumable
governor-aware 'Make it perfect' with preview, per-field lock respect, and
one-click batch undo."""
from __future__ import annotations

import json
import sqlite3

import mutagen
import pytest

from core import tag_writer as TW
from core.metadata import consensus as CS
from core.metadata import field_locks as FL
from core.metadata import make_perfect as MP
from core.metadata import tag_health as THL
from core.metadata import tag_history as TH
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import PNG_1PX, make_audio


@pytest.fixture()
def perfect_db(tmp_path, monkeypatch):
    db_path = tmp_path / "perfect.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT, musicbrainz_id TEXT);
        CREATE TABLE lib2_albums (
            id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT,
            release_date TEXT, year INTEGER, label TEXT, image_url TEXT, musicbrainz_id TEXT
        );
        CREATE TABLE lib2_tracks (
            id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER, title TEXT,
            isrc TEXT, bpm REAL, mood TEXT, copyright TEXT, musicbrainz_id TEXT, explicit INTEGER
        );
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT, tags_json TEXT);
        CREATE TABLE lib2_track_analysis (track_id INTEGER PRIMARY KEY, bpm REAL, camelot_key TEXT);
        CREATE TABLE repair_findings (
            id INTEGER PRIMARY KEY, job_id TEXT, entity_type TEXT, entity_id TEXT, status TEXT
        );
    """)
    conn.commit()
    FL.invalidate()
    monkeypatch.setattr(FL, "_open_conn", lambda: sqlite3.connect(str(db_path)))
    yield conn
    conn.close()
    FL.invalidate()


def test_library_and_album_tag_health_scores_and_badges(perfect_db):
    perfect_db.execute("INSERT INTO lib2_artists VALUES (1, 'Daft Punk', 'mb-art-1')")
    # Album 1: fully tagged ("perfect" badge)
    perfect_db.execute("INSERT INTO lib2_albums VALUES (1, 1, 'Discovery', '2001-03-12', 2001, 'Virgin', 'http://img', 'mb-alb-1')")
    perfect_db.execute("INSERT INTO lib2_tracks VALUES (1, 1, 1, 'One More Time', 'GBDUW0000053', 123, 'Joyful', '(c) Virgin', 'mb-rec-1', 0)")
    full_tags = {
        "title": "One More Time", "artist": "Daft Punk", "album": "Discovery", "date": "2001-03-12",
        "isrc": "GBDUW0000053", "musicbrainz_trackid": "mb-rec-1",
        "synced_lyrics": "[00:01.00]One more time", "replaygain_track_gain": "-6.2 dB",
        "bpm": "123", "key": "8B", "has_picture": True,
    }
    perfect_db.execute("INSERT INTO lib2_track_files VALUES (1, 1, '/a.flac', ?)", (json.dumps(full_tags),))

    # Album 2: bare tags + pending findings matching RepairWorker shape ("incomplete" badge)
    perfect_db.execute("INSERT INTO lib2_albums VALUES (2, 1, 'Homework', NULL, NULL, NULL, NULL, NULL)")
    perfect_db.execute("INSERT INTO lib2_tracks VALUES (2, 2, 1, 'Da Funk', NULL, NULL, NULL, NULL, NULL, 0)")
    perfect_db.execute("INSERT INTO lib2_track_files VALUES (2, 2, '/b.flac', ?)", (json.dumps({"title": "Da Funk"}),))
    perfect_db.execute("INSERT INTO repair_findings VALUES (1, 'missing_cover_art', 'album', 'lib2:2', 'pending')")
    perfect_db.execute("INSERT INTO repair_findings VALUES (2, 'missing_lyrics', 'album', 'lib2:2', 'pending')")
    perfect_db.commit()

    badges = THL.albums_tag_health_batch(perfect_db, [1, 2])
    assert badges[1]["score"] == 100
    assert badges[1]["badge"] == "perfect"
    assert badges[1]["grade"] == "A+"
    assert badges[1]["missing"] == []

    assert badges[2]["score"] < 50
    assert badges[2]["badge"] == "incomplete"
    assert "cover_art" in badges[2]["missing"]
    assert "synced_lyrics" in badges[2]["missing"]
    assert "missing_cover_art" in badges[2]["open_findings"]

    lib = THL.library_tag_health(perfect_db, use_cache=False)
    assert lib["total_albums"] == 2
    assert lib["open_issue_count"] == 2
    # 1/2 albums missing cover art (min(40, 100*0.5*3)=40) + 1/2 tracks missing lyrics (min(40, 100*0.5*1.5)=40) => score 20
    assert lib["score"] == 20
    assert lib["grade"] == "F"
    assert any(c["job_id"] == "missing_cover_art" and c["fix_action"] == "fill_cover_art" for c in lib["categories"])


def test_make_it_perfect_dry_run_apply_governor_resume_and_undo(tmp_path, perfect_db):
    (tmp_path / "t1").mkdir()
    (tmp_path / "t2").mkdir()
    f1 = make_audio(tmp_path / "t1", "flac")
    f2 = make_audio(tmp_path / "t2", "mp3")
    assert TW.write_tag_fields(str(f1), {"title": "Old 1", "label": "Hand Locked Label"})["success"]
    assert TW.write_tag_fields(str(f2), {"title": "Old 2"})["success"]

    perfect_db.execute("INSERT INTO lib2_artists VALUES (1, 'Aphex Twin', '11111111-2222-3333-4444-555555555501')")
    perfect_db.execute("INSERT INTO lib2_albums VALUES (1, 1, 'Syro', '2014-09-19', 2014, 'Warp', NULL, '11111111-2222-3333-4444-555555555502')")
    perfect_db.execute("INSERT INTO lib2_tracks VALUES (1, 1, 1, 'minipops 67', 'GBBPW1400001', NULL, 'Hypnotic', '(c) Warp', '11111111-2222-3333-4444-555555555503', 0)")
    perfect_db.execute("INSERT INTO lib2_tracks VALUES (2, 1, 1, 'XMAS_EVET10', 'GBBPW1400002', NULL, 'Kinetic', '(c) Warp', '11111111-2222-3333-4444-555555555504', 0)")
    perfect_db.execute("INSERT INTO lib2_track_files VALUES (1, 1, ?, NULL)", (str(f1),))
    perfect_db.execute("INSERT INTO lib2_track_files VALUES (2, 2, ?, NULL)", (str(f2),))
    perfect_db.execute("INSERT INTO lib2_track_analysis VALUES (1, 120.0, '8A')")
    perfect_db.execute("INSERT INTO lib2_track_analysis VALUES (2, 134.0, '9B')")

    # Record consensus provenance for producer on track 1.
    CS.record_field_provenance(perfect_db, 1, "producer", "Richard D. James", ["musicbrainz", "qobuz"], 0.96)
    # Lock label on track 1 so Make it perfect leaves it untouched.
    FL.lock_field(perfect_db, str(f1), "label", track_id=1)
    perfect_db.commit()

    # 1. Dry-run previews without modifying files.
    f1_before = f1.read_bytes()
    dry = MP.run_make_it_perfect(perfect_db, "album", 1, dry_run=True)
    assert dry["success"] is True
    assert dry["dry_run"] is True
    assert dry["total_tracks"] == 2
    assert f1.read_bytes() == f1_before

    # 2. Governor yields after 1 track -> status='paused' at last_track_id=1.
    calls = {"n": 0}
    def _yield_after_one():
        calls["n"] += 1
        return calls["n"] > 1

    part1 = MP.run_make_it_perfect(
        perfect_db, "album", 1,
        should_yield=_yield_after_one,
        cover_provider=lambda _r: (PNG_1PX, "image/png"),
        lyrics_provider=lambda _r: "[00:01.00]Synced line",
    )
    perfect_db.commit()
    assert part1["status"] == "paused"
    assert part1["processed_tracks"] == 1
    assert part1["last_track_id"] == 1
    assert part1["batch_id"] is not None

    symbols = get_mutagen_symbols()
    a1 = mutagen.File(str(f1))
    assert TF.read(a1, symbols, "title") == ["minipops 67"]
    assert TF.read(a1, symbols, "label") == ["Hand Locked Label"]  # lock respected!
    assert TF.read(a1, symbols, "producer") == ["Richard D. James"]  # from provenance!
    assert TF.read(a1, symbols, "bpm") == ["120"]  # from analysis!
    assert TF.read(a1, symbols, "key") == ["8A"]  # from analysis!
    assert TF.read(a1, symbols, "synced_lyrics") == ["[00:01.00]Synced line"]
    # Track 2 hasn't been touched yet.
    assert TF.read(mutagen.File(str(f2)), symbols, "title") == ["Old 2"]

    # 3. Resume the paused run -> finishes track 2!
    part2 = MP.run_make_it_perfect(
        perfect_db, "album", 1,
        run_id=part1["run_id"],
        cover_provider=lambda _r: (PNG_1PX, "image/png"),
    )
    perfect_db.commit()
    assert part2["status"] == "completed"
    assert part2["processed_tracks"] == 2
    assert TF.read(mutagen.File(str(f2)), symbols, "title") == ["XMAS_EVET10"]
    assert TF.read(mutagen.File(str(f2)), symbols, "bpm") == ["134"]

    # 4. One-click undo on part 1's batch restores track 1 back to Old 1!
    undone = TH.undo_tag_batch(perfect_db, part1["batch_id"])
    perfect_db.commit()
    assert undone["success"] is True
    assert TF.read(mutagen.File(str(f1)), symbols, "title") == ["Old 1"]
    assert TF.read(mutagen.File(str(f1)), symbols, "producer") == []
