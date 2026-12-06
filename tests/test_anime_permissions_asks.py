"""anime asks and background adds held to the anime rows (PR 3, A-D7 / A-D14 /
A-D18).

a show ask, a show add and a background want are placed first: an anime
show (on the anime side, while the anime rows are live) is held to anime's
access, get mode, rating, limit and quality, everything else to tv's. past
show asks count toward anime or tv by their show, so nobody gets a fresh
anime allowance on the day the anime rows go live. the seerr compat api
holds a series ask the same way.
"""

from __future__ import annotations

import pytest

import core.permission_store as store
from core import permissions as P
from core.owner_gate import OwnerGate
from core.requests import asks
from core.seerr_compat import shapes
from tests.permissions_fixtures import member_ctx, member_perms
from tests.test_seerr_compat import BASE, KEY, NEW_SHOW, OWNED_SHOW, PROFILES, client, h  # noqa: F401
from tests.video.test_anime_permissions_reach import env  # noqa: F401

ANIME_NEW, ANIME_NEW_2, TV_NEW = 777001, 777002, 888001


@pytest.fixture
def live(monkeypatch):
    """the anime rows count, and no show is sent to TMDB for its type."""
    import core.video.anime_hint as hint
    monkeypatch.setattr(store, "anime_rows_live", lambda db=None: True)
    monkeypatch.setattr(hint, "ensure_show_type_hint", lambda *a, **k: None)


@pytest.fixture
def video(env, live, monkeypatch):  # noqa: F811
    import api.video.requests as vreq
    client, db, as_member, ids = env
    db.set_show_type_hint(ANIME_NEW_2, "anime", "user")
    monkeypatch.setattr(vreq, "_tmdb_lookup", lambda kind, tmdb_id: None)
    return client, db, as_member, ids


def _ask(client, kind, tmdb_id, **extra):
    body = {"kind": kind, "tmdb_id": tmdb_id, "title": "Show %d" % tmdb_id}
    body.update(extra)
    return client.post("/api/video/requests", json=body)


def _refused_for(resp):
    if resp.status_code not in (403, 429):
        return None
    body = resp.get_json() or {}
    return body.get("permission") or (body.get("quota") or {}).get("kind")


def test_an_anime_ask_is_held_to_the_anime_switches(video):
    client, _db, as_member, _ids = video
    as_member(**{"tv.get": "none", "anime.get": "ask"})
    assert _ask(client, "show", ANIME_NEW).get_json().get("asked") is True
    assert _ask(client, "episode", ANIME_NEW_2, season=1, episode=1).get_json().get("asked") is True
    assert _refused_for(_ask(client, "show", TV_NEW)) == "tv.get"
    # anime off: an anime show is refused by anime's switch, a tv one goes
    as_member(**{"anime.access": False, "tv.get": "ask"})
    assert _refused_for(_ask(client, "show", ANIME_NEW_2)) == "anime.access"
    assert _ask(client, "show", TV_NEW).get_json().get("asked") is True


def test_an_anime_ask_spends_the_anime_limit_not_the_tv_one(video):
    client, _db, as_member, _ids = video
    as_member(**{"tv.get": "ask", "anime.get": "ask",
                 "anime.request_limit": {"n": 1, "days": 7}, "tv.request_limit": {"n": 5, "days": 7}})
    assert _ask(client, "show", ANIME_NEW).get_json().get("asked") is True
    over = _ask(client, "show", ANIME_NEW_2)
    assert over.status_code == 429 and _refused_for(over) == "anime"
    assert "anime request" in over.get_json()["error"]
    assert _ask(client, "show", TV_NEW).get_json().get("asked") is True
    # the request dialog's quota line for the anime limit
    opts = client.get("/api/video/requests/options?kind=anime").get_json()
    assert opts["kind"] == "show" and opts["quota"]["kind"] == "anime" and opts["quota"]["remaining"] == 0
    assert opts["modes"]["anime"] == "ask"


def test_past_show_asks_count_toward_their_own_show(video):
    _client, db, _as_member, ids = video
    perms = member_perms()
    for tmdb in (ANIME_NEW, ids["Frieren"]["tmdb"], TV_NEW, ANIME_NEW_2):
        db.add_video_request(profile_id=50, requester_name="Maya", kind="show", tmdb_id=tmdb,
                             title="Show %d" % tmdb)
    gone = [r for r in db.list_video_requests(profile_id=50) if int(r["tmdb_id"]) == ANIME_NEW_2][0]
    assert db.delete_video_request(gone["id"], profile_id=50, include_resolved=True)
    # anime: two anime shows + the ask whose request is gone (can't be told,
    # so it counts toward both); tv: the tv show + that same ask
    assert asks.asks_used(50, 7, "anime", perms=perms, video_db=db) == 3
    assert asks.asks_used(50, 7, "tv", perms=perms, video_db=db) == 2


def test_a_show_add_is_held_to_its_own_get_switch(video):
    client, _db, as_member, _ids = video
    as_member(**{"tv.get": "none", "anime.get": "download"})
    eps = [{"season_number": 1, "episode_number": 1}]
    ok = client.post("/api/video/wishlist/add", json={"show": {"tmdb_id": ANIME_NEW, "title": "A"}, "episodes": eps})
    assert ok.status_code == 200 and ok.get_json()["success"] is True
    named = client.post("/api/video/wishlist/add", json={"anime": {"tmdb_id": ANIME_NEW_2, "title": "B"},
                                                         "episodes": eps})
    assert named.status_code == 200 and named.get_json()["success"] is True
    no = client.post("/api/video/wishlist/add", json={"show": {"tmdb_id": TV_NEW, "title": "T"}, "episodes": eps})
    assert _refused_for(no) == "tv.get"


def test_the_owner_gate_places_a_show_before_it_asks(live):
    used = []

    def resolver(profile, media, wanted, perms=None):
        used.append(media)
        return P.QualityDecision(None, False)
    gate = OwnerGate(50, context=member_ctx(profile_id=50, **{"tv.get": "none", "anime.get": "download"}),
                     load_profile=lambda pid: {"id": pid}, resolver=resolver,
                     place_of=lambda tid: "anime" if tid == ANIME_NEW else "show")
    assert gate.want("tv", tmdb_id=ANIME_NEW, title="A").add
    assert used == ["anime"]
    assert gate.want("tv", tmdb_id=TV_NEW, title="T").skip
    # asked once per pass per show
    assert gate.place(ANIME_NEW) == "anime" and gate.place(TV_NEW) == "tv"


def test_seerr_holds_an_anime_series_ask_to_the_anime_rows(client, h, live, monkeypatch):  # noqa: F811
    from core.seerr_compat.service import legacy_context
    table = {}
    h.svc._perms_for = lambda p: table.get(p.get("id")) or legacy_context(p)
    h.svc._anime_shows = lambda ids, ask_tmdb: {NEW_SHOW} & set(ids)

    def put(pid, **changes):
        monkeypatch.setitem(PROFILES, pid, {"id": pid, "name": "p%d" % pid, "is_admin": False,
                                            "allowed_sides": "both", "can_download": True})
        table[pid] = member_ctx(profile_id=pid, **changes)
        h.svc._ctx_cache.clear()
        return pid

    # anime only: the anime series is there and asked for, a tv one isn't
    pid = put(41, **{"movies.access": False, "tv.access": False, "anime.get": "ask"})
    found = client.get(BASE + "/search?query=show", headers=KEY(pid)).get_json()["results"]
    assert NEW_SHOW in {r["id"] for r in found if r["mediaType"] == "tv"}
    trending = client.get(BASE + "/discover/trending", headers=KEY(pid)).get_json()["results"]
    assert OWNED_SHOW not in {r["id"] for r in trending if r["mediaType"] == "tv"}
    perms = client.get(BASE + "/auth/me", headers=KEY(pid)).get_json()["permissions"]
    assert perms & shapes.PERM_REQUEST_TV
    r = client.post(BASE + "/request", json={"mediaType": "tv", "mediaId": NEW_SHOW, "seasons": [1]},
                    headers=KEY(pid))
    assert r.status_code == 201 and r.get_json()["status"] == shapes.REQUEST_PENDING
    # anime off: the anime series is refused by its own switch
    pid2 = put(42, **{"anime.access": False})
    r = client.post(BASE + "/request", json={"mediaType": "tv", "mediaId": NEW_SHOW, "seasons": [1]},
                    headers=KEY(pid2))
    assert r.status_code == 403 and "request anime" in r.get_json()["message"]
