"""an album's other editions, for the picker on its page (#3114)."""

from __future__ import annotations

import pytest

from core.player.album_more import editions
from tests.subsonic.conftest import Seed, mdb, seed  # noqa: F401 - fixtures


def _album(seed, artist, title, *, here=True, songs=0, kind="album", **kw):  # noqa: F811
    album = seed.album(artist, title, album_type=kind, **kw)
    if here:
        seed.track(album, "One")
    seed._x("UPDATE lib2_albums SET expected_track_count = ? WHERE id = ?", (songs or None, album))
    return album


@pytest.fixture
def band(seed):  # noqa: F811
    return seed.artist("Band")


def _said(db, album, **kw):  # noqa: F811
    return [(e["label"], e["songs"], e["here"]) for e in editions(db, album, **kw)]


def test_the_editions_you_have_the_standard_one_first(mdb, seed, band):  # noqa: F811
    deluxe = _album(seed, band, "Homework (Deluxe Edition)", songs=24, year=1998)
    first = _album(seed, band, "Homework", songs=16, year=1997)
    _album(seed, band, "Homework (25th Anniversary Edition)", songs=31, year=2022)
    want = [("Standard", 16, True), ("Deluxe Edition", 24, True), ("25th Anniversary Edition", 31, True)]
    assert _said(mdb, deluxe) == _said(mdb, first) == want


def test_another_record_is_not_an_edition(mdb, seed, band):  # noqa: F811
    album = _album(seed, band, "Homework", songs=16)
    for title, kind in (("Homework (Live)", "album"), ("Homework (Remixes)", "album"), ("Homework", "single")):
        _album(seed, band, title, kind=kind)
    _album(seed, seed.artist("Somebody Else"), "Homework (Deluxe)")
    assert editions(mdb, album) == []
    assert editions(mdb, 99999) == []


def test_one_you_dont_have_only_for_who_plays_those(mdb, seed, band):  # noqa: F811
    album = _album(seed, band, "1989 (Taylor's Version)", songs=21)
    _album(seed, band, "1989 (Taylor's Version) [Deluxe]", here=False, songs=22)
    assert editions(mdb, album) == []
    assert _said(mdb, album, missing=True) == [("Standard", 21, True), ("Deluxe", 22, False)]


def test_two_of_one_label_say_what_tells_them_apart(mdb, seed, band):  # noqa: F811
    album = _album(seed, band, "Blue", songs=10, year=1971)
    _album(seed, band, "Blue (Remastered)", songs=10, year=2003)
    _album(seed, band, "Blue [Remastered]", songs=10, year=2021)
    _album(seed, band, "Blue - Deluxe", songs=20, year=2021)
    _album(seed, band, "Blue (Deluxe)", songs=30, year=2021)
    assert [(e["label"], e.get("note")) for e in editions(mdb, album)] == [
        ("Standard", None), ("Remastered", "2003"), ("Remastered", "2021"),
        ("Deluxe", "20 songs"), ("Deluxe", "30 songs")]


def test_a_hidden_edition_stays_hidden(mdb, seed, band, monkeypatch):  # noqa: F811
    album = _album(seed, band, "Blue")
    other = _album(seed, band, "Blue (Explicit)")
    assert len(editions(mdb, album)) == 2
    monkeypatch.setattr("core.profile_visibility.explicit_hidden", lambda *a, **k: {other})
    assert editions(mdb, album) == []
