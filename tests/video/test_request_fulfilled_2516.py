"""#2516: a request whose title landed reads available, and only then.

the report: Romancing the Stone was approved, downloaded and imported, the
history said "Arrived in library", yet the request stayed "On the way" with
"Waiting for its first search" and Search now. a request is for the title:
once its file is there it's available. a wish the quality profile keeps open
to find something better is an upgrade, not the request still on its way.

and the other way round: a movie row left behind after its file was deleted
must not make a fresh approval read "arrived" before anything downloaded.
"""

from __future__ import annotations

from tests.video.test_requests_sept24 import _file, client  # noqa: F401 - the shared app fixture


def _row(c, rid):
    return next(r for r in c.get("/api/video/requests").get_json()["requests"] if r["id"] == rid)


def _land_movie(db, tmdb=438631):
    db.upsert_movie("plex", {"server_id": "m1", "title": "Dune", "year": 2021, "tmdb_id": tmdb,
                             "file": {"relative_path": "/dune.mkv", "size_bytes": 5}})


def test_a_landed_movie_reads_available_while_its_upgrade_wish_stays_open(client):  # noqa: F811
    c, db, _notes, _v = client
    rid = _file(c, 2).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    # the file landed below the profile's cutoff: the wish stays open to upgrade
    _land_movie(db)
    row = _row(c, rid)
    assert row["state"] == "available"
    assert row["available_at"]                      # and the arrival is stamped once
    assert row["progress"]["upgrading"] == 1 and row["progress"]["wanted"] == 0
    assert "search" not in row                      # no "waiting for its first search"


def test_a_landed_movie_with_no_wish_left_is_available_and_not_upgrading(client):  # noqa: F811
    c, db, _notes, _v = client
    rid = _file(c, 2).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    db.remove_from_wishlist("movie", tmdb_id=438631, profile_id=None)
    _land_movie(db)
    row = _row(c, rid)
    assert row["state"] == "available" and row["progress"]["upgrading"] == 0


def test_a_movie_row_without_its_file_is_not_an_arrival(client):  # noqa: F811
    c, db, _notes, vreq = client
    # a row the library kept after its file was deleted
    db.upsert_movie("plex", {"server_id": "m1", "title": "Dune", "year": 2021, "tmdb_id": 438631})
    rid = _file(c, 2).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    assert vreq.sweep_arrivals() == 0
    row = _row(c, rid)
    assert not row["available_at"] and row["state"] == "on_the_way"
    assert row["in_library"] is False


def test_an_upgrade_wish_on_an_owned_episode_is_not_a_missing_one(client):  # noqa: F811
    c, db, _notes, _v = client
    db.upsert_show_tree("plex", {"server_id": "s1", "title": "Show", "tmdb_id": 55, "seasons": [
        {"season_number": 1, "episodes": [
            {"episode_number": 1, "title": "a", "file": {"relative_path": "/a.mkv", "size_bytes": 5}}]}]})
    rid = _file(c, 2, kind="show", tmdb_id=55, title="Show").get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    # S01E01 has its file, the wish on it is the profile looking for better
    db.add_episodes_to_wishlist(55, "Show", [{"season_number": 1, "episode_number": 1}], profile_id=2)
    row = _row(c, rid)
    assert row["progress"]["owned"] == 1 and row["progress"]["wanted"] == 0
    assert row["progress"]["upgrading"] == 1
    assert row["state"] == "available"


def test_a_show_request_counts_only_the_seasons_it_asked_for(client):  # noqa: F811
    c, db, _notes, _v = client
    db.upsert_show_tree("plex", {"server_id": "s1", "title": "Show", "tmdb_id": 55, "seasons": [
        {"season_number": 1, "episodes": [
            {"episode_number": 1, "title": "a", "file": {"relative_path": "/a.mkv", "size_bytes": 5}}]},
        {"season_number": 2, "episodes": [{"episode_number": 1, "title": "b"}]}]})
    rid = _file(c, 2, kind="show", tmdb_id=55, title="Show", requested_seasons=[1]).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    # season 2 wished by someone else's follow, outside this request
    db.add_episodes_to_wishlist(55, "Show", [{"season_number": 2, "episode_number": 1}], profile_id=2)
    row = _row(c, rid)
    assert row["progress"]["owned"] == 1 and row["progress"]["wanted"] == 0
    assert row["state"] == "available"

    # asked for every season: season 2's wish is still on its way
    rid_all = _file(c, 3, kind="show", tmdb_id=55, title="Show").get_json()["id"]
    c.post(f"/api/video/requests/{rid_all}/approve")
    db.add_episodes_to_wishlist(55, "Show", [{"season_number": 2, "episode_number": 1}], profile_id=3)
    row_all = _row(c, rid_all)
    assert row_all["progress"]["wanted"] == 1 and row_all["state"] == "partial"


def test_a_show_row_without_files_is_not_an_arrival(client):  # noqa: F811
    c, db, _notes, vreq = client
    db.upsert_show_tree("plex", {"server_id": "s1", "title": "Show", "tmdb_id": 55, "seasons": [
        {"season_number": 1, "episodes": [{"episode_number": 1, "title": "a"}]}]})
    rid = _file(c, 2, kind="show", tmdb_id=55, title="Show").get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    assert vreq.sweep_arrivals() == 0
    assert _row(c, rid)["in_library"] is False


def test_a_show_arrives_with_a_file_in_a_season_it_asked_for(client):  # noqa: F811
    c, db, _notes, vreq = client
    db.upsert_show_tree("plex", {"server_id": "s1", "title": "Show", "tmdb_id": 55, "seasons": [
        {"season_number": 1, "episodes": [
            {"episode_number": 1, "title": "a", "file": {"relative_path": "/a.mkv", "size_bytes": 5}}]},
        {"season_number": 2, "episodes": [{"episode_number": 1, "title": "b"}]}]})
    rid = _file(c, 2, kind="show", tmdb_id=55, title="Show", requested_seasons=[2]).get_json()["id"]
    c.post(f"/api/video/requests/{rid}/approve")
    assert vreq.sweep_arrivals() == 0                    # season 1 is here, season 2 was asked
    assert _row(c, rid)["in_library"] is False
    rid_all = _file(c, 3, kind="show", tmdb_id=55, title="Show").get_json()["id"]
    c.post(f"/api/video/requests/{rid_all}/approve")
    assert _row(c, rid_all)["in_library"] is True        # every season asked: season 1 counts
