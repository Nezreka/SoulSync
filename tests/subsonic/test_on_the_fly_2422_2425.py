"""Tests for Subsonic on-the-fly enhancements: #2422, #2423, #2424, #2425."""

from __future__ import annotations

import json
import os
import time
from types import SimpleNamespace

from flask import Flask, Response

from api import subsonic as S
from core.subsonic import on_the_fly as OTF


class _Cfg:
    def __init__(self, values=None):
        self._v = dict(values or {})

    def get(self, key, default=None):
        return self._v.get(key, default)

    def _decrypt_value(self, value):
        return value


def _make_app(mdb, cfg_dict, *, downloader=None, ext_search=None, proxy_url=None):
    from flask import g

    app = Flask(__name__)
    app.secret_key = "test-otf-2422"
    cfg = _Cfg(cfg_dict)
    S.configure(
        get_database=lambda: mdb,
        config_manager=cfg,
        serve_file=lambda path: Response(open(path, "rb").read(), mimetype="audio/mpeg"),
        resolve_path=lambda path: path if path and os.path.exists(path) else None,
        proxy_url=proxy_url,
        otf_downloader=downloader,
        otf_search=ext_search,
        version="test",
    )

    @app.before_request
    def _auth():
        dev, refusal = S.authenticate(mdb)
        if refusal is not None:
            return refusal
        if dev is not None:
            g.device_auth = True
            g.device = dev
            g.profile_id = dev["profile_id"]

    app.register_blueprint(S.create_blueprint())
    return app


def _make_auth(mdb):
    from core.connect import device_tokens as T
    from core.subsonic import store as Store

    pid = mdb.create_profile("Wolf")
    with mdb._get_connection() as conn:
        conn.execute("UPDATE profiles SET is_admin = 1 WHERE id = ?", (pid,))
        conn.commit()
    token, did = T.create(
        mdb,
        name="Feishin",
        platform="desktop",
        app="Feishin",
        kind=T.KIND_MUSIC,
        ip="127.0.0.1",
    )
    T.pick_profile(mdb, did, pid)
    Store.save_app_password(mdb, did, pid, "apppass123", lambda v: v)
    return pid, {"apiKey": token, "v": "1.16.1", "c": "Feishin", "f": "json"}


def _seed_library_track(mdb, *, artist="Known Artist", album="Known Album", title="Owned Song", genre="Indie"):
    from tests.subsonic.conftest import Seed

    s = Seed(mdb)
    a = s.artist(artist)
    al = s.album(a, album, year=2024, genres=json.dumps([genre]))
    t = s.track(al, title, duration=210000, path=f"/music/{title}.flac")
    return a, al, t


def test_otf_provider_keys_cover_art_and_unplayed_prune(tmp_path):
    """#2422 shared foundation: provider-prefixed keys, coverArt on OTF songs,
    and pruning stale unplayed rows."""
    from database.music_database import MusicDatabase

    mdb = MusicDatabase(str(tmp_path / "m.db"))

    # Deezer ID must NOT be stored as sp:<id>
    dz = OTF.register_track(
        mdb,
        title="Midnight City",
        artist="M83",
        album="Hurry Up",
        duration_ms=243000,
        provider="deezer",
        provider_id="998877",
        cover_url="https://cdn.example.com/m83.jpg",
        release_year="2011-10-18",
    )
    assert dz["track_key"] == "dz:998877"
    assert dz["provider"] == "deezer"
    assert dz["provider_id"] == "998877"
    assert dz["spotify_id"] is None
    assert dz["release_year"] == 2011

    song = OTF.to_subsonic_song(dz)
    assert song["coverArt"] == f"otf-{dz['id']}"
    assert song["year"] == 2011

    # Stale unplayed row is pruned after TTL
    future = time.time() + 10 * 86400
    removed = OTF.prune_expired(mdb, ttl=7, now=future)
    assert removed == 1
    assert OTF.get_track(mdb, dz["id"]) is None


def test_otf_search_profile_scoped_and_links_library_ids(tmp_path):
    """#2422: search3 returns catalogue hits with covers, links existing library
    artist/album IDs, and skips short 1-char external queries."""
    from database.music_database import MusicDatabase

    mdb = MusicDatabase(str(tmp_path / "m.db"))
    artist_id, album_id, _ = _seed_library_track(mdb, artist="Boards of Canada", album="Geogaddi", title="Music Is Math")
    _, auth = _make_auth(mdb)

    calls = []

    def fake_search(q, limit):
        calls.append((q, limit))
        return [
            {
                "title": "Roygbiv",
                "artist": "Boards of Canada",
                "album": "Geogaddi",
                "duration_ms": 151000,
                "provider": "deezer",
                "provider_id": "123456",
                "cover_url": "https://cdn.example.com/boc.jpg",
                "release_year": 1998,
            }
        ]

    app = _make_app(mdb, {"music_apps.on_the_fly_enabled": True}, ext_search=fake_search)
    client = app.test_client()

    # 1-char query must NOT hit external search
    r_short = client.get("/rest/search3", query_string={**auth, "query": "a"})
    assert r_short.status_code == 200
    assert calls == []

    # Real query returns external hit with coverArt + linked library artistId/albumId
    r = client.get("/rest/search3", query_string={**auth, "query": "Roygbiv"})
    songs = r.get_json()["subsonic-response"]["searchResult3"]["song"]
    assert len(songs) == 1
    assert songs[0]["id"].startswith("otf-")
    assert songs[0]["coverArt"] == songs[0]["id"]
    assert songs[0]["artistId"] == f"ar-{artist_id}"
    assert songs[0]["albumId"] == f"al-{album_id}"
    assert len(calls) == 1


def test_otf_direct_stream_proxies_immediately_and_caches_in_background(tmp_path, monkeypatch):
    """#2423: first play resolves HTTPS stream URL immediately and proxies it
    with custom headers while kicking off deduplicated background caching."""
    from database.music_database import MusicDatabase

    mdb = MusicDatabase(str(tmp_path / "m.db"))
    _, auth = _make_auth(mdb)
    otf = OTF.register_track(mdb, title="Fast Start", artist="Tester", duration_ms=180000)
    OTF.clear_stream_cache()

    fake_resolved = OTF.ResolvedOtfStream(
        url="https://audio.example.com/stream.webm",
        content_type="audio/webm",
        headers={"User-Agent": "TestAgent/1.0"},
        suffix="webm",
        file_size=4096,
        bitrate=160,
    )
    bg_started = []
    proxied = []

    monkeypatch.setattr(OTF, "resolve_stream", lambda db, row, **kw: fake_resolved)
    monkeypatch.setattr(OTF, "start_background_cache", lambda db, row, **kw: bg_started.append(row["id"]) or True)

    def fake_proxy(url, headers=None):
        proxied.append((url, headers))
        return Response(b"FAKE-WEBM-BYTES", status=206, mimetype="audio/webm", headers={"Accept-Ranges": "bytes"})

    app = _make_app(mdb, {"music_apps.on_the_fly_enabled": True}, proxy_url=fake_proxy)
    r = app.test_client().get("/rest/stream", query_string={**auth, "id": f"otf-{otf['id']}"})
    assert r.status_code == 206
    assert r.data == b"FAKE-WEBM-BYTES"
    assert proxied == [("https://audio.example.com/stream.webm", {"User-Agent": "TestAgent/1.0"})]
    assert bg_started == [otf["id"]]
    # Play count incremented immediately
    assert OTF.get_track(mdb, otf["id"])["play_count"] == 1

    # Subsequent mid-track Range seek or 2-byte probe must NOT double-count play_count
    r_seek = app.test_client().get(
        "/rest/stream",
        query_string={**auth, "id": f"otf-{otf['id']}"},
        headers={"Range": "bytes=65536-"},
    )
    assert r_seek.status_code == 206
    r_probe = app.test_client().get(
        "/rest/stream",
        query_string={**auth, "id": f"otf-{otf['id']}"},
        headers={"Range": "bytes=0-1"},
    )
    assert r_probe.status_code == 206
    assert OTF.get_track(mdb, otf["id"])["play_count"] == 1


def test_daily_mixes_include_unowned_tracks_when_otf_enabled(tmp_path, monkeypatch):
    """#2424: Daily Mixes include unowned discovery songs in mix order when OTF
    is on, and omit them when OTF is off."""
    from database.music_database import MusicDatabase

    mdb = MusicDatabase(str(tmp_path / "m.db"))
    _, _, owned_tid = _seed_library_track(mdb, artist="Daft Punk", album="Discovery", title="One More Time")
    pid, auth = _make_auth(mdb)

    mix_payload = {
        "mixes": [
            {
                "name": "Daily Mix 1",
                "subtitle": "Electronic",
                "tracks": [
                    {"owned": True, "lib2_track_id": owned_tid, "name": "One More Time", "duration_ms": 320000},
                    {
                        "owned": False,
                        "name": "Nightcall",
                        "artists": [{"name": "Kavinsky"}],
                        "album": {"name": "OutRun", "images": [{"url": "https://cdn.example.com/outrun.jpg"}]},
                        "duration_ms": 258000,
                        "source": "deezer",
                        "id": "dz-777",
                    },
                ],
            }
        ]
    }
    monkeypatch.setattr(mdb, "get_curated_playlist", lambda key, profile_id=None: mix_payload)

    # OTF OFF -> only the 1 owned song
    app_off = _make_app(mdb, {"music_apps.on_the_fly_enabled": False})
    r_off = app_off.test_client().get("/rest/getPlaylist", query_string={**auth, "id": "mx-1"})
    pl_off = r_off.get_json()["subsonic-response"]["playlist"]
    assert pl_off["songCount"] == 1
    assert [s["title"] for s in pl_off["entry"]] == ["One More Time"]

    # OTF ON -> both owned and unowned in original order, with coverArt
    app_on = _make_app(mdb, {"music_apps.on_the_fly_enabled": True})
    r_on = app_on.test_client().get("/rest/getPlaylist", query_string={**auth, "id": "mx-1"})
    pl_on = r_on.get_json()["subsonic-response"]["playlist"]
    assert pl_on["songCount"] == 2
    assert [s["title"] for s in pl_on["entry"]] == ["One More Time", "Nightcall"]
    assert pl_on["entry"][1]["id"].startswith("otf-")
    assert pl_on["entry"][1]["coverArt"] == pl_on["entry"][1]["id"]


def test_similar_songs_blends_discovery_pool_when_otf_enabled(tmp_path):
    """#2425: getSimilarSongs2 blends unowned discovery_pool tracks for similar
    artists when OTF is on, with zero live network calls."""
    from database.music_database import MusicDatabase

    mdb = MusicDatabase(str(tmp_path / "m.db"))
    a1, al1, tid1 = _seed_library_track(mdb, artist="Tycho", album="Dive", title="A Walk", genre="Ambient")
    _, _, tid2 = _seed_library_track(mdb, artist="Bonobo", album="Black Sands", title="Kiara", genre="Ambient")
    pid, auth = _make_auth(mdb)

    with mdb._get_connection() as conn:
        conn.execute(
            "INSERT INTO similar_artists (source_artist_id, similar_artist_name, similarity_rank, profile_id) "
            "VALUES (?, 'Emancipator', 1, ?)",
            (str(a1), pid),
        )
        conn.execute(
            """
            INSERT INTO discovery_pool
                (deezer_track_id, source, track_name, artist_name, album_name,
                 album_cover_url, duration_ms, popularity, track_data_json, artist_genres, profile_id)
            VALUES ('555111', 'deezer', 'Soon It Will Be Cold Enough', 'Emancipator', 'Soon It Will Be Cold Enough',
                    'https://cdn.example.com/emancipator.jpg', 240000, 75, '{}', ?, ?)
            """,
            (json.dumps(["ambient", "downtempo"]), pid),
        )
        conn.commit()

    app = _make_app(mdb, {"music_apps.on_the_fly_enabled": True})
    r = app.test_client().get("/rest/getSimilarSongs2", query_string={**auth, "id": f"tr-{tid1}", "count": "10"})
    songs = r.get_json()["subsonic-response"]["similarSongs2"]["song"]
    titles = [s["title"] for s in songs]
    assert "Soon It Will Be Cold Enough" in titles
    otf_hits = [s for s in songs if s["id"].startswith("otf-")]
    assert len(otf_hits) == 1
    assert otf_hits[0]["coverArt"] == otf_hits[0]["id"]

    # Also verify album-seeded getSimilarSongs2 works (L.Album dataclass)
    r_alb_seed = app.test_client().get(
        "/rest/getSimilarSongs2", query_string={**auth, "id": f"al-{al1}", "count": "5"}
    )
    assert r_alb_seed.status_code == 200
    assert r_alb_seed.get_json()["subsonic-response"]["status"] == "ok"

    # Also verify OTF song can be used as a seed for getSimilarSongs2
    r_otf_seed = app.test_client().get(
        "/rest/getSimilarSongs2", query_string={**auth, "id": otf_hits[0]["id"], "count": "5"}
    )
    assert r_otf_seed.status_code == 200
    assert r_otf_seed.get_json()["subsonic-response"]["status"] == "ok"

    # Also verify getLyricsBySongId accepts OTF IDs cleanly
    r_lyr = app.test_client().get(
        "/rest/getLyricsBySongId", query_string={**auth, "id": otf_hits[0]["id"]}
    )
    assert r_lyr.status_code == 200
    assert r_lyr.get_json()["subsonic-response"]["status"] == "ok"
    _ = SimpleNamespace(tid2=tid2)
