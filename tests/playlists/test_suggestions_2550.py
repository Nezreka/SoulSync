"""#2550: songs to add to your playlist: ones that sound like its own, ones by
artists like its own, in your library and out of it, never one it already has
and never someone you blocked."""

import numpy as np
import pytest

from core.analysis import sonic
from core.discovery.genre_blocks import add_block
from core.playlists import suggestions as SG
from core.playlists import user_playlists as up
from database.music_database import MusicDatabase

ARTISTS = {1: ("Massive Attack", "sp-ma"), 2: ("Air", "sp-air"), 3: ("Slayer", None), 4: ("Nightmares", None)}
SONGS = {
    1: ("Teardrop", 1), 2: ("Angel", 1), 3: ("Inertia Creeps", 1), 4: ("La Femme", 2),
    5: ("Raining Blood", 3), 6: ("Les Nuits", 4),
}
# Les Nuits sounds like Teardrop, by someone nothing links to
SOUND = {1: [1, 0, 0], 2: [0.2, 1, 0], 3: [0, 1, 0.3], 4: [0, 1, 0.2], 5: [-1, 0, 0], 6: [0.97, 0.1, 0]}


@pytest.fixture()
def mdb(tmp_path, monkeypatch):
    db = MusicDatabase(database_path=str(tmp_path / "music.db"))
    with db._get_connection() as conn:
        for aid, (name, sp) in ARTISTS.items():
            conn.execute("INSERT INTO lib2_artists (id, name, name_key, spotify_id) VALUES (?,?,?,?)",
                         (aid, name, name.lower(), sp))
            conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (?,?,?)",
                         (aid, f"{name} LP", aid))
        for tid, (title, aid) in SONGS.items():
            conn.execute("INSERT INTO lib2_tracks (id, title, album_id, duration) VALUES (?,?,?,1000)",
                         (tid, title, aid))
            conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) "
                         "VALUES (?,?,1,'active')", (tid, f"/m/{tid}.flac"))
        for rank, name in enumerate(("Air", "Zero 7"), 1):
            conn.execute("INSERT INTO similar_artists (source_artist_id, similar_artist_name, similarity_rank, "
                         "profile_id) VALUES ('sp-ma', ?, ?, 1)", (name, rank))
        for name, artist, source, col, sid, pop in (
                ("Kelly Watch the Stars", "Air", "spotify", "spotify_track_id", "sp9", 50),
                ("Destiny", "Zero 7", "deezer", "deezer_track_id", "dz7", 40),
                ("Unrelated", "Nobody", "spotify", "spotify_track_id", "sp8", 90)):
            conn.execute(f"INSERT INTO discovery_pool (track_name, artist_name, album_name, track_data_json, source, "
                         f"{col}, popularity) VALUES (?,?,'X','{{}}',?,?,?)", (name, artist, source, sid, pop))
        conn.commit()
    v = np.array([SOUND[t] for t in SONGS], np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    n = len(SONGS)
    idx = sonic.Index(np.array(list(SONGS)), v, np.full(n, np.nan, np.float32), [None] * n,
                      np.array([a for _t, a in SONGS.values()]), [t for t, _a in SONGS.values()], None)
    monkeypatch.setattr(sonic, "get_index", lambda _db: idx)
    return db


def _playlist(db, songs):
    pid = up.create_playlist(db, 1, "Trip")
    pl = db.get_mirrored_playlist(pid)
    up._write(db, pl, [{"track_name": t, "artist_name": a} for t, a in songs])
    return db.get_mirrored_playlist(pid)


@pytest.fixture()
def trip(mdb):
    return _playlist(mdb, [("Teardrop", "Massive Attack")])


def test_suggests_the_artists_and_their_neighbours_never_whats_there(mdb, trip):
    out = SG.suggest(mdb, trip, 1)
    names = [(t["track_name"], t["in_library"]) for t in out["tracks"]]
    assert ("Teardrop", True) not in names                   # already on it
    assert ("La Femme", True) in names                       # owned, by a similar artist
    assert ("Kelly Watch the Stars", False) in names         # not owned, from the pool
    assert all(n != "Unrelated" for n, _ in names)
    assert out["based_on"] == ["Massive Attack"] and out["more"] is False
    # a few per artist, not the whole album
    assert sum(1 for t in out["tracks"] if t["artist_name"] == "Massive Attack") <= SG.PER_ARTIST


def test_a_song_that_sounds_like_one_of_them_is_suggested_and_says_so(mdb, trip):
    by = {t["track_name"]: t for t in SG.suggest(mdb, trip, 1)["tracks"]}
    # nothing links Nightmares to the playlist but how it sounds
    assert by["Les Nuits"]["reason"] == "Sounds like Teardrop" and by["Les Nuits"]["lib2_track_id"] == 6
    assert by["La Femme"]["reason"] == by["Kelly Watch the Stars"]["reason"] == "Similar to Massive Attack"
    assert by["Angel"]["reason"] == "More from Massive Attack"
    assert "Raining Blood" not in by


def test_a_song_you_dont_own_keeps_the_id_of_where_it_came_from(mdb, trip):
    by = {t["track_name"]: t for t in SG.suggest(mdb, trip, 1)["tracks"]}
    assert (by["Kelly Watch the Stars"]["source"], by["Kelly Watch the Stars"]["source_id"]) == ("spotify", "sp9")
    assert (by["Destiny"]["source"], by["Destiny"]["source_id"]) == ("deezer", "dz7")


def test_nobody_you_blocked_is_suggested(mdb, trip):
    mdb.add_blocklist_entry(1, "artist", "Air")
    names = {t["track_name"] for t in SG.suggest(mdb, trip, 1)["tracks"]}
    assert not names & {"La Femme", "Kelly Watch the Stars"} and {"Les Nuits", "Destiny"} <= names


def test_one_artist_never_fills_the_list(mdb, trip):
    with mdb._get_connection() as conn:
        for n in range(6):
            conn.execute("INSERT INTO discovery_pool (track_name, artist_name, album_name, track_data_json, source, "
                         "spotify_track_id, popularity) VALUES (?,'Air','X','{}','spotify',?,60)", (f"Air {n}", f"a{n}"))
        conn.commit()
    tracks = SG.suggest(mdb, trip, 1)["tracks"]
    assert sum(1 for t in tracks if t["artist_name"] == "Air") == 2 and "Destiny" in {t["track_name"] for t in tracks}


def test_a_blocked_genre_takes_what_you_dont_own_and_leaves_what_you_do(mdb, trip):
    with mdb._get_connection() as conn:
        conn.execute("UPDATE lib2_artists SET genres = '[\"downtempo\"]' WHERE name = 'Air'")
        conn.commit()
    assert add_block(mdb, 1, "downtempo")
    names = {t["track_name"] for t in SG.suggest(mdb, trip, 1)["tracks"]}
    assert "Kelly Watch the Stars" not in names and {"La Femme", "Destiny"} <= names


def test_a_profiles_own_rules_hold(mdb, trip):
    names = {t["track_name"] for t in SG.suggest(mdb, trip, 1, allow=lambda ids: set(ids) - {4, 6})["tracks"]}
    assert not names & {"La Femme", "Les Nuits"} and "Angel" in names


def test_the_next_page_goes_on_where_this_one_ended(mdb, trip):
    whole = [t["track_name"] for t in SG.suggest(mdb, trip, 1)["tracks"]]
    first = SG.suggest(mdb, trip, 1, limit=2)
    assert first["more"] is True and len(first["tracks"]) == 2
    seen, page, more = [t["track_name"] for t in first["tracks"]], 1, True
    while more:
        out = SG.suggest(mdb, trip, 1, limit=2, page=page)
        seen += [t["track_name"] for t in out["tracks"]]
        more, page = out["more"], page + 1
    assert len(seen) == len(set(seen)) and set(seen) >= set(whole)


def test_no_analysis_yet_still_suggests(mdb, trip, monkeypatch):
    def broken(_db):
        raise RuntimeError("no index")
    monkeypatch.setattr(sonic, "get_index", broken)
    names = {t["track_name"] for t in SG.suggest(mdb, trip, 1)["tracks"]}
    assert {"La Femme", "Kelly Watch the Stars"} <= names


def test_an_empty_playlist_with_no_listening_has_nothing_to_go_on(mdb, monkeypatch):
    monkeypatch.setattr(SG, "_listening_seeds", lambda db, pid: [])
    pl = _playlist(mdb, [])
    assert SG.suggest(mdb, pl, 1) == {"tracks": [], "based_on": [], "from_listening": False, "more": False}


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


def test_which_library_song_each_row_is(mdb):
    from core.playlists.library_ids import library_ids
    rows = [{"track_name": "Angel", "artist_name": "Massive Attack"},
            {"track_name": "Not Here", "artist_name": "Air"},
            {"track_name": "x", "artist_name": "y",
             "extra_data": {"library_track_id": 5, "library_track_id_kind": "lib2"}},
            {"track_name": "gone", "artist_name": "z",
             "extra_data": {"library_track_id": 999, "library_track_id_kind": "lib2"}},
            {"track_name": "", "artist_name": ""},
            {"track_name": "Angel", "artist_name": "Massive Attack"}]
    assert library_ids(mdb, rows) == [2, None, 5, None, None, 2]
