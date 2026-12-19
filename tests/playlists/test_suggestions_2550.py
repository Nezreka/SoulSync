"""#2550: songs to add to your playlist, from its artists and the ones like
them, in your library and out of it, never one it already has."""

import pytest

from core.playlists import suggestions as SG
from core.playlists import user_playlists as up
from database.music_database import MusicDatabase


@pytest.fixture()
def mdb(tmp_path, monkeypatch):
    db = MusicDatabase(database_path=str(tmp_path / "music.db"))
    import core.personalized.for_you as FY
    monkeypatch.setattr(FY, "_artists_named", lambda conn, names: [])
    monkeypatch.setattr(FY, "_similar_names", lambda conn, artists, pid, limit, rows=None: ["Air"])
    owned = [
        {"id": "1", "title": "Teardrop", "artist": "Massive Attack", "album": "Mezzanine", "duration": 1, "cover": None},
        {"id": "2", "title": "Angel", "artist": "Massive Attack", "album": "Mezzanine", "duration": 1, "cover": None},
        {"id": "3", "title": "Inertia Creeps", "artist": "Massive Attack", "album": "Mezzanine", "duration": 1, "cover": None},
        {"id": "4", "title": "La Femme", "artist": "Air", "album": "Moon Safari", "duration": 1, "cover": None},
    ]
    monkeypatch.setattr(FY, "_library_by_artists", lambda conn, names, max_plays: owned)
    with db._get_connection() as conn:
        conn.execute("INSERT INTO discovery_pool (track_name, artist_name, album_name, track_data_json, source, "
                     "spotify_track_id, popularity) VALUES ('Kelly Watch the Stars', 'Air', 'Moon Safari', '{}', "
                     "'spotify', 'sp9', 50)")
        conn.execute("INSERT INTO discovery_pool (track_name, artist_name, album_name, track_data_json, source, "
                     "spotify_track_id) VALUES ('Unrelated', 'Nobody', 'X', '{}', 'spotify', 'sp8')")
        conn.commit()
    return db


def _playlist(db, songs):
    pid = up.create_playlist(db, 1, "Trip")
    pl = db.get_mirrored_playlist(pid)
    up._write(db, pl, [{"track_name": t, "artist_name": a} for t, a in songs])
    return db.get_mirrored_playlist(pid)


def test_suggests_the_artists_and_their_neighbours_never_whats_there(mdb):
    pl = _playlist(mdb, [("Teardrop", "Massive Attack")])
    out = SG.suggest(mdb, pl, 1)
    names = [(t["track_name"], t["in_library"]) for t in out["tracks"]]
    assert ("Teardrop", True) not in names                   # already on it
    assert ("La Femme", True) in names                       # owned, by a similar artist
    assert ("Kelly Watch the Stars", False) in names         # not owned, from the pool
    assert all(n != "Unrelated" for n, _ in names)
    assert out["based_on"] == ["Massive Attack"]
    # a few per artist, not the whole album
    assert sum(1 for t in out["tracks"] if t["artist_name"] == "Massive Attack") <= SG.PER_ARTIST
    pool = next(t for t in out["tracks"] if t["track_name"] == "Kelly Watch the Stars")
    assert pool["source"] == "spotify" and pool["source_id"] == "sp9"


def test_an_empty_playlist_with_no_listening_has_nothing_to_go_on(mdb, monkeypatch):
    monkeypatch.setattr(SG, "_listening_seeds", lambda db, pid: [])
    pl = _playlist(mdb, [])
    assert SG.suggest(mdb, pl, 1) == {"tracks": [], "based_on": [], "from_listening": False}


def test_an_empty_playlist_suggests_from_what_you_play(mdb):
    """#2726: a new playlist's Add songs showed only recent plays"""
    import core.listening_scope as LS

    with mdb._get_connection() as conn:
        for _ in range(3):
            conn.execute("INSERT INTO listening_history (profile_id, title, artist, played_at) "
                         "VALUES (?, 'Teardrop', 'Massive Attack', datetime('now'))", (LS.listening_owner(mdb, 1),))
        conn.commit()
    pl = _playlist(mdb, [])
    out = SG.suggest(mdb, pl, 1)
    assert out["from_listening"] is True
    assert out["based_on"] == ["Massive Attack"]
    names = {t["track_name"] for t in out["tracks"]}
    assert {"Teardrop", "La Femme", "Kelly Watch the Stars"} <= names
