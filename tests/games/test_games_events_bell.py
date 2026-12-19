"""a game download that lands or fails is said in the activity feed (the bell),
as music's and video's downloads are; the automation triggers still fire"""

from __future__ import annotations

import core.games.events as events
import core.runtime_state as runtime_state


def test_downloads_ring_the_bell(monkeypatch):
    said = []
    monkeypatch.setattr(runtime_state, "add_activity_item", lambda *a, **k: said.append(a))
    events.publish("games_download_verified", {"title": "Super Mario 64", "system": "n64"})
    events.publish("games_download_failed", {"title": "Zelda", "system": "snes", "reason": "no seeders"})
    events.publish("games_wishlist_processed", {"count": 3})  # not bell-worthy
    assert said == [
        ("", "Game downloaded", "Super Mario 64 (N64): verified and filed", "Now"),
        ("", "Game download failed", "Zelda (SNES): no seeders", "Now"),
    ]


def test_a_failing_feed_never_breaks_the_seam(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no feed")

    monkeypatch.setattr(runtime_state, "add_activity_item", boom)
    events.publish("games_download_verified", {"title": "x"})  # no raise
