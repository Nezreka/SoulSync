"""Image backfill must not spend its 100-row window on unfillable artists.

_backfill_liked_artist_images only fetches images via Spotify (when connected)
or Deezer. Previously it selected any matched artist without an image, so 100
artists matched only on iTunes/Discogs/MusicBrainz (or Spotify while Spotify
was disconnected) filled the LIMIT 100 every run and starved artists that had
a Deezer ID ready to backfill.
"""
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
