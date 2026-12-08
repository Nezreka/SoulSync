"""#2514: a finished listen of an unowned (on-the-fly) song reaches the
listening history, stats and scrobbling, like an owned song's. a stream start
or a now-playing scrobble never adds history, and the two-play wishlist count
(#2433, #2460) is unchanged."""
from core.subsonic import on_the_fly as OTF
from tests.subsonic.test_on_the_fly_2460 import _setup_client


def _history(mdb):
    with mdb._get_connection() as conn:
        return [tuple(r) for r in conn.execute(
            "SELECT title, artist, lib2_track_id FROM listening_history ORDER BY id").fetchall()]


def test_a_finished_unowned_listen_is_in_the_history(tmp_path, monkeypatch):
    mdb, auth, c = _setup_client(tmp_path, monkeypatch, "Feishin")
    otf = OTF.register_track(mdb, title="Unity", artist="TheFatRat", album="Unity", duration_ms=249000)
    c.get("/rest/stream", query_string={**auth, "id": f"otf-{otf['id']}"})
    assert _history(mdb) == []                      # a stream start is not a listen
    r = c.post("/rest/scrobble", data={**auth, "id": f"otf-{otf['id']}", "submission": "true"})
    assert r.status_code == 200
    assert _history(mdb) == [("Unity", "TheFatRat", None)]
    assert OTF.get_track(mdb, otf["id"])["play_count"] == 1


def test_a_now_playing_scrobble_adds_no_history(tmp_path, monkeypatch):
    mdb, auth, c = _setup_client(tmp_path, monkeypatch, "Feishin")
    otf = OTF.register_track(mdb, title="Unity", artist="TheFatRat", duration_ms=249000)
    r = c.post("/rest/scrobble", data={**auth, "id": f"otf-{otf['id']}", "submission": "false"})
    assert r.status_code == 200
    assert _history(mdb) == []


def test_the_listen_is_marked_for_scrobbling(tmp_path, monkeypatch):
    mdb, auth, c = _setup_client(tmp_path, monkeypatch, "Feishin")
    otf = OTF.register_track(mdb, title="Unity", artist="TheFatRat", duration_ms=249000)
    marked = []
    orig = type(mdb).mark_play_scrobble_eligible

    def spy(self, play_id, **kw):
        marked.append(play_id)
        return orig(self, play_id, **kw)

    monkeypatch.setattr(type(mdb), "mark_play_scrobble_eligible", spy)
    c.post("/rest/scrobble", data={**auth, "id": f"otf-{otf['id']}", "submission": "true"})
    assert len(marked) == 1
