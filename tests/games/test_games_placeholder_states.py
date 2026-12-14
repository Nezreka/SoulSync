"""v10: a failed state save wrote ~100 bytes of JSON as the game's newest
Instant Resume; every launch tried it and started fresh. The migration takes
those away and leaves real states."""

from __future__ import annotations

from database.games_database import GamesDatabase, _drop_placeholder_states


def test_placeholders_go_real_states_stay(tmp_path):
    db = GamesDatabase(str(tmp_path / "games.db"))
    sid = db.upsert_system("n64", "Nintendo 64")
    db.replace_system_catalog(sid, [{"name": "Super Mario 64 (USA)", "roms": [{"name": "sm64.z64", "size": 1}]}])
    gid = db.list_games(sid)[0]["id"]
    fake = tmp_path / "fake.state"
    fake.write_bytes(b'{"session_id": "d335", "core_id": "mupen64plus_next", "disc": 0, "seq": 1}')
    real = tmp_path / "real.state"
    real.write_bytes(b"\x00\x01" * 400)  # small but a state
    big = tmp_path / "big.state"
    big.write_bytes(b"S" * 4096)
    with db.connect() as conn:
        for path in (fake, real, big):
            conn.execute(
                "INSERT INTO game_save_states (profile_id, game_id, session_id, kind, slot, core_id, "
                "core_version_hash, state_path, size, label) VALUES (1, ?, 's', 'instant_resume', 0, 'c', 'h', ?, ?, 'x')",
                (gid, str(path), path.stat().st_size))
        conn.commit()
        assert _drop_placeholder_states(conn) == 1
        conn.commit()
        left = sorted(r[0] for r in conn.execute("SELECT state_path FROM game_save_states"))
    assert left == sorted([str(real), str(big)])
    assert not fake.exists() and real.exists() and big.exists()
