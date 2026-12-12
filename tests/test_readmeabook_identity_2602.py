"""ReadMeABook follow-ups to #2592.

#2602: an asker who can't be matched is held, not filed as the admin's
       fallback profile with its permissions; a name only matches when one
       profile has it
#2604: an admin maps a ReadMeABook user (by ReadMeABook's own id) to a
       profile; held requests file once mapped; earlier misattributed ones
       can be moved, under the new profile's rules
#2605: searching requests are taken only when the admin says so, and only
       once they've sat a while
#2606: the connection test says what soulsync would take, by the poller's
       own rule, without filing anything
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest

from core.readmeabook import client as rc
from core.readmeabook import sync as rs
from database.music_database import MusicDatabase


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class _Http:
    def __init__(self, reqs):
        self.reqs, self.calls = reqs, 0

    def __call__(self, method, url, params=None, headers=None, timeout=None):
        assert method == "GET"
        self.calls += 1
        return _Resp(200, {"requests": self.reqs, "nextCursor": None, "counts": {"active": 1}})


def _req(rid, asin, uid="u1", name="kid", status="pending", updated=None, title="Dune"):
    out = {"id": rid, "status": status, "userId": uid, "user": {"id": uid, "plexUsername": name},
           "audiobook": {"audibleAsin": asin, "title": title, "author": "Frank Herbert"}}
    if updated:
        out["updatedAt"] = updated
    return out


class _Books:
    """an audiobook db with a real-ish wishlist: (asin, profile) rows"""

    def __init__(self, owned=()):
        self.owned, self.rows = set(owned), {}

    def is_owned(self, asin):
        return asin in self.owned

    def add_to_wishlist(self, book, profile_id=1):
        key = (book["asin"], profile_id)
        if key in self.rows:
            return False
        self.rows[key] = {"asin": book["asin"], "profile_id": profile_id, "title": book["title"],
                          "status": "wanted", "added_at": time.time()}
        return True

    def remove_from_wishlist(self, asin, profile_id=1):
        return self.rows.pop((asin, profile_id), None) is not None

    def _connect(self):
        rows = self.rows

        class _C:
            def execute(self, sql, args):
                if "profile_id = ?" in sql:
                    r = rows.get((args[0], args[1]))
                else:
                    r = next((v for k, v in rows.items() if k[0] == args[0]), None)
                return _Cur(r)
        return _C()


class _Row(dict):
    pass


class _Cur:
    def __init__(self, r):
        self.r = r

    def fetchone(self):
        return _Row(self.r) if self.r else None


class _Cfg(dict):
    def get(self, key, default=None):
        return super().get(key, default)


def _cfg(**over):
    base = {"readmeabook.enabled": True, "readmeabook.url": "http://rmab:3030",
            "readmeabook.api_token": "rmab_x", "readmeabook.profile_id": 1}
    base.update({"readmeabook." + k: v for k, v in over.items()})
    return _Cfg(base)


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "m.db"))


def _poll(db, reqs, cfg=None, books=None, modes=None, filed=None):
    books = books if books is not None else _Books()
    filed = filed if filed is not None else []
    out = rs.poll_once(db, cfg or _cfg(), remote=rc.ReadMeABook("http://rmab:3030", "rmab_x", http=_Http(reqs)),
                       audiobook_db=books, book_lookup=lambda asin: {},
                       mode_of=lambda pid: (modes or {}).get(pid, "download"),
                       file_request=lambda pid, book: (filed.append((pid, book["asin"])) or 7, None))
    return out, books, filed


# ── #2602 ─────────────────────────────────────────────────────────────────────

def test_an_unmatched_asker_is_held_not_filed_as_the_admin(db):
    out, books, _ = _poll(db, [_req("1", "B1", name="Plex Display Name")])
    assert out["taken"] == [] and out["held"] == 1
    assert books.rows == {}
    assert rs.handled(db)[0]["outcome"] == "held"


def test_the_admin_can_still_choose_to_file_unmatched_as_a_profile(db):
    out, books, _ = _poll(db, [_req("1", "B1", name="stranger")], cfg=_cfg(unmatched="profile"))
    assert [(t["profile_id"], t["matched_by"]) for t in out["taken"]] == [(1, "fallback")]


def test_a_name_matches_only_when_one_profile_has_it(db):
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    assert rs.resolve(db, {"id": "", "plex_id": "", "username": "KID"}) == (kid, "name")
    db.create_profile("kid ", avatar_color="#fff", is_admin=False)   # a second, same name
    assert rs.resolve(db, {"id": "", "plex_id": "", "username": "kid"}) == (None, "unmatched")


def test_a_disabled_profile_is_never_matched(db):
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    with db._get_connection() as conn:
        cols = {c[1] for c in conn.execute("PRAGMA table_info(profiles)").fetchall()}
        if "disabled" not in cols:
            pytest.skip("no disabled column")
        conn.execute("UPDATE profiles SET disabled = 1 WHERE id = ?", (kid,))
        conn.commit()
    assert rs.resolve(db, {"id": "", "plex_id": "", "username": "kid"}) == (None, "unmatched")


def test_a_matched_asker_files_under_their_own_permissions(db):
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    out, books, filed = _poll(db, [_req("1", "B1", name="kid")], modes={kid: "ask", 1: "download"})
    assert out["taken"][0]["outcome"] == "requested" and out["taken"][0]["profile_id"] == kid
    assert filed == [(kid, "B1")] and books.rows == {}


# ── #2604 ─────────────────────────────────────────────────────────────────────

def test_mapping_a_user_files_their_held_requests_under_their_profile(db):
    reqs = [_req("1", "B1", uid="rmab-7", name="Plex Display Name")]
    out, books, _ = _poll(db, reqs)
    assert out["held"] == 1
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    users = rs.users(db, _cfg())
    assert [(u["rmab_user_id"], u["name"], u["held"], u["profile_id"]) for u in users] == \
        [("rmab-7", "Plex Display Name", 1, None)]
    rs.set_mapping(db, _cfg(), "rmab-7", kid)
    out, books, _ = _poll(db, reqs, books=books)
    assert [(t["profile_id"], t["matched_by"]) for t in out["taken"]] == [(kid, "mapped")]
    assert ("B1", kid) in books.rows
    out, books, _ = _poll(db, reqs, books=books)             # and never twice
    assert out["taken"] == []


def test_the_mapping_follows_the_id_when_the_name_changes(db):
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    _poll(db, [_req("1", "B1", uid="rmab-7", name="Old Name")])
    rs.set_mapping(db, _cfg(), "rmab-7", kid)
    out, _, _ = _poll(db, [_req("2", "B2", uid="rmab-7", name="New Name")])
    assert out["taken"][0]["profile_id"] == kid


def test_the_guest_or_a_missing_profile_cant_be_mapped(db):
    _poll(db, [_req("1", "B1", uid="rmab-7")])
    from core.guest import ensure_guest
    guest = ensure_guest(db, login_required=False)
    with pytest.raises(rs.MappingError):
        rs.set_mapping(db, _cfg(), "rmab-7", guest)
    with pytest.raises(rs.MappingError):
        rs.set_mapping(db, _cfg(), "rmab-7", 999)
    with pytest.raises(rs.MappingError):
        rs.set_mapping(db, _cfg(), "never-seen", 1)


def test_reconcile_moves_a_misattributed_request_and_keeps_the_admins_own(db):
    books = _Books()
    # the admin already wanted B2 themselves; B1 only landed because of the request
    books.add_to_wishlist({"asin": "B2", "title": "Mine"}, profile_id=1)
    books.rows[("B2", 1)]["added_at"] = time.time() - 86400
    reqs = [_req("1", "B1", uid="rmab-7", name="Display"), _req("2", "B2", uid="rmab-7", name="Display")]
    _poll(db, reqs, cfg=_cfg(unmatched="profile"), books=books)       # the old fallback filing
    assert ("B1", 1) in books.rows
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    rs.set_mapping(db, _cfg(), "rmab-7", kid)
    kw = dict(audiobook_db=books, mode_of=lambda pid: "download", file_request=lambda pid, b: (None, None),
              remote=rc.ReadMeABook("http://rmab:3030", "rmab_x", http=_Http(reqs)))
    plan = rs.reconcile(db, _cfg(), "rmab-7", **kw)
    assert plan["error"] is None and len(plan["moves"]) == 2
    assert ("B1", 1) in books.rows                                     # a preview changes nothing
    done = rs.reconcile(db, _cfg(), "rmab-7", apply=True, **kw)
    assert done["error"] is None
    assert ("B1", 1) not in books.rows and ("B1", kid) in books.rows   # moved
    assert ("B2", 1) in books.rows and ("B2", kid) in books.rows       # the admin's own stays
    again = rs.reconcile(db, _cfg(), "rmab-7", apply=True, **kw)
    assert again["moves"] == []


def test_reconcile_uses_the_new_profiles_rules(db):
    books = _Books()
    reqs = [_req("1", "B1", uid="rmab-7")]
    _poll(db, reqs, cfg=_cfg(unmatched="profile"), books=books)
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    rs.set_mapping(db, _cfg(), "rmab-7", kid)
    filed = []
    out = rs.reconcile(db, _cfg(), "rmab-7", apply=True, audiobook_db=books,
                       mode_of=lambda pid: "ask", file_request=lambda pid, b: (filed.append(pid) or 3, None),
                       remote=rc.ReadMeABook("http://rmab:3030", "rmab_x", http=_Http(reqs)))
    assert out["moves"][0]["outcome"] == "requested" and filed == [kid]
    assert books.rows == {}                                            # not auto-approved anywhere


# ── #2605 ─────────────────────────────────────────────────────────────────────

def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat().replace("+00:00", "Z")


def test_searching_is_left_to_readmeabook_by_default(db):
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    out, _, _ = _poll(db, [_req("1", "B1", status="searching", updated=_ago(30))])
    assert out["taken"] == [] and kid


def test_stale_searching_is_taken_when_switched_on_and_recent_ones_arent(db):
    db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    reqs = [_req("1", "B1", status="searching", updated=_ago(30)),
            _req("2", "B2", status="searching", updated=_ago(1))]
    out, _, _ = _poll(db, reqs, cfg=_cfg(take_searching=True, searching_stale_days=7))
    assert [t["request_id"] for t in out["taken"]] == ["1"]


# ── #2606 ─────────────────────────────────────────────────────────────────────

def test_the_preview_counts_what_the_poller_would_take_and_files_nothing(db):
    db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    reqs = [_req("1", "B1"), _req("2", "B2", status="failed"), _req("3", "B3", status="searching"),
            _req("4", "B4", status="downloaded"), _req("5", "B5", uid="u2", name="nobody"),
            _req("6", "B6", status="awaiting_search")]
    books = _Books(owned={"B6"})
    p = rs.preview(db, _cfg(), remote=rc.ReadMeABook("http://rmab:3030", "rmab_x", http=_Http(reqs)),
                   audiobook_db=books)
    assert p["ok"] and p["total"] == 6
    assert p["eligible"] == 3 and p["owned"] == 1 and p["unmatched"] == 1
    assert p["excluded"] == {"searching": 1, "downloaded": 1}
    assert books.rows == {} and rs.handled(db) == []
    words = rs.describe_preview(p, rs.settings(_cfg()))
    assert "would take 3 requests" in words and "1 of them held" in words
    assert "1 still searching" in words


def test_the_connection_test_uses_the_preview(db, monkeypatch):
    from api import readmeabook as api
    api.configure(get_database=lambda: db, config_manager=_cfg())
    reqs = [_req("1", "B1", name="kid")]
    db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    monkeypatch.setattr(rc.ReadMeABook, "__init__",
                        lambda self, url, token, http=None: (setattr(self, "base", "http://rmab:3030"),
                                                             setattr(self, "_token", "t"),
                                                             setattr(self, "_http", _Http(reqs)))[0])
    monkeypatch.setattr(rs, "preview", lambda d, c, **k: rs.__dict__["_preview_real"](d, c, audiobook_db=_Books(), **k))
    ok, message = api.test_readmeabook()
    assert ok and "would take 1 request" in message


rs._preview_real = rs.preview
