"""The already-in-library check stamps the rows it kept in chunks, each committed.

One transaction for every chunk held the write lock 7 s on a 15k-row
wishlist under load; each chunk of 500 is now its own short write."""

from __future__ import annotations

from database.music_database import MusicDatabase


def _db(tmp_path, n):
    db = MusicDatabase(str(tmp_path / "music.db"))
    with db._get_connection() as conn:
        conn.executemany(
            "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data) VALUES (?, '{}')",
            [(f"t{i}",) for i in range(n)])
        conn.commit()
    return db


def test_every_row_is_stamped(tmp_path):
    db = _db(tmp_path, 1203)
    with db._get_connection() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM wishlist_tracks")]
    assert db.stamp_wishlist_owned_checked(ids + ["x", None]) == 1203
    with db._get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM wishlist_tracks WHERE owned_checked_at IS NULL").fetchone()[0] == 0


def test_each_chunk_is_committed(tmp_path, monkeypatch):
    db = _db(tmp_path, 1203)
    with db._get_connection() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM wishlist_tracks")]
    seen = []
    real = db._get_connection

    def traced():
        conn = real()
        conn.set_trace_callback(seen.append)
        return conn

    monkeypatch.setattr(db, "_get_connection", traced)
    db.stamp_wishlist_owned_checked(ids)
    kinds = [s.split()[0].upper() for s in seen if s.split()[0].upper() in ("UPDATE", "COMMIT")]
    assert kinds == ["UPDATE", "COMMIT"] * 3
