"""Flask-level tests for the Library v2 API (api/library_v2.py).

The core modules have their own unit tests; these cover the route layer's
own logic — artwork URL rewriting, monitor/profile cascades incl. the
consolidated-duplicate guard, delete cleanup, and input validation — against
a real (temp) SQLite schema with a fake MusicDatabase for the mirror calls.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from contextlib import closing
from io import BytesIO

import pytest
from tests.lib2_seed import row_conn

flask = pytest.importorskip("flask")


class FakeDB:
    """MusicDatabase stand-in: real sqlite connection + recorded mirror calls."""

    def __init__(self, path: str):
        self.database_path = path
        self.wishlist_adds = []
        self.wishlist_removes = []
        self.watchlist_adds = []
        self.watchlist_removes = []

    def _get_connection(self) -> sqlite3.Connection:
        conn = row_conn(self.database_path)
        return conn

    # -- wishlist/watchlist mirror surface (recorded, always succeeds) -------
    def add_to_wishlist(self, payload, source_type="unknown", source_info=None,
                        user_initiated=False, profile_id=1, quality_profile_id=None,
                        raise_on_error=False, failure_reason=None):
        self.wishlist_adds.append({
            "id": payload.get("id"), "profile_id": profile_id,
            "quality_profile_id": quality_profile_id, "source_type": source_type,
            "user_initiated": user_initiated,
        })
        return True

    def remove_from_wishlist(self, track_id, profile_id=1, raise_on_error=False):
        self.wishlist_removes.append({"id": track_id, "profile_id": profile_id})
        return True

    def remove_release_from_wishlist(self, track_id, album_id=None, profile_id=1,
                                     raise_on_error=False):
        self.wishlist_removes.append({"id": track_id, "album_id": album_id,
                                      "profile_id": profile_id})
        return True

    def add_artist_to_watchlist(self, ext_id, name, profile_id, source,
                                quality_profile_id=None, raise_on_error=False):
        self.watchlist_adds.append({"ext_id": ext_id, "profile_id": profile_id,
                                    "quality_profile_id": quality_profile_id})
        return True

    def remove_artist_from_watchlist(self, ext_id, profile_id,
                                     raise_on_error=False):
        self.watchlist_removes.append({"ext_id": ext_id, "profile_id": profile_id})
        return True


@pytest.fixture
def api(tmp_path, monkeypatch):
    """A test client over a seeded lib2 DB. Yields (client, FakeDB, ids)."""
    # Route tests exercise the migration transaction, not a delayed real
    # provider reconcile against the process-wide database two minutes later.
    # The trigger's debounce/runner and both migration hooks have own tests.
    monkeypatch.setattr('core.library2.unmapped_trigger.schedule_unmapped_artist_reconcile',
                        lambda *args, **kwargs: True)
    # a job kind still marked running by an earlier test must not 409 this one
    from api import library_v2 as _api_module
    from core.library2.job_registry import JobRegistry
    monkeypatch.setattr(_api_module, "_job_registry", JobRegistry())
    db_path = str(tmp_path / "lib2.db")
    conn = row_conn(db_path)
    from core.library2.schema import ensure_library_v2_schema
    ensure_library_v2_schema(conn)
    # an install upgraded from before the cutover: its (empty) older tables
    # are still there. a fresh install has none, and the import route answers
    # nothing_to_import for it (#2062, tested below with them dropped)
    for legacy in ("artists", "albums", "tracks"):
        conn.execute(f"CREATE TABLE IF NOT EXISTS {legacy}(id INTEGER PRIMARY KEY, name TEXT)")

    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists(name, sort_name, spotify_id, monitored) "
                "VALUES('Drake','Drake','sp-drake',0)")
    artist_id = cur.lastrowid

    def _album(title, album_type, monitored=0):
        cur.execute(
            "INSERT INTO lib2_albums(primary_artist_id, title, album_type, monitored) "
            "VALUES(?,?,?,?)", (artist_id, title, album_type, monitored))
        album_id = cur.lastrowid
        cur.execute("INSERT INTO lib2_album_artists(album_id, artist_id) VALUES(?,?)",
                    (album_id, artist_id))
        return album_id

    views_id = _album("Views", "album")
    single_id = _album("One Dance", "single")
    ep_id = _album("Best EP", "ep")

    def _track(album_id, title, monitored=0, spotify_id=None, canonical=None):
        cur.execute(
            "INSERT INTO lib2_tracks(album_id, title, track_number, monitored, "
            "spotify_id, canonical_track_id) VALUES(?,?,1,?,?,?)",
            (album_id, title, monitored, spotify_id, canonical))
        track_id = cur.lastrowid
        cur.execute("INSERT OR IGNORE INTO lib2_track_artists(track_id, artist_id) "
                    "VALUES(?,?)", (track_id, artist_id))
        return track_id

    # Canonical pair: the album version owns the file, the single variant was
    # consolidated away (no file, canonical link to the album version).
    album_track = _track(views_id, "One Dance", spotify_id="sp-t1")
    single_track = _track(single_id, "One Dance", canonical=album_track)
    ep_track = _track(ep_id, "EP Song", spotify_id="sp-t2")
    cur.execute("INSERT INTO lib2_track_files(track_id, path, format, bitrate) "
                "VALUES(?, '/m/one-dance.flac', 'flac', 1000)", (album_track,))
    conn.commit()
    conn.close()

    db = FakeDB(db_path)
    # ADR-01: lib2 writes are admin-only (profile 1). Tests flip this to a
    # non-admin id to probe the rejection path.
    db.active_profile = 1
    db.library_page_allowed = True
    db.config = {"features.library_v2": True,
                 "soulseek.transfer_path": str(tmp_path / "Transfer")}
    db.acquisition_search_adapters = []
    db.acquisition_submission_adapters = {}
    db.configured_match_services = None
    app = flask.Flask(__name__)
    from api.library_v2 import register_library_v2_routes
    register_library_v2_routes(
        app,
        get_database=lambda: db,
        config_get=lambda key, default=None: db.config.get(key, default),
        config_manager=None,
        profile_id_getter=lambda: db.active_profile,
        profile_page_allowed_getter=lambda _page: db.library_page_allowed,
        acquisition_search_adapters_getter=(
            lambda _criteria: db.acquisition_search_adapters),
        acquisition_async_runner=asyncio.run,
        acquisition_submission_adapter_getter=(
            lambda source: db.acquisition_submission_adapters.get(source)),
        configured_match_services_getter=lambda: db.configured_match_services,
    )
    ids = {"artist": artist_id, "views": views_id, "single": single_id,
           "ep": ep_id, "album_track": album_track,
           "single_track": single_track, "ep_track": ep_track}
    yield app.test_client(), db, ids
    # the routes hand their work to "lib2-*" threads. one left running into the
    # next test ran against that test's monkeypatched fakes (the same row ids
    # in every fresh db) and held its job kind, so under xdist load a later
    # test saw a resolve it never asked for or a 409 for a retag it never ran
    _join_route_threads()


def _join_route_threads(timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    for thread in list(threading.enumerate()):
        if thread is not threading.current_thread() and thread.name.startswith("lib2-"):
            thread.join(max(0.0, deadline - time.monotonic()))


def _patience(seconds: float = 30.0):
    """Polls until a deadline, not a fixed count: 200 x 10ms was two seconds,
    which a loaded xdist worker overran and then failed on a stale status."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        yield


def _conn(db: FakeDB) -> sqlite3.Connection:
    return db._get_connection()


def _wait_for_job(client, job_id: str):
    for _ in _patience():
        state = client.get(
            "/api/library/v2/jobs/status", query_string={"job_id": job_id},
        ).get_json()
        if not state["running"]:
            return state
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish")


def test_library_page_permission_guards_api_reads(api):
    client, db, _ids = api
    db.active_profile = 7
    db.library_page_allowed = False

    enabled = client.get("/api/library/v2/enabled")
    artists = client.get("/api/library/v2/artists")

    assert enabled.get_json()["enabled"] is False
    assert artists.status_code == 403
    assert "not allowed" in artists.get_json()["error"]


def test_artist_alias_group_monitor_and_quality_profile_are_atomic_scope(api):
    client, db, ids = api
    conn = _conn(db)
    alias_id = conn.execute(
        "INSERT INTO lib2_artists(name, sort_name, spotify_id) VALUES(?,?,?)",
        ("Drake Alias", "Drake Alias", "sp-drake-alias"),
    ).lastrowid
    alias_album = conn.execute(
        "INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?,?)",
        (alias_id, "Alias Album"),
    ).lastrowid
    conn.execute(
        "INSERT INTO lib2_album_artists(album_id, artist_id) VALUES(?,?)",
        (alias_album, alias_id),
    )
    alias_track = conn.execute(
        "INSERT INTO lib2_tracks(album_id, title, spotify_id) VALUES(?,?,?)",
        (alias_album, "Alias Track", "sp-alias-track"),
    ).lastrowid
    from core.library2.artist_aliases import link_artist_alias

    link_artist_alias(conn, alias_id, ids["artist"])
    profile_id = conn.execute(
        "SELECT id FROM quality_profiles ORDER BY id LIMIT 1"
    ).fetchone()[0]
    conn.commit()
    conn.close()

    monitor = client.post(
        f"/api/library/v2/artists/{ids['artist']}/monitor",
        json={"monitored": True},
    )
    quality = client.post(
        f"/api/library/v2/artists/{ids['artist']}/quality-profile",
        json={"quality_profile_id": profile_id},
    )

    assert monitor.status_code == 200
    assert quality.status_code == 200
    conn = _conn(db)
    assert [row[0] for row in conn.execute(
        "SELECT monitored FROM lib2_artists WHERE id IN (?,?) ORDER BY id",
        (ids["artist"], alias_id),
    )] == [1, 1]
    assert conn.execute(
        "SELECT quality_profile_id FROM lib2_artists WHERE id=?", (alias_id,)
    ).fetchone()[0] == profile_id
    assert conn.execute(
        "SELECT wanted FROM lib2_wanted_tracks WHERE track_id=? AND profile_id=1",
        (alias_track,),
    ).fetchone()[0] == 1
    conn.close()


def test_monitor_on_pushes_effective_catalog_profile_to_watchlist(api):
    """Split-doc contract (branch-split/LIBRARY_OVERHAUL.md "Library v2
    integration after rebase"): turning Library v2 monitoring on for an
    artist passes that artist's current effective catalog Quality Profile
    through to the native Watchlist add as an explicit quality_profile_id —
    not the bare global default."""
    client, db, ids = api
    conn = _conn(db)
    profile_id = conn.execute(
        "INSERT INTO quality_profiles(name, is_default) VALUES('Hi-Res', 0)"
    ).lastrowid
    conn.commit()
    conn.close()

    quality = client.post(
        f"/api/library/v2/artists/{ids['artist']}/quality-profile",
        json={"quality_profile_id": profile_id},
    )
    assert quality.status_code == 200

    monitor = client.post(
        f"/api/library/v2/artists/{ids['artist']}/monitor",
        json={"monitored": True},
    )
    assert monitor.status_code == 200
    assert db.watchlist_adds == [
        {"ext_id": "sp-drake", "profile_id": 1, "quality_profile_id": profile_id}
    ]


def test_monitor_on_falls_back_to_global_default_without_explicit_profile(api):
    """No explicit catalog override on the artist -> the Watchlist add still
    receives an explicit id (the app-wide default), never None/omitted."""
    client, db, ids = api
    conn = _conn(db)
    default_profile = conn.execute(
        "SELECT id FROM quality_profiles WHERE is_default=1 ORDER BY id LIMIT 1"
    ).fetchone()[0]
    conn.close()

    monitor = client.post(
        f"/api/library/v2/artists/{ids['artist']}/monitor",
        json={"monitored": True},
    )
    assert monitor.status_code == 200
    assert db.watchlist_adds == [
        {"ext_id": "sp-drake", "profile_id": 1, "quality_profile_id": default_profile}
    ]


def test_canonical_api_rejects_chains_and_invalid_ids(api):
    client, _db, ids = api

    response = client.post(
        f"/api/library/v2/tracks/{ids['album_track']}/canonical",
        json={"canonical_track_id": ids["ep_track"]},
    )
    assert response.status_code == 400
    assert "canonical target" in response.get_json()["error"]

    response = client.post(
        f"/api/library/v2/tracks/{ids['ep_track']}/canonical",
        json={"canonical_track_id": ids["single_track"]},
    )
    assert response.status_code == 400
    assert "itself a duplicate" in response.get_json()["error"]

    response = client.post(
        f"/api/library/v2/tracks/{ids['ep_track']}/canonical",
        json={"canonical_track_id": "not-an-id"},
    )
    assert response.status_code == 400
    assert "must be an integer" in response.get_json()["error"]


def test_canonical_api_validates_pair_and_links_compatible_tracks(api):
    client, db, ids = api
    conn = _conn(db)
    candidate = conn.execute(
        """INSERT INTO lib2_tracks(album_id, title, duration, spotify_id)
           VALUES(?, 'One Dance', 200000, 'sp-t1')""",
        (ids["single"],),
    ).lastrowid
    conn.execute(
        """UPDATE lib2_tracks SET duration=202000, spotify_id='shared-recording'
            WHERE id=?""",
        (ids["ep_track"],),
    )
    conn.commit()
    conn.close()

    mismatch = client.post(
        f"/api/library/v2/tracks/{ids['single_track']}/canonical",
        json={"canonical_track_id": ids["ep_track"]},
    )
    assert mismatch.status_code == 400
    assert "titles" in mismatch.get_json()["error"]

    linked = client.post(
        f"/api/library/v2/tracks/{candidate}/canonical",
        json={"canonical_track_id": ids["album_track"]},
    )
    assert linked.status_code == 200
    assert linked.get_json()["canonical_track_id"] == ids["album_track"]
    conn = _conn(db)
    assert conn.execute(
        "SELECT canonical_track_id FROM lib2_tracks WHERE id=?", (candidate,)
    ).fetchone()[0] == ids["album_track"]
    conn.close()


def test_source_info_endpoint_returns_provenance_for_track(api):
    client, db, ids = api
    conn = _conn(db)
    conn.execute(
        """CREATE TABLE track_downloads(
               id INTEGER PRIMARY KEY, file_path TEXT, source_service TEXT,
               source_username TEXT, source_filename TEXT, status TEXT)"""
    )
    conn.execute(
        "INSERT INTO track_downloads(id, file_path, source_service, source_username, "
        "source_filename, status) VALUES(1, '/m/one-dance.flac', 'soulseek', "
        "'someuser', 'One Dance.flac', 'completed')"
    )
    conn.commit()
    conn.close()

    response = client.get(f"/api/library/v2/tracks/{ids['album_track']}/source-info")

    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert len(body["downloads"]) == 1
    assert body["downloads"][0]["source_username"] == "someuser"


def test_source_info_endpoint_empty_without_provenance(api):
    client, _db, ids = api
    response = client.get(f"/api/library/v2/tracks/{ids['ep_track']}/source-info")
    assert response.status_code == 200
    assert response.get_json() == {"success": True, "downloads": [], "manual_skips": []}


def test_source_info_endpoint_includes_manual_skip_history(api):
    client, db, ids = api
    conn = _conn(db)
    conn.execute(
        """INSERT INTO lib2_manual_skips(
               content_key, file_path, title, artist, skipped_checks, reason)
           VALUES('user::one-dance.flac', '/m/one-dance.flac', 'One Dance', 'Drake',
                  '["acoustid"]', 'manual_download')"""
    )
    conn.commit()
    conn.close()

    response = client.get(f"/api/library/v2/tracks/{ids['album_track']}/source-info")

    assert response.status_code == 200
    body = response.get_json()
    assert body["manual_skips"][0]["skipped_checks"] == ["acoustid"]
    assert body["manual_skips"][0]["acknowledged"] is False


def test_file_tags_endpoint_reports_no_file_row(api):
    client, _db, ids = api
    response = client.get(f"/api/library/v2/tracks/{ids['ep_track']}/file-tags")
    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert body["available"] is False
    assert "No file on this track" in body["reason"]


def test_file_tags_endpoint_reports_file_row_not_on_disk(api):
    # album_track has a lib2_track_files row, but nothing actually exists at
    # that path in the test environment — the route must still degrade to
    # `available: False` (via read_embedded_tags) rather than raising.
    client, _db, ids = api
    response = client.get(f"/api/library/v2/tracks/{ids['album_track']}/file-tags")
    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert body["available"] is False


def test_materialize_missing_track_creates_a_real_row(api):
    client, db, ids = api
    response = client.post(
        f"/api/library/v2/albums/{ids['views']}/missing-tracks/materialize",
        json={"track_number": 9, "disc_number": 1, "title": "New Missing Slot"},
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert body["created"] is True

    conn = _conn(db)
    row = conn.execute(
        "SELECT title FROM lib2_tracks WHERE id=?", (body["track_id"],)
    ).fetchone()
    conn.close()
    assert row["title"] == "New Missing Slot"


def test_materialize_missing_track_requires_track_number(api):
    client, _db, ids = api
    response = client.post(
        f"/api/library/v2/albums/{ids['views']}/missing-tracks/materialize",
        json={"title": "No Number"},
    )
    assert response.status_code == 400


def test_replaygain_endpoint_requires_ffmpeg(api, monkeypatch):
    client, _db, ids = api
    monkeypatch.setattr("core.replaygain.is_ffmpeg_available", lambda: False)
    response = client.post(f"/api/library/v2/albums/{ids['views']}/replaygain")
    assert response.status_code == 500
    assert "ffmpeg" in response.get_json()["error"]


def test_replaygain_endpoint_starts_a_background_job(api, monkeypatch):
    client, _db, ids = api
    monkeypatch.setattr("core.replaygain.is_ffmpeg_available", lambda: True)
    response = client.post(f"/api/library/v2/albums/{ids['views']}/replaygain")
    assert response.status_code == 200
    body = response.get_json()
    assert body["started"] is True
    assert body["job_id"]


def test_track_replaygain_requires_ffmpeg(api, monkeypatch):
    client, _db, ids = api
    monkeypatch.setattr("core.replaygain.is_ffmpeg_available", lambda: False)
    response = client.post(f"/api/library/v2/tracks/{ids['album_track']}/replaygain")
    assert response.status_code == 500


def test_track_replaygain_analyzes_synchronously(api, monkeypatch):
    client, _db, ids = api
    monkeypatch.setattr("core.replaygain.is_ffmpeg_available", lambda: True)
    monkeypatch.setattr(
        "core.library2.replaygain.analyze_track_replaygain",
        lambda conn, track_id, config_manager=None, **_kw: {
            "analyzed": True, "track_gain_db": 2.5, "error": None,
        },
    )
    response = client.post(f"/api/library/v2/tracks/{ids['album_track']}/replaygain")
    assert response.status_code == 200
    assert response.get_json()["track_gain_db"] == 2.5


def test_fetch_lyrics_endpoint_writes_synchronously(api, monkeypatch):
    client, _db, ids = api
    monkeypatch.setattr(
        "core.library2.lyrics.fetch_track_lyrics",
        lambda conn, track_id, config_manager=None, **_kw: {"fetched": True, "error": None},
    )
    response = client.post(f"/api/library/v2/tracks/{ids['album_track']}/fetch-lyrics")
    assert response.status_code == 200
    assert response.get_json()["fetched"] is True


def test_fetch_lyrics_endpoint_surfaces_unavailable_error(api, monkeypatch):
    client, _db, ids = api
    monkeypatch.setattr(
        "core.library2.lyrics.fetch_track_lyrics",
        lambda conn, track_id, config_manager=None, **_kw: {
            "fetched": False, "error": "No lyrics available for this track",
        },
    )
    response = client.post(f"/api/library/v2/tracks/{ids['album_track']}/fetch-lyrics")
    assert response.status_code == 400
    assert "No lyrics available" in response.get_json()["error"]


def test_match_status_endpoints_return_service_chips(api, monkeypatch):
    client, db, ids = api
    # The api fixture's lib2 rows have no legacy back-reference, so stub the
    # match reader to prove the routes shape their responses correctly.
    monkeypatch.setattr(
        "core.library2.match_status.entity_match_status",
        lambda conn, entity, eid, available_services=None: [
            {"service": "spotify", "label": "Spotify", "status": "matched",
             "external_id": "sp1", "last_attempted": None, "legacy_entity_id": 5,
             "available": True},
        ],
    )
    monkeypatch.setattr(
        "core.library2.match_status.album_match_bundle",
        lambda conn, album_id, available_services=None: {
            "album": [], "tracks": {ids["album_track"]: []},
        },
    )

    artist = client.get(f"/api/library/v2/artists/{ids['artist']}/match-status").get_json()
    assert artist["success"] is True
    assert artist["services"][0]["service"] == "spotify"

    album = client.get(f"/api/library/v2/albums/{ids['views']}/match-status").get_json()
    assert album["success"] is True
    assert "tracks" in album


def test_match_status_routes_apply_the_configured_services_getter(tmp_path):
    """A8: when the host injects ``configured_match_services_getter``, chips
    for providers it excludes come back ``available: False`` — same real
    entity_match_status/album_match_bundle, no monkeypatching."""
    db_path = str(tmp_path / "lib2.db")
    conn = row_conn(db_path)
    from core.library2.schema import ensure_library_v2_schema
    ensure_library_v2_schema(conn)
    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists(name, sort_name, spotify_id, monitored) "
                "VALUES('Drake','Drake','sp-drake',0)")
    artist_id = cur.lastrowid
    conn.commit()
    conn.close()

    db = FakeDB(db_path)
    db.active_profile = 1
    db.config = {"features.library_v2": True}
    app = flask.Flask(__name__)
    from api.library_v2 import register_library_v2_routes
    register_library_v2_routes(
        app,
        get_database=lambda: db,
        config_get=lambda key, default=None: db.config.get(key, default),
        config_manager=None,
        profile_id_getter=lambda: db.active_profile,
        configured_match_services_getter=lambda: {"spotify"},
    )

    response = app.test_client().get(f"/api/library/v2/artists/{artist_id}/match-status")
    by_service = {r["service"]: r["available"] for r in response.get_json()["services"]}
    assert by_service["spotify"] is True
    assert by_service["musicbrainz"] is False


def test_lib2_native_manual_match_route_updates_provider_identity(api):
    client, db, ids = api

    response = client.put(
        f"/api/library/v2/artists/{ids['artist']}/manual-match",
        json={"service": "deezer", "service_id": "dz-native"},
    )
    assert response.status_code == 200

    conn = _conn(db)
    import json
    external_ids = json.loads(conn.execute(
        "SELECT external_ids FROM lib2_artists WHERE id=?", (ids["artist"],)
    ).fetchone()[0])
    conn.close()
    assert external_ids["deezer"] == "dz-native"

    response = client.delete(
        f"/api/library/v2/artists/{ids['artist']}/manual-match",
        json={"service": "deezer"},
    )
    assert response.status_code == 200
    conn = _conn(db)
    external_ids = json.loads(conn.execute(
        "SELECT external_ids FROM lib2_artists WHERE id=?", (ids["artist"],)
    ).fetchone()[0])
    conn.close()
    assert "deezer" not in external_ids


def test_manual_match_answers_without_waiting_for_the_artwork_walk(api, monkeypatch):
    """manualmatch25-01: the artist artwork walk is a sequential chain of
    blocking provider HTTP calls.  Running it *before* ``conn.commit()`` pushed
    every artist manual match past the client's 10s default timeout, so the
    user saw "Request timed out" even though the match itself was fine."""
    import json

    client, db, ids = api
    from core.library2 import native_enrich

    started = threading.Event()
    release = threading.Event()
    seen: dict = {}

    def _slow_enrich(conn, artist_id, **_kwargs):
        seen["thread"] = threading.get_ident()
        started.set()
        release.wait(timeout=30)
        seen["external_ids"] = conn.execute(
            "SELECT external_ids FROM lib2_artists WHERE id=?", (int(artist_id),)
        ).fetchone()[0]
        return True

    monkeypatch.setattr(native_enrich, "enrich_native_artist_artwork", _slow_enrich)

    began = time.time()
    response = client.put(
        f"/api/library/v2/artists/{ids['artist']}/manual-match",
        json={"service": "deezer", "service_id": "dz-native"},
    )
    elapsed = time.time() - began

    # Answered while the artwork walk is still blocked mid-flight.
    assert response.status_code == 200
    assert elapsed < 5, f"match waited {elapsed:.1f}s on the artwork walk"
    assert started.wait(timeout=5), "artwork enrich never ran off-thread"
    assert seen["thread"] != threading.get_ident()
    release.set()

    deadline = time.time() + 5
    while "external_ids" not in seen and time.time() < deadline:
        time.sleep(0.01)
    # The background connection is a *different* connection, so it can only see
    # the match if the route committed before scheduling it.
    assert json.loads(seen["external_ids"])["deezer"] == "dz-native"


def test_manual_match_removal_schedules_no_artwork_work(api, monkeypatch):
    """Clearing an id must not queue an artwork walk for the id just removed."""
    client, db, ids = api
    from core.library2 import native_enrich

    scheduled = []
    monkeypatch.setattr(
        native_enrich, "schedule_native_artist_artwork",
        lambda *a, **k: scheduled.append(a) or None,
    )

    response = client.delete(
        f"/api/library/v2/artists/{ids['artist']}/manual-match",
        json={"service": "deezer"},
    )
    assert response.status_code == 200
    assert scheduled == []


def test_eps_get_local_artwork_urls(api):
    """Every release group — including EPs — must point at the local artwork
    endpoint, never at a raw DB image_url (which may be a media-server URL)."""
    client, _db, ids = api
    data = client.get(f"/api/library/v2/artists/{ids['artist']}").get_json()
    assert data["success"] is True
    for group in ("albums", "eps", "singles"):
        for entry in data["artist"][group]:
            assert entry["image_url"] == f"/api/library/v2/artwork/album/{entry['id']}"


def test_artist_settings_route_updates_the_existing_watchlist_contract(api):
    client, db, ids = api
    conn = _conn(db)
    from tests.library2.test_artist_settings import WATCHLIST_DDL
    conn.execute(WATCHLIST_DDL)
    conn.execute(
        """INSERT INTO watchlist_artists(
               spotify_artist_id, artist_name, include_albums, include_eps,
               include_singles, auto_download, profile_id)
           VALUES('sp-drake', 'Drake', 1, 1, 1, 1, 1)"""
    )
    conn.commit()
    conn.close()

    response = client.put(
        f"/api/library/v2/artists/{ids['artist']}/settings",
        json={
            "include_albums": True,
            "include_eps": True,
            "include_singles": False,
            "auto_download": False,
            "lookback_days": 14,
            "preferred_metadata_source": "deezer",
            "monitor_new_items": "new",
        },
    )

    assert response.status_code == 200
    settings = response.get_json()["settings"]
    assert settings["include_singles"] is False
    assert settings["auto_download"] is False
    assert settings["lookback_days"] == 14
    assert settings["monitor_new_items"] == "new"
    conn = _conn(db)
    row = conn.execute(
        "SELECT include_singles, auto_download FROM watchlist_artists"
    ).fetchone()
    assert (row["include_singles"], row["auto_download"]) == (0, 0)
    conn.close()


def test_artist_settings_surfaces_live_followers_and_popularity(api):
    """§56.2: the settings modal's current-match identity card gets live
    Spotify stats the same way the legacy watchlist config endpoint already
    does — a single on-demand call, gated behind having a spotify id."""
    client, db, ids = api
    conn = _conn(db)
    from tests.library2.test_artist_settings import WATCHLIST_DDL
    conn.execute(WATCHLIST_DDL)
    conn.execute(
        """INSERT INTO watchlist_artists(
               spotify_artist_id, artist_name, include_albums, include_eps,
               include_singles, auto_download, profile_id)
           VALUES('sp-drake', 'Drake', 1, 1, 1, 1, 1)"""
    )
    conn.commit()
    conn.close()

    calls = []

    def fake_stats(spotify_id):
        calls.append(spotify_id)
        return {"followers": 12345, "popularity": 77}

    app = flask.Flask(__name__)
    from api.library_v2 import register_library_v2_routes
    register_library_v2_routes(
        app,
        get_database=lambda: db,
        config_get=lambda key, default=None: db.config.get(key, default),
        config_manager=None,
        profile_id_getter=lambda: db.active_profile,
        live_artist_stats_getter=fake_stats,
    )

    response = app.test_client().get(f"/api/library/v2/artists/{ids['artist']}/settings")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["artist_stats"] == {"followers": 12345, "popularity": 77}
    assert calls == ["sp-drake"]


def test_artist_settings_omits_stats_without_spotify_id(api):
    client, db, ids = api
    conn = _conn(db)
    from tests.library2.test_artist_settings import WATCHLIST_DDL
    conn.execute(WATCHLIST_DDL)
    conn.execute(
        """INSERT INTO watchlist_artists(
               artist_name, include_albums, include_eps,
               include_singles, auto_download, profile_id)
           VALUES('Drake', 1, 1, 1, 1, 1)"""
    )
    conn.commit()
    conn.close()

    calls = []

    def fake_stats(spotify_id):
        calls.append(spotify_id)
        return {"followers": 1, "popularity": 1}

    app = flask.Flask(__name__)
    from api.library_v2 import register_library_v2_routes
    register_library_v2_routes(
        app,
        get_database=lambda: db,
        config_get=lambda key, default=None: db.config.get(key, default),
        config_manager=None,
        profile_id_getter=lambda: db.active_profile,
        live_artist_stats_getter=fake_stats,
    )

    response = app.test_client().get(f"/api/library/v2/artists/{ids['artist']}/settings")

    assert response.status_code == 200
    assert response.get_json().get("artist_stats") is None
    assert calls == []


def test_artist_settings_tolerates_missing_stats_getter(api):
    """No injected getter (e.g. legacy watchlist unavailable) must not break
    the settings route — it predates this feature and stays optional."""
    client, db, ids = api
    conn = _conn(db)
    from tests.library2.test_artist_settings import WATCHLIST_DDL
    conn.execute(WATCHLIST_DDL)
    conn.execute(
        """INSERT INTO watchlist_artists(
               spotify_artist_id, artist_name, include_albums, include_eps,
               include_singles, auto_download, profile_id)
           VALUES('sp-drake', 'Drake', 1, 1, 1, 1, 1)"""
    )
    conn.commit()
    conn.close()

    response = client.get(f"/api/library/v2/artists/{ids['artist']}/settings")

    assert response.status_code == 200
    assert response.get_json().get("artist_stats") is None


def test_acquisition_request_resolves_server_owned_profiles_and_is_idempotent(api):
    client, _db, ids = api
    payload = {
        "scope": "release_group",
        "entity_id": ids["views"],
        "idempotency_key": "manual:views:1",
        "quality_profile_id": 999,
    }

    first = client.post(
        "/api/library/v2/acquisition/requests", json=payload)
    second = client.post(
        "/api/library/v2/acquisition/requests", json=payload)

    assert first.status_code == 201
    assert second.status_code == 200
    first_data = first.get_json()
    second_data = second.get_json()
    assert first_data["request"]["id"] == second_data["request"]["id"]
    assert first_data["request"]["profile_id"] == 1
    assert first_data["request"]["quality_profile_id"] == 1
    assert first_data["request"]["status"] == "searching"
    assert first_data["request"]["search_options"]["content_scope"] == (
        "release_bundle")
    assert first_data["request"]["search_options"]["release_group_id"] == (
        ids["views"])
    assert second_data["created"] is False
    history = client.get(
        f"/api/library/v2/acquisition/requests/{first_data['request']['id']}/history"
    ).get_json()
    assert [event["event_type"] for event in history["events"]] == [
        "request_created"]


def test_acquisition_correlation_coverage_endpoint_is_redacted(api):
    client, db, _ids = api
    with closing(db._get_connection()) as conn:
        from core.acquisition.correlation_coverage import record_correlation_outcome
        record_correlation_outcome(conn, "manual", "prepared")
        record_correlation_outcome(conn, "scheduled", "blocked")
        conn.commit()

    response = client.get(
        "/api/library/v2/acquisition/correlation-coverage?days=7")

    assert response.status_code == 200
    data = response.get_json()
    assert data["success"] is True
    assert data["enforced"] is False
    assert data["enforcement_key"] == "features.acquisition_contract_enforce"
    assert data["coverage"]["consumers"]["manual"]["prepared"] == 1
    assert data["coverage"]["consumers"]["scheduled"]["blocked"] == 1
    assert "path" not in str(data).lower()


@pytest.mark.parametrize("days", ["abc", "0", "91"])
def test_acquisition_correlation_coverage_validates_window(api, days):
    client, _db, _ids = api
    response = client.get(
        f"/api/library/v2/acquisition/correlation-coverage?days={days}")
    assert response.status_code == 400


def test_public_acquisition_request_rejects_browser_owned_search_options(api):
    client, _db, ids = api

    response = client.post("/api/library/v2/acquisition/requests", json={
        "scope": "release_group",
        "entity_id": ids["views"],
        "idempotency_key": "forged-options",
        "search_options": {
            "content_scope": "recording",
            "any_release_ok": True,
            "identifiers": {"download_url": "https://attacker.invalid"},
        },
    })
    upgrade = client.post("/api/library/v2/acquisition/requests", json={
        "scope": "upgrade",
        "entity_id": ids["views"],
        "idempotency_key": "forged-upgrade",
    })

    assert response.status_code == 400
    assert response.get_json()["error"] == "search_options are server-managed"
    assert upgrade.status_code == 400
    assert "public acquisition scope" in upgrade.get_json()["error"]


def test_public_acquisition_options_preserve_group_edition_recording_layers(api):
    client, db, ids = api
    with closing(db._get_connection()) as conn:
        from core.library2.editions import backfill_editions
        backfill_editions(conn.cursor())
        row = conn.execute(
            """SELECT rt.recording_id, rt.release_edition_id
                 FROM lib2_release_tracks rt WHERE rt.track_id=?""",
            (ids["album_track"],),
        ).fetchone()
        conn.commit()

    edition = client.post("/api/library/v2/acquisition/requests", json={
        "scope": "release_edition",
        "entity_id": row["release_edition_id"],
        "idempotency_key": "public-edition-options",
    }).get_json()["request"]
    recording = client.post("/api/library/v2/acquisition/requests", json={
        "scope": "recording",
        "entity_id": row["recording_id"],
        "idempotency_key": "public-recording-options",
    }).get_json()["request"]

    assert edition["search_options"] == {
        "content_scope": "release_bundle",
        "release_edition_id": row["release_edition_id"],
        "release_group_id": ids["views"],
    }
    assert recording["search_options"]["content_scope"] == "recording"
    assert recording["search_options"]["recording_id"] == row["recording_id"]
    assert recording["search_options"]["release_edition_id"] == row[
        "release_edition_id"]
    assert recording["search_options"]["release_group_id"] == ids["views"]
    assert recording["search_options"]["lib2_track_id"] == ids["album_track"]


def test_non_admin_cannot_create_acquisition_request(api):
    client, db, ids = api
    db.active_profile = 2

    response = client.post("/api/library/v2/acquisition/requests", json={
        "scope": "release_group",
        "entity_id": ids["views"],
        "idempotency_key": "forbidden",
    })

    assert response.status_code == 403


def test_acquisition_evaluation_returns_only_public_candidates_and_reasons(api):
    client, db, ids = api
    created = client.post("/api/library/v2/acquisition/requests", json={
        "scope": "release_group",
        "entity_id": ids["views"],
        "idempotency_key": "evaluate-views",
    }).get_json()
    request_id = created["request"]["id"]
    with closing(db._get_connection()) as conn:
        from core.acquisition.candidates import register_candidate
        good, _ = register_candidate(
            conn,
            request_id=request_id,
            source="usenet",
            protocol="usenet",
            content_scope="release_bundle",
            server_ref="ssc1-secret-good",
            title="Drake - Views",
            guid="good",
            facts={
                "artist": "Drake", "release_title": "Views",
                "format": "flac", "bit_depth": 24,
                "sample_rate": 96000, "track_count": 1,
            },
        )
        bad, _ = register_candidate(
            conn,
            request_id=request_id,
            source="usenet",
            protocol="usenet",
            content_scope="release_bundle",
            server_ref="ssc1-secret-bad",
            title="Other - Views",
            guid="bad",
            facts={"artist": "Other", "release_title": "Views", "format": "flac"},
        )
        conn.commit()

    evaluated = client.post(
        f"/api/library/v2/acquisition/requests/{request_id}/evaluate",
        json={"automatic": False},
    )

    assert evaluated.status_code == 200
    data = evaluated.get_json()
    assert {item["id"] for item in data["candidates"]} == {good.id, bad.id}
    rejected = next(item for item in data["candidates"] if item["id"] == bad.id)
    assert rejected["decision"]["accepted"] is False
    assert "artist_mismatch" in {
        reason["code"] for reason in rejected["decision"]["rejections"]}
    assert "server_ref" not in str(data)
    assert "ssc1-secret" not in str(data)
    assert data["selected_candidate_id"] is None

    listed = client.get(
        f"/api/library/v2/acquisition/requests/{request_id}/candidates"
    ).get_json()
    assert "server_ref" not in str(listed)


def test_acquisition_search_is_server_owned_and_persists_public_decisions(api):
    client, db, ids = api
    db.config["download_source.mode"] = "usenet"
    from core.acquisition.prowlarr_adapter import (
        ProwlarrAcquisitionAdapter,
        ProwlarrCandidateParser,
    )
    from core.download_plugins.candidate_store import CandidateStore
    from core.prowlarr_client import ProwlarrSearchResult

    class Prowlarr:
        def is_configured(self):
            return True

        async def search(self, query, **kwargs):
            assert query == "Drake Views"
            return [ProwlarrSearchResult(
                guid="views-flac",
                title="Drake - Views [24bit 96kHz FLAC]",
                indexer_id=7,
                indexer_name="Test Indexer",
                protocol="usenet",
                download_url="https://indexer.invalid/get?api_key=secret",
                size=800_000_000,
                grabs=10,
                raw={"downloadUrl": "https://indexer.invalid/secret"},
            )]

    db.acquisition_search_adapters = [ProwlarrAcquisitionAdapter(
        "usenet",
        client=Prowlarr(),
        parser=ProwlarrCandidateParser(
            "usenet", candidate_store=CandidateStore()),
        download_client_configured=lambda: True,
    )]
    created = client.post("/api/library/v2/acquisition/requests", json={
        "scope": "release_group",
        "entity_id": ids["views"],
        "idempotency_key": "search-views",
    }).get_json()

    searched = client.post(
        f"/api/library/v2/acquisition/requests/{created['request']['id']}/search",
        json={"automatic": True, "sources": ["torrent"]},
    )

    assert searched.status_code == 200
    data = searched.get_json()
    assert data["success"] is True
    assert data["search"]["sources"][0]["source"] == "usenet"
    assert data["persisted"] == {"created": 1, "refreshed": 0}
    assert len(data["candidates"]) == 1
    assert data["candidates"][0]["decision"]["accepted"] is True
    # Persisted trigger owns Manual/Auto behavior; browser flags are ignored.
    assert data["selected_candidate_id"] is None
    assert "server_ref" not in str(data)
    assert "indexer.invalid" not in str(data)
    assert "secret" not in str(data)
    history = client.get(
        f"/api/library/v2/acquisition/requests/{created['request']['id']}/history"
    ).get_json()
    assert [event["event_type"] for event in history["events"]] == [
        "request_created", "search_completed", "candidates_evaluated"]


def test_acquisition_search_operational_failure_is_retryable_not_no_candidate(api):
    client, db, ids = api
    db.config["download_source.mode"] = "usenet"

    class Parser:
        source = "usenet"

        def parse(self, payload, *, criteria):  # pragma: no cover - not called
            return None

    class Unconfigured:
        source = "usenet"
        parser = Parser()

        def is_configured(self):
            return False

        async def search(self, criteria):  # pragma: no cover - not called
            return []

    db.acquisition_search_adapters = [Unconfigured()]
    created = client.post("/api/library/v2/acquisition/requests", json={
        "scope": "release_group",
        "entity_id": ids["views"],
        "idempotency_key": "search-unconfigured",
    }).get_json()

    searched = client.post(
        f"/api/library/v2/acquisition/requests/{created['request']['id']}/search")

    assert searched.status_code == 503
    data = searched.get_json()
    assert data["request"]["status"] == "failed"
    assert data["request"]["status"] != "no_candidate"
    assert data["search"]["sources"][0]["status"] == "unconfigured"

    retried = client.post(
        f"/api/library/v2/acquisition/requests/{created['request']['id']}/retry"
    )
    assert retried.status_code == 200
    retried_data = retried.get_json()["request"]
    assert retried_data["status"] == "searching"
    assert retried_data["attempts"] == 2
    history = client.get(
        f"/api/library/v2/acquisition/requests/{created['request']['id']}/history"
    ).get_json()
    assert [event["event_type"] for event in history["events"]] == [
        "request_created", "search_failed", "retry_started"]


def test_acquisition_import_detail_never_exposes_server_paths(api):
    client, db, _ids = api
    conn = _conn(db)
    from core.acquisition import ensure_acquisition_schema
    from tests.acquisition.test_bundle_inventory import _pending_import
    from core.acquisition.imports import record_inventory_result
    ensure_acquisition_schema(conn)
    pending, _request, _candidate = _pending_import(
        conn,
        download_id="api-import-path-redaction",
        output_path="C:/sab/secret/album",
    )
    record_inventory_result(
        conn,
        pending.id,
        [{"relative_path": "Disc 1/01.flac", "size_bytes": 10}],
        resolved_path="D:/mounted/secret/album",
    )
    conn.commit()
    conn.close()

    response = client.get(
        f"/api/library/v2/acquisition/imports/{pending.id}")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["import"]["inventory"][0]["relative_path"] == "Disc 1/01.flac"
    rendered = str(payload)
    assert "C:/sab" not in rendered
    assert "D:/mounted" not in rendered


def test_acquisition_path_health_reports_mapping_without_exposing_paths(
    api, tmp_path
):
    client, db, _ids = api
    local_root = tmp_path / "mounted-secret"
    (local_root / "album").mkdir(parents=True)
    db.config["download_source.usenet_path_mappings"] = [{
        "from": "C:/sab/secret",
        "to": str(local_root),
    }]
    conn = _conn(db)
    from core.acquisition import ensure_acquisition_schema
    from tests.acquisition.test_bundle_inventory import _pending_import
    ensure_acquisition_schema(conn)
    pending, _request, _candidate = _pending_import(
        conn,
        download_id="api-path-health",
        output_path="C:/sab/secret/album",
    )
    conn.commit()
    conn.close()

    response = client.get("/api/library/v2/acquisition/path-health")

    assert response.status_code == 200
    payload = response.get_json()
    check = next(
        item for item in payload["imports"]
        if item["import_id"] == pending.id
    )
    assert check["status"] == "mapped"
    assert check["readable"] is True
    assert payload["mappings"]["healthy"] is True
    rendered = str(payload)
    assert "C:/sab/secret" not in rendered
    assert str(local_root) not in rendered


def test_acquisition_blocklist_can_be_read_and_manually_unblocked(api):
    client, db, ids = api
    created = client.post("/api/library/v2/acquisition/requests", json={
        "scope": "release_group",
        "entity_id": ids["views"],
        "idempotency_key": "blocklist-api",
    }).get_json()
    with closing(db._get_connection()) as conn:
        from core.acquisition.blocklist import block_candidate
        from core.acquisition.candidates import register_candidate
        candidate, _ = register_candidate(
            conn,
            request_id=created["request"]["id"],
            source="usenet",
            protocol="usenet",
            content_scope="release_bundle",
            server_ref="ssc1-blocked",
            title="Drake - Views",
            indexer="Indexer",
            guid="blocked-guid",
            facts={"artist": "Drake", "release_title": "Views"},
        )
        entry, _ = block_candidate(
            conn, candidate.id, reason_code="client_failure")
        conn.commit()

    listed = client.get(
        "/api/library/v2/acquisition/blocklist").get_json()
    assert [item["id"] for item in listed["entries"]] == [entry.id]
    assert "dedupe_key" not in str(listed)
    assert "server_ref" not in str(listed)

    removed = client.delete(
        f"/api/library/v2/acquisition/blocklist/{entry.id}")
    assert removed.status_code == 200
    assert removed.get_json()["entry"]["active"] is False
    assert client.get(
        "/api/library/v2/acquisition/blocklist").get_json()["entries"] == []


def test_acquisition_grab_submits_once_and_returns_only_public_state(api):
    client, db, ids = api
    from core.acquisition.submission import ExternalSubmission

    class Submitter:
        source = "usenet"

        def __init__(self):
            self.calls = 0
            self.monitored = []

        async def submit(self, prepared):
            self.calls += 1
            return ExternalSubmission(
                source="usenet",
                external_job_id="secret-client-job-id",
                client="FakeSAB",
                category="soulsync",
            )

        def start_monitor(self, prepared, submission):
            self.monitored.append((prepared.download_id, submission.external_job_id))

    submitter = Submitter()
    db.acquisition_submission_adapters["usenet"] = submitter
    created = client.post("/api/library/v2/acquisition/requests", json={
        "scope": "release_group",
        "entity_id": ids["views"],
        "idempotency_key": "grab-api",
    }).get_json()
    request_id = created["request"]["id"]
    with closing(db._get_connection()) as conn:
        from core.acquisition.candidates import register_candidate
        candidate, _ = register_candidate(
            conn,
            request_id=request_id,
            source="usenet",
            protocol="usenet",
            content_scope="release_bundle",
            server_ref="ssc1-private-token",
            title="Drake - Views",
            guid="grab-guid",
            # Missing artist is a visible, admin-overridable policy reject.
            facts={"release_title": "Views"},
        )
        conn.commit()
    evaluated = client.post(
        f"/api/library/v2/acquisition/requests/{request_id}/evaluate")
    assert evaluated.status_code == 200
    assert evaluated.get_json()["candidates"][0]["decision"]["can_force"] is True

    first = client.post(
        f"/api/library/v2/acquisition/requests/{request_id}/grab",
        json={
            "candidate_id": candidate.id,
            "force": True,
            "download_url": "https://attacker.invalid/ignored",
        },
    )
    second = client.post(
        f"/api/library/v2/acquisition/requests/{request_id}/grab",
        json={"candidate_id": candidate.id, "force": True},
    )

    assert first.status_code == 202
    first_data = first.get_json()
    assert first_data["submission_status"] == "queued"
    assert first_data["grab"]["status"] == "queued"
    assert second.status_code == 200
    assert second.get_json()["created"] is False
    assert submitter.calls == 1
    assert len(submitter.monitored) == 1
    assert "secret-client-job-id" not in str(first_data)
    assert "ssc1-private-token" not in str(first_data)
    assert "attacker.invalid" not in str(first_data)
    assert "external_job_id" not in str(first_data)
    assert "output_path" not in first_data["grab"]
    assert first_data["grab"]["has_output_path"] is False

    download_id = first_data["grab"]["download_id"]
    recovered = client.get(
        f"/api/library/v2/acquisition/grabs/{download_id}").get_json()
    assert recovered["grab"] == first_data["grab"]
    history = client.get(
        f"/api/library/v2/acquisition/requests/{request_id}/history"
    ).get_json()
    assert [event["event_type"] for event in history["events"]] == [
        "request_created",
        "candidates_evaluated",
        "force_grab",
        "grab_prepared",
        # review 5 W2-WC-1: the submission-started journal entry is written
        # now (it used to fail and roll back every time)
        "grab_submission_started",
        "grab_submitted",
    ]


def test_wanted_materialize_endpoint_is_shadow_only_and_idempotent(api):
    client, db, ids = api
    with closing(db._get_connection()) as conn:
        from core.library2.wanted import recompute_wanted
        conn.execute("DELETE FROM lib2_track_files WHERE track_id=?", (ids["album_track"],))
        conn.execute(
            """INSERT INTO lib2_monitor_rules(
                   entity_type, entity_id, profile_id, monitored, provenance)
               VALUES('track', ?, 1, 1, 'user_explicit')
               ON CONFLICT(entity_type, entity_id, profile_id) DO UPDATE SET
                   monitored=1, provenance='user_explicit'""",
            (ids["album_track"],),
        )
        recompute_wanted(conn, profile_id=1, track_ids=[ids["album_track"]])
        # Fixture rows were inserted after schema ensure; backfill their shadow
        # recording/edition rows now, as production importer does.
        from core.library2.editions import backfill_editions
        backfill_editions(conn.cursor())
        conn.commit()

    first = client.post(
        "/api/library/v2/acquisition/wanted/materialize",
        json={"track_ids": [ids["album_track"]]},
    ).get_json()
    second = client.post(
        "/api/library/v2/acquisition/wanted/materialize",
        json={"track_ids": [ids["album_track"]]},
    ).get_json()

    assert first["success"] is True and first["shadow"] is True
    assert len(first["requests"]) == 1
    assert first["requests"][0]["created"] is True
    assert second["requests"][0]["created"] is False
    assert first["requests"][0]["request"]["id"] == second["requests"][0]["request"]["id"]


def test_wanted_projection_status_endpoint_reports_cutover_readiness(api):
    client, db, _ids = api
    body = client.get("/api/library/v2/wanted-projection/status").get_json()
    assert body["success"] is True
    assert body["consumer_ready"] is False
    assert body["missing"] == body["tracks"]

    with _conn(db) as conn:
        from core.library2.wanted import recompute_wanted
        recompute_wanted(conn)
        conn.commit()
    body = client.get("/api/library/v2/wanted-projection/status").get_json()
    assert body["consumer_ready"] is True
    assert body["projection_version"] >= 1
    assert body["missing"] == 0 and body["stale"] == 0


def test_monitor_album_mirrors_with_active_profile(api):
    client, db, ids = api
    resp = client.post(f"/api/library/v2/albums/{ids['ep']}/monitor",
                       json={"monitored": True}).get_json()
    assert resp["success"] is True
    with _conn(db) as conn:
        assert conn.execute("SELECT monitored FROM lib2_albums WHERE id=?",
                            (ids["ep"],)).fetchone()[0] == 1
        assert conn.execute("SELECT monitored FROM lib2_tracks WHERE id=?",
                            (ids["ep_track"],)).fetchone()[0] == 1
    # The wishlist mirror carries the admin profile (the only profile that
    # may write to Library v2 per ADR-01) and the track's quality profile.
    assert db.wishlist_adds, "monitoring a fileless track must queue it"
    assert all(a["profile_id"] == 1 for a in db.wishlist_adds)
    assert all(a["quality_profile_id"] == 1 for a in db.wishlist_adds)


def test_track_and_release_clicks_lift_the_ignore_profile_assignment_does_not(api):
    """Audit P1-11: a user's click on a track or a release asks for exactly
    those tracks and may clear a Wishlist ignore (user_initiated=True); the
    profile assignment and scheduled jobs must respect the ignore-list."""
    client, db, ids = api
    resp = client.post(f"/api/library/v2/tracks/{ids['ep_track']}/monitor",
                       json={"monitored": True}).get_json()
    assert resp["success"] is True
    assert db.wishlist_adds and all(a["user_initiated"] for a in db.wishlist_adds)

    db.wishlist_adds.clear()
    resp = client.post(f"/api/library/v2/albums/{ids['ep']}/monitor",
                       json={"monitored": True}).get_json()
    assert resp["success"] is True
    assert db.wishlist_adds and all(a["user_initiated"] for a in db.wishlist_adds)

    db.wishlist_adds.clear()
    resp = client.post(
        f"/api/library/v2/artists/{ids['artist']}/quality-profile",
        json={"quality_profile_id": 2, "monitor_existing": True},
    ).get_json()
    assert resp["success"] is True
    assert db.wishlist_adds and not any(a["user_initiated"] for a in db.wishlist_adds)


def test_album_toggle_sets_every_track_also_hand_set_ones(api):
    """A release (un)monitor sets all its tracks -- a toggle per track would
    flip exactly the hand-set ones. Production: a Wishlist clear had turned
    an album's tracks off one by one, and no album click switched them back."""
    client, db, ids = api

    def track_state():
        with _conn(db) as conn:
            return (conn.execute("SELECT monitored FROM lib2_tracks WHERE id=?",
                                 (ids["ep_track"],)).fetchone()[0],
                    conn.execute("SELECT wanted FROM lib2_wanted_tracks WHERE track_id=?",
                                 (ids["ep_track"],)).fetchone()[0])

    assert client.post(f"/api/library/v2/tracks/{ids['ep_track']}/monitor",
                       json={"monitored": False}).get_json()["success"] is True
    assert client.post(f"/api/library/v2/albums/{ids['ep']}/monitor",
                       json={"monitored": True}).get_json()["success"] is True
    assert track_state() == (1, 1)

    # By hand inside a monitored release: only that track changes...
    client.post(f"/api/library/v2/tracks/{ids['ep_track']}/monitor", json={"monitored": False})
    assert track_state() == (0, 0)
    # ...and unmonitoring the release keeps it off instead of flipping it back.
    db.wishlist_removes.clear()
    assert client.post(f"/api/library/v2/albums/{ids['ep']}/monitor",
                       json={"monitored": False}).get_json()["success"] is True
    assert track_state() == (0, 0)

    client.post(f"/api/library/v2/tracks/{ids['ep_track']}/monitor", json={"monitored": True})
    db.wishlist_removes.clear()
    client.post(f"/api/library/v2/albums/{ids['ep']}/monitor", json={"monitored": False})
    assert track_state() == (0, 0)
    assert any(r["id"] == "sp-t2" for r in db.wishlist_removes)


def test_album_cascade_still_projects_ruleless_tracks(api):
    """Without per-track intent every child follows the album toggle."""
    client, db, ids = api
    assert client.post(f"/api/library/v2/albums/{ids['views']}/monitor",
                       json={"monitored": True}).get_json()["success"] is True
    with _conn(db) as conn:
        assert conn.execute("SELECT monitored FROM lib2_tracks WHERE id=?",
                            (ids["album_track"],)).fetchone()[0] == 1
    resp = client.post(f"/api/library/v2/albums/{ids['views']}/monitor",
                       json={"monitored": False}).get_json()
    assert resp["success"] is True
    with _conn(db) as conn:
        assert conn.execute("SELECT monitored FROM lib2_tracks WHERE id=?",
                            (ids["album_track"],)).fetchone()[0] == 0


def test_bulk_unwish_never_touches_an_album_the_artist_only_guests_on(api):
    """third #1062 review G07-2: "Remove everything from Wishlist" on artist X
    wrote an unmonitor rule on Artist Y's album X guests on, and Add all
    wanted whole compilations. 3.6.1's watchlist acted on X's own releases"""
    import time
    from core.library2.artist_aliases import artist_fronted_album_ids
    client, db, ids = api
    with _conn(db) as conn:
        other = conn.execute("INSERT INTO lib2_artists(name) VALUES('Artist Y')").lastrowid
        their_album = conn.execute(
            "INSERT INTO lib2_albums(primary_artist_id, title, album_type, monitored) "
            "VALUES(?, 'Y Album', 'album', 1)", (other,)).lastrowid
        conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id, role) VALUES(?, ?, 'primary')",
                     (their_album, other))
        conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id, role) VALUES(?, ?, 'featured')",
                     (their_album, ids["artist"]))
        guest_track = conn.execute(
            "INSERT INTO lib2_tracks(album_id, title, track_number, monitored) VALUES(?, 'Feat', 1, 1)",
            (their_album,)).lastrowid
        conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES(?, ?, 'featured', 1)",
                     (guest_track, ids["artist"]))
        conn.commit()
        assert their_album not in artist_fronted_album_ids(conn, ids["artist"])
        assert ids["views"] in artist_fronted_album_ids(conn, ids["artist"])

    started = client.post(f"/api/library/v2/artists/{ids['artist']}/releases/monitor",
                          json={"scope": "all", "monitored": False}).get_json()
    for _ in _patience():
        if not client.get("/api/library/v2/jobs/status",
                          query_string={"job_id": started["job_id"]}).get_json()["running"]:
            break
        time.sleep(0.01)
    with _conn(db) as conn:
        assert conn.execute("SELECT monitored FROM lib2_albums WHERE id=?", (their_album,)).fetchone()[0] == 1
        assert not conn.execute("SELECT 1 FROM lib2_monitor_rules WHERE entity_type='album' "
                                "AND entity_id=?", (their_album,)).fetchone()


def test_bulk_monitor_updates_rules_projection_and_sets_hand_set_tracks(api):
    import time

    client, db, ids = api
    client.post(
        f"/api/library/v2/tracks/{ids['ep_track']}/monitor",
        json={"monitored": True},
    )
    response = client.post(
        f"/api/library/v2/artists/{ids['artist']}/releases/monitor",
        json={"scope": "all", "monitored": False},
    )
    assert response.status_code == 200
    started = response.get_json()
    assert started["job_id"]
    for _ in _patience():
        status = client.get(
            "/api/library/v2/jobs/status",
            query_string={"job_id": started["job_id"]},
        ).get_json()
        if not status["running"]:
            break
        time.sleep(0.01)
    assert status["running"] is False and status["error"] is None
    assert status["job_id"] == started["job_id"]
    assert any(job["job_id"] == started["job_id"] for job in status["jobs"])
    assert client.get(
        "/api/library/v2/jobs/status",
        query_string={"job_id": "unknown"},
    ).status_code == 404

    with _conn(db) as conn:
        explicit = conn.execute(
            "SELECT wanted, reason FROM lib2_wanted_tracks WHERE track_id=?",
            (ids["ep_track"],),
        ).fetchone()
        cascaded = conn.execute(
            "SELECT wanted, reason FROM lib2_wanted_tracks WHERE track_id=?",
            (ids["album_track"],),
        ).fetchone()
        album_rules = conn.execute(
            "SELECT COUNT(*) FROM lib2_monitor_rules "
            "WHERE entity_type='album' AND provenance='user_explicit'"
        ).fetchone()[0]
    assert dict(explicit) == {"wanted": 0, "reason": "track_rule:cascade"}
    assert dict(cascaded) == {"wanted": 0, "reason": "track_rule:cascade"}
    assert album_rules == 3


def test_bulk_monitor_album_allowlist_excludes_hidden_releases(api):
    import time

    client, db, ids = api
    response = client.post(
        f"/api/library/v2/artists/{ids['artist']}/releases/monitor",
        json={
            "scope": "all",
            "monitored": True,
            "album_ids": [ids["views"]],
        },
    )
    assert response.status_code == 200
    job_id = response.get_json()["job_id"]
    for _ in _patience():
        status = client.get(
            "/api/library/v2/jobs/status",
            query_string={"job_id": job_id},
        ).get_json()
        if not status["running"]:
            break
        time.sleep(0.01)
    assert status["error"] is None
    assert status["result"]["albums"] == 1

    with _conn(db) as conn:
        rows = {
            row["id"]: row["monitored"]
            for row in conn.execute(
                "SELECT id, monitored FROM lib2_albums WHERE id IN (?,?,?)",
                (ids["views"], ids["ep"], ids["single"]),
            )
        }
    assert rows == {ids["views"]: 1, ids["ep"]: 0, ids["single"]: 0}


def test_artist_actions_include_linked_alias_releases(api, monkeypatch):
    client, db, ids = api
    with _conn(db) as conn:
        alias_id = conn.execute(
            "INSERT INTO lib2_artists(name) VALUES('Linked Alias')"
        ).lastrowid
        alias_album = conn.execute(
            "INSERT INTO lib2_albums(primary_artist_id, title, album_type, monitored) "
            "VALUES(?, 'Alias Single', 'single', 1)", (alias_id,),
        ).lastrowid
        conn.execute(
            "INSERT INTO lib2_album_artists(album_id, artist_id) VALUES(?, ?)",
            (alias_album, alias_id),
        )
        alias_track = conn.execute(
            "INSERT INTO lib2_tracks(album_id, title, monitored, canonical_track_id) "
            "VALUES(?, 'Alias Duplicate', 1, ?)",
            (alias_album, ids["album_track"]),
        ).lastrowid
        conn.execute(
            "INSERT INTO lib2_track_artists(track_id, artist_id) VALUES(?, ?)",
            (alias_track, alias_id),
        )
        from core.library2.artist_aliases import link_artist_alias
        link_artist_alias(conn, alias_id, ids["artist"])
        conn.commit()

    preview = client.get(
        f"/api/library/v2/artists/{ids['artist']}/tag-preview"
    ).get_json()
    assert alias_track in {track["track_id"] for track in preview["tracks"]}

    duplicates = client.get(
        f"/api/library/v2/artists/{ids['artist']}/duplicates"
    ).get_json()
    assert alias_track in {
        pair["single"]["track_id"] for pair in duplicates["pairs"]
    }

    scanned = {}

    def fake_rescan(_db, *, album_ids=None, **_kwargs):
        scanned["album_ids"] = list(album_ids or [])
        return {"scanned": 0}

    monkeypatch.setattr(
        "core.library2.scan.rescan_files",
        fake_rescan,
    )
    refresh = client.post(
        f"/api/library/v2/artists/{ids['artist']}/refresh"
    ).get_json()
    assert refresh["success"] is True
    assert _wait_for_job(client, refresh["job_id"])["error"] is None
    assert alias_album in scanned["album_ids"]

    response = client.post(
        f"/api/library/v2/artists/{ids['artist']}/releases/monitor",
        json={"scope": "all", "monitored": False},
    )
    job_id = response.get_json()["job_id"]
    for _ in _patience():
        status = client.get(
            "/api/library/v2/jobs/status", query_string={"job_id": job_id},
        ).get_json()
        if not status["running"]:
            break
        time.sleep(0.01)
    assert status["error"] is None
    with _conn(db) as conn:
        assert conn.execute(
            "SELECT monitored FROM lib2_albums WHERE id=?", (alias_album,),
        ).fetchone()[0] == 0


def test_bulk_monitor_rejects_invalid_album_allowlist(api):
    client, _db, ids = api
    response = client.post(
        f"/api/library/v2/artists/{ids['artist']}/releases/monitor",
        json={"scope": "all", "monitored": True, "album_ids": [True]},
    )
    assert response.status_code == 400
    assert "positive integers" in response.get_json()["error"]


def test_monitor_actions_record_provenance(api):
    client, db, ids = api
    client.post(f"/api/library/v2/albums/{ids['ep']}/monitor",
                json={"monitored": True})
    client.post(f"/api/library/v2/tracks/{ids['ep_track']}/monitor",
                json={"monitored": True})
    client.post(f"/api/library/v2/artists/{ids['artist']}/monitor",
                json={"monitored": True})
    with _conn(db) as conn:
        rows = {(r["entity_type"], r["entity_id"]): r["provenance"]
                for r in conn.execute(
                    "SELECT entity_type, entity_id, provenance FROM lib2_monitor_rules")}
    assert rows[("track", ids["ep_track"])] == "user_explicit"
    assert rows[("album", ids["ep"])] == "user_explicit"
    assert rows[("artist", ids["artist"])] == "user_explicit"


def test_profile_assign_respects_explicit_track_unmonitor(api):
    """The monitor_existing opt-in is a bulk cascade — it must not overturn a
    track the user explicitly unmonitored."""
    client, db, ids = api
    # Explicit user decision: this track stays off.
    assert client.post(f"/api/library/v2/tracks/{ids['ep_track']}/monitor",
                       json={"monitored": False}).get_json()["success"] is True
    resp = client.post(
        f"/api/library/v2/artists/{ids['artist']}/quality-profile",
        json={"quality_profile_id": 2, "monitor_existing": True},
    ).get_json()
    assert resp["success"] is True
    with _conn(db) as conn:
        assert conn.execute("SELECT monitored FROM lib2_tracks WHERE id=?",
                            (ids["ep_track"],)).fetchone()[0] == 0
        assert conn.execute("SELECT monitored FROM lib2_tracks WHERE id=?",
                            (ids["album_track"],)).fetchone()[0] == 1


def test_profile_assign_does_not_touch_monitoring_by_default(api):
    """Audit P1-15: assigning a quality profile is a quality decision, not a
    wanted-action. Without the explicit opt-in it must neither flip monitored
    flags nor queue wishlist adds — a deliberately unmonitored track must not
    get re-downloaded because the user changed a profile."""
    client, db, ids = api
    resp = client.post(
        f"/api/library/v2/artists/{ids['artist']}/quality-profile",
        json={"quality_profile_id": 2},  # upgrade policy, but no opt-in
    ).get_json()
    assert resp["success"] is True
    assert resp["auto_monitored"] == 0 and resp["mirrored"] == 0
    with _conn(db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM lib2_tracks WHERE monitored=1").fetchone()[0] == 0
    assert db.wishlist_adds == []


def test_profile_assign_refreshes_an_existing_wishlist_payload(api):
    client, db, ids = api
    track = ids["ep_track"]
    client.post(
        f"/api/library/v2/tracks/{track}/monitor", json={"monitored": True})
    with _conn(db) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS wishlist_tracks(
                   id INTEGER PRIMARY KEY AUTOINCREMENT, spotify_track_id TEXT,
                   source_type TEXT, source_info TEXT, profile_id INTEGER,
                   quality_profile_id INTEGER)""")
        conn.execute(
            "INSERT INTO wishlist_tracks(spotify_track_id, source_type, source_info, "
            "profile_id, quality_profile_id) VALUES('sp-t2', 'album', ?, 1, 1)",
            (f'{{"source":"library_v2","lib2_track_id":{track}}}',),
        )
        conn.commit()
    db.wishlist_adds.clear()

    response = client.post(
        f"/api/library/v2/tracks/{track}/quality-profile",
        json={"quality_profile_id": 2},
    ).get_json()

    assert response["success"] is True
    assert db.wishlist_adds[-1]["quality_profile_id"] == 2


def test_profile_assign_preserves_explicit_children_and_can_restore_inheritance(api):
    """§52.2: parent changes refresh inherited projections only; a child can
    later clear its override and immediately follow the parent again."""
    client, db, ids = api
    track_url = f"/api/library/v2/tracks/{ids['album_track']}/quality-profile"
    artist_url = f"/api/library/v2/artists/{ids['artist']}/quality-profile"

    track_response = client.post(track_url, json={"quality_profile_id": 2})
    assert track_response.status_code == 200
    assert track_response.get_json()["quality_profile_source"] == "track"

    artist_response = client.post(artist_url, json={"quality_profile_id": 1})
    assert artist_response.status_code == 200
    with _conn(db) as conn:
        explicit = conn.execute(
            "SELECT quality_profile_id, quality_profile_explicit "
            "FROM lib2_tracks WHERE id=?",
            (ids["album_track"],),
        ).fetchone()
    assert tuple(explicit) == (2, 1)

    inherited_response = client.post(track_url, json={"inherit": True})
    assert inherited_response.status_code == 200
    inherited = inherited_response.get_json()
    assert inherited["quality_profile_id"] == 1
    assert inherited["quality_profile_source"] == "artist"
    assert inherited["quality_profile_explicit"] is False
    with _conn(db) as conn:
        stored = conn.execute(
            "SELECT quality_profile_id, quality_profile_explicit "
            "FROM lib2_tracks WHERE id=?",
            (ids["album_track"],),
        ).fetchone()
    assert tuple(stored) == (1, 0)


def test_profile_assign_skips_consolidated_duplicates(api):
    """With the explicit monitor-existing opt-in, an upgrade-policy profile
    monitors the artist's tracks — but not a consolidated-away duplicate (no
    file, canonical partner owns the file)."""
    client, db, ids = api
    resp = client.post(
        f"/api/library/v2/artists/{ids['artist']}/quality-profile",
        json={"quality_profile_id": 2, "monitor_existing": True},  # seeded 'until_cutoff' profile
    ).get_json()
    assert resp["success"] is True
    with _conn(db) as conn:
        monitored = {r["id"]: r["monitored"] for r in conn.execute(
            "SELECT id, monitored FROM lib2_tracks")}
    assert monitored[ids["album_track"]] == 1
    assert monitored[ids["ep_track"]] == 1
    assert monitored[ids["single_track"]] == 0, (
        "the consolidated single variant must not be re-wanted")
    queued = {a["id"] for a in db.wishlist_adds}
    from core.library2.stable_ids import ensure_track_stable_id
    with _conn(db) as conn:
        single_stable = ensure_track_stable_id(conn, ids["single_track"])
    assert f"lib2-track:{single_stable}" not in queued


def test_delete_artist_removes_rows_mirrors_and_artwork(api):
    client, db, ids = api
    # Cached artwork that must disappear with the entity.
    from core.library2.artwork import artwork_file, thumb_file
    art = artwork_file(db, "artist", ids["artist"])
    art.write_bytes(b"jpg")
    thumb = thumb_file(db, "album", ids["views"])
    thumb.write_bytes(b"jpg")

    resp = client.delete(f"/api/library/v2/artists/{ids['artist']}").get_json()
    assert resp["success"] is True
    with _conn(db) as conn:
        for table in ("lib2_artists", "lib2_albums", "lib2_tracks", "lib2_track_files"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    # Wishlist withdrawals went out for the artist's tracks; watchlist too.
    assert db.wishlist_removes
    assert db.watchlist_removes and db.watchlist_removes[0]["ext_id"] == "sp-drake"
    assert not art.exists()
    assert not thumb.exists()


def _seed_other_profiles_intent(db, ids, profile_id=3):
    with _conn(db) as conn:
        conn.execute(
            "INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id, monitored, "
            "provenance) VALUES('artist', ?, ?, 1, 'user_explicit')", (ids["artist"], profile_id))
        conn.execute(
            "INSERT INTO lib2_wanted_tracks(profile_id, track_id, wanted, reason, "
            "projection_version) VALUES(?, ?, 1, 'track_rule:user_explicit', 1)",
            (profile_id, ids["ep_track"]))
        conn.commit()


def test_delete_artist_withdraws_every_profiles_wish_and_watch(api):
    """profile 3 watches the artist and wished for one of its tracks. the
    admin deletes the artist: the delete drops every profile's wanted rows,
    so the withdrawals go out for profile 3 too, not only for the profile
    that clicked. before, profile 3's wishlist kept searching for the track
    and its watchlist kept finding new releases of a deleted artist."""
    client, db, ids = api
    _seed_other_profiles_intent(db, ids)

    resp = client.delete(f"/api/library/v2/artists/{ids['artist']}").get_json()

    assert resp["success"] is True
    assert {r["profile_id"] for r in db.wishlist_removes} == {1, 3}
    assert {r["profile_id"] for r in db.watchlist_removes} == {1, 3}


def test_delete_album_withdraws_every_profiles_wish(api):
    client, db, ids = api
    _seed_other_profiles_intent(db, ids)

    resp = client.delete(f"/api/library/v2/albums/{ids['ep']}").get_json()

    assert resp["success"] is True
    assert {r["profile_id"] for r in db.wishlist_removes} == {1, 3}
    # an album delete leaves the artist on everyone's watchlist
    assert db.watchlist_removes == []


def test_deleting_a_listed_album_keeps_it_on_the_discography(api):
    """#2012: removing an album the provider lists took it off the artist's
    discography too, so "3 of 3" became "2 of 2". as in lidarr it stays
    listed, not owned and not wanted; one no provider lists is deleted"""
    client, db, ids = api
    with _conn(db) as conn:
        conn.execute("UPDATE lib2_albums SET spotify_id='sp-views' WHERE id=?", (ids["views"],))
        conn.execute("UPDATE lib2_albums SET spotify_id=NULL, musicbrainz_id=NULL, external_ids='{}'"
                     " WHERE id=?", (ids["ep"],))
        conn.commit()

    assert client.delete(f"/api/library/v2/albums/{ids['views']}").get_json()["success"] is True
    assert client.delete(f"/api/library/v2/albums/{ids['ep']}").get_json()["success"] is True

    with _conn(db) as conn:
        views = conn.execute("SELECT origin, monitored FROM lib2_albums WHERE id=?", (ids["views"],)).fetchone()
        assert views is not None and views["origin"] == "discography" and views["monitored"] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
            " WHERE t.album_id=?", (ids["views"],)).fetchone()[0] == 0
        rule = conn.execute("SELECT monitored, provenance FROM lib2_monitor_rules WHERE entity_type='album'"
                            " AND entity_id=? AND profile_id=1", (ids["views"],)).fetchone()
        assert rule is not None and rule["monitored"] == 0 and rule["provenance"] == "user_explicit"
        assert conn.execute("SELECT 1 FROM lib2_albums WHERE id=?", (ids["ep"],)).fetchone() is None


def test_delete_featured_artist_keeps_owner_album(api):
    """Audit P0-01: deleting an artist who is merely featured on another
    artist's album must NOT delete that album — only the credit rows."""
    client, db, ids = api
    with _conn(db) as conn:
        cur = conn.execute(
            "INSERT INTO lib2_artists(name, spotify_id) VALUES('Wizkid','sp-wizkid')")
        wizkid = cur.lastrowid
        conn.execute(
            "INSERT INTO lib2_album_artists(album_id, artist_id, role) VALUES(?,?,'featured')",
            (ids["views"], wizkid))
        conn.execute(
            "INSERT INTO lib2_track_artists(track_id, artist_id, role) VALUES(?,?,'featured')",
            (ids["album_track"], wizkid))
        conn.commit()

    # Preview shows the real blast radius: nothing owned, one detachment.
    preview = client.get(f"/api/library/v2/artists/{wizkid}/delete-preview").get_json()
    assert preview["success"] is True
    assert preview["albums"] == 0 and preview["tracks"] == 0
    assert preview["detached_albums"] == 1

    resp = client.delete(f"/api/library/v2/artists/{wizkid}").get_json()
    assert resp["success"] is True
    assert resp["albums"] == 0 and resp["detached_albums"] == 1

    with _conn(db) as conn:
        # Drake's album, tracks and file links all survive.
        assert conn.execute("SELECT COUNT(*) FROM lib2_albums WHERE id=?",
                            (ids["views"],)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM lib2_tracks WHERE album_id=?",
                            (ids["views"],)).fetchone()[0] > 0
        assert conn.execute("SELECT COUNT(*) FROM lib2_track_files WHERE track_id=?",
                            (ids["album_track"],)).fetchone()[0] == 1
        # Only the credit rows are gone.
        assert conn.execute("SELECT COUNT(*) FROM lib2_album_artists WHERE artist_id=?",
                            (wizkid,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM lib2_track_artists WHERE artist_id=?",
                            (wizkid,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM lib2_artists WHERE id=?",
                            (wizkid,)).fetchone()[0] == 0
    # No wishlist withdrawals for the surviving album's tracks.
    assert not db.wishlist_removes


# --- §40 alias registry -------------------------------------------------------

def _new_artist(db, name: str) -> int:
    with _conn(db) as conn:
        cur = conn.execute("INSERT INTO lib2_artists(name) VALUES(?)", (name,))
        conn.commit()
        return cur.lastrowid


def test_link_alias_happy_path_and_aliases_endpoint(api):
    client, db, ids = api
    alias_id = _new_artist(db, "Drake (Alias)")

    resp = client.post(
        f"/api/library/v2/artists/{alias_id}/link-alias",
        json={"alias_of": ids["artist"]},
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert body["canonical_artist_id"] == ids["artist"]

    listing = client.get(f"/api/library/v2/artists/{ids['artist']}/aliases").get_json()
    assert listing["success"] is True
    assert listing["canonical_artist_id"] == ids["artist"]
    member_ids = {m["id"] for m in listing["aliases"]}
    assert member_ids == {ids["artist"], alias_id}

    # Same result whether queried from the alias id or the canonical id.
    listing_via_alias = client.get(f"/api/library/v2/artists/{alias_id}/aliases").get_json()
    assert listing_via_alias == listing


def test_link_alias_rejects_self_chain_and_unknown_ids(api):
    client, db, ids = api
    alias_id = _new_artist(db, "Drake (Alias)")

    resp = client.post(
        f"/api/library/v2/artists/{ids['artist']}/link-alias",
        json={"alias_of": ids["artist"]},
    )
    assert resp.status_code == 400

    resp = client.post(
        f"/api/library/v2/artists/{alias_id}/link-alias",
        json={"alias_of": 999999},
    )
    assert resp.status_code == 404

    resp = client.post(
        "/api/library/v2/artists/999999/link-alias",
        json={"alias_of": ids["artist"]},
    )
    assert resp.status_code == 404

    resp = client.post(
        f"/api/library/v2/artists/{alias_id}/link-alias",
        json={"alias_of": "nope"},
    )
    assert resp.status_code == 400
    assert "integer" in resp.get_json()["error"]

    # No chains: link alias_id under artist, then try linking a third row
    # onto the now-non-canonical alias_id.
    client.post(f"/api/library/v2/artists/{alias_id}/link-alias",
                json={"alias_of": ids["artist"]})
    third_id = _new_artist(db, "Third")
    resp = client.post(
        f"/api/library/v2/artists/{third_id}/link-alias",
        json={"alias_of": alias_id},
    )
    assert resp.status_code == 400


def test_unlink_alias_detaches_one_row_only(api):
    client, db, ids = api
    alias_1 = _new_artist(db, "Alias 1")
    alias_2 = _new_artist(db, "Alias 2")
    client.post(f"/api/library/v2/artists/{alias_1}/link-alias",
                json={"alias_of": ids["artist"]})
    client.post(f"/api/library/v2/artists/{alias_2}/link-alias",
                json={"alias_of": ids["artist"]})

    resp = client.delete(f"/api/library/v2/artists/{alias_1}/link-alias")
    assert resp.status_code == 200
    assert resp.get_json()["success"] is True

    listing = client.get(f"/api/library/v2/artists/{ids['artist']}/aliases").get_json()
    member_ids = {m["id"] for m in listing["aliases"]}
    assert member_ids == {ids["artist"], alias_2}


def test_an_unlinked_artist_is_not_linked_again_by_itself(api):
    # the next look through the names put back every link a person took off (#2974)
    from core.library2.artist_merges import kept_apart
    from core.library2.dedup_repair import _link_alias_named_twins
    client, db, ids = api
    alias_id = _new_artist(db, "Aubrey Graham")
    with _conn(db) as conn:
        conn.execute("UPDATE lib2_artists SET musicbrainz_id='mb-drake', aliases='[\"Drake\", \"Aubrey Graham\"]', "
                     "name_key='drake' WHERE id=?", (ids["artist"],))
        conn.execute("UPDATE lib2_artists SET name_key='aubrey graham' WHERE id=?", (alias_id,))
        _link_alias_named_twins(conn, {})
        linked = conn.execute("SELECT canonical_artist_id FROM lib2_artists WHERE id=?", (alias_id,)).fetchone()[0]
        assert linked == ids["artist"]
        conn.commit()

    assert client.delete(f"/api/library/v2/artists/{alias_id}/link-alias").status_code == 200
    with _conn(db) as conn:
        assert kept_apart(conn, alias_id, ids["artist"])
        _link_alias_named_twins(conn, {})
        assert conn.execute("SELECT canonical_artist_id FROM lib2_artists WHERE id=?", (alias_id,)).fetchone()[0] is None

    # linked by hand after all: that is the newer word
    assert client.post(f"/api/library/v2/artists/{alias_id}/link-alias",
                       json={"alias_of": ids["artist"]}).status_code == 200
    with _conn(db) as conn:
        assert not kept_apart(conn, alias_id, ids["artist"])


def test_unlink_alias_unknown_artist_is_404(api):
    client, _db, _ids = api
    resp = client.delete("/api/library/v2/artists/999999/link-alias")
    assert resp.status_code == 404


def test_aliases_endpoint_unknown_artist_is_404(api):
    client, _db, _ids = api
    resp = client.get("/api/library/v2/artists/999999/aliases")
    assert resp.status_code == 404


def test_deleting_canonical_artist_unlinks_its_aliases(api):
    """§40/§24.7: deleting a canonical row must not leave alias rows pointing
    at a now-deleted artist — they become standalone again."""
    client, db, ids = api
    alias_id = _new_artist(db, "Drake (Alias)")
    client.post(f"/api/library/v2/artists/{alias_id}/link-alias",
                json={"alias_of": ids["artist"]})

    resp = client.delete(f"/api/library/v2/artists/{ids['artist']}")
    assert resp.get_json()["success"] is True

    with _conn(db) as conn:
        row = conn.execute(
            "SELECT canonical_artist_id FROM lib2_artists WHERE id=?", (alias_id,)
        ).fetchone()
    assert row["canonical_artist_id"] is None


def test_list_artists_hides_alias_rows_via_api(api):
    client, db, ids = api
    alias_id = _new_artist(db, "Drake (Alias)")
    client.post(f"/api/library/v2/artists/{alias_id}/link-alias",
                json={"alias_of": ids["artist"]})

    listing = client.get("/api/library/v2/artists").get_json()
    listed_ids = {a["id"] for a in listing["artists"]}
    assert ids["artist"] in listed_ids
    assert alias_id not in listed_ids


def test_get_artist_merges_alias_albums_via_api(api):
    client, db, ids = api
    alias_id = _new_artist(db, "Drake (Alias)")
    with _conn(db) as conn:
        cur = conn.execute(
            "INSERT INTO lib2_albums(primary_artist_id, title, album_type) "
            "VALUES(?, 'Alias-Only Album', 'album')", (alias_id,))
        alias_album = cur.lastrowid
        conn.execute(
            "INSERT INTO lib2_album_artists(album_id, artist_id) VALUES(?,?)",
            (alias_album, alias_id))
        conn.commit()
    client.post(f"/api/library/v2/artists/{alias_id}/link-alias",
                json={"alias_of": ids["artist"]})

    detail = client.get(f"/api/library/v2/artists/{ids['artist']}").get_json()
    titles = {a["title"] for a in detail["artist"]["albums"]}
    assert "Views" in titles
    assert "Alias-Only Album" in titles


def test_artist_delete_preview_for_primary_artist(api):
    client, _db, ids = api
    preview = client.get(f"/api/library/v2/artists/{ids['artist']}/delete-preview").get_json()
    assert preview["success"] is True
    assert preview["albums"] == 3 and preview["tracks"] == 3
    assert preview["file_links"] == 1 and preview["detached_albums"] == 0
    missing = client.get("/api/library/v2/artists/999999/delete-preview")
    assert missing.status_code == 404


def test_a_media_server_artist_is_said_to_come_back_on_the_next_sync(api):
    """3.6.1 told you a media-server artist comes back on the next scan; the
    preview says it before the delete, and the delete's answer says it too"""
    client, db, ids = api
    quiet = client.get(f"/api/library/v2/artists/{ids['artist']}/delete-preview").get_json()
    assert quiet["returns_on_rescan"] is False and quiet["media_servers"] == []

    conn = _conn(db)
    conn.executemany(
        "INSERT INTO lib2_media_server_mappings (entity_type, entity_id, server_source,"
        " server_id, match_status) VALUES ('artist', ?, ?, ?, 'recognized')",
        [(ids["artist"], "plex", "p1"), (ids["artist"], "jellyfin", "j1")])
    conn.commit()
    conn.close()

    preview = client.get(f"/api/library/v2/artists/{ids['artist']}/delete-preview").get_json()
    assert preview["returns_on_rescan"] is True
    assert preview["media_servers"] == ["jellyfin", "plex"]
    deleted = client.delete(f"/api/library/v2/artists/{ids['artist']}").get_json()
    assert deleted["success"] is True and deleted["returns_on_rescan"] is True


def test_physical_file_delete_preview_is_separate_and_root_safe(api, tmp_path, monkeypatch):
    client, db, ids = api
    root = tmp_path / "music"
    root.mkdir()
    path = root / "one-dance.flac"
    path.write_bytes(b"audio")
    with _conn(db) as conn:
        conn.execute(
            "UPDATE lib2_track_files SET path=? WHERE track_id=?",
            (str(path), ids["album_track"]),
        )
        conn.commit()
    monkeypatch.setattr(
        "core.library2.file_delete._library_roots", lambda _config=None: [str(root)]
    )

    preview = client.get(
        f"/api/library/v2/albums/{ids['views']}/file-delete-preview"
    ).get_json()

    assert preview["success"] is True
    assert preview["deletable_count"] == 1
    assert preview["unsafe_count"] == 0
    assert preview["files"][0]["path"] == str(path)
    assert path.exists(), "preview must never mutate the filesystem"

    executed = client.post(
        f"/api/library/v2/albums/{ids['views']}/file-delete",
        json={"preview_token": preview["preview_token"]},
    ).get_json()
    assert executed["success"] is True
    assert executed["operation"]["status"] == "completed"
    assert executed["operation"]["mode"] == "quarantine"
    assert not path.exists()
    # restorable: the file waits in the deleted-files folder
    assert list((tmp_path / "Transfer" / ".deleted").rglob(path.name))
    with _conn(db) as conn:
        assert conn.execute(
            "SELECT file_state FROM lib2_track_files WHERE track_id=?",
            (ids["album_track"],),
        ).fetchone()[0] == "deleted"
        assert conn.execute(
            "SELECT 1 FROM lib2_albums WHERE id=?", (ids["views"],)
        ).fetchone()


def test_a_removed_file_reprojects_wanted_for_every_profile_tracking_the_song(
        api, tmp_path, monkeypatch):
    """found in the second #1062 review: a removal re-projected wanted only
    for the profile acting, so another profile that monitors the song never
    learned it was missing and its wishlist went stale"""
    client, db, ids = api
    path = tmp_path / "keep.flac"
    path.write_bytes(b"audio")
    with _conn(db) as conn:
        file_id = conn.execute(
            "UPDATE lib2_track_files SET path=? WHERE track_id=? RETURNING id",
            (str(path), ids["album_track"]),
        ).fetchone()[0]
        conn.execute("INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id,"
                     " monitored, provenance) VALUES('track', ?, 3, 1, 'user_explicit')",
                     (ids["album_track"],))
        conn.commit()
    seen = []
    import core.library2.wanted as wanted
    real = wanted.recompute_wanted_for_entity
    monkeypatch.setattr(wanted, "recompute_wanted_for_entity",
                        lambda conn, kind, eid, profile_id=1, **kw: seen.append(profile_id)
                        or real(conn, kind, eid, profile_id=profile_id, **kw))

    response = client.post(f"/api/library/v2/albums/{ids['views']}/file-remove",
                           json={"file_ids": [file_id]})

    assert response.status_code == 200
    assert {1, 3} <= set(seen)


def test_database_only_file_remove_keeps_disk_file_and_reprojects_wanted(api, tmp_path):
    client, db, ids = api
    path = tmp_path / "keep.flac"
    path.write_bytes(b"audio")
    with _conn(db) as conn:
        file_id = conn.execute(
            "UPDATE lib2_track_files SET path=? WHERE track_id=? RETURNING id",
            (str(path), ids["album_track"]),
        ).fetchone()[0]
        conn.commit()

    monitored = client.post(
        f"/api/library/v2/tracks/{ids['album_track']}/monitor",
        json={"monitored": True},
    )
    assert monitored.status_code == 200

    response = client.post(
        f"/api/library/v2/albums/{ids['views']}/file-remove",
        json={"file_ids": [file_id]},
    )

    assert response.status_code == 200
    operation = response.get_json()["operation"]
    assert operation["mode"] == "database_only"
    assert operation["actor_profile_id"] == 1
    assert path.exists()
    with _conn(db) as conn:
        assert conn.execute(
            "SELECT file_state FROM lib2_track_files WHERE id=?", (file_id,)
        ).fetchone()[0] == "deleted"
        assert conn.execute(
            "SELECT wanted FROM lib2_wanted_tracks WHERE track_id=? AND profile_id=1",
            (ids["album_track"],),
        ).fetchone()[0] == 1


def test_dont_download_again_unmonitors_what_was_removed(api, tmp_path):
    """The removal dialog's opt-out: without it a monitored track that loses its
    file is Wanted again (and re-downloaded); with it the track is unmonitored."""
    client, db, ids = api
    path = tmp_path / "keep.flac"
    path.write_bytes(b"audio")
    with _conn(db) as conn:
        file_id = conn.execute(
            "UPDATE lib2_track_files SET path=? WHERE track_id=? RETURNING id",
            (str(path), ids["album_track"]),
        ).fetchone()[0]
        conn.commit()
    client.post(f"/api/library/v2/tracks/{ids['album_track']}/monitor", json={"monitored": True})

    response = client.post(
        f"/api/library/v2/albums/{ids['views']}/file-remove",
        json={"file_ids": [file_id], "unmonitor": True},
    )

    assert response.status_code == 200
    with _conn(db) as conn:
        assert conn.execute(
            "SELECT wanted FROM lib2_wanted_tracks WHERE track_id=? AND profile_id=1",
            (ids["album_track"],),
        ).fetchone()[0] == 0
        assert tuple(conn.execute(
            "SELECT monitored, provenance FROM lib2_monitor_rules "
            "WHERE entity_type='track' AND entity_id=? AND profile_id=1",
            (ids["album_track"],),
        ).fetchone()) == (0, "user_explicit")


def test_track_files_endpoint_lists_every_owned_file_paginated(api):
    """C2: Manage Track Files "Files" tab — flat, paginated list of every
    physical file this artist owns, independent of the duplicates endpoint."""
    client, db, ids = api
    with _conn(db) as conn:
        conn.execute(
            "INSERT INTO lib2_track_files(track_id, path, format, bitrate) "
            "VALUES(?, '/m/ep-song.flac', 'flac', 900)", (ids["ep_track"],))
        conn.commit()

    resp = client.get(f"/api/library/v2/artists/{ids['artist']}/track-files").get_json()
    assert resp["success"] is True
    assert {f["path"] for f in resp["files"]} == {"/m/one-dance.flac", "/m/ep-song.flac"}
    assert resp["pagination"]["total_count"] == 2

    paged = client.get(
        f"/api/library/v2/artists/{ids['artist']}/track-files?limit=1&page=2"
    ).get_json()
    assert len(paged["files"]) == 1
    assert paged["pagination"] == {
        "page": 2, "limit": 1, "total_count": 2, "total_pages": 2,
        "has_prev": True, "has_next": False,
    }


def test_track_files_endpoint_404s_for_unknown_artist(api):
    client, _db, _ids = api
    resp = client.get("/api/library/v2/artists/999999/track-files")
    assert resp.status_code == 404


def test_play_queue_endpoint_is_credit_scoped(api):
    """The artist Play button's own endpoint: it follows track CREDITS, so a
    release the artist only guests on is queued too — the Files-tab endpoint
    above is scoped to albums whose primary artist is this one and drops it."""
    client, db, ids = api
    with _conn(db) as conn:
        host = conn.execute(
            "INSERT INTO lib2_artists(name) VALUES('Somebody Else')").lastrowid
        album = conn.execute(
            "INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'Their Record')",
            (host,)).lastrowid
        track = conn.execute(
            "INSERT INTO lib2_tracks(album_id, title, track_number) "
            "VALUES(?, 'Guest Spot', 1)", (album,)).lastrowid
        conn.execute(
            "INSERT INTO lib2_track_artists(track_id, artist_id, role, position) "
            "VALUES(?, ?, 'primary', 0)", (track, host))
        conn.execute(
            "INSERT INTO lib2_track_artists(track_id, artist_id, role, position) "
            "VALUES(?, ?, 'featured', 1)", (track, ids["artist"]))
        conn.execute(
            "INSERT INTO lib2_track_files(track_id, path, format) "
            "VALUES(?, '/m/guest-spot.flac', 'flac')", (track,))
        conn.commit()

    resp = client.get(f"/api/library/v2/artists/{ids['artist']}/play-queue").get_json()
    assert resp["success"] is True
    paths = {f["path"] for f in resp["files"]}
    assert "/m/guest-spot.flac" in paths
    guest_row = next(f for f in resp["files"] if f["path"] == "/m/guest-spot.flac")
    assert guest_row["artist_name"] == "Somebody Else"
    # ...and the Files tab still answers its own, narrower question.
    files = client.get(
        f"/api/library/v2/artists/{ids['artist']}/track-files").get_json()
    assert "/m/guest-spot.flac" not in {f["path"] for f in files["files"]}


def test_play_queue_endpoint_404s_for_unknown_artist(api):
    client, _db, _ids = api
    assert client.get("/api/library/v2/artists/999999/play-queue").status_code == 404


def test_play_queue_endpoint_rejects_a_bad_page(api):
    client, _db, ids = api
    assert client.get(
        f"/api/library/v2/artists/{ids['artist']}/play-queue?limit=9000"
    ).status_code == 400


def test_track_file_primary_endpoint_persists_manual_choice(api):
    client, db, ids = api
    with _conn(db) as conn:
        lossy_id = conn.execute(
            """INSERT INTO lib2_track_files(track_id, path, format, bitrate)
               VALUES(?, '/m/one-dance.mp3', 'mp3', 320)""",
            (ids["album_track"],),
        ).lastrowid
        conn.commit()

    response = client.post(
        f"/api/library/v2/tracks/{ids['album_track']}/files/{lossy_id}/primary"
    )

    assert response.status_code == 200
    with _conn(db) as conn:
        rows = conn.execute(
            """SELECT id, is_primary, primary_manual
                 FROM lib2_track_files WHERE track_id=? ORDER BY id""",
            (ids["album_track"],),
        ).fetchall()
    chosen = next(row for row in rows if row["id"] == lossy_id)
    assert (chosen["is_primary"], chosen["primary_manual"]) == (1, 1)
    assert sum(row["is_primary"] for row in rows) == 1


def _add_mp3_version(db, ids):
    with _conn(db) as conn:
        file_id = conn.execute(
            """INSERT INTO lib2_track_files(track_id, path, format, bitrate)
               VALUES(?, '/m/one-dance.mp3', 'mp3', 320)""",
            (ids["album_track"],),
        ).lastrowid
        conn.commit()
    return file_id


def test_track_versions_serialize_each_file_as_the_track(api):
    """The rows "2 versions" expands into: one per file, primary first, each
    carrying its own file, checks and profile verdict."""
    client, db, ids = api
    mp3_id = _add_mp3_version(db, ids)

    body = client.get(f"/api/library/v2/tracks/{ids['album_track']}/versions").get_json()

    versions = body["versions"]
    assert [v["id"] for v in versions] == [ids["album_track"]] * 2
    assert versions[0]["file"]["is_primary"] is True
    assert versions[1]["file"]["file_id"] == mp3_id
    assert versions[1]["file"]["format"] == "mp3"
    assert all("meets_profile" in v for v in versions)
    assert client.get("/api/library/v2/tracks/999999/versions").status_code == 404


def test_file_tags_read_and_edit_the_named_version(api, monkeypatch):
    client, db, ids = api
    mp3_id = _add_mp3_version(db, ids)
    read, written = [], []
    import core.library.file_tags as file_tags
    monkeypatch.setattr(file_tags, "read_embedded_tags",
                        lambda path: read.append(path) or {"available": False})
    kwargs = []
    # the tagging wave's per-field locks: the edit names its track and whether
    # it overrides a lock
    monkeypatch.setattr(file_tags, "write_embedded_tag",
                        lambda path, key, value, **kw: written.append(path) or kwargs.append(kw)
                        or {"success": True})
    track = ids["album_track"]

    client.get(f"/api/library/v2/tracks/{track}/file-tags?file_id={mp3_id}")
    client.post(f"/api/library/v2/tracks/{track}/file-tags/edit",
                json={"key": "title", "value": "x", "file_id": mp3_id})

    assert read[0].endswith("one-dance.mp3") and written[0].endswith("one-dance.mp3")
    assert kwargs[0] == {"override_lock": False, "track_id": track}
    # another track's file is not this track's version
    other = client.get(f"/api/library/v2/tracks/{ids['ep_track']}/file-tags?file_id={mp3_id}")
    assert other.get_json()["available"] is False
    assert client.get(f"/api/library/v2/tracks/{track}/file-tags?file_id=x").status_code == 400
    assert client.post(f"/api/library/v2/tracks/{track}/file-tags/edit",
                       json={"key": "title", "file_id": "1"}).status_code == 400


def test_file_delete_preview_and_delete_accept_a_file_ids_selection(
        api, tmp_path, monkeypatch):
    """C2 bulk-delete: a caller-selected subset of an artist's files goes
    through the same ADR-05 preview/execute contract, leaving files outside
    the selection untouched."""
    client, db, ids = api
    root = tmp_path / "music"
    root.mkdir()
    keep_path = root / "one-dance.flac"
    keep_path.write_bytes(b"audio")
    drop_path = root / "ep-song.flac"
    drop_path.write_bytes(b"audio2")
    with _conn(db) as conn:
        conn.execute(
            "UPDATE lib2_track_files SET path=? WHERE track_id=?",
            (str(keep_path), ids["album_track"]),
        )
        drop_file_id = conn.execute(
            "INSERT INTO lib2_track_files(track_id, path, format, bitrate) "
            "VALUES(?, ?, 'flac', 900)", (ids["ep_track"], str(drop_path)),
        ).lastrowid
        conn.commit()
    monkeypatch.setattr(
        "core.library2.file_delete._library_roots", lambda _config=None: [str(root)]
    )

    preview = client.get(
        f"/api/library/v2/artists/{ids['artist']}/file-delete-preview"
    ).get_json()
    assert preview["file_count"] == 2
    keep_file_id = next(
        item["file_ids"][0] for item in preview["files"] if item["path"] == str(keep_path))

    scoped_preview = client.get(
        f"/api/library/v2/artists/{ids['artist']}/file-delete-preview"
        f"?file_ids={keep_file_id}"
    ).get_json()
    assert scoped_preview["file_count"] == 1
    assert scoped_preview["files"][0]["path"] == str(keep_path)

    executed = client.post(
        f"/api/library/v2/artists/{ids['artist']}/file-delete",
        json={"preview_token": scoped_preview["preview_token"], "file_ids": [keep_file_id]},
    ).get_json()
    assert executed["success"] is True
    assert executed["operation"]["status"] == "completed"
    assert not keep_path.exists()
    assert drop_path.exists()
    with _conn(db) as conn:
        assert conn.execute(
            "SELECT file_state FROM lib2_track_files WHERE id=?", (drop_file_id,)
        ).fetchone()[0] != "deleted"


def test_non_admin_profile_writes_are_rejected(api):
    """ADR-01 (admin-only, technically enforced): lib2 mutations from any
    profile but the admin are rejected with 403 — not silently applied to the
    global monitored columns and mirrored into the wrong profile's wishlist
    (audit P0-02). Reads stay available to every profile."""
    client, db, ids = api
    db.active_profile = 7  # non-admin household profile

    for method, url, body in (
        ("post", f"/api/library/v2/albums/{ids['ep']}/monitor", {"monitored": True}),
        ("post", f"/api/library/v2/artists/{ids['artist']}/quality-profile",
         {"quality_profile_id": 2}),
        ("post", f"/api/library/v2/albums/{ids['single']}/edit", {"album_type": "ep"}),
        ("put", f"/api/library/v2/metadata-overrides/release_group/"
                f"{ids['single']}/title", {"value": "Nope"}),
        ("patch", f"/api/library/v2/metadata-overrides/release_group/"
                  f"{ids['single']}", {"set": {"title": "Nope"}}),
        ("delete", f"/api/library/v2/artists/{ids['artist']}", None),
        ("post", "/api/library/v2/import", {}),
    ):
        resp = getattr(client, method)(url, json=body) if body is not None else \
            getattr(client, method)(url)
        assert resp.status_code == 403, f"{method.upper()} {url} must be admin-only"
        assert "admin" in (resp.get_json() or {}).get("error", "").lower()

    with _conn(db) as conn:
        # Nothing changed, nothing mirrored.
        assert conn.execute(
            "SELECT COUNT(*) FROM lib2_tracks WHERE monitored=1").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM lib2_artists").fetchone()[0] == 1
    assert db.wishlist_adds == [] and db.wishlist_removes == []

    # Reads still work for the non-admin profile.
    resp = client.get(f"/api/library/v2/artists/{ids['artist']}")
    assert resp.status_code == 200 and resp.get_json()["success"] is True


def test_import_is_hard_limited_to_admin_profile(legacy_db=None):
    """ADR-01: the importer derives GLOBAL monitored flags from one profile's
    watchlist/wishlist — any profile but the admin must be refused."""
    import pytest as _pytest
    from core.library2.importer import import_legacy_library

    with _pytest.raises(ValueError, match="admin-only"):
        import_legacy_library(None, profile_id=7)


def test_import_completes_while_artwork_continues_in_background(api, monkeypatch):
    """Artwork is presentation-only: the imported rows become browseable and
    the main status turns terminal before a deliberately blocked cache worker
    is released."""
    from api import library_v2 as api_module
    from core.library2 import artwork, completeness, importer, tag_cache

    client, _db, _ids = api
    scheduled = []
    prepared = []
    from core.library2 import bootstrap, unmapped_trigger, post_import
    monkeypatch.setattr(unmapped_trigger, 'schedule_unmapped_artist_reconcile',
                        lambda *_: scheduled.append(bootstrap.get_state(_db)['status']))
    def prepare_artists(database, _config, *, progress=None):
        prepared.append(bootstrap.get_state(database)['status'])
        if progress:
            progress('artists', 1, 1)
    monkeypatch.setattr(post_import, 'prepare_imported_artists', prepare_artists)
    artwork_started = threading.Event()
    release_artwork = threading.Event()

    monkeypatch.setattr(
        importer,
        "import_legacy_library",
        lambda *_args, **_kwargs: {"artists": 1, "albums": 3, "tracks": 3},
    )
    monkeypatch.setattr(completeness, "precache_tracklists", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(tag_cache, "precache_tag_cache", lambda *_args, **_kwargs: {})

    def blocked_artwork(_database, _config_manager, *, progress=None):
        if progress:
            progress("artwork", 1, 4)
        artwork_started.set()
        release_artwork.wait(timeout=3)
        if progress:
            progress("artwork", 4, 4)
        return {"artists": 1, "albums": 3}

    monkeypatch.setattr(artwork, "precache_all_artwork", blocked_artwork)
    api_module._import_state.update(
        running=False,
        stage=None,
        current=0,
        total=0,
        stats=None,
        error=None,
        finished_at=None,
    )
    api_module._reset_artwork_cache_state()

    try:
        response = client.post("/api/library/v2/import", json={})
        assert response.status_code == 200
        assert artwork_started.wait(timeout=2)

        deadline = time.monotonic() + 2
        state = None
        while time.monotonic() < deadline:
            state = client.get("/api/library/v2/import/status").get_json()
            if state and not state["running"]:
                break
            time.sleep(0.01)

        assert state is not None
        assert state["running"] is False
        assert state["stage"] == "done"
        assert prepared == ['running']
        assert scheduled == []  # preparation must finish before the barrier opens
        assert state["stats"] == {"artists": 1, "albums": 3, "tracks": 3}
        assert state["artwork_cache"]["running"] is True
        assert state["artwork_cache"]["current"] == 1
        assert client.get("/api/library/v2/artists").status_code == 200

        overlapping = client.post("/api/library/v2/import", json={})
        assert overlapping.status_code == 409
        assert "artwork" in overlapping.get_json()["error"].lower()
    finally:
        release_artwork.set()

    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        state = client.get("/api/library/v2/import/status").get_json()
        if not state["artwork_cache"]["running"]:
            break
        time.sleep(0.01)
    assert state["artwork_cache"]["running"] is False
    assert state["artwork_cache"]["stats"] == {"artists": 1, "albums": 3}


def test_artist_list_rejects_non_numeric_page(api):
    client, _db, _ids = api
    resp = client.get("/api/library/v2/artists?page=abc")
    assert resp.status_code == 400


@pytest.mark.parametrize("query", ["page=0", "page=-1", "limit=0", "limit=-1", "limit=501"])
def test_artist_list_rejects_out_of_range_paging(api, query):
    client, _db, _ids = api
    response = client.get(f"/api/library/v2/artists?{query}")

    assert response.status_code == 400


@pytest.mark.parametrize("value", [None, True, "not-an-id", 2.5, 0, -1])
def test_quality_profile_assignment_rejects_invalid_ids_before_mutation(api, value):
    client, db, ids = api
    with _conn(db) as conn:
        before = conn.execute(
            "SELECT quality_profile_id FROM lib2_artists WHERE id=?",
            (ids["artist"],),
        ).fetchone()[0]

    response = client.post(
        f"/api/library/v2/artists/{ids['artist']}/quality-profile",
        json={"quality_profile_id": value},
    )

    assert response.status_code == 400
    with _conn(db) as conn:
        after = conn.execute(
            "SELECT quality_profile_id FROM lib2_artists WHERE id=?",
            (ids["artist"],),
        ).fetchone()[0]
    assert after == before


def test_quality_profile_assignment_rejects_non_object_json(api):
    client, _db, ids = api
    response = client.post(
        f"/api/library/v2/artists/{ids['artist']}/quality-profile",
        json=[{"quality_profile_id": 2}],
    )

    assert response.status_code == 400


def test_quality_profile_assignment_handles_invalid_stored_repair_settings(api):
    client, db, ids = api
    with _conn(db) as conn:
        conn.execute(
            "UPDATE quality_profiles SET repair_settings='not-json' WHERE id=2"
        )
        conn.commit()

    response = client.post(
        f"/api/library/v2/artists/{ids['artist']}/quality-profile",
        json={"quality_profile_id": 2},
    )

    assert response.status_code == 200
    assert response.get_json()["repair_job"]["settings"] == {}
    with _conn(db) as conn:
        assert conn.execute(
            "SELECT quality_profile_id FROM lib2_artists WHERE id=?",
            (ids["artist"],),
        ).fetchone()[0] == 2


@pytest.mark.parametrize("limit", ["abc", "0", "-1", "501"])
def test_artist_history_rejects_invalid_limits(api, limit):
    client, _db, ids = api
    response = client.get(
        f"/api/library/v2/artists/{ids['artist']}/history?limit={limit}"
    )

    assert response.status_code == 400


@pytest.mark.parametrize("entity, key", [("albums", "views"), ("tracks", "album_track")])
def test_history_surfaces_manual_skip(api, entity, key):
    client, db, ids = api
    with _conn(db) as conn:
        conn.execute(
            """INSERT INTO lib2_manual_skips(file_path, skipped_checks, profile_id)
               VALUES('/m/one-dance.flac', '["acoustid"]', 1)"""
        )
        conn.commit()

    response = client.get(f"/api/library/v2/{entity}/{ids[key]}/history")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["success"] is True
    assert any(e["event_type"] == "manual_skip" for e in payload["history"])


def test_album_history_does_not_leak_sibling_album(api):
    client, db, ids = api
    with _conn(db) as conn:
        conn.execute(
            """INSERT INTO lib2_manual_skips(file_path, skipped_checks, profile_id)
               VALUES('/m/one-dance.flac', '["acoustid"]', 1)"""
        )
        conn.commit()

    response = client.get(f"/api/library/v2/albums/{ids['ep']}/history")

    assert response.status_code == 200
    payload = response.get_json()
    assert not any(e["event_type"] == "manual_skip" for e in payload["history"])


def test_album_history_404_for_unknown_album(api):
    client, _db, _ids = api
    response = client.get("/api/library/v2/albums/999999/history")

    assert response.status_code == 404


@pytest.mark.parametrize("limit", ["abc", "0", "-1", "501"])
def test_album_history_rejects_invalid_limits(api, limit):
    client, _db, ids = api
    response = client.get(
        f"/api/library/v2/albums/{ids['views']}/history?limit={limit}"
    )

    assert response.status_code == 400


def test_track_history_404_for_unknown_track(api):
    client, _db, _ids = api
    response = client.get("/api/library/v2/tracks/999999/history")

    assert response.status_code == 404


@pytest.mark.parametrize("limit", ["abc", "0", "-1", "501"])
def test_track_history_rejects_invalid_limits(api, limit):
    client, _db, ids = api
    response = client.get(
        f"/api/library/v2/tracks/{ids['album_track']}/history?limit={limit}"
    )

    assert response.status_code == 400


@pytest.mark.parametrize(
    "track_ids",
    [None, "1", [True], ["1"], [0], [-1], [1] * 501],
)
def test_retag_write_rejects_invalid_track_ids_before_job_start(api, track_ids):
    client, _db, _ids = api
    response = client.post(
        "/api/library/v2/tags/write",
        json={"track_ids": track_ids},
    )

    assert response.status_code == 400


def test_retag_write_rejects_non_object_json(api):
    client, _db, _ids = api
    response = client.post("/api/library/v2/tags/write", json=[1, 2])

    assert response.status_code == 400


def test_retag_write_waits_out_a_quickly_finishing_conflicting_job(api):
    """A11: the most common "retag" conflict is our own short-lived
    cover-embed background job (lib2_album_art_apply). Write-tags must wait
    it out and proceed instead of surfacing a confusing 409."""
    from api import library_v2 as api_module

    client, _db, ids = api
    blocking = api_module._job_registry.start("retag", total=1)

    def _finish_soon():
        time.sleep(0.05)
        api_module._job_registry.finish(blocking["job_id"])

    threading.Thread(target=_finish_soon, daemon=True).start()

    started = time.monotonic()
    response = client.post(
        "/api/library/v2/tags/write",
        json={"track_ids": [ids["album_track"]]},
    )
    elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert response.get_json()["success"] is True
    # Resolved on the next poll tick, nowhere near the full wait budget.
    assert elapsed < api_module._RETAG_CONFLICT_WAIT_SECONDS


def test_retag_write_409s_when_conflicting_job_never_finishes(api, monkeypatch):
    """A still-genuinely-running unrelated retag job must still 409 — the
    wait is a bounded courtesy, not unconditional blocking."""
    from api import library_v2 as api_module

    monkeypatch.setattr(api_module, "_RETAG_CONFLICT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(api_module, "_RETAG_CONFLICT_POLL_SECONDS", 0.01)

    client, _db, ids = api
    blocking = api_module._job_registry.start("retag", total=1)
    try:
        response = client.post(
            "/api/library/v2/tags/write",
            json={"track_ids": [ids["album_track"]]},
        )

        assert response.status_code == 409
        payload = response.get_json()
        assert payload["success"] is False
        assert payload["job_id"] == blocking["job_id"]
    finally:
        api_module._job_registry.finish(blocking["job_id"])


def test_fill_tag_gaps_404_for_unknown_track(api):
    client, _db, _ids = api
    response = client.post("/api/library/v2/tracks/999999/fill-tag-gaps")

    assert response.status_code == 404


def test_fill_tag_gaps_enriches_the_album_before_writing_tags(api, monkeypatch):
    """iss27-02: a tag-gap click must try providers for whatever the
    catalogue is missing before writing — not just push what it already
    had (that was the older, narrower T-03 fix)."""
    from core.library2 import native_enrich

    calls = []

    def _fake_enrich(conn, entity_type, entity_id, service, **kwargs):
        calls.append((entity_type, entity_id, service))
        if service == "deezer":
            return {"success": True, "source": "deezer"}
        return {"success": False}

    monkeypatch.setattr(native_enrich, "enrich_native_entity_for_service", _fake_enrich)

    client, _db, ids = api
    response = client.post(f"/api/library/v2/tracks/{ids['album_track']}/fill-tag-gaps")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["success"] is True
    state = _wait_for_job(client, payload["job_id"])
    assert state["error"] is None
    assert state["result"]["enriched_from"] == "deezer"
    # Stopped at the first successful provider — no need to keep walking.
    assert calls == [("album", ids["views"], "deezer")]


def test_fill_tag_gaps_falls_back_through_providers_until_one_succeeds(api, monkeypatch):
    from core.library2 import native_enrich
    monkeypatch.setattr('core.metadata.registry.get_primary_source', lambda: 'deezer')
    monkeypatch.setattr('core.library2.match_status.configured_services', lambda: {'deezer', 'spotify'})

    attempted = []

    def _fake_enrich(conn, entity_type, entity_id, service, **kwargs):
        attempted.append(service)
        if service == "spotify":
            return {"success": True, "source": "spotify"}
        return {"success": False}

    monkeypatch.setattr(native_enrich, "enrich_native_entity_for_service", _fake_enrich)

    client, _db, ids = api
    response = client.post(f"/api/library/v2/tracks/{ids['album_track']}/fill-tag-gaps")
    state = _wait_for_job(client, response.get_json()["job_id"])

    assert state["result"]["enriched_from"] == "spotify"
    # Earlier providers in priority order were tried and failed first.
    assert attempted[: attempted.index("spotify")]


def test_fill_tag_gaps_still_writes_when_no_provider_has_anything_new(api, monkeypatch):
    """Best-effort: exhausting every provider without a hit is not an error
    — the file write still runs with whatever the catalogue already has."""
    from core.library2 import native_enrich

    monkeypatch.setattr(
        native_enrich, "enrich_native_entity_for_service",
        lambda conn, entity_type, entity_id, service, **kwargs: {"success": False},
    )

    client, _db, ids = api
    response = client.post(f"/api/library/v2/tracks/{ids['album_track']}/fill-tag-gaps")

    assert response.status_code == 200
    state = _wait_for_job(client, response.get_json()["job_id"])
    assert state["error"] is None
    assert state["result"]["enriched_from"] is None


def test_fill_tag_gaps_tolerates_a_provider_that_raises(api, monkeypatch):
    """One provider erroring must not abort the walk — the next provider in
    priority order still gets a chance, matching the resilience the
    Change-Photo picker fix relies on elsewhere (iss27-03)."""
    from core.library2 import native_enrich

    def _fake_enrich(conn, entity_type, entity_id, service, **kwargs):
        if service == "deezer":
            raise RuntimeError("boom")
        if service == "itunes":
            return {"success": True, "source": "itunes"}
        return {"success": False}

    monkeypatch.setattr(native_enrich, "enrich_native_entity_for_service", _fake_enrich)

    client, _db, ids = api
    response = client.post(f"/api/library/v2/tracks/{ids['album_track']}/fill-tag-gaps")

    assert response.status_code == 200
    state = _wait_for_job(client, response.get_json()["job_id"])
    assert state["error"] is None
    assert state["result"]["enriched_from"] == "itunes"


@pytest.mark.parametrize("limit", ["abc", "0", "-1", "1001"])
def test_acquisition_history_rejects_invalid_limits(api, limit):
    client, _db, _ids = api
    response = client.get(
        f"/api/library/v2/acquisition/requests/missing/history?limit={limit}"
    )

    assert response.status_code == 400


def test_album_edit_refiles_release_type(api):
    client, db, ids = api
    resp = client.post(f"/api/library/v2/albums/{ids['single']}/edit",
                       json={"album_type": "ep"}).get_json()
    assert resp["success"] is True and resp["album_type"] == "ep"
    with _conn(db) as conn:
        # Provider/import baseline is provenance, not a user-edit scratchpad.
        assert conn.execute("SELECT album_type FROM lib2_albums WHERE id=?",
                            (ids["single"],)).fetchone()[0] == "single"
        assert conn.execute(
            "SELECT value_json FROM lib2_metadata_overrides "
            "WHERE entity_type='release_group' AND entity_id=? "
            "AND field_name='album_type'",
            (ids["single"],),
        ).fetchone()[0] == '"ep"'
    detail = client.get(f"/api/library/v2/artists/{ids['artist']}").get_json()["artist"]
    assert ids["single"] in {album["id"] for album in detail["eps"]}
    assert ids["single"] not in {album["id"] for album in detail["singles"]}
    bad = client.post(f"/api/library/v2/albums/{ids['single']}/edit",
                      json={"album_type": "mixtape"})
    assert bad.status_code == 400


def test_generic_metadata_override_set_project_and_clear(api):
    client, db, ids = api
    url = f"/api/library/v2/metadata-overrides/release_group/{ids['views']}/title"
    response = client.put(url, json={
        "value": "Views (Corrected)",
        "reason": "admin correction",
    })
    assert response.status_code == 200
    assert response.get_json()["override"]["value"] == "Views (Corrected)"
    assert client.get(f"/api/library/v2/albums/{ids['views']}").get_json()[
        "album"
    ]["title"] == "Views (Corrected)"
    with _conn(db) as conn:
        assert conn.execute(
            "SELECT title FROM lib2_albums WHERE id=?", (ids["views"],)
        ).fetchone()[0] == "Views"

    assert client.delete(url).get_json() == {"removed": True, "success": True}
    assert client.get(f"/api/library/v2/albums/{ids['views']}").get_json()[
        "album"
    ]["title"] == "Views"


def test_generic_metadata_override_validates_payload_and_field(api):
    client, _db, ids = api
    base = f"/api/library/v2/metadata-overrides/release_group/{ids['views']}"
    assert client.put(f"{base}/title", json={}).status_code == 400
    assert client.put(f"{base}/unknown", json={"value": "x"}).status_code == 400
    assert client.put(
        "/api/library/v2/metadata-overrides/track/999999/title",
        json={"value": "x"},
    ).status_code == 404


def test_metadata_override_batch_is_atomic_and_can_clear(api):
    client, db, ids = api
    base = f"/api/library/v2/metadata-overrides/release_group/{ids['views']}"
    baseline = client.get(
        f"/api/library/v2/albums/{ids['views']}"
    ).get_json()["album"]
    response = client.patch(base, json={
        "set": {"title": "Views (Deluxe)", "year": 2024},
    })
    assert response.status_code == 200
    assert response.get_json()["overrides"] == {
        "title": "Views (Deluxe)",
        "year": 2024,
    }
    album = client.get(f"/api/library/v2/albums/{ids['views']}").get_json()["album"]
    assert (album["title"], album["year"]) == ("Views (Deluxe)", 2024)

    failed = client.patch(base, json={
        "set": {"album_type": "ep", "not_editable": "x"},
    })
    assert failed.status_code == 400
    with _conn(db) as conn:
        assert conn.execute(
            "SELECT 1 FROM lib2_metadata_overrides "
            "WHERE entity_type='release_group' AND entity_id=? "
            "AND field_name='album_type'",
            (ids["views"],),
        ).fetchone() is None

    cleared = client.patch(base, json={"clear": ["title", "year"]})
    assert cleared.status_code == 200
    assert cleared.get_json()["overrides"] == {}
    album = client.get(f"/api/library/v2/albums/{ids['views']}").get_json()["album"]
    assert (album["title"], album["year"]) == (baseline["title"], baseline["year"])


def test_metadata_override_batch_validates_shape_and_overlap(api):
    client, _db, ids = api
    base = f"/api/library/v2/metadata-overrides/artist/{ids['artist']}"
    assert client.patch(base, json={}).status_code == 400
    assert client.patch(base, json={"set": [], "clear": []}).status_code == 400
    assert client.patch(base, json={
        "set": {"name": "Corrected"},
        "clear": ["name"],
    }).status_code == 400


def test_refresh_unknown_entity_is_404(api):
    """An unknown id must be a 404 — not a success whose empty album scope
    silently widens into a full-library rescan (audit P1-08)."""
    client, _db, _ids = api
    resp = client.post("/api/library/v2/artists/999999/refresh")
    assert resp.status_code == 404
    resp = client.post("/api/library/v2/albums/999999/refresh")
    assert resp.status_code == 404


def test_refresh_artist_without_albums_scans_nothing(api):
    client, db, _ids = api
    with _conn(db) as conn:
        cur = conn.execute("INSERT INTO lib2_artists(name) VALUES('Empty Artist')")
        empty_artist = cur.lastrowid
        conn.commit()
    started = client.post(
        f"/api/library/v2/artists/{empty_artist}/refresh"
    ).get_json()
    assert started["success"] is True and started["job_id"]
    state = _wait_for_job(client, started["job_id"])
    assert state["error"] is None
    assert state["result"]["refreshed_albums"] == 0
    assert state["result"]["scanned"] == 0


def test_refresh_drops_unreadable_artwork_and_thumbnails(api, monkeypatch):
    """Refresh rebuilds covers in place; a cached file that is no JPEG goes,
    and BOTH variants with it — the thumb wins the serve fast path, so a stale
    one would pin the old cover in lists forever."""
    client, db, ids = api
    # Exercise the real rebuild/invalid-JPEG handling without external providers.
    monkeypatch.setattr('core.library2.artwork._provider_art_url', lambda *a, **kw: None)
    from core.library2.artwork import artwork_file, thumb_file
    files = [
        artwork_file(db, "artist", ids["artist"]),
        thumb_file(db, "artist", ids["artist"]),
        artwork_file(db, "album", ids["views"]),
        thumb_file(db, "album", ids["views"]),
    ]
    for f in files:
        f.write_bytes(b"jpg")
    started = client.post(
        f"/api/library/v2/artists/{ids['artist']}/refresh"
    ).get_json()
    assert started["success"] is True
    assert _wait_for_job(client, started["job_id"])["error"] is None
    for f in files:
        assert not f.exists() or f.read_bytes() != b"jpg", f"{f.name} kept unreadable bytes"


def test_artist_refresh_scans_all_albums_and_file_versions(api, monkeypatch, tmp_path):
    from core.library2.scan import _file_rows_in_scope
    client, db, ids = api
    # Exercise the real rebuild/invalid-JPEG handling without external providers.
    monkeypatch.setattr('core.library2.artwork._provider_art_url', lambda *a, **kw: None)
    expected, scanned = set(), []
    with _conn(db) as conn:
        conn.execute('DELETE FROM lib2_track_files')
        for track_id in (ids['album_track'], ids['single_track'], ids['ep_track'], ids['album_track']):
            path = tmp_path / f'{track_id}-{len(expected)}.flac'
            path.write_bytes(b'audio')
            expected.add(conn.execute('INSERT INTO lib2_track_files(track_id,path) VALUES(?,?)', (track_id, str(path))).lastrowid)
        other = conn.execute("INSERT INTO lib2_artists(name) VALUES('Unrelated')").lastrowid
        album = conn.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,'Other')", (other,)).lastrowid
        track = conn.execute("INSERT INTO lib2_tracks(album_id,title) VALUES(?,'Other')", (album,)).lastrowid
        conn.execute("INSERT INTO lib2_track_files(track_id,path) VALUES(?,'unrelated.flac')", (track,))
        conn.commit()
    def scan(database, *, album_ids, **kwargs):
        with closing(database._get_connection()) as conn:
            scanned.extend(r['id'] for r in _file_rows_in_scope(conn, album_ids=album_ids))
        return {'scanned': len(scanned), 'updated': 0}
    monkeypatch.setattr('core.library2.scan.rescan_files', scan)
    started = client.post(f"/api/library/v2/artists/{ids['artist']}/refresh").get_json()
    result = _wait_for_job(client, started['job_id'])
    assert result['error'] is None and set(scanned) == expected
    assert result['result']['refreshed_albums'] == 3


def test_refresh_reports_top_level_scan_failure_in_job(api, monkeypatch):
    client, _db, ids = api

    def fail_scan(*_args, **_kwargs):
        raise RuntimeError("music root unavailable")

    monkeypatch.setattr("core.library2.scan.rescan_files", fail_scan)

    started = client.post(
        f"/api/library/v2/artists/{ids['artist']}/refresh"
    ).get_json()
    assert started["success"] is True and started["job_id"]

    state = _wait_for_job(client, started["job_id"])
    assert state["running"] is False
    assert state["result"] is None
    assert state["error"] == "music root unavailable"


def test_artwork_route_serves_real_jpeg_with_matching_mime(api):
    client, db, ids = api
    from PIL import Image
    from core.library2.artwork import artwork_file

    cached = artwork_file(db, "album", ids["views"])
    Image.new("RGB", (3, 2), "blue").save(cached, "JPEG")

    response = client.get(f"/api/library/v2/artwork/album/{ids['views']}")

    assert response.status_code == 200
    assert response.mimetype == "image/jpeg"
    with Image.open(BytesIO(response.data)) as image:
        assert image.format == "JPEG"


def test_artwork_route_answers_cold_misses_without_blocking(api, monkeypatch):
    """perf25-02: an uncached image must not pin the web worker on a provider
    walk; the request returns the placeholder contract and schedules a build."""
    client, _db, ids = api
    from core.library2 import artwork

    scheduled = []
    monkeypatch.setattr(
        artwork,
        "schedule_artwork_build",
        lambda db, cfg, kind, eid: scheduled.append((kind, eid)),
    )
    monkeypatch.setattr(
        artwork,
        "build_artwork",
        lambda *_a, **_k: pytest.fail("cold path must not resolve inline"),
    )

    response = client.get(f"/api/library/v2/artwork/artist/{ids['artist']}")

    assert response.status_code == 404
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Artwork-Pending"] == "1"
    assert scheduled == [("artist", ids["artist"])]


def test_artwork_route_still_resolves_synchronously_on_request(api, monkeypatch):
    """``wait=1`` keeps the blocking contract for callers that need bytes now."""
    client, db, ids = api
    from PIL import Image
    from core.library2 import artwork

    def build(_db, _conn, _cfg, kind, eid, force=False):
        Image.new("RGB", (3, 2), "blue").save(
            artwork.artwork_file(db, kind, eid), "JPEG"
        )
        return "built"

    monkeypatch.setattr(artwork, "build_artwork", build)

    response = client.get(
        f"/api/library/v2/artwork/artist/{ids['artist']}?wait=1"
    )

    assert response.status_code == 200
    assert response.mimetype == "image/jpeg"


def test_artist_list_computes_size_only_when_explicitly_requested(api, monkeypatch):
    """rev25-06/rev25-11: the size roll-up is opt-in via an explicit request
    parameter set by the component that renders the column — no longer
    derived from a stored UI preference server-side, which silently affected
    every other consumer of this endpoint and didn't invalidate the already-
    fetched list when the preference was toggled."""
    client, _db, _ids = api
    from core.library2 import queries as Q

    seen = []
    original = Q.list_artists

    def recording(conn, **kwargs):
        seen.append(kwargs.get("include_size"))
        return original(conn, **kwargs)

    monkeypatch.setattr(Q, "list_artists", recording)

    assert client.get("/api/library/v2/artists").status_code == 200
    assert client.get("/api/library/v2/artists?include=size").status_code == 200
    assert client.get("/api/library/v2/artists?include=genres,size").status_code == 200

    assert seen == [False, True, True]


def test_artist_list_size_request_is_independent_of_the_stored_preference(api, monkeypatch):
    """Turning the table preference on/off must not change whether the
    server computes ``total_size_bytes`` — only the request parameter does."""
    client, _db, _ids = api
    from core.library2 import queries as Q

    seen = []
    original = Q.list_artists

    def recording(conn, **kwargs):
        seen.append(kwargs.get("include_size"))
        return original(conn, **kwargs)

    monkeypatch.setattr(Q, "list_artists", recording)

    assert client.put(
        "/api/library/v2/ui-preferences",
        json={"artist_table": {"columns": {"size": True}}},
    ).status_code == 200
    assert client.get("/api/library/v2/artists").status_code == 200
    assert client.get("/api/library/v2/artists?include=size").status_code == 200

    assert seen == [False, True], (
        "the stored preference must not influence include_size — only the request parameter does"
    )


def test_ui_preferences_round_trip(api):
    """B5: GET returns defaults, PUT merges a partial patch and persists it."""
    client, _db, _ids = api

    defaults = client.get("/api/library/v2/ui-preferences")
    assert defaults.status_code == 200
    body = defaults.get_json()
    assert body["success"] is True
    assert body["preferences"]["track_table"]["columns"]["bpm"] is False
    assert body["preferences"]["track_table"]["show_all_match_providers"] is False

    updated = client.put(
        "/api/library/v2/ui-preferences",
        json={"track_table": {"columns": {"bpm": True}, "show_all_match_providers": True}},
    )
    assert updated.status_code == 200
    prefs = updated.get_json()["preferences"]
    assert prefs["track_table"]["columns"]["bpm"] is True
    # Sibling column untouched by the partial patch.
    assert prefs["track_table"]["columns"]["duration"] is True

    refetched = client.get("/api/library/v2/ui-preferences")
    assert refetched.get_json()["preferences"]["track_table"]["show_all_match_providers"] is True


def test_ui_preferences_write_rejected_for_non_admin_profile(api):
    client, db, _ids = api
    db.active_profile = 7

    resp = client.put("/api/library/v2/ui-preferences", json={"track_table": {}})

    assert resp.status_code == 403
    assert "admin" in resp.get_json()["error"].lower()
    # Reads stay available.
    assert client.get("/api/library/v2/ui-preferences").status_code == 200


def test_a_profile_may_change_only_its_own_artist_toolbar(api):
    client, db, _ids = api
    db.active_profile = 7

    resp = client.put("/api/library/v2/ui-preferences",
                      json={"artist_toolbar": {"enhance_quality": False}})

    assert resp.status_code == 200
    assert resp.get_json()["preferences"]["artist_toolbar"]["enhance_quality"] is False
    db.active_profile = 1
    admin = client.get("/api/library/v2/ui-preferences").get_json()["preferences"]
    assert admin["artist_toolbar"]["enhance_quality"] is True
    db.active_profile = 7
    mixed = client.put("/api/library/v2/ui-preferences",
                       json={"artist_toolbar": {"history": False}, "track_table": {}})
    assert mixed.status_code == 403


def test_discography_refresh_kicks_mb_reconcile_in_background(api, monkeypatch):
    """§62.6 Stufe 3 wiring: a successful refresh schedules the MB
    release-group reconcile off the hot path (background thread)."""
    import threading

    client, db, ids = api

    monkeypatch.setattr(
        "core.library2.discography.refresh_artist_discography",
        lambda *a, **k: ({"added": 0, "enriched": 0, "removed": 0, "total": 0,
                          "auto_monitor_album_ids": []}, 0))

    called = {}
    done = threading.Event()

    def fake_reconcile(database, artist_id, **kwargs):
        called["artist_id"] = artist_id
        done.set()
        return {"assigned": 0, "merged": 0, "review": 0}

    monkeypatch.setattr(
        "core.library2.mb_reconcile.reconcile_artist_release_groups",
        fake_reconcile)

    resp = client.post(f"/api/library/v2/artists/{ids['artist']}/discography/refresh")
    assert resp.status_code == 200
    assert done.wait(timeout=5.0), "reconcile was never scheduled"
    assert called["artist_id"] == ids["artist"]


def test_maintenance_repair_duplicates_endpoint(api, monkeypatch):
    client, db, ids = api
    monkeypatch.setattr(
        "core.library2.dedup_repair.repair_duplicate_artists",
        lambda database: {"artists_merged": 2, "alias_linked": 1,
                          "albums_folded": 3, "album_review": 0})
    resp = client.post("/api/library/v2/maintenance/repair-duplicates")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert body["artists_merged"] == 2
    assert body["albums_folded"] == 3


def test_duplicate_findings_endpoint_lists_open_findings(api):
    client, db, ids = api
    conn = db._get_connection()
    from core.library2.mb_reconcile import LIB2_RELEASE_GROUP_REVIEW_DDL
    conn.execute(LIB2_RELEASE_GROUP_REVIEW_DDL)
    conn.execute(
        "INSERT INTO lib2_release_group_review(artist_id, album_id, "
        "other_album_id, release_group_mbid, reason) VALUES(?,?,?,?,?)",
        (ids["artist"], ids["views"], ids["ep"], None, "duplicate_title_unmerged"))
    conn.commit()
    conn.close()

    resp = client.get("/api/library/v2/maintenance/duplicate-findings")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert len(body["findings"]) == 1
    finding = body["findings"][0]
    assert finding["album_id"] == ids["views"]
    assert finding["other_album_id"] == ids["ep"]
    assert finding["reason"] == "duplicate_title_unmerged"
    assert finding["album_title"] == "Views"
    assert finding["other_album_title"] == "Best EP"


def test_artwork_status_reports_pending_and_ready_covers(api, monkeypatch):
    """rev25-02: the batched poll a rendered page uses to learn that its
    background build finished (or that there is nothing to wait for)."""
    client, db, ids = api
    from core.library2 import artwork

    monkeypatch.setattr(
        artwork, "artwork_build_states",
        lambda _db, kind, entity_ids: {
            int(entity_ids[0]): {"state": "ready", "version": 42},
            int(entity_ids[1]): {"state": "pending"},
        },
    )
    response = client.get("/api/library/v2/artwork/status?kind=artist&ids=1,2")

    assert response.status_code == 200
    data = response.get_json()
    assert data["states"]["1"] == {"state": "ready", "version": 42}
    assert data["states"]["2"] == {"state": "pending"}
    assert response.headers["Cache-Control"] == "no-store"


def test_artwork_status_validates_its_input(api):
    client, _db, _ids = api
    assert client.get(
        "/api/library/v2/artwork/status?kind=track&ids=1").status_code == 400
    assert client.get(
        "/api/library/v2/artwork/status?kind=artist&ids=abc").status_code == 400
    assert client.get(
        "/api/library/v2/artwork/status?kind=artist").get_json()["states"] == {}


# --- ldp-01/ldp-02/ldp-07: legacy artist/discovery parity ------------------


def test_discography_rows_keep_their_provider_cover_url(api):
    """ldp-07: a release that exists only as provider metadata is never routed
    through the local artwork endpoint — that path costs a provider walk plus
    two JPEG encodes through a 6-worker pool, which is the whole reason the
    legacy page painted covers faster. Owned/monitored releases keep the local
    cache as their truth and only carry the CDN url as a pending fallback."""
    client, db, ids = api
    conn = _conn(db)
    conn.execute(
        "UPDATE lib2_albums SET origin='discography', monitored=0, image_url=? "
        "WHERE id=?", ("https://cdn.example/views.jpg", ids["views"]))
    conn.execute(
        "UPDATE lib2_albums SET origin='discography', monitored=1, image_url=? "
        "WHERE id=?", ("https://cdn.example/ep.jpg", ids["ep"]))
    conn.execute(
        "UPDATE lib2_albums SET origin='library', image_url=? WHERE id=?",
        ("https://cdn.example/single.jpg", ids["single"]))
    conn.commit()
    conn.close()

    artist = client.get(f"/api/library/v2/artists/{ids['artist']}").get_json()["artist"]
    by_id = {e["id"]: e for e in artist["albums"] + artist["eps"] + artist["singles"]}

    assert by_id[ids["views"]]["image_url"] == "https://cdn.example/views.jpg"
    for owned in (ids["ep"], ids["single"]):
        assert by_id[owned]["image_url"] == f"/api/library/v2/artwork/album/{owned}"
    assert by_id[ids["ep"]]["remote_image_url"] == "https://cdn.example/ep.jpg"
    assert by_id[ids["single"]]["remote_image_url"] == "https://cdn.example/single.jpg"


def test_non_http_image_url_never_becomes_a_remote_cover(api):
    """A stored media-server path is not a browser-loadable CDN url; keeping it
    would reintroduce exactly the Plex dependency guide §2.1 forbids."""
    client, db, ids = api
    conn = _conn(db)
    conn.execute(
        "UPDATE lib2_albums SET origin='discography', monitored=0, image_url=? "
        "WHERE id=?", ("/library/metadata/1234/thumb", ids["views"]))
    conn.commit()
    conn.close()

    artist = client.get(f"/api/library/v2/artists/{ids['artist']}").get_json()["artist"]
    views = next(e for e in artist["albums"] if e["id"] == ids["views"])

    assert views["image_url"] == f"/api/library/v2/artwork/album/{ids['views']}"
    assert views["remote_image_url"] is None


def test_discovery_resolve_is_read_only_and_finds_an_existing_artist(api):
    """ldp-02: opening a provider artist must not create a catalogue row."""
    client, db, _ids = api

    known = client.get("/api/library/v2/discovery/artist",
                       query_string={"source": "spotify", "provider_id": "sp-drake",
                                     "name": "Drake"}).get_json()
    unknown = client.get("/api/library/v2/discovery/artist",
                         query_string={"source": "spotify", "provider_id": "sp-nobody",
                                       "name": "Nobody At All"}).get_json()

    assert known["artist_id"] == _ids_artist(db, "Drake")
    assert unknown["artist_id"] is None
    with closing(_conn(db)) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM lib2_artists WHERE name='Nobody At All'"
        ).fetchone()[0] == 0


def test_discovery_resolve_finds_an_artist_by_provider_id_alone(api):
    """a similar-artist bubble links /artist-detail/deezer/<id> with no name.
    the provider id must still find the artist's row, or an owned artist
    opens the provider page instead of the library one."""
    client, db, _ids = api

    found = client.get("/api/library/v2/discovery/artist",
                       query_string={"source": "spotify", "provider_id": "sp-drake",
                                     "name": ""}).get_json()
    nobody = client.get("/api/library/v2/discovery/artist",
                        query_string={"source": "spotify", "provider_id": "sp-nobody",
                                      "name": ""}).get_json()

    assert found["artist_id"] == _ids_artist(db, "Drake")
    assert nobody["artist_id"] is None


def test_discovery_materialize_creates_the_artist_once(api):
    """The bookmark/monitor action is the first write — and it is idempotent."""
    client, db, _ids = api

    first = client.post("/api/library/v2/discovery/artist",
                        json={"source": "spotify", "provider_id": "sp-new",
                              "name": "Fresh Artist"}).get_json()
    second = client.post("/api/library/v2/discovery/artist",
                         json={"source": "spotify", "provider_id": "sp-new",
                               "name": "Fresh Artist"}).get_json()

    assert first["artist_id"] == second["artist_id"]
    with closing(_conn(db)) as conn:
        row = conn.execute(
            "SELECT spotify_id FROM lib2_artists WHERE id=?", (first["artist_id"],),
        ).fetchone()
    assert row["spotify_id"] == "sp-new"


def test_discovery_artist_monitor_is_the_first_write_and_records_intent(api):
    client, db, _ids = api

    result = client.post(
        "/api/library/v2/discovery/artist",
        json={"source": "spotify", "provider_id": "sp-monitor",
              "name": "Monitor Me", "monitored": True},
    ).get_json()

    with closing(_conn(db)) as conn:
        row = conn.execute(
            "SELECT monitored FROM lib2_artists WHERE id=?", (result["artist_id"],)
        ).fetchone()
        rule = conn.execute(
            "SELECT monitored, provenance FROM lib2_monitor_rules "
            "WHERE entity_type='artist' AND entity_id=?", (result["artist_id"],)
        ).fetchone()
    assert result["monitored"] is True
    assert row["monitored"] == 1
    assert (rule["monitored"], rule["provenance"]) == (1, "user_explicit")


def test_discovery_album_monitor_materializes_only_after_explicit_action(
        api, monkeypatch):
    client, db, _ids = api
    monkeypatch.setattr("core.library2.completeness.resolve_tracklist",
                        lambda *_args, **_kwargs: None)
    monkeypatch.setattr("core.library2.discography.expand_artist_discography",
                        lambda *_args, **_kwargs: {})

    result = client.post(
        "/api/library/v2/discovery/album",
        json={
            "source": "spotify", "artist_source": "spotify",
            "artist_provider_id": "sp-fresh",
            "artist_name": "Fresh Artist", "album_provider_id": "sp-album",
            "album_name": "Fresh Album", "album_type": "album",
            "release_date": "2026-01-02", "track_count": 9,
            "image_url": "https://cdn.example/fresh.jpg",
        },
    ).get_json()

    with closing(_conn(db)) as conn:
        artist = conn.execute(
            "SELECT monitored FROM lib2_artists WHERE id=?", (result["artist_id"],)
        ).fetchone()
        album = conn.execute(
            "SELECT monitored, origin, expected_track_count FROM lib2_albums WHERE id=?",
            (result["album_id"],),
        ).fetchone()
    assert artist["monitored"] == 0
    assert (album["monitored"], album["origin"], album["expected_track_count"]) == (
        1, "discography", 9)


def test_discovery_album_status_survives_a_reload(api, monkeypatch):
    """the release card's Add to Wishlist tick lived in component state, so
    it was gone on reload. the status read answers from the monitor rule."""
    client, _db, _ids = api
    monkeypatch.setattr("core.library2.completeness.resolve_tracklist",
                        lambda *_args, **_kwargs: None)
    monkeypatch.setattr("core.library2.discography.expand_artist_discography",
                        lambda *_args, **_kwargs: {})
    client.post("/api/library/v2/discovery/album", json={
        "source": "deezer", "artist_source": "deezer", "artist_provider_id": "dz-fresh",
        "artist_name": "Fresh Artist", "album_provider_id": "301",
        "album_name": "Fresh Album", "album_type": "album", "track_count": 9,
    })

    body = client.get("/api/library/v2/discovery/album-status",
                      query_string=[("source", "deezer"), ("id", "301"), ("id", "999")]).get_json()

    assert body["statuses"]["301"]["wished"] is True
    assert "999" not in body["statuses"]
    assert client.get("/api/library/v2/discovery/album-status",
                      query_string=[("id", "301")]).get_json()["statuses"] == {}


def test_discovery_never_writes_a_legacy_id_into_a_provider_column(api):
    """`library` ids are opaque legacy keys, not provider identities."""
    client, db, ids = api
    conn = _conn(db)
    conn.execute("UPDATE lib2_artists SET legacy_artist_id='plex-77' WHERE id=?",
                 (ids["artist"],))
    conn.commit()
    conn.close()

    resolved = client.get("/api/library/v2/discovery/artist",
                          query_string={"source": "library", "provider_id": "plex-77"})
    created = client.post("/api/library/v2/discovery/artist",
                          json={"source": "library", "provider_id": "plex-99",
                                "name": "Legacy Only"}).get_json()

    assert resolved.get_json()["artist_id"] == ids["artist"]
    with closing(_conn(db)) as conn:
        row = conn.execute("SELECT spotify_id, external_ids FROM lib2_artists WHERE id=?",
                           (created["artist_id"],)).fetchone()
    assert row["spotify_id"] is None
    assert "plex-99" not in (row["external_ids"] or "")


def test_discovery_materialize_requires_the_admin_profile(api):
    """ADR-01: catalogue writes stay admin-only, reads do not."""
    client, db, _ids = api
    db.active_profile = 7

    assert client.post("/api/library/v2/discovery/artist",
                       json={"name": "Someone"}).status_code == 403
    assert client.get("/api/library/v2/discovery/artist",
                      query_string={"name": "Someone"}).status_code == 200


def test_discovery_rejects_an_empty_identity(api):
    client, _db, _ids = api
    assert client.get("/api/library/v2/discovery/artist").status_code == 400


def test_discovery_never_resolves_a_same_named_artist_with_another_id(api):
    """a provider artist that merely shares a name with yours is someone else:
    its page must not open your library artist."""
    client, db, _ids = api

    other = client.get("/api/library/v2/discovery/artist",
                       query_string={"source": "spotify", "provider_id": "sp-other-drake",
                                     "name": "Drake"}).get_json()

    assert other["artist_id"] is None
    assert other["owned"] is False


def test_discovery_name_match_still_works_when_the_row_has_no_id_there(api):
    client, db, _ids = api

    hit = client.get("/api/library/v2/discovery/artist",
                     query_string={"source": "deezer", "provider_id": "dz-1",
                                   "name": "Drake"}).get_json()

    assert hit["artist_id"] == _ids_artist(db, "Drake")


def test_discovery_reports_owned_only_for_live_files(api):
    """only an artist with files in the library leaves the artist page."""
    client, db, _ids = api
    with closing(_conn(db)) as conn:
        conn.execute("INSERT INTO lib2_artists(name, sort_name, spotify_id, monitored) "
                     "VALUES('Watched Only','Watched Only','sp-watched',1)")
        conn.commit()

    owned = client.get("/api/library/v2/discovery/artist",
                       query_string={"source": "spotify", "provider_id": "sp-drake",
                                     "name": "Drake"}).get_json()
    watched = client.get("/api/library/v2/discovery/artist",
                         query_string={"source": "spotify", "provider_id": "sp-watched",
                                       "name": "Watched Only"}).get_json()

    assert owned["owned"] is True
    assert watched["artist_id"] is not None
    assert watched["owned"] is False


def test_discovery_reports_whether_the_library_holds_the_artist(api):
    """a watched artist is in the library and opens there; a row that is only
    a guest credit is not, and stays on the provider page, writing nothing."""
    client, db, _ids = api
    with closing(_conn(db)) as conn:
        conn.execute("INSERT INTO lib2_artists(name, sort_name, spotify_id, monitored) "
                     "VALUES('Watched Only','Watched Only','sp-watched',1),"
                     "('Guest Only','Guest Only','sp-guest',0)")
        conn.commit()

    def lookup(provider_id, name):
        return client.get("/api/library/v2/discovery/artist",
                          query_string={"source": "spotify", "provider_id": provider_id,
                                        "name": name}).get_json()

    assert lookup("sp-drake", "Drake")["in_library"] is True
    assert lookup("sp-watched", "Watched Only")["in_library"] is True
    guest = lookup("sp-guest", "Guest Only")
    assert guest["artist_id"] is not None
    assert guest["in_library"] is False


def _ids_artist(db, name: str) -> int:
    with closing(_conn(db)) as conn:
        return conn.execute(
            "SELECT id FROM lib2_artists WHERE name=?", (name,)).fetchone()["id"]


def test_monitored_track_keeps_its_release_visible_in_my_library(api):
    """Bookmarking one top track wrote a wishlist row the user could then not
    find anywhere in their library: `My Library` hides a discography release,
    and monitoring a TRACK does not monitor its album. Guide §5 says the rule
    is `origin='library' OR monitored` — a wanted track satisfies that too, so
    the release has to carry the count that proves it."""
    client, db, ids = api
    conn = _conn(db)
    conn.execute("UPDATE lib2_albums SET origin='discography', monitored=0 WHERE id=?",
                 (ids["ep"],))
    conn.execute("UPDATE lib2_tracks SET monitored=1 WHERE id=?", (ids["ep_track"],))
    conn.commit()
    conn.close()

    artist = client.get(f"/api/library/v2/artists/{ids['artist']}").get_json()["artist"]
    ep = next(e for e in artist["eps"] if e["id"] == ids["ep"])

    assert ep["monitored_tracks"] == 1
    # The artist roll-up counts it as being in the library, too.
    assert artist["album_count"] >= 1


def test_discovery_track_status_reports_what_is_already_wanted(api):
    """The Top Tracks bookmark tick must survive a reload — it is a fact about
    the library, not about a component's lifetime."""
    client, db, ids = api
    conn = _conn(db)
    conn.execute("UPDATE lib2_tracks SET monitored=1 WHERE id=?", (ids["album_track"],))
    conn.commit()
    conn.close()

    body = client.get(
        "/api/library/v2/discovery/track-status",
        query_string=[("artist_name", "Drake"), ("source", "spotify"),
                      ("artist_provider_id", "sp-drake"),
                      ("title", "One Dance"), ("title", "Nothing Was The Same")],
    ).get_json()

    assert body["statuses"]["One Dance"]["monitored"] is True
    assert body["statuses"]["One Dance"]["track_id"] == ids["album_track"]
    assert "Nothing Was The Same" not in body["statuses"]


def test_discovery_track_status_is_silent_for_an_unknown_artist(api):
    client, _db, _ids = api
    body = client.get(
        "/api/library/v2/discovery/track-status",
        query_string=[("artist_name", "Nobody At All"), ("title", "Any Song")],
    ).get_json()
    assert body["statuses"] == {}


@pytest.mark.parametrize("key, expected, status", [
    # Bookmarking one top track materializes exactly that recording. The old
    # "has ANY track row" guard then saw a track and never resolved, so the
    # release stayed a one-track album.
    ("views", 12, "ready"),
    # `have=1, expected=0` looks like a genuine one-track single by counting
    # alone; `tracklist_status` is the honest signal: never fetched means never
    # complete.
    ("single", 0, "idle"),
])
def test_album_resolve_runs_for_a_bookmarked_release(api, monkeypatch, key, expected, status):
    client, db, ids = api
    conn = _conn(db)
    conn.execute("UPDATE lib2_albums SET expected_track_count=?, tracklist_status=? WHERE id=?",
                 (expected, status, ids[key]))
    conn.commit()
    conn.close()
    resolved = _record_tracklist_resolves(monkeypatch)

    client.get(f"/api/library/v2/albums/{ids[key]}?resolve=1")

    # tracklist first, then once more after the enrichment (cache rebind)
    assert set(_drain(resolved)) == {ids[key]}


def test_album_resolve_leaves_a_complete_tracklist_alone(api, monkeypatch):
    """A complete release must not pay for a provider round trip on every open."""
    client, db, ids = api
    conn = _conn(db)
    conn.execute("UPDATE lib2_albums SET expected_track_count=1, tracklist_status='ready' "
                 "WHERE id=?", (ids["views"],))
    conn.commit()
    conn.close()
    resolved = _record_tracklist_resolves(monkeypatch)

    client.get(f"/api/library/v2/albums/{ids['views']}?resolve=1")

    assert _drain(resolved, expect=0) == []


def test_album_resolve_refreshes_complete_tracklist_after_parser_upgrade(
        api, monkeypatch):
    """A ready pre-multi-artist snapshot still lacks the credits added by the
    current parser, so opening the album must schedule one healing refresh."""
    client, db, ids = api
    conn = _conn(db)
    conn.execute(
        "UPDATE lib2_albums SET expected_track_count=1, tracklist_status='ready' "
        "WHERE id=?",
        (ids["views"],),
    )
    from core.library2.provider_snapshots import record_provider_snapshot
    record_provider_snapshot(
        conn,
        provider="spotify",
        entity_type="album",
        entity_id=ids["views"],
        scope="tracklist",
        parser_version="library2-tracklist/2",
        payload={"tracks": [{"title": "One Dance", "track_number": 1}]},
        is_complete=True,
    )
    conn.commit()
    conn.close()
    resolved = _record_tracklist_resolves(monkeypatch)

    client.get(f"/api/library/v2/albums/{ids['views']}?resolve=1")

    # tracklist first, then once more after the enrichment (cache rebind)
    assert set(_drain(resolved)) == {ids["views"]}


def test_discovery_track_never_monitors_the_whole_album(api, monkeypatch):
    """`find_or_create_*` defaults new rows to monitored — right for the
    post-download autolink it was written for, badly wrong here: bookmarking
    ONE top track handed the user a fully monitored album they never asked
    for. Only the named track becomes wanted, and that happens through the
    normal monitor endpoint afterwards, so it arrives with its rule and
    wishlist mirror rather than a bare flag."""
    client, db, _ids = api
    from core.library2 import native_enrich

    monkeypatch.setattr(native_enrich, "schedule_native_entity_enrich",
                        lambda *_a, **_k: None)

    body = client.post("/api/library/v2/discovery/track", json={
        "source": "spotify", "artist_name": "Drake", "artist_provider_id": "sp-drake",
        "track_title": "Fresh Song", "track_provider_id": "sp-fresh",
        "album_title": "Fresh Album", "album_provider_id": "sp-fresh-album",
    }).get_json()

    with closing(_conn(db)) as conn:
        album = conn.execute("SELECT monitored FROM lib2_albums WHERE id=?",
                             (body["album_id"],)).fetchone()
        track = conn.execute("SELECT monitored FROM lib2_tracks WHERE id=?",
                             (body["track_id"],)).fetchone()
    assert album["monitored"] == 0
    assert track["monitored"] == 0


def test_discovery_track_monitor_commits_only_that_track_atomically(api, monkeypatch):
    client, db, _ids = api
    from core.library2 import native_enrich

    monkeypatch.setattr(native_enrich, "schedule_native_entity_enrich",
                        lambda *_a, **_k: None)
    body = client.post("/api/library/v2/discovery/track", json={
        "source": "deezer", "artist_source": "spotify",
        "artist_name": "Radiohead",
        "artist_provider_id": "4Z8W4fKeB5YxbusRsdQVPb",
        "album_title": "Preview Album", "album_provider_id": "654321",
        "track_title": "Preview Song", "track_provider_id": "987654",
        "track_number": 3, "disc_number": 1, "monitored": True,
    }).get_json()

    with _conn(db) as conn:
        artist = conn.execute(
            "SELECT monitored, spotify_id FROM lib2_artists WHERE id=?",
            (body["artist_id"],)).fetchone()
        album = conn.execute(
            "SELECT monitored, external_ids FROM lib2_albums WHERE id=?",
            (body["album_id"],)).fetchone()
        track = conn.execute(
            "SELECT monitored, track_number, external_ids FROM lib2_tracks WHERE id=?",
            (body["track_id"],)).fetchone()
        rule = conn.execute(
            "SELECT monitored, provenance FROM lib2_monitor_rules "
            "WHERE entity_type='track' AND entity_id=?", (body["track_id"],)
        ).fetchone()
        wanted = conn.execute(
            "SELECT wanted FROM lib2_wanted_tracks WHERE track_id=?",
            (body["track_id"],)).fetchone()

    assert body["monitored"] is True
    assert (artist["monitored"], artist["spotify_id"]) == (
        0, "4Z8W4fKeB5YxbusRsdQVPb")
    assert album["monitored"] == 0 and "654321" in album["external_ids"]
    assert (track["monitored"], track["track_number"]) == (1, 3)
    assert "987654" in track["external_ids"]
    assert (rule["monitored"], rule["provenance"]) == (1, "user_explicit")
    assert wanted["wanted"] == 1
    assert db.wishlist_adds[-1]["user_initiated"] is True


def test_discovery_track_resolves_new_rows_against_every_provider(api, monkeypatch):
    """A row created from one provider's payload knows one provider, and
    everything downstream (tracklist resolution, artwork, matching) walks the
    stored ids — so a release that only Spotify knows is effectively
    unmatched. Only genuinely NEW rows are enriched; re-bookmarking must not
    re-walk every provider."""
    client, _db, ids = api
    scheduled = []
    from core.library2 import native_enrich

    monkeypatch.setattr(native_enrich, "schedule_native_entity_enrich",
                        lambda _db, targets, **_kw: scheduled.append(list(targets)))

    payload = {"source": "spotify", "artist_name": "Drake",
               "artist_provider_id": "sp-drake", "track_title": "Brand New",
               "album_title": "Brand New Album"}
    first = client.post("/api/library/v2/discovery/track", json=payload).get_json()
    client.post("/api/library/v2/discovery/track", json=payload)

    assert scheduled[0] == [("album", first["album_id"]), ("track", first["track_id"])]
    assert len(scheduled) == 1, "an already-known release must not be re-enriched"
    assert first["album_id"] != ids["views"]


def test_discovery_track_marks_a_new_release_as_provider_only(api, monkeypatch):
    """`find_or_create_album` defaults new rows to origin='library' ("has/had
    files") because it was written for the post-download path. A release the
    user bookmarked one track of has no files at all, and calling it a library
    release made the UI treat it as complete — so it never fetched the rest of
    its tracklist and stayed a one-track album."""
    client, db, _ids = api
    from core.library2 import native_enrich

    monkeypatch.setattr(native_enrich, "schedule_native_entity_enrich",
                        lambda *_a, **_k: None)

    body = client.post("/api/library/v2/discovery/track", json={
        "source": "deezer", "artist_name": "Justin Bieber",
        "track_title": "That Should Be Me", "album_title": "My World 2.0",
        "album_provider_id": "512013",
    }).get_json()

    with closing(_conn(db)) as conn:
        album = conn.execute(
            "SELECT origin, external_ids FROM lib2_albums WHERE id=?",
            (body["album_id"],)).fetchone()
    assert album["origin"] == "discography"
    # And it keeps the identity it was created from, so the tracklist can
    # actually be resolved later.
    assert "512013" in album["external_ids"]


def test_discovery_enrich_only_walks_configured_providers(api, monkeypatch):
    """Walking an unconfigured provider is not merely wasted work: Tidal's
    client starts an interactive login, so the background enrich popped an
    OAuth tab in the user's browser seconds after they clicked Bookmark."""
    client, db, _ids = api
    db.configured_match_services = {"spotify", "deezer"}
    seen = {}
    from core.library2 import native_enrich

    monkeypatch.setattr(
        native_enrich, "schedule_native_entity_enrich",
        lambda _db, targets, services=None: seen.update(services=services))

    client.post("/api/library/v2/discovery/track", json={
        "source": "spotify", "artist_name": "Drake", "track_title": "New One",
    })

    assert seen["services"] == {"spotify", "deezer"}


def _record_tracklist_resolves(monkeypatch, result=("t",), chain=None):
    """Capture the album ids the background resolver is handed.

    Also stubs the follow-up chain: the real one arms a debounce timer and
    walks providers, neither of which belongs in a route test.
    """
    from core.library2 import completeness, native_enrich, track_reconcile_trigger

    seen = []

    def _fake(_cfg, _conn, album_id):
        seen.append(album_id)
        return list(result) if result else None

    monkeypatch.setattr(completeness, "resolve_tracklist", _fake)
    monkeypatch.setattr(
        native_enrich, "enrich_native_entity_all_services",
        lambda _conn, entity, eid, **_kw: (
            chain.append(("enrich", entity, eid)) if chain is not None else None) or {})
    monkeypatch.setattr(
        track_reconcile_trigger, "schedule_album_track_reconcile",
        lambda _db, album_id, _cfg=None, **_kw: (
            chain.append(("reconcile", album_id)) if chain is not None else None) or True)
    return seen


def test_resolved_tracklist_gets_every_provider_id_it_can(api, monkeypatch):
    """`fetch_album_tracklist` stops at the first provider that answers, so a
    release confirmed at four providers still got single-provider tracks. The
    album is enriched first, then the exact-provider reconcile merges the
    track ids from each confirmed provider tracklist (guide §2.5) — a chain
    that previously only ever ran after an import."""
    client, _db, ids = api
    chain = []
    resolved = _record_tracklist_resolves(monkeypatch, chain=chain)

    client.get(f"/api/library/v2/albums/{ids['single']}?resolve=1")
    _drain(resolved)
    for _ in _patience():
        if len(chain) >= 2:
            break
        time.sleep(0.01)

    assert chain == [("enrich", "album", ids["single"]), ("reconcile", ids["single"])]


def _drain(seen, expect=1, timeout=5.0):
    """The resolve runs off the request thread now, so give it a moment."""
    deadline = time.time() + timeout
    while len(seen) < expect and time.time() < deadline:
        time.sleep(0.01)
    if expect == 0:
        time.sleep(0.1)
    return seen


def test_album_resolve_answers_immediately_and_reports_pending(api, monkeypatch):
    """A provider tracklist walk must never happen on the request thread: it
    hung the page for as long as the providers took, and — because it also
    writes — held SQLite's single write lock long enough to fail every other
    request with "database is locked"."""
    client, db, ids = api
    started = threading.Event()
    release = threading.Event()
    from core.library2 import completeness
    _record_tracklist_resolves(monkeypatch)  # stub Enrich/reconcile as well

    def _slow(_cfg, _conn, _album_id):
        started.set()
        release.wait(timeout=5)
        return ["t"]

    monkeypatch.setattr(completeness, "resolve_tracklist", _slow)

    began = time.time()
    body = client.get(f"/api/library/v2/albums/{ids['single']}?resolve=1").get_json()
    elapsed = time.time() - began

    assert started.wait(timeout=5), "resolve never ran"
    assert elapsed < 2, f"request waited {elapsed:.1f}s on the provider walk"
    assert body["album"]["tracklist_sync"]["status"] == "pending"
    release.set()


def test_a_resolve_in_flight_always_answers_pending(api, monkeypatch):
    """The page polls only while the answer says pending. A resolve an earlier
    open started did not flag later answers, so the tracks appeared only after
    leaving and reopening the album."""
    client, db, ids = api
    started, release = threading.Event(), threading.Event()
    from core.library2 import completeness
    _record_tracklist_resolves(monkeypatch)

    def _slow(_cfg, _conn, _album_id):
        started.set()
        release.wait(timeout=5)
        return ["t"]

    monkeypatch.setattr(completeness, "resolve_tracklist", _slow)
    client.get(f"/api/library/v2/albums/{ids['single']}?resolve=1")
    assert started.wait(timeout=5)
    with closing(_conn(db)) as conn:
        conn.execute("UPDATE lib2_albums SET tracklist_status='idle' WHERE id=?", (ids["single"],))
        conn.commit()
    body = client.get(f"/api/library/v2/albums/{ids['single']}?resolve=1").get_json()
    release.set()
    assert body["album"]["tracklist_sync"]["status"] == "pending"


def test_album_resolve_stops_polling_when_no_provider_answers(api, monkeypatch):
    """Leaving the row 'pending' would make the client poll forever for a
    tracklist that does not exist anywhere."""
    client, db, ids = api
    resolved = _record_tracklist_resolves(monkeypatch, result=None)

    client.get(f"/api/library/v2/albums/{ids['single']}?resolve=1")
    _drain(resolved)

    with closing(_conn(db)) as conn:
        for _ in _patience():
            status = conn.execute(
                "SELECT tracklist_status FROM lib2_albums WHERE id=?",
                (ids["single"],)).fetchone()[0]
            if status != "pending":
                break
            time.sleep(0.01)
    assert status == "failed"


# --- catalogue reset (migration testing) ---------------------------------


def _table_count(db, table: str) -> int:
    with closing(_conn(db)) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_reset_empties_the_catalogue_and_rearms_the_migration(api):
    """Wipe lib2 and let the automatic migration rebuild it on the next start.

    This is what makes an upgrade actually testable: without it the only way
    back to "not migrated yet" is editing the database by hand.
    """
    client, db, _ids = api
    assert _table_count(db, "lib2_artists") > 0

    from core.library2 import bootstrap as lib2_bootstrap
    owner = lib2_bootstrap.try_claim(db)
    lib2_bootstrap.mark_done(db, owner, watermark="whatever")
    assert lib2_bootstrap.get_state(db)["status"] == "done"

    response = client.post("/api/library/v2/reset")

    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert body["cleared"]["lib2_artists"] > 0
    for table in ("lib2_artists", "lib2_albums", "lib2_tracks", "lib2_track_files"):
        assert _table_count(db, table) == 0

    state = lib2_bootstrap.get_state(db)
    assert state["status"] == "pending"
    assert state["source_watermark"] is None
    assert state["resume_stage"] is None


def test_reset_keeps_the_tables_that_are_not_the_catalogue(api):
    client, db, _ids = api
    with closing(_conn(db)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO lib2_ui_preferences(id, preferences_json) "
            "VALUES(1, '{\"artistColumns\": []}')"
        )
        conn.commit()

    client.post("/api/library/v2/reset")

    # Column layouts are the user's, not the catalogue's; the bootstrap row is
    # a control record that is re-armed rather than deleted.
    assert _table_count(db, "lib2_ui_preferences") == 1
    assert _table_count(db, "lib2_bootstrap_state") == 1


def test_reset_is_admin_only(api):
    client, db, _ids = api
    db.active_profile = 2

    response = client.post("/api/library/v2/reset")

    assert response.status_code == 403
    assert _table_count(db, "lib2_artists") > 0


def test_reset_refuses_while_a_migration_holds_the_claim(api):
    client, db, _ids = api
    from core.library2 import bootstrap as lib2_bootstrap
    owner = lib2_bootstrap.try_claim(db)
    lib2_bootstrap.heartbeat(db, owner, stage="tracks", current=1, total=9)

    response = client.post("/api/library/v2/reset")

    assert response.status_code == 409
    assert _table_count(db, "lib2_artists") > 0


def test_reset_only_ever_touches_lib2_tables(api):
    """The migration's SOURCE must survive its own reset.

    The legacy library, the watchlist and the wishlist are what lib2 is built
    FROM. Clearing them would not reset the test, it would remove what is being
    tested — so the sweep is scoped to lib2_* and nothing else, by construction.
    """
    client, _db, _ids = api

    body = client.post("/api/library/v2/reset").get_json()

    assert body["cleared"]
    assert all(table.startswith("lib2_") for table in body["cleared"])


def test_reset_leaves_the_append_only_history_intact(api):
    client, db, ids = api
    with closing(_conn(db)) as conn:
        conn.execute(
            "INSERT INTO lib2_entity_history"
            "(event_type, subject_type, subject_id, to_entity_type, "
            " to_entity_id, change_source) "
            "VALUES('entity_moved', 'artist', ?, 'artist', ?, 'database_write')",
            (ids["artist"], ids["artist"]),
        )
        conn.commit()

    assert client.post("/api/library/v2/reset").status_code == 200

    with closing(_conn(db)) as conn:
        survived = conn.execute(
            "SELECT COUNT(*) FROM lib2_entity_history WHERE event_type='entity_moved'"
        ).fetchone()[0]
    assert survived == 1


# --- discography refresh runs as a background job ------------------------


def _await_job(client, job_id, timeout=10.0):
    import time as _t
    deadline = _t.time() + timeout
    while _t.time() < deadline:
        state = client.get(
            "/api/library/v2/jobs/status", query_string={"job_id": job_id},
        ).get_json()
        if not state.get("running"):
            return state
        _t.sleep(0.02)
    raise AssertionError("job never finished")


def test_discography_refresh_answers_immediately_with_a_job(api, monkeypatch):
    """A provider catalogue walk must not be answered on the request thread.

    Measured against a real library, one prolific artist is ~55 seconds of
    provider I/O — past any client timeout worth setting, so the browser
    reported a failure for work the server went on to finish.
    """
    import threading

    client, _db, ids = api
    release = threading.Event()

    def _slow_refresh(*_a, **_k):
        assert release.wait(timeout=5.0), "refresh was called but never released"
        return ({"added": 3, "enriched": 1, "removed": 0, "total": 4,
                 "source": "spotify", "auto_monitor_album_ids": [7, 8]}, 2)

    monkeypatch.setattr(
        "core.library2.discography.refresh_artist_discography", _slow_refresh)

    response = client.post(
        f"/api/library/v2/artists/{ids['artist']}/discography/refresh")

    # Answered while the walk is still blocked.
    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    assert body["job_id"]

    release.set()
    state = _await_job(client, body["job_id"])
    assert state["error"] is None
    assert state["result"]["added"] == 3
    assert state["result"]["source"] == "spotify"
    assert state["result"]["auto_monitored_releases"] == 2
    assert state["result"]["auto_monitor_mirrored"] == 2


def test_discography_refresh_reports_failure_through_the_job(api, monkeypatch):
    client, _db, ids = api

    def _boom(*_a, **_k):
        raise RuntimeError("provider unreachable")

    monkeypatch.setattr(
        "core.library2.discography.refresh_artist_discography", _boom)

    body = client.post(
        f"/api/library/v2/artists/{ids['artist']}/discography/refresh").get_json()
    state = _await_job(client, body["job_id"])

    assert "provider unreachable" in state["error"]


def test_discography_refresh_reports_a_missing_artist_through_the_job(api, monkeypatch):
    client, _db, ids = api

    def _missing(*_a, **_k):
        raise ValueError("no such artist")

    monkeypatch.setattr(
        "core.library2.discography.refresh_artist_discography", _missing)

    body = client.post(
        f"/api/library/v2/artists/{ids['artist']}/discography/refresh").get_json()
    state = _await_job(client, body["job_id"])

    assert state["error"] == "Artist not found"


def test_second_refresh_of_the_same_artist_joins_the_running_job(api, monkeypatch):
    """A double-click must not start a second walk over the same catalogue —
    while a different artist may still be refreshed at the same time."""
    import threading

    client, _db, ids = api
    release = threading.Event()
    calls = []

    def _slow_refresh(_db_arg, artist_id, *_a, **_k):
        calls.append(artist_id)
        assert release.wait(timeout=5.0)
        return ({"added": 0, "enriched": 0, "removed": 0, "total": 0,
                 "auto_monitor_album_ids": []}, 0)

    monkeypatch.setattr(
        "core.library2.discography.refresh_artist_discography", _slow_refresh)

    first = client.post(
        f"/api/library/v2/artists/{ids['artist']}/discography/refresh").get_json()
    second = client.post(
        f"/api/library/v2/artists/{ids['artist']}/discography/refresh")

    assert second.status_code == 409
    assert second.get_json()["job_id"] == first["job_id"]

    release.set()
    _await_job(client, first["job_id"])
    assert calls == [ids["artist"]]


def test_ui_preferences_write_fails_fast_when_the_database_is_busy(api):
    """Cosmetic writes must not queue behind the full busy timeout.

    One of these fires per column-resize settle. Waiting 30s for each pins a
    request worker on a write nobody is waiting for, so a wedged database turns
    a page of table headers into a dozen stuck workers. The click is lost
    instead; the next one re-sends the same state.
    """
    import sqlite3 as _sqlite3

    client, db, _ids = api
    holder = db._get_connection()
    holder.execute("PRAGMA busy_timeout = 0")
    holder.execute("BEGIN IMMEDIATE")
    try:
        response = client.put(
            "/api/library/v2/ui-preferences",
            json={"artist_table": {"columns": {"albums": False}}},
        )
    finally:
        holder.rollback()
        holder.close()

    assert response.status_code == 503
    assert "busy" in response.get_json()["error"].lower()
    assert isinstance(_sqlite3.OperationalError, type)


def test_ui_preferences_write_still_works_normally(api):
    client, _db, _ids = api

    response = client.put(
        "/api/library/v2/ui-preferences",
        json={"artist_table": {"columns": {"albums": False}}},
    )

    assert response.status_code == 200
    assert response.get_json()["success"] is True


# ---------------------------------------------------------------------------
# L2-009: the manual import needs its own lease guard
# ---------------------------------------------------------------------------


def _quiet_import(monkeypatch, *, on_import=None):
    """Patch the manual import down to a run that reports no progress at all."""
    from core.library2 import artwork, completeness, importer, tag_cache

    def _import(*_a, **_kw):
        if on_import is not None:
            on_import()
        return {"artists": 1, "albums": 1, "tracks": 1}

    monkeypatch.setattr(importer, "import_legacy_library", _import)
    monkeypatch.setattr(completeness, "precache_tracklists", lambda *a, **kw: 0)
    monkeypatch.setattr(tag_cache, "precache_tag_cache", lambda *a, **kw: {})
    monkeypatch.setattr(artwork, "precache_all_artwork",
                        lambda *a, **kw: {"artists": 0, "albums": 0})


def _reset_import_state():
    from api import library_v2 as api_module
    api_module._import_state.update(running=False, stage=None, current=0, total=0,
                                    stats=None, error=None, finished_at=None)
    api_module._reset_artwork_cache_state()


def _await_idle(client, timeout=3):
    deadline = time.monotonic() + timeout
    state = None
    while time.monotonic() < deadline:
        state = client.get("/api/library/v2/import/status").get_json()
        if state and not state["running"]:
            return state
        time.sleep(0.01)
    return state


def test_manual_import_holds_the_lease_without_any_progress_callback(api, monkeypatch):
    """The endpoint's heartbeat rides on progress reports, and the post-import
    stages report every few dozen items. A silent stage longer than the 600s
    stale window let a second process take the claim mid-run."""
    from core.library2 import bootstrap as lib2_bootstrap

    client, _db, _ids = api
    beats = []

    class _RecordingKeepalive:
        def __init__(self, database, owner_token, interval):
            self.owner_token = owner_token
            beats.append(self)
            self.started = False
            self.stopped = False

        def start(self):
            self.started = True
            return self

        def stop(self):
            self.stopped = True

    monkeypatch.setattr(lib2_bootstrap, "ClaimKeepalive", _RecordingKeepalive)
    _quiet_import(monkeypatch)
    _reset_import_state()

    assert client.post("/api/library/v2/import", json={}).status_code == 200
    state = _await_idle(client)

    assert state is not None and state["stage"] == "done"
    assert len(beats) == 1
    assert beats[0].started and beats[0].stopped


def test_a_lost_lease_fails_the_manual_import_instead_of_reporting_done(api, monkeypatch):
    """``mark_done`` returning False means another process owns the persisted
    run. Ignoring it put two finalizers on the same library while the UI showed
    a clean success."""
    from core.library2 import artwork
    from core.library2 import bootstrap as lib2_bootstrap

    client, _db, _ids = api
    artwork_calls = []

    monkeypatch.setattr(lib2_bootstrap, "mark_done", lambda *a, **kw: False)
    monkeypatch.setattr(lib2_bootstrap, "mark_failed", lambda *a, **kw: True)
    _quiet_import(monkeypatch)
    monkeypatch.setattr(
        artwork, "precache_all_artwork",
        lambda *a, **kw: artwork_calls.append(1) or {"artists": 0, "albums": 0})
    _reset_import_state()

    assert client.post("/api/library/v2/import", json={}).status_code == 200
    state = _await_idle(client)

    assert state is not None
    assert state["stage"] == "failed"
    assert "lease" in (state["error"] or "").lower()
    assert artwork_calls == []


def test_import_refuses_a_repeat_run_over_a_converged_library(api):
    """The Import tile posts with no confirmation at all. Once the migration is
    done and the legacy source has not grown, another run is pure risk — it
    re-applies a frozen snapshot over rows lib2 has healed since. The automatic
    bootstrap already declines this exact case (``skipped: already_done``); the
    manual endpoint used to claim straight past it."""
    from core.library2 import bootstrap as lib2_bootstrap

    client, db, _ids = api
    owner = lib2_bootstrap.try_claim(db)
    assert owner
    assert lib2_bootstrap.mark_done(
        db, owner, watermark=lib2_bootstrap.source_watermark(db))

    response = client.post("/api/library/v2/import", json={})

    assert response.status_code == 409
    assert "already" in response.get_json()["error"].lower()


def test_import_runs_when_the_state_says_done_but_the_catalogue_is_empty(
        api, monkeypatch):
    """The refusal reads a state ROW, and the state row is a claim about lib2 —
    not lib2. They come apart: the documented DB-reset wipes the catalogue
    tables and leaves ``lib2_bootstrap_state`` standing, a finalize killed
    partway marks done over a half-empty catalogue, and iss29-A01 is the
    marked-done-imported-nothing shape outright.

    In every one of those a first upgrader sees an empty library, presses the
    only button the empty state offers, and was told forever to send a flag the
    Import tile cannot send. An empty catalogue has nothing stale to protect."""
    from core.library2 import artwork, bootstrap as lib2_bootstrap, completeness
    from core.library2 import importer, tag_cache
    from api import library_v2 as api_module

    client, db, _ids = api
    owner = lib2_bootstrap.try_claim(db)
    assert lib2_bootstrap.mark_done(
        db, owner, watermark=lib2_bootstrap.source_watermark(db))

    conn = db._get_connection()
    conn.execute("DELETE FROM lib2_album_artists")
    conn.execute("DELETE FROM lib2_albums")
    conn.execute("DELETE FROM lib2_artists")
    conn.commit()
    conn.close()

    monkeypatch.setattr(importer, "import_legacy_library",
                        lambda *_a, **_k: {"artists": 0, "albums": 0, "tracks": 0})
    monkeypatch.setattr(completeness, "precache_tracklists", lambda *_a, **_k: 0)
    monkeypatch.setattr(tag_cache, "precache_tag_cache", lambda *_a, **_k: {})
    monkeypatch.setattr(artwork, "precache_all_artwork", lambda *_a, **_k: {})
    api_module._import_state.update(running=False, stage=None, current=0, total=0,
                                    stats=None, error=None, finished_at=None)
    api_module._reset_artwork_cache_state()

    response = client.post("/api/library/v2/import", json={})

    assert response.status_code == 200

    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if not client.get("/api/library/v2/import/status").get_json()["running"]:
            break
        time.sleep(0.01)


def _drop_older_library(db):
    conn = db._get_connection()
    for legacy in ("artists", "albums", "tracks"):
        conn.execute(f"DROP TABLE IF EXISTS {legacy}")
    conn.commit()
    conn.close()


def test_a_fresh_install_has_nothing_to_import_and_is_not_marked_failed(api, monkeypatch):
    """#2062: a new install has no older library. Import library started the
    legacy import anyway, it failed on the missing tables ("legacy table is
    missing required columns: id, name"), and the failed row made the page say
    the upgrade had failed and everything was paused."""
    from api import library_v2 as api_module
    from core.library2 import bootstrap as lib2_bootstrap, importer

    client, db, _ids = api
    _drop_older_library(db)
    ran = []
    monkeypatch.setattr(importer, "import_legacy_library",
                        lambda *_a, **_k: ran.append(1) or {})
    api_module._import_state.update(running=False, stage=None, current=0, total=0,
                                    stats=None, error=None, finished_at=None)

    response = client.post("/api/library/v2/import", json={})

    assert response.status_code == 409
    assert response.get_json()["code"] == "nothing_to_import"
    assert not ran
    assert lib2_bootstrap.get_state(db).get("status") != "failed"
    status = client.get("/api/library/v2/import/status").get_json()
    assert status["has_legacy_source"] is False and status["running"] is False
    # reset and force have nothing to read either
    assert client.post("/api/library/v2/import",
                       json={"reset": True}).get_json()["code"] == "nothing_to_import"
    assert client.post("/api/library/v2/import",
                       json={"force": True}).get_json()["code"] == "nothing_to_import"


def test_a_failure_an_earlier_build_left_on_a_fresh_install_is_cleared(api):
    from core.library2 import bootstrap as lib2_bootstrap

    client, db, _ids = api
    _drop_older_library(db)
    owner = lib2_bootstrap.try_claim(db)
    assert lib2_bootstrap.mark_failed(
        db, owner, "legacy table is missing required columns: id, name")
    assert lib2_bootstrap.get_state(db)["status"] == "failed"

    status = client.get("/api/library/v2/import/status").get_json()

    assert status["bootstrap"]["status"] == "waiting_for_source"
    assert not status["bootstrap"].get("last_error")


def test_a_real_upgrade_failure_is_not_cleared(api):
    from core.library2 import bootstrap as lib2_bootstrap

    client, db, _ids = api          # the older tables are there
    owner = lib2_bootstrap.try_claim(db)
    lib2_bootstrap.mark_failed(db, owner, "disk full")

    status = client.get("/api/library/v2/import/status").get_json()

    assert status["has_legacy_source"] is True
    assert status["bootstrap"]["status"] == "failed"
    assert status["bootstrap"]["last_error"] == "disk full"
    assert lib2_bootstrap.settle_failed_without_source(db) is False


def test_the_repeat_run_refusal_is_machine_readable(api):
    """The message names ``force`` as the way through, so the Import tile has to
    be able to tell THIS refusal from every other failure to offer it. Matching
    on the prose would break the moment the wording is edited."""
    from core.library2 import bootstrap as lib2_bootstrap

    client, db, _ids = api
    owner = lib2_bootstrap.try_claim(db)
    assert lib2_bootstrap.mark_done(
        db, owner, watermark=lib2_bootstrap.source_watermark(db))

    response = client.post("/api/library/v2/import", json={})

    assert response.status_code == 409
    assert response.get_json()["code"] == "already_completed"


def test_a_forced_import_still_runs_over_a_converged_library(api, monkeypatch):
    """The guard is a safety net, not a wall: an explicit ``force`` still runs
    (and so does ``reset``, which wipes the tables first anyway)."""
    from core.library2 import artwork, bootstrap as lib2_bootstrap, completeness
    from core.library2 import importer, tag_cache
    from api import library_v2 as api_module

    client, db, _ids = api
    owner = lib2_bootstrap.try_claim(db)
    assert lib2_bootstrap.mark_done(
        db, owner, watermark=lib2_bootstrap.source_watermark(db))

    monkeypatch.setattr(importer, "import_legacy_library",
                        lambda *_a, **_k: {"artists": 0, "albums": 0, "tracks": 0})
    monkeypatch.setattr(completeness, "precache_tracklists", lambda *_a, **_k: 0)
    monkeypatch.setattr(tag_cache, "precache_tag_cache", lambda *_a, **_k: {})
    monkeypatch.setattr(artwork, "precache_all_artwork", lambda *_a, **_k: {})
    api_module._import_state.update(running=False, stage=None, current=0, total=0,
                                    stats=None, error=None, finished_at=None)
    api_module._reset_artwork_cache_state()

    response = client.post("/api/library/v2/import", json={"force": True})

    assert response.status_code == 200

    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if not client.get("/api/library/v2/import/status").get_json()["running"]:
            break
        time.sleep(0.01)


def test_the_pass_after_an_import_is_never_one_persons_library(api, monkeypatch):
    """#3067: it merges twins once per import. run inside the library the admin
    had picked, it looked at that one alone and was marked done for the rest"""
    import threading
    from core.library2 import artwork, bootstrap as lib2_bootstrap, completeness
    from core.library2 import importer, tag_cache
    from core.library_scope import current_library_scope, reset_library_scope, set_library_scope
    from api import library_v2 as api_module

    client, _db, _ids = api
    scopes = {}
    ran = threading.Event()

    def converge(*_a, **_k):
        scopes["after"] = current_library_scope()
        ran.set()
        return {}

    def run_import(*_a, **_k):
        scopes["import"] = current_library_scope()
        return {"artists": 0, "albums": 0, "tracks": 0}

    monkeypatch.setattr(importer, "import_legacy_library", run_import)
    monkeypatch.setattr(completeness, "precache_tracklists", lambda *_a, **_k: 0)
    monkeypatch.setattr(tag_cache, "precache_tag_cache", lambda *_a, **_k: {})
    monkeypatch.setattr(artwork, "precache_all_artwork", lambda *_a, **_k: {})
    monkeypatch.setattr(lib2_bootstrap, "run_deferred_backfills", converge)
    api_module._import_state.update(running=False, stage=None, current=0, total=0,
                                    stats=None, error=None, finished_at=None)
    api_module._reset_artwork_cache_state()

    token = set_library_scope(7)
    try:
        assert client.post("/api/library/v2/import", json={"force": True}).status_code == 200
    finally:
        reset_library_scope(token)

    assert ran.wait(5)
    assert scopes == {"import": 7, "after": "shared"}


def test_a_manual_match_fetches_the_new_releases_credits(api, monkeypatch):
    """3.6.1 queued a credit refetch on a rematch; the native route asks for
    the new match's guests after it commits, and a clear asks for nothing."""
    from core.library2 import provider_credits
    client, _db, ids = api
    calls = []
    monkeypatch.setattr(provider_credits, "schedule_match_credits",
                        lambda database, *a: calls.append(a))

    assert client.put(f"/api/library/v2/albums/{ids['views']}/manual-match",
                      json={"service": "spotify", "service_id": "sp-views-2"}
                      ).status_code == 200
    assert client.delete(f"/api/library/v2/albums/{ids['views']}/manual-match",
                         json={"service": "spotify"}).status_code == 200

    assert calls == [("albums", ids["views"], "spotify", "sp-views-2")]


def test_a_manual_album_match_pins_and_locks_that_release(api):
    """#758 on the native route: the album the user matched is the canonical
    release every tool reads, and the default edition names it (A01)."""
    client, db, ids = api

    response = client.put(
        f"/api/library/v2/albums/{ids['views']}/manual-match",
        json={"service": "spotify", "service_id": "sp-views-regular"},
    )
    assert response.status_code == 200

    conn = _conn(db)
    pin = conn.execute(
        "SELECT canonical_source, canonical_album_id, canonical_locked FROM lib2_albums "
        "WHERE id=?", (ids["views"],)).fetchone()
    edition = conn.execute(
        "SELECT spotify_id FROM lib2_release_editions WHERE release_group_id=? "
        "AND is_default=1", (ids["views"],)).fetchone()
    conn.close()
    assert tuple(pin) == ("spotify", "sp-views-regular", 1)
    assert edition["spotify_id"] == "sp-views-regular"

    assert client.delete(
        f"/api/library/v2/albums/{ids['views']}/manual-match",
        json={"service": "spotify"},
    ).status_code == 200
    conn = _conn(db)
    pin = conn.execute("SELECT canonical_album_id FROM lib2_albums WHERE id=?",
                       (ids["views"],)).fetchone()
    conn.close()
    assert pin[0] is None


def test_the_library_can_be_browsed_by_album(api):
    """A07: upstream's album browse on the native catalogue."""
    client, db, ids = api
    conn = _conn(db)
    conn.execute("UPDATE lib2_albums SET origin='library', year=2016 WHERE id=?", (ids["views"],))
    # Membership is a file or monitor intent, not the row's origin: the EP has
    # no file but is wanted; the single has neither.
    conn.execute("UPDATE lib2_albums SET origin='library', year=2015, monitored=1 WHERE id=?",
                 (ids["ep"],))
    conn.execute("UPDATE lib2_albums SET origin='library', monitored=0 WHERE id=?", (ids["single"],))
    conn.commit()
    conn.close()

    body = client.get("/api/library/v2/albums?sort=year_desc").get_json()
    assert [a["title"] for a in body["albums"]] == ["Views", "Best EP"]
    views = body["albums"][0]
    assert views["artist_name"] == "Drake" and views["tracks_present"] == 1

    assert [a["title"] for a in client.get(
        "/api/library/v2/albums?sort=title&search=ep").get_json()["albums"]] == ["Best EP"]
    assert client.get("/api/library/v2/albums?limit=0").status_code == 400


def test_the_songs_section_lists_owned_songs_with_catalogue_ids(api):
    """Upstream #1906 on Library v2: a song is a catalogue track with a live
    file; its cover comes through the artwork endpoint and its copies are its
    files, one row each."""
    client, _db, ids = api
    body = client.get("/api/library/v2/songs?search=one").get_json()
    assert body["success"] and [s["id"] for s in body["songs"]] == [ids["album_track"]]
    song = body["songs"][0]
    assert song["album_id"] == ids["views"] and song["format"] == "FLAC"
    assert song["album_thumb_url"].startswith("/api/library/v2/artwork/album/")
    assert song["liked"] is False and song["copies"] == 1
    # a row names the file it shows: its delete acts on that file alone
    assert song["file_id"] in song["file_ids"]
    copies = client.get(f"/api/library/v2/songs/{ids['album_track']}/copies").get_json()
    assert [c["file_path"] for c in copies["copies"]] == ["/m/one-dance.flac"]
    assert client.get("/api/library/v2/songs?limit=501").status_code == 400


def test_a_profile_that_hides_explicit_music_never_sees_it_listed(api, monkeypatch):
    """the songs list, quick search and the albums list showed a kids profile
    explicit songs the stream then refused (403): tapping one did nothing and
    a queue stopped dead. hidden from the lists too; everyone else sees them"""
    client, _db, ids = api
    conn = row_conn(_db.database_path)
    conn.execute("UPDATE lib2_albums SET explicit = 1 WHERE id = ?", (ids["views"],))
    conn.commit()
    conn.close()
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: False)
    assert [s["id"] for s in client.get("/api/library/v2/songs?search=one").get_json()["songs"]] == [ids["album_track"]]
    assert "Views" in [a["title"] for a in client.get("/api/library/v2/albums?sort=title").get_json()["albums"]]

    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    assert client.get("/api/library/v2/songs?search=one").get_json()["songs"] == []
    assert "Views" not in [a["title"] for a in client.get("/api/library/v2/albums?sort=title").get_json()["albums"]]
    quick = client.get("/api/library/v2/quick-search?q=one").get_json()
    assert ids["album_track"] not in [s["id"] for s in quick["songs"]]
    assert ids["views"] not in [a["id"] for a in quick["albums"]]
    assert ids["views"] not in [a["id"] for a in client.get("/api/library/v2/recent-albums").get_json()["albums"]]


def test_hidden_songs_dont_use_up_a_quick_search(api, monkeypatch):
    """the explicit songs came first and were taken out after the cut, so a
    kid's search showed nothing while clean songs were right behind them"""
    from tests import lib2_seed
    client, db, _ids = api
    conn = _conn(db)
    for n in range(4):
        lib2_seed.track(conn, "Zed Quartet", "Loud", f"Zed {n}", explicit=1 if n < 2 else 0, play_count=9 - n)
    conn.commit()
    conn.close()
    ask = lambda: [s["title"] for s in client.get(  # noqa: E731
        "/api/library/v2/quick-search?q=zed&songs=2").get_json()["songs"]]
    assert ask() == ["Zed 0", "Zed 1"]
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    assert ask() == ["Zed 2", "Zed 3"]


def test_hidden_songs_dont_starve_paged_songs_list_or_deep_quick_search(api, monkeypatch):
    """Filtering explicit tracks AFTER SQL LIMIT starved page 1 whenever an
    artist's catalog was mostly explicit (e.g. 47 of 50 rows stripped, leaving
    3 songs while dozens of clean songs sat on later pages) and reported an
    inflated total_count. Filtering in SQL keeps pages full and counts exact."""
    from tests import lib2_seed
    client, db, _ids = api
    conn = _conn(db)
    # 10 explicit tracks (both track-level and album-level explicit) ahead of 3 clean tracks
    for n in range(10):
        lib2_seed.track(conn, "Bunny Artist", f"Loud {n}", f"Bunny {n:02d}",
                        explicit=1, play_count=50 - n)
    for n in range(3):
        lib2_seed.track(conn, "Bunny Artist", "Clean Single", f"Bunny Clean {n}",
                        explicit=0, play_count=5 - n)
    conn.commit()
    conn.close()

    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    p1 = client.get("/api/library/v2/songs?search=bunny&owned_only=1&limit=2&page=1").get_json()
    assert p1["success"]
    assert [s["title"] for s in p1["songs"]] == ["Bunny Clean 0", "Bunny Clean 1"]
    assert p1["pagination"]["total_count"] == 3
    assert p1["pagination"]["total_pages"] == 2
    assert p1["pagination"]["has_next"] is True

    p2 = client.get("/api/library/v2/songs?search=bunny&owned_only=1&limit=2&page=2").get_json()
    assert [s["title"] for s in p2["songs"]] == ["Bunny Clean 2"]
    assert p2["pagination"]["has_next"] is False

    # Quick search also finds clean tracks even behind >3x explicit tracks.
    qs = client.get("/api/library/v2/quick-search?q=bunny&songs=2").get_json()
    assert [s["title"] for s in qs["songs"]] == ["Bunny Clean 0", "Bunny Clean 1"]

    # Unfiltered songs count also reflects clean-only total accurately.
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: False)
    unfiltered_all = client.get("/api/library/v2/songs?limit=1").get_json()["pagination"]["total_count"]
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    unfiltered_clean = client.get("/api/library/v2/songs?limit=1").get_json()["pagination"]["total_count"]
    assert unfiltered_all - unfiltered_clean >= 10


def test_hidden_albums_and_artists_dont_starve_a_page(api, monkeypatch):
    """the same for the other two lists (#3233): a page is cut from what the
    profile may see, and the total counts only that"""
    from tests import lib2_seed
    client, db, _ids = api
    conn = _conn(db)
    for n in range(6):
        # an explicit release, and artists who have nothing else
        t = lib2_seed.track(conn, f"Zzz Loud {n}", f"Zzz A Loud {n}", "x", explicit=1)
        conn.execute("UPDATE lib2_albums SET explicit=1 WHERE id=(SELECT album_id FROM lib2_tracks WHERE id=?)", (t,))
    for n in range(3):
        lib2_seed.track(conn, f"Zzz Mild {n}", f"Zzz B Mild {n}", "x", explicit=0)
    conn.commit()
    conn.close()

    def ask(what, page):
        got = client.get(f"/api/library/v2/{what}?search=zzz&limit=2&page={page}").get_json()
        return [r.get("title") or r["name"] for r in got[what]], got["pagination"]

    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: False)
    assert ask("albums", 1)[1]["total_count"] == 9
    assert ask("artists", 1)[1]["total_count"] == 9
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    for what, name in (("albums", "Zzz B Mild"), ("artists", "Zzz Mild")):
        rows, pages = ask(what, 1)
        assert rows == [f"{name} 0", f"{name} 1"]
        assert (pages["total_count"], pages["total_pages"], pages["has_next"]) == (3, 2, True)
        rows, pages = ask(what, 2)
        assert rows == [f"{name} 2"] and pages["has_next"] is False


def test_clean_tracks_on_explicit_album_stay_visible_while_untagged_fall_back(api, monkeypatch):
    """An explicit album often holds clean songs (explicit=0). Those clean
    tracks stay visible and searchable; explicit tracks (1) and untagged tracks
    (NULL) on an explicit album remain hidden unless overridden clean."""
    from tests import lib2_seed
    client, db, _ids = api
    conn = _conn(db)
    t_expl = lib2_seed.track(conn, "Verano Artist", "Verano Album", "Verano Dirty", explicit=1)
    t_clean = lib2_seed.track(conn, "Verano Artist", "Verano Album", "Verano Clean", explicit=0)
    t_null = lib2_seed.track(conn, "Verano Artist", "Verano Album", "Verano Untagged", explicit=None)
    conn.execute("UPDATE lib2_albums SET explicit = 1 WHERE title = 'Verano Album'")
    conn.commit()
    conn.close()

    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    res = client.get("/api/library/v2/songs?search=verano&owned_only=1&limit=20").get_json()
    assert [s["title"] for s in res["songs"]] == ["Verano Clean"]
    assert res["pagination"]["total_count"] == 1
    qs = client.get("/api/library/v2/quick-search?q=verano&songs=10&artists=5").get_json()
    assert [s["title"] for s in qs["songs"]] == ["Verano Clean"]
    assert [a["name"] for a in qs["artists"]] == ["Verano Artist"]
    ar_list = client.get("/api/library/v2/artists?search=verano&limit=10").get_json()
    assert [a["name"] for a in ar_list["artists"]] == ["Verano Artist"]

    # Overriding an explicit track to clean ('0') works even on an explicit album.
    conn = _conn(db)
    conn.execute(
        "INSERT INTO lib2_metadata_overrides (entity_type, entity_id, field_name, value_json) "
        "VALUES ('track', ?, 'explicit', '0')", (t_expl,),
    )
    conn.commit()
    conn.close()
    res2 = client.get("/api/library/v2/songs?search=verano&owned_only=1&limit=20").get_json()
    assert sorted(s["title"] for s in res2["songs"]) == ["Verano Clean", "Verano Dirty"]
    assert t_clean and t_null  # keep referenced ids clear


def test_an_explicit_single_whose_song_says_clean_stays_hidden(api, monkeypatch):
    """the release says explicit and none of its songs does: one of the two is
    wrong, and a kid doesn't get to find out which. marking the song clean by
    hand settles it"""
    from core.library2.explicit import explicit_track_ids, library_track_is_explicit
    from tests import lib2_seed
    client, db, _ids = api
    conn = _conn(db)
    one = lib2_seed.track(conn, "Solita Artist", "Solita Single", "Solita Song", explicit=0)
    album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (one,)).fetchone()[0]
    conn.execute("UPDATE lib2_albums SET explicit = 1 WHERE id = ?", (album,))
    conn.commit()

    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)

    def seen():
        songs = client.get("/api/library/v2/songs?search=solita&owned_only=1").get_json()["songs"]
        found = client.get("/api/library/v2/quick-search?q=solita").get_json()
        artists = client.get("/api/library/v2/artists?search=solita").get_json()["artists"]
        return [len(songs), len(found["songs"]), len(artists)]

    assert seen() == [0, 0, 0]
    # the lists and the guard in front of the stream say the same
    assert explicit_track_ids(conn, [one]) == {one}
    assert library_track_is_explicit(conn, lib2_track_id=one)
    conn.execute("INSERT INTO lib2_metadata_overrides (entity_type, entity_id, field_name, value_json) "
                 "VALUES ('track', ?, 'explicit', '0')", (one,))
    conn.commit()
    assert seen() == [1, 1, 1]
    assert explicit_track_ids(conn, [one]) == set()
    conn.close()



def test_the_artist_detail_match_writes_the_library_v2_row(api):
    """H4: the artist-detail views hand Library v2 ids to /api/library/manual-match;
    writing them into the frozen legacy tables matched a stranger's row."""
    import json
    from core.library2.match_status import apply_manual_match
    _client, db, ids = api
    conn = _conn(db)
    apply_manual_match(conn, "album", ids["views"], "deezer", "dz-album", actor="profile:1")
    conn.commit()
    stored = json.loads(conn.execute(
        "SELECT external_ids FROM lib2_albums WHERE id=?", (ids["views"],)).fetchone()[0])
    apply_manual_match(conn, "album", ids["views"], "deezer", None, actor="profile:1")
    cleared = json.loads(conn.execute(
        "SELECT external_ids FROM lib2_albums WHERE id=?", (ids["views"],)).fetchone()[0])
    conn.close()
    assert stored["deezer"] == "dz-album" and "deezer" not in cleared


def test_a_cleared_match_is_not_searched_back(api):
    """second v2 review (T2): clearing a wrong match deleted its attempt row,
    so the worker read the album as never attempted, searched by name and
    stored the same wrong id again. 3.6.1 kept a cleared match cleared until
    the user matched it by hand"""
    from core.library2.match_status import apply_manual_match
    from core.library2.provider_attempts import due_entities
    _client, db, ids = api
    conn = _conn(db)
    apply_manual_match(conn, "album", ids["views"], "deezer", "dz-wrong", actor="profile:1")
    apply_manual_match(conn, "album", ids["views"], "deezer", None, actor="profile:1")
    conn.commit()
    assert ids["views"] not in due_entities(conn, entity_type="album", service="deezer", limit=1000)
    # a manual match later is still the user's answer
    apply_manual_match(conn, "album", ids["views"], "deezer", "dz-right", actor="profile:1")
    conn.commit()
    row = conn.execute("SELECT status FROM lib2_provider_attempts WHERE entity_type='album'"
                       " AND entity_id=? AND service='deezer'", (ids["views"],)).fetchone()
    conn.close()
    assert row[0] == "matched"


def test_an_id_moved_to_another_release_sends_its_old_holder_back_to_the_queue(api):
    """third #1062 review P2B-1: matching release B by hand to an id release A
    held moves the id, but A never said its match was wrong. it must be looked
    up again (not "cleared by user"), and a pin naming that id is lifted"""
    from core.library2.match_status import apply_manual_match
    from core.library2.provider_attempts import due_entities
    _client, db, ids = api
    conn = _conn(db)
    apply_manual_match(conn, "album", ids["ep"], "deezer", "dz-shared", actor="profile:1")
    conn.commit()
    apply_manual_match(conn, "album", ids["views"], "deezer", "dz-shared", actor="profile:1")
    conn.commit()
    assert ids["ep"] in due_entities(conn, entity_type="album", service="deezer", limit=1000)
    pin = conn.execute("SELECT canonical_album_id, COALESCE(canonical_locked,0) FROM lib2_albums "
                       "WHERE id=?", (ids["ep"],)).fetchone()
    conn.close()
    assert pin[0] != "dz-shared" and not pin[1]


def test_a_fixed_artist_match_moves_the_profiles_watchlist_entry(api):
    """Upstream #1901 on Library v2: the watchlist row that shares one of the
    artist's ids from before the fix follows the new id; another profile's
    row and a row tied to nothing stay as they were."""
    client, db, ids = api
    conn = _conn(db)
    conn.execute("CREATE TABLE IF NOT EXISTS watchlist_artists (id INTEGER PRIMARY KEY, "
                 "artist_name TEXT, spotify_artist_id TEXT, itunes_artist_id TEXT, "
                 "deezer_artist_id TEXT, discogs_artist_id TEXT, musicbrainz_artist_id TEXT, "
                 "amazon_artist_id TEXT, profile_id INTEGER DEFAULT 1, updated_at TIMESTAMP)")
    conn.executemany("INSERT INTO watchlist_artists (id, artist_name, spotify_artist_id, profile_id) "
                     "VALUES (?, 'Drake', ?, ?)", [(1, "sp-drake", 1), (2, "sp-drake", 2),
                                                   (3, "sp-other", 1)])
    conn.commit()
    conn.close()

    body = client.put(f"/api/library/v2/artists/{ids['artist']}/manual-match",
                      json={"service": "spotify", "service_id": "sp-right"}).get_json()

    conn = _conn(db)
    rows = dict(conn.execute("SELECT id, spotify_artist_id FROM watchlist_artists").fetchall())
    conn.close()
    assert body["success"] and body["watchlist_updated"] == ["Drake"]
    assert rows == {1: "sp-right", 2: "sp-drake", 3: "sp-other"}


@pytest.mark.parametrize('scope', ['release_group', 'recording'])
def test_acquisition_search_loads_the_same_album_catalogue_before_search(api, monkeypatch, scope):
    client, db, ids = api
    from core.library2.editions import backfill_editions
    with db._get_connection() as conn:
        backfill_editions(conn.cursor())
        rid = conn.execute('SELECT recording_id FROM lib2_release_tracks WHERE track_id=?', (ids['album_track'],)).fetchone()[0]
        conn.commit()
    calls = []
    monkeypatch.setattr('core.library2.completeness.load_album_catalogue', lambda database, config, conn, album_id, **kw: calls.append(album_id) or [])
    created = client.post('/api/library/v2/acquisition/requests', json={'scope': scope, 'entity_id': ids['views'] if scope == 'release_group' else rid, 'idempotency_key': 'catalogue-before-search-' + scope}).get_json()
    client.post(f"/api/library/v2/acquisition/requests/{created['request']['id']}/search")
    assert calls == [ids['views']]


def test_the_old_track_delete_route_keeps_the_file_by_default(api, tmp_path):
    """dev's artist page and songs view call DELETE /api/library/track/<id>.
    The PR had dropped it (405); it now removes the library record through
    the journaled path and leaves the file on disk, like it always did."""
    client, db, ids = api
    path = tmp_path / "keep-me.flac"
    path.write_bytes(b"audio")
    with _conn(db) as conn:
        conn.execute("UPDATE lib2_track_files SET path=? WHERE track_id=?",
                     (str(path), ids["album_track"]))
        conn.commit()
    body = client.delete(f"/api/library/track/{ids['album_track']}").get_json()
    assert body["success"] is True and body["file_deleted"] is False
    assert path.exists()
    with _conn(db) as conn:
        assert conn.execute("SELECT file_state FROM lib2_track_files WHERE track_id=?",
                            (ids["album_track"],)).fetchone()[0] == "deleted"


def test_the_old_track_delete_route_can_delete_the_file(api, tmp_path, monkeypatch):
    client, db, ids = api
    root = tmp_path / "music"
    root.mkdir()
    path = root / "gone.flac"
    path.write_bytes(b"audio")
    with _conn(db) as conn:
        conn.execute("UPDATE lib2_track_files SET path=? WHERE track_id=?",
                     (str(path), ids["album_track"]))
        conn.commit()
    monkeypatch.setattr("core.library2.file_delete._library_roots", lambda _config=None: [str(root)])
    body = client.delete(f"/api/library/track/{ids['album_track']}?delete_file=true").get_json()
    assert body["success"] is True and body["file_deleted"] is True
    assert not path.exists()
    # restorable, the way the v2 page's delete is
    assert list((tmp_path / "Transfer" / ".deleted").rglob(path.name))


def test_the_old_album_delete_route_reports_what_it_removed(api, tmp_path, monkeypatch):
    """the artist page's album delete toast reads tracks_deleted / files_deleted
    / files_failed, as the 3.6.1 route answered: it always said (0 tracks)."""
    client, db, ids = api
    root = tmp_path / "music"
    root.mkdir()
    path = root / "song.flac"
    path.write_bytes(b"audio")
    with _conn(db) as conn:
        album_id = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?",
                                (ids["album_track"],)).fetchone()[0]
        conn.execute("UPDATE lib2_track_files SET path=? WHERE track_id=?",
                     (str(path), ids["album_track"]))
        conn.commit()
    monkeypatch.setattr("core.library2.file_delete._library_roots", lambda _config=None: [str(root)])
    body = client.delete(f"/api/library/album/{album_id}?delete_files=true").get_json()
    assert body["success"] is True
    assert body["tracks_deleted"] >= 1 and body["files_deleted"] >= 1
    assert body["files_failed"] == 0


def test_the_old_track_delete_route_blacklists_when_asked(api, tmp_path, monkeypatch):
    """?blacklist=true keeps the file's name from coming back, as in 3.6.1."""
    client, db, ids = api
    root = tmp_path / "music"
    root.mkdir()
    path = root / "rejected.flac"
    path.write_bytes(b"audio")
    with _conn(db) as conn:
        conn.execute("UPDATE lib2_track_files SET path=? WHERE track_id=?",
                     (str(path), ids["album_track"]))
        conn.commit()
    monkeypatch.setattr("core.library2.file_delete._library_roots", lambda _config=None: [str(root)])
    blocked = []
    monkeypatch.setattr(db, "add_to_blacklist", lambda **kw: blocked.append(kw) or True, raising=False)
    body = client.delete(
        f"/api/library/track/{ids['album_track']}?delete_file=true&blacklist=true").get_json()
    assert body["success"] is True and body["blacklisted"] is True
    assert [b["blocked_filename"] for b in blocked] == ["rejected.flac"]


def test_the_old_track_delete_route_answers_404_for_an_unknown_track(api):
    client, _db, _ids = api
    assert client.delete("/api/library/track/999999").status_code == 404


def test_artist_detail_releases_carry_their_musicbrainz_id(api):
    """the release card's view on musicbrainz link needs the release id."""
    client, db, ids = api
    with closing(_conn(db)) as conn:
        conn.execute("UPDATE lib2_albums SET musicbrainz_id='mb-views' WHERE id=?",
                     (ids["views"],))
        conn.commit()

    data = client.get(f"/api/library/v2/artists/{ids['artist']}").get_json()

    views = next(a for a in data["artist"]["albums"] if a["id"] == ids["views"])
    assert views["musicbrainz_id"] == "mb-views"


def test_discovery_resolves_a_provider_album_link_to_the_catalogue_release(api):
    """a provider ?album= link keeps its focus after the artist opens here."""
    client, db, ids = api
    with closing(_conn(db)) as conn:
        conn.execute("UPDATE lib2_albums SET external_ids='{\"deezer\":\"dz-views\"}' WHERE id=?",
                     (ids["views"],))
        conn.commit()

    hit = client.get("/api/library/v2/discovery/artist",
                     query_string={"source": "deezer", "provider_id": "dz-1", "name": "Drake",
                                   "album_provider_id": "dz-views"}).get_json()
    miss = client.get("/api/library/v2/discovery/artist",
                      query_string={"source": "deezer", "provider_id": "dz-1", "name": "Drake",
                                    "album_provider_id": "dz-nope"}).get_json()

    assert hit["album_id"] == ids["views"]
    assert miss["album_id"] is None


def test_an_import_waits_for_the_last_ones_convergence(api):
    """review 4 R4-D-4: the convergence after an import folds and merges rows;
    a second import started meanwhile wrote the same rows alongside it"""
    import threading
    client, _db, _ids = api
    release = threading.Event()
    t = threading.Thread(target=release.wait, name="lib2-converge", daemon=True)
    t.start()
    try:
        r = client.post("/api/library/v2/import", json={})
        assert r.status_code == 409
        assert "settling" in r.get_json()["error"]
    finally:
        release.set()
        t.join(2)


def test_reset_rearms_the_one_time_upgrade_carries(api):
    """review 4 R4-A-5: the 3.6.1 carries and the twin merge kept their
    run-once markers through a reset, so a re-run upgrade skipped them"""
    client, db, _ids = api
    with closing(_conn(db)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS lib2_upgrade_repairs "
                     "(name TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
        for name in ("legacy_columns_v1", "legacy_album_kind_known_v1", "legacy_issue_ids_v1",
                     "legacy_genre_locks_v1", "quality_profile_ids_valid_v1"):
            conn.execute("INSERT OR IGNORE INTO lib2_upgrade_repairs(name) VALUES(?)", (name,))
        for table in ("_lib2_import_twins_merged_v2", "_lib2_legacy_credits_carried",
                      "_lib2_member_watchlists_carried"):
            conn.execute(f"CREATE TABLE IF NOT EXISTS {table} (applied_at TEXT)")
        conn.commit()

    assert client.post("/api/library/v2/reset").status_code == 200

    with closing(_conn(db)) as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM lib2_upgrade_repairs")}
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "quality_profile_ids_valid_v1" in names      # not an upgrade carry
    assert not names & {"legacy_columns_v1", "legacy_album_kind_known_v1",
                        "legacy_issue_ids_v1", "legacy_genre_locks_v1"}
    assert not tables & {"_lib2_import_twins_merged_v2", "_lib2_legacy_credits_carried",
                         "_lib2_member_watchlists_carried"}


# ── #2070: use the files' own tags ───────────────────────────────────────────

def test_use_file_tags_previews_then_applies_over_http(api, monkeypatch):
    client, db, ids = api
    conn = db._get_connection()
    conn.execute("INSERT INTO lib2_track_files(track_id, path, format) VALUES(?, '/m/tagged.flac', 'flac')",
                 (ids["album_track"],))
    conn.commit()
    conn.close()
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path", lambda p: p)
    monkeypatch.setattr("core.tag_writer.read_file_tags", lambda path: {
        "title": "Tagged Title", "album": None, "year": "2016", "track_number": "9",
        "disc_number": None, "genre": None})

    preview = client.get(f"/api/library/v2/tracks/{ids['album_track']}/use-file-tags").get_json()

    assert preview["success"] is True
    changes = {c["field"]: c["file"] for c in preview["tracks"][0]["changes"]}
    assert changes["title"] == "Tagged Title" and changes["track_number"] == 9
    assert preview["counts"]["moves"] == 0

    applied = client.post(f"/api/library/v2/tracks/{ids['album_track']}/use-file-tags").get_json()

    assert applied["success"] is True and applied["tracks_changed"] == 1
    from core.library2.metadata_overrides import get_field_overrides
    conn = db._get_connection()
    saved = get_field_overrides(conn, entity_type="track", entity_id=ids["album_track"])
    conn.close()
    assert saved["title"].value == "Tagged Title" and saved["track_number"].value == 9


def test_file_tag_values_are_counted_and_released_over_http(api, monkeypatch):
    # #2084: what Use File Tags saved can be let go of, for one thing or the
    # whole Library, and a hand edit is not part of that
    from core.library2.metadata_overrides import get_field_overrides, set_field_override

    client, db, ids = api
    conn = db._get_connection()
    conn.execute("INSERT INTO lib2_track_files(track_id, path, format) VALUES(?, '/m/tagged.flac', 'flac')",
                 (ids["album_track"],))
    set_field_override(conn, entity_type="track", entity_id=ids["album_track"],
                       field_name="disc_number", value=2, reason=None)
    conn.commit()
    conn.close()
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path", lambda p: p)
    monkeypatch.setattr("core.tag_writer.read_file_tags", lambda path: {
        "title": "Tagged Title", "album": None, "year": "2016", "track_number": "9",
        "disc_number": None, "genre": None})
    track_url = f"/api/library/v2/tracks/{ids['album_track']}/use-file-tags"
    client.post(track_url)

    held = client.get(track_url).get_json()["counts"]["held"]
    assert held >= 2   # the title and the number, and whatever the album took
    assert client.get("/api/library/v2/use-file-tags").get_json() == {"success": True, "held": held}

    assert client.delete(track_url).get_json() == {"success": True, "released": held}
    assert client.get("/api/library/v2/use-file-tags").get_json()["held"] == 0
    conn = db._get_connection()
    left = get_field_overrides(conn, entity_type="track", entity_id=ids["album_track"])
    conn.close()
    assert set(left) == {"disc_number"}

    client.post(track_url)
    assert client.delete("/api/library/v2/use-file-tags").get_json() == {
        "success": True, "released": held}
    assert client.delete("/api/library/v2/use-file-tags").get_json() == {
        "success": True, "released": 0}
    assert client.delete("/api/library/v2/albums/999999/use-file-tags").status_code == 404


def test_use_file_tags_answers_404_for_something_that_is_not_there(api):
    client, _db, _ids = api
    assert client.get("/api/library/v2/albums/999999/use-file-tags").status_code == 404
    assert client.post("/api/library/v2/artists/999999/use-file-tags").status_code == 404
    assert client.get("/api/library/v2/playlists/1/use-file-tags").status_code in (400, 404)


# --- #2333: delete the files of several artists at once ----------------------

def _second_artist_with_file(db, path):
    with _conn(db) as conn:
        cur = conn.cursor()
        cur.execute("INSERT INTO lib2_artists(name, sort_name, monitored) VALUES('Kendrick','Kendrick',0)")
        artist = cur.lastrowid
        cur.execute("INSERT INTO lib2_albums(primary_artist_id, title, album_type, monitored) "
                    "VALUES(?, 'DAMN.', 'album', 0)", (artist,))
        album = cur.lastrowid
        cur.execute("INSERT INTO lib2_album_artists(album_id, artist_id) VALUES(?,?)", (album, artist))
        cur.execute("INSERT INTO lib2_tracks(album_id, title, track_number, monitored) "
                    "VALUES(?, 'DNA.', 1, 0)", (album,))
        track = cur.lastrowid
        cur.execute("INSERT INTO lib2_track_artists(track_id, artist_id) VALUES(?,?)", (track, artist))
        cur.execute("INSERT INTO lib2_track_files(track_id, path, format, bitrate, size) "
                    "VALUES(?, ?, 'flac', 900, ?)", (track, str(path), path.stat().st_size))
        conn.commit()
    return artist


def _bulk_setup(api, tmp_path, monkeypatch):
    client, db, ids = api
    root = tmp_path / "music"
    root.mkdir()
    drake_file = root / "one-dance.flac"
    drake_file.write_bytes(b"a" * 100)
    kendrick_file = root / "dna.flac"
    kendrick_file.write_bytes(b"b" * 50)
    with _conn(db) as conn:
        conn.execute("UPDATE lib2_track_files SET path=? WHERE track_id=?",
                     (str(drake_file), ids["album_track"]))
        conn.commit()
    kendrick = _second_artist_with_file(db, kendrick_file)
    monkeypatch.setattr("core.library2.file_delete._library_roots", lambda _config=None: [str(root)])
    return client, db, ids, kendrick, drake_file, kendrick_file


def test_bulk_delete_files_is_admin_only(api, tmp_path, monkeypatch):
    client, db, ids, kendrick, drake_file, kendrick_file = _bulk_setup(api, tmp_path, monkeypatch)
    db.active_profile = 7
    for url in ("/api/library/v2/artists/delete-files/preview",
                "/api/library/v2/artists/delete-files"):
        resp = client.post(url, json={"ids": [ids["artist"], kendrick]})
        assert resp.status_code == 403, url
    assert drake_file.exists() and kendrick_file.exists()
    with _conn(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_artists").fetchone()[0] == 2


def test_bulk_delete_files_preview_counts(api, tmp_path, monkeypatch):
    client, db, ids, kendrick, _, _ = _bulk_setup(api, tmp_path, monkeypatch)
    db.config["library.deleted_keep_days"] = 30
    body = client.post("/api/library/v2/artists/delete-files/preview",
                       json={"ids": [ids["artist"], kendrick, 99999]}).get_json()
    assert body["success"] is True
    assert body["artists"] == 2 and body["not_found"] == 1
    assert body["albums"] == 4
    assert body["files"] == 2 and body["total_size"] == 150
    assert body["mode"] == "quarantine" and body["keep_days"] == 30
    assert body["blocked"] == []
    # a preview deletes nothing
    assert client.post("/api/library/v2/artists/delete-files/preview",
                       json={"ids": []}).status_code == 400


def test_bulk_delete_files_goes_through_the_single_delete(api, tmp_path, monkeypatch):
    client, db, ids, kendrick, drake_file, kendrick_file = _bulk_setup(api, tmp_path, monkeypatch)
    from core.library2 import file_delete
    calls = []
    real = file_delete.delete_entity_files

    def spy(*args, **kwargs):
        calls.append((kwargs["entity"], kwargs["entity_id"], kwargs["mode"]))
        return real(*args, **kwargs)

    monkeypatch.setattr(file_delete, "delete_entity_files", spy)
    body = client.post("/api/library/v2/artists/delete-files",
                       json={"ids": [ids["artist"], kendrick]}).get_json()
    assert body["success"] is True
    assert body["deleted"] == 2 and body["failed"] == 0 and body["files_deleted"] == 2
    assert calls == [("artists", ids["artist"], "quarantine"), ("artists", kendrick, "quarantine")]
    # into the deleted-files folder, not gone for good
    assert not drake_file.exists() and not kendrick_file.exists()
    kept = [p.name for p in (tmp_path / "Transfer").rglob("*.flac")]
    assert sorted(kept) == ["dna.flac", "one-dance.flac"]
    with _conn(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_artists").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM lib2_albums").fetchone()[0] == 0


def test_bulk_delete_files_reports_a_partial_failure(api, tmp_path, monkeypatch):
    client, db, ids, kendrick, drake_file, kendrick_file = _bulk_setup(api, tmp_path, monkeypatch)
    # kendrick's file sits outside the library folders: the single delete
    # refuses it, so the bulk one does too, and carries on with drake
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    moved = outside / "dna.flac"
    kendrick_file.rename(moved)
    with _conn(db) as conn:
        conn.execute("UPDATE lib2_track_files SET path=? WHERE path=?", (str(moved), str(kendrick_file)))
        conn.commit()
    preview = client.post("/api/library/v2/artists/delete-files/preview",
                          json={"ids": [ids["artist"], kendrick]}).get_json()
    assert [b["id"] for b in preview["blocked"]] == [kendrick]
    body = client.post("/api/library/v2/artists/delete-files",
                       json={"ids": [kendrick, ids["artist"]]}).get_json()
    assert body["deleted"] == 1 and body["failed"] == 1
    failed = next(r for r in body["results"] if not r["ok"])
    assert failed["id"] == kendrick and "outside your library" in failed["error"]
    assert moved.exists() and not drake_file.exists()
    with _conn(db) as conn:
        left = [r[0] for r in conn.execute("SELECT id FROM lib2_artists")]
    assert left == [kendrick]


def _monitored_song_with_file(client, db, ids, tmp_path):
    path = tmp_path / "song.flac"
    path.write_bytes(b"audio")
    with _conn(db) as conn:
        conn.execute("UPDATE lib2_track_files SET path=? WHERE track_id=?", (str(path), ids["album_track"]))
        conn.commit()
    client.post(f"/api/library/v2/tracks/{ids['album_track']}/monitor", json={"monitored": True})
    return path


def _not_wanted_and_unmonitored(db, track_id):
    with _conn(db) as conn:
        wanted = conn.execute("SELECT wanted FROM lib2_wanted_tracks WHERE track_id=? AND profile_id=1",
                              (track_id,)).fetchone()
        rule = conn.execute("SELECT monitored FROM lib2_monitor_rules "
                            "WHERE entity_type='track' AND entity_id=? AND profile_id=1", (track_id,)).fetchone()
    return (wanted is None or wanted[0] == 0) and rule is not None and rule[0] == 0


def test_a_song_deleted_from_the_library_is_not_wanted_again(api, tmp_path):
    """#2591: deleting a song from the library put it on Wanted and it was
    downloaded straight back, in a playlist or not"""
    client, db, ids = api
    _monitored_song_with_file(client, db, ids, tmp_path)
    r = client.delete(f"/api/library/track/{ids['album_track']}")
    assert r.status_code == 200, r.get_json()
    assert _not_wanted_and_unmonitored(db, ids["album_track"])


def test_songs_deleted_together_are_not_wanted_again(api, tmp_path):
    client, db, ids = api
    _monitored_song_with_file(client, db, ids, tmp_path)
    r = client.post("/api/library/v2/songs/bulk-delete", json={"ids": [ids["album_track"]], "delete_files": False})
    assert r.status_code == 200, r.get_json()
    assert _not_wanted_and_unmonitored(db, ids["album_track"])


# ── the artist card shows only songs you still want ──────────────────────────

def test_the_artist_card_counts_only_songs_you_still_want(api):
    """GoshDarnedHero (discord): coming from Lidarr, he deletes songs he
    doesn't like and wanted the album to stop reading '2 missing'. a song you
    un-hearted isn't a gap; one you still want is"""
    client, db, ids = api
    # EP Song has no file: hearted it is wanted, un-hearted it isn't
    client.post(f"/api/library/v2/tracks/{ids['ep_track']}/monitor", json={"monitored": True})
    card = next(a for a in client.get("/api/library/v2/artists").get_json()["artists"]
                if a["id"] == ids["artist"])
    assert card["tracks_wanted_missing"] == 1
    client.post(f"/api/library/v2/tracks/{ids['ep_track']}/monitor", json={"monitored": False})
    card = next(a for a in client.get("/api/library/v2/artists").get_json()["artists"]
                if a["id"] == ids["artist"])
    assert card["tracks_wanted_missing"] == 0


def test_watching_an_artist_never_turns_its_card_complete(api):
    """GoshDarnedHero (discord): the eye put the artist on his watchlist and
    the card went from '3 / 5 tracks, 2 missing' to '3 / 3, Complete': the
    old card counted an unwatched artist's whole albums and a watched one's
    wanted songs. the card's one line is the songs still wanted, either way,
    and watching can't take any away"""
    from core.library2.monitor_sync import sync_watchlist_addition
    client, db, ids = api

    def card():
        return next(a for a in client.get("/api/library/v2/artists").get_json()["artists"]
                    if a["id"] == ids["artist"])

    before = card()["tracks_wanted_missing"]
    name = card()["name"]
    assert sync_watchlist_addition(db, name=name, profile_id=1) == ids["artist"]
    assert card()["tracks_wanted_missing"] >= before


def test_stop_wanting_an_albums_missing_songs_sticks_until_taken_back(api):
    """#2594: keep only the songs you like. 'stop wanting the missing songs'
    on an album is a user choice per song: watching the artist doesn't bring
    them back, the album's own heart does"""
    from core.library2.monitor_sync import sync_watchlist_addition
    client, db, ids = api

    def card():
        return next(a for a in client.get("/api/library/v2/artists").get_json()["artists"]
                    if a["id"] == ids["artist"])

    client.post(f"/api/library/v2/albums/{ids['ep']}/monitor", json={"monitored": True})
    assert card()["tracks_wanted_missing"] >= 1
    out = client.post(f"/api/library/v2/albums/{ids['ep']}/unwant-missing").get_json()
    assert out["success"] and out["unwanted"] >= 1
    assert card()["tracks_wanted_missing"] == 0
    with db._get_connection() as conn:
        rule = conn.execute(
            "SELECT monitored, provenance FROM lib2_monitor_rules"
            " WHERE entity_type='track' AND entity_id=?", (ids["ep_track"],)).fetchone()
    assert tuple(rule) == (0, "user_explicit")
    def ep_song_wanted():
        with db._get_connection() as conn:
            row = conn.execute("SELECT wanted FROM lib2_wanted_tracks"
                               " WHERE profile_id=1 AND track_id=?", (ids["ep_track"],)).fetchone()
        return bool(row and row[0])

    sync_watchlist_addition(db, name=card()["name"], profile_id=1)
    assert not ep_song_wanted()                               # watching keeps the choice
    assert client.post(f"/api/library/v2/albums/{ids['ep']}/unwant-missing").get_json()["unwanted"] == 0
    client.post(f"/api/library/v2/albums/{ids['ep']}/monitor", json={"monitored": True})
    assert ep_song_wanted()                                   # the album's heart takes it back
    assert client.post("/api/library/v2/albums/999999/unwant-missing").status_code == 404


def test_the_wanted_count_starts_from_the_page_not_every_wanted_row():
    """it ran first over every wanted row of the profile: 360k rows and 4s
    for each page of artists. the page's artists lead the plan"""
    import sqlite3
    from unittest import mock

    from core.library2 import queries as Q
    seen = []
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE lib2_albums(id INTEGER PRIMARY KEY, primary_artist_id INTEGER);"
        "CREATE INDEX a_artist ON lib2_albums(primary_artist_id);"
        "CREATE TABLE lib2_tracks(id INTEGER PRIMARY KEY, album_id INTEGER);"
        "CREATE INDEX t_album ON lib2_tracks(album_id);"
        "CREATE TABLE lib2_wanted_tracks(profile_id INTEGER, track_id INTEGER, wanted INTEGER,"
        " UNIQUE(profile_id, track_id));"
        "CREATE INDEX w_wanted ON lib2_wanted_tracks(profile_id, wanted);"
        "CREATE TABLE lib2_track_files(id INTEGER PRIMARY KEY, track_id INTEGER, file_state TEXT);"
        "CREATE INDEX f_track ON lib2_track_files(track_id);"
        "INSERT INTO lib2_albums VALUES (1, 7);"
        "INSERT INTO lib2_tracks VALUES (10, 1), (11, 1);"
        "INSERT INTO lib2_wanted_tracks VALUES (1, 10, 1), (1, 11, 1);"
        "INSERT INTO lib2_track_files VALUES (1, 11, 'active');")
    real = conn.execute

    class _Conn:
        def execute(self, sql, params=()):
            seen.append(real("EXPLAIN QUERY PLAN " + sql, params).fetchall())
            return real(sql, params)

    with mock.patch.object(Q, "logger"):
        assert Q.wanted_missing_counts(_Conn(), [7]) == {7: 1}
    first = [row[3] for row in seen[0] if not str(row[3]).startswith(("CORRELATED", "USE TEMP"))][0]
    assert "json_each" in first or "page" in first, first


# ── leftover songs beside an album's release (Storm, discord) ────────────────

def _poisoned(db, ids):
    """Views matched to a MusicBrainz release, with its own track and two
    leftovers from older matches: one with no file, one that has a file"""
    with _conn(db) as conn:
        conn.execute("UPDATE lib2_albums SET musicbrainz_id='mb-release' WHERE id=?", (ids["views"],))
        conn.execute("UPDATE lib2_tracks SET musicbrainz_id='mb-rec-1' WHERE id=?", (ids["album_track"],))
        cur = conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number) VALUES(?, 'The Magic Flute', 1)",
                           (ids["views"],))
        stray = cur.lastrowid
        cur = conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number) VALUES(?, 'Has A File', 2)",
                           (ids["views"],))
        kept = cur.lastrowid
        conn.execute("INSERT INTO lib2_track_files(track_id, path) VALUES(?, '/m/kept.flac')", (kept,))
        # the release's own song with no file yet: a gap, never a leftover
        conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number, musicbrainz_id) "
                     "VALUES(?, 'Release Song', 3, 'mb-rec-2')", (ids["views"],))
        conn.commit()
    return stray, kept


def test_an_albums_leftover_songs_are_listed_then_removed(api):
    client, db, ids = api
    stray, kept = _poisoned(db, ids)
    listed = client.get(f"/api/library/v2/albums/{ids['views']}/stray-tracks").get_json()["tracks"]
    assert [t["id"] for t in listed] == [stray]                    # never one with a file, never the release's own
    r = client.post(f"/api/library/v2/albums/{ids['views']}/stray-tracks",
                    json={"track_ids": [stray, kept, ids["album_track"]]}).get_json()
    assert r["removed"] == 1 and r["tracks"] == []
    with _conn(db) as conn:
        left = {r[0] for r in conn.execute("SELECT id FROM lib2_tracks WHERE album_id=?", (ids["views"],))}
    assert stray not in left and {kept, ids["album_track"]} <= left


def test_a_song_you_hearted_is_not_a_leftover(api):
    client, db, ids = api
    stray, _ = _poisoned(db, ids)
    client.post(f"/api/library/v2/tracks/{stray}/monitor", json={"monitored": True})
    assert client.get(f"/api/library/v2/albums/{ids['views']}/stray-tracks").get_json()["tracks"] == []


def test_an_album_with_no_release_has_no_leftovers(api):
    client, db, ids = api
    with _conn(db) as conn:
        conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number) VALUES(?, 'X', 3)", (ids["views"],))
        conn.commit()
    assert client.get(f"/api/library/v2/albums/{ids['views']}/stray-tracks").get_json()["tracks"] == []


def test_only_an_admin_cleans_up(api):
    client, db, ids = api
    stray, _ = _poisoned(db, ids)
    db.active_profile = 2
    r = client.post(f"/api/library/v2/albums/{ids['views']}/stray-tracks", json={"track_ids": [stray]})
    assert r.status_code in (403, 404)


# -- ?resolve=1 on an artist: a player's page (#2994) --------------------------

def _listed(db, ids, title="Listed Only", kind="album"):
    conn = _conn(db)
    aid = conn.execute(
        "INSERT INTO lib2_albums(primary_artist_id, title, album_type, origin, monitored) "
        "VALUES(?,?,?,'discography',0)", (ids["artist"], title, kind)).lastrowid
    conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id) VALUES(?,?)", (aid, ids["artist"]))
    conn.commit()
    conn.close()
    return aid


def _artist_page(client, ids):
    artist = client.get(f"/api/library/v2/artists/{ids['artist']}?resolve=1").get_json()["artist"]
    return artist["listing"]["status"], {e["title"] for e in artist["albums"]}


def test_an_artists_page_fetches_the_catalogue_once_and_shows_it(api, monkeypatch):
    client, db, ids = api
    monkeypatch.setattr("api.player_missing.lists_unowned", lambda: True)
    walks, go = [], threading.Event()

    def walk(_db, artist_id):
        go.wait(30)
        walks.append(artist_id)
        _listed(db, ids)
    monkeypatch.setattr("core.library2.discography.expand_artist_discography", walk)

    assert _artist_page(client, ids) == ("pending", {"Views"})
    assert _artist_page(client, ids)[0] == "pending"
    go.set()
    for _ in _patience():
        status, titles = _artist_page(client, ids)
        if status == "ready":
            break
        time.sleep(0.01)
    assert (status, titles) == ("ready", {"Views", "Listed Only"})
    assert walks == [ids["artist"]]


def test_a_catalogue_no_provider_has_is_not_fetched_by_every_poll(api, monkeypatch):
    client, _db, ids = api
    monkeypatch.setattr("api.player_missing.lists_unowned", lambda: True)
    walks = []

    def walk(_db, artist_id):
        walks.append(artist_id)
        raise RuntimeError("provider is down")
    monkeypatch.setattr("core.library2.discography.expand_artist_discography", walk)
    _artist_page(client, ids)
    _join_route_threads()
    assert [_artist_page(client, ids)[0] for _ in range(3)] == ["ready"] * 3
    assert walks == [ids["artist"]]


def test_a_listener_who_plays_only_the_library_sees_only_the_library(api, monkeypatch):
    client, db, ids = api
    monkeypatch.setattr("api.player_missing.lists_unowned", lambda: False)
    monkeypatch.setattr("core.library2.discography.expand_artist_discography",
                        lambda *_a: pytest.fail("nobody asked for it"))
    _listed(db, ids)
    assert _artist_page(client, ids) == ("off", {"Views"})
    # the manager's page asks without it and still gets the whole list
    plain = client.get(f"/api/library/v2/artists/{ids['artist']}").get_json()["artist"]
    assert "listing" not in plain
    assert {e["title"] for e in plain["albums"]} == {"Views", "Listed Only"}


def test_a_provider_entry_behind_an_owned_copy_is_not_shown_twice(api, monkeypatch):
    client, db, ids = api
    monkeypatch.setattr("api.player_missing.lists_unowned", lambda: True)
    monkeypatch.setattr("core.library2.discography.player_listing_due", lambda *_a: False)
    twin = _listed(db, ids, title="Views")
    artist = client.get(f"/api/library/v2/artists/{ids['artist']}?resolve=1").get_json()["artist"]
    assert [e["id"] for e in artist["albums"]] == [ids["views"]], twin
