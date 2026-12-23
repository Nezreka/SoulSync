from types import SimpleNamespace

import pytest

from tests.games.test_games_session_control import _app


@pytest.mark.parametrize("source", ["torrent", "usenet", "soulseek"])
def test_match_existing_game_transfer(tmp_path, monkeypatch, source):
    import api.clients as clients
    from core.client_match import compose_known

    client, lib, games, who = _app(tmp_path, monkeypatch)
    who["admin"] = True
    monkeypatch.setattr("core.games.download_monitor.ensure_started", lambda: True)
    monkeypatch.setattr(clients, "_known", lambda kind: {})
    item = SimpleNamespace(id="ABC", name="Kirby", username="peer", filename="folder/Kirby.sfc", size=100)

    class Queue:
        async def get_all(self):
            return [item]

        get_all_downloads = get_all

    if source == "soulseek":
        monkeypatch.setattr(clients, "_slskd_only", lambda client: Queue())
    else:
        monkeypatch.setattr(f"core.{source}_clients.get_active_adapter", Queue)
    body = {"game_id": games["Kirby Super Star (USA)"], "source": source, "client_ref": "ABC",
            "username": "peer", "filename": item.filename, "system_code": "ps2"}
    url = "/api/games/downloads/adopt"
    assert client.post(url, json={**body, "client_ref": "gone", "filename": "gone"}).status_code == 409
    result = client.post(url, json=body)
    assert result.status_code == 200, result.data
    row = lib.db.get_download(result.json["download_id"])
    assert row["adopted"] and row["system_code"] == "snes" and row["size_bytes"] == 100
    assert client.post(url, json=body).status_code == 409
    known = compose_known(game_rows=lib.db.list_active_downloads, music_tasks=list, audiobook_rows=list,
                          video_rows=list, torrent_plugin=lambda: None, usenet_plugin=lambda: None)
    if source == "soulseek":
        assert known["slskd"][("peer", item.filename)]["kind"] == "game"
        lib.acquisition._poll_soulseek_download(row, [{
            "username": "peer", "filename": item.filename, "requested_at": "2020-01-01T00:00:00Z",
            "size": 100, "bytes_transferred": 50, "state": "InProgress", "speed": 42,
        }])
        assert lib.db.get_download(row["id"])["speed_bps"] == 42
        original = tmp_path / "Kirby.sfc"
        original.write_bytes(b"preserve")
        monkeypatch.setattr(lib.acquisition, "_slskd_dir", lambda: tmp_path)
        assert not lib.acquisition._cleanup_client_file(row, original)
        assert original.exists()
    else:
        assert known[source]["abc" if source == "torrent" else "ABC"]["kind"] == "game"
