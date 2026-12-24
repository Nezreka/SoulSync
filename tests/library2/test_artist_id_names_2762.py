"""#2762: a cast's Deezer id ended up on one of its singers.

Deezer 159582732 is "Mulan - Cast", the album credit of Mulan (Original
Soundtrack). A download paired it with the song's singer, the library stored
it on "Lea Salonga", and from then on the library-name step renamed every
download credited to the cast after her ("I'll Make a Man Out of You", Donny
Osmond's, included). Her real Deezer id sat on a second "Lea Salonga" row the
merge refused: "deezer differs".
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from contextlib import closing

import pytest

import core.imports.library_names as names_mod
from core.imports.library_names import library_artist_name, library_names
from core.library2 import artist_id_names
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
    "Cast of Glee", "The Cast of Rent", "Chorus - Mulan", "Mulan - Chorus",
    "Cast - Mulan", "Mulan Choir", "Coro - Mulan", "Les Misérables Original London Cast",
    "Mamma Mia! The Movie Cast", "Hamilton Cast Recording", "Chorus - Beauty And the Beast",
    'Original Broadway Cast of "Hamilton"', "The Chorus of Beauty and the Beast",
])
def test_a_productions_group_credit_is_an_ensemble(name):
    assert is_ensemble_credit(name)


@pytest.mark.parametrize("name", [
    "Lea Salonga", "Donny Osmond", "Cast", "Outcast", "Broadcast", "The Chorus",
    "Ensemble Modern", "Machine Gun Kelly", "", "Hypnotic Brass Ensemble",
    "Philip Glass Ensemble", "The Hilliard Ensemble", "Motor City Drum Ensemble",
    "Beautiful Chorus", "Dawn Chorus", "The Frog Chorus", "Jav Cast", "Idina Menzel & Cast",
    "Ray Conniff & His Orchestra & Chorus", "Zubin Mehta, Israel Philharmonic, Opera Chorus",
    "Paul McCartney & The Frog Chorus", "Big Mouth Cast", "Podcast Ensemble", "The Outcast",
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


def test_whoever_writes_beside_the_heal_does_not_cost_it_the_row(db, monkeypatch):
    conn = _conn(db)
    _cached_artist(conn, "Mulan - Cast", CAST)
    conn.commit()
    real = artist_id_names._strip_id

    def beside(c, holder_id, provider):
        assert _ids(c, holder_id)                   # it reads before it writes
        with closing(sqlite3.connect(str(db.database_path), timeout=0.05)) as other:
            with contextlib.suppress(sqlite3.OperationalError):
                other.execute("UPDATE lib2_artists SET name='mgk' WHERE id=1")
                other.commit()
        return real(c, holder_id, provider)

    monkeypatch.setattr(artist_id_names, "_strip_id", beside)
    assert heal_misnamed_artist_ids(conn)["artist_ids"] == [2]
    assert _ids(conn, 2) == {}
    conn.close()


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


def test_two_rows_sharing_an_id_are_left_to_the_merge(db):
    # a user's "mgk" beside a stray "Machine Gun Kelly", a renamed "Ye" beside
    # "Kanye West": a shared id proves nothing about which row is right
    conn = _conn(db)
    conn.execute("DELETE FROM lib2_artists")
    for artist_id, name, pid in ((41, "mgk", MGK), (42, "Machine Gun Kelly", MGK),
                                 (43, "Kanye West", "dz-ye"), (44, "Ye", "dz-ye")):
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) VALUES (?, ?, ?, ?)",
                     (artist_id, name, name.casefold(), json.dumps({"deezer": pid})))
    conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title) VALUES (5, 41, 'Tickets to My Downfall')")
    conn.execute("INSERT INTO lib2_tracks(id, album_id, title) VALUES (50, 5, 'bloody valentine')")
    conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES (50, 41, 'primary', 0)")
    _cached_artist(conn, "Machine Gun Kelly", MGK)
    _cached_artist(conn, "Ye", "dz-ye")
    conn.commit()
    assert heal_misnamed_artist_ids(conn)["stripped"] == 0
    assert [_ids(conn, i) for i in (41, 43)] == [{"deezer": MGK}, {"deezer": "dz-ye"}]
    assert conn.execute("SELECT artist_id FROM lib2_track_artists WHERE track_id=50").fetchone()[0] == 41
    # nor does a write keep the id off them, or a file's tag
    assert id_fits_name(conn, "mgk", "deezer", MGK)
    assert id_fits_name(conn, "Kanye West", "deezer", "dz-ye")
    conn.close()


def test_an_alias_row_is_its_group(db):
    # 坂本龍一, an alias of Ryuichi Sakamoto, holds his deezer id. a credit
    # list naming the two apart would otherwise read as proof
    conn = _conn(db)
    conn.execute("DELETE FROM lib2_artists")
    conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) VALUES "
                 "(51, 'Ryuichi Sakamoto', 'ryuichi sakamoto', ?)", (json.dumps({"deezer": "9"}),))
    conn.execute("INSERT INTO lib2_artists (id, name, name_key, canonical_artist_id, external_ids) VALUES "
                 "(52, '坂本龍一', '坂本龍一', 51, ?)", (json.dumps({"deezer": "9"}),))
    for position, (name, pid) in enumerate((("Ryuichi Sakamoto", "9"), ("坂本龍一", "8"))):
        conn.execute("INSERT INTO lib2_provider_credits(entity_type, entity_id, source, position, name, "
                     "source_artist_id) VALUES ('track', 70, 'deezer', ?, ?, ?)", (position, name, pid))
    conn.commit()
    assert heal_misnamed_artist_ids(conn)["stripped"] == 0
    assert _ids(conn, 52) == {"deezer": "9"}
    from core.library2.artist_id_names import belongs_elsewhere
    assert belongs_elsewhere(conn, "坂本龍一", "deezer", "9", ["Ryuichi Sakamoto"], holder_id=52) is None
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
    # kept as the album artist's, for the album-artist refresh, never as a tag
    assert data["known_source_ids"]["deezer"]["album_artist"] == CAST
    from core.metadata.source import known_source_id_tags
    from types import SimpleNamespace
    cfg = SimpleNamespace(get=lambda key, default=None: default)
    assert "DEEZER_ARTIST_ID" not in known_source_id_tags(data, cfg)


def test_an_artists_own_album_retag_keeps_their_id(lib2):
    from core.library2 import retag
    track = _seed_soundtrack(lib2, "Lea Salonga", {"deezer": LEA}, "Lea Salonga", track_artist_column=False)
    data = retag.track_contexts(lib2, [track])[0]["db_data"]
    assert data["known_source_ids"]["deezer"]["artist"] == LEA


# --- review: a spelling is never proof ------------------------------------------------

@pytest.mark.parametrize("held, cached", [
    ("Adam Klein", "Adam Klein (3)"),              # discogs numbers its namesakes
    ("Simon and Garfunkel", "Simon & Garfunkel"),
    ("坂本龍一", "Ryuichi Sakamoto"),                 # no romanizer for japanese: unknown
    ("Pink", "P!nk"),
    ("JAY Z", "Jay-Z"),
    ("Earth Wind & Fire", "Earth, Wind & Fire"),
    ("Diddy", "Puff Daddy"),                         # a provider rename
    ("Kesha", "Ke$ha"),
])
def test_twins_keep_an_id_spelled_another_way(db, held, cached):
    conn = _conn(db)
    conn.execute("DELETE FROM lib2_artists")
    provider = "discogs" if "(3)" in cached else "deezer"
    for artist_id, pid in ((11, "100"), (12, "200")):
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) VALUES (?, ?, ?, ?)",
                     (artist_id, held, held.casefold(), json.dumps({provider: pid})))
    conn.execute("INSERT INTO metadata_cache_entities(source, entity_type, entity_id, name, raw_json) "
                 "VALUES(?, 'artist', '100', ?, '{}')", (provider, cached))
    conn.execute("INSERT INTO metadata_cache_entities(source, entity_type, entity_id, name, raw_json) "
                 "VALUES(?, 'artist', '200', ?, '{}')", (provider, held))
    conn.commit()
    assert heal_misnamed_artist_ids(conn)["stripped"] == 0
    assert _ids(conn, 11) == {provider: "100"}
    conn.close()


def test_a_cast_row_holding_the_singers_id_never_costs_her_it(db):
    conn = _conn(db)
    conn.execute("DELETE FROM lib2_artists WHERE id=2")
    conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) "
                 "VALUES (6, 'Mulan - Cast', 'mulan - cast', ?)", (json.dumps({"deezer": LEA}),))
    _cached_artist(conn, "Lea Salonga", LEA)
    conn.commit()
    heal_misnamed_artist_ids(conn)
    assert _ids(conn, 3) == {"deezer": LEA}
    conn.close()


def test_any_stored_name_that_is_theirs_settles_it(db):
    conn = _conn(db)
    conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) "
                 "VALUES (7, 'Idina Menzel', 'idina menzel', ?)", (json.dumps({"deezer": "dz-idina"}),))
    _cached_artist(conn, "Idina Menzel", "dz-idina")
    _credit(conn, "Frozen - Cast", "dz-idina", entity_id=5)    # an old snapshot's billing
    conn.commit()
    heal_misnamed_artist_ids(conn)
    assert _ids(conn, 7) == {"deezer": "dz-idina"}
    conn.close()


def test_a_longer_billing_of_the_same_act_is_theirs(db):
    conn = _conn(db)
    conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) VALUES "
                 "(8, 'Percy Faith & His Orchestra', 'percy faith & his orchestra', ?)",
                 (json.dumps({"deezer": "5766868"}),))
    conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) VALUES "
                 "(9, 'Percy Faith & His Orchestra', 'percy faith & his orchestra', ?)",
                 (json.dumps({"deezer": "5766869"}),))
    _cached_artist(conn, "Percy Faith & His Orchestra and Chorus", "5766868")
    _cached_artist(conn, "Percy Faith & His Orchestra", "5766869")
    conn.commit()
    assert heal_misnamed_artist_ids(conn)["stripped"] == 0
    conn.close()


def test_a_cast_row_spelled_its_own_way_is_found_not_duplicated(lib2):
    lib2.execute("INSERT INTO lib2_artists(name, name_key, sort_name, external_ids) VALUES("
                 "'The Chorus of Beauty and the Beast', 'the chorus of beauty and the beast', "
                 "'The Chorus of Beauty and the Beast', ?)", (json.dumps({"deezer": "dz-bab"}),))
    holder = lib2.execute("SELECT id FROM lib2_artists WHERE external_ids LIKE '%dz-bab%'").fetchone()[0]
    found = A._find_or_create_artist(lib2, "Chorus - Beauty And the Beast",
                                     spotify_id="dz-bab", source="deezer")
    assert found == holder
    assert lib2.execute("SELECT COUNT(*) FROM lib2_artists WHERE external_ids LIKE '%dz-bab%'"
                        ).fetchone()[0] == 1


def test_a_collab_billing_is_the_artists_own_id(lib2):
    assert id_fits_name(lib2, "Drake", "spotify", "sp-drake", ["Drake feat. Rihanna"])
    assert id_fits_name(lib2, "Simon & Garfunkel", "deezer", "dz-sg", ["Simon and Garfunkel"])


def test_only_deezer_ids_are_asked_and_an_answer_is_remembered(db, monkeypatch):
    import core.library2.artist_id_names as M
    monkeypatch.setattr(M, "_asked", {})
    conn = _conn(db)
    for artist_id, pid in ((21, "t-1"), (22, "t-2")):
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) VALUES (?, 'Twin', 'twin', ?)",
                     (artist_id, json.dumps({"tidal": pid})))
    conn.commit()
    asked = []

    def fetch(provider, provider_id):
        asked.append((provider, provider_id))
        return None

    heal_misnamed_artist_ids(conn, fetch_name=fetch)
    assert [p for p, _ in asked] == ["deezer", "deezer"]       # Lea's pair, never tidal
    heal_misnamed_artist_ids(conn, fetch_name=fetch)
    assert len(asked) == 2                                     # remembered
    conn.close()


def test_a_stopped_run_writes_nothing(db):
    conn = _conn(db)
    _credit(conn, "Mulan - Cast", CAST)
    conn.commit()
    stats = heal_misnamed_artist_ids(conn, should_stop=lambda: True)
    assert stats["stopped"] and stats["stripped"] == 0
    assert _ids(conn, 2) == {"deezer": CAST}
    conn.close()


def test_the_sweep_runs_the_full_pass_once_a_day(db):
    import core.library2.artist_id_names as M
    conn = _conn(db)
    conn.execute("DELETE FROM lib2_artists WHERE id=3")        # no twin: only the full pass sees it
    conn.commit()
    M.heal_misnamed_artist_ids(conn)                           # the startup pass
    conn.commit()
    _cached_artist(conn, "Mulan - Cast", CAST)
    conn.commit()
    M.sweep_heal(conn)
    assert _ids(conn, 2) == {"deezer": CAST}                   # ran today: kept in the database
    conn.execute("UPDATE lib2_upgrade_repairs SET applied_at = datetime('now', '-2 days') "
                 "WHERE name = 'misnamed_artist_ids_full_pass'")
    conn.commit()
    M.sweep_heal(conn)
    assert _ids(conn, 2) == {}
    conn.close()


def test_a_strip_and_its_relink_are_one(db, monkeypatch):
    import core.library2.artist_id_names as M
    conn = _conn(db)
    _credit(conn, "Mulan - Cast", CAST)
    conn.commit()

    def broken(*_a, **_k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(M, "_relink_tracks", broken)
    stats = heal_misnamed_artist_ids(conn)
    conn.commit()
    assert stats["stripped"] == 0
    assert _ids(conn, 2) == {"deezer": CAST}
    conn.close()


def test_the_heal_gives_the_casts_tracks_back(db):
    conn = _conn(db)
    _credit(conn, "Mulan - Cast", CAST, entity_id=999)
    conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title) VALUES (1, 2, 'Mulan (Original Soundtrack)')")
    conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title) VALUES (2, 2, 'Songs and Story: Mulan')")
    for track_id, title in ((1, "Honor To Us All (Chorus)"), (2, "Reflection"),
                            (3, "I'll Make a Man Out of You")):
        conn.execute("INSERT INTO lib2_tracks(id, album_id, title) VALUES (?, 1, ?)", (track_id, title))
        conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) "
                     "VALUES (?, 2, 'primary', 0)", (track_id,))
        conn.execute("INSERT INTO lib2_track_files(track_id, path) VALUES (?, ?)", (track_id, f"/m/{track_id}.mp3"))
    credits = [("track", 1, 0, "Mulan - Cast", CAST),                         # the cast's own
               ("track", 2, 0, "Mulan - Cast", CAST), ("track", 2, 1, "Lea Salonga", LEA),  # hers
               ("track", 3, 0, "Mulan - Cast", CAST), ("track", 3, 1, "Donny Osmond", "dz-donny"),
               ("album", 1, 0, "Mulan - Cast", CAST),                         # the soundtrack
               ("album", 2, 0, "Lea Salonga", LEA),                           # her own record,
               ("album", 2, 1, "Mulan - Cast", CAST)]                         # the cast on it too
    conn.executemany("INSERT INTO lib2_provider_credits(entity_type, entity_id, source, position, name, "
                     "source_artist_id) VALUES (?, ?, 'deezer', ?, ?, ?)", credits)
    conn.commit()
    stats = heal_misnamed_artist_ids(conn)
    conn.commit()
    primary = dict(conn.execute(
        "SELECT ta.track_id, a.name FROM lib2_track_artists ta JOIN lib2_artists a ON a.id=ta.artist_id "
        "WHERE ta.role='primary'").fetchall())
    assert primary == {1: "Mulan - Cast", 2: "Lea Salonga", 3: "Donny Osmond"}
    albums = dict(conn.execute("SELECT al.id, a.name FROM lib2_albums al "
                               "JOIN lib2_artists a ON a.id=al.primary_artist_id").fetchall())
    assert albums == {1: "Mulan - Cast", 2: "Lea Salonga"}
    assert (stats["tracks"], stats["tracks_left"], stats["files"], stats["albums"]) == (2, 1, 2, 1)
    conn.close()


def test_the_same_act_joined_another_way_shares_its_id(db):
    # the live library: "Kick Bong, Squazoid" and "Kick Bong & Squazoid" both
    # hold itunes 913136810, which itunes calls "Kick Bong & Squazoid"
    conn = _conn(db)
    conn.execute("INSERT INTO lib2_artists (id, name, name_key, external_ids) VALUES "
                 "(31, 'Kick Bong, Squazoid', 'kick bong, squazoid', ?), "
                 "(32, 'Kick Bong & Squazoid', 'kick bong & squazoid', ?)",
                 (json.dumps({"itunes": "913136810"}), json.dumps({"itunes": "913136810"})))
    _credit(conn, "Kick Bong & Squazoid", "913136810")
    conn.execute("UPDATE lib2_provider_credits SET source='itunes' WHERE source_artist_id='913136810'")
    conn.commit()
    assert heal_misnamed_artist_ids(conn)["stripped"] == 0
    assert _ids(conn, 31) == {"itunes": "913136810"}
    conn.close()


@pytest.mark.parametrize("a, b", [
    ("Adam Klein (3)", "Adam Klein"),
    ("Simon & Garfunkel", "Simon and Garfunkel"),
    ("Florence + The Machine", "Florence and the Machine"),
    ("P!nk", "Pink"),
    ("Ke$ha", "Kesha"),
    ("Jay-Z", "JAY Z"),
    ("Earth, Wind & Fire", "Earth Wind & Fire"),
    ('Original Broadway Cast of "Hamilton"', "Original Broadway Cast of Hamilton"),
    ("Guns N\u2019 Roses", "Guns N' Roses"),
])
def test_spellings_of_one_name_agree(a, b):
    from core.library2.artist_id_names import names_agree
    assert names_agree(a, b) and names_agree(b, a)


@pytest.mark.parametrize("a, b", [
    ("Drake feat. Rihanna", "Drake"),                                       # a collab billing
    ("Percy Faith & His Orchestra and Chorus", "Percy Faith & His Orchestra"),  # a longer billing
    ("Kick Bong & Squazoid", "Kick Bong, Squazoid"),                        # joined another way
])
def test_a_billing_of_the_artist_could_be_them(a, b):
    from core.library2.artist_id_names import could_be, names_agree
    assert could_be(a, b) and not names_agree(a, b)


def test_different_artists_dont_agree():
    from core.library2.artist_id_names import could_be
    assert not could_be("Mulan - Cast", "Lea Salonga")
    assert not could_be("Taylor Swift", "Ed Sheeran")
    assert not could_be("Adam Klein (3)", "Adam Kleinberg")


def test_an_article_or_punctuation_alone_is_not_a_name():
    from core.library2.artist_id_names import names_agree
    assert not names_agree("The The", "The")
    assert not names_agree("!!!", "III")
    assert names_agree("The Beatles", "Beatles")
