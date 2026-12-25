"""Tests for ``core/listenbrainz_manager.py``.

Coverage focus: the new ``refresh_playlist(mbid)`` targeted refresh.
Pre-fix the manager only exposed ``update_all_playlists`` — every
caller that wanted to refresh ONE playlist had to re-pull all 14
cached LB playlists' details. Wasted API calls + slow + the LB
adapter's silent ``except Exception: pass`` wrapper masked the real
slowness as a UI hang.
"""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest

from core.listenbrainz_manager import ListenBrainzManager


@pytest.fixture
def tmp_db():
    """Per-test SQLite file so ``_ensure_tables`` can build its schema."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    yield path
    try:
        Path(path).unlink()
    except OSError:
        pass


def _seed_playlist(db_path: str, mbid: str, title: str, ptype: str, track_count: int):
    """Insert one cached LB playlist row + matching schema bootstrap."""
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO listenbrainz_playlists
            (playlist_mbid, title, creator, playlist_type, track_count, annotation_data, profile_id)
            VALUES (?, ?, 'ListenBrainz', ?, ?, '{}', 1)
            """,
            (mbid, title, ptype, track_count),
        )
        conn.commit()
    finally:
        conn.close()


def _build_manager(db_path: str, *, authed: bool = True) -> ListenBrainzManager:
    """Construct a manager + stub the client so we don't hit the network."""
    mgr = ListenBrainzManager(db_path=db_path, profile_id=1)
    mgr.client = MagicMock()
    mgr.client.is_authenticated.return_value = authed
    return mgr


# ---------------------------------------------------------------------------
# refresh_playlist: happy path
# ---------------------------------------------------------------------------


def test_refresh_playlist_fetches_single_playlist_only(tmp_db):
    """``refresh_playlist`` calls ONLY ``get_playlist_details`` for the
    targeted mbid — not any of the list-pulling methods that
    ``update_all_playlists`` uses."""
    mgr = _build_manager(tmp_db)
    _seed_playlist(tmp_db, "mbid-1", "Weekly Jams", "created_for", 50)

    # Non-empty ``track`` so ``_update_playlist`` doesn't trigger its
    # own defensive re-fetch (that branch is for legacy callers that
    # pass slim list-row data — not us).
    mgr.client.get_playlist_details.return_value = {
        "playlist": {
            "identifier": "https://listenbrainz.org/playlist/mbid-1",
            "title": "Weekly Jams",
            "creator": "ListenBrainz",
            "track": [
                {
                    "identifier": "https://musicbrainz.org/recording/rec-1",
                    "title": "Song",
                    "creator": "Artist",
                }
            ],
            "annotation": "",
        }
    }

    result = mgr.refresh_playlist("mbid-1")

    assert result["success"] is True
    assert result["playlist_mbid"] == "mbid-1"
    assert result["playlist_type"] == "created_for"
    mgr.client.get_playlist_details.assert_called_once_with("mbid-1")
    # The wasteful list-pulling methods must NOT be touched.
    mgr.client.get_playlists_created_for_user.assert_not_called()
    mgr.client.get_user_playlists.assert_not_called()
    mgr.client.get_collaborative_playlists.assert_not_called()


def test_refresh_playlist_returns_skipped_when_the_songs_are_unchanged(tmp_db):
    """``_update_playlist``'s smart-comparison returns "skipped" when
    the cached songs match. ``refresh_playlist`` propagates that signal
    back to the caller."""
    mgr = _build_manager(tmp_db)

    # Build a payload with the same 7 tracks.
    tracks = [
        {
            "identifier": f"https://musicbrainz.org/recording/rec-{i}",
            "title": f"Track {i}",
            "creator": "Artist",
        }
        for i in range(7)
    ]
    mgr.client.get_playlist_details.return_value = {
        "playlist": {
            "identifier": "https://listenbrainz.org/playlist/mbid-stable",
            "title": "Stable",
            "creator": "ListenBrainz",
            "track": tracks,
            "annotation": "",
        }
    }

    assert mgr.refresh_playlist("mbid-stable")["result"] == "new"
    result = mgr.refresh_playlist("mbid-stable")

    assert result["success"] is True
    assert result["result"] == "skipped"


def _lb_playlist(mbid: str, *recordings: str) -> Dict[str, Any]:
    """a playlist as listenbrainz answers it; no recordings = the list call's
    row, which never carries songs"""
    playlist = {
        "identifier": f"https://listenbrainz.org/playlist/{mbid}",
        "title": "Mine",
        "creator": "me",
        "track": [
            {
                "identifier": [f"https://musicbrainz.org/recording/{rec}"],
                "title": f"Song {rec}",
                "creator": "Artist",
            }
            for rec in recordings
        ],
    }
    return {"playlist": playlist}


def _cached_recordings(mgr: ListenBrainzManager, mbid: str) -> List[str]:
    return [t["mbid"] for t in mgr.get_cached_tracks(mbid)]


def test_a_playlist_edited_to_the_same_length_updates(tmp_db):
    mgr = _build_manager(tmp_db)
    mgr.client.get_playlist_details.return_value = _lb_playlist("mbid-1", "a", "b", "c")
    mgr.refresh_playlist("mbid-1")

    # one song swapped for another
    mgr.client.get_playlist_details.return_value = _lb_playlist("mbid-1", "a", "x", "c")
    assert mgr.refresh_playlist("mbid-1")["result"] == "updated"
    assert _cached_recordings(mgr, "mbid-1") == ["a", "x", "c"]

    # the same songs in another order
    mgr.client.get_playlist_details.return_value = _lb_playlist("mbid-1", "x", "a", "c")
    assert mgr.refresh_playlist("mbid-1")["result"] == "updated"
    assert _cached_recordings(mgr, "mbid-1") == ["x", "a", "c"]
    assert mgr.refresh_playlist("mbid-1")["result"] == "skipped"


def test_a_song_without_a_recording_is_compared_by_name(tmp_db):
    mgr = _build_manager(tmp_db)
    named = _lb_playlist("mbid-1", "a", "b")
    for track in named["playlist"]["track"]:
        track["identifier"] = []
    mgr.client.get_playlist_details.return_value = named
    mgr.refresh_playlist("mbid-1")
    assert mgr.refresh_playlist("mbid-1")["result"] == "skipped"

    named["playlist"]["track"][1]["title"] = "Another song"
    assert mgr.refresh_playlist("mbid-1")["result"] == "updated"


def test_a_failed_detail_fetch_keeps_the_cached_songs(tmp_db):
    """the list call carries no songs, so each playlist's details are fetched;
    a timeout there used to read as an empty playlist and delete them all"""
    mgr = _build_manager(tmp_db)
    mgr.client.get_playlists_created_for_user.return_value = []
    mgr.client.get_collaborative_playlists.return_value = []
    mgr.client.get_user_playlists.return_value = [_lb_playlist("mbid-1"), _lb_playlist("mbid-2")]
    mgr.client.get_playlist_details.side_effect = lambda mbid: _lb_playlist(mbid, "a", "b")
    mgr.update_all_playlists()
    assert _cached_recordings(mgr, "mbid-1") == ["a", "b"]

    # both fail, and a playlist we have never seen fails too
    mgr.client.get_user_playlists.return_value.append(_lb_playlist("mbid-new"))
    mgr.client.get_playlist_details.side_effect = lambda mbid: None
    summary = mgr.update_all_playlists()["summary"]["user"]
    assert summary == {"updated": 0, "skipped": 3, "new": 0}
    assert _cached_recordings(mgr, "mbid-1") == ["a", "b"]
    assert _cached_recordings(mgr, "mbid-2") == ["a", "b"]
    counts = {p["playlist_mbid"]: p["track_count"] for p in mgr.get_cached_playlists("user")}
    assert counts == {"mbid-1": 2, "mbid-2": 2}

    # the new one is still new once listenbrainz answers again
    mgr.client.get_playlist_details.side_effect = lambda mbid: _lb_playlist(mbid, "a", "b")
    assert mgr.update_all_playlists()["summary"]["user"]["new"] == 1


def test_a_playlist_emptied_upstream_is_emptied_here(tmp_db):
    mgr = _build_manager(tmp_db)
    mgr.client.get_playlist_details.return_value = _lb_playlist("mbid-1", "a", "b")
    mgr.refresh_playlist("mbid-1")
    mgr.client.get_playlist_details.return_value = _lb_playlist("mbid-1")
    assert mgr.refresh_playlist("mbid-1")["result"] == "updated"
    assert _cached_recordings(mgr, "mbid-1") == []


# ---------------------------------------------------------------------------
# refresh_playlist: defensive / failure modes
# ---------------------------------------------------------------------------


def test_refresh_playlist_unauthenticated_returns_failure_without_fetching(tmp_db):
    """No auth → no LB API calls. Pre-fix, ``update_all_playlists``
    had this check; the new targeted entry-point must enforce it
    consistently."""
    mgr = _build_manager(tmp_db, authed=False)

    result = mgr.refresh_playlist("mbid-anything")

    assert result["success"] is False
    assert "Not authenticated" in result["error"]
    mgr.client.get_playlist_details.assert_not_called()


def test_refresh_playlist_empty_mbid_returns_failure(tmp_db):
    """Defensive — empty mbid is a caller bug; fail loud with a
    clear error message rather than firing a malformed API call."""
    mgr = _build_manager(tmp_db)

    result = mgr.refresh_playlist("")

    assert result["success"] is False
    assert "No playlist_mbid" in result["error"]
    mgr.client.get_playlist_details.assert_not_called()


def test_refresh_playlist_returns_failure_when_upstream_returns_none(tmp_db):
    """LB API returning ``None`` (deleted playlist, transient 404)
    is a clean failure — not a silent skip. The caller decides
    whether to retry / surface."""
    mgr = _build_manager(tmp_db)
    _seed_playlist(tmp_db, "mbid-gone", "Old", "user", 10)

    mgr.client.get_playlist_details.return_value = None

    result = mgr.refresh_playlist("mbid-gone")

    assert result["success"] is False
    assert "not found upstream" in result["error"]


def test_refresh_playlist_defaults_to_user_type_for_unknown_mbid(tmp_db):
    """When the mbid isn't in the cache yet (new discovery), the
    manager defaults the playlist_type to ``user`` so the insert
    path in ``_update_playlist`` works. Avoids a NULL playlist_type
    column on the new row."""
    mgr = _build_manager(tmp_db)
    # No seed — mbid isn't cached yet.

    mgr.client.get_playlist_details.return_value = {
        "playlist": {
            "identifier": "https://listenbrainz.org/playlist/mbid-new",
            "title": "Newly Discovered",
            "creator": "ListenBrainz",
            "track": [],
            "annotation": "",
        }
    }

    result = mgr.refresh_playlist("mbid-new")

    assert result["success"] is True
    assert result["playlist_type"] == "user"


def test_refresh_playlist_exception_propagates_not_swallowed(tmp_db):
    """If the LB client raises (network failure, JSON parse error),
    the exception must propagate. Pre-fix the wrapping adapter
    silently swallowed; the manager is the right layer to surface
    real errors so the adapter can decide how to log."""
    mgr = _build_manager(tmp_db)
    _seed_playlist(tmp_db, "mbid-boom", "Boom", "user", 1)
    mgr.client.get_playlist_details.side_effect = ConnectionError("LB unreachable")

    with pytest.raises(ConnectionError):
        mgr.refresh_playlist("mbid-boom")


# ---------------------------------------------------------------------------
# Cost guard: refresh_playlist is strictly cheaper than update_all_playlists.
# ---------------------------------------------------------------------------


def test_refresh_playlist_does_not_walk_cleanup_or_rolling_series_for_unrelated_playlists(tmp_db):
    """``update_all_playlists`` runs ``_cleanup_old_playlists`` +
    ``_ensure_rolling_mirrors_from_cache`` at the tail. Those are
    fine for a full-refresh batch but wasted work for a single-
    playlist refresh. Pin that the targeted method skips them."""
    mgr = _build_manager(tmp_db)
    _seed_playlist(tmp_db, "mbid-narrow", "Narrow", "user", 0)

    mgr.client.get_playlist_details.return_value = {
        "playlist": {
            "identifier": "https://listenbrainz.org/playlist/mbid-narrow",
            "title": "Narrow",
            "creator": "ListenBrainz",
            "track": [],
            "annotation": "",
        }
    }

    # Spy the cleanup method.
    cleanup_calls: List[Any] = []
    original_cleanup = mgr._cleanup_old_playlists
    mgr._cleanup_old_playlists = lambda: cleanup_calls.append(True) or original_cleanup()

    mgr.refresh_playlist("mbid-narrow")

    assert cleanup_calls == []  # Cleanup must NOT fire for targeted refresh.


# ---------------------------------------------------------------------------
# sync_created_for_index: cache new periods without re-pulling cached ones
# ---------------------------------------------------------------------------


def _lb_listing(mbid: str, title: str) -> Dict[str, Any]:
    # createdfor list rows carry no tracks — _update_playlist fetches details
    return {"playlist": {"identifier": f"https://listenbrainz.org/playlist/{mbid}", "title": title}}


def test_sync_created_for_index_caches_only_unseen_playlists(tmp_db):
    mgr = _build_manager(tmp_db)
    _seed_playlist(tmp_db, "old-week", "Weekly Jams for u, week of 2026-08-24 Mon", "created_for", 3)
    mgr.client.get_playlists_created_for_user.return_value = [
        _lb_listing("new-week", "Weekly Jams for u, week of 2026-09-14 Mon"),
        _lb_listing("old-week", "Weekly Jams for u, week of 2026-08-24 Mon"),
    ]
    mgr.client.get_playlist_details.return_value = {"playlist": {
        "identifier": "https://listenbrainz.org/playlist/new-week",
        "title": "Weekly Jams for u, week of 2026-09-14 Mon",
        "track": [],
    }}

    result = mgr.sync_created_for_index()

    assert result == {"success": True, "new": 1}
    mgr.client.get_playlist_details.assert_called_once_with("new-week")
    conn = sqlite3.connect(tmp_db)
    try:
        rows = conn.execute(
            "SELECT playlist_mbid, playlist_type FROM listenbrainz_playlists ORDER BY playlist_mbid"
        ).fetchall()
    finally:
        conn.close()
    assert rows == [("new-week", "created_for"), ("old-week", "created_for")]


def test_sync_created_for_index_noop_when_nothing_new(tmp_db):
    mgr = _build_manager(tmp_db)
    _seed_playlist(tmp_db, "old-week", "Weekly Jams for u, week of 2026-08-24 Mon", "created_for", 3)
    mgr.client.get_playlists_created_for_user.return_value = [
        _lb_listing("old-week", "Weekly Jams for u, week of 2026-08-24 Mon"),
    ]

    assert mgr.sync_created_for_index() == {"success": True, "new": 0}
    mgr.client.get_playlist_details.assert_not_called()


def test_sync_created_for_index_unauthenticated_makes_no_calls(tmp_db):
    mgr = _build_manager(tmp_db, authed=False)

    assert mgr.sync_created_for_index()["success"] is False
    mgr.client.get_playlists_created_for_user.assert_not_called()


# ---------------------------------------------------------------------------
# the covers come from the network: nobody waits for them at the database
# ---------------------------------------------------------------------------


def _tracks_of(db_path: str, mbid: str) -> list:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT t.recording_mbid, t.album_cover_url FROM listenbrainz_tracks t "
            "JOIN listenbrainz_playlists p ON p.id = t.playlist_id WHERE p.playlist_mbid = ? "
            "ORDER BY t.position", (mbid,)).fetchall()
    finally:
        conn.close()


def test_the_database_is_free_while_covers_are_fetched(tmp_db, monkeypatch):
    """the playlist was written first, its covers fetched after, and the commit
    came last. until then nothing else could be saved to the music database"""
    mgr = _build_manager(tmp_db)
    asked = []

    def covers(rows):
        other = sqlite3.connect(tmp_db, timeout=0)      # it fails at once if it has to wait
        try:
            other.execute("CREATE TABLE IF NOT EXISTS somebody_else (x)")
            other.execute("INSERT INTO somebody_else VALUES (1)")
            other.commit()
        finally:
            other.close()
        asked.append(len(rows))
        for row in rows:
            row["album_cover_url"] = f"https://covers/{row['recording_mbid']}"

    monkeypatch.setattr(mgr, "_fetch_cover_art_parallel", covers)
    mgr.client.get_playlist_details.return_value = _lb_playlist("mbid-1", "a", "b")
    assert mgr.refresh_playlist("mbid-1")["result"] == "new"
    assert _tracks_of(tmp_db, "mbid-1") == [("a", "https://covers/a"), ("b", "https://covers/b")]
    mgr.client.get_playlist_details.return_value = _lb_playlist("mbid-1", "a", "c", "b")
    assert mgr.refresh_playlist("mbid-1")["result"] == "updated"
    assert [r[0] for r in _tracks_of(tmp_db, "mbid-1")] == ["a", "c", "b"]
    assert asked == [2, 3]


def test_a_playlist_stored_by_someone_else_meanwhile_is_updated(tmp_db, monkeypatch):
    """two shelves asked for at once both find it new and both fetch it. the
    second one updates what the first stored, it doesn't trip over it"""
    mgr, other = _build_manager(tmp_db), _build_manager(tmp_db)
    monkeypatch.setattr(other, "_fetch_cover_art_parallel", lambda rows: None)
    other.client.get_playlist_details.return_value = _lb_playlist("mbid-1", "a")
    first = []
    monkeypatch.setattr(mgr, "_fetch_cover_art_parallel",
                        lambda rows: first.append(other.refresh_playlist("mbid-1")["result"]))
    mgr.client.get_playlist_details.return_value = _lb_playlist("mbid-1", "a", "b")
    assert mgr.refresh_playlist("mbid-1")["result"] == "updated" and first == ["new"]
    assert [r[0] for r in _tracks_of(tmp_db, "mbid-1")] == ["a", "b"]


def test_it_waits_for_the_lock_as_long_as_the_rest_of_the_app(tmp_db, monkeypatch):
    """sqlite3 gives up after 5 s on its own, everything else here waits 30"""
    waits = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: waits.append(kw.get("timeout")) or real(*a, **kw))
    mgr = _build_manager(tmp_db)
    monkeypatch.setattr(mgr, "_fetch_cover_art_parallel", lambda rows: None)
    mgr.client.get_playlist_details.return_value = _lb_playlist("mbid-1", "a")
    mgr.refresh_playlist("mbid-1")
    assert len(waits) > 2 and set(waits) == {30.0}
