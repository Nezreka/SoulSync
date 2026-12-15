"""#2762: a cast's Deezer id ended up on one of its singers.

Deezer 159582732 is "Mulan - Cast", the album credit of Mulan (Original
Soundtrack). A download paired it with the song's singer, the library stored
it on "Lea Salonga", and from then on the library-name step renamed every
download credited to the cast after her ("I'll Make a Man Out of You", Donny
Osmond's, included). Her real Deezer id sat on a second "Lea Salonga" row the
merge refused: "deezer differs".
"""

from __future__ import annotations

import json

import pytest

import core.imports.library_names as names_mod
from core.imports.library_names import library_artist_name, library_names
from core.library2 import autolink as A
from core.library2.artist_id_names import (
    heal_misnamed_artist_ids,
    id_fits_name,
    is_ensemble_credit,
)
from database.music_database import MusicDatabase

CAST = "159582732"          # deezer: "Mulan - Cast"
LEA = "5476"                # deezer: "Lea Salonga" (the second row's own id)
MGK = "1135797"             # deezer: "Machine Gun Kelly", the library's "mgk"
ALBUM = "Mulan (Original Soundtrack)"


# --- the group credit --------------------------------------------------------

@pytest.mark.parametrize("name", [
    "Mulan - Cast", "Mulan – Cast", "Hamilton - Original Broadway Cast",
    "Original Broadway Cast", "Original London Cast of Les Misérables",
    "Cast of Glee", "The Cast of Rent", "Glee Cast", "Chorus - Mulan",
    "Mulan - Chorus", "Hamilton Ensemble",
])
def test_a_productions_group_credit_is_an_ensemble(name):
    assert is_ensemble_credit(name)


@pytest.mark.parametrize("name", [
    "Lea Salonga", "Donny Osmond", "Cast", "Outcast", "Broadcast", "The Chorus",
    "Ensemble Modern", "Machine Gun Kelly", "",
])
def test_a_person_or_a_band_is_not(name):
    assert not is_ensemble_credit(name)


# --- autolink: the writer that stored it -------------------------------------

@pytest.fixture(autouse=True)
def _no_artwork(monkeypatch):
    monkeypatch.setattr(A, "_warm_new_artwork", lambda *_a, **_k: None)


@pytest.fixture
def lib2(monkeypatch, legacy_db, imported_conn):
    monkeypatch.setattr("database.music_database.get_database", lambda: legacy_db)
    return imported_conn


def _mulan_download(path, title, *, track_artists, wishlist_artist="Lea Salonga"):
    """the Dec 14 download: a wishlist row for Lea Salonga (no artist id),
    matched to a Deezer track whose main artist is the cast. the track's
    artist list carries the cast's id beside the singer's name, the pairing
    the library stored"""
    cast_credit = [{"name": "Mulan - Cast", "id": CAST}]
    return {
        "_final_processed_path": path,
        "username": "deezer_dl",
        "source": "deezer",
        "artist": {"name": wishlist_artist, "id": "explicit_artist"},
        "album": {"name": ALBUM, "id": "dz-mulan", "album_type": "album", "artists": cast_credit},
        "original_search_result": {
            "username": "deezer_dl", "filename": f"1||Mulan - Cast - {title}",
            "artist": "Mulan - Cast", "title": title, "album": ALBUM,
            "_source_metadata": {"source": "deezer", "track_id": "1", "artist_id": CAST,
                                 "album_id": "dz-mulan"},
        },
        "track_info": {
            "name": title,
            "artists": track_artists,
            "album": {"name": ALBUM, "id": "dz-mulan", "artists": cast_credit},
            "track_number": 3,
            "provider": "deezer",
            "id": f"dz-{title[:6]}",
        },
    }


def _deezer_ids(conn, name):
    return [json.loads(r[0] or "{}").get("deezer") for r in conn.execute(
        "SELECT external_ids FROM lib2_artists WHERE name=? ORDER BY id", (name,))]


def _track_artist(conn, file_id):
    return conn.execute(
        "SELECT a.name FROM lib2_track_files tf JOIN lib2_track_artists ta ON ta.track_id=tf.track_id "
        "JOIN lib2_artists a ON a.id=ta.artist_id WHERE tf.id=? AND ta.role='primary'",
        (file_id,)).fetchone()[0]


def test_the_casts_id_is_not_stored_on_the_singer(lib2):
    file_id = A.link_download_into_library_v2(_mulan_download(
        "/music/Lea Salonga/Songs and Story Mulan/01 - Honor To Us All.mp3", "Honor To Us All",
        track_artists=[{"name": "Lea Salonga", "id": CAST}]))
    lib2.commit()
    assert _track_artist(lib2, file_id) == "Lea Salonga"
    assert _deezer_ids(lib2, "Lea Salonga") == [None]


def test_the_singers_own_id_still_lands(lib2):
    ctx = _mulan_download("/music/Lea Salonga/x/01 - Reflection.mp3", "Reflection",
                          track_artists=[{"name": "Lea Salonga", "id": LEA}])
    A.link_download_into_library_v2(ctx)
    lib2.commit()
    assert _deezer_ids(lib2, "Lea Salonga") == [LEA]


def test_a_cast_download_is_not_filed_under_the_singer_holding_its_id(lib2):
    # the library as the bug left it: Lea Salonga holds the cast's id
    lib2.execute("INSERT INTO lib2_artists(name, name_key, sort_name, external_ids) "
                 "VALUES('Lea Salonga', 'lea salonga', 'Lea Salonga', ?)",
                 (json.dumps({"deezer": CAST}),))
    lib2.commit()
    file_id = A.link_download_into_library_v2(_mulan_download(
        "/music/Mulan - Cast/Mulan/06 - I'll Make a Man Out of You.mp3",
        "I'll Make a Man Out of You", wishlist_artist="Mulan - Cast",
        track_artists=[{"name": "Mulan - Cast", "id": CAST}]))
    lib2.commit()
    assert _track_artist(lib2, file_id) == "Mulan - Cast"


def test_a_stored_group_credit_keeps_its_id_off_a_person(lib2):
    # no download context: the library's own credit snapshot names the id
    lib2.execute("INSERT INTO lib2_provider_credits(entity_type, entity_id, source, position, "
                 "name, source_artist_id) VALUES('album', 1, 'deezer', 0, 'Mulan - Cast', ?)",
                 (CAST,))
    artist_id = A._find_or_create_artist(lib2, "Lea Salonga", spotify_id=CAST, source="deezer")
    row = lib2.execute("SELECT external_ids FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()
    assert json.loads(row[0] or "{}").get("deezer") is None
    # the cast itself takes it
    cast_id = A._find_or_create_artist(lib2, "Mulan - Cast", spotify_id=CAST, source="deezer")
    row = lib2.execute("SELECT external_ids FROM lib2_artists WHERE id=?", (cast_id,)).fetchone()
    assert json.loads(row[0])["deezer"] == CAST


def test_a_renamed_provider_spelling_alone_still_fits(lib2):
    # a provider renames artists: an old stored spelling is no proof
    lib2.execute("INSERT INTO lib2_provider_credits(entity_type, entity_id, source, position, "
                 "name, source_artist_id) VALUES('track', 1, 'deezer', 0, 'Puff Daddy', 'dz-diddy')")
    assert id_fits_name(lib2, "Diddy", "deezer", "dz-diddy")
    assert not id_fits_name(lib2, "Lea Salonga", "deezer", CAST, ["Mulan - Cast"])
    assert id_fits_name(lib2, "Lea Salonga", "deezer", LEA, ["Lea Salonga", "LEA SALONGA"])


# --- the library-name step: the reader that renamed ---------------------------

@pytest.fixture()
def db(tmp_path, monkeypatch):
    db = MusicDatabase(database_path=str(tmp_path / "m.db"))
    conn = db._get_connection()
    rows = [
        (1, "mgk", {"deezer": MGK}),
        (2, "Lea Salonga", {"deezer": CAST}),        # the bug's leftover
        (3, "Lea Salonga", {"deezer": LEA}),
        (4, "Donny Osmond", {"deezer": "dz-donny"}),
    ]
    for artist_id, name, ids in rows:
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) VALUES (?, ?, ?, ?)",
                     (artist_id, name, name.casefold(), json.dumps(ids)))
    conn.commit()
    conn.close()
    monkeypatch.setattr(names_mod, "_get_db", lambda: db)
    names_mod.clear_cache()
    yield db
    names_mod.clear_cache()


def test_a_cast_credit_is_never_renamed_to_the_singer(db):
    assert library_artist_name("Mulan - Cast", {"deezer": CAST}) is None
    # #2165 stays: an id held under the library's own spelling still renames
    assert library_artist_name("Machine Gun Kelly", {"deezer": MGK}) == "mgk"


def test_one_credit_of_a_download_is_never_renamed_to_another(db):
    # a group credit no pattern knows: the download credits the singer too,
    # so the id on her is the credit's id on the wrong artist
    conn = db._get_connection()
    conn.execute("UPDATE lib2_artists SET external_ids=? WHERE id=2",
                 (json.dumps({"deezer": "dz-performers"}),))
    conn.commit()
    conn.close()
    names_mod.clear_cache()
    ctx = {"source": "deezer",
           "artist": {"name": "Mulan Performers", "id": "dz-performers"},
           "album": {"name": ALBUM, "artists": [{"name": "Mulan Performers", "id": "dz-performers"}]},
           "track_info": {"name": "Honor To Us All",
                          "artists": [{"name": "Lea Salonga", "id": LEA},
                                      {"name": "Beth Fowler", "id": "dz-beth"}]}}
    assert "mulan performers" not in library_names(ctx, ctx["artist"])


def test_the_reported_download_keeps_its_credits(db):
    ctx = {"source": "deezer",
           "artist": {"name": "Mulan - Cast", "id": CAST},
           "album": {"name": ALBUM, "artists": [{"name": "Mulan - Cast", "id": CAST}]},
           "track_info": {"name": "I'll Make a Man Out of You",
                          "artists": [{"name": "Mulan - Cast", "id": CAST}]}}
    assert library_names(ctx, ctx["artist"]) == {}


# --- the heal ------------------------------------------------------------------

def _conn(db):
    conn = db._get_connection()
    return conn


def _credit(conn, name, provider_id, entity_id=1, position=0):
    conn.execute("INSERT INTO lib2_provider_credits(entity_type, entity_id, source, position, "
                 "name, source_artist_id) VALUES('track', ?, 'deezer', ?, ?, ?)",
                 (entity_id, position, name, provider_id))


def _cached_artist(conn, name, provider_id):
    conn.execute("INSERT INTO metadata_cache_entities(source, entity_type, entity_id, name, raw_json) "
                 "VALUES('deezer', 'artist', ?, ?, ?)",
                 (provider_id, name, json.dumps({"id": provider_id, "name": name})))


def _ids(conn, artist_id):
    return json.loads(conn.execute("SELECT external_ids FROM lib2_artists WHERE id=?",
                                   (artist_id,)).fetchone()[0] or "{}")


def test_the_heal_takes_the_casts_id_off_and_the_twins_merge(db):
    conn = _conn(db)
    _credit(conn, "Mulan - Cast", CAST)
    _credit(conn, "Lea Salonga", LEA, entity_id=2)
    conn.commit()
    stats = heal_misnamed_artist_ids(conn)
    conn.commit()
    assert stats["artist_ids"] == [2]
    assert _ids(conn, 2) == {}
    assert _ids(conn, 3) == {"deezer": LEA}
    assert _ids(conn, 1) == {"deezer": MGK}          # mgk is nobody's business here
    conn.close()
    db.merge_duplicate_artists()
    conn = _conn(db)
    rows = conn.execute("SELECT external_ids FROM lib2_artists WHERE name='Lea Salonga'").fetchall()
    conn.close()
    assert [json.loads(r[0])["deezer"] for r in rows] == [LEA]


def test_the_heal_reads_the_providers_cached_record(db):
    conn = _conn(db)
    _cached_artist(conn, "Mulan - Cast", CAST)     # no twin needed: a cast is never a person
    conn.commit()
    conn.execute("DELETE FROM lib2_artists WHERE id=3")
    heal_misnamed_artist_ids(conn)
    assert _ids(conn, 2) == {}
    conn.close()


def test_the_heal_asks_the_provider_about_a_refused_pair(db):
    conn = _conn(db)
    asked = []

    def fetch(provider, provider_id):
        asked.append((provider, provider_id))
        return {CAST: "Mulan - Cast", LEA: "Lea Salonga"}.get(provider_id)

    # nothing stored and nothing asked: nothing proven, nothing touched
    assert heal_misnamed_artist_ids(conn)["stripped"] == 0
    assert _ids(conn, 2) == {"deezer": CAST}
    heal_misnamed_artist_ids(conn, fetch_name=fetch)
    assert _ids(conn, 2) == {} and _ids(conn, 3) == {"deezer": LEA}
    assert sorted(asked) == sorted([("deezer", CAST), ("deezer", LEA)])
    conn.close()


def test_the_heal_never_touches_an_unproven_id(db):
    conn = _conn(db)
    # mgk's id is "Machine Gun Kelly" to deezer: a library spelling, not a
    # wrong id, and no same-named twin proves otherwise
    _cached_artist(conn, "Machine Gun Kelly", MGK)
    # a twin pair where only one side is named proves nothing either
    conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) "
                 "VALUES (5, 'Donny Osmond', 'donny osmond', ?)", (json.dumps({"deezer": "dz-d2"}),))
    _credit(conn, "Donald Osmond Jr", "dz-d2")
    conn.commit()
    assert heal_misnamed_artist_ids(conn)["stripped"] == 0
    assert _ids(conn, 1) == {"deezer": MGK}
    assert _ids(conn, 5) == {"deezer": "dz-d2"}
    conn.close()


def test_the_heal_takes_it_off_a_person_sharing_it_with_the_cast_row(db):
    conn = _conn(db)
    conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) "
                 "VALUES (6, 'Mulan - Cast', 'mulan - cast', ?)", (json.dumps({"deezer": CAST}),))
    conn.execute("DELETE FROM lib2_artists WHERE id=3")
    conn.commit()
    heal_misnamed_artist_ids(conn)
    assert _ids(conn, 2) == {}
    assert _ids(conn, 6) == {"deezer": CAST}
    conn.close()


# --- the retag projection ------------------------------------------------------------

def _seed_soundtrack(conn, album_artist, album_artist_ids, track_artist, *, track_artist_column):
    import json
    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists(name, name_key, external_ids) VALUES(?, ?, ?)",
                (album_artist, album_artist.casefold(), json.dumps(album_artist_ids)))
    aa = cur.lastrowid
    cur.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'Mulan (Original Soundtrack)')",
                (aa,))
    album = cur.lastrowid
    if track_artist == album_artist:
        ta = aa
    else:
        cur.execute("INSERT INTO lib2_artists(name, name_key) VALUES(?, ?)",
                    (track_artist, track_artist.casefold()))
        ta = cur.lastrowid
    cur.execute("INSERT INTO lib2_tracks(album_id, title, track_number, track_artist) "
                "VALUES(?, 'Song', 1, ?)", (album, track_artist if track_artist_column else None))
    track = cur.lastrowid
    cur.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES(?,?,'primary',0)",
                (track, ta))
    cur.execute("INSERT INTO lib2_track_files(track_id, path) VALUES(?, '/nope/song.flac')", (track,))
    conn.commit()
    return track


def test_a_soundtrack_retag_keeps_the_casts_id_off_the_singers_song(lib2):
    from core.library2 import retag
    track = _seed_soundtrack(lib2, "Mulan - Cast", {"deezer": CAST}, "Donny Osmond", track_artist_column=True)
    data = retag.track_contexts(lib2, [track])[0]["db_data"]
    assert (data["known_source_ids"].get("deezer") or {}).get("artist") is None


def test_an_artists_own_album_retag_keeps_their_id(lib2):
    from core.library2 import retag
    track = _seed_soundtrack(lib2, "Lea Salonga", {"deezer": LEA}, "Lea Salonga", track_artist_column=False)
    data = retag.track_contexts(lib2, [track])[0]["db_data"]
    assert data["known_source_ids"]["deezer"]["artist"] == LEA
