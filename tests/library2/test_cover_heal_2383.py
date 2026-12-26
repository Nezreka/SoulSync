"""#2383: re-tag cover rows that could never close.

1. navidrome gives an album a new id when its tags change; the stored
   /rest/getCoverArt?id=<old> answers "Artwork not found" (70) for good.
   the album is found on the server again and the new reference stored.
2. a cover art archive release with no art (bootlegs) answers 404 for good:
   its release group's cover, else the link stops being offered.
3. a cover row on an album with no picture anywhere doesn't hold the
   finding open.
"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest

from core.library2 import artwork
from core.library2.schema import ensure_library_v2_schema

OLD = "/rest/getCoverArt?id=0Kb12ti2vBy8mXQVi514yo"
NEW = "/rest/getCoverArt?id=4SmH4Voy176lfSD4LEOXzD"
CAA = "https://coverartarchive.org/release/5b6a8de0-392c-466c-820f-50a49ee5d0dd/front-1200"


@pytest.fixture
def lib(monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    ensure_library_v2_schema(conn)
    artist = conn.execute("INSERT INTO lib2_artists(name, name_key) VALUES('2Pac','2pac')").lastrowid
    album = conn.execute("INSERT INTO lib2_albums(primary_artist_id, title, image_url) VALUES(?, 'Real Thugs', ?)",
                         (artist, OLD)).lastrowid
    track = conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number) VALUES(?, 'Real Thugs', 1)",
                         (album,)).lastrowid
    artwork._gone_urls.clear()
    return SimpleNamespace(conn=conn, album=album, track=track)


def _image_url(conn, album):
    return conn.execute("SELECT image_url FROM lib2_albums WHERE id=?", (album,)).fetchone()[0]


class _Resp:
    def __init__(self, status=200, body=b"", ctype="image/jpeg", js=None):
        self.status_code, self.headers, self._js = status, {"Content-Type": ctype}, js
        self.raw = SimpleNamespace(read=lambda n, decode_content=True: body)

    def json(self):
        return self._js


def _navidrome(monkeypatch, answers, found=NEW):
    asked = []
    client = SimpleNamespace(
        image_fetch_url=lambda ref: "http://nd.lan" + ref,
        find_album_cover_ref=lambda artist, album: asked.append((artist, album)) or found)
    monkeypatch.setattr("core.media_server.engine.get_media_server_engine",
                        lambda: SimpleNamespace(active_client=lambda: client))
    import requests
    monkeypatch.setattr(requests, "get", lambda url, **kw: answers[url.replace("http://nd.lan", "")])
    return asked


ERROR_70 = {"subsonic-response": {"status": "failed", "error": {"code": 70, "message": "Artwork not found"}}}


def test_a_stale_navidrome_cover_is_found_again_and_stored(lib, monkeypatch):
    asked = _navidrome(monkeypatch, {OLD: _Resp(ctype="application/json", js=ERROR_70),
                                     NEW: _Resp(body=b"the-cover")})
    assert artwork._stored_image(lib.conn, "album", lib.album) == b"the-cover"
    assert asked == [("2Pac", "Real Thugs")]
    assert _image_url(lib.conn, lib.album) == NEW


def test_a_navidrome_error_body_is_never_taken_as_the_picture(lib, monkeypatch):
    _navidrome(monkeypatch, {OLD: _Resp(body=b'{"subsonic-response":...}', ctype="application/json", js=ERROR_70)},
               found=None)
    assert artwork._stored_image(lib.conn, "album", lib.album) is None


def test_artwork_not_found_and_not_on_the_server_any_more_stops_being_offered(lib, monkeypatch):
    _navidrome(monkeypatch, {OLD: _Resp(ctype="application/json", js=ERROR_70)}, found=None)
    assert artwork._stored_image(lib.conn, "album", lib.album) is None
    assert _image_url(lib.conn, lib.album) is None


def test_another_server_error_keeps_the_link(lib, monkeypatch):
    other = {"subsonic-response": {"status": "failed", "error": {"code": 0, "message": "busy"}}}
    _navidrome(monkeypatch, {OLD: _Resp(ctype="application/json", js=other)}, found=None)
    assert artwork._stored_image(lib.conn, "album", lib.album) is None
    assert _image_url(lib.conn, lib.album) == OLD


def _caa(monkeypatch, answers):
    monkeypatch.setattr(artwork, "_public_remote_artwork_url", lambda url: True)
    got = []

    def download(url, **kw):
        got.append(url)
        status = answers.get(url, 404)
        if status != 200:
            artwork._note_fetch_failure(url, f"HTTP {status}")
            if status in (404, 410):
                artwork._gone_urls.add(url)
            return None
        return b"group-cover"
    monkeypatch.setattr(artwork, "_download_remote_artwork", download)
    return got


def test_a_caa_release_without_art_takes_its_release_groups(lib, monkeypatch):
    lib.conn.execute("UPDATE lib2_albums SET image_url=?, musicbrainz_release_group_id='rg-1'", (CAA,))
    group = "https://coverartarchive.org/release-group/rg-1/front-1200"
    _caa(monkeypatch, {group: 200})
    assert artwork._stored_image(lib.conn, "album", lib.album) == b"group-cover"
    assert _image_url(lib.conn, lib.album) == group


def test_a_caa_link_gone_with_no_group_art_stops_being_offered(lib, monkeypatch):
    lib.conn.execute("UPDATE lib2_albums SET image_url=?, musicbrainz_release_group_id='rg-1'", (CAA,))
    _caa(monkeypatch, {})
    assert artwork._stored_image(lib.conn, "album", lib.album) is None
    assert _image_url(lib.conn, lib.album) is None


def test_a_caa_outage_keeps_the_link(lib, monkeypatch):
    lib.conn.execute("UPDATE lib2_albums SET image_url=?", (CAA,))
    _caa(monkeypatch, {CAA: 503})
    assert artwork._stored_image(lib.conn, "album", lib.album) is None
    assert _image_url(lib.conn, lib.album) == CAA


def _finding_on(lib, image_url):
    from core.library2.validation import finding_verified
    lib.conn.execute("UPDATE lib2_albums SET image_url=?", (image_url,))
    checks = {'title': 'correct', 'cover': 'missing', 'artwork_sidecar': 'missing'}
    tags = {'_validation': {'checks': checks}}
    finding = {'finding_type': 'library_retag',
               'details': {'required_fields': ['artwork_sidecar', 'cover'], 'validation': {'checks': checks}}}
    return finding_verified(lib.conn, finding, [{'tags_json': json.dumps(tags), 'track_id': lib.track}])


def test_a_cover_row_on_an_album_with_no_picture_anywhere_closes(lib):
    assert _finding_on(lib, None) is not False


def test_a_cover_row_stays_open_while_the_album_has_a_picture(lib):
    assert _finding_on(lib, NEW) is False


def test_a_hand_picked_cover_keeps_the_row_open(lib, monkeypatch):
    monkeypatch.setattr("core.library2.artwork.manual_art_override_url", lambda conn, kind, eid: "https://x/y.jpg")
    assert _finding_on(lib, None) is False


def test_navidrome_finds_the_album_again_by_title_and_artist(monkeypatch):
    from core.navidrome_client import NavidromeClient
    client = NavidromeClient.__new__(NavidromeClient)
    client.music_folder_id = None
    monkeypatch.setattr(client, "ensure_connection", lambda: True, raising=False)
    result = {"searchResult3": {"album": [
        {"id": "other", "name": "Real Thugs", "artist": "Someone Else"},
        {"id": "4SmH4Voy176lfSD4LEOXzD", "name": "Real Thugs", "artist": "2Pac feat. Eazy-E"}]}}
    monkeypatch.setattr(client, "_make_request", lambda endpoint, params=None, **k: result, raising=False)
    assert client.find_album_cover_ref("2Pac", "Real Thugs") == NEW
    assert client.find_album_cover_ref("Nobody", "Real Thugs") is None


def test_a_cover_url_connects_first(monkeypatch):
    from core.navidrome_client import NavidromeClient
    client = NavidromeClient.__new__(NavidromeClient)
    client.base_url, client.username, client.password = None, "u", "p"

    def connect():
        client.base_url = "http://nd.lan"
        return True
    monkeypatch.setattr(client, "ensure_connection", connect, raising=False)
    url = client.image_fetch_url(OLD)
    assert url and url.startswith("http://nd.lan/rest/getCoverArt?") and "id=0Kb12ti2vBy8mXQVi514yo" in url


@pytest.mark.parametrize("status,gone", [(404, True), (410, True), (503, False), (403, False)])
def test_only_a_404_or_410_marks_a_link_gone(monkeypatch, status, gone):
    """through the real download: an outage or a refusal is not 'no art'"""
    artwork._gone_urls.clear()
    monkeypatch.setattr(artwork, "_public_remote_artwork_url", lambda url: True)
    monkeypatch.setattr(artwork, "_response_peer_is_public", lambda response: True)

    class _R:
        status_code = status
        headers = {}

        def close(self):
            pass
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: _R())
    assert artwork._download_remote_artwork(CAA) is None
    assert (CAA in artwork._gone_urls) is gone


def _held_by(lib, checks, required, diff=None, image_url=None):
    from core.library2.validation import finding_verified
    lib.conn.execute("UPDATE lib2_albums SET image_url=?", (image_url,))
    tags = {'_validation': {'checks': checks}}
    finding = {'finding_type': 'library_retag',
               'details': {'required_fields': required, 'validation': {'checks': checks},
                           'diff': diff or []}}
    return finding_verified(lib.conn, finding, [{'tags_json': json.dumps(tags), 'track_id': lib.track}])


def test_the_library_picture_row_closes_when_there_is_no_picture_anywhere_2890(lib):
    """#2890: 49327, 49534, 49535 also required artwork_database, so the
    #2383 exemption didn't reach them"""
    checks = {'cover': 'missing', 'artwork_sidecar': 'missing', 'artwork_database': 'missing'}
    assert _held_by(lib, checks, ['artwork_database', 'artwork_sidecar', 'cover']) is not False
    assert _held_by(lib, checks, ['artwork_database'], image_url=NEW) is False


def test_a_field_the_library_has_no_value_for_doesnt_hold_it_open_2890(lib):
    """#2890: 49893's only remaining check was total_tracks: unknown"""
    checks = {'title': 'correct', 'total_tracks': 'unknown'}
    assert _held_by(lib, checks, ['title', 'total_tracks']) is not False
    # a value the fix had to write still has to be there, as long as the
    # library has it. 49903 had one the day it was filed and none since
    diff = [{'file_key': 'total_tracks', 'changed': True, 'db_value': 12, 'file_value': None}]
    assert _held_by(lib, checks, ['title', 'total_tracks'], diff=diff) is not False
    lib.conn.execute("UPDATE lib2_albums SET expected_track_count=12")
    assert _held_by(lib, checks, ['title', 'total_tracks'], diff=diff) is False
    lib.conn.execute("UPDATE lib2_albums SET expected_track_count=NULL")
    # nor while the edition is one it can't tell apart
    assert _held_by(lib, {**checks, 'edition': 'unknown'}, ['title', 'total_tracks']) is False
    # and any other unknown field still holds it
    assert _held_by(lib, {'title': 'unknown'}, ['title']) is False
