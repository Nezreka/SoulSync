"""Regression tests for Milestone B (Phases 5-8) self-review fixes."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from core import tag_writer as TW
from core.metadata import field_locks as FL
from core.metadata import make_perfect as MP
from core.metadata import tag_health as THL
from core.metadata import tag_history as TH
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


def test_locked_empty_field_cannot_be_backfilled(tmp_path, monkeypatch):
    conn = sqlite3.connect(":memory:")
    FL.invalidate()
    monkeypatch.setattr(FL, "_open_conn", lambda: conn)
    # Prevent _all_locks_map from closing our in-memory connection.
    monkeypatch.setattr(
        FL, "_all_locks_maps",
        lambda c=None: ({FL.canonical_path_key(str(f)): frozenset({"mood"})}, {}),
    )

    f = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(f), {"title": "Track"})["success"]

    # Mood is currently empty and locked; write_tags_to_file must NOT backfill it.
    res = TW.write_tags_to_file(
        str(f),
        {"title": "Track Updated", "mood": "Energetic"},
        embed_cover=False,
    )
    assert res["success"] is True

    sym = get_mutagen_symbols()
    audio = sym.File(str(f))
    assert TF.read(audio, sym, "title") == ["Track Updated"]
    assert TF.read(audio, sym, "mood") == []
    conn.close()


def test_preview_reports_unchanged_action(tmp_path):
    f = make_audio(tmp_path, "mp3")
    assert TW.write_tag_fields(str(f), {"title": "Same", "label": "Warp"})["success"]

    prev = TH.preview_file_tag_changes(
        str(f),
        {"title": "Same", "label": "Ninja Tune", "mood": "Calm"},
        clear=("genre",),
    )
    by_field = {c["canonical"]: c for c in prev["changes"]}
    assert by_field["title"]["changed"] is False
    assert by_field["title"]["action"] == "unchanged"
    assert by_field["label"]["changed"] is True
    assert by_field["label"]["action"] == "replace"
    assert by_field["mood"]["changed"] is True
    assert by_field["mood"]["action"] == "add"
    assert by_field["genre"]["changed"] is False
    assert by_field["genre"]["action"] == "unchanged"


def test_resumed_make_it_perfect_shares_one_undo_batch(tmp_path):
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT, musicbrainz_id TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT,
            release_date TEXT, release_year INTEGER, label TEXT, image_url TEXT, musicbrainz_id TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER,
            title TEXT, isrc TEXT, bpm REAL, mood TEXT, copyright TEXT, musicbrainz_id TEXT, explicit INTEGER);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT, tags_json TEXT);
        CREATE TABLE lib2_track_analysis (track_id INTEGER PRIMARY KEY, bpm REAL, key TEXT);
        """
    )
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    f1 = make_audio(tmp_path / "a", "flac")
    f2 = make_audio(tmp_path / "b", "flac")
    assert TW.write_tag_fields(str(f1), {"title": "Orig 1"})["success"]
    assert TW.write_tag_fields(str(f2), {"title": "Orig 2"})["success"]

    conn.execute("INSERT INTO lib2_artists VALUES (1, 'Artist', NULL)")
    conn.execute("INSERT INTO lib2_albums VALUES (1, 1, 'Album', '2024', 2024, 'Warp', NULL, NULL)")
    conn.execute("INSERT INTO lib2_tracks VALUES (1, 1, 1, 'New 1', NULL, NULL, NULL, NULL, NULL, NULL)")
    conn.execute("INSERT INTO lib2_tracks VALUES (2, 1, 1, 'New 2', NULL, NULL, NULL, NULL, NULL, NULL)")
    conn.execute("INSERT INTO lib2_track_files VALUES (1, 1, ?, NULL)", (str(f1),))
    conn.execute("INSERT INTO lib2_track_files VALUES (2, 2, ?, NULL)", (str(f2),))
    conn.commit()

    calls = {"n": 0}

    def _yield_after_first():
        calls["n"] += 1
        return calls["n"] > 1

    r1 = MP.run_make_it_perfect(conn, "album", 1, should_yield=_yield_after_first)
    assert r1["status"] == "paused"
    r2 = MP.run_make_it_perfect(conn, "album", 1, run_id=r1["run_id"])
    assert r2["status"] == "completed"
    # Both halves share one batch_id.
    assert r1["batch_id"] and r2["batch_id"] == r1["batch_id"]

    # One single undo reverts BOTH track 1 and track 2.
    undo = TH.undo_tag_batch(conn, r2["batch_id"])
    assert undo["success"] is True
    assert undo["restored_files"] == 2
    sym = get_mutagen_symbols()
    assert TF.read(sym.File(str(f1)), sym, "title") == ["Orig 1"]
    assert TF.read(sym.File(str(f2)), sym, "title") == ["Orig 2"]
    conn.close()


def test_empty_album_health_still_deducts_open_findings():
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, image_url TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, tags_json TEXT);
        CREATE TABLE repair_findings (id INTEGER PRIMARY KEY, job_id TEXT, status TEXT,
            entity_type TEXT, entity_id TEXT);
        """
    )
    conn.execute("INSERT INTO lib2_albums VALUES (1, 'https://example.com/c.jpg')")
    conn.execute("INSERT INTO repair_findings VALUES (1, 'missing_cover_art', 'pending', 'album', 'lib2:1')")
    conn.execute("INSERT INTO repair_findings VALUES (2, 'metadata_gap_filler', 'pending', 'album', 'lib2:1')")
    conn.commit()

    h = THL.album_tag_health(conn, 1)
    assert h["score"] == 92
    assert len(h["open_findings"]) == 2
    conn.close()
