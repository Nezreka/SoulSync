"""v10: a failed state save wrote ~100 bytes of JSON as the game's newest
Instant Resume; every launch tried it and started fresh. The migration takes
those away and leaves real states."""

from __future__ import annotations

from database import games_database
from database.games_database import GamesDatabase, _drop_placeholder_states


def _game(db: GamesDatabase) -> int:
    sid = db.upsert_system("n64", "Nintendo 64")
    db.replace_system_catalog(sid, [{"name": "Super Mario 64 (USA)", "roms": [{"name": "sm64.z64", "size": 1}]}])
    return db.list_games(sid)[0]["id"]


def _state(conn, game_id: int, path) -> None:
    conn.execute(
        "INSERT INTO game_save_states (profile_id, game_id, session_id, kind, slot, core_id, "
        "core_version_hash, state_path, size, label) VALUES (1, ?, 's', 'instant_resume', 0, 'c', 'h', ?, ?, 'x')",
        (game_id, str(path), path.stat().st_size if path.is_file() else 91))


def test_placeholders_go_real_states_stay(tmp_path):
    db = GamesDatabase(str(tmp_path / "games.db"))
    gid = _game(db)
    fake = tmp_path / "fake.state"
    fake.write_bytes(b'{"session_id": "d335", "core_id": "mupen64plus_next", "disc": 0, "seq": 1}')
    real = tmp_path / "real.state"
    real.write_bytes(b"\x00\x01" * 400)  # small but a state
    big = tmp_path / "big.state"
    big.write_bytes(b"S" * 4096)
    with db.connect() as conn:
        for path in (fake, real, big):
            _state(conn, gid, path)
        conn.commit()
        assert _drop_placeholder_states(conn) == 1
        conn.commit()
        left = sorted(r[0] for r in conn.execute("SELECT state_path FROM game_save_states"))
    assert left == sorted([str(real), str(big)])
    assert not fake.exists() and real.exists() and big.exists()


def test_they_go_from_a_library_that_was_cleaned_before(tmp_path):
    """games that never came up went on making them after v10's cleaning"""
    path = tmp_path / "games_library.db"
    db = GamesDatabase(str(path))
    gid = _game(db)
    left = tmp_path / "left.state"
    left.write_bytes(b'{"session_id": "4f8b5d64", "core_id": "lrps2", "disc": 0, "seq": 1}')
    small = tmp_path / "small.state"
    small.write_bytes(b"\x01" * 700)  # an Atari 2600's whole state is this small
    away = tmp_path / "unplugged" / "x.state"
    with db.connect() as conn:
        for file in (left, tmp_path / "gone.state", small, away):
            _state(conn, gid, file)
        conn.execute("ALTER TABLE game_save_states DROP COLUMN save_sha256")
        conn.execute("ALTER TABLE game_sessions DROP COLUMN stopped")
        conn.execute("PRAGMA user_version = 24")
        conn.commit()
    games_database._initialized_paths.discard(str(path.resolve()))
    with GamesDatabase(str(path)).connect() as conn:
        kept = [tuple(r) for r in conn.execute("SELECT state_path, save_sha256 FROM game_save_states ORDER BY id")]
        conn.execute("SELECT stopped FROM game_sessions")
    assert kept == [(str(small), None), (str(away), None)] and not left.exists() and small.exists()
