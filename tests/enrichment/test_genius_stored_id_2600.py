"""#2600: a stored Genius id written as the text of a bytes value
("b'9793834'") failed int() once a second forever: the failure recorded no
attempt, so the same item was first in the queue again at once."""

from __future__ import annotations

import pytest

from core.genius_worker import GeniusWorker


def _worker(existing):
    w = object.__new__(GeniusWorker)
    w.stats = {"matched": 0, "not_found": 0, "errors": 0}
    w.marks = []
    w.calls = []
    w._get_existing_id = lambda entity_type, entity_id: existing
    w._mark_status = lambda entity_type, entity_id, status: w.marks.append((entity_type, entity_id, status))
    w.updated = []
    w._update_artist = lambda aid, full, search: w.updated.append(("artist", aid, full["id"]))
    w._update_track = lambda tid, full, search, lyrics: w.updated.append(("track", tid, full["id"]))

    class _Client:
        def get_artist(self, gid):
            w.calls.append(gid)
            return {"id": gid}

        def get_song(self, gid):
            w.calls.append(gid)
            return {"id": gid}

        def get_lyrics(self, url):
            return None

        def search_artist(self, name):  # a stored id is never searched past
            raise AssertionError("searched by name")

        search_song = search_artist
    w.client = _Client()
    return w


@pytest.mark.parametrize("raw, expected", [
    (9793834, 9793834), ("9793834", 9793834), (b"9793834", 9793834),
    ("b'9793834'", 9793834), ('b"9793834"', 9793834), (" 42 ", 42),
    ("b'97x'", None), ("abc", None), ("", None), (None, None), (0, None), (True, None), ("-5", None),
])
def test_a_stored_id_is_read_exactly_or_refused(raw, expected):
    assert GeniusWorker._usable_id(raw) == expected


def test_the_bytes_text_id_enriches_the_artist():
    w = _worker("b'9793834'")
    w._process_artist(7, "Someone")
    assert w.calls == [9793834] and w.updated == [("artist", 7, 9793834)] and w.marks == []


def test_an_unusable_id_is_recorded_so_the_queue_moves_on():
    w = _worker("b'not-an-id'")
    w._process_track(9, "Song", "Someone")
    assert w.calls == []
    assert w.marks == [("track", 9, "error")]


def test_a_lookup_that_fails_is_recorded_too():
    w = _worker("123")

    def boom(gid):
        raise RuntimeError("genius down")
    w.client.get_artist = boom
    w._process_artist(7, "Someone")
    assert w.marks == [("artist", 7, "error")] and w.updated == []


def test_a_lookup_that_finds_nothing_is_recorded_too():
    w = _worker("123")
    w.client.get_song = lambda gid: None
    w._process_track(9, "Song", "Someone")
    assert w.marks == [("track", 9, "error")]
