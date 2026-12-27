"""A source may spell a title its own way. It never gives the row another name:
a refresh had made "Night Ferry" of the single "Harbour", because the match, the
release with both songs, was theirs."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from core.library2 import integrity
from core.library2.native_enrich import _apply_descriptive_metadata
from core.library2.version_words import renames
from tests.library2.test_metadata_integrity import _do, _library, _look, _poison, _row, _song, db  # noqa: F401


@pytest.mark.parametrize("has, title", [
    ("Harbour", "Night Ferry"),
    ("Lonesome", "Handsome"),                                       # no more than its letters
    ("The Very Best Of Oda Finch", "The Ultimate Collection"),
    ("Songs For The Pier Volume One", "Songs For The Pier Volume Two"),
    ("Harbour", "Harbour (Deep Mix)"), ("Harbour", "Harbour (Hardstyle)"), ("Harbour", "Harbour Remixes"),
    ("Paper Boats On The Cold Harbour Tonight", "Paper Boats On The Cold Harbour Tonight (Deep Mix)"),
    ("Harbour", "Harbour 2.0"), ("Harbour (Slowed)", "Harbour Rock Version (Slowed)"),
    ("Harbour - Slowed Version", "Harbour Rock Version (Slowed)"),
])
def test_another_name(has, title):
    assert renames(has, title)


@pytest.mark.parametrize("has, title", [
    ("harbour", "HARBOUR"), ("Harbour", "Harbóur"), ("Main St. Harbour", "Main Street Harbour"),
    ("Harbour - Synthwave", "Harbour (Synthwave)"), ("HBR6", "HBR 6"),
    ("Harbour", "Harbour (feat. Wren)"), ("Harbour", "Harbour - Remastered 2009"),
    ("Harbour", "Harbour (2010 Remaster)"), ("Harbour", "Harbour (Deluxe)"),
    ("Harbour (40th Anniversary Edition)", "Harbour"),
    ("Track 8", "Harbour"),                                         # no name yet
    ("港の夜", "Harbour Night"),                                      # can't be told
    ("", "Harbour"), ("Harbour", None),
])
def test_the_same_name(has, title):
    assert not renames(has, title)


def _refresh(db, kind, title, **more):
    from contextlib import closing
    with closing(db._get_connection()) as conn, conn:
        _apply_descriptive_metadata(conn, kind, 1, SimpleNamespace(title=title), **more)
    return _row(db, kind)["title"]


@pytest.mark.parametrize("kind, has", [("album", "Lanterns"), ("track", "Paper Boats")])
def test_a_refresh_spells_and_does_not_rename(db, kind, has):  # noqa: F811
    _library(db)
    _song(db)
    assert _refresh(db, kind, "Night Ferry", provider="deezer") == has
    assert _refresh(db, kind, has.upper(), provider="deezer") == has.upper()


def test_the_release_somebody_picked_names_the_album(db):  # noqa: F811
    _library(db)
    _do(db, ("UPDATE lib2_albums SET canonical_locked=1, canonical_source='deezer' WHERE id=1",))
    assert _refresh(db, "album", "Night Ferry", provider="itunes") == "Lanterns"
    assert _refresh(db, "album", "Night Ferry", provider="deezer") == "Night Ferry"


# ── what was renamed before the rule ─────────────────────────────────────────

def _renamed(db, before, after, song):  # noqa: F811
    _do(db, ("INSERT INTO lib2_artists(id, name, name_key) VALUES(1, 'Oda Finch', 'oda finch')",),
        ("INSERT INTO lib2_albums(id, primary_artist_id, title, album_type) VALUES(1, 1, ?, 'single')", before))
    _song(db, title=song)
    _poison(db, rows={("album", 1, "title"): after})
    found = _look(db, integrity.look_at_album)
    return found and [(c["now"], c["was"]) for c in found["changes"]]


def test_a_renamed_album_goes_back(db):  # noqa: F811
    assert _renamed(db, "Harbour", "Night Ferry", "Harbour") == [("Night Ferry", "Harbour")]


def test_not_when_the_song_on_disk_is_called_that(db):  # noqa: F811
    """the single is named after its song, and it was the old name that was off"""
    assert _renamed(db, "Harbour 3.0", "Harbour", "Harbour") is None


def _by_hand(db, kind, service, its_id):  # noqa: F811
    from contextlib import closing
    from core.library2.match_status import set_library_v2_match
    with closing(db._get_connection()) as conn, conn:
        set_library_v2_match(conn, kind, 1, service, its_id, actor="user", origin="manual")


def test_nor_when_somebody_picked_the_release(db):  # noqa: F811
    assert _renamed(db, "Harbour", "Night Ferry", "Harbour")
    _by_hand(db, "album", "deezer", "d")
    assert _look(db, integrity.look_at_album) is None


def _claim(its_id, title, ms, isrc=None):
    return {"provider_entity_id": its_id, "title": title, "duration_ms": ms, "isrc": isrc}


def _renamed_song(db, before, after, claims):  # noqa: F811
    _library(db)
    _song(db, title=before, claims=claims)
    _poison(db, rows={("track", 1, "title"): after})
    # a re-tag wrote it into the file as well, and the isrc that came with it
    code = next(iter(claims.values()))["isrc"]
    _do(db, ("UPDATE lib2_track_files SET tags_json=json_set(tags_json, '$.title', ?, '$.isrc', ?) WHERE track_id=1",
             after, code))
    found = _look(db, integrity.look_at_song)
    return (found or {}).get("title", {}).get("was"), [s["service"] for s in (found or {}).get("strangers", [])]


def test_a_song_that_got_a_strangers_name_gets_its_own_back(db):  # noqa: F811
    """and the match whose length never was the file's goes"""
    assert _renamed_song(db, "Harbour - Slowed Version", "Harbour Rock Version (Slowed)", {
        "deezer": _claim("d", "Harbour Rock Version (Slowed)", 216000, "GBAYE0601498"),
        "itunes": _claim("i", "Harbour (Slowed)", 244000)}) == ("Harbour - Slowed Version", ["deezer"])


def test_a_song_somebody_matched_by_hand_is_called_like_its_match(db):  # noqa: F811
    claims = {"deezer": _claim("d", "Night Ferry", 216000), "itunes": _claim("i", "Harbour", 244000)}
    assert _renamed_song(db, "Harbour", "Night Ferry", claims) == ("Harbour", ["deezer"])
    _by_hand(db, "track", "deezer", "d")
    assert "title" not in (_look(db, integrity.look_at_song) or {})


def test_a_new_name_that_fits_the_file_stays(db):  # noqa: F811
    assert _renamed_song(db, "Harbour 3.0", "Harbour", {"deezer": _claim("d", "Harbour", 244000)}) == (None, [])
    assert json.loads(_row(db)["external_ids"]) == {"deezer": "d"}


def test_a_plain_name_says_nothing_about_a_version(db):  # noqa: F811
    """MusicBrainz leaves the "(Live)" off"""
    assert _renamed_song(db, "Harbour (Live)", "Harbour", {"musicbrainz": _claim("m", "Harbour", 244000)}) \
        == ("Harbour (Live)", [])


# ── what somebody took back ──────────────────────────────────────────────────

@pytest.mark.parametrize("kind, has", [("album", "Lanterns"), ("track", "Paper Boats")])
def test_an_import_does_not_bring_back_what_was_taken_back(db, kind, has):  # noqa: F811
    """the next song of the album comes with the source's name for it"""
    from contextlib import closing
    from core.library2 import field_history
    from core.library2.media_server_sync import upsert_album, upsert_track
    _library(db)
    _song(db)
    _poison(db, rows={(kind, 1, "title"): "Night Ferry"})
    with closing(db._get_connection()) as conn, conn:
        field_history.revert(conn, entity=(kind, 1), fields=["title"])

    def imported(title):
        with closing(db._get_connection()) as conn, conn:
            conn.execute(f"UPDATE lib2_{kind}s SET server_source='navidrome', server_id='s1' WHERE id=1")
            same = {"server_source": "navidrome", "server_id": "s1", "title": title, "artist_id": 1, "allow_create": True}
            if kind == "album":
                upsert_album(conn.cursor(), **same)
            else:
                upsert_track(conn.cursor(), album_id=1, **same)
        return _row(db, kind)["title"]

    assert imported("Night Ferry") == has
    assert imported(has.upper()) == has.upper()
