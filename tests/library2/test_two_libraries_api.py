"""The library switcher and the per-library rights, through the real routes.

Kim keeps a library of her own; Sam reads the shared one. The admin switches
between them (E-11); Kim may wish in hers but not change files (E-13); nobody
but the admin sees another library's artist by id (E-06).
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

flask = pytest.importorskip("flask")

from core import library_scope  # noqa: E402
from core.library2 import library_roots  # noqa: E402
from database.music_database import MusicDatabase  # noqa: E402
from tests.support.catalogue_seed import seed_album, seed_artist, seed_track  # noqa: E402


@pytest.fixture
def world(tmp_path, monkeypatch):
    shared = tmp_path / "Transfer"
    kim_root = tmp_path / "kim"
    shared.mkdir()
    kim_root.mkdir()
    db = MusicDatabase(str(tmp_path / "music.db"))
    kim = db.create_profile("Kim")
    sam = db.create_profile("Sam")
    assert db.set_profile_library(kim, "own", str(kim_root))

    import core.imports.paths as paths
    import database.music_database as md
    monkeypatch.setattr(md, "get_database", lambda: db)
    monkeypatch.setattr(library_scope, "own_library_supported", lambda: True)
    cfg = SimpleNamespace(get=lambda key, default=None: str(shared)
                          if key == "soulseek.transfer_path" else default,
                          get_active_media_server=lambda: "plex")
    monkeypatch.setattr(paths, "_get_config_manager", lambda: cfg)
    library_scope.invalidate_library_scope_cache()
    library_roots.sync_library_roots(db)

    ids = {}
    with db._get_connection() as conn:
        for name, root, key in (("House Band", str(shared), "h"), ("Kims Band", str(kim_root), "k")):
            artist_id = seed_artist(conn, server_id=f"ar-{key}", name=name, server_source="soulsync")
            album_id = seed_album(conn, server_id=f"al-{key}", title=f"{name} LP",
                                  artist_id=artist_id, server_source="soulsync")
            seed_track(conn, server_id=f"t-{key}", title="Song", album_id=album_id,
                       artist_id=artist_id, server_source="soulsync",
                       file_path=os.path.join(root, name, "LP", "01.flac"))
            ids[key] = artist_id
        conn.commit()

    app = flask.Flask(__name__)
    app.secret_key = "test"
    from api.library_v2 import register_library_v2_routes
    register_library_v2_routes(
        app, get_database=lambda: db, config_get=lambda key, default=None: default,
        profile_id_getter=lambda: flask.session.get("profile_id", 1),
    )
    client = app.test_client()

    def as_profile(pid):
        with client.session_transaction() as sess:
            sess["profile_id"] = pid

    yield SimpleNamespace(client=client, db=db, kim=kim, sam=sam, ids=ids, as_profile=as_profile)
    library_scope.invalidate_library_scope_cache()


def _names(client):
    body = client.get("/api/library/v2/artists?limit=50").get_json()
    return {a["name"] for a in body["artists"]}


def test_the_admin_gets_the_switcher_with_every_library(world):
    world.as_profile(1)
    body = world.client.get("/api/library/v2/scopes").get_json()
    assert body["switchable"] is True
    assert [o["id"] for o in body["options"]] == ["shared", str(world.kim), "all"]
    kims = next(o for o in body["options"] if o["id"] == str(world.kim))
    assert kims["files"] == 1
    assert body["current"] == "shared" and body["target"] == "shared"


def test_the_counts_are_kept_for_every_thread(world, monkeypatch):
    # a handle belongs to one thread, the counts belong to the database
    from api import library_v2
    monkeypatch.setattr(library_v2, "_scope_file_counts", {})
    world.as_profile(1)
    world.client.get("/api/library/v2/scopes")
    assert list(library_v2._scope_file_counts) == [str(world.db.database_path)]


def test_a_profile_never_gets_a_switcher(world):
    world.as_profile(world.kim)
    body = world.client.get("/api/library/v2/scopes").get_json()
    assert body["switchable"] is False and body["options"] == []
    assert body["current"] == str(world.kim) and body["target"] == str(world.kim)


def test_switching_changes_what_the_admin_sees_and_where_downloads_land(world):
    world.as_profile(1)
    assert _names(world.client) == {"House Band"}
    assert world.client.post("/api/library/v2/scope", json={"scope": str(world.kim)}).status_code == 200
    assert _names(world.client) == {"Kims Band"}
    assert world.client.get("/api/library/v2/scopes").get_json()["target"] == str(world.kim)
    world.client.post("/api/library/v2/scope", json={"scope": "all"})
    assert _names(world.client) == {"House Band", "Kims Band"}


def test_a_pick_for_a_library_that_stopped_existing_is_void(world):
    world.as_profile(1)
    world.client.post("/api/library/v2/scope", json={"scope": str(world.kim)})
    world.db.set_profile_library(world.kim, "shared", None)
    library_scope.invalidate_library_scope_cache()
    library_roots.sync_library_roots(world.db)
    # nothing separates libraries any more: the page is the whole house again
    assert _names(world.client) == {"House Band", "Kims Band"}


def test_an_unknown_library_is_refused(world):
    world.as_profile(1)
    assert world.client.post("/api/library/v2/scope", json={"scope": "999"}).status_code == 400


def test_each_profile_sees_its_own_library(world):
    world.as_profile(world.kim)
    assert _names(world.client) == {"Kims Band"}
    world.as_profile(world.sam)
    assert _names(world.client) == {"House Band"}


def test_another_librarys_artist_is_not_found_for_a_profile(world):
    world.as_profile(world.kim)
    assert world.client.get(f"/api/library/v2/artists/{world.ids['h']}").status_code == 404
    assert world.client.get(f"/api/library/v2/artists/{world.ids['k']}").status_code == 200
    world.as_profile(1)
    assert world.client.get(f"/api/library/v2/artists/{world.ids['k']}").status_code == 200


def test_a_broken_visibility_check_hides_instead_of_showing(world, monkeypatch):
    """third #1062 review G03-7: an exception in the scope check answered
    "visible", so any bug there opened every own library to every profile"""
    def _boom(*_a, **_k):
        raise NameError("dropped import")

    monkeypatch.setattr("core.library2.sql_util.entity_visible", _boom)
    world.as_profile(world.sam)
    assert world.client.get(f"/api/library/v2/artists/{world.ids['k']}").status_code == 404


def test_the_rest_of_her_artists_discography_is_hers_to_browse(world):
    with world.db._get_connection() as conn:
        missing = seed_album(conn, server_id="al-k-missing", title="Unreleased",
                             artist_id=world.ids["k"], server_source="soulsync",
                             origin="discography")
        foreign = conn.execute("SELECT id FROM lib2_albums WHERE primary_artist_id=?",
                               (world.ids["h"],)).fetchone()[0]
        conn.commit()
    world.as_profile(world.kim)
    assert world.client.get(f"/api/library/v2/albums/{missing}").status_code == 200
    assert world.client.get(f"/api/library/v2/albums/{foreign}").status_code == 404


def test_kim_may_wish_in_her_library(world):
    world.as_profile(world.kim)
    assert world.client.get("/api/library/v2/enabled").get_json()["can_wish"] is True
    r = world.client.post(f"/api/library/v2/artists/{world.ids['k']}/monitor",
                          json={"monitored": True})
    assert r.status_code == 200, r.get_json()
    with world.db._get_connection() as conn:
        rule = conn.execute(
            "SELECT profile_id, monitored FROM lib2_monitor_rules WHERE entity_type='artist' "
            "AND entity_id=?", (world.ids["k"],)).fetchone()
        global_flag = conn.execute("SELECT monitored FROM lib2_artists WHERE id=?",
                                   (world.ids["k"],)).fetchone()[0]
    # her own rule, and the shared library's flag untouched
    assert tuple(rule) == (world.kim, 1)
    assert global_flag == 0


def test_nothing_of_another_librarys_row_is_readable_by_a_profile(world):
    with world.db._get_connection() as conn:
        kims_track = conn.execute(
            "SELECT t.id FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id"
            " WHERE al.primary_artist_id=?", (world.ids["k"],)).fetchone()[0]
    world.as_profile(world.sam)
    for url in (f"/api/library/v2/tracks/{kims_track}",
                f"/api/library/v2/tracks/{kims_track}/file-tags",
                f"/api/library/v2/tracks/{kims_track}/source-info"):
        assert world.client.get(url).status_code == 404, url


def test_kim_may_not_wish_for_another_librarys_row(world):
    world.as_profile(world.kim)
    r = world.client.post(f"/api/library/v2/artists/{world.ids['h']}/monitor",
                          json={"monitored": True})
    assert r.status_code == 404


def test_a_grab_for_a_row_is_hers_to_make_only_in_her_library(world):
    from core.library2.grab_context import profile_may_grab
    with world.db._get_connection() as conn:
        track = {key: conn.execute(
            "SELECT t.id FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id"
            " WHERE al.primary_artist_id=?", (world.ids[key],)).fetchone()[0]
            for key in ("h", "k")}
    with library_scope.library_scope(world.kim):
        assert profile_may_grab(world.db, world.kim, {"lib2_track_id": track["k"]})
        assert not profile_may_grab(world.db, world.kim, {"lib2_track_id": track["h"]})
    with library_scope.library_scope("shared"):
        assert not profile_may_grab(world.db, world.sam, {"lib2_track_id": track["h"]})


def test_kim_may_not_change_files(world):
    world.as_profile(world.kim)
    assert world.client.delete(f"/api/library/v2/artists/{world.ids['k']}").status_code == 403


def _rules(world, artist_id):
    with world.db._get_connection() as conn:
        return {int(r[0]): int(r[1]) for r in conn.execute(
            "SELECT profile_id, monitored FROM lib2_monitor_rules WHERE entity_type='artist' AND entity_id=?",
            (artist_id,))}


def _column(world, artist_id):
    with world.db._get_connection() as conn:
        return int(conn.execute("SELECT monitored FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()[0] or 0)


def test_a_household_member_watches_on_their_own_watchlist(world):
    """X1: in the shared library a member watched with the admin's state
    (every card showed what the admin watched) and could not watch at all.
    their watch is their own now, as in 3.6.1 and plex: the admin's state
    and the shared column are untouched"""
    world.as_profile(world.sam)
    assert world.client.get("/api/library/v2/enabled").get_json()["can_wish"] is True
    house = world.ids['h']
    r = world.client.post(f"/api/library/v2/artists/{house}/monitor", json={"monitored": True})
    assert r.status_code == 200, r.get_json()
    assert _rules(world, house).get(world.sam) == 1
    assert _rules(world, house).get(1) in (None, 0)
    assert _column(world, house) == 0

    def watched(pid):
        world.as_profile(pid)
        rows = world.client.get("/api/library/v2/artists?limit=50").get_json()["artists"]
        return {a["name"]: a["monitored"] for a in rows}

    assert watched(world.sam)["House Band"] is True
    assert watched(1)["House Band"] is False


def test_a_member_who_asks_first_wishes_but_never_starts_a_download(world):
    with world.db._get_connection() as conn:
        conn.execute("UPDATE profiles SET can_download=0 WHERE id=?", (world.sam,))
        conn.commit()
    world.as_profile(world.sam)
    body = world.client.get("/api/library/v2/enabled").get_json()
    assert body["can_wish"] is True and body["can_download"] is False
    house = world.ids['h']
    assert world.client.post(f"/api/library/v2/artists/{house}/monitor",
                             json={"monitored": True}).status_code == 200
    r = world.client.post(f"/api/library/v2/artists/{house}/search", json={})
    assert r.status_code == 403
    # #2173: Enhance Quality is a download too, from the page or the api
    r = world.client.post(f"/api/library/v2/artists/{house}/enhance", json={"track_ids": []})
    assert r.status_code == 403
    assert "asks before downloading" in (r.get_json() or {}).get("error", "")


def test_a_member_still_may_not_change_shared_files(world):
    world.as_profile(world.sam)
    assert world.client.delete(f"/api/library/v2/artists/{world.ids['h']}").status_code == 403


def test_the_admin_monitoring_in_kims_library_writes_kims_intent(world):
    world.as_profile(1)
    world.client.post("/api/library/v2/scope", json={"scope": str(world.kim)})
    r = world.client.post(f"/api/library/v2/artists/{world.ids['k']}/monitor",
                          json={"monitored": True})
    assert r.status_code == 200
    with world.db._get_connection() as conn:
        rules = conn.execute(
            "SELECT profile_id FROM lib2_monitor_rules WHERE entity_type='artist' "
            "AND entity_id=?", (world.ids["k"],)).fetchall()
    assert [r[0] for r in rules] == [world.kim]


def test_a_second_admin_may_edit_metadata(world):
    """upstream 86d5e4682: any profile with is_admin is an admin -- the
    override layer checked the literal id 1 and refused them."""
    ann = world.db.create_profile("Ann", is_admin=True)
    world.as_profile(ann)
    with world.db._get_connection() as conn:
        album = conn.execute("SELECT id FROM lib2_albums WHERE primary_artist_id=?",
                             (world.ids["h"],)).fetchone()[0]
    r = world.client.post(f"/api/library/v2/albums/{album}/edit", json={"album_type": "ep"})
    assert r.status_code == 200, r.get_json()


def test_monitor_missing_counts_the_files_of_her_library(world):
    """An album complete in the house but half-missing in Kim's library is
    "missing" for Kim."""
    import time
    with world.db._get_connection() as conn:
        album = conn.execute("SELECT id FROM lib2_albums WHERE primary_artist_id=?",
                             (world.ids["k"],)).fetchone()[0]
        extra = seed_track(conn, server_id="t-k2", title="Song 2", album_id=album,
                           artist_id=world.ids["k"], server_source="soulsync")
        # the house has track 2 of Kim's album; Kim does not
        conn.execute("INSERT INTO lib2_track_files(track_id, path, file_state) VALUES(?,?,'active')",
                     (extra, os.path.join(str(world.db.database_path).rsplit("/", 1)[0],
                                          "Transfer", "Kims Band", "LP", "02.flac")))
        conn.execute("UPDATE lib2_albums SET expected_track_count=2 WHERE id=?", (album,))
        conn.commit()
    world.as_profile(world.kim)
    r = world.client.post(f"/api/library/v2/artists/{world.ids['k']}/releases/monitor",
                          json={"scope": "missing", "monitored": True})
    assert r.status_code == 200, r.get_json()
    job_id = r.get_json()["job_id"]
    for _ in range(300):
        status = world.client.get("/api/library/v2/jobs/status",
                                  query_string={"job_id": job_id}).get_json()
        if not status["running"]:
            break
        time.sleep(0.01)
    assert status["error"] is None
    assert status["result"]["albums"] == 1


def test_the_public_artists_api_reads_the_profiles_library(world, monkeypatch):
    """A06: /api/v1/library/artists sets the profile's scope (c01058dc3); the
    catalogue reader has to honour it, counts included."""
    import api.library as v1_library
    monkeypatch.setattr(v1_library, "require_api_key", lambda view: view)
    monkeypatch.setattr(v1_library, "get_database", lambda: world.db)
    bp = flask.Blueprint("v1_library_test", __name__)
    v1_library.register_routes(bp)
    app = flask.Flask("v1")
    app.register_blueprint(bp, url_prefix="/api/v1")
    client = app.test_client()

    def artists(pid):
        body = client.get(f"/api/v1/library/artists?profile_id={pid}").get_json()
        return {a["name"]: a for a in body["data"]["artists"]}

    shared, kims = artists(1), artists(world.kim)
    assert set(shared) == {"House Band"}
    assert set(kims) == {"Kims Band"}
    assert set(artists(world.sam)) == {"House Band"}
    assert kims["Kims Band"]["track_count"] == 1


def _track_of(world, key):
    with world.db._get_connection() as conn:
        return conn.execute("SELECT t.id FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id"
                            " WHERE al.primary_artist_id=?", (world.ids[key],)).fetchone()[0]


def test_kim_may_tag_and_loudness_tag_files_that_are_all_hers(world):
    """3.6.1 let every profile write tags and ReplayGain. v2 made both
    admin-only; a library of her own is hers to keep tidy. a 403 is the
    guard, anything else is the route's own answer."""
    world.as_profile(world.kim)
    mine = _track_of(world, "k")
    assert world.client.post("/api/library/v2/tags/write",
                             json={"track_ids": [mine]}).status_code != 403
    assert world.client.post(f"/api/library/v2/tracks/{mine}/replaygain").status_code != 403


def test_kim_may_not_tag_the_shared_librarys_files(world):
    world.as_profile(world.kim)
    house = _track_of(world, "h")
    assert world.client.post("/api/library/v2/tags/write",
                             json={"track_ids": [house]}).status_code == 403
    # one file of hers and one of the house's: still not hers to write
    mine = _track_of(world, "k")
    assert world.client.post("/api/library/v2/tags/write",
                             json={"track_ids": [mine, house]}).status_code == 403


def test_a_shared_profile_may_not_tag(world):
    world.as_profile(world.sam)
    house = _track_of(world, "h")
    assert world.client.post("/api/library/v2/tags/write",
                             json={"track_ids": [house]}).status_code == 403


def test_kim_may_not_fill_catalogue_metadata(world):
    """filling tag gaps writes the catalogue row every library shares"""
    world.as_profile(world.kim)
    mine = _track_of(world, "k")
    assert world.client.post(f"/api/library/v2/tracks/{mine}/fill-tag-gaps").status_code == 403


def test_only_a_profile_the_grab_route_allows_is_offered_the_library_search_grab(world):
    """third #1062 review G16-1: a household member's wishlist Search opened
    the library search, and its grab answered 403. /enabled says who may grab
    (the same rule as the server), so the rest get the inspector"""
    world.as_profile(1)
    assert world.client.get("/api/library/v2/enabled").get_json()["can_grab"] is True
    world.as_profile(world.kim)   # a library of her own
    assert world.client.get("/api/library/v2/enabled").get_json()["can_grab"] is True
    world.as_profile(world.sam)   # the shared library
    assert world.client.get("/api/library/v2/enabled").get_json()["can_grab"] is False


def test_a_member_edits_their_own_artist_watchlist_settings(world):
    """third #1062 review G03-5: Artist Settings read and wrote the admin's
    watchlist row whoever acted. 3.6.1's watchlist config was the caller's
    own; the shared monitor_new_items column stays the admin's"""
    house = world.ids['h']
    with world.db._get_connection() as conn:
        name = conn.execute("SELECT name FROM lib2_artists WHERE id=?", (house,)).fetchone()[0]
        for pid in (1, world.sam):
            conn.execute("INSERT INTO watchlist_artists(artist_name, profile_id, lookback_days) "
                         "VALUES(?, ?, 30)", (name, pid))
        conn.commit()
    world.as_profile(world.sam)
    r = world.client.put(f"/api/library/v2/artists/{house}/settings",
                         json={"lookback_days": 90, "monitor_new_items": "none"})
    assert r.status_code == 200, r.get_json()
    with world.db._get_connection() as conn:
        rows = dict(conn.execute("SELECT profile_id, lookback_days FROM watchlist_artists "
                                 "WHERE artist_name=?", (name,)).fetchall())
        monitor_new = conn.execute("SELECT monitor_new_items FROM lib2_artists WHERE id=?",
                                   (house,)).fetchone()[0]
    assert rows == {1: 30, world.sam: 90}
    assert monitor_new != "none"


def test_a_deleted_profiles_session_may_not_start_a_download(world):
    """review 4 R4-D-6: get_profile None read as can_download 1, so a stale
    session of a deleted profile could run Automatic Search"""
    world.as_profile(world.sam)
    with world.db._get_connection() as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("DELETE FROM profiles WHERE id=?", (world.sam,))
        conn.commit()
    body = world.client.get("/api/library/v2/enabled").get_json()
    assert body["can_download"] is False


@pytest.mark.parametrize("who", ["admin", "kim", "sam"])
def test_a_members_refresh_never_files_the_admins_new_releases_as_their_wishes(world, monkeypatch, who):
    """review 4 R4-D-2: refresh decides auto-monitor from the shared artist
    row (the admin's watch) and filed what it added under the caller. sam reads
    the shared library: it's the admin's wish, and not nobody's, or the release
    is known from then on and the watch never gets it"""
    import threading
    seen, done = {}, threading.Event()

    def fake(db, artist_id, cm, *, wishlist_profile_id=1, auto_monitor=True):
        seen.update(profile=wishlist_profile_id, auto=auto_monitor)
        done.set()
        return ({"added": 0, "enriched": 0, "removed": 0, "total": 0, "auto_monitor_album_ids": []}, 0)

    monkeypatch.setattr("core.library2.discography.refresh_artist_discography", fake)
    monkeypatch.setattr("core.library2.mb_reconcile.reconcile_artist_release_groups",
                        lambda *a, **k: {"assigned": 0, "merged": 0, "review": 0})
    world.as_profile({"admin": 1, "kim": world.kim, "sam": world.sam}[who])
    artist = world.ids["k" if who == "kim" else "h"]
    assert world.client.post(f"/api/library/v2/artists/{artist}/discography/refresh").status_code == 200
    assert done.wait(5)
    assert seen == {"profile": world.kim if who == "kim" else 1, "auto": True}


def _seed_unknown_files(world, tmp_root):
    paths = {}
    with world.db._get_connection() as conn:
        for root, key in ((tmp_root / "Transfer", "h"), (tmp_root / "kim", "k")):
            artist = seed_artist(conn, server_id=f"ar-u{key}", name="Unknown Artist", server_source="soulsync")
            album = seed_album(conn, server_id=f"al-u{key}", title=f"Unknown {key}",
                               artist_id=artist, server_source="soulsync")
            paths[key] = os.path.join(str(root), "Unknown", f"loose-{key}.mp3")
            seed_track(conn, server_id=f"t-u{key}", title=f"Loose {key}", album_id=album,
                       artist_id=artist, server_source="soulsync", file_path=paths[key])
        conn.commit()
    return paths


def test_unmatched_files_are_listed_for_their_own_library_only(world, tmp_path):
    """review 5 R5-B-4: kim read the shared library's unmatched files, full
    paths included. the background matcher still walks every library"""
    paths = _seed_unknown_files(world, tmp_path)

    def listed(pid):
        world.as_profile(pid)
        r = world.client.get("/api/library/v2/unmatched")
        assert r.status_code == 200, r.get_json()
        return {t["file_path"] for t in r.get_json()["tracks"]}

    assert listed(world.kim) == {paths["k"]}
    assert listed(world.sam) == {paths["h"]}
    assert listed(1) == {paths["h"]}
    # the banner counts what the list shows
    with library_scope.library_scope(world.kim):
        assert world.db.get_unmatched_import_summary()["count"] == 1
    with library_scope.library_scope(None):
        assert world.db.get_unmatched_import_summary()["count"] == 2

    from core.library2.unmatched_matcher import UnmatchedMatcher
    seen = []
    matcher = UnmatchedMatcher(world.db._get_connection, workers=1,
                               identify=lambda conn, file_id, refresh: seen.append(file_id),
                               acoustid_ready=lambda: True)
    matcher.sweep()
    with world.db._get_connection() as conn:
        ids = {r[0] for r in conn.execute("SELECT id FROM lib2_track_files WHERE path IN (?, ?)",
                                          (paths["h"], paths["k"]))}
    assert set(seen) == ids


def _bookmark(world, title):
    r = world.client.post("/api/library/v2/discovery/track",
                          json={"artist_name": "House Band", "track_title": title,
                                "album_title": title, "monitored": True})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["track_id"]


def _track_status(world, title):
    r = world.client.get("/api/library/v2/discovery/track-status",
                         query_string={"artist_name": "House Band", "title": title})
    return r.get_json()["statuses"].get(title)


def test_top_track_bookmarks_read_back_as_the_callers(world, monkeypatch):
    """review 5 R5-B-3 / R5-X1-1: track-status answered from the shared
    column, so sam's bookmark read back unticked and the admin's showed as hers"""
    monkeypatch.setattr("core.library2.native_enrich.schedule_native_entity_enrich",
                        lambda *a, **k: None)
    world.as_profile(world.sam)
    _bookmark(world, "Hit Single")
    assert _track_status(world, "Hit Single")["monitored"] is True
    world.as_profile(1)
    assert _track_status(world, "Hit Single")["monitored"] is False
    _bookmark(world, "Admin Pick")
    assert _track_status(world, "Admin Pick")["monitored"] is True
    world.as_profile(world.sam)
    assert _track_status(world, "Admin Pick")["monitored"] is False


def test_a_members_wanted_rows_carry_their_own_monitored(world, monkeypatch):
    """review 5 R5-X1-1: the member's wanted rows carried the shared column"""
    monkeypatch.setattr("core.library2.native_enrich.schedule_native_entity_enrich",
                        lambda *a, **k: None)
    world.as_profile(world.sam)
    _bookmark(world, "Hit Single")
    rows = world.client.get("/api/library/v2/wanted",
                            query_string={"kind": "missing"}).get_json()["tracks"]
    assert next(r for r in rows if r["title"] == "Hit Single")["monitored"] is True


def test_duplicate_pair_toggles_show_the_callers_intent(world):
    """review 5 R5-X1-1: the duplicates table showed the admin's flags to a
    member, so a click flipped the member's rule the wrong way"""
    house = world.ids["h"]
    with world.db._get_connection() as conn:
        album_track = conn.execute(
            "SELECT t.id FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id "
            "WHERE al.primary_artist_id=?", (house,)).fetchone()[0]
        single = seed_album(conn, server_id="al-single", title="Song", artist_id=house,
                            server_source="soulsync")
        conn.execute("UPDATE lib2_albums SET album_type='single' WHERE id=?", (single,))
        single_track = conn.execute(
            "INSERT INTO lib2_tracks(album_id, title, track_number, monitored, canonical_track_id) "
            "VALUES(?, 'Song', 1, 1, ?)", (single, album_track)).lastrowid
        conn.execute("UPDATE lib2_tracks SET monitored=1 WHERE id=?", (album_track,))
        conn.execute("INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id, monitored, provenance) "
                     "VALUES('track', ?, ?, 0, 'user')", (album_track, world.sam))
        conn.commit()

    def pair(pid):
        world.as_profile(pid)
        body = world.client.get(f"/api/library/v2/artists/{house}/duplicates").get_json()
        return next(p for p in body["pairs"] if p["single"]["track_id"] == single_track)

    sams = pair(world.sam)
    assert sams["album"]["monitored"] is False and sams["single"]["monitored"] is False
    admins = pair(1)
    assert admins["album"]["monitored"] is True and admins["single"]["monitored"] is True


def _join_lib2_threads():
    import threading
    import time
    deadline = time.monotonic() + 20
    for t in list(threading.enumerate()):
        if t is not threading.current_thread() and t.name.startswith("lib2-"):
            t.join(max(0.0, deadline - time.monotonic()))


def test_a_members_bulk_release_monitor_leaves_the_shared_columns(world):
    """review 5 R5-B-2: the worker thread read the intent with no request,
    took sam for the admin and cleared the admin's monitored columns"""
    house = world.ids["h"]
    with world.db._get_connection() as conn:
        album = conn.execute("SELECT id FROM lib2_albums WHERE primary_artist_id=?", (house,)).fetchone()[0]
        conn.execute("UPDATE lib2_albums SET monitored=1 WHERE id=?", (album,))
        conn.execute("UPDATE lib2_tracks SET monitored=1 WHERE album_id=?", (album,))
        conn.commit()
    world.as_profile(world.sam)
    r = world.client.post(f"/api/library/v2/artists/{house}/releases/monitor",
                          json={"scope": "all", "monitored": False})
    assert r.status_code == 200, r.get_json()
    _join_lib2_threads()
    with world.db._get_connection() as conn:
        rule = conn.execute("SELECT monitored FROM lib2_monitor_rules WHERE entity_type='album' "
                            "AND entity_id=? AND profile_id=?", (album, world.sam)).fetchone()
        album_col = conn.execute("SELECT monitored FROM lib2_albums WHERE id=?", (album,)).fetchone()[0]
        track_cols = [r[0] for r in conn.execute(
            "SELECT monitored FROM lib2_tracks WHERE album_id=?", (album,))]
    assert rule is not None and rule[0] == 0
    assert album_col == 1
    assert track_cols == [1]


def _album_tracks_wanted(world, album_id, pid):
    with world.db._get_connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM lib2_wanted_tracks w JOIN lib2_tracks t ON t.id=w.track_id "
            "WHERE t.album_id=? AND w.profile_id=? AND w.wanted=1", (album_id, pid)).fetchone()[0]


def test_a_members_wish_for_a_release_with_no_tracks_reaches_their_wishlist(world, monkeypatch):
    """review 5 R5-B-1: the tracklist landed after the wish and only the
    shared library and own libraries were recomputed, so sam's wish never
    became wanted rows or wishlist entries"""
    from core.library2 import completeness

    def fake_load(database, config_manager, conn, album_id, **_kw):
        tracks = [{"title": "One", "track_number": 1, "disc_number": 1},
                  {"title": "Two", "track_number": 2, "disc_number": 1}]
        completeness._persist_tracklist_tracks(conn, album_id, tracks, complete=True)
        conn.execute("UPDATE lib2_albums SET tracklist_status='ready' WHERE id=?", (album_id,))
        conn.commit()
        return tracks

    monkeypatch.setattr(completeness, "load_album_catalogue", fake_load)
    with world.db._get_connection() as conn:
        album = seed_album(conn, server_id="al-disco", title="Unreleased", artist_id=world.ids["h"],
                           server_source="soulsync", origin="discography")
        # the admin never asked for it
        conn.execute("UPDATE lib2_albums SET monitored=0 WHERE id=?", (album,))
        conn.commit()
    world.as_profile(world.sam)
    r = world.client.post(f"/api/library/v2/albums/{album}/monitor", json={"monitored": True})
    assert r.status_code == 200, r.get_json()
    _join_lib2_threads()
    with world.db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_tracks WHERE album_id=?", (album,)).fetchone()[0] == 2
        # the shared column stays the admin's
        assert not conn.execute("SELECT monitored FROM lib2_albums WHERE id=?", (album,)).fetchone()[0]
    assert _album_tracks_wanted(world, album, world.sam) == 2
    assert world.db.get_wishlist_count(profile_id=world.sam) == 2
    # the admin wished for nothing
    assert _album_tracks_wanted(world, album, 1) == 0
    assert world.db.get_wishlist_count(profile_id=1) == 0


def _provider_with_two_songs(monkeypatch, on_enrich=None):
    """the real loader on a stand-in provider: the tracklist lands first, then
    the all-services enrichment (``on_enrich(conn, album_id)``) runs"""
    from core.library2 import completeness, native_enrich, track_reconcile_trigger

    def resolve(_config, conn, album_id, **_kw):
        tracks = [{"title": "One", "track_number": 1, "disc_number": 1, "ids": {"deezer": "901"}},
                  {"title": "Two", "track_number": 2, "disc_number": 1, "ids": {"deezer": "902"}}]
        completeness._persist_tracklist_tracks(conn, album_id, tracks, complete=True)
        conn.commit()
        return tracks

    monkeypatch.setattr(completeness, "resolve_tracklist", resolve)
    monkeypatch.setattr(native_enrich, "enrich_native_entity_all_services",
                        lambda conn, _entity, album_id, **_kw: on_enrich and on_enrich(conn, album_id))
    monkeypatch.setattr(track_reconcile_trigger, "schedule_album_track_reconcile", lambda *a, **k: None)


def _release_without_tracks(world, artist_id, *, provenance=None, profile_id=1):
    from core.library2.monitor_rules import record_rule
    with world.db._get_connection() as conn:
        album = seed_album(conn, server_id="al-nosongs", title="Nothing Fetched", artist_id=artist_id,
                           server_source="soulsync", origin="discography")
        conn.execute("UPDATE lib2_albums SET monitored=0 WHERE id=?", (album,))
        if provenance:
            conn.execute("UPDATE lib2_albums SET monitored=1 WHERE id=?", (album,))
            record_rule(conn, "album", album, True, provenance, profile_id=profile_id)
        conn.commit()
    return album


def test_a_hearted_release_with_no_tracks_is_on_the_admins_wishlist_when_they_land(world, monkeypatch):
    """the admin hearted five albums off the artist page and the wishlist stayed
    empty: the songs landed a second later, were wanted, and waited for the
    hourly reconcile. they are there before the slow enrichment even starts"""
    before_enrichment = []
    _provider_with_two_songs(monkeypatch, on_enrich=lambda conn, _album: before_enrichment.append(
        world.db.get_wishlist_count(profile_id=1)))
    album = _release_without_tracks(world, world.ids["h"])
    world.as_profile(1)
    r = world.client.post(f"/api/library/v2/albums/{album}/monitor", json={"monitored": True})
    assert r.status_code == 200, r.get_json()
    _join_lib2_threads()
    assert _album_tracks_wanted(world, album, 1) == 2
    assert before_enrichment == [2]
    assert world.db.get_wishlist_count(profile_id=1) == 2
    # nobody else asked
    assert world.db.get_wishlist_count(profile_id=world.sam) == 0

    # and the heart takes them back off
    world.client.post(f"/api/library/v2/albums/{album}/monitor", json={"monitored": False})
    assert world.db.get_wishlist_count(profile_id=1) == 0


def test_taking_the_heart_back_works_after_the_enrichment_found_more_ids(world, monkeypatch):
    """the wishlist row is written with the ids known when the songs landed. the
    enrichment a moment later can find better ones; the row still comes off"""
    def keys():
        with world.db._get_connection() as conn:
            return {r[0] for r in conn.execute("SELECT spotify_track_id FROM wishlist_tracks")}

    queued_as = []

    def enrich(conn, album_id):
        queued_as.append(keys())
        conn.execute("UPDATE lib2_albums SET spotify_id='sp-album', musicbrainz_id='mb-album' WHERE id=?",
                     (album_id,))
        conn.execute("UPDATE lib2_tracks SET spotify_id='sp-' || id WHERE album_id=?", (album_id,))
        conn.commit()

    _provider_with_two_songs(monkeypatch, on_enrich=enrich)
    album = _release_without_tracks(world, world.ids["h"])
    world.as_profile(1)
    world.client.post(f"/api/library/v2/albums/{album}/monitor", json={"monitored": True})
    _join_lib2_threads()
    # queued before the ids came, and still under those
    assert len(queued_as[0]) == 2 and keys() == queued_as[0]
    assert not any("sp-" in key for key in queued_as[0])
    world.client.post(f"/api/library/v2/albums/{album}/monitor", json={"monitored": False})
    assert keys() == set()


def test_a_library_of_its_own_gets_a_hearted_releases_songs_when_they_land(world, monkeypatch):
    _provider_with_two_songs(monkeypatch)
    album = _release_without_tracks(world, world.ids["k"])
    world.as_profile(world.kim)
    r = world.client.post(f"/api/library/v2/albums/{album}/monitor", json={"monitored": True})
    assert r.status_code == 200, r.get_json()
    _join_lib2_threads()
    assert world.db.get_wishlist_count(profile_id=world.kim) == 2
    assert world.db.get_wishlist_count(profile_id=1) == 0


def test_an_imported_flag_never_queues_a_landing_tracklist(world, monkeypatch):
    """only a heart of your own does. the upgrade flagged whole libraries as
    monitored, and their tracklists land by the thousand"""
    from core.library2 import completeness
    from core.library2.monitor_rules import PROVENANCE_LEGACY
    album = _release_without_tracks(world, world.ids["h"], provenance=PROVENANCE_LEGACY)
    with world.db._get_connection() as conn:
        completeness._persist_tracklist_tracks(
            conn, album, [{"title": "Old One", "track_number": 1, "disc_number": 1}], complete=True)
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM lib2_mirror_outbox").fetchone()[0] == 0


def test_a_members_artist_watch_alone_never_queues_a_landing_tracklist(world):
    """review 5 R5-B-1 follow-up: only a wish for this release carries the
    landed tracks onto the member's wishlist. a watch on the artist alone
    would queue the whole back catalogue as each tracklist lands"""
    from core.library2 import completeness
    from core.library2.monitor_rules import PROVENANCE_USER, record_rule
    with world.db._get_connection() as conn:
        album = seed_album(conn, server_id="al-back", title="Back Catalogue", artist_id=world.ids["h"],
                           server_source="soulsync", origin="discography")
        conn.execute("UPDATE lib2_albums SET monitored=0 WHERE id=?", (album,))
        record_rule(conn, "artist", world.ids["h"], True, PROVENANCE_USER, profile_id=world.sam)
        conn.commit()
        completeness._persist_tracklist_tracks(
            conn, album, [{"title": "Old One", "track_number": 1, "disc_number": 1}], complete=True)
        conn.commit()
        queued = conn.execute(
            "SELECT COUNT(*) FROM lib2_mirror_outbox WHERE profile_id=? AND status='pending'",
            (world.sam,)).fetchone()[0]
    assert queued == 0
