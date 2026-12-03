"""the guide's music channels survive a server restart: a cold read is a
pass over every owned track (13 s on a big library), and the dev server
restarts all day. kept on disk per profile, scope and clean setting."""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

import api.player as P  # noqa: E402


@pytest.fixture
def counted(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "_music_disk_path", lambda: tmp_path / "player_cache" / "music_channels.json")
    calls = []

    def fake_read(conn, hide_explicit=False):
        calls.append(hide_explicit)
        return [{"id": "genre:jazz", "name": "Jazz", "count": len(calls)}]
    from core.player import music_channels as mc
    monkeypatch.setattr(mc, "read", fake_read)
    P._music_cache.clear()
    yield calls
    P._music_cache.clear()


def _as_admin():
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = 1
    return c


def test_a_restart_reads_the_kept_copy(counted):
    c = _as_admin()
    first = c.get("/api/player/music-channels").get_json()["channels"]
    assert len(counted) == 1
    P._music_cache.clear()  # what a restart does to the in-memory copy
    again = c.get("/api/player/music-channels").get_json()["channels"]
    assert again == first and len(counted) == 1


def test_an_old_copy_is_read_again(counted, monkeypatch):
    c = _as_admin()
    c.get("/api/player/music-channels")
    P._music_cache.clear()
    monkeypatch.setattr(P, "_MUSIC_CACHE_SECONDS", -1)
    c.get("/api/player/music-channels")
    assert len(counted) == 2
