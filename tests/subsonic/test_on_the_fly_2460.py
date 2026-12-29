"""Regression tests for #2460: app preloads before first scrobble must not wish an unplayed song."""
from __future__ import annotations

import time

from flask import Response

from api import subsonic as S
from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth


def _setup_client(tmp_path, monkeypatch, client_name: str):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    _, auth = _make_auth(mdb)
    auth = {**auth, "c": client_name}
    S._scrobblers = None
    OTF.clear_stream_cache()
    resolved = OTF.ResolvedOtfStream(
        url="https://cdn.example/a.m4a",
        content_type="audio/mp4",
        headers={},
        suffix="m4a",
        bitrate=130,
    )
    monkeypatch.setattr(OTF, "resolve_stream", lambda db, r, **kw: resolved)
    monkeypatch.setattr(OTF, "start_background_cache", lambda db, r, **kw: True)
    app = _make_app(
        mdb,
        {"music_apps.on_the_fly_enabled": True},
        proxy_url=lambda url, headers=None, **kw: Response(b"x"),
    )
    return mdb, auth, app.test_client()


def test_repeated_preloads_before_first_scrobble_do_not_wish_2460(tmp_path, monkeypatch):
    """Tempus repro: three rapid preload stream starts for B before A scrobbles count as 1, not 3."""
    mdb, auth, c = _setup_client(tmp_path, monkeypatch, "Tempus")
    a = OTF.register_track(mdb, title="Song A", artist="Someone", duration_ms=110000)
    b = OTF.register_track(mdb, title="Song A (Slowed + Reverb)", artist="Someone", duration_ms=125000)

    c.get("/rest/stream", query_string={**auth, "id": f"otf-{a['id']}"})
    for _ in range(3):
        c.get("/rest/stream", query_string={**auth, "id": f"otf-{b['id']}"})
    c.get("/rest/scrobble", query_string={**auth, "id": f"otf-{a['id']}", "submission": "true"})

    with mdb._get_connection() as conn:
        wished = conn.execute("SELECT COUNT(*) FROM wishlist_tracks").fetchone()[0]
    ra, rb = OTF.get_track(mdb, a["id"]), OTF.get_track(mdb, b["id"])
    assert ra["play_count"] == 1 and ra["promoted"] == 0
    assert rb["play_count"] == 1 and rb["promoted"] == 0
    assert wished == 0


def test_preloaded_song_played_and_scrobbled_once_is_not_wished_2460(tmp_path, monkeypatch):
    """Feishin repro: B preloaded before A scrobbles, then B played & scrobbled once -> 1 play;
    playing & scrobbling B a second time reaches 2 plays and promotes."""
    mdb, auth, c = _setup_client(tmp_path, monkeypatch, "Feishin")
    a = OTF.register_track(mdb, title="Song A", artist="Someone", duration_ms=110000)
    b = OTF.register_track(mdb, title="Song B", artist="Someone", duration_ms=125000)

    c.get("/rest/stream", query_string={**auth, "id": f"otf-{a['id']}"})
    c.get("/rest/stream", query_string={**auth, "id": f"otf-{b['id']}"})
    # A ends and marks Feishin as a scrobbler
    c.get("/rest/scrobble", query_string={**auth, "id": f"otf-{a['id']}", "submission": "true"})

    # Now B actually plays and scrobbles for the first time (even well after the preload)
    with mdb._get_connection() as conn:
        conn.execute(
            "UPDATE subsonic_otf_tracks SET last_played_at = ? WHERE id = ?",
            (time.time() - 600, b["id"]),
        )
        conn.commit()
    c.get("/rest/stream", query_string={**auth, "id": f"otf-{b['id']}"})
    c.get("/rest/scrobble", query_string={**auth, "id": f"otf-{b['id']}", "submission": "true"})

    rb1 = OTF.get_track(mdb, b["id"])
    assert rb1["play_count"] == 1
    assert rb1["promoted"] == 0
    with mdb._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM wishlist_tracks").fetchone()[0] == 0

    # A real second listen & scrobble promotes B
    c.get("/rest/stream", query_string={**auth, "id": f"otf-{b['id']}"})
    c.get("/rest/scrobble", query_string={**auth, "id": f"otf-{b['id']}", "submission": "true"})

    rb2 = OTF.get_track(mdb, b["id"])
    assert rb2["play_count"] == 2
    assert rb2["promoted"] == 1
    with mdb._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM wishlist_tracks").fetchone()[0] == 1


def test_non_scrobbling_app_still_promotes_on_real_replay_2460(tmp_path, monkeypatch):
    """An app that never scrobbles still counts a second stream once the song could have ended."""
    mdb, auth, c = _setup_client(tmp_path, monkeypatch, "DumbPlayer")
    a = OTF.register_track(mdb, title="Song A", artist="Someone", duration_ms=110000)

    c.get("/rest/stream", query_string={**auth, "id": f"otf-{a['id']}"})
    c.get("/rest/stream", query_string={**auth, "id": f"otf-{a['id']}"})
    assert OTF.get_track(mdb, a["id"])["play_count"] == 1

    with mdb._get_connection() as conn:
        conn.execute(
            "UPDATE subsonic_otf_tracks SET last_played_at = ? WHERE id = ?",
            (time.time() - 120, a["id"]),
        )
        conn.commit()
    c.get("/rest/stream", query_string={**auth, "id": f"otf-{a['id']}"})
    ra = OTF.get_track(mdb, a["id"])
    assert ra["play_count"] == 2
    assert ra["promoted"] == 1
