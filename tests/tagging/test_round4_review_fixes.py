"""Regression tests for Round 4 of scrap/TAGGING_V2_REVIEW.md (Claude's review).

Each test fails without its corresponding fix:
1. Renaming an artist whose name contains a separator ("Simon & Garfunkel",
   "Earth, Wind & Fire", "Lil Nas X", "AC/DC", "Tyler, the Creator") updates
   multi-artist strings without cutting the name apart, while "Drake" still
   ignores "Drake Bell".
2. Retag undo preserves exact multi-value lists for both `genre` (2 genres)
   and `artists` (2 ARTISTS entries) via write_tag_fields(return_before=True).
3. Make it perfect: paged dry_run preview (`limit` + `after_track_id`),
   governor `should_yield` wiring, and `409 Conflict` when an overlapping run
   is already active.
4. `library_tag_health` 30s TTL cache serves cached result until invalidated.
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest
from flask import Flask

from api.library_v2 import register_library_v2_routes
from core import tag_writer as TW
from core.library2 import override_write_through as OWT
from core.metadata import make_perfect as MP
from core.metadata import tag_health as THL
from core.metadata import tag_history as TH
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


@pytest.mark.parametrize(
    "current,old_name,new_name,expected",
    [
        ("Simon & Garfunkel, Paul Simon", "Simon & Garfunkel", "S & G", "S & G, Paul Simon"),
        ("Earth, Wind & Fire feat. Chaka Khan", "Earth, Wind & Fire", "EWF", "EWF feat. Chaka Khan"),
        ("Lil Nas X, Billy Ray Cyrus", "Lil Nas X", "Montero", "Montero, Billy Ray Cyrus"),
        ("AC/DC with Axl Rose", "AC/DC", "AC-DC", "AC-DC with Axl Rose"),
        ("Tyler, the Creator & Kali Uchis", "Tyler, the Creator", "Tyler Okonma", "Tyler Okonma & Kali Uchis"),
        ("Drake Bell, Josh Peck", "Drake", "Aubrey", "Drake Bell, Josh Peck"),
        ("Paul Simon, Simon & Garfunkel", "Simon & Garfunkel", "S & G", "Paul Simon, S & G"),
    ],
)
def test_r4_fix1_artist_names_with_separators(current, old_name, new_name, expected):
    assert OWT._replace_artist_in_text(current, old_name, new_name) == expected


def test_r4_fix2_retag_undo_restores_exact_multi_value_genres_and_artists(tmp_path):
    conn = sqlite3.connect(":memory:")
    f = make_audio(tmp_path, "flac")
    sym = get_mutagen_symbols()

    # Seed file with TWO multi-value genres and TWO multi-value ARTISTS entries.
    audio = sym.File(str(f))
    TF.write(audio, sym, "genre", ["Electronic", "Ambient"])
    TF.write(audio, sym, "artists", ["Aphex Twin", "Squarepusher"])
    audio.save()

    assert TF.read(sym.File(str(f)), sym, "genre") == ["Electronic", "Ambient"]
    assert TF.read(sym.File(str(f)), sym, "artists") == ["Aphex Twin", "Squarepusher"]

    # Simulate retag writing single values with return_before=True (zero extra opens).
    res = TW.write_tag_fields(
        str(f),
        {"genre": "Pop", "artists": ["Solo"]},
        return_before=True,
    )
    assert res["success"] is True
    before = res["before_values"]
    assert before["genre"] == ["Electronic", "Ambient"]
    assert before["artists"] == ["Aphex Twin", "Squarepusher"]

    bid = TH.record_external_batch(
        conn,
        label="Retag multi-value test",
        changes=[
            (1, str(f), "genre", before["genre"], ["Pop"]),
            (1, str(f), "artists", before["artists"], ["Solo"]),
        ],
    )
    conn.commit()
    assert bid

    # Undo must restore BOTH exact multi-value lists!
    undo = TH.undo_tag_batch(conn, bid)
    assert undo["success"] is True
    after_undo = sym.File(str(f))
    assert TF.read(after_undo, sym, "genre") == ["Electronic", "Ambient"]
    assert TF.read(after_undo, sym, "artists") == ["Aphex Twin", "Squarepusher"]
    conn.close()


def test_r4_fix3_make_it_perfect_paged_preview_governor_and_overlap_409(tmp_path, monkeypatch):
    db_path = tmp_path / "r4_mp.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT, musicbrainz_id TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT,
            release_date TEXT, year INTEGER, label TEXT, image_url TEXT, musicbrainz_id TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER,
            title TEXT, isrc TEXT, bpm REAL, mood TEXT, copyright TEXT, musicbrainz_id TEXT, explicit INTEGER);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT, tags_json TEXT);
        """
    )
    conn.execute("INSERT INTO lib2_artists VALUES (1, 'A', NULL)")
    conn.execute("INSERT INTO lib2_albums VALUES (1, 1, 'Alb', '2024', 2024, 'Warp', NULL, NULL)")
    for i in (1, 2, 3):
        sub = tmp_path / f"t{i}"
        sub.mkdir()
        fp = make_audio(sub, "flac")
        conn.execute("INSERT INTO lib2_tracks VALUES (?, 1, 1, ?, NULL, NULL, NULL, NULL, NULL, NULL)", (i, f"Track {i}"))
        conn.execute("INSERT INTO lib2_track_files VALUES (?, ?, ?, '{}')", (i, i, str(fp)))
    conn.commit()
    conn.close()

    class _DB:
        def _get_connection(self):
            c = sqlite3.connect(str(db_path))
            c.row_factory = sqlite3.Row
            return c

    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: _DB(), config_get=lambda k, d=None: d)
    client = app.test_client()

    # 1. Paged dry_run preview: page 1 (limit=2) returns 2 tracks + has_more=True + cursor=2.
    r1 = client.post("/api/library/v2/make-it-perfect", json={"scope": "library", "dry_run": True, "limit": 2})
    assert r1.status_code == 200
    b1 = r1.get_json()
    assert b1["returned_tracks"] == 2
    assert b1["has_more"] is True
    assert b1["next_after_track_id"] == 2

    # Page 2 using next_after_track_id=2 returns remaining 1 track + has_more=False.
    r2 = client.post(
        "/api/library/v2/make-it-perfect",
        json={"scope": "library", "dry_run": True, "limit": 2, "after_track_id": 2},
    )
    assert r2.status_code == 200
    b2 = r2.get_json()
    assert b2["returned_tracks"] == 1
    assert b2["has_more"] is False
    assert b2["next_after_track_id"] is None

    # 2. Overlapping run refusal -> 409 Conflict.
    assert MP.acquire_perfect_run_slot("active-run-1", "library", None) is None
    try:
        r_dup = client.post(
            "/api/library/v2/make-it-perfect",
            json={"scope": "album", "entity_id": 1, "dry_run": False},
        )
        assert r_dup.status_code == 409
        assert "active-run-1" in (r_dup.get_json().get("error") or "")
    finally:
        MP.release_perfect_run_slot("active-run-1")

    # 3. Governor yield check forwards to background_work.governor.
    monkeypatch.setattr(
        "core.background_work.governor.get_governor",
        lambda: SimpleNamespace(gate=lambda job, cost: "someone is playing something"),
    )
    assert MP.governor_should_yield() is True
    monkeypatch.setattr(
        "core.background_work.governor.get_governor",
        lambda: SimpleNamespace(gate=lambda job, cost: None),
    )
    assert MP.governor_should_yield() is False


def test_r4_fix4_tag_health_ttl_cache():
    THL.invalidate_tag_health_cache()
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY);
        CREATE TABLE repair_findings (id INTEGER PRIMARY KEY, job_id TEXT, status TEXT);
        """
    )
    conn.execute("INSERT INTO lib2_albums VALUES (1)")
    conn.execute("INSERT INTO lib2_tracks VALUES (1)")
    conn.commit()

    h1 = THL.library_tag_health(conn, use_cache=True)
    assert h1["open_issue_count"] == 0

    conn.execute("INSERT INTO repair_findings VALUES (1, 'missing_lyrics', 'pending')")
    conn.commit()
    # Cached hit still returns 0 until invalidated.
    h2 = THL.library_tag_health(conn, use_cache=True)
    assert h2["open_issue_count"] == 0

    THL.invalidate_tag_health_cache()
    h3 = THL.library_tag_health(conn, use_cache=True)
    assert h3["open_issue_count"] == 1
    conn.close()
