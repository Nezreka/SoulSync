"""#2517: approved requests stay wanted, and an admin can see whose they are.

the report: outstanding movie requests showed on Requests, but the admin's
Video > Wishlist had one movie, because every profile has its own wishlist
and an approved request lands on the asker's. now:
  * ?everyone=1 (admins, moderators, requests.see_all) lists every profile's
    wishlist, each title once, with whose wishlists it's on
  * every card says who asked and through what (Seerr or Requests)
  * a held request (approved to be picked by hand) says so on its row
  * an approved request that hasn't arrived and whose wish dropped off is
    put back on the wishlist, and its history says so once
"""

from __future__ import annotations

from tests.video.test_requests_sept24 import _file, client  # noqa: F401 - the shared app fixture


def _wishlist(c, *, profile=1, everyone=False, kind="movie"):
    q = "?kind=%s%s" % (kind, "&everyone=1" if everyone else "")
    return c.get("/api/video/wishlist" + q, headers={"X-Test-Profile": str(profile)}).get_json()


def test_the_admin_sees_every_profiles_approved_movie_once(client, monkeypatch):  # noqa: F811
    c, db, _notes, vreq = client
    monkeypatch.setattr(vreq, "_profiles_by_id", lambda: {2: {"name": "Maya"}, 3: {"name": "Sam"}})
    rid = _file(c, 2).get_json()["id"]
    _file(c, 3)                                           # asks too, while it's pending
    c.post(f"/api/video/requests/{rid}/approve")          # both approved together

    mine = _wishlist(c)
    assert mine["items"] == [] and mine["everyone"] is False

    allw = _wishlist(c, everyone=True)
    assert allw["everyone"] is True
    assert [it["tmdb_id"] for it in allw["items"]] == [438631]          # once, not per profile
    item = allw["items"][0]
    assert item["wanted_by"] == [2, 3] and item["wanted_by_names"] == ["Maya", "Sam"]
    assert {r["requester"] for r in item["requests"]} == {"Tester 2", "Tester 3"}
    assert all(r["source"] == "soulsync" for r in item["requests"])
    counts = c.get("/api/video/wishlist/counts?everyone=1").get_json()
    assert counts["movie"] == 1


def test_a_member_asking_for_everyone_gets_their_own(client):  # noqa: F811
    c, db, _notes, _v = client
    rid = _file(c, 2).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    db.add_movie_to_wishlist(603, "The Matrix", profile_id=3)
    theirs = _wishlist(c, profile=3, everyone=True)
    assert theirs["everyone"] is False
    assert [it["tmdb_id"] for it in theirs["items"]] == [603]


def test_a_held_request_says_so_on_its_wishlist_row(client):  # noqa: F811
    c, db, _notes, _v = client
    rid = _file(c, 2).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve", json={"acquisition": "manual"})
    item = _wishlist(c, everyone=True)["items"][0]
    assert item["awaiting_selection"] is True
    assert item["requests"][0]["held"] is True


def test_an_approved_request_that_lost_its_wish_gets_it_back_once(client):  # noqa: F811
    c, db, _notes, vreq = client
    rid = _file(c, 2).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    db.remove_from_wishlist("movie", tmdb_id=438631, profile_id=2)
    assert not _wishlist(c, profile=2)["items"]

    vreq.sweep_arrivals()
    assert [it["tmdb_id"] for it in _wishlist(c, profile=2)["items"]] == [438631]
    vreq.sweep_arrivals()                                 # already back: nothing more
    conn = db._get_connection()
    try:
        n = conn.execute("SELECT COUNT(*) FROM video_request_events WHERE request_id=? "
                         "AND event_type='requeued'", (rid,)).fetchone()[0]
    finally:
        conn.close()
    assert n == 1

    # dropped again: once means once, it isn't put back a second time
    db.remove_from_wishlist("movie", tmdb_id=438631, profile_id=2)
    vreq.sweep_arrivals()
    vreq.sweep_arrivals()
    assert not _wishlist(c, profile=2)["items"]


def _events(db, rid, kind):
    conn = db._get_connection()
    try:
        return conn.execute("SELECT COUNT(*) FROM video_request_events WHERE request_id=? "
                            "AND event_type=?", (rid, kind)).fetchone()[0]
    finally:
        conn.close()


def test_taking_an_approved_request_off_your_wishlist_stops_it(client):  # noqa: F811
    c, db, _notes, vreq = client
    rid = _file(c, 2).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    for _ in range(2):                                    # removed, swept, removed again
        r = c.post("/api/video/wishlist/remove", json={"scope": "movie", "tmdb_id": 438631},
                   headers={"X-Test-Profile": "2"})
        assert r.get_json()["success"]
        vreq.sweep_arrivals()
        vreq.sweep_arrivals()
        assert not _wishlist(c, profile=2)["items"]
    assert _events(db, rid, "wish_removed") == 1          # said once, not per removal
    assert _events(db, rid, "requeued") == 0
    # and Requests says it stopped, with no next search coming
    row = next(r for r in c.get("/api/video/requests").get_json()["requests"] if r["id"] == rid)
    assert row["state"] == "stopped" and row["stopped"] == "removed"
    assert "search" not in row


def test_a_held_request_that_lost_its_row_stays_held(client):  # noqa: F811
    c, db, _notes, vreq = client
    rid = _file(c, 2).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve", json={"acquisition": "manual"})
    db.remove_from_wishlist("movie", tmdb_id=438631, profile_id=2)   # not by the asker
    vreq.sweep_arrivals()
    row = _wishlist(c, profile=2)["items"][0]
    assert row["awaiting_selection"] is True                      # back, and still held
    assert db.get_video_request(rid)["acquisition"] == "manual"   # nothing grabs it unpicked
    assert db.movie_wishlist_to_download(due_only=False) == []


def test_withdrawing_an_approved_request_drops_its_wish_unless_still_wanted(client):  # noqa: F811
    c, db, _notes, _v = client
    rid = _file(c, 2).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    assert c.delete(f"/api/video/requests/{rid}", headers={"X-Test-Profile": "2"}).get_json()["success"]
    assert not _wishlist(c, profile=2)["items"]

    # another approved request of theirs still wants the show: the wish stays
    a, _ = db.add_video_request(profile_id=3, requester_name="Sam", kind="episode", tmdb_id=55,
                                title="Show S01E02", season_number=1, episode_number=2)
    b, _ = db.add_video_request(profile_id=3, requester_name="Sam", kind="show", tmdb_id=55, title="Show")
    db.claim_video_requests("episode", 55, resolved_by=1, season_number=1, episode_number=2)
    db.claim_video_requests("show", 55, resolved_by=1)
    db.add_episodes_to_wishlist(55, "Show", [{"season_number": 1, "episode_number": 2}], profile_id=3)
    assert c.delete(f"/api/video/requests/{a}", headers={"X-Test-Profile": "3"}).get_json()["success"]
    assert db.wishlist_has_episode(55, 1, 2, profile_id=3)


def test_a_member_sees_only_their_own_asks_on_the_cards(client):  # noqa: F811
    c, db, _notes, _v = client
    rid = _file(c, 2).get_json()["id"]
    _file(c, 3)
    c.post(f"/api/video/requests/{rid}/approve")
    mine = _wishlist(c, profile=2)["items"][0]
    assert [r["requester"] for r in mine["requests"]] == ["Tester 2"]


def test_a_request_that_arrived_or_gave_up_is_not_put_back(client):  # noqa: F811
    c, db, _notes, vreq = client
    # gave up: the wish is still there, failed
    a = _file(c, 2).get_json()["id"]
    c.post(f"/api/video/requests/{a}/approve")
    conn = db._get_connection()
    conn.execute("UPDATE video_wishlist SET status='failed' WHERE kind='movie' AND tmdb_id=438631")
    conn.commit()
    conn.close()
    vreq.sweep_arrivals()
    rows = [it for it in _wishlist(c, profile=2)["items"] if it["tmdb_id"] == 438631]
    assert len(rows) == 1 and rows[0]["status"] == "failed"

    # arrived: the movie has its file, no wish is put back
    b = _file(c, 3, tmdb_id=603, title="The Matrix").get_json()["id"]
    c.post(f"/api/video/requests/{b}/approve")
    db.remove_from_wishlist("movie", tmdb_id=603, profile_id=3)
    db.upsert_movie("plex", {"server_id": "m9", "title": "The Matrix", "year": 1999, "tmdb_id": 603,
                             "file": {"relative_path": "/matrix.mkv", "size_bytes": 5}})
    vreq.sweep_arrivals()
    assert not _wishlist(c, profile=3)["items"]


def test_an_episode_request_that_lost_its_wish_gets_it_back(client):  # noqa: F811
    c, db, _notes, vreq = client
    rid, _created = db.add_video_request(profile_id=2, requester_name="Maya", kind="episode", tmdb_id=55,
                                         title="Show S01E02", season_number=1, episode_number=2)
    db.claim_video_requests("episode", 55, resolved_by=1, season_number=1, episode_number=2)
    assert db.get_video_request(rid)["status"] == "approved"
    vreq.sweep_arrivals()
    assert db.wishlist_has_episode(55, 1, 2, profile_id=2)
