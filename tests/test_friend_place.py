"""visiting a friend's place from here: the proxy, who may visit, and where
you are in its titles kept on this server. this server is its own friend
here, so a visit goes out through api/friend_place.py and comes back in
through the friend gate in web_server; only the network between is a call."""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402
from core.friends import links as F  # noqa: E402
from core.friends import place as P  # noqa: E402
from core.friends import sharing as SH  # noqa: E402
from core.friends import store as S  # noqa: E402
from core.friends import wire as W  # noqa: E402


class Answer:
    def __init__(self, r):
        self.status, self.headers, self._data = r.status_code, dict(r.headers), r.get_data()

    # a real answer is read once: whatever is asked for second is empty
    def _once(self):
        data, self._left = getattr(self, "_left", self._data), b""
        return data

    def stream(self, size):
        yield self._once()

    def read(self, size=None):
        return self._once()

    def release_conn(self):
        pass

    @property
    def data(self):
        self._once()
        return self._data


@pytest.fixture
def friend(monkeypatch):
    db = web_server.get_database()
    me = F._identity()
    row = S.save_link(db, lookup_id=me.lookup_id, public_key=me.public_key, name="Alex's place",
                      addresses=[f"https://192-168-1-9.{me.lookup_id[:32]}.connect.ssync.net:8443"],
                      cert_fingerprint="ab" * 32, own_secret=S.new_secret(), their_secret=S.new_secret())
    sent = []

    def fetch(identity, *, to_id, addresses, pin, path, headers=None):
        sent.append((path, dict(headers or {})))
        if monkeypatch_offline:
            raise W.Unreachable("refused")
        h = {**(headers or {}), **W.sign(identity, to_id, path, b"", method="GET")}

        def there():
            # its own thread: its own request, as another server's would be. in
            # this one, the friend's sign-in would become this request's
            return Answer(web_server.app.test_client().get(path, headers=h,
                                                           environ_overrides={CONNECT_ENVIRON_KEY: True}))
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(1) as pool:
            return pool.submit(there).result(), addresses[0]
    monkeypatch_offline = False
    monkeypatch.setattr(W, "fetch", fetch)
    SH.save_share(db, me.lookup_id, {**SH.NOTHING, "libraries": [1]})
    P.set_visitors(db, row["id"], [1])
    SH._reset_for_tests()
    yield {"row": row, "sent": sent, "offline": lambda: monkeypatch.setattr(W, "fetch", _offline)}
    S.remove(db, row["id"])
    SH.forget(db, me.lookup_id)
    P.forget(db, row["id"])


def _offline(*a, **k):
    raise W.Unreachable("refused")


def _client(profile=1):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        s["profile_id"] = profile
    return c


def test_the_friends_place_is_its_share(friend):
    fid = friend["row"]["id"]
    r = _client().get(f"/api/friends/{fid}/api/player/libraries")
    assert r.status_code == 200, r.data
    assert {lib["kind"] for lib in r.get_json()["libraries"]} == {"movie"}
    path, headers = friend["sent"][-1]
    assert path == "/api/player/libraries" and headers["X-Friend-Viewer"] == "Admin"


def test_a_seek_reaches_the_friend(friend):
    fid = friend["row"]["id"]
    _client().get(f"/api/friends/{fid}/api/player/stream/movie/1?part=2", headers={"Range": "bytes=100-"})
    path, headers = friend["sent"][-1]
    assert path == "/api/player/stream/movie/1?part=2" and headers["Range"] == "bytes=100-"


def test_what_isnt_shared_isnt_asked_for(friend):
    fid = friend["row"]["id"]
    for path in ("/api/profiles", "/api/player/settings", "/api/devices", "/api/friend-servers"):
        assert _client().get(f"/api/friends/{fid}{path}").status_code == 404, path
    assert _client().post(f"/api/friends/{fid}/api/player/libraries").status_code == 404
    assert not friend["sent"]


def test_everyone_visits_unless_kept_out(friend):
    db = web_server.get_database()
    fid = friend["row"]["id"]
    pid = db.create_profile(name="Friend place visitor", allowed_sides="both")
    try:
        # someone added after the link can visit too: nobody has to remember them
        assert _client(pid).get(f"/api/friends/{fid}/api/player/libraries").status_code == 200
        P.set_visitors(db, fid, [1])
        assert _client(pid).get(f"/api/friends/{fid}/api/player/libraries").status_code == 404
        assert _client(pid).get("/api/friends").get_json()["friends"] == []
        assert [f["name"] for f in _client().get("/api/friends").get_json()["friends"]] == ["Alex's place"]
        P.set_visitors(db, fid, [1, pid])
        assert _client(pid).get(f"/api/friends/{fid}/api/player/libraries").status_code == 200
    finally:
        db.delete_profile(pid)


def test_why_the_friend_refused_reaches_you(friend):
    from core.friends import sharing
    fid = friend["row"]["id"]
    r = _client().get(f"/api/friends/{fid}/api/player/playable/track/1")
    assert r.status_code == 403 and r.get_json()["error"], r.data        # music isn't shared
    sharing.forget(web_server.get_database(), F._identity().lookup_id)
    r = _client().get(f"/api/friends/{fid}/api/player/libraries")
    assert (r.status_code, r.get_json()["error"]) == (403, "nothing_shared")


def test_an_offline_friend_says_so(friend):
    friend["offline"]()
    r = _client().get(f"/api/friends/{friend['row']['id']}/api/player/libraries")
    assert (r.status_code, r.get_json()["error"]) == (502, "friend_offline")


def test_where_you_are_is_kept_here_and_apart(friend):
    fid = friend["row"]["id"]
    c = _client()
    base = f"/api/friends/{fid}/api/player"
    r = c.put(base + "/progress", json={"item_type": "movie", "item_id": "42", "position_seconds": 600,
                                        "duration_seconds": 6000, "meta": {"title": "Their movie"}})
    assert r.status_code == 200 and r.get_json()["progress"]["item_type"] == "movie", r.data
    got = c.get(base + "/progress?item_type=movie&item_id=42").get_json()["progress"]
    assert got["position_seconds"] == 600
    rail = c.get(base + "/continue").get_json()["items"]
    assert [(i["item_type"], i["item_id"]) for i in rail] == [("movie", "42")]
    # this server's own movie 42 and its own rail know nothing of it
    assert c.get("/api/player/progress?item_type=movie&item_id=42").get_json()["progress"] is None
    own = c.get("/api/player/continue?friends=1").get_json()["items"]
    assert all(i.get("item_id") != "42" or i.get("item_type") != "movie" for i in own)
    # it is on this server's rail only as the friend's, never as one of ours
    assert all(i.get("friend") for i in own if str(i.get("item_type", "")).startswith("f"))
    assert not friend["sent"]                                   # the friend never heard of it
    c.post(base + "/progress/finish", json={"item_type": "movie", "item_id": "42"})
    assert c.get(base + "/watched?item_type=movie").get_json()["ids"] == ["42"]


def test_the_name_the_friend_sees():
    assert P.viewer_name({"id": 4, "name": "Mia"}, tell=True) == "Mia"
    hidden = P.viewer_name({"id": 4, "name": "Mia"}, tell=False)
    assert "Mia" not in hidden and hidden == P.viewer_name({"id": 4, "name": "Mia"}, tell=False)
    assert hidden != P.viewer_name({"id": 5, "name": "Leo"}, tell=False)


@pytest.mark.parametrize("name", ["Mia", "José", "Иван", "美咲 🎧", "100%25", "UTF-8''Mia"])
def test_a_name_in_any_alphabet_gets_there(friend, monkeypatch, name):
    seen, become = [], SH.become
    monkeypatch.setattr(P, "viewer_name", lambda profile, *, tell: name)
    monkeypatch.setattr(SH, "become", lambda *a, viewer, **k: (seen.append(viewer), become(*a, viewer=viewer, **k)))
    r = _client().get(f"/api/friends/{friend['row']['id']}/api/player/libraries")
    assert r.status_code == 200, r.data
    friend["sent"][-1][1]["X-Friend-Viewer"].encode("latin-1")      # all a header can hold
    assert seen == [name]


def test_a_player_without_headers_plays_by_the_friends_token(friend):
    fid = friend["row"]["id"]
    anon = web_server.app.test_client()
    path = f"/api/friends/{fid}/api/player/token-stream/movie/1"
    # no token: nothing is fetched, at home or on the remote port
    assert anon.get(path).status_code == 404
    assert anon.get(path, environ_overrides={CONNECT_ENVIRON_KEY: True}).status_code == 404
    assert not friend["sent"]
    anon.get(path + "?ct=abc", environ_overrides={CONNECT_ENVIRON_KEY: True})
    assert friend["sent"][-1][0] == "/api/player/token-stream/movie/1?ct=abc"
    # only the token routes open that way
    remote = {CONNECT_ENVIRON_KEY: True}
    assert anon.get(f"/api/friends/{fid}/api/player/libraries?ct=abc", environ_overrides=remote).status_code in (401, 403)


def test_finishing_their_movie_is_recorded_once(friend, monkeypatch):
    import api.friend_place as FP
    calls = []
    monkeypatch.setattr(FP, "_finished", lambda row, kind, iid, dur: calls.append((kind, iid)))
    fid = friend["row"]["id"]
    base = f"/api/friends/{fid}/api/player"
    c = _client()
    c.put(base + "/progress", json={"item_type": "movie", "item_id": "7", "position_seconds": 100,
                                    "duration_seconds": 6000})
    assert calls == []
    c.post(base + "/progress/finish", json={"item_type": "movie", "item_id": "7", "duration_seconds": 6000})
    c.post(base + "/progress/finish", json={"item_type": "movie", "item_id": "7", "duration_seconds": 6000})
    c.put(base + "/progress", json={"item_type": "movie", "item_id": "7", "position_seconds": 5990,
                                    "duration_seconds": 6000, "finished": True})
    assert calls == [("movie", "7")]


def test_your_checks_reach_their_catalog(friend):
    fid = friend["row"]["id"]
    c = _client()
    c.post(f"/api/friends/{fid}/api/player/progress/finish", json={"item_type": "movie", "item_id": "12345"})
    got = c.get(f"/api/friends/{fid}/api/player/video-catalog").get_json()
    assert "12345" in got["watched"]["movie"]
    # this server's own catalog doesn't carry it
    assert "12345" not in (c.get("/api/player/video-catalog").get_json().get("watched") or {}).get("movie", [])


def test_your_home_rail_has_their_titles_marked_and_linked(friend):
    fid = friend["row"]["id"]
    c = _client()
    c.put(f"/api/friends/{fid}/api/player/progress", json={
        "item_type": "movie", "item_id": "42", "position_seconds": 600, "duration_seconds": 6000,
        "meta": {"title": "Their movie", "artwork": "/api/video/poster/movie/42", "href": "/player/movies/42"}})
    rail = c.get("/api/player/continue?friends=1").get_json()["items"]
    theirs = [i for i in rail if i.get("friend")]
    assert len(theirs) == 1
    one = theirs[0]
    assert (one["kind"], one["item_id"], one["friend"]["name"]) == ("movie", "42", "Alex's place")
    assert one["meta"]["artwork"] == f"/api/friends/{fid}/api/video/poster/movie/42"
    assert one["meta"]["backdrop"] == f"/api/friends/{fid}/api/video/backdrop/movie/42"
    assert one["meta"]["href"] == f"/player?visit={fid}&to=%2Fplayer%2Fmovies%2F42"
    assert "at Alex's place" in one["meta"]["subtitle"]
    # this server's own music rail doesn't get them
    # a player that can't open them there isn't sent any
    assert not [i for i in c.get("/api/player/continue").get_json()["items"] if i.get("friend")]
    assert not [i for i in c.get("/api/player/continue?friends=1&item_type=track").get_json()["items"] if i.get("friend")]


def _part_way(c, fid, iid="42"):
    c.put(f"/api/friends/{fid}/api/player/progress", json={
        "item_type": "movie", "item_id": iid, "position_seconds": 600, "duration_seconds": 6000,
        "meta": {"title": "Their movie", "href": f"/player/movies/{iid}"}})


def _theirs_on_rail(c):
    return [i for i in c.get("/api/player/continue?friends=1").get_json()["items"] if i.get("friend")]


def test_an_offline_friend_keeps_its_cards_marked(friend, monkeypatch):
    from core.friends import links
    fid, c = friend["row"]["id"], _client()
    _part_way(c, fid)
    monkeypatch.setattr(links, "view", lambda row, now=None: {"online": False})
    card = _theirs_on_rail(c)[0]
    assert card["friend"]["online"] is False and card["meta"]["subtitle"].endswith("offline")


def test_unpairing_takes_their_cards_and_places_with_it(friend):
    from core.friends import links
    from database.player_database import get_player_database
    fid, c = friend["row"]["id"], _client()
    _part_way(c, fid)
    assert _theirs_on_rail(c)
    links.unlink(fid)
    assert _theirs_on_rail(c) == []
    from core.player import progress
    with get_player_database()._get_connection() as conn:
        left = conn.execute(f"SELECT COUNT(*) FROM {progress.TABLE} WHERE item_type GLOB ?", (f"f{fid}_*",)).fetchone()
    assert left[0] == 0


def test_a_title_gone_there_leaves_your_rail(friend, monkeypatch):
    fid, c = friend["row"]["id"], _client()
    _part_way(c, fid, "999999")
    _part_way(c, fid, "999998")
    # their server: no such title any more
    r = c.get(f"/api/friends/{fid}/api/player/playable/movie/999999")
    assert r.status_code in (403, 404)
    assert [i["item_id"] for i in _theirs_on_rail(c)] == ["999998"]


def test_a_share_emptied_hides_their_cards_until_it_is_back(friend):
    from core.friends import sharing
    db = web_server.get_database()
    me = F._identity().lookup_id
    fid, c = friend["row"]["id"], _client()
    _part_way(c, fid)
    sharing.save_share(db, me, {**sharing.NOTHING, "libraries": []})
    assert c.get(f"/api/friends/{fid}/api/player/libraries").status_code == 403
    assert _theirs_on_rail(c) == []
    sharing.save_share(db, me, {**sharing.NOTHING, "libraries": [1]})
    assert c.get(f"/api/friends/{fid}/api/player/libraries").status_code == 200
    assert len(_theirs_on_rail(c)) == 1
