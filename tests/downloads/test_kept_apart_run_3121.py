"""a download run of a playlist kept out of the library: what is there already
isn't fetched again, and the rest is told to go there (core/playlists/apart.py)"""

from __future__ import annotations

import pytest

from core.downloads import master as mw
from core.playlists import apart
from core.runtime_state import download_batches, download_tasks
from database.music_database import MusicDatabase
from tests.downloads.test_downloads_master import (  # noqa: F401
    _build_deps,
    _seed_batch,
    no_persisted_album_pins,
    reset_state,
)
from tests.playlists.test_kept_apart_3121 import _keep, _song, _wish, _wishes, mix  # noqa: F401


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.delenv(apart.FOLDER_ENV, raising=False)
    out = MusicDatabase(database_path=str(tmp_path / "music.db"))
    monkeypatch.setattr("database.music_database.MusicDatabase", lambda *a, **k: out)
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: out)
    yield out
    apart._reset_for_tests()


def _run(songs, **batch):
    _seed_batch("B1", profile_id=1, **batch)
    mw.run_full_missing_tracks_process("B1", batch.get("playlist_id", "wishlist"), songs, _build_deps())
    return ([r.get("match_reason") for r in download_batches["B1"]["analysis_results"]],
            {t["track_info"]["name"]: bool(t["track_info"].get(apart.KEY)) for t in download_tasks.values()})


def test_a_run_of_the_playlist(db, mix, tmp_path):  # noqa: F811
    _keep(db, tmp_path, mix["songs"][0])
    said, fetched = _run([dict(s) for s in mix["songs"]], source_playlist_ref=mix["ref"], playlist_name="Weekly mix",
                         batch_source="spotify")
    assert said[0] == "kept_apart" and fetched == {"Two Lane Road": True, "Night Shift": True}


def test_the_wishlists_own_run(db, mix, tmp_path):  # noqa: F811
    first, second, third = mix["songs"]
    _wish(db, first, mix["ref"])
    _wish(db, second, mix["ref"])
    _wish(db, third)
    _keep(db, tmp_path, first)
    _wish(db, first, mix["ref"])
    wishes = _wishes(db)
    songs = [{**s, "source_info": wishes.get(s["id"], {apart.ON: mix["id"]})} for s in mix["songs"]]
    said, fetched = _run(songs, force_download_all=True)
    assert said[0] == "kept_apart" and fetched == {"Two Lane Road": True, "Night Shift": False}


def test_a_forced_download_fetches_it_again(db, mix, tmp_path):  # noqa: F811
    _keep(db, tmp_path, mix["songs"][0])
    _said, fetched = _run([dict(mix["songs"][0])], source_playlist_ref=mix["ref"], playlist_name="Weekly mix",
                          batch_source="spotify", force_download_all=True, ignore_manual_matches=True)
    assert fetched == {"River Lights": True}


def test_any_other_run_marks_nothing(db, mix, tmp_path):  # noqa: F811
    _said, fetched = _run([_song(7, "Plain Song")])
    assert fetched == {"Plain Song": False}
