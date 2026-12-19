"""#2722 #2723: SoulSync next to the media server. Counts side by side (a total
the server can't give is said, never a zero), a census of the server's tracks,
the tracks on each side with no link, and linking the ones that are the same
file, confident only, idempotent."""

from __future__ import annotations

from contextlib import closing

import pytest

from core.library import server_reconcile as SR
from database.music_database import MusicDatabase
from tests import lib2_seed as seed


class _Navidrome:
    """a Navidrome client that answers search3 / getArtists / getAlbumList2"""

    def __init__(self, songs, *, broken=False):
        self.songs = songs
        self.broken = broken
        self.music_folder_id = None

    def ensure_connection(self):
        return True

    def _make_request(self, endpoint, params=None):
        if self.broken:
            return None
        if endpoint == "search3":
            off, n = params["songOffset"], params["songCount"]
            return {"searchResult3": {"song": self.songs[off:off + n]}}
        if endpoint == "getArtists":
            return {"artists": {"index": [{"artist": [{"id": "a1"}, {"id": "a2"}]}]}}
        if endpoint == "getAlbumList2":
            return {"albumList2": {"album": [{"songCount": 3}, {"songCount": 2}]}}
        return {}


@pytest.fixture()
def db(tmp_path):
    db = MusicDatabase(database_path=str(tmp_path / "music.db"))
    with closing(db._get_connection()) as conn:
        ids = {
            "teardrop": seed.track(conn, "Massive Attack", "Mezzanine", "Teardrop",
                                   path="/app/Transfer/Massive Attack/Mezzanine/01 Teardrop.flac"),
            "angel": seed.track(conn, "Massive Attack", "Mezzanine", "Angel",
                                path="/app/Transfer/Elsewhere/angel-rip.flac"),
            "intro": seed.track(conn, "Air", "Moon Safari", "La Femme d'Argent",
                                path="/app/Transfer/Air/Moon Safari/01.flac"),
            "remix": seed.track(conn, "Björk", "Post", "Hyperballad",
                                path="/app/Transfer/Bjork/Post/hyper.flac"),
            "nowhere": seed.track(conn, "Nobody", "Nothing", "Silence",
                                  path="/app/Transfer/Nobody/Nothing/silence.flac"),
        }
        conn.execute("UPDATE lib2_track_files SET size = 4242 WHERE track_id = ?", (ids["angel"],))
        conn.commit()
    db.ids = ids
    return db


SONGS = [
    # the same file, another mount
    {"id": "s1", "title": "Teardrop", "artist": "Massive Attack", "album": "Mezzanine",
     "path": "/music/Massive Attack/Mezzanine/01 Teardrop.flac", "size": 100},
    # the same file by name and size, another folder layout
    {"id": "s2", "title": "Angel (Remaster)", "artist": "Massive Attack", "album": "Mezzanine",
     "path": "/music/MA/angel-rip.flac", "size": 4242},
    # one track by the same artist, album and title
    {"id": "s3", "title": "La Femme d'Argent", "artist": "Air", "album": "Moon Safari",
     "path": "/music/Air/1998 - Moon Safari/track01.flac", "size": 7},
    # two tracks it could be
    {"id": "s4", "title": "Hyperballad", "artist": "Björk", "album": "Post",
     "path": "/music/Bjork/Post (1995)/h1.flac", "size": 8},
    {"id": "s5", "title": "Hyperballad", "artist": "Björk", "album": "Post",
     "path": "/music/Bjork/Post (Deluxe)/h2.flac", "size": 9},
    # only on the server
    {"id": "s6", "title": "Unfinished Sympathy", "artist": "Massive Attack", "album": "Blue Lines",
     "path": "/music/Massive Attack/Blue Lines/03.flac", "size": 10},
]


def test_counts_a_server_cant_give_are_said_not_zero(db):
    good = SR.server_counts("navidrome", _Navidrome(SONGS))
    assert (good["artists"], good["albums"], good["tracks"]) == (2, 2, 5)
    bad = SR.server_counts("navidrome", _Navidrome(SONGS, broken=True))
    assert "tracks" not in bad and set(bad["unavailable"]) >= {"artists", "albums", "tracks"}
    none = SR.server_counts("plex", None)
    assert none["error"] and "tracks" not in none


def test_a_comparison_is_kept_with_both_sides_and_when(db):
    snap = SR.compare(db, "navidrome", _Navidrome(SONGS))
    assert snap["soulsync"]["tracks_with_file"] == 5
    assert snap["soulsync"]["tracks_unlinked"] == 5
    assert snap["server_side"]["tracks"] == 5
    assert snap["soulsync"]["measured_at"] and snap["server_side"]["measured_at"]
    SR.snapshot_soulsync(db, "navidrome", "deep_before")
    kinds = [s["kind"] for s in SR.history(db, "navidrome")]
    assert kinds == ["deep_before", "manual"]


def test_the_census_proposes_what_each_track_is(db):
    SR.run_census(db, "navidrome", _Navidrome(SONGS))
    ids = db.ids
    out = SR.propose(db, "navidrome", ids.values())
    by = {p["track_id"]: p for p in out["proposals"]}
    assert by[ids["teardrop"]]["status"] == "confident"
    assert by[ids["teardrop"]]["candidates"][0]["server_id"] == "s1"
    assert by[ids["angel"]]["status"] == "confident"          # name + byte size
    assert by[ids["angel"]]["candidates"][0]["server_id"] == "s2"
    assert by[ids["intro"]]["status"] == "confident"          # artist + album + title
    assert by[ids["remix"]]["status"] == "ambiguous"
    assert {c["server_id"] for c in by[ids["remix"]]["candidates"]} == {"s4", "s5"}
    assert by[ids["nowhere"]]["status"] == "none"
    assert out["counts"] == {"confident": 3, "ambiguous": 1, "none": 1}
    only = SR.server_only(db, "navidrome")
    assert {i["server_id"] for i in only["items"]} == {f"s{n}" for n in range(1, 7)}


def test_linking_writes_confident_ones_only_and_twice_is_the_same(db):
    SR.run_census(db, "navidrome", _Navidrome(SONGS))
    ids = db.ids
    pairs = [{"track_id": ids["teardrop"], "server_id": "s1"},
             {"track_id": ids["remix"], "server_id": "s4"},       # ambiguous: left for review
             {"track_id": ids["angel"], "server_id": "s6"}]       # not what it is
    rep = SR.link(db, "navidrome", pairs)
    assert (rep["linked"], rep["skipped"], rep["failed"]) == (1, 2, 0)
    with closing(db._get_connection()) as conn:
        maps = conn.execute("SELECT entity_id, server_id FROM lib2_media_server_mappings "
                            "WHERE entity_type='track' AND server_source='navidrome'").fetchall()
    assert [tuple(m) for m in maps] == [(ids["teardrop"], "s1")]
    # linked now: not in either list, and linking it again changes nothing
    assert ids["teardrop"] not in {i["track_id"] for i in SR.unlinked(db, "navidrome")["items"]}
    assert "s1" not in {i["server_id"] for i in SR.server_only(db, "navidrome")["items"]}
    again = SR.link(db, "navidrome", pairs[:1])
    assert again["linked"] == 0 and again["skipped"] == 1
    with closing(db._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_media_server_mappings WHERE entity_type='track'").fetchone()[0] == 1


def test_unlinked_filters_by_folder_and_words(db):
    all_ = SR.unlinked(db, "navidrome")
    assert all_["total"] == 5
    assert SR.unlinked(db, "navidrome", folder="/app/Transfer/Air/")["total"] == 1
    assert SR.unlinked(db, "navidrome", query="Hyperballad")["items"][0]["artist"] == "Björk"


class _Engine:
    def __init__(self, name, client):
        self.active_server = name
        self._client = client

    def active_client(self):
        return self._client


@pytest.fixture()
def api(db, monkeypatch):
    from flask import Flask

    import api.library_reconcile as routes
    import core.profile_context as profile_context

    state = {"admin": True}
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: state["admin"])
    routes.configure(get_database=lambda: db,
                     media_server_engine_getter=lambda: _Engine("navidrome", _Navidrome(SONGS)))
    app = Flask(__name__)
    app.register_blueprint(routes.create_blueprint())
    return app.test_client(), state


ROUTES = [("get", "/api/library/reconcile"), ("post", "/api/library/reconcile/compare"),
          ("post", "/api/library/reconcile/census"), ("get", "/api/library/reconcile/census"),
          ("get", "/api/library/reconcile/unlinked"), ("get", "/api/library/reconcile/server-only"),
          ("post", "/api/library/reconcile/propose"), ("post", "/api/library/reconcile/link")]


@pytest.mark.parametrize("method,path", ROUTES)
def test_every_route_is_admin_only(api, method, path):
    client, state = api
    state["admin"] = False
    assert getattr(client, method)(path, json={}).status_code == 403


def test_compare_propose_and_link_over_http(api, db):
    client, _ = api
    got = client.post("/api/library/reconcile/compare").get_json()
    assert got["success"] and got["snapshot"]["server_side"]["tracks"] == 5
    over = client.get("/api/library/reconcile").get_json()
    assert over["latest"]["at"] == got["snapshot"]["at"] and over["notes"]
    # no census yet: proposing says what to do first
    assert client.post("/api/library/reconcile/propose", json={"track_ids": [1]}).status_code == 409
    SR.run_census(db, "navidrome", _Navidrome(SONGS))
    tid = db.ids["teardrop"]
    prop = client.post("/api/library/reconcile/propose", json={"track_ids": [tid]}).get_json()
    assert prop["proposals"][0]["status"] == "confident"
    rep = client.post("/api/library/reconcile/link",
                      json={"pairs": [{"track_id": tid, "server_id": "s1"}]}).get_json()
    assert rep["linked"] == 1
    assert client.get("/api/library/reconcile/unlinked").get_json()["total"] == 4
