"""What many songs share is read once for all of them, and says the same as
when each song asks for itself."""
import json

from core.library2 import retag, whose, whose_artist
from core.library2.metadata_context import track_metadata_contexts
from core.library2.worker_support import stored_provider_id, stored_provider_ids


def _library(conn):
    """two albums of one artist, one with a hand-set title, year and artist"""
    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists(name, spotify_id, external_ids) VALUES('Nova','sp-n',?)",
                (json.dumps({"deezer": "7"}),))
    artist = cur.lastrowid
    cur.execute("INSERT INTO lib2_artists(name) VALUES('Vale')")
    guest = cur.lastrowid
    tracks = []
    for album in ("First", "Second"):
        cur.execute("INSERT INTO lib2_albums(primary_artist_id, title, year, genres, image_url) VALUES(?,?,2001,?,?)",
                    (artist, album, json.dumps(["Rock"]), f"http://x/{album}.jpg"))
        album_id = cur.lastrowid
        for number in range(1, 5):
            cur.execute("INSERT INTO lib2_tracks(album_id, title, track_number, isrc, enrichment, external_ids)"
                        " VALUES(?,?,?,?,?,?)", (album_id, f"{album} {number}", number, f"USRC1760{album_id % 10}{number:03}",
                                                 json.dumps({"deezer": {"title": f"{album} {number}", "duration_ms": 200000,
                                                                        "provider_entity_id": f"d{album_id}{number}",
                                                                        "artists": [{"id": "7", "name": "Nova"}]}}),
                                                 json.dumps({"deezer": f"d{album_id}{number}", "tidal": "t"})))
            track = cur.lastrowid
            tracks.append(track)
            for position, credited in enumerate((artist, guest) if number % 2 else (artist,)):
                cur.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES(?,?,?,?)",
                            (track, credited, "featured" if position else "primary", position))
            cur.execute("INSERT INTO lib2_track_files(track_id, path, tags_json) VALUES(?,?,?)",
                        (track, f"/music/{track}.flac", json.dumps(
                            {"title": f"{album} {number}", "artist": "Nova", "duration_ms": 200000})))
    from core.library2.metadata_overrides import set_field_override
    for kind, entity, field, value in (("artist", artist, "name", "NOVA"), ("release_group", album_id, "year", 1999),
                                       ("release_group", album_id, "title", "Zweites"), ("track", tracks[-1], "title", "Mine")):
        set_field_override(conn, entity_type=kind, entity_id=entity, field_name=field, value=value)
    conn.commit()
    return artist, tracks


def _count(conn, fn):
    asked = []
    conn.set_trace_callback(asked.append)
    try:
        return fn(), len(asked)
    finally:
        conn.set_trace_callback(None)


def test_a_batch_of_songs_gets_what_each_song_gets_alone(imported_conn):
    conn = imported_conn
    _artist, tracks = _library(conn)
    together, asked = _count(conn, lambda: retag.track_contexts(conn, tracks, lyrics=False))
    alone, asked_alone = _count(conn, lambda: [one for t in tracks for one in retag.track_contexts(conn, [t], lyrics=False)])
    assert sorted(together, key=lambda c: c["id"]) == sorted(alone, key=lambda c: c["id"])
    assert asked < asked_alone * 0.75
    assert together[-1]["db_data"]["album_title"] == "Zweites" and together[-1]["db_data"]["title"] == "Mine"
    for purpose in ("display", "write", "provider_lookup"):
        batch = track_metadata_contexts(conn, tracks, purpose=purpose)
        single = {t: track_metadata_contexts(conn, [t], purpose=purpose)[t] for t in tracks}
        for context in (*batch.values(), *single.values()):
            # the lead artist's row names the first song it was read for
            context["artist_metadata"] = {k: v for k, v in context["artist_metadata"].items() if k != "track_id"}
        assert batch == single


def test_a_later_batch_sees_a_change(imported_conn):
    """the memory of a batch ends with it"""
    conn = imported_conn
    _artist, tracks = _library(conn)
    retag.track_contexts(conn, tracks, lyrics=False)
    conn.execute("UPDATE lib2_albums SET title='Renamed' WHERE title='First'")
    assert retag.track_contexts(conn, tracks[:1], lyrics=False)[0]["db_data"]["album_title"] == "Renamed"


def test_one_row_answers_for_every_service(imported_conn):
    conn = imported_conn
    _artist, tracks = _library(conn)
    stored = stored_provider_ids(conn, "track", tracks[0])
    services = ("deezer", "tidal", "spotify", "musicbrainz", "no such", "")
    answers, asked = _count(conn, lambda: [stored(s) for s in services])
    assert answers == [stored_provider_id(conn, "track", tracks[0], s) for s in services]
    assert answers[0] and asked == 1
    assert stored_provider_ids(conn, "track", 10 ** 9)("deezer") is None
    assert stored_provider_ids(conn, "nothing", 1)("deezer") is None


def test_an_artist_asked_about_for_all_sources_at_once(imported_conn):
    conn = imported_conn
    artist, _tracks = _library(conn)
    said = whose_artist.songs_name(conn, artist, "Nova")
    assert said["deezer"]["7"]
    together, asked = _count(conn, lambda: whose_artist.held_artists(conn, artist))
    alone, asked_alone = _count(conn, lambda: [whose_artist.held_artist(conn, artist, h.service) for h in together])
    assert {h.service for h in together} == {"deezer", "spotify"} and together == alone
    assert asked < asked_alone
    assert whose_artist.held_artists(conn, 10 ** 9) == [] and whose_artist.held_artist(conn, 10 ** 9, "deezer") is None


def test_answers_keep_what_the_song_and_the_cache_say(imported_conn):
    conn = imported_conn
    _artist, tracks = _library(conn)
    claims = whose.answers(conn, tracks[0])
    assert claims["deezer"]["title"] == "First 1" and claims["tidal"] == {"provider_entity_id": "t"}


def test_album_subjects_are_the_same_in_any_chunk(imported_conn, legacy_db, monkeypatch):
    from core.library2 import maintenance_subjects as subjects

    _library(imported_conn)

    def read(size):
        monkeypatch.setattr(subjects, "ALBUM_CHUNK", size)
        return [s for part in subjects.active_album_subject_chunks(legacy_db, None) for s in part]

    whole = read(5000)
    assert len(whole) >= 2 and read(1) == whole == read(2)
