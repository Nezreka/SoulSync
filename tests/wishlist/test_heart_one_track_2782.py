"""#2782 (gskinner): one hearted song looked like its whole album on the way down.

Opening a wishlist batch before its tasks existed (queued, analysing, an album
bundle downloading) loaded the whole wishlist into the download window under
the batch's name, every song "On Wishlist". A batch now says which wishlist
rows it holds, in every phase, and the window shows those.

The library side was ruled out too: a hearted song and its album's tracklist
landing in the library never put the album's other songs on the wishlist.
"""
from __future__ import annotations

import threading
from contextlib import closing
from types import SimpleNamespace

from core.downloads.status import build_batch_status_data
from core.wishlist.processing import _run_wishlist_cycle, make_wishlist_batch_row


def _row(key, name, album="Big Album", album_id="alb-1"):
    return {"spotify_track_id": key, "track_id": key, "id": 7, "name": name,
            "track_name": name, "artists": [{"name": "Singer"}],
            "spotify_data": {"name": name, "artists": [{"name": "Singer"}],
                             "album": {"id": album_id, "name": album}},
            "profile_id": 1}


def _runtime():
    class _Exec:
        def submit(self, *a, **k):
            pass

    quiet = SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None,
                            error=lambda *a, **k: None, debug=lambda *a, **k: None)
    return SimpleNamespace(
        download_batches={}, tasks_lock=threading.Lock(),
        missing_download_executor=_Exec(), album_bundle_executor=None,
        run_full_missing_tracks_process=lambda *a, **k: None,
        get_batch_max_concurrent=lambda: 3, get_music_database=lambda: None,
        current_time_fn=__import__("time").time, profile_id=1, logger=quiet)


def test_a_batch_names_only_its_own_wishlist_rows():
    runtime = _runtime()
    hearted = _row("trk-3::alb-1", "Hit Song")
    hearted["_original_index"] = 4
    _run_wishlist_cycle(runtime, playlist_id="wishlist", cycle="albums",
                        tracks=[hearted], run_id="run-1", auto_initiated=True)
    (batch,) = runtime.download_batches.values()
    assert batch["wishlist_rows"] == [{"key": "trk-3::alb-1", "index": 4}]


def test_album_bundle_batches_name_their_rows_too():
    runtime = _runtime()
    tracks = [_row("trk-1::alb-1", "Song 1"), _row("trk-3::alb-1", "Hit Song")]
    for i, track in enumerate(tracks):
        track["_original_index"] = i
    _run_wishlist_cycle(runtime, playlist_id="wishlist", cycle="albums",
                        tracks=tracks, run_id="run-1", auto_initiated=True)
    (batch,) = runtime.download_batches.values()
    assert batch["is_album_download"]
    assert [r["key"] for r in batch["wishlist_rows"]] == ["trk-1::alb-1", "trk-3::alb-1"]


def test_status_carries_the_rows_before_any_task_exists():
    for phase in ("queued", "analysis", "album_downloading"):
        batch = make_wishlist_batch_row(
            playlist_id="wishlist", playlist_name="Wishlist (Auto - Albums)",
            track_count=1, max_concurrent=3, profile_id=1, phase=phase,
            tracks=[{**_row("trk-3::alb-1", "Hit Song"), "_original_index": 2}])
        data = build_batch_status_data("b1", batch, {}, SimpleNamespace())
        assert data["wishlist_rows"] == [{"key": "trk-3::alb-1", "index": 2}], phase


def test_the_rows_stop_once_the_tasks_exist():
    batch = make_wishlist_batch_row(
        playlist_id="wishlist", playlist_name="Wishlist (Auto - Albums)",
        track_count=1, max_concurrent=3, profile_id=1, phase="downloading",
        tracks=[_row("trk-3::alb-1", "Hit Song")])
    deps = SimpleNamespace(config_manager=SimpleNamespace(get=lambda *a, **k: 600))
    assert "wishlist_rows" not in build_batch_status_data("b1", batch, {}, deps)


def test_a_batch_shows_its_whole_runs_rows_like_the_merged_poll(monkeypatch):
    from core.runtime_state import download_batches
    runtime = _runtime()
    album_tracks = [_row("trk-1::alb-1", "Song 1"), _row("trk-3::alb-1", "Hit Song")]
    loner = _row("trk-9::alb-9", "Other Song", album="Other Album", album_id="alb-9")
    for i, track in enumerate([*album_tracks, loner]):
        track["_original_index"] = i
    _run_wishlist_cycle(runtime, playlist_id="wishlist", cycle="albums",
                        tracks=[*album_tracks, loner], run_id="run-1", auto_initiated=True)
    for batch_id, batch in runtime.download_batches.items():
        monkeypatch.setitem(download_batches, batch_id, batch)
    residual = next(b for b in runtime.download_batches.values() if not b["is_album_download"])
    data = build_batch_status_data("r", residual, {}, SimpleNamespace())
    assert data["wishlist_rows"] == [{"key": "trk-1::alb-1", "index": 0},
                                     {"key": "trk-3::alb-1", "index": 1},
                                     {"key": "trk-9::alb-9", "index": 2}]


def test_a_lone_hearted_songs_run_is_one_row(monkeypatch):
    from core.runtime_state import download_batches
    runtime = _runtime()
    hearted = {**_row("trk-3::alb-1", "Hit Song"), "_original_index": 0}
    _run_wishlist_cycle(runtime, playlist_id="wishlist", cycle="albums",
                        tracks=[hearted], run_id="run-2", auto_initiated=True)
    (batch_id, batch), = runtime.download_batches.items()
    monkeypatch.setitem(download_batches, batch_id, batch)
    assert build_batch_status_data(batch_id, batch, {}, SimpleNamespace())["wishlist_rows"] == [
        {"key": "trk-3::alb-1", "index": 0}]


def test_a_batch_without_rows_says_nothing():
    batch = make_wishlist_batch_row(
        playlist_id="library_v2_search", playlist_name="Library Automatic Search",
        track_count=0, max_concurrent=3, profile_id=1, phase="analysis")
    assert "wishlist_rows" not in build_batch_status_data("b1", batch, {}, SimpleNamespace())


def test_a_hearted_song_and_its_tracklist_leave_the_album_off_the_wishlist(tmp_path):
    from core.library2 import mirror_outbox
    from core.library2.completeness import _persist_tracklist_tracks
    from core.library2.monitor_sync import reconcile_artist_watchlist, reconcile_track_wishlist
    from database.music_database import MusicDatabase

    db = MusicDatabase(str(tmp_path / "m.db"))
    album = {"id": "alb-1", "name": "Big Album", "album_type": "album", "total_tracks": 12,
             "artists": [{"id": "art-1", "name": "Singer"}]}
    assert db.add_to_wishlist({"id": "trk-3", "name": "Hit Song", "track_number": 3,
                               "disc_number": 1, "artists": [{"id": "art-1", "name": "Singer"}],
                               "album": album},
                              source_type="top_tracks", user_initiated=True, profile_id=1)

    def wishlist():
        with closing(db._get_connection()) as conn:
            return [r[0] for r in conn.execute(
                "SELECT spotify_track_id FROM wishlist_tracks WHERE profile_id=1")]

    with closing(db._get_connection()) as conn:
        album_id = conn.execute("SELECT id FROM lib2_albums").fetchone()[0]
        _persist_tracklist_tracks(conn, album_id, [
            {"track_number": i, "disc_number": 1,
             "title": "Hit Song" if i == 3 else f"Song {i}", "spotify_id": f"trk-{i}"}
            for i in range(1, 13)], complete=True)
        conn.commit()
    mirror_outbox.drain(db)
    reconcile_artist_watchlist(db, profile_id=1)
    reconcile_track_wishlist(db, profile_id=1)
    mirror_outbox.drain(db)
    assert wishlist() == ["trk-3::alb-1"]
