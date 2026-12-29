"""an artist nobody has a picture of isn't searched for on every look (#3130)."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from core.library2 import artwork
from core.subsonic import media
from tests.library2.test_artwork_local_first import _jpeg, lib  # noqa: F401 - fixture


@pytest.fixture
def looks(lib, monkeypatch):  # noqa: F811 - the fixture above
    db = SimpleNamespace(database_path=str(lib.tmp / "music_library.db"))
    lib.conn.execute("DELETE FROM lib2_track_files")
    asked = []
    monkeypatch.setattr(artwork, "_forget_placeholder_artist_art_once", lambda *_a: None)
    monkeypatch.setattr(artwork, "_provider_art_url", lambda _c, kind, eid, **_k: asked.append((kind, eid)))
    artwork._no_picture.clear()
    yield SimpleNamespace(lib=lib, db=db, asked=asked)
    artwork._no_picture.clear()


def _app(s):
    return media.artwork_path(s.db, s.lib.conn, None, "artist", s.lib.artist)


def test_a_music_app_redrawing_its_grid_searches_once(looks):
    assert [_app(looks) for _ in range(3)] == [None] * 3
    assert artwork.build_artwork(looks.db, looks.lib.conn, None, "artist", looks.lib.artist) is None   # the web page
    assert looks.asked == [("artist", looks.lib.artist)]


def test_a_refresh_or_a_new_name_searches_again(looks):
    _app(looks)
    artwork.build_artwork(looks.db, looks.lib.conn, None, "artist", looks.lib.artist, force=True)
    assert len(looks.asked) == 2
    _app(looks)
    assert len(looks.asked) == 2
    looks.lib.conn.execute("UPDATE lib2_artists SET spotify_id = 'x'")
    _app(looks)
    assert len(looks.asked) == 3


def test_a_picture_that_turned_up_here_is_served_at_once(looks, monkeypatch):
    _app(looks)
    monkeypatch.setattr(artwork, "_stored_image", lambda *_a: _jpeg())
    assert _app(looks)
    assert len(looks.asked) == 1


def test_running_out_of_time_isnt_there_is_none(looks, monkeypatch):
    monkeypatch.setattr(artwork, "PROVIDER_WALK_BUDGET_S", -1.0)
    _app(looks)
    _app(looks)
    assert len(looks.asked) == 2


def test_it_is_asked_again_after_a_while(looks, monkeypatch):
    _app(looks)
    now = time.monotonic()
    monkeypatch.setattr(artwork, "time", SimpleNamespace(monotonic=lambda: now + artwork.NO_PICTURE_FOR_S + 1))
    _app(looks)
    assert len(looks.asked) == 2
