"""#2649, #2816: a wish keeps its album without the provider's whole tracklist,
rows stored before are slimmed once in the background, and the dashboard's
tiles and the request badges read only what they show."""

from __future__ import annotations

import json

import pytest

from core import dashboard_tiles as tiles
from core.wishlist import stored
from database.music_database import MusicDatabase
from tests.wishlist.test_stats_lean_count_2706 import _ROWS

MARKETS = [f"M{n}" for n in range(180)]


def _track(n, *, total=12, album_type="album", artist="Blondie", art=True, date=None):
    album = {"id": f"al{n // 12}", "name": f"Album {n // 12}", "album_type": album_type,
             "artists": [{"name": artist}], "available_markets": MARKETS,
             "images": [{"url": f"https://cdn.example/{n // 12}.jpg"}] if art else [],
             "tracks": {"items": [{"name": f"t{i}", "available_markets": MARKETS} for i in range(12)],
                        "total": 12}}
    if total:
        album["total_tracks"] = total
    return {"id": f"t{n}", "name": f"Song {n}", "artists": [{"name": artist, "id": "ar"}],
            "available_markets": MARKETS, "album": album}


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "m.db"))


def _store_raw(db, rows, profile_id=1):
    """rows the way an older version stored them"""
    with db._get_connection() as conn:
        db._ensure_music_request_schema_now(conn.cursor())
        for i, (key, data) in enumerate(rows):
            conn.execute(
                "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, date_added, source_type, profile_id) "
                "VALUES (?, ?, datetime('2026-01-01', ?), 'album', ?)",
                (key, data if isinstance(data, str) else json.dumps(data), f"+{i} seconds", profile_id))
        conn.commit()


def _stored(db):
    with db._get_connection() as conn:
        return {r[0]: r[1] for r in conn.execute("SELECT spotify_track_id, spotify_data FROM wishlist_tracks")}


# ── what is stored ──────────────────────────────────────────────────────────

def test_a_new_wish_keeps_the_album_but_not_its_tracklist(db):
    given = _track(1)
    assert db.add_to_wishlist(spotify_track_data=given, source_type="album", profile_id=1, user_initiated=True)
    (raw,) = _stored(db).values()
    kept = json.loads(raw)
    assert "tracks" not in kept["album"] and "available_markets" not in raw
    assert kept["album"]["name"] == "Album 0" and kept["album"]["images"] and kept["album"]["total_tracks"] == 12
    assert kept["artists"] == [{"name": "Blondie", "id": "ar"}]
    assert len(given["album"]["tracks"]["items"]) == 12           # the caller's own album is untouched


def test_wishing_for_it_again_does_not_bring_the_tracklist_back(db):
    _store_raw(db, [("t1::al0", _track(1))])
    again = db.add_to_wishlist_detailed(spotify_track_data=_track(1), source_type="album", profile_id=1,
                                        user_initiated=True)
    assert again["status"] == "updated", again
    assert len(_stored(db)) == 1 and all('"tracks"' not in raw for raw in _stored(db).values())


@pytest.mark.parametrize("listed, want", [
    ({"items": [1, 2, 3], "total": 40}, 40), ({"items": [1, 2, 3]}, 3), ({"data": [1, 2]}, 2),
    ([1, 2, 3, 4], 4), ({"items": []}, None), ([], None)])
def test_the_number_of_tracks_survives_its_list(listed, want):
    data = {"album": {"name": "A", "tracks": listed}}
    assert stored.slim_track(data)
    assert data["album"] == ({"name": "A", "total_tracks": want} if want else {"name": "A"})


@pytest.mark.parametrize("raw", ["{not json \"tracks\"", '[1, "tracks"]', '{"album": "tracks"}',
                                 '{"album": {"tracks": 12}}', '{"name": "tracks"}', None, ""])
def test_what_has_no_tracklist_is_left_as_it_is(raw):
    assert stored.slim_json(raw) is None


# ── the rows from before ────────────────────────────────────────────────────

def test_old_rows_are_slimmed_once_and_read_the_same(db):
    _store_raw(db, [(f"t{n}", _track(n, total=None if n % 5 == 0 else 12)) for n in range(130)]
               + [("odd", "{not json"), ("plain", {"name": "x", "album": {"name": "A"}})])
    before = [(t["id"], t["spotify_data"]["name"], t["spotify_data"]["album"]["name"])
              for t in db.get_wishlist_tracks(profile_id=1)]
    size = sum(map(len, _stored(db).values()))

    assert stored.slim_stored_rows(db, pause=0) == 130
    rows = _stored(db)
    assert sum(map(len, rows.values())) * 20 < size
    assert all(json.loads(rows[f"t{n}"])["album"]["total_tracks"] == 12 for n in range(130))
    assert rows["odd"] == "{not json"
    after = [(t["id"], t["spotify_data"]["name"], t["spotify_data"]["album"]["name"])
             for t in db.get_wishlist_tracks(profile_id=1)]
    assert after == before

    seen = []
    real = db._get_connection
    db._get_connection = lambda: seen.append(1) or real()
    db.get_metadata, asked = (lambda key: "130"), db.get_metadata
    assert stored.slim_stored_rows(db, pause=0) == 0 and not seen   # done: no row is read again
    db._get_connection, db.get_metadata = real, asked


def test_a_row_that_changed_meanwhile_keeps_its_new_content(db, monkeypatch):
    _store_raw(db, [("t1", _track(1))])
    real = stored.slim_json

    def changed_under_it(raw):
        with db._get_connection() as conn:
            conn.execute("UPDATE wishlist_tracks SET spotify_data='{\"name\": \"new\"}'")
            conn.commit()
        return real(raw)
    monkeypatch.setattr(stored, "slim_json", changed_under_it)
    stored.slim_stored_rows(db, pause=0)
    assert _stored(db)["t1"] == '{"name": "new"}'


def test_a_stopped_pass_starts_again_next_time(db):
    _store_raw(db, [(f"t{n}", _track(n)) for n in range(stored.BATCH + 10)])
    asked = []
    assert stored.slim_stored_rows(db, should_stop=lambda: len(asked) >= 1 or asked.append(1), pause=0) == stored.BATCH
    assert not db.get_metadata(stored.SLIMMED_KEY)
    assert stored.slim_stored_rows(db, pause=0) == 10
    assert db.get_metadata(stored.SLIMMED_KEY)


# ── what the badges and tiles read ──────────────────────────────────────────

def test_whose_requests_wait_is_answered_from_the_index(db):
    _store_raw(db, [("a", _track(1))], profile_id=3)
    _store_raw(db, [("b", _track(2))], profile_id=5)
    with db._get_connection() as conn:
        conn.execute("UPDATE wishlist_tracks SET request_status='awaiting_selection' WHERE profile_id=5")
        conn.commit()
    assert db.profiles_with_request_rows() == [3]
    assert db.profiles_with_request_rows("awaiting_selection") == [5]
    assert db.profiles_with_request_rows("approved") == []
    stored.slim_stored_rows(db, pause=0)
    with db._get_connection() as conn:
        plan = " ".join(r[3] for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT DISTINCT profile_id FROM wishlist_tracks WHERE request_status IS NULL"))
    assert "COVERING INDEX idx_wishlist_profile_request" in plan, plan
    assert db.profiles_with_request_rows() == [3]


def test_the_tiles_say_what_they_said_reading_every_row(db):
    rows = [(key, data) for key, data, _info, _status in _ROWS]
    rows += [(f"t{n}", _track(n, artist=f"A{n % 3}", album_type=("album", "EP", "single", None)[n % 4],
                              art=n % 7 != 0)) for n in range(90)]
    _store_raw(db, rows)
    old = db.get_wishlist_tracks(profile_id=1)
    every, newest = tiles.read_wishes(db, 1)
    assert tiles.wishlist_facts(db, 1, tracks=every, recent=newest) == tiles.wishlist_facts(db, 1, tracks=old)
    assert tiles.wished_sleeves(db, 1, tracks=newest) == tiles.wished_sleeves(db, 1, tracks=old)
    assert len(tiles.wished_sleeves(db, 1, tracks=newest)) == 5


def test_a_profile_with_no_wishes_has_empty_tiles(db):
    every, newest = tiles.read_wishes(db, 9)
    assert (every, newest) == ([], [])
    assert tiles.wishlist_facts(db, 9, tracks=every, recent=newest)["newest"] is None
