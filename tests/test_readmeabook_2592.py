"""#2592: audiobook requests made in ReadMeABook are picked up and filled by
soulsync, under the right profile and its rules, and never twice. soulsync
only reads ReadMeABook: approving there would start its own download."""

from __future__ import annotations

import pytest

from core.readmeabook import client as rc
from core.readmeabook import sync as rs
from database.music_database import MusicDatabase


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def _req(rid, asin, status="pending", user=None, title="Dune"):
    out = {"id": rid, "status": status,
           "audiobook": {"audibleAsin": asin, "title": title, "author": "Frank Herbert",
                         "narrator": "Scott Brick, Euan Morton", "coverArtUrl": "http://x/c.jpg"}}
    if user:
        out["user"] = user
    return out


class _Http:
    """a ReadMeABook that pages, and remembers what it was asked"""

    def __init__(self, pages, status=200):
        self.pages, self.status, self.calls = pages, status, []

    def __call__(self, method, url, params=None, headers=None, timeout=None):
        self.calls.append((method, url, dict(params or {}), dict(headers or {})))
        if self.status != 200:
            return _Resp(self.status, {})
        i = int(params.get("cursor") or 0)
        nxt = str(i + 1) if i + 1 < len(self.pages) else None
        return _Resp(200, {"requests": self.pages[i], "nextCursor": nxt, "counts": {"active": 2}})


class _Books:
    def __init__(self, owned=()):
        self.owned, self.wished = set(owned), []

    def is_owned(self, asin):
        return asin in self.owned

    def add_to_wishlist(self, book, profile_id=1):
        self.wished.append((book["asin"], profile_id, book["title"]))
        return True


class _Cfg(dict):
    def get(self, key, default=None):
        return super().get(key, default)


def _cfg(**over):
    # these tests file unmatched askers as the picked profile (the opt-in);
    # the default holds them (#2602, tests/test_readmeabook_identity_2602.py)
    base = {"readmeabook.enabled": True, "readmeabook.url": "http://rmab:3030/api/",
            "readmeabook.api_token": "rmab_x", "readmeabook.profile_id": 2,
            "readmeabook.unmatched": "profile"}
    base.update({"readmeabook." + k: v for k, v in over.items()})
    return _Cfg(base)


@pytest.fixture()
def db(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    return mdb


def _poll(db, http, cfg=None, books=None, modes=None, filed=None):
    books = books or _Books()
    filed = filed if filed is not None else []
    out = rs.poll_once(
        db, cfg or _cfg(), remote=rc.ReadMeABook("http://rmab:3030/api/", "rmab_x", http=http),
        audiobook_db=books, book_lookup=lambda asin: {},
        mode_of=lambda pid: (modes or {}).get(pid, "download"),
        file_request=lambda pid, book: (filed.append((pid, book["asin"])) or 7, None))
    return out, books, filed


def test_it_reads_every_page_with_the_token_and_never_writes():
    http = _Http([[_req("1", "B1")], [_req("2", "B2")]])
    got = list(rc.ReadMeABook("http://rmab:3030/api", "rmab_x", http=http).requests())
    assert [r["id"] for r in got] == ["1", "2"]
    assert all(m == "GET" and u == "http://rmab:3030/api/requests" for m, u, _, _ in http.calls)
    assert http.calls[0][3]["Authorization"] == "Bearer rmab_x"
    assert http.calls[0][2]["type"] == "audiobook"


def test_a_refused_token_says_so():
    r = rc.ReadMeABook("http://rmab", "bad", http=_Http([[]], status=401)).test()
    assert not r["ok"] and "api token" in r["error"]


def test_a_request_lands_on_the_wishlist_once(db):
    http = _Http([[_req("1", "B1")]])
    out, books, _ = _poll(db, http)
    assert [t["outcome"] for t in out["taken"]] == ["wishlisted"]
    assert books.wished == [("B1", 2, "Dune")]
    out, books, _ = _poll(db, http, books=books)          # the next poll, or after a restart
    assert out["taken"] == [] and books.wished == [("B1", 2, "Dune")]
    assert rs.handled(db)[0]["outcome"] == "wishlisted"


def test_an_ask_first_profile_files_a_request_and_one_without_rights_gets_nothing(db):
    # readmeabook's own shape: user {id, plexUsername}
    http = _Http([[_req("1", "B1", user={"id": "u1", "plexUsername": "kid"}), _req("2", "B2")]])
    shared = db.create_profile("Shared", avatar_color="#fff", is_admin=False)
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    out, books, filed = _poll(db, http, cfg=_cfg(profile_id=shared), modes={kid: "ask", shared: "none"})
    outcomes = {t["request_id"]: (t["outcome"], t["profile_id"]) for t in out["taken"]}
    assert outcomes == {"1": ("requested", kid), "2": ("refused", shared)}
    assert filed == [(kid, "B1")] and books.wished == []


def test_only_requests_still_waiting_are_taken(db):
    http = _Http([[_req("1", "B1", status="downloading"), _req("2", "B2", status="available"),
                   _req("3", "B3", status="awaiting_approval")]])
    out, books, _ = _poll(db, http)
    assert [t["request_id"] for t in out["taken"]] == ["3"]


def test_a_book_already_owned_is_only_noted(db):
    out, books, _ = _poll(db, _Http([[_req("1", "B1")]]), books=_Books(owned={"B1"}))
    assert out["taken"] == [] and books.wished == []
    assert rs.handled(db)[0]["outcome"] == "owned"


def test_nothing_is_imported_until_a_profile_is_picked(db):
    out, books, _ = _poll(db, _Http([[_req("1", "B1")]]), cfg=_cfg(profile_id=0))
    assert "Pick the profile" in out["error"] and books.wished == []


def test_off_reads_nothing(db):
    http = _Http([[_req("1", "B1")]])
    out, _, _ = _poll(db, http, cfg=_cfg(enabled=False))
    assert http.calls == [] and out["taken"] == []


def test_the_asker_is_matched_by_plex_account_first(db):
    a = db.create_profile("Alice", avatar_color="#fff", is_admin=False)
    with db._get_connection() as conn:
        conn.execute("UPDATE profiles SET plex_account_id = 'plex-9' WHERE id = ?", (a,))
        conn.commit()
    assert rs.match_profile(db, {"plex_id": "plex-9", "username": "nobody"}, 2) == a
    assert rs.match_profile(db, {"plex_id": "", "username": "ALICE"}, 2) == a
    assert rs.match_profile(db, {"plex_id": "", "username": "stranger"}, 2) == 2


def test_the_book_shape_from_a_request():
    b = rc.request_book(_req("1", "B1"))
    assert b["asin"] == "B1" and b["author_names"] == ["Frank Herbert"]
    assert b["narrator_names"] == ["Scott Brick", "Euan Morton"]
    assert rc.base_url("http://rmab:3030/api/") == "http://rmab:3030"


# ── the routes: status, check now, the connection test ───────────────────────

@pytest.fixture()
def client(db, monkeypatch):
    import flask

    import core.profile_context as profile_context
    from api import readmeabook as api
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: True)
    api.configure(get_database=lambda: db, config_manager=_cfg(url="", api_token=""))
    app = flask.Flask(__name__)
    app.register_blueprint(api.create_blueprint())
    return app.test_client()


def test_status_lists_what_was_handled(client, db):
    _poll(db, _Http([[_req("1", "B1")]]))
    body = client.get("/api/readmeabook/status").get_json()
    assert body["success"] and body["handled"][0]["request_id"] == "1"


def test_only_an_admin_sees_or_checks_it(client, monkeypatch):
    import core.profile_context as profile_context
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: False)
    assert client.get("/api/readmeabook/status").status_code == 403
    assert client.post("/api/readmeabook/check").status_code == 403


def test_the_connection_test_asks_for_a_url_and_token_first(client):
    from api import readmeabook as api
    ok, message = api.test_readmeabook()
    assert not ok and "URL" in message
