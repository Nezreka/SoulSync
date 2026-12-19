"""Games get the Issues and Requests the music and video sides have.

Issues: anyone with Games reports a problem with a game and sees their own;
an admin or moderator sees everyone's, answers and resolves them.

Requests: games.get on Require approval files a request instead of adding
to the wishlist; approving it wishlists the game and searches for it; on
Requests off the Get is refused.
"""

from __future__ import annotations

import pytest
from flask import Flask, g

import api.games as games_api_pkg
from api.games import create_games_blueprint
from core.games.service import GamesLibrary


@pytest.fixture()
def lib(tmp_path, monkeypatch):
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    sid = lib.db.upsert_system("n64", "Nintendo 64")
    lib.db.replace_system_catalog(sid, [{"name": "Super Mario 64 (USA)", "region": "USA",
                                         "roms": [{"name": "sm64.z64", "size": 1}]}])
    monkeypatch.setattr(games_api_pkg, "get_games_library", lambda: lib)
    # setup is finished: the title routes sit behind it
    monkeypatch.setattr(games_api_pkg, "setup_gate", lambda library: None)
    return lib


def _client(who):
    app = Flask(__name__)
    app.secret_key = "t"

    @app.before_request
    def _as():
        pid, admin, perms = who()
        g.profile_id = pid
        g.is_admin = admin
        g.profile_name = f"p{pid}"
        if perms is not None:
            g.perms = perms

    app.register_blueprint(create_games_blueprint(), url_prefix="/api/games")
    return app.test_client()


@pytest.fixture()
def as_(lib):
    state = {"who": (2, False, None)}
    client = _client(lambda: state["who"])

    def switch(pid, admin=False, perms=None):
        state["who"] = (pid, admin, perms)
        return client

    return switch


def _game(lib):
    return lib.db.list_games()[0]["id"]


def test_a_member_reports_and_an_admin_answers(lib, as_):
    gid = _game(lib)
    member = as_(2)
    r = member.post("/api/games/issues", json={"entity_id": gid, "category": "controls",
                                              "title": "Controller does nothing", "description": "A is ignored"})
    assert r.status_code in (200, 201), r.get_json()
    issue_id = r.get_json()["id"]
    mine = member.get("/api/games/issues").get_json()
    assert [i["id"] for i in mine["issues"]] == [issue_id]
    assert "reporter_name" not in mine["issues"][0]
    assert mine["issues"][0]["snapshot_data"]["name"] == "Super Mario 64 (USA)"
    # another member doesn't see it
    assert as_(3).get("/api/games/issues").get_json()["issues"] == []
    # the admin sees it with who reported it, and resolves it with an answer
    admin = as_(1, admin=True)
    listed = admin.get("/api/games/issues").get_json()["issues"]
    assert listed[0]["reporter_name"] == "p2"
    r = admin.put(f"/api/games/issues/{issue_id}", json={"status": "resolved",
                                                         "admin_response": "fixed in the new game host"})
    assert r.status_code == 200, r.get_json()
    assert as_(2).get(f"/api/games/issues/{issue_id}").get_json()["issue"]["status"] == "resolved"
    counts = as_(1, admin=True).get("/api/games/issues/counts").get_json()["counts"]
    assert counts["resolved"] == 1


def test_a_bad_category_or_another_members_issue_is_refused(lib, as_):
    gid = _game(lib)
    assert as_(2).post("/api/games/issues", json={"entity_id": gid, "category": "nope",
                                                  "title": "x"}).status_code == 400
    r = as_(2).post("/api/games/issues", json={"entity_id": gid, "category": "other", "title": "x"})
    issue_id = r.get_json()["id"]
    assert as_(3).put(f"/api/games/issues/{issue_id}", json={"status": "resolved"}).status_code == 403
    assert as_(3).delete(f"/api/games/issues/{issue_id}").status_code == 403


def test_the_categories_are_the_games_own(as_):
    keys = [c["key"] for c in as_(2).get("/api/games/issues/categories").get_json()["categories"]]
    assert {"wont_start", "controls", "saves", "discs"} <= set(keys)


def _perms(mode):
    from core import permissions as P
    eff = {r.id: r.default for r in P.CATALOGUE_ROWS}
    eff["games.get"] = mode
    return eff


def test_require_approval_files_a_request_and_approving_wishlists_it(lib, as_, monkeypatch):
    filed = {}

    def fake_file(pid, game, db=None):
        filed.update(pid=pid, game=game)
        return 7, None

    import core.requests.media as media
    monkeypatch.setattr(media, "file_game_request", fake_file)
    called = []
    monkeypatch.setattr(lib, "wishlist_title", lambda **kw: called.append(kw) or {"mode": "wishlist"})
    r = as_(2, perms=_perms("ask")).post("/api/games/title/wishlist", json={
        "name": "GoldenEye 007", "system": "n64", "igdb_id": 1638})
    body = r.get_json()
    assert r.status_code == 200 and body["requested"] is True and body["request_id"] == 7
    assert filed["game"]["name"] == "GoldenEye 007" and filed["game"]["igdb_id"] == 1638
    assert called == []  # nothing went on the wishlist
    # approving it: on the wishlist, searched now
    err = media.start_approved({"kind": "game", "profile_id": 2,
                                "payload": {"game": {"name": "GoldenEye 007", "system": "n64", "igdb_id": 1638}}})
    assert err is None
    assert called and called[0]["name"] == "GoldenEye 007" and called[0]["search_now"] is True


def test_auto_approve_wishlists_and_requests_off_refuses(lib, as_, monkeypatch):
    called = []
    monkeypatch.setattr(lib, "wishlist_title", lambda **kw: called.append(kw) or {"mode": "wishlist"})
    ok = as_(2, perms=_perms("download")).post("/api/games/title/wishlist", json={"name": "Tetris", "system": "gb"})
    assert ok.status_code == 200 and ok.get_json()["mode"] == "wishlist" and called
    off = as_(2, perms=_perms("none")).post("/api/games/title/wishlist", json={"name": "Tetris", "system": "gb"})
    assert off.status_code == 403


def test_a_game_request_key_and_words():
    from core.requests.media import describe, game_key
    assert game_key("n64", "GoldenEye 007", 1638) == "n64:igdb:1638"
    assert game_key("N64", "  GoldenEye  007 ") == "n64:goldeneye 007"
    assert describe({"kind": "game", "title": "GoldenEye 007", "subtitle": "Nintendo 64"}) == \
        "GoldenEye 007 on Nintendo 64"


def test_the_games_sidebar_counts_requests_and_issues(lib, as_, monkeypatch):
    """the games side's Requests and Issues had no badge: music's rule now,
    an admin sees what's waiting, anyone else the news on their own"""
    import database.music_database as mdb_mod

    class _Requests:
        def list_media_requests(self, profile_id=None, status=None, kind=None, limit=200):
            rows = [
                {"profile_id": 2, "status": "pending", "kind": "game"},
                {"profile_id": 3, "status": "pending", "kind": "game"},
                {"profile_id": 2, "status": "approved", "kind": "game", "seen_at": None},
                {"profile_id": 2, "status": "declined", "kind": "game", "seen_at": "2026-12-14"},
            ]
            return [r for r in rows if (status is None or r["status"] == status)
                    and (profile_id is None or r["profile_id"] == profile_id) and r["kind"] == kind]

    monkeypatch.setattr(mdb_mod, "get_database", lambda: _Requests())
    admin = as_(1, admin=True).get("/api/games/nav-counts").get_json()
    assert admin["requests"] == 2
    assert "issues" in admin
    member = as_(2).get("/api/games/nav-counts").get_json()
    assert member["requests"] == 1  # the approved one they haven't looked at
