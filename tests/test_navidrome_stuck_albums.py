"""An album a scan took and still could not map is not queued every hour.

Navidrome folders the catalogue never imported (a copy of another album's
files) were "new" on every incremental run: their artists were processed again
each time, 15-25 minutes with the repair jobs paused."""

import json
import time
from types import SimpleNamespace

from core import database_update_worker as duw


class _Db:
    def __init__(self):
        self.meta = {}

    def get_metadata(self, key):
        return self.meta.get(key)

    def set_metadata(self, key, value):
        self.meta[key] = value


def _album(album_id, *track_ids):
    return SimpleNamespace(ratingKey=album_id, title=f"Album {album_id}"), \
        [SimpleNamespace(ratingKey=t) for t in track_ids]


def _run(db, album, tracks):
    stuck = duw._StuckAlbums(db, "navidrome")
    verdict = stuck.still_stuck(album, tracks)
    stuck.save()
    return verdict


def test_queued_once_then_left_alone_while_unchanged():
    db = _Db()
    album, tracks = _album("al-1", "t1", "t2")
    assert _run(db, album, tracks) is False      # first sight: queue its artist
    assert _run(db, album, tracks) is True       # still unmapped: leave it
    assert _run(db, album, tracks) is True


def test_a_changed_album_is_queued_again():
    db = _Db()
    album, tracks = _album("al-1", "t1", "t2")
    _run(db, album, tracks)
    _run(db, album, tracks)
    _, changed = _album("al-1", "t1", "t2", "t3")
    assert _run(db, album, changed) is False


def test_a_day_later_it_is_tried_again(monkeypatch):
    db = _Db()
    album, tracks = _album("al-1", "t1")
    _run(db, album, tracks)
    _run(db, album, tracks)
    later = time.time() + duw.STUCK_ALBUM_HOURS * 3600 + 60
    monkeypatch.setattr(duw.time, "time", lambda: later)
    assert _run(db, album, tracks) is False


def test_a_run_that_stopped_before_the_album_keeps_its_mark():
    """an incremental run stops after 25 complete albums in a row: an album it
    did not reach keeps its mark, and is left alone when a later run sees it"""
    db = _Db()
    album, tracks = _album("al-1", "t1")
    _run(db, album, tracks)                      # queued
    other, other_tracks = _album("al-2", "t9")
    _run(db, other, other_tracks)                # a run that never reached al-1
    assert _run(db, album, tracks) is True       # still stuck: left alone


def test_an_old_mark_is_forgotten(monkeypatch):
    db = _Db()
    album, tracks = _album("al-1", "t1")
    _run(db, album, tracks)
    later = time.time() + 2 * duw.STUCK_ALBUM_HOURS * 3600 + 60
    monkeypatch.setattr(duw.time, "time", lambda: later)
    other, other_tracks = _album("al-2", "t9")
    _run(db, other, other_tracks)
    state = json.loads(db.meta["navidrome_stuck_albums"])
    assert list(state["queued"]) == ["al-2"]


def test_the_first_versions_marks_are_read():
    db = _Db()
    album, tracks = _album("al-1", "t1")
    fp = duw._StuckAlbums._fingerprint(tracks)
    db.meta["navidrome_stuck_albums"] = json.dumps({"queued": {"al-1": fp}, "stuck": {}})
    assert _run(db, album, tracks) is True
