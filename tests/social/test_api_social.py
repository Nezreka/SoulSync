"""api/social.py: the webui contract, with the household path working
with no node configured at all"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask

from api import social as api_social
from core.settings import ConfigManager
from database.music_database import MusicDatabase
from database.player_database import PlayerDatabase

NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music.db"))
    monkeypatch.setenv("SOULSYNC_CONFIG_PATH", str(tmp_path / "config.json"))
    config = ConfigManager(str(tmp_path / "config.json"))  # no node_url: unconfigured
    music_db = MusicDatabase(str(tmp_path / "music.db"))
    player_db = PlayerDatabase(str(tmp_path / "player.db"))
    api_social.configure(get_database=lambda: music_db, config_manager=config,
                         get_player_database=lambda: player_db)
    app = Flask(__name__)
    app.register_blueprint(api_social.create_blueprint())
    return {"app": app, "music_db": music_db, "player_db": player_db, "config": config}


def _seed_plays(music_db, profile_id, artist, plays=3):
    from core.listening_scope import listening_owner

    owner = listening_owner(music_db, profile_id)
    conn = music_db._get_connection()
    try:
        for i in range(plays):
            stamp = (NOW - timedelta(days=1, seconds=profile_id * 100 + i)).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                "INSERT INTO listening_history (track_id, title, artist, album, played_at, "
                "duration_ms, server_source, profile_id) VALUES (?, ?, ?, 'Alb', ?, 60000, 'test', ?)",
                (f"{profile_id}-{artist}-{i}", f"{artist} Song {i}", artist, stamp, owner))
        conn.commit()
    finally:
        conn.close()


def test_overview_household_without_node(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Me")
    housemate = music_db.create_profile("Mate")
    _seed_plays(music_db, me, "Shared Band")
    _seed_plays(music_db, housemate, "Shared Band")
    for pid, handle in ((me, "me"), (housemate, "mate")):
        player_db.create_social_profile(pid, profile_key="k" * 64)
        player_db.update_social_profile(pid, enabled=True, handle=handle,
                                        display_name=handle.title())
    client = rig["app"].test_client()
    body = client.get(f"/api/social/overview?profile_id={me}").get_json()
    assert body["profile"]["handle"] == "me"
    assert body["friends"] == [] and body["incoming"] == [] and body["outgoing"] == []
    assert body["baselines_telemetry"] is None  # no node, no baselines
    assert len(body["household"]) == 1
    card = body["household"][0]
    assert card["source"] == "household"
    assert card["profile_id"] == housemate
    assert card["handle"] == "mate"
    # identical listening: artist overlap is total (0.7 of the score);
    # neither snapshot has genre data, so the genre third contributes 0
    assert card["taste_match"] == 70.0
    # both profiles read the shared pile, so its snapshot counts all 6 plays
    assert card["stats_snapshot"]["period_30d"]["play_count"] == 6
    assert card["presence"] is None


def _own_pile(music_db, profile_id):
    """a profile with its own listenbrainz account reads its own pile,
    not the shared one (core/listening_scope)"""
    conn = music_db._get_connection()
    try:
        conn.execute("UPDATE profiles SET listenbrainz_token = 'tok' WHERE id = ?", (profile_id,))
        conn.commit()
    finally:
        conn.close()


def test_view_household_handle(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Me")
    housemate = music_db.create_profile("Mate")
    _own_pile(music_db, housemate)
    _seed_plays(music_db, me, "Band A")
    _seed_plays(music_db, housemate, "Band B")
    for pid, handle in ((me, "me"), (housemate, "mate")):
        player_db.create_social_profile(pid, profile_key="k" * 64)
        player_db.update_social_profile(pid, enabled=True, handle=handle)
    client = rig["app"].test_client()
    body = client.get(f"/api/social/view/mate?profile_id={me}").get_json()
    assert body["profile"]["source"] == "household"
    assert body["taste_match"] == 0.0
    assert [a["name"] for a in body["in_their_rotation"]] == ["Band B"]
    assert body["playlists"] == []


def test_profile_save_without_node_keeps_local_row(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Saver")
    client = rig["app"].test_client()
    body = client.post("/api/social/profile/save", json={
        "profile_id": me, "enabled": True, "handle": "@Saver", "display_name": "Saver",
        "visibility": "public", "show_now_playing": True}).get_json()
    # enabled but no node: the save is recorded, the sync error is said
    assert body["ok"] is False and "MetaSync" in body["error"]
    row = player_db.get_social_profile(me)
    assert row["enabled"] is True and row["handle"] == "saver"
    assert row["owner_public_key"]  # identity was made locally regardless


def test_profile_save_disabled_and_delete(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Quiet")
    client = rig["app"].test_client()
    body = client.post("/api/social/profile/save", json={
        "profile_id": me, "enabled": False, "handle": "quiet"}).get_json()
    assert body["ok"] is True and body["profile"]["handle"] == "quiet"
    body = client.post("/api/social/profile/delete", json={"profile_id": me}).get_json()
    assert body["ok"] is True
    assert player_db.get_social_profile(me) is None


def test_search_without_node_is_empty_not_broken(rig):
    music_db = rig["music_db"]
    me = music_db.create_profile("Searcher")
    client = rig["app"].test_client()
    body = client.get(f"/api/social/search?q=any&profile_id={me}").get_json()
    assert body["results"] == []
    assert "error" in body


def test_blend_creates_a_real_playlist(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Blender")
    housemate = music_db.create_profile("Mate")
    _seed_plays(music_db, me, "Band A")
    _seed_plays(music_db, housemate, "Band B")
    for pid, handle in ((me, "me"), (housemate, "mate")):
        player_db.create_social_profile(pid, profile_key="k" * 64)
        player_db.update_social_profile(pid, enabled=True, handle=handle)
    client = rig["app"].test_client()
    body = client.post("/api/social/blend", json={"profile_id": me, "target_handle": "mate"}).get_json()
    assert body["ok"] is True
    assert body["name"] == "Blend with @mate"
    assert body["track_count"] == 6  # 3 + 3, nothing owned (no lib2 tracks seeded)
    assert body["owned_count"] == 0 and body["missing_count"] == 6
    tracks = music_db.get_mirrored_playlist_tracks(body["playlist_id"], profile_id=me)
    assert len(tracks) == 6
