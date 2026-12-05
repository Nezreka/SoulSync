"""files the import pipeline is working on are left to it.

Dec 5: a download copied into a transfer folder that is the library itself
sat there for a few seconds while it was checked and tagged. the folder
watcher adopted it as a loose song (a "Various Artists" album of one, year
2010), the pipeline then moved it to its album folder, and the row was left
pointing at nothing: New Music showed an album whose songs said "That track
isn't in your library"."""
from __future__ import annotations

import os

import pytest

from core.imports import in_flight
from core.library2 import autolink, media_server_sync, tag_cache

ROOT = os.path.normpath("/music") + os.sep
LOOSE = os.path.join(ROOT, "04 - RHYNO.flac")


@pytest.fixture(autouse=True)
def _clean():
    in_flight._forget()
    yield
    in_flight._forget()


def test_a_held_file_is_held_in_either_spelling_until_released():
    in_flight.hold(r"H:\Music\04 - RHYNO.flac")
    assert in_flight.is_held(r"H:\Music\04 - RHYNO.flac")
    assert in_flight.is_held("H:/Music/04 - RHYNO.flac")
    assert not in_flight.is_held(r"H:\Music\05 - Sexy Magic.flac")
    in_flight.release("H:/Music/04 - RHYNO.flac")
    assert not in_flight.is_held(r"H:\Music\04 - RHYNO.flac")
    assert not in_flight.is_held(None) and not in_flight.is_held("")


def test_a_hold_nobody_lets_go_runs_out():
    in_flight.hold(LOOSE)
    import time
    assert in_flight.is_held(LOOSE, now=time.monotonic() + in_flight.HOLD_SECONDS - 5)
    assert not in_flight.is_held(LOOSE, now=time.monotonic() + in_flight.HOLD_SECONDS + 5)


class _Cursor:
    def execute(self, *_a, **_k):
        return self

    def fetchone(self):
        return None


def test_the_folder_watcher_leaves_a_file_the_pipeline_holds(monkeypatch):
    linked = []
    monkeypatch.setattr(autolink, "link_download_into_library_v2", lambda ctx, **kw: linked.append(ctx) or 1)
    monkeypatch.setattr("core.library2.library_roots.load_roots", lambda cur: {ROOT: 0})
    monkeypatch.setattr(media_server_sync.os.path, "isfile", lambda p: True)
    monkeypatch.setattr("core.library2.unmapped_trigger.schedule_unmapped_artist_reconcile", lambda cm: None)
    monkeypatch.setattr(tag_cache, "read_tag_snapshot", lambda p: {
        "error": None, "title": "RHYNO", "artist": "Travis Scott", "album_artist": "Grand Theft Auto VI",
        "album": "Grand Theft Auto VI: The Album", "track_number": 4, "duration_ms": 180000})

    in_flight.hold(LOOSE)
    assert media_server_sync.adopt_scanned_file(_Cursor(), LOOSE, None, "folder_watch") is False
    assert linked == []

    # let go (the pipeline linked it where it landed), a file still there is adopted as before
    in_flight.release(LOOSE)
    assert media_server_sync.adopt_scanned_file(_Cursor(), LOOSE, None, "folder_watch") is True
    assert len(linked) == 1
