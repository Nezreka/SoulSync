"""Image backfill must not spend its 100-row window on unfillable artists.

_backfill_liked_artist_images only fetches images via Spotify (when connected)
or Deezer. Previously it selected any matched artist without an image, so 100
artists matched only on iTunes/Discogs/MusicBrainz (or Spotify while Spotify
was disconnected) filled the LIMIT 100 every run and starved artists that had
a Deezer ID ready to backfill.
"""
import sqlite3

import core.artists.liked_match as lm
from database.music_database import MusicDatabase


def test_unfillable_rows_do_not_starve_deezer_image_backfill(tmp_path, monkeypatch):
    monkeypatch.setattr(lm.time, "sleep", lambda _s: None)
    db = MusicDatabase(str(tmp_path / "m.db"))

    # 105 matched artists with neither Deezer nor a connected Spotify client
    for i in range(105):
        assert db.upsert_liked_artist(artist_name=f"Unfillable {i}", source_service="itunes", profile_id=1)
        conn = db._get_connection()
        try:
            row = conn.execute(
                "SELECT id FROM liked_artists_pool WHERE artist_name = ?",
                (f"Unfillable {i}",),
            ).fetchone()
            db.update_liked_artist_match(
                row["id"],
                active_source="itunes",
                active_source_id=f"it-{i}",
                all_ids={"itunes_artist_id": f"it-{i}"},
            )
        finally:
            conn.close()

    # 106th matched artist has a Deezer ID and can be filled immediately
    assert db.upsert_liked_artist(artist_name="Fillable Deezer", source_service="deezer", profile_id=1)
    conn = db._get_connection()
    try:
        target = conn.execute(
            "SELECT id FROM liked_artists_pool WHERE artist_name = 'Fillable Deezer'"
        ).fetchone()
        db.update_liked_artist_match(
            target["id"],
            active_source="deezer",
            active_source_id="630",
            all_ids={"deezer_artist_id": "630"},
        )
    finally:
        conn.close()

    lm._backfill_liked_artist_images(db, 1, search_clients={})

    conn = db._get_connection()
    try:
        img = conn.execute(
            "SELECT image_url FROM liked_artists_pool WHERE artist_name = 'Fillable Deezer'"
        ).fetchone()["image_url"]
    finally:
        conn.close()
    assert img == "https://api.deezer.com/artist/630/image?size=big"


def test_artists_without_a_picture_make_room_and_the_database_stays_free(tmp_path, monkeypatch):
    """105 that spotify has no picture of, then one it has. and nothing is
    locked while it waits between two of them"""
    db = MusicDatabase(str(tmp_path / "m.db"))
    for i in range(106):
        assert db.upsert_liked_artist(artist_name=f"Artist {i}", source_service="spotify", profile_id=1)
    conn = db._get_connection()
    try:
        ids = [r["id"] for r in conn.execute("SELECT id FROM liked_artists_pool ORDER BY id").fetchall()]
    finally:
        conn.close()
    for i, pool_id in enumerate(ids):
        db.update_liked_artist_match(pool_id, active_source="spotify", active_source_id=f"sp-{i}",
                                     all_ids={"spotify_artist_id": f"sp-{i}"})

    class Spotify:
        class sp:
            @staticmethod
            def artist(artist_id):
                there = artist_id in ("sp-3", "sp-105")
                return {"images": [{"url": f"https://i.scdn.co/{artist_id}"}] if there else []}

    def wait(_s):
        other = sqlite3.connect(str(tmp_path / "m.db"), timeout=0)
        other.execute("BEGIN IMMEDIATE")
        other.close()

    monkeypatch.setattr(lm.time, "sleep", wait)
    for _ in range(2):
        lm._backfill_liked_artist_images(db, 1, {"spotify": Spotify})
    conn = db._get_connection()
    try:
        got = {r["image_url"] for r in conn.execute("SELECT image_url FROM liked_artists_pool WHERE image_url IS NOT NULL")}
    finally:
        conn.close()
    assert got - {""} == {"https://i.scdn.co/sp-3", "https://i.scdn.co/sp-105"}
