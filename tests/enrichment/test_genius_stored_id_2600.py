"""#2600: a stored Genius id written as the text of a bytes value
("b'9793834'") failed int() once a second forever: the failure recorded no
attempt, so the same item was first in the queue again at once."""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from core.genius_worker import GeniusWorker
from core.library2.provider_attempts import attempt_state
from database.music_database import MusicDatabase
from tests.lib2_seed import RowDb, track


def _worker(tmp_path, stored):
    """one song in the library, it and its artist matched to ``stored``"""
    path = str(tmp_path / "music.db")
    with closing(MusicDatabase(path)._get_connection()) as conn:
        track(conn, "Someone", "Album", "Song")
        for table in ("artists", "tracks"):
            conn.execute(f"UPDATE lib2_{table} SET external_ids=?", (json.dumps({"genius": stored}),))
        conn.commit()

    class _Client:
        asked = []

        def get_artist(self, gid):
            self.asked.append(gid)
            return {"id": gid, "name": "Someone"}

        def get_song(self, gid):
            self.asked.append(gid)
            return {"id": gid, "title": "Song", "primary_artist": {"id": 1, "name": "Someone"}}

        def get_lyrics(self, url):
            return None

        extract_description = staticmethod(lambda _text: None)

        def search(self, name, per_page=5):  # a stored id is never searched past
            raise AssertionError("searched by name")

        search_artist = search_song = search

    w = object.__new__(GeniusWorker)
    w.db, w.client, w.retry_days, w.name_similarity_threshold = RowDb(path), _Client(), 30, 0.80
    _Client.asked = []
    w.stats = {"matched": 0, "not_found": 0, "errors": 0}
    return w


def _status(w, kind):
    with closing(w.db._get_connection()) as conn:
        return attempt_state(conn, entity_type=kind, entity_id=1).get("genius", {}).get("status")


@pytest.mark.parametrize("raw, expected", [
    (9793834, 9793834), ("9793834", 9793834), (b"9793834", 9793834),
    ("b'9793834'", 9793834), ('b"9793834"', 9793834), (" 42 ", 42),
    ("b'97x'", None), ("abc", None), ("", None), (None, None), (0, None), (True, None), ("-5", None),
])
def test_a_stored_id_is_read_exactly_or_refused(raw, expected):
    assert GeniusWorker._usable_id(raw) == expected


def test_the_bytes_text_id_enriches_the_artist(tmp_path):
    w = _worker(tmp_path, "b'9793834'")
    w._process_artist(1, "Someone")
    assert w.client.asked == [9793834] and _status(w, "artist") == "matched"


def test_an_unusable_id_is_recorded_so_the_queue_moves_on(tmp_path):
    w = _worker(tmp_path, "b'not-an-id'")
    w._process_track(1, "Song", "Someone")
    assert not w.client.asked and _status(w, "track") == "error"


def test_a_lookup_that_fails_is_recorded_too(tmp_path):
    """the id stays and the queue moves on. an artist's is known to be theirs,
    there was only nothing to read of it"""
    w = _worker(tmp_path, "123")

    def boom(gid):
        raise RuntimeError("genius down")
    w.client.get_artist = w.client.get_song = boom
    w._process_item({"type": "artist", "id": 1, "name": "Someone"})
    w._process_item({"type": "track", "id": 1, "name": "Song", "artist": "Someone"})
    assert _status(w, "artist") and _status(w, "track") == "error"


def test_a_lookup_that_finds_nothing_is_recorded_too(tmp_path):
    w = _worker(tmp_path, "123")
    w.client.get_song = lambda gid: None
    w._process_track(1, "Song", "Someone")
    assert _status(w, "track") == "error"
