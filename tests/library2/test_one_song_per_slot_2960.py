"""#2960: the owned "METALI!! (feat. Tom Morello)" and an empty "METALI!!" both
at #9, and a misnumbered file that took another song's place."""

import json

from core.library2 import completeness as CO

DISCOGS = ["From Me To U", "RATATATA", "Song 3", "Kon! Kon!", "KxAxWxAxIxI", "Sunset Kiss",
           "My Queen", "Algorism", "METALI!!", "White Flame -白炎-"]
SPOTIFY = ["From Me To U", "RATATATA (feat. Electric Callboy)", "Song 3", "Kon! Kon!", "KxAxWxAxIxI",
           "Sunset Kiss", "My Queen (feat. Spiritbox)", "Algorism", "METALI!! (feat. Tom Morello)",
           "White Flame -白炎-"]
OWNED = "METALI!! (feat. Tom Morello)"


def _album(conn, number=9, title=OWNED, placeholders=()):
    aid = conn.execute("INSERT INTO lib2_artists(name, sort_name) VALUES('BM','BM')").lastrowid
    al = conn.execute("INSERT INTO lib2_albums(primary_artist_id, title, origin, expected_track_count) "
                      "VALUES(?, 'METAL FORTH', 'library', 10)", (aid,)).lastrowid
    owned = conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number, disc_number, duration, monitored) "
                         "VALUES(?, ?, ?, 1, 208081, 1)", (al, title, number)).lastrowid
    conn.execute("INSERT INTO lib2_track_files(track_id, path, file_state, is_primary) "
                 "VALUES(?, '/m/x.flac', 'active', 1)", (owned,))
    for n, t in enumerate(placeholders, 1):
        conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number, disc_number, monitored) "
                     "VALUES(?,?,?,1,0)", (al, t, n))
    return al, owned


def _apply(conn, al, titles, duration=None):
    CO._persist_tracklist_tracks(conn, al, [
        {"title": t, "track_number": n, "disc_number": 1, **({"duration_ms": duration} if duration else {})}
        for n, t in enumerate(titles, 1)], complete=True, inherit_monitoring=False)
    return [(r[0], r[1], r[2]) for r in conn.execute(
        "SELECT track_number, title, id FROM lib2_tracks WHERE album_id=? ORDER BY track_number, id", (al,))]


def test_a_refresh_drops_the_empty_double(imported_conn):
    for titles, duration in ((SPOTIFY, 200000), (DISCOGS, None)):
        al, owned = _album(imported_conn, placeholders=DISCOGS)
        rows = _apply(imported_conn, al, titles, duration)
        assert [r[0] for r in rows] == list(range(1, 11))
        assert [r for r in rows if r[0] == 9] == [(9, OWNED, owned)]


def test_a_misnumbered_file_goes_to_its_own_place(imported_conn):
    al, owned = _album(imported_conn, number=1)
    rows = _apply(imported_conn, al, DISCOGS)
    assert [r[0] for r in rows] == list(range(1, 11))
    assert rows[0][1] == "From Me To U" and rows[8] == (9, OWNED, owned)


def test_a_wanted_double_is_not_thrown_away(imported_conn):
    al, _ = _album(imported_conn, placeholders=DISCOGS)
    imported_conn.execute("UPDATE lib2_tracks SET monitored=1 WHERE album_id=? AND title='METALI!!'", (al,))
    rows = _apply(imported_conn, al, SPOTIFY, 200000)
    assert len([r for r in rows if r[0] == 9]) == 2


def test_an_album_with_both_versions_keeps_both(imported_conn):
    al, owned = _album(imported_conn, number=2, title="Skin (feat. Elle)")
    rows = _apply(imported_conn, al, ["Skin", "Skin (feat. Elle)", "Other"])
    assert [r[1] for r in rows] == ["Skin", "Skin (feat. Elle)", "Other"] and rows[1][2] == owned


def test_a_stored_list_with_both_is_proof_for_a_shorter_one(imported_conn):
    al, owned = _album(imported_conn, number=3, title="Skin (feat. Elle)", placeholders=["Skin", "Other"])
    imported_conn.execute("UPDATE lib2_albums SET tracklist_json=? WHERE id=?", (json.dumps(
        [{"title": "Skin"}, {"title": "Other"}, {"title": "Skin (feat. Elle)"}]), al))
    rows = _apply(imported_conn, al, ["Skin", "Other"])
    assert {r[1] for r in rows} == {"Skin", "Other", "Skin (feat. Elle)"}
    assert (3, "Skin (feat. Elle)", owned) in rows


def test_a_translated_title_still_claims_its_place(imported_conn):
    """no lengths and another language: nothing in the list says it's elsewhere"""
    al, owned = _album(imported_conn, number=2, title="ひまわり")
    rows = _apply(imported_conn, al, ["Song A", "Sunflower", "Song C"])
    assert len(rows) == 3 and rows[1][2] == owned
