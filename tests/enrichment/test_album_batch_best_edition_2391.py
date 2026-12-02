"""#2391 (PfannkuchenWolf): the album batches took the first similar edition.

spotify and itunes walk the artist's album list newest first and took the
first name scoring 0.80. 'Vessels' vs 'Vessels 2.0' scores 0.82 and
'Album' vs 'Album (Deluxe Edition)' scores 1.0 once the brackets go, so the
library album got the other edition's ids, date and genres, and Library
Re-tag then offered to write them over correct tags.
"""

from __future__ import annotations

import importlib
import threading
from types import SimpleNamespace

import pytest

from core.worker_utils import pick_album_match

_WORKERS = [
    ("core.spotify_worker", "SpotifyWorker", ["7wn9cO4MyWyzWBKrlD6NJc", "4iJ9B2uDKJzclQo7U9BqS8",
                                              "1rq7yp9kJnvxYPsyN7hoBV"]),
    ("core.itunes_worker", "iTunesWorker", ["1423748662", "1215484112", "1215484999"]),
]


def _worker(module, cls, albums, library):
    worker = object.__new__(getattr(importlib.import_module(module), cls))
    worker.name_similarity_threshold = 0.80
    worker.batch_inter_item_sleep = 0
    worker._stop_event = threading.Event()
    worker.stats = {"matched": 0, "not_found": 0, "errors": 0}
    worker.client = SimpleNamespace(get_artist_albums=lambda *a, **k: albums)
    worker._get_unmatched_albums_for_artist = lambda artist_id: library
    matched = {}
    worker._update_album = lambda db_id, album: matched.__setitem__(db_id, album.id)
    worker._mark_status = lambda kind, db_id, status: matched.__setitem__(db_id, status)
    return worker, matched


def _batch(worker, module):
    item = {"artist_id": 1, "artist_name": "STARSET"}
    if "spotify" in module:
        item["spotify_artist_id"] = "0K1q0nXQ8is36PzOKAMbNe"
    else:
        item["itunes_artist_id"] = "1019386123"
    worker._process_album_batch(item)


@pytest.mark.parametrize("module,cls,ids", _WORKERS)
def test_the_album_gets_its_own_edition_not_the_newer_one(module, cls, ids):
    albums = [SimpleNamespace(id=ids[0], name="Vessels 2.0"),
              SimpleNamespace(id=ids[1], name="Vessels"),
              SimpleNamespace(id=ids[2], name="Transmissions")]
    worker, matched = _worker(module, cls, albums, [{"id": 10, "title": "Vessels"}])
    _batch(worker, module)
    assert matched == {10: ids[1]}


@pytest.mark.parametrize("module,cls,ids", _WORKERS)
def test_a_numbered_reissue_alone_is_not_taken(module, cls, ids):
    albums = [SimpleNamespace(id=ids[0], name="Vessels 2.0"),
              SimpleNamespace(id=ids[2], name="Transmissions")]
    worker, matched = _worker(module, cls, albums, [{"id": 10, "title": "Vessels"}])
    _batch(worker, module)
    assert matched == {10: "not_found"}


@pytest.mark.parametrize("module,cls,ids", _WORKERS)
def test_the_plain_album_beats_its_deluxe_listed_first(module, cls, ids):
    albums = [SimpleNamespace(id=ids[0], name="Transmissions (Deluxe Edition)"),
              SimpleNamespace(id=ids[1], name="Transmissions")]
    worker, matched = _worker(module, cls, albums, [{"id": 10, "title": "Transmissions"},
                                                    {"id": 11, "title": "Transmissions (Deluxe Edition)"}])
    _batch(worker, module)
    assert matched == {10: ids[1], 11: ids[0]}


def _score(a, b):
    from difflib import SequenceMatcher
    from core.worker_utils import normalize_release_title
    return SequenceMatcher(None, normalize_release_title(a), normalize_release_title(b)).ratio()


def test_the_picker_keeps_what_matched_before():
    pick = lambda title, names: getattr(pick_album_match(  # noqa: E731
        title, [SimpleNamespace(name=n) for n in names], _score, 0.80), "name", None)
    # only a deluxe edition listed: still the match it always was
    assert pick("Album", ["Album (Deluxe Edition)"]) == "Album (Deluxe Edition)"
    # a number written in brackets on one side is the same number
    assert pick_album_match("Hits, Vol. 2", [SimpleNamespace(name="Hits (Vol. 2)")],
                            lambda a, b: 1.0, 0.80) is not None
    # an edition note with a number is still the album
    assert pick("Album", ["Album (25th Anniversary Edition)"]) == "Album (25th Anniversary Edition)"
    # years are a remaster date, not another release
    assert pick_album_match("Blue", [SimpleNamespace(name="Blue 2021 Remaster")],
                            lambda a, b: 1.0, 0.80) is not None
    assert pick("Vessels", ["Vessels 2.0"]) is None
    assert pick("Vessels 2.0", ["Vessels"]) is None
    assert pick("Nothing Like It", ["Vessels"]) is None
