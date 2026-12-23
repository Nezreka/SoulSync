"""a just-added episode's still is often a path the media server hasn't made
a picture for yet, so the wide card stayed blank (#2819, "The Ramparts of
Ice" S02E11). the still route falls back to the show's backdrop."""

from __future__ import annotations

import pytest
from werkzeug.exceptions import NotFound

from api.video.poster import still_or_show_backdrop


def _stream(have):
    calls = []

    def stream_art(kind, item_id, art):
        calls.append((kind, item_id, art))
        if (kind, item_id, art) in have:
            return f"{kind}:{item_id}:{art}"
        raise NotFound()

    return stream_art, calls


def test_the_episodes_own_still_comes_first():
    stream, calls = _stream({("episode", 7, "poster"), ("show", 3, "backdrop")})
    assert still_or_show_backdrop(stream, lambda _e: 3, 7) == "episode:7:poster"
    assert calls == [("episode", 7, "poster")]


def test_a_still_the_server_cant_give_falls_back_to_the_shows_backdrop():
    stream, calls = _stream({("show", 3, "backdrop")})
    assert still_or_show_backdrop(stream, lambda _e: 3, 7) == "show:3:backdrop"
    assert calls == [("episode", 7, "poster"), ("show", 3, "backdrop")]


def test_no_still_and_no_show_is_still_a_404():
    stream, _ = _stream(set())
    with pytest.raises(NotFound):
        still_or_show_backdrop(stream, lambda _e: None, 7)
