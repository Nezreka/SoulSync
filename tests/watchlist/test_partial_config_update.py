"""A profile-only Watchlist update must not reset the monitoring strategy.

Audit finding P2-03: ``POST /api/watchlist/artist/<id>/config`` filled every
absent field with a hardcoded default and wrote the whole configuration back. A
client that sent only ``quality_profile_id`` — exactly what a thin native client
or the Quality Profile selector does — therefore silently reset release types,
lookback, metadata source and auto-download.
"""

from __future__ import annotations

import pytest

pytest.importorskip("flask")

import web_server  # noqa: E402
from database.music_database import MusicDatabase  # noqa: E402


MONITORING_COLUMNS = (
    "include_albums", "include_eps", "include_singles", "include_live",
    "include_remixes", "include_acoustic", "include_compilations",
    "include_instrumentals", "lookback_days", "preferred_metadata_source",
    "auto_download", "auto_download_pref",
)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "m.db"))
    db.add_artist_to_watchlist("sp-1", "Artist", source="spotify")

    # A deliberately NON-default monitoring strategy — every field differs from
    # the hardcoded defaults the endpoint used to fall back to.
    with db._get_connection() as conn:
        conn.execute(
            """UPDATE watchlist_artists
                  SET include_albums = 1, include_eps = 0, include_singles = 1,
                      include_live = 1, include_remixes = 1, include_acoustic = 1,
                      include_compilations = 1, include_instrumentals = 1,
                      lookback_days = 90, preferred_metadata_source = 'deezer',
                      auto_download = 0
                WHERE spotify_artist_id = 'sp-1'"""
        )
        conn.commit()

    # The route imports get_database() from the database module at call time,
    # so patch it at the source rather than on web_server.
    import database.music_database as music_database
    monkeypatch.setattr(music_database, "get_database", lambda *a, **k: db)
    monkeypatch.setattr(web_server, "get_database", lambda *a, **k: db)
    monkeypatch.setattr(web_server, "get_current_profile_id", lambda: 1)
    web_server.app.config["TESTING"] = True
    with web_server.app.test_client() as test_client:
        yield test_client, db


def _config(db):
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM watchlist_artists WHERE spotify_artist_id = 'sp-1'"
        ).fetchone()
    return {column: row[column] for column in MONITORING_COLUMNS}


def test_quality_profile_only_update_preserves_every_monitoring_field(client):
    test_client, db = client
    before = _config(db)
    quality_id = db.create_quality_profile("Hi-Res", {})

    response = test_client.post(
        "/api/watchlist/artist/sp-1/config",
        json={"quality_profile_id": quality_id},
    )

    assert response.status_code == 200, response.get_json()
    assert _config(db) == before
    with db._get_connection() as conn:
        stored = conn.execute(
            "SELECT quality_profile_id FROM watchlist_artists WHERE spotify_artist_id = 'sp-1'"
        ).fetchone()[0]
    assert stored == quality_id


def test_single_monitoring_field_update_preserves_the_quality_profile(client):
    test_client, db = client
    quality_id = db.create_quality_profile("Hi-Res", {})
    test_client.post("/api/watchlist/artist/sp-1/config", json={"quality_profile_id": quality_id})

    response = test_client.post(
        "/api/watchlist/artist/sp-1/config", json={"include_eps": True}
    )

    assert response.status_code == 200, response.get_json()
    after = _config(db)
    assert after["include_eps"] == 1
    assert after["lookback_days"] == 90
    assert after["preferred_metadata_source"] == "deezer"
    with db._get_connection() as conn:
        stored = conn.execute(
            "SELECT quality_profile_id FROM watchlist_artists WHERE spotify_artist_id = 'sp-1'"
        ).fetchone()[0]
    assert stored == quality_id


def test_full_form_request_still_overwrites_everything(client):
    """The legacy settings modal posts the complete form — that must still work."""
    test_client, db = client

    response = test_client.post("/api/watchlist/artist/sp-1/config", json={
        "include_albums": True, "include_eps": True, "include_singles": False,
        "include_live": False, "include_remixes": False, "include_acoustic": False,
        "include_compilations": False, "include_instrumentals": False,
        "lookback_days": 30, "preferred_metadata_source": "spotify",
        "auto_download": True,
    })

    assert response.status_code == 200, response.get_json()
    after = _config(db)
    assert after["include_singles"] == 0
    assert after["include_live"] == 0
    assert after["lookback_days"] == 30
    assert after["preferred_metadata_source"] == "spotify"
    assert after["auto_download"] == 1


def test_unknown_quality_profile_changes_nothing(client):
    test_client, db = client
    before = _config(db)

    response = test_client.post(
        "/api/watchlist/artist/sp-1/config", json={"quality_profile_id": 999999}
    )

    assert response.status_code == 400
    assert _config(db) == before


def test_string_boolean_is_not_inverted(client):
    """`bool("false")` is True — the endpoint must not fall for that (P3-01)."""
    test_client, db = client

    response = test_client.post(
        "/api/watchlist/artist/sp-1/config",
        json={"include_albums": True, "include_live": "false"},
    )

    assert response.status_code == 200, response.get_json()
    assert _config(db)["include_live"] == 0


def test_unknown_artist_is_404(client):
    test_client, _ = client
    response = test_client.post(
        "/api/watchlist/artist/nope/config", json={"include_albums": True}
    )
    assert response.status_code == 404


def test_unparseable_boolean_is_rejected_instead_of_silently_reset(client):
    """R2-08: a JSON number is not a boolean.

    ``parse_strict_bool`` returns None for it, and the endpoint used to
    substitute the hardcoded default — silently flipping a stored ``True`` off
    on a 200 response. The modular API answers 400 for the same input, so the
    two contracts also disagreed.
    """
    test_client, db = client
    before = _config(db)
    assert before["include_live"] == 1

    response = test_client.post(
        "/api/watchlist/artist/sp-1/config", json={"include_live": 1}
    )

    assert response.status_code == 400
    assert "include_live" in (response.get_json() or {}).get("error", "")
    assert _config(db) == before, "a rejected request must not write anything"


def test_unparseable_auto_download_is_rejected(client):
    test_client, db = client
    before = _config(db)

    response = test_client.post(
        "/api/watchlist/artist/sp-1/config", json={"auto_download": "maybe"}
    )

    assert response.status_code == 400
    assert _config(db) == before


# ── auto-download: the global default an artist can override ─────────────────
# swiftpawpaw: the Global Override only picked release FORMATS, so turning
# auto-download off meant opening all 225 artists. `auto_download_pref` adds the
# third state (null = follow the global) the NOT NULL boolean could not hold.

def test_the_config_reports_the_preference_and_which_way_the_global_points(client):
    test_client, _ = client
    body = test_client.get("/api/watchlist/artist/sp-1/config").get_json()

    assert body["config"]["auto_download_pref"] is None, "the fixture never chose"
    # The global travels with it: "off" is ambiguous between "I set this" and
    # "the global is off", and the UI cannot say which without this.
    assert "global_auto_download" in body["config"]


def test_config_get_uses_spotify_metadata_wrapper_not_direct_spotipy(client, monkeypatch):
    test_client, _ = client

    class _DirectSpotipy:
        def artist(self, artist_id):
            raise AssertionError("watchlist config must not bypass SpotifyClient.get_artist")

    class _SpotifyClient:
        sp = _DirectSpotipy()

        def __init__(self):
            self.calls = []

        def is_spotify_metadata_available(self):
            return True

        def get_artist(self, artist_id):
            self.calls.append(artist_id)
            return {
                "id": artist_id,
                "name": "Free Metadata Artist",
                "images": [{"url": "https://img.example/artist.jpg"}],
                "followers": {"total": 1234},
                "popularity": 42,
                "genres": ["dream pop"],
            }

    spotify = _SpotifyClient()
    monkeypatch.setattr(web_server, "spotify_client", spotify)

    body = test_client.get("/api/watchlist/artist/sp-1/config").get_json()

    assert body["artist"]["name"] == "Free Metadata Artist"
    assert body["artist"]["image_url"] == "https://img.example/artist.jpg"
    assert body["artist"]["followers"] == 1234
    assert spotify.calls == ["sp-1"]


def test_the_preference_is_stored_verbatim(client):
    test_client, db = client

    response = test_client.post("/api/watchlist/artist/sp-1/config",
                                json={"auto_download_pref": 0})

    assert response.status_code == 200, response.get_json()
    after = _config(db)
    assert after["auto_download_pref"] == 0
    # The legacy column follows so an older reader still sees the choice.
    assert after["auto_download"] == 0


def test_an_explicit_null_means_follow_the_global(client):
    test_client, db = client
    test_client.post("/api/watchlist/artist/sp-1/config", json={"auto_download_pref": 1})

    response = test_client.post("/api/watchlist/artist/sp-1/config",
                                json={"auto_download_pref": None})

    assert response.status_code == 200, response.get_json()
    assert _config(db)["auto_download_pref"] is None


def test_an_old_client_sending_only_the_boolean_is_read_as_a_deliberate_choice(client):
    """It has no way to say "inherit", and the user did just move a control.
    Reading it as inherit would make the old follow-only toggle do nothing
    whenever the global is on."""
    test_client, db = client

    response = test_client.post("/api/watchlist/artist/sp-1/config",
                                json={"auto_download": False})

    assert response.status_code == 200, response.get_json()
    assert _config(db)["auto_download_pref"] == 0


def test_a_save_that_never_mentions_auto_download_leaves_the_preference_alone(client):
    """The important one: editing release types must not pin an untouched artist
    out of every future global flip."""
    test_client, db = client
    before = _config(db)
    assert before["auto_download_pref"] is None

    response = test_client.post("/api/watchlist/artist/sp-1/config",
                                json={"include_eps": True})

    assert response.status_code == 200, response.get_json()
    after = _config(db)
    assert after["auto_download_pref"] is None
    assert after["auto_download"] == before["auto_download"], "the legacy column too"


# --- #2082: live albums and live tracks are two rules ------------------------

def _live_tracks(db):
    with db._get_connection() as conn:
        return conn.execute("SELECT include_live, include_live_tracks FROM watchlist_artists "
                            "WHERE spotify_artist_id = 'sp-1'").fetchone()


def _own_rules(db):
    """the artist has rules of its own: a follower shows the defaults instead"""
    with db._get_connection() as conn:
        conn.execute("UPDATE watchlist_artists SET follow_defaults = 0")
        conn.commit()


def test_live_tracks_follow_the_live_rule_until_they_are_set(client):
    test_client, db = client
    _own_rules(db)
    assert tuple(_live_tracks(db)) == (1, None)
    shown = test_client.get("/api/watchlist/artist/sp-1/config").get_json()["config"]
    assert shown["include_live"] is True and shown["include_live_tracks"] is True

    # a client that only knows one Live switch still moves both
    response = test_client.post("/api/watchlist/artist/sp-1/config", json={"include_live": False})
    assert response.status_code == 200, response.get_data(as_text=True)
    assert tuple(_live_tracks(db)) == (0, None)
    echoed = response.get_json()["config"]
    assert echoed["include_live"] is False and echoed["include_live_tracks"] is False


def test_live_tracks_can_be_set_apart_from_live_albums(client):
    test_client, db = client
    _own_rules(db)
    response = test_client.post("/api/watchlist/artist/sp-1/config",
                                json={"include_live": True, "include_live_tracks": False})
    assert response.status_code == 200, response.get_data(as_text=True)
    assert tuple(_live_tracks(db)) == (1, 0)
    shown = test_client.get("/api/watchlist/artist/sp-1/config").get_json()["config"]
    assert shown["include_live"] is True and shown["include_live_tracks"] is False

    # an unrelated save leaves the pair alone
    test_client.post("/api/watchlist/artist/sp-1/config", json={"include_remixes": False})
    assert tuple(_live_tracks(db)) == (1, 0)

    bad = test_client.post("/api/watchlist/artist/sp-1/config", json={"include_live_tracks": "maybe"})
    assert bad.status_code == 400


def test_the_scanner_reads_the_pair_from_the_artists_row(client):
    _test_client, db = client
    with db._get_connection() as conn:
        conn.execute("UPDATE watchlist_artists SET include_live=1, include_live_tracks=0, "
                     "follow_defaults=0 WHERE spotify_artist_id='sp-1'")
        conn.commit()
    artist = db.get_watchlist_artists()[0]
    assert artist.include_live is True and artist.include_live_tracks is False
    with db._get_connection() as conn:
        conn.execute("UPDATE watchlist_artists SET include_live_tracks=NULL")
        conn.commit()
    assert db.get_watchlist_artists()[0].include_live_tracks is None


def test_a_follower_shows_the_default_pair(client, monkeypatch):
    test_client, _db = client
    values = {"watchlist.global_include_live": True, "watchlist.global_include_live_tracks": False}
    real_get = web_server.config_manager.get
    monkeypatch.setattr(web_server.config_manager, "get",
                        lambda key, default=None: values.get(key, real_get(key, default)))
    shown = test_client.get("/api/watchlist/artist/sp-1/config").get_json()["config"]
    assert shown["follow_defaults"] is True
    assert shown["include_live"] is True and shown["include_live_tracks"] is False


def test_a_follower_given_live_by_a_client_that_knows_one_switch_gets_both(client):
    # the fill from the defaults pinned live tracks to the default (off), so
    # the same request that used to bring live bonus tracks stopped bringing them
    test_client, db = client
    response = test_client.post("/api/watchlist/artist/sp-1/config", json={"include_live": True})
    assert response.status_code == 200, response.get_data(as_text=True)
    assert tuple(_live_tracks(db)) == (1, None)
    assert response.get_json()["config"]["include_live_tracks"] is True
    with db._get_connection() as conn:
        assert conn.execute("SELECT follow_defaults FROM watchlist_artists").fetchone()[0] == 0


def test_a_follower_given_another_rule_starts_from_the_default_pair(client, monkeypatch):
    test_client, db = client
    values = {"watchlist.global_include_live": True, "watchlist.global_include_live_tracks": False}
    real_get = web_server.config_manager.get
    monkeypatch.setattr(web_server.config_manager, "get",
                        lambda key, default=None: values.get(key, real_get(key, default)))
    test_client.post("/api/watchlist/artist/sp-1/config", json={"include_remixes": True})
    assert tuple(_live_tracks(db)) == (1, 0)


def test_an_artists_settings_wait_for_the_lock_like_everything_else(client, monkeypatch):
    """these opened the database by themselves and gave up on a busy one after
    sqlite's own 5 s, so saving an artist during a big scan could fail"""
    import sqlite3
    test_client, db = client
    impatient = []
    real = sqlite3.connect

    def connect(path, *a, **kw):
        if str(path) == str(db.database_path) and kw.get("timeout", 5.0) < 30:
            impatient.append(kw)
        return real(path, *a, **kw)

    monkeypatch.setattr(sqlite3, "connect", connect)
    assert test_client.get("/api/watchlist/artist/sp-1/config").status_code == 200
    assert test_client.post("/api/watchlist/artist/sp-1/config", json={"include_eps": True}).status_code == 200
    linked = test_client.post("/api/watchlist/artist/sp-1/link-provider",
                              json={"provider": "deezer", "provider_id": "42"})
    assert linked.status_code == 200, linked.get_json()
    assert impatient == []
