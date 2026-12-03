"""an expired entity the cache can renew is served at once and renewed in the
background; anything else is a miss as before (core/metadata/cache.py)"""

from __future__ import annotations

import json
import time

import pytest

from core.metadata import cache as C
from database.music_database import MusicDatabase


@pytest.fixture()
def mc(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "m.db"))
    m = C.MetadataCache()
    monkeypatch.setattr(m, "_get_db", lambda: db)
    with C._refresh_lock:
        C._refresh_pending.clear()
        C._refresh_queue.clear()
    monkeypatch.setattr(C, "_REFRESH_PACE_S", 0)
    yield m, db
    with C._refresh_lock:
        C._refresh_pending.clear()
        C._refresh_queue.clear()


def _store(m, db, source, kind, eid, days_old, data=None):
    m.store_entity(source, kind, eid, data or {"id": eid, "name": "old", "title": "old",
                                               "artist": {"name": "Tool"}, "artists": [{"name": "Tool"}]})
    with db._get_connection() as conn:
        conn.execute("UPDATE metadata_cache_entities SET updated_at = datetime('now', ?) "
                     "WHERE source = ? AND entity_type = ? AND entity_id = ?",
                     (f"-{days_old} days", source, kind, eid))
        conn.commit()


def _wait(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_an_expired_album_is_served_and_renewed_in_the_background(mc, monkeypatch):
    m, db = mc
    calls = []

    class Deezer:
        def get_album_metadata(self, album_id):
            # the renewal bypasses the cache, so the client really fetches
            assert m.get_entity("deezer", "album", album_id) is None
            calls.append(album_id)
            m.store_entity("deezer", "album", album_id, {"id": album_id, "name": "fresh", "title": "fresh",
                                                         "artist": {"name": "Tool"}})

    monkeypatch.setattr(C, "_client", lambda source: Deezer())
    _store(m, db, "deezer", "album", "302127", days_old=40)
    assert m.get_entity("deezer", "album", "302127")["name"] == "old", "served at once, not waited for"
    assert _wait(lambda: calls == ["302127"])
    assert _wait(lambda: (m.get_entity("deezer", "album", "302127") or {}).get("name") == "fresh")


def test_one_renewal_however_many_reads(mc, monkeypatch):
    m, db = mc
    calls = []
    gate = []

    class Slow:
        def get_album_metadata(self, album_id):
            calls.append(album_id)
            _wait(lambda: gate, timeout=2)

    monkeypatch.setattr(C, "_client", lambda source: Slow())
    _store(m, db, "deezer", "album", "1", days_old=40)
    for _ in range(5):
        assert m.get_entity("deezer", "album", "1")["name"] == "old"
    gate.append(1)
    _wait(lambda: not C._refresh_pending)
    assert calls == ["1"]


def test_far_past_its_time_or_not_renewable_it_is_a_miss(mc, monkeypatch):
    m, db = mc
    monkeypatch.setattr(C, "_client", lambda source: None)
    _store(m, db, "deezer", "album", "2", days_old=30 * C.STALE_GRACE + 5)
    assert m.get_entity("deezer", "album", "2") is None
    _store(m, db, "spotify", "album", "3", days_old=40)
    assert m.get_entity("spotify", "album", "3") is None, "spotify is never renewed in the background"
    _store(m, db, "deezer", "album", "4_tracks", days_old=40)
    assert m.get_entity("deezer", "album", "4_tracks") is None, "a composite key isn't a client call"


def test_eviction_keeps_renewable_rows_through_their_grace(mc):
    m, db = mc
    _store(m, db, "deezer", "album", "5", days_old=40)
    _store(m, db, "spotify", "album", "6", days_old=40)
    _store(m, db, "deezer", "album", "7", days_old=30 * C.STALE_GRACE + 5)
    m.evict_expired()
    with db._get_connection() as conn:
        left = {r[0] for r in conn.execute("SELECT entity_id FROM metadata_cache_entities")}
    assert left == {"5"}
