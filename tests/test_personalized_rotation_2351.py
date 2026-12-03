"""#2351: a personalized playlist (a daily mix, hidden gems) can be rotating,
like a mirror (#2039): a song it downloaded is removed once it leaves, unless
something keeps it. and its current songs keep their downloads: a song still
in a daily mix wasn't protected by it, and aged out of the retention window
while the mix still served it."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.personalized.rotation import membership, rotating_ids, set_rotating
from core.library.expired_cleanup import normalize_track_key
from tests.test_playlist_rotation_2039 import _download, _scan, _titles  # noqa: F401
from tests.test_playlist_rotation_2039 import db  # noqa: F401  (the fixture)

OLD = (datetime.now(timezone.utc) - timedelta(days=120)).strftime("%Y-%m-%d %H:%M:%S")


def _mix(db, name="Daily Mix 1", titles=("Stay",), profile_id=1, rotating=False):
    conn = db._get_connection()
    from database.personalized_schema import ensure_personalized_schema
    ensure_personalized_schema(conn)
    pk = conn.execute(
        "INSERT INTO personalized_playlists (profile_id, kind, variant, name) VALUES (?, 'daily_mix', ?, ?)",
        (profile_id, name, name)).lastrowid
    for i, t in enumerate(titles):
        conn.execute(
            "INSERT INTO personalized_playlist_tracks (playlist_id, position, track_name, artist_name, "
            "spotify_track_id) VALUES (?, ?, ?, 'Artist', ?)", (pk, i, t, f"sp-{t}"))
    conn.commit()
    if rotating:
        assert set_rotating(db, pk, profile_id, True)
    return pk


def test_not_rotating_until_told(db):
    pk = _mix(db)
    assert rotating_ids(db) == set()
    assert set_rotating(db, pk, 1, True)
    assert rotating_ids(db) == {pk} and rotating_ids(db, 2) == set()
    # another profile can't flip it
    assert not set_rotating(db, pk, 2, False)
    assert rotating_ids(db) == {pk}


def test_membership_reads_the_current_songs(db):
    _mix(db, titles=("Stay", "Go"), rotating=True)
    (pl,) = membership(db, normalize_track_key)
    assert pl["name"] == "Daily Mix 1" and pl["rotating"] is True
    assert normalize_track_key("Artist", "Stay") in pl["keys"] and "id:sp-Go" in pl["keys"]


def test_a_song_that_left_a_rotating_mix_is_proposed(db):
    _mix(db, titles=("Stay",), rotating=True)
    _download(db, "Stay", ctx="Daily Mix 1")
    _download(db, "Gone", ctx="Daily Mix 1")
    res, findings = _scan(db)
    assert _titles(findings) == ["Gone"]
    assert findings[0]["details"]["rotated_out"] is True


def test_a_mix_that_isnt_rotating_lets_go_of_nothing(db):
    _mix(db, titles=("Stay",))
    _download(db, "Gone", ctx="Daily Mix 1")
    _, findings = _scan(db)
    assert findings == []


def test_a_song_still_in_the_mix_outlives_the_retention_window(db):
    _mix(db, titles=("Stay",))
    _download(db, "Stay", ctx="Daily Mix 1", created=OLD)
    _download(db, "Gone", ctx="Daily Mix 1", created=OLD)
    _, findings = _scan(db, {"playlist_retention": "1w"})
    assert _titles(findings) == ["Gone"]


def test_the_switch_through_the_app(monkeypatch):
    web_server = pytest.importorskip("web_server")
    import api.mirrored_playlists as mp
    turned_on = []
    monkeypatch.setattr(mp, "_ensure_cleaner_enabled", lambda: turned_on.append(1) or True)
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = 1
    try:
        r = c.put("/api/personalized/playlist/hidden_gems/rotating", json={"rotating": True})
        assert r.status_code == 200 and r.get_json()["cleaner_turned_on"] is True
        assert turned_on == [1]
        got = c.get("/api/personalized/playlist/hidden_gems").get_json()["playlist"]
        assert got["rotating"] is True
        listed = {p["kind"]: p for p in c.get("/api/personalized/playlists").get_json()["playlists"]}
        assert listed["hidden_gems"]["rotating"] is True
        assert c.put("/api/personalized/playlist/hidden_gems/rotating", json={"rotating": "yes"}).status_code == 400
    finally:
        c.put("/api/personalized/playlist/hidden_gems/rotating", json={"rotating": False})
    assert c.get("/api/personalized/playlist/hidden_gems").get_json()["playlist"]["rotating"] is False


def test_the_automation_sets_its_playlists(db, monkeypatch):
    """the personalized pipeline's Rotating box marks each playlist it syncs,
    every run, and turns the cleaner on"""
    from types import SimpleNamespace

    import api.mirrored_playlists as mp
    from core.automation.handlers.personalized_pipeline import apply_rotating
    turned_on = []
    monkeypatch.setattr(mp, "_ensure_cleaner_enabled", lambda: turned_on.append(1) or True)
    a = _mix(db, name="Daily Mix 1")
    b = _mix(db, name="Daily Mix 2")
    rows = {("daily_mix", "Daily Mix 1"): a, ("daily_mix", "Daily Mix 2"): b}
    manager = SimpleNamespace(database=db,
                              ensure_playlist=lambda kind, variant, pid: SimpleNamespace(id=rows[(kind, variant)]))
    kinds = [{"kind": "daily_mix", "variant": "Daily Mix 1"}, {"kind": "daily_mix", "variant": "Daily Mix 2"}]
    assert apply_rotating(manager, kinds, 1, True) == 2
    assert rotating_ids(db) == {a, b} and turned_on == [1]
    assert apply_rotating(manager, kinds[:1], 1, False) == 1
    assert rotating_ids(db) == {b}
