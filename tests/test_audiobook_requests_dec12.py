"""audiobook request follow-ups, Dec 12.

#2633: requests filed before the asker was kept learn who asked from the
       next poll or test, so the user's counts and "move earlier requests"
       see them
#2637: a book asked for in ReadMeABook says so on the Requests page
#2641: an approved book (or one ReadMeABook files straight onto a wishlist)
       is searched right away while the audiobook wishlist automation is on
"""

from __future__ import annotations

import pytest

from core import audiobook_wishlist_worker as worker
from core.requests import book_search as aww
from core.readmeabook import client as rc
from core.readmeabook import sync as rs
from tests.test_readmeabook_identity_2602 import _Books, _cfg, _Http, _poll, _req, db  # noqa: F401


# ── #2633 ─────────────────────────────────────────────────────────────────────

def _blank_asker(db):
    with db._get_connection() as conn:
        conn.execute("UPDATE readmeabook_requests SET rmab_user_id = NULL, rmab_user_name = NULL")
        conn.commit()


def test_an_older_request_learns_its_asker_and_the_move_shows(db):
    reqs = [_req("1", "B1", uid="rmab-7", name="Display")]
    books = _Books()
    _poll(db, reqs, cfg=_cfg(unmatched="profile"), books=books)    # filed as profile 1
    _blank_asker(db)                                                 # as the first version left it
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    rs.set_mapping(db, _cfg(), "rmab-7", kid)
    before = rs.users(db, _cfg())[0]
    assert before["movable"] == 0 and before["unattributed"] == 1    # the card still offers the move
    rs.preview(db, _cfg(), remote=rc.ReadMeABook("http://rmab:3030", "rmab_x", http=_Http(reqs)),
               audiobook_db=books)
    after = rs.users(db, _cfg())[0]
    assert after["filed"] == 1 and after["movable"] == 1 and after["unattributed"] == 0


def test_the_poll_fills_a_blank_asker_and_never_changes_one(db):
    reqs = [_req("1", "B1", uid="rmab-7", name="Display")]
    books = _Books()
    _poll(db, reqs, cfg=_cfg(unmatched="profile"), books=books)
    _blank_asker(db)
    _poll(db, reqs, cfg=_cfg(unmatched="profile"), books=books)
    assert rs.handled(db)[0]["rmab_user_name"] == "Display"
    other = [_req("1", "B1", uid="rmab-9", name="Someone Else")]
    _poll(db, other, cfg=_cfg(unmatched="profile"), books=books)
    with db._get_connection() as conn:
        assert conn.execute("SELECT rmab_user_id FROM readmeabook_requests").fetchone()[0] == "rmab-7"


def test_a_request_already_under_the_mapped_profile_isnt_movable(db):
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    reqs = [_req("1", "B1", uid="rmab-7", name="Display")]
    _poll(db, reqs, cfg=_cfg(unmatched="profile"))
    rs.set_mapping(db, _cfg(), "rmab-7", kid)
    _poll(db, [_req("2", "B2", uid="rmab-7", name="Display")])
    u = rs.users(db, _cfg())[0]
    assert u["filed"] == 2 and u["movable"] == 1


# ── #2637 ─────────────────────────────────────────────────────────────────────

def test_a_readmeabook_ask_carries_its_source(db):
    from api.music_requests import _media_public, _rmab_asks
    from core.requests.media import file_book_request
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    rid, _ = file_book_request(kid, {"asin": "B1", "title": "The Witch"}, "exact", db=db, source="readmeabook")
    mine, _ = file_book_request(kid, {"asin": "B2", "title": "Mine"}, "exact", db=db)
    rows = {r["id"]: r for r in db.list_media_requests(profile_id=kid)}
    assert _media_public(rows[rid])["source_label"] == "ReadMeABook"
    assert _media_public(rows[mine])["source_label"] == "SoulSync"
    assert "payload" not in _media_public(rows[rid])
    assert _rmab_asks(db) == set()                                   # no table yet: nothing


def test_an_ask_filed_before_the_source_was_kept_is_still_named(db):
    from api.music_requests import _media_public, _rmab_asks
    from core.requests.media import file_book_request
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    _poll(db, [_req("1", "B1", name="kid")], modes={kid: "ask"},
          filed=None)                                                # the poll's own filing is a fake
    rid, _ = file_book_request(kid, {"asin": "B1", "title": "Dune"}, "exact", db=db)   # no source kept
    row = next(r for r in db.list_media_requests(profile_id=kid) if r["id"] == rid)
    assert _media_public(row, _rmab_asks(db))["source"] == "readmeabook"
    assert _media_public(row)["source"] == "soulsync"


def test_the_poller_files_asks_with_its_source(monkeypatch, db):
    seen = {}

    def fake(pid, book, mode, db=None, source=""):
        seen["source"] = source
        return 5, None
    import core.requests.media as media
    monkeypatch.setattr(media, "file_book_request", fake)
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    rs.poll_once(db, _cfg(), remote=rc.ReadMeABook("http://rmab:3030", "rmab_x", http=_Http([_req("1", "B1", name="kid")])),
                 audiobook_db=_Books(), book_lookup=lambda asin: {}, mode_of=lambda pid: "ask")
    assert seen["source"] == "readmeabook" and kid


# ── #2641 ─────────────────────────────────────────────────────────────────────

class _Wish:
    def __init__(self, status="wanted"):
        self.status = status

    def get_wishlist_entry(self, asin, profile_id=1):
        return {"asin": asin, "profile_id": profile_id, "status": self.status} if self.status else None


@pytest.fixture()
def searched(monkeypatch):
    calls = []
    monkeypatch.setattr(aww, "_drain_on", lambda: True)
    monkeypatch.setattr(worker, "process_one", lambda row, db=None, auto_grab=True: calls.append(
        (row["asin"], row["profile_id"])) or {"grabbed": True})
    return calls


def test_an_approved_book_is_searched_now(searched):
    assert aww.search_approved("B1", 3, db=_Wish(), wait=True) is True
    assert searched == [("B1", 3)]


def test_only_while_the_wishlist_automation_is_on(searched, monkeypatch):
    monkeypatch.setattr(aww, "_drain_on", lambda: False)
    assert aww.search_approved("B1", 3, db=_Wish(), wait=True) is False
    assert searched == []


def test_a_book_a_pass_already_has_isnt_searched_again(searched):
    aww.search_approved("B1", 3, db=_Wish("searching"), wait=True)
    aww.search_approved("B2", 3, db=_Wish(None), wait=True)
    assert searched == []


def test_one_search_per_book_at_a_time(searched):
    aww._soon.add(("B1", 3))
    try:
        assert aww.search_approved("B1", 3, db=_Wish(), wait=True) is False
    finally:
        aww._soon.discard(("B1", 3))
    assert aww.search_approved("B1", 3, db=_Wish(), wait=True) is True
    assert aww._soon == set()


def test_approving_a_book_starts_the_search(monkeypatch):
    import core.audiobook_database as abd
    from core.requests.media import AUDIOBOOK, start_approved

    class _Db:
        def add_to_wishlist(self, book, narrator_mode="exact", profile_id=1):
            return True
    monkeypatch.setattr(abd, "get_audiobook_db", lambda: _Db())
    started = []
    monkeypatch.setattr(aww, "search_approved", lambda asin, pid, **kw: started.append((asin, pid)) or True)
    assert start_approved({"kind": AUDIOBOOK, "profile_id": 4, "payload": {"book": {"asin": "B1"}}}) is None
    assert started == [("B1", 4)]


def test_readmeabook_filing_onto_a_wishlist_searches_it(db):
    started = []
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    books = _Books()
    rs.poll_once(db, _cfg(), remote=rc.ReadMeABook("http://rmab:3030", "rmab_x", http=_Http([_req("1", "B1", name="kid")])),
                 audiobook_db=books, book_lookup=lambda asin: {}, mode_of=lambda pid: "download",
                 search_soon=lambda asin, pid: started.append((asin, pid)))
    assert started == [("B1", kid)]
    rs.poll_once(db, _cfg(), remote=rc.ReadMeABook("http://rmab:3030", "rmab_x", http=_Http([_req("2", "B1", name="kid")])),
                 audiobook_db=books, book_lookup=lambda asin: {}, mode_of=lambda pid: "download",
                 search_soon=lambda asin, pid: started.append((asin, pid)))
    assert started == [("B1", kid)]                                  # already on it: no second search


# ── #2640 ─────────────────────────────────────────────────────────────────────

def test_the_admin_view_reads_every_profiles_books(tmp_path):
    from core.audiobook_database import AudiobookDatabase
    books = AudiobookDatabase(str(tmp_path / "audiobooks.db"))
    books.add_to_wishlist({"asin": "B1", "title": "The Witch"}, profile_id=1)
    books.add_to_wishlist({"asin": "B1", "title": "The Witch"}, profile_id=3)
    books.add_to_wishlist({"asin": "B2", "title": "Dune"}, profile_id=3)
    assert sorted((r["asin"], r["profile_id"]) for r in books.get_wishlist(None)) == \
        [("B1", 1), ("B1", 3), ("B2", 3)]
    assert [r["asin"] for r in books.get_wishlist(1)] == ["B1"]
    assert books.wishlist_counts(None)["total"] == 3 and books.wishlist_counts(3)["total"] == 2


# ── #2648: a cancel in ReadMeABook is followed here ──────────────────────────

def test_a_cancelled_wish_comes_off_while_still_only_wanted(db):
    books = _Books()
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    _poll(db, [_req("1", "B1", name="kid")], books=books)
    assert ("B1", kid) in books.rows
    out, books, _ = _poll(db, [_req("1", "B1", name="kid", status="cancelled")], books=books)
    assert ("B1", kid) not in books.rows
    assert out["cancelled"] == [{"request_id": "1", "result": "unwished"}]
    assert rs.handled(db)[0]["outcome"] == "cancelled"
    out, _, _ = _poll(db, [_req("1", "B1", name="kid", status="cancelled")], books=books)
    assert "cancelled" not in out                                    # once


def test_a_cancelled_book_already_downloading_carries_on(db):
    books = _Books()
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    _poll(db, [_req("1", "B1", name="kid")], books=books)
    books.rows[("B1", kid)]["status"] = "grabbed"
    out, books, _ = _poll(db, [_req("1", "B1", name="kid", status="cancelled")], books=books)
    assert ("B1", kid) in books.rows and out["cancelled"][0]["result"] == "left"


def test_a_book_the_profile_wanted_itself_stays_on_its_wishlist(db):
    books = _Books()
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    books.add_to_wishlist({"asin": "B1", "title": "Mine"}, profile_id=kid)   # theirs before the request
    _poll(db, [_req("1", "B1", name="kid")], books=books)
    _poll(db, [_req("1", "B1", name="kid", status="cancelled")], books=books)
    assert ("B1", kid) in books.rows


def test_a_cancelled_request_waiting_for_an_admin_is_withdrawn(db):
    from core.requests.media import file_book_request
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    reqs = [_req("1", "B1", name="kid")]

    def filing(pid, book, mode, db=None, source=""):
        return file_book_request(pid, book, mode, db=db, source=source)
    rs.poll_once(db, _cfg(), remote=rc.ReadMeABook("http://rmab:3030", "rmab_x", http=_Http(reqs)),
                 audiobook_db=_Books(), book_lookup=lambda asin: {}, mode_of=lambda pid: "ask",
                 file_request=lambda pid, book: filing(pid, book, "exact", db=db, source="readmeabook"))
    assert len(db.list_media_requests(profile_id=kid, status="pending")) == 1
    out = rs.poll_once(db, _cfg(), remote=rc.ReadMeABook("http://rmab:3030", "rmab_x",
                                                         http=_Http([_req("1", "B1", name="kid",
                                                                          status="cancelled")])),
                       audiobook_db=_Books(), book_lookup=lambda asin: {}, mode_of=lambda pid: "ask")
    assert out["cancelled"][0]["result"] == "withdrawn"
    assert db.list_media_requests(profile_id=kid, status="pending") == []


# ── #2636: someone else's interest in a book, for an admin ────────────────────

def test_the_household_map_names_who_has_it_and_skips_your_own(tmp_path, monkeypatch, db):
    import api.audiobooks as ab
    from core.audiobook_database import AudiobookDatabase
    from core.requests.media import file_book_request
    import core.requests.media as media
    books = AudiobookDatabase(str(tmp_path / "audiobooks.db"))
    kid = db.create_profile("Kid", avatar_color="#fff", is_admin=False)
    file_book_request(kid, {"asin": "B1", "title": "The Witch"}, "exact", db=db)
    books.add_to_wishlist({"asin": "B2", "title": "Dune"}, profile_id=kid)
    books.add_to_wishlist({"asin": "B3", "title": "Mine"}, profile_id=1)
    monkeypatch.setattr(media, "_music_db", lambda d=None: db)
    monkeypatch.setattr(ab, "_profile_names", lambda: {1: "Admin", kid: "Kid"})
    out = ab._household(books, 1)
    assert out == {"B1": {"state": "pending", "profile_id": kid, "name": "Kid"},
                   "B2": {"state": "wanted", "profile_id": kid, "name": "Kid"}}
