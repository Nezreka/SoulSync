"""Two songs of one release under one title: a compilation where two bands
cover the same song, a soundtrack with the film's and the radio's singer.

Each caller that has to find a song's row (the merge of a split release, a
download, the tracklist fetch) went by title and position, so two recordings
ended up on one row, or one got the other's number and singer.
"""

from __future__ import annotations

import json

import pytest

from core.library2.completeness import _persist_tracklist_tracks
from core.library2.release_artist_repair import rehome_track_lead_releases
from tests.library2.test_release_artists_2142 import _album, _artist, _track
from tests.library2.test_release_credit import _says

ALBUM = "The Harbour Covers"
#: (title, singer, the provider's track id): "Anthem" is on it twice
LISTED = [("Anthem", "Loud Band", "t1"), ("Tide", "Loud Band", "t2"), ("Anchor", "Third Act", "t3"),
          ("Anthem", "Quiet Duo", "t4")]


def _entries(ids=True):
    return [{"title": title, "track_number": n, "disc_number": 1, "artists": [singer],
             "duration_ms": 200000 + n * 9000, "external_ids": {"deezer": tid} if ids else {}}
            for n, (title, singer, tid) in enumerate(LISTED, 1)]


def _store(conn, album_id, ids=True):
    from core.library2.provider_snapshots import record_provider_snapshot
    record_provider_snapshot(
        conn, provider="deezer", entity_type="album", entity_id=album_id, scope="tracklist",
        provider_entity_id="900", parser_version="t", is_complete=True,
        payload={"reference": {}, "tracks": _entries(ids)})


def _piece(conn, title, singer, tid, *, number, owned=True, ids=True):
    """the release's row under one singer, holding their one song"""
    known = conn.execute("SELECT id FROM lib2_artists WHERE name=?", (singer,)).fetchone()
    lead = known[0] if known else _artist(conn, singer)
    album = _album(conn, lead, ALBUM, external_ids='{"deezer": "900"}')
    track = _track(conn, album, title, [(lead, "primary")], number=number, owned=owned,
                   album_artist_tag="Various Artists")
    if ids:
        conn.execute("UPDATE lib2_tracks SET external_ids=? WHERE id=?", (json.dumps({"deezer": tid}), track))
    _store(conn, album, ids)
    _says(conn, album, ALBUM, {"name": "Harbour Radio", "id": "77"})
    return album, track


def _songs(conn):
    """{singers: (title, number, files)} of every row that holds a file"""
    return {tuple(r[0].split("|")): (r[1], r[2], r[3]) for r in conn.execute(
        "SELECT (SELECT GROUP_CONCAT(n, '|') FROM (SELECT ar.name AS n FROM lib2_track_artists x"
        "        JOIN lib2_artists ar ON ar.id=x.artist_id WHERE x.track_id=t.id ORDER BY ar.name)),"
        " t.title, t.track_number, COUNT(f.id) FROM lib2_tracks t"
        " JOIN lib2_track_files f ON f.track_id=t.id JOIN lib2_albums al ON al.id=t.album_id"
        " WHERE al.title=? GROUP BY t.id", (ALBUM,))}


# --- a split release becomes one -------------------------------------------------

@pytest.mark.parametrize("ids", [True, False], ids=["the list names both", "only the singers say so"])
@pytest.mark.parametrize("numbers", [(1, 4), (1, 1)], ids=["own numbers", "both numbered 1"])
def test_two_recordings_of_one_title_stay_two_tracks(imported_conn, ids, numbers):
    """each piece of a split release numbers its songs from 1"""
    _piece(imported_conn, "Anthem", "Loud Band", "t1", number=numbers[0], ids=ids)
    _piece(imported_conn, "Anthem", "Quiet Duo", "t4", number=numbers[1], ids=ids)

    stats = rehome_track_lead_releases(imported_conn, fetch_snapshot=None)

    assert (stats["albums_moved"], stats["albums_merged"]) == (1, 1)
    songs = _songs(imported_conn)
    assert {who: files for who, (_t, _n, files) in songs.items()} == {("Loud Band",): 1, ("Quiet Duo",): 1}
    if ids:
        assert {who: n for who, (_t, n, _f) in songs.items()} == {("Loud Band",): 1, ("Quiet Duo",): 4}


def test_one_recording_in_two_rows_is_still_one_track(imported_conn):
    """the same entry of the list, whatever number the row has"""
    _piece(imported_conn, "Anthem", "Loud Band", "t1", number=1)
    _piece(imported_conn, "Anthem", "Loud Band", "t1", number=3)
    rehome_track_lead_releases(imported_conn, fetch_snapshot=None)
    assert _songs(imported_conn) == {("Loud Band",): ("Anthem", 1, 2)}


# --- a song arrives ----------------------------------------------------------------

def _wish(conn, singer, tid, *, number=None, source="deezer"):
    from core.library2.materialize import materialize_from_spotify_track
    return materialize_from_spotify_track(conn, {
        "id": tid, "name": "Anthem", "artists": [{"name": singer, "id": f"a-{singer}"}], "source": source,
        "track_number": number, "album": {"id": "900", "name": ALBUM, "album_type": "album", "total_tracks": 4}})


@pytest.mark.parametrize("listed", [True, False], ids=["list stored", "no list yet"])
def test_the_other_singers_song_gets_its_own_row(imported_conn, listed):
    first = _wish(imported_conn, "Loud Band", "t1", number=1)
    if listed:
        _store(imported_conn, first["album_id"])
    second = _wish(imported_conn, "Quiet Duo", "t4", number=4)
    assert second["album_id"] == first["album_id"] and second["track_id"] != first["track_id"]
    assert _wish(imported_conn, "Quiet Duo", "t4", number=4)["track_id"] == second["track_id"]


@pytest.mark.parametrize("singer", ["Loud Band", "Loud Band & Guest"])
def test_the_same_song_under_a_singles_id_finds_its_row(imported_conn, singer):
    """a search can answer with the single's track: another id, not another song"""
    first = _wish(imported_conn, "Loud Band", "t1", number=1)
    assert _wish(imported_conn, singer, "t77")["track_id"] == first["track_id"]


def _wish_tide(conn, singers, tid, *, album_id="900", number=2):
    from core.library2.materialize import materialize_from_spotify_track
    return materialize_from_spotify_track(conn, {
        "id": tid, "name": "Tide", "artists": [{"name": n, "id": f"a-{n}"} for n in singers], "source": "deezer",
        "track_number": number, "album": {"id": album_id, "name": ALBUM, "album_type": "album", "total_tracks": 4}})


@pytest.mark.parametrize("listed", [True, False], ids=["list stored", "no list yet"])
@pytest.mark.parametrize("singers", [
    ["Loud Band"], ["Guest"], ["Guest", "Loud Band"], ["Loud Band", "Guest"], ["Loud Band & Guest"]])
def test_one_song_of_several_artists_is_wanted_once(imported_conn, listed, singers):
    """asked for from every artist's page, under any order of its credits"""
    first = _wish_tide(imported_conn, ["Loud Band", "Guest"], "t2")
    if listed:
        _store(imported_conn, first["album_id"])
    again = _wish_tide(imported_conn, singers, "t2")
    assert (again["album_id"], again["track_id"]) == (first["album_id"], first["track_id"])


@pytest.mark.parametrize("singers", [["Guest"], ["Somebody Else"]])
def test_a_title_the_release_has_once_never_gets_a_second_row(imported_conn, singers):
    """another id and another name for it: the list still has one such song"""
    first = _wish_tide(imported_conn, ["Loud Band"], "t2")
    _store(imported_conn, first["album_id"])
    assert _wish_tide(imported_conn, singers, "t88")["track_id"] == first["track_id"]


@pytest.mark.parametrize("title", [ALBUM, "The Harbour Covers (From the Radio Show)"])
def test_a_song_on_disk_wins_over_the_other_artists_empty_listing(imported_conn, title):
    """the guest's own discography lists the release too, with no file, and
    the source may spell the release another way there: still the song we have"""
    album, held = _piece(imported_conn, "Tide", "Loud Band", "t2", number=2)
    guest = _artist(imported_conn, "Guest")
    empty = _album(imported_conn, guest, ALBUM, external_ids='{"deezer": "900"}')
    _track(imported_conn, empty, "Tide", [(guest, "primary")], number=2, owned=False)
    imported_conn.execute("UPDATE lib2_tracks SET external_ids='{\"deezer\": \"t2\"}' WHERE album_id=?", (empty,))
    from core.library2.materialize import materialize_from_spotify_track
    got = materialize_from_spotify_track(imported_conn, {
        "id": "t2", "name": "Tide", "artists": [{"name": "Guest", "id": "a-Guest"}], "source": "deezer",
        "track_number": 2, "album": {"id": "900", "name": title, "album_type": "single"}})
    assert (got["album_id"], got["track_id"]) == (album, held)
    # nothing left to download
    from core.library2.wanted_views import list_missing
    assert "Tide" not in [row["title"] for row in list_missing(imported_conn)[0]]


# --- the tracklist arrives -----------------------------------------------------------

@pytest.mark.parametrize("ids", [True, False], ids=["by its id", "by its singer"])
@pytest.mark.parametrize("number", [4, 1])
def test_a_tracklist_gives_a_song_its_own_number_and_singer(imported_conn, ids, number):
    """the one file on the album is the second "Anthem": the first entry took
    its row, with number 1 and Loud Band as a second lead"""
    album, _t = _piece(imported_conn, "Anthem", "Quiet Duo", "t4", number=number, ids=ids)
    for _again in range(2):
        _persist_tracklist_tracks(imported_conn, album, _entries(ids), complete=True)
        assert _songs(imported_conn) == {("Quiet Duo",): ("Anthem", 4, 1)}
        assert imported_conn.execute("SELECT COUNT(*) FROM lib2_tracks WHERE album_id=?",
                                     (album,)).fetchone()[0] == 4


@pytest.mark.parametrize("wanted", [0, 1])
def test_a_row_the_first_entry_once_took_gets_its_number_back(imported_conn, wanted):
    """what the old fetch left: the file on number 1, its own entry an empty row"""
    album, held = _piece(imported_conn, "Anthem", "Quiet Duo", "t4", number=1)
    _track(imported_conn, album, "Anthem", [(_artist(imported_conn, "Quiet Duo"), "primary")], number=4, owned=False)
    imported_conn.execute("UPDATE lib2_tracks SET external_ids='{\"deezer\": \"t4\"}', monitored=?"
                          " WHERE album_id=?", (wanted, album))
    _persist_tracklist_tracks(imported_conn, album, _entries(), complete=True)
    rows = imported_conn.execute("SELECT id, track_number FROM lib2_tracks WHERE album_id=? ORDER BY track_number",
                                 (album,)).fetchall()
    assert [r["track_number"] for r in rows] == [1, 2, 3, 4] and rows[3]["id"] == held
