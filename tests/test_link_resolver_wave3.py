"""Tests for Wave 3: Paste any link, anywhere (unified multi-service URL parser,
multi-catalog fallback, library ownership check, by_id delegation, and /api/links + /api/v1/links routes)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from api import links as links_api
from core.search import by_id, link_resolver
from database.music_database import MusicDatabase


def test_parse_all_supported_services_and_rejects_unsafe_urls():
    cases = [
        ("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT", "spotify", "track", "4cOdK2wGLETKBW3PvgPWqT"),
        ("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M", "spotify", "playlist", "37i9dQZF1DXcBWIGoYBM5M"),
        ("spotify:album:4LH4d3cOWNNsVw41Gqt2kv", "spotify", "album", "4LH4d3cOWNNsVw41Gqt2kv"),
        ("https://music.apple.com/us/album/discovery/697194953?i=697195787", "itunes", "track", "697195787"),
        ("https://music.apple.com/us/playlist/pure-focus/pl.u-12345", "itunes", "playlist", "pl.u-12345"),
        ("https://tidal.com/browse/track/98765432", "tidal", "track", "98765432"),
        ("https://listen.tidal.com/album/55511122", "tidal", "album", "55511122"),
        ("https://open.qobuz.com/album/0060253780698", "qobuz", "album", "0060253780698"),
        ("https://play.qobuz.com/track/19283746", "qobuz", "track", "19283746"),
        ("https://www.deezer.com/playlist/908622995", "deezer", "playlist", "908622995"),
        ("https://music.youtube.com/watch?v=dQw4w9WgXcQ", "youtube", "track", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/playlist?list=PL1234567890", "youtube", "playlist", "PL1234567890"),
        ("https://soundcloud.com/daft-punk/around-the-world", "soundcloud", "track", "daft-punk/around-the-world"),
        ("https://soundcloud.com/daft-punk/sets/discovery", "soundcloud", "playlist", "daft-punk/sets/discovery"),
        ("https://aphextwin.bandcamp.com/album/selected-ambient-works", "bandcamp", "album", "aphextwin.bandcamp.com/album/selected-ambient-works"),
        ("https://song.link/s/4cOdK2wGLETKBW3PvgPWqT", "songlink", "track", "s/4cOdK2wGLETKBW3PvgPWqT"),
        ("770a1e6b-2d17-4bbe-a0c2-a3c4f77e9bce", "musicbrainz", None, "770a1e6b-2d17-4bbe-a0c2-a3c4f77e9bce"),
    ]
    for url, want_svc, want_kind, want_id in cases:
        parsed = link_resolver.parse_any_music_link(url)
        assert parsed is not None, f"failed to parse {url}"
        assert parsed.service == want_svc
        assert parsed.kind == want_kind
        assert parsed.item_id == want_id

    # Additional service URL shapes: on.soundcloud.com, Bandcamp track & artist, MusicBrainz URL, Discogs, album.link, odesli.co
    extra_cases = [
        ("https://on.soundcloud.com/AbCdEf123", "soundcloud", "track", "AbCdEf123"),
        ("https://aphextwin.bandcamp.com/track/xtal", "bandcamp", "track", "aphextwin.bandcamp.com/track/xtal"),
        ("https://aphextwin.bandcamp.com", "bandcamp", "artist", "aphextwin.bandcamp.com"),
        ("https://musicbrainz.org/recording/770a1e6b-2d17-4bbe-a0c2-a3c4f77e9bce", "musicbrainz", "track", "770a1e6b-2d17-4bbe-a0c2-a3c4f77e9bce"),
        ("https://www.discogs.com/master/26647-Daft-Punk-Discovery", "discogs", "album", "26647"),
        ("https://album.link/i/697194953", "songlink", "album", "i/697194953"),
        ("https://odesli.co/s/4cOdK2wGLETKBW3PvgPWqT", "songlink", None, "s/4cOdK2wGLETKBW3PvgPWqT"),
    ]
    for url, want_svc, want_kind, want_id in extra_cases:
        parsed = link_resolver.parse_any_music_link(url)
        assert parsed is not None, f"failed to parse {url}"
        assert parsed.service == want_svc
        assert parsed.kind == want_kind
        assert parsed.item_id == want_id

    # Reject unsafe / non-music / lookalike URLs
    assert link_resolver.parse_any_music_link("daft punk around the world") is None
    assert link_resolver.parse_any_music_link("https://user:pass@open.spotify.com/track/123") is None
    assert link_resolver.parse_any_music_link("https://evilbandcamp.com/album/foo") is None
    assert link_resolver.parse_any_music_link("https://tidal.com:8080/browse/track/123") is None
    assert link_resolver.parse_any_music_link("https://example.com/track/123") is None
    assert link_resolver.parse_any_music_link("ftp://open.spotify.com/track/123") is None


def test_default_http_get_rechecks_redirect_host_and_enforces_2mb_cap():
    class _FakeStreamResp:
        def __init__(self, status_code, headers=None, chunks=None):
            self.status_code = status_code
            self.ok = 200 <= status_code < 300
            self.headers = headers or {}
            self._chunks = chunks or []
            self.encoding = "utf-8"
            self.closed = False

        def iter_content(self, chunk_size=16384):
            yield from self._chunks

        def close(self):
            self.closed = True

    seen = []

    class _FakeSession:
        def __init__(self, handler):
            self._handler = handler

        def get(self, url, timeout=None, headers=None, allow_redirects=True, stream=False):
            assert allow_redirects is False
            assert stream is True
            seen.append(url)
            return self._handler(url)

    # 1. on.soundcloud.com redirect to canonical soundcloud.com is followed safely
    def _sc_redirect(url):
        if "on.soundcloud.com" in url:
            return _FakeStreamResp(302, headers={"Location": "https://soundcloud.com/daft-punk/around-the-world"})
        return _FakeStreamResp(200, chunks=[b"<title>Around the World</title>"])

    body = link_resolver._default_http_get(
        "https://on.soundcloud.com/AbCdEf",
        session=_FakeSession(_sc_redirect),
    )
    assert body == "<title>Around the World</title>"
    assert seen == [
        "https://on.soundcloud.com/AbCdEf",
        "https://soundcloud.com/daft-punk/around-the-world",
    ]

    # 2. Redirect to internal/metadata or non-music host is BLOCKED (never requested)
    seen.clear()

    def _evil_redirect(url):
        if "on.soundcloud.com" in url:
            return _FakeStreamResp(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        raise AssertionError(f"Should never fetch non-allowlisted redirect target {url}")

    blocked = link_resolver._default_http_get(
        "https://on.soundcloud.com/EvilHop",
        session=_FakeSession(_evil_redirect),
    )
    assert blocked is None
    assert seen == ["https://on.soundcloud.com/EvilHop"]

    # 3. Body exceeding 2 MB cap is aborted cleanly and returns None
    seen.clear()
    oversized = _FakeStreamResp(200, chunks=[b"A" * 512_000] * 6)  # 3 MB
    big_res = link_resolver._default_http_get(
        "https://tidal.com/browse/track/123",
        session=_FakeSession(lambda _u: oversized),
    )
    assert big_res is None
    assert oversized.closed is True


def test_library_ownership_precedence_isrc_then_mbid_then_name(tmp_path):
    db = MusicDatabase(str(tmp_path / "own_prec.db"))
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, sort_name) VALUES (1, 'Daft Punk', 'Daft Punk')")
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (10, 'Discovery', 1)")
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title, isrc, musicbrainz_id, duration) "
            "VALUES (101, 10, 'One More Time (ISRC Copy)', 'GBDUW0000059', NULL, 320000)"
        )
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title, isrc, musicbrainz_id, duration) "
            "VALUES (102, 10, 'Aerodynamic (MBID Copy)', NULL, '11111111-2222-3333-4444-555555555555', 210000)"
        )
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title, isrc, musicbrainz_id, duration) "
            "VALUES (103, 10, 'Digital Love', NULL, NULL, 298000)"
        )
        conn.commit()

    # 1. Exact ISRC match wins even when title does not match
    by_isrc = link_resolver.check_library_ownership(
        db,
        {"kind": "track", "title": "Different Title", "artist": "Other", "isrc": "GBDUW0000059"},
    )
    assert by_isrc["in_library"] is True and by_isrc["track_id"] == 101

    # 2. Exact MBID match wins when ISRC absent/unmatched
    by_mbid = link_resolver.check_library_ownership(
        db,
        {
            "kind": "track",
            "title": "Unmatched Title",
            "artist": "Other",
            "mbid": "11111111-2222-3333-4444-555555555555",
        },
    )
    assert by_mbid["in_library"] is True and by_mbid["track_id"] == 102

    # 3. Title + artist match when neither ISRC nor MBID is present
    by_name = link_resolver.check_library_ownership(
        db,
        {"kind": "track", "title": "Digital Love", "artist": "Daft Punk"},
    )
    assert by_name["in_library"] is True and by_name["track_id"] == 103


def test_cyrillic_library_ownership_matches_folded_titles(tmp_path):
    """SQLite LOWER() leaves Cyrillic unchanged, and _norm_key strips it,
    so a lowercased Сибирь used to miss the catalogue row."""
    from core.text.normalize import artist_name_key

    db = MusicDatabase(str(tmp_path / "own_cyr.db"))
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO lib2_artists (id, name, sort_name, name_key) VALUES (1, 'ПилОт', 'ПилОт', ?)",
            (artist_name_key("ПилОт"),),
        )
        conn.execute(
            "INSERT INTO lib2_artists (id, name, sort_name, name_key) VALUES (2, 'Земфира', 'Земфира', ?)",
            (artist_name_key("Земфира"),),
        )
        conn.execute(
            "INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (10, 'Этажи', 1)"
        )
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title, duration) VALUES (201, 10, 'Сибирь', 200000)"
        )
        conn.commit()

    track = link_resolver.check_library_ownership(
        db, {"kind": "track", "title": "сибирь", "artist": "пилот"},
    )
    assert track["in_library"] is True
    assert track["track_id"] == 201
    assert track["album_id"] == 10

    album = link_resolver.check_library_ownership(
        db, {"kind": "album", "title": "ЭТАЖИ", "artist": "ПилОт"},
    )
    assert album["in_library"] is True
    assert album["album_id"] == 10
    assert album["artist_id"] == 1
    assert album["owned_tracks"] == 1

    artist = link_resolver.check_library_ownership(
        db, {"kind": "artist", "title": "земфира"},
    )
    assert artist["in_library"] is True
    assert artist["artist_id"] == 2

    other = link_resolver.check_library_ownership(
        db, {"kind": "track", "title": "сибирь", "artist": "Земфира"},
    )
    assert other["in_library"] is False


def test_multi_catalog_fallback_and_library_ownership(tmp_path):
    db = MusicDatabase(str(tmp_path / "links.db"))
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, sort_name) VALUES (1, 'Daft Punk', 'Daft Punk')")
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (10, 'Discovery', 1)")
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title, isrc, duration) "
            "VALUES (100, 10, 'One More Time', 'GBDUW0000059', 320000)"
        )
        conn.commit()

    class FakeDeezer:
        def search_tracks(self, query, limit=5):
            return [{
                "id": "dz-999",
                "name": "One More Time",
                "artists": [{"name": "Daft Punk"}],
                "album": {"name": "Discovery", "image_url": "https://img/disc.jpg"},
                "duration_ms": 320000,
                "isrc": "GBDUW0000059",
            }]

    def fake_clients(source):
        if source == "deezer":
            return FakeDeezer()
        return None  # Tidal unconfigured!

    tidal_html = (
        '<meta property="og:title" content="Daft Punk - One More Time | TIDAL">'
        '<meta property="og:description" content="Listen to One More Time by Daft Punk on TIDAL">'
    )

    res = link_resolver.resolve_music_link(
        "https://tidal.com/browse/track/123456",
        db=db,
        client_resolver=fake_clients,
        http_get=lambda _u: tidal_html,
        use_cache=False,
    )
    assert res["available"] is True
    assert res["input_service"] == "tidal"
    assert res["resolved_via"] == "deezer"
    assert any(step["catalog"] == "tidal" and step["status"] == "unconfigured" for step in res["catalog_chain"])
    assert any(step["catalog"] == "deezer" and step["status"] == "fallback_hit" for step in res["catalog_chain"])
    assert res["isrc"] == "GBDUW0000059"
    # Matched in local library by ISRC -> Play now enabled, Wishlist/Download disabled!
    assert res["library"]["in_library"] is True
    assert res["library"]["track_id"] == 100
    assert res["library"]["album_id"] == 10
    assert res["actions"]["play_now"] is True
    assert res["actions"]["wishlist"] is False
    assert res["actions"]["download_now"] is False


def test_songlink_bandcamp_youtube_and_by_id_delegation():
    # 1. song.link expands to Deezer and resolves cleanly
    class FakeDeezer:
        def get_track_details(self, tid):
            return {
                "id": tid,
                "name": "Windowlicker",
                "artists": [{"name": "Aphex Twin"}],
                "album": {"name": "Windowlicker EP"},
                "duration_ms": 367000,
                "isrc": "GBBPW9900001",
            }

    res_sl = link_resolver.resolve_music_link(
        "https://song.link/s/4cOdK2wGLETKBW3PvgPWqT",
        client_resolver=lambda s: FakeDeezer() if s == "deezer" else None,
        odesli_expand=lambda _u: ["https://www.deezer.com/track/555"],
        use_cache=False,
    )
    assert res_sl["available"] is True
    assert res_sl["resolved_via"] == "deezer"
    assert res_sl["title"] == "Windowlicker"
    assert res_sl["actions"]["wishlist"] is True
    assert res_sl["actions"]["download_now"] is True

    # 2. Bandcamp album resolves with full tracklist
    res_bc = link_resolver.resolve_music_link(
        "https://aphextwin.bandcamp.com/album/selected-ambient-works",
        client_resolver=lambda _s: None,
        bandcamp_fetch=lambda url: {
            "title": "Selected Ambient Works",
            "artist": "Aphex Twin",
            "image_url": "https://bc/art.jpg",
            "tracks": [{"id": "t1", "name": "Xtal", "artists": [{"name": "Aphex Twin"}], "duration_ms": 294000}],
        },
        use_cache=False,
    )
    assert res_bc["available"] is True
    assert res_bc["kind"] == "album"
    assert res_bc["source"] == "bandcamp"
    assert len(res_bc["tracks"]) == 1

    # 3. YouTube playlist resolves cleanly
    res_yt = link_resolver.resolve_music_link(
        "https://www.youtube.com/playlist?list=PLabcdef1234",
        client_resolver=lambda _s: None,
        youtube_resolve=lambda _u: {
            "kind": "playlist",
            "id": "PLabcdef1234",
            "title": "Late Night Synth",
            "channel": "SynthWave",
            "results": [{"video_id": "abc12345678", "video_title": "Nightcall", "channel": "Kavinsky", "duration": 258}],
        },
        use_cache=False,
    )
    assert res_yt["available"] is True
    assert res_yt["kind"] == "playlist"
    assert res_yt["actions"]["import_playlist"] is True
    assert len(res_yt["tracks"]) == 1

    # 4. by_id.resolve_identifier delegates Tidal links seamlessly
    class FakeTidal:
        def get_track(self, tid):
            return {"id": tid, "name": "Genesis", "artists": [{"name": "Justice"}], "album": {"name": "Cross"}}

    bid = by_id.resolve_identifier(
        "https://tidal.com/browse/track/424242",
        deps=None,
        client_resolver=lambda s: FakeTidal() if s == "tidal" else None,
    )
    assert bid["available"] is True
    assert bid["tracks"][0]["name"] == "Genesis"


def test_links_web_and_v1_api_routes(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "links_api.db"))
    app = Flask(__name__)
    app.secret_key = "test-links"
    app.register_blueprint(links_api.bp)

    from flask import Blueprint

    v1 = Blueprint("test_v1", __name__)
    links_api.register_routes(v1)
    app.register_blueprint(v1, url_prefix="/api/v1")

    fake_resolved = {
        "available": True,
        "query": "https://tidal.com/browse/album/99",
        "input_service": "tidal",
        "source": "deezer",
        "resolved_via": "deezer",
        "catalog_chain": [{"catalog": "tidal", "status": "unconfigured"}, {"catalog": "deezer", "status": "fallback_hit"}],
        "kind": "album",
        "id": "99",
        "url": "https://tidal.com/browse/album/99",
        "title": "Cross",
        "artist": "Justice",
        "album": "Cross",
        "image_url": "",
        "duration_ms": 0,
        "release_date": "2007-06-11",
        "total_tracks": 2,
        "isrc": None,
        "mbid": None,
        "tracks": [
            {"id": "t1", "title": "Genesis", "artist": "Justice", "album": "Cross", "duration_ms": 234000},
            {"id": "t2", "title": "D.A.N.C.E.", "artist": "Justice", "album": "Cross", "duration_ms": 242000},
        ],
        "library": {"in_library": False, "playable": False, "track_id": None, "album_id": None, "artist_id": None, "owned_tracks": 0, "total_tracks": 2},
        "actions": {"play_now": False, "open_album": False, "open_artist": False, "wishlist": True, "download_now": True, "import_playlist": False},
    }

    monkeypatch.setattr(links_api, "_music_db", lambda: db)
    monkeypatch.setattr(links_api, "_search_deps", lambda: None)
    monkeypatch.setattr(link_resolver, "resolve_music_link", lambda raw, **kw: fake_resolved)
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: True)

    # Bypass require_api_key cleanly by configuring a valid test key on soulsync context
    class FakeCfg:
        def get(self, key, default=None):
            if key == "api.keys":
                return []
            return default

        def set(self, key, value):
            return None

    app.soulsync = {"config_manager": FakeCfg()}
    monkeypatch.setattr("api.auth._request_api_key", lambda: "sk_test")
    monkeypatch.setattr(
        "api.auth._match_api_key",
        lambda cfg, raw: {"id": "k1", "key_hash": "h1", "role": "admin", "scopes": ["*"]},
    )

    c = app.test_client()

    # 1. Web/app resolve route
    r1 = c.post("/api/links/resolve", json={"url": "https://tidal.com/browse/album/99"})
    assert r1.status_code == 200
    assert r1.get_json()["resolved_via"] == "deezer"

    # 2. v1 public REST route
    r2 = c.post("/api/v1/links/resolve", json={"url": "https://tidal.com/browse/album/99"})
    assert r2.status_code == 200
    assert r2.get_json()["data"]["title"] == "Cross"

    # 3. Quick action: wishlist whole album bundle (2 tracks)
    r3 = c.post("/api/links/action", json={"action": "wishlist", "item": fake_resolved})
    assert r3.status_code == 200
    body3 = r3.get_json()
    assert body3["success"] is True
    assert body3["total"] == 2
    assert body3["added"] >= 1


def _links_app(monkeypatch, tmp_path, *, refuses, may_download):
    """the links routes for a profile whose music.get map refuses (or not)
    and who may (or may not) download now"""
    import core.permissions as perms
    app = Flask(__name__)
    app.register_blueprint(links_api.bp)
    db = MusicDatabase(str(tmp_path / "links_gate.db"))
    monkeypatch.setattr(links_api, "_music_db", lambda: db)
    monkeypatch.setattr(links_api, "_search_deps", lambda: None)
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: True)
    monkeypatch.setattr(perms, "map_refuses", lambda perm, value=None: refuses and perm == "music.get")
    monkeypatch.setattr(links_api, "_may_download_now", lambda: may_download)
    resolved = {"available": True, "kind": "album", "title": "Cross", "artist": "Justice",
                "tracks": [{"id": "t1", "title": "Genesis", "artist": "Justice", "album": "Cross"}],
                "actions": {"wishlist": True, "download_now": True, "play_now": False}}
    monkeypatch.setattr(link_resolver, "resolve_music_link", lambda raw, **kw: dict(resolved))
    return app.test_client(), resolved


def test_a_profile_on_ask_can_wishlist_a_link_but_not_download_it(tmp_path, monkeypatch):
    c, item = _links_app(monkeypatch, tmp_path, refuses=False, may_download=False)
    offered = c.post("/api/links/resolve", json={"url": "https://tidal.com/browse/album/99"}).get_json()
    assert offered["actions"]["wishlist"] is True and offered["actions"]["download_now"] is False
    assert c.post("/api/links/action", json={"action": "download", "item": item}).status_code == 403
    assert c.post("/api/links/action", json={"action": "wishlist", "item": item}).status_code == 200


def test_a_profile_that_may_not_get_music_gets_neither(tmp_path, monkeypatch):
    c, item = _links_app(monkeypatch, tmp_path, refuses=True, may_download=False)
    offered = c.post("/api/links/resolve", json={"url": "https://tidal.com/browse/album/99"}).get_json()
    assert offered["actions"]["wishlist"] is False and offered["actions"]["download_now"] is False
    for action in ("wishlist", "download"):
        assert c.post("/api/links/action", json={"action": action, "item": item}).status_code == 403


def test_a_profile_that_may_download_is_offered_both(tmp_path, monkeypatch):
    c, item = _links_app(monkeypatch, tmp_path, refuses=False, may_download=True)
    offered = c.post("/api/links/resolve", json={"url": "https://tidal.com/browse/album/99"}).get_json()
    assert offered["actions"]["wishlist"] is True and offered["actions"]["download_now"] is True
    assert c.post("/api/links/action", json={"action": "download", "item": item}).status_code == 200


def test_accented_title_keeps_the_title_probe(tmp_path):
    """a non-ASCII title the LOWER() probe finds stays owned: the name_key
    fallback adds a path, it does not replace the title match when the
    link has no artist or credits the album artist as part of a group."""
    from core.text.normalize import artist_name_key

    db = MusicDatabase(str(tmp_path / "own_accent.db"))
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO lib2_artists (id, name, sort_name, name_key) VALUES (1, 'Energy 52 & Friends', 'Energy 52 & Friends', ?)",
            (artist_name_key("Energy 52 & Friends"),),
        )
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (10, 'Café Classics', 1)")
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title, duration) VALUES (201, 10, 'Café del Mar', 200000)"
        )
        conn.commit()

    for item in ({"kind": "track", "title": "Café del Mar"},
                 {"kind": "track", "title": "Café del Mar", "artist": "Energy 52"},
                 {"kind": "album", "title": "Café Classics", "artist": "Energy 52"}):
        assert link_resolver.check_library_ownership(db, item)["in_library"] is True, item


# ── a public playlist needs nobody's login ───────────────────────────────

SPOTIFY_LIST = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
APPLE_LIST = "https://music.apple.com/us/playlist/pure-focus/pl.u-12345"


def _a_public_list(**more):
    return {"id": "x", "type": "playlist", "name": "Morning", "subtitle": "Ann", "image_url": "https://i/x.jpg",
            "tracks": [{"id": "t1", "name": "One", "artists": [{"name": "Ann"}], "duration_ms": 61000},
                       {"id": "t2", "name": "Two", "artists": ["Ben"], "album": {"name": "Both"}}], **more}


@pytest.mark.parametrize("client", [None, SimpleNamespace(get_playlist=lambda _id: None)])
def test_a_public_spotify_playlist_is_read_from_its_page(monkeypatch, client):
    """it called a function that isn't there, and said nothing about it"""
    from core import spotify_public_scraper as page
    asked = []
    monkeypatch.setattr(page, "fetch_spotify_public", lambda kind, ident: asked.append((kind, ident)) or _a_public_list())
    out = link_resolver.resolve_music_link(SPOTIFY_LIST, client_resolver=lambda _s: client, http_get=lambda _u: None)
    assert asked == [("playlist", "37i9dQZF1DXcBWIGoYBM5M")]
    assert (out["available"], out["kind"], out["title"], out["artist"]) == (True, "playlist", "Morning", "Ann")
    assert [(t["title"], t["artist"]) for t in out["tracks"]] == [("One", "Ann"), ("Two", "Ben")]
    assert out["total_tracks"] == 2 and out["image_url"] == "https://i/x.jpg"


def test_a_public_apple_music_playlist_is_read_from_its_page(monkeypatch):
    from core.playlists import itunes_link
    monkeypatch.setattr(itunes_link, "_fetch_apple_music_playlist", lambda url, ident, country: _a_public_list(id=ident))
    out = link_resolver.resolve_music_link(APPLE_LIST, client_resolver=lambda _s: None, http_get=lambda _u: None)
    assert (out["available"], out["id"], out["title"]) == (True, "pl.u-12345", "Morning")
    assert [t["title"] for t in out["tracks"]] == ["One", "Two"]


def test_your_own_login_is_asked_first(monkeypatch):
    from core import spotify_public_scraper as page
    monkeypatch.setattr(page, "fetch_spotify_public", lambda *_a: pytest.fail("the login already had it"))
    mine = SimpleNamespace(get_playlist=lambda _id: _a_public_list(name="Mine"))
    out = link_resolver.resolve_music_link(SPOTIFY_LIST, client_resolver=lambda _s: mine, http_get=lambda _u: None)
    assert out["title"] == "Mine"


def test_a_page_that_says_no_is_not_a_playlist(monkeypatch):
    from core import spotify_public_scraper as page
    monkeypatch.setattr(page, "fetch_spotify_public", lambda *_a: {"error": "Failed to fetch Spotify page"})
    out = link_resolver.resolve_music_link(SPOTIFY_LIST, client_resolver=lambda _s: None, http_get=lambda _u: None)
    assert out["available"] is False
