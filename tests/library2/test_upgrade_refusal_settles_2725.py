"""#2725: an automatic upgrade whose search turned up only copies no better
than the file was searched again on every Wishlist run (every few minutes),
and a row from before attempts were remembered was never ended. a refusal
ends the attempt now: the automatic row leaves, the wait doubles; a row a
person asked for stays. an old row with no attempt on record expires."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from core.library2 import upgrade_attempts as U
from database.music_database import MusicDatabase
from tests import lib2_seed

NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)


def _ts(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(database_path=str(tmp_path / "music.db"))


def _track(conn, tmp_path):
    path = tmp_path / "song.mp3"
    path.write_bytes(b"x")
    return lib2_seed.track(conn, "Artist", "Album", "Song", path=str(path), track_number=1, disc_number=1)


def _wish(conn, track_id, added, profile_id=1):
    info = json.dumps({"source": "library_v2", "lib2_track_id": track_id, "upgrade_check": True})
    return conn.execute(
        "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, source_type, source_info, profile_id, date_added) "
        "VALUES (?, '{}', 'library_v2', ?, ?, ?)",
        (f"lib2:{track_id}:{added}", info, profile_id, added)).lastrowid


def test_a_refused_attempt_steps_aside_and_waits_longer(db, tmp_path):
    with db._get_connection() as conn:
        tid = _track(conn, tmp_path)
        attempt_at = NOW - timedelta(hours=1)
        U.stamp_tracks(conn, [tid], now=attempt_at)
        auto = _wish(conn, tid, _ts(attempt_at))                       # made by the attempt
        person = _wish(conn, tid, _ts(attempt_at - timedelta(days=3)))  # Enhance Quality, by hand
        conn.commit()
        removed = U.settle_refused(conn, tid, now=NOW)
        conn.commit()
        left = {r[0] for r in conn.execute("SELECT id FROM wishlist_tracks")}
        stamp = json.loads(conn.execute("SELECT upgrade_attempt FROM lib2_tracks WHERE id=?", (tid,)).fetchone()[0])
    assert removed == 1
    assert auto not in left and person in left
    # the second miss on the same file: twice the wait
    assert stamp["count"] == 2 and stamp["at"] == _ts(NOW)


def test_an_old_row_with_no_attempt_on_record_expires(db, tmp_path):
    with db._get_connection() as conn:
        tid = _track(conn, tmp_path)
        old = _wish(conn, tid, _ts(NOW - timedelta(days=5)))
        fresh = _wish(conn, tid, _ts(NOW - timedelta(hours=2)))
        conn.commit()
        expired = U.expired_wishes(conn, [1], now=NOW)
    assert old in expired
    # one still in its first window isn't cut short
    assert fresh not in expired


def test_the_start_gate_settles_a_refused_upgrade():
    from pathlib import Path

    src = Path("core/downloads/candidates.py").read_text(encoding="utf-8")
    assert "upgrade_refusals += 1" in src
    assert "upgrade_attempts.settle_refused(_conn, server_upgrade_intent.track_id)" in src
