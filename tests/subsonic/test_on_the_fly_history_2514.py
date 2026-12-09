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


def test_two_unowned_songs_in_the_same_second_each_mark_their_own_play(tmp_path, monkeypatch):
    mdb, auth, c = _setup_client(tmp_path, monkeypatch, "Feishin")
    a = OTF.register_track(mdb, title="Unity", artist="TheFatRat", duration_ms=249000)
    b = OTF.register_track(mdb, title="Monody", artist="TheFatRat", duration_ms=290000)
    marked = []
    orig = type(mdb).mark_play_scrobble_eligible

    def spy(self, play_id, **kw):
        marked.append(play_id)
        return orig(self, play_id, **kw)

    monkeypatch.setattr(type(mdb), "mark_play_scrobble_eligible", spy)
    same = "1733700000000"
    c.post("/rest/scrobble", data={**auth, "id": f"otf-{a['id']}", "submission": "true", "time": same})
    c.post("/rest/scrobble", data={**auth, "id": f"otf-{b['id']}", "submission": "true", "time": same})
    with mdb._get_connection() as conn:
        ids = {r[1]: r[0] for r in conn.execute("SELECT id, title FROM listening_history").fetchall()}
    assert sorted(marked) == sorted([ids["Unity"], ids["Monody"]])


def test_the_play_id_is_never_another_songs_from_the_same_second(tmp_path):
    """a play with no track id that lands on an existing row (the same listen
    again) must answer that row, not the newest NULL-id play of that second"""
    from database.music_database import MusicDatabase

    mdb = MusicDatabase(str(tmp_path / "m.db"))
    at = "2026-12-08T12:00:00Z"
    unity = {"track_id": None, "title": "Unity", "artist": "TheFatRat", "album": "",
             "played_at": at, "duration_ms": 249000, "server_source": "soulsync_web", "profile_id": 1}
    monody = dict(unity, title="Monody")
    first = mdb.record_web_player_play(dict(unity))
    mdb.record_web_player_play(dict(monody))            # newer row, same second
    again = mdb.record_web_player_play(dict(unity))     # the same listen once more
    with mdb._get_connection() as conn:
        titles = dict(conn.execute("SELECT id, title FROM listening_history").fetchall())
    assert again is None or titles[again] == "Unity"
    assert titles[first] == "Unity"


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
