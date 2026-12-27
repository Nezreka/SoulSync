"""A source may spell a title its own way. It never gives the row another name:
a refresh had made "Night Ferry" of the single "Harbour", because the match, the
release with both songs, was theirs."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.library2.native_enrich import _apply_descriptive_metadata
from core.library2.version_words import renames
from tests.library2.test_metadata_integrity import _do, _library, _row, _song, db  # noqa: F401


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
