"""an install from before the index-based queue keeps its queues and gains the column"""

from __future__ import annotations

import sqlite3

from core.subsonic import store as S


def test_an_old_queue_table_gains_current_index_and_keeps_its_rows(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "old.db"))
    conn.execute("""CREATE TABLE subsonic_play_queues (profile_id INTEGER NOT NULL, device_id INTEGER NOT NULL,
                    track_ids TEXT NOT NULL, current_id TEXT, position_ms INTEGER NOT NULL DEFAULT 0,
                    changed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, changed_by TEXT,
                    PRIMARY KEY (profile_id, device_id))""")
    conn.execute("INSERT INTO subsonic_play_queues (profile_id, device_id, track_ids, current_id) "
                 "VALUES (1, 2, '[\"tr-5\"]', 'tr-5')")
    conn.commit()
    S.ensure_tables(conn.cursor())
    S.ensure_tables(conn.cursor())          # twice is fine
    cols = {r[1] for r in conn.execute("PRAGMA table_info(subsonic_play_queues)")}
    assert "current_index" in cols
    assert conn.execute("SELECT track_ids, current_id FROM subsonic_play_queues").fetchone() == ('["tr-5"]', 'tr-5')
