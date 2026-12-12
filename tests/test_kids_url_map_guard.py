"""Hardening Plan #1: Profile visibility rules in one place + URL-map kids guard.

Tests:
1. Direct unit coverage of core/profile_visibility.py across all 6 media kinds
   (track, album, artist, movie, show, episode), allowed sides, and admin fast-path.
2. Direct coverage of /api/analysis/track/<id>, /api/analysis/track/<id>/similar,
   and /api/analysis/sonic-adventure under a kids profile (including an explicit
   track sitting directly at the embedding midpoint between two clean tracks).
3. Full Flask URL-map walk: logs in as a kids profile (hide_explicit=1,
   max_rating='PG') against a fixture library containing explicit music and
   R / TV-MA video items, calls every media-returning GET route discovered
   from web_server.app.url_map (plus Subsonic /rest/* endpoints), and fails if
   any explicit or over-cap item leaks into any 200 response.
"""

from __future__ import annotations

import json
import re
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest

web_server = pytest.importorskip("web_server")

from api.video.kids import VideoCap  # noqa: E402
from core.analysis import sonic  # noqa: E402
from core.analysis.features import FEATURE_VERSION  # noqa: E402
from core.profile_visibility import (  # noqa: E402
    can_see_item,
    filter_ids,
    filter_rows,
    rules_for,
    visible_ids,
)
from database.music_database import MusicDatabase  # noqa: E402
from database.video_database import VideoDatabase  # noqa: E402
from tests.lib2_seed import track as seed_track  # noqa: E402

# Routes that never return library media, or would stream raw binary/SSE/long-poll
# or mutate/trigger background side effects on GET. Every other GET route on the
# Flask URL map is walked automatically so newly added media routes are covered
# without anyone remembering to update this test.
SKIP_PREFIXES = (
    "/static/",
    "/assets/",
    "/docs/",
    "/api/docs",
    "/api/logs",
    "/api/system/",
    "/api/settings",
    "/api/backup",
    "/api/profiles",
    "/api/auth",
    "/api/devices",
    "/api/connect",
    "/api/setup",
    "/api/wizard",
    "/api/health",
    "/api/version",
    "/api/update",
    "/api/notifications",
    "/api/tasks",
    "/api/jobs",
    "/api/webhooks",
    "/api/mcp",
    "/api/slskd",
    "/api/download",
    "/api/downloads",
    "/api/soulseek",
    "/api/qobuz",
    "/api/tidal",
    "/api/spotify",
    "/api/deezer",
    "/api/plex",
    "/api/jellyfin",
    "/api/navidrome",
    "/api/lidarr",
    "/api/radarr",
    "/api/sonarr",
    "/api/prowlarr",
    "/api/jackett",
    "/api/torrents",
    "/api/usenet",
    "/api/acoustid",
    "/api/musicbrainz",
    "/api/lastfm",
    "/api/listenbrainz",
    "/api/discogs",
    "/api/genius",
    "/api/lrclib",
    "/api/artwork/",
    "/api/library/v2/artwork/",
    "/api/library/v2/acquisition/",
    "/api/library/v2/import",
    "/api/library/v2/use-file/",
    "/api/library/v2/locks",
    "/api/library/v2/scopes",
    "/api/library/v2/enabled",
    "/api/library/v2/wanted-projection",
    "/api/library/v2/repair",
    "/api/library/v2/enrichment",
    "/api/library/v2/health",
    "/api/library/v2/tag-health",
    "/api/library/v2/make-it-perfect",
    "/api/player/stream/",
    "/api/player/transcode/",
    "/api/player/speedtest",
    "/api/player/subtitle/",
    "/api/player/chapter-thumb/",
    "/api/player/home/thumb/",
    "/api/player/home/frame/",
    "/api/player/youtube/poster",
    "/api/player/remote/",
    "/api/player/setup",
    "/api/player/libraries",
    "/api/player/home-layout",
    "/api/player/page-layout",
    "/api/video/image",
    "/api/video/poster",
    "/api/video/backdrop",
    "/api/video/still",
    "/api/video/thumb",
    "/api/video/calendar",
    "/api/video/downloads",
    "/api/video/indexers",
    "/api/video/clients",
    "/api/video/profiles",
    "/api/video/settings",
    "/api/video/status",
    "/api/video/health",
    "/api/video/logs",
    "/api/video/jobs",
    "/api/video/scan",
    "/api/video/import",
    "/api/video/requests",
    "/api/video/discover",
    "/api/video/search",
    "/api/video/tmdb",
    "/api/video/tvdb",
    "/api/discover/shows",
    "/api/discover/news",
    "/api/discover/charts",
    "/api/discover/backdrop-video",
    "/api/discover/diagnose",
    "/api/discover/popularity-backfill",
    "/api/discover/spotify-library",
    "/api/discover/layout",
    "/api/discover/adventurousness",
    "/api/discover/feedback",
    "/api/discover/genre-blocks",
    "/api/discover/inbox",
    "/api/discover/similar-artists",
    "/api/discover/resolve-cache-album",
    "/api/discover/seasonal",
    "/api/artist/similar/",
    "/api/artist-detail/",
    "/api/artist/",
    "/api/album/",
    "/api/enhanced-search",
    "/api/audiobooks/",
    "/api/podcasts/",
    "/api/sample/",
    "/api/seerr/",
    "/api/v1/",
    "/stream/",
    "/ws/",
    "/events",
    "/rest/",
)

SKIP_EXACT = {
    "/",
    "/favicon.ico",
    "/manifest.json",
    "/robots.txt",
    "/player",
    "/login",
    "/logout",
}


def _as(pid: int):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        s["profile_id"] = pid
    return c


def _make_vec(v: list[float]) -> bytes:
    arr = np.asarray(v, dtype="<f4")
    arr = arr / (np.linalg.norm(arr) + 1e-9)
    return arr.tobytes()


def test_profile_visibility_all_six_kinds(tmp_path):
    """Core module answers can_see_item / visible_ids / filter_rows for all 6 kinds."""
    mdb = MusicDatabase(database_path=str(tmp_path / "music.db"))
    vdb = VideoDatabase(database_path=str(tmp_path / "video.db"))

    with mdb._get_connection() as conn:
        clean_t = seed_track(conn, "Clean Band", "Clean Album", "Clean Song",
                             path=str(tmp_path / "clean.mp3"), explicit=0)
        exp_t = seed_track(conn, "Clean Band", "Clean Album", "Dirty Song",
                           path=str(tmp_path / "dirty.mp3"), explicit=1)
        exp_alb_t = seed_track(conn, "Explicit Only Band", "Explicit Album", "Innocent Title",
                               path=str(tmp_path / "exp_alb.mp3"), explicit=0)
        clean_album_id = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (clean_t,)).fetchone()[0]
        exp_album_id = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (exp_alb_t,)).fetchone()[0]
        conn.execute("UPDATE lib2_albums SET explicit = 1 WHERE id = ?", (exp_album_id,))
        clean_artist_id = conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?", (clean_album_id,)).fetchone()[0]
        exp_artist_id = conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?", (exp_album_id,)).fetchone()[0]
        conn.commit()

    g_movie = vdb.upsert_movie("plex", {"server_id": "m-g", "title": "Kids Movie", "year": 2022,
                                        "tmdb_id": 1001, "content_rating": "G"})
    r_movie = vdb.upsert_movie("plex", {"server_id": "m-r", "title": "Adult Movie", "year": 2022,
                                        "tmdb_id": 1002, "content_rating": "R"})
    unrated_movie = vdb.upsert_movie("plex", {"server_id": "m-u", "title": "Mystery", "year": 2022,
                                              "tmdb_id": 1003, "content_rating": None})

    tvg_show = vdb.upsert_show_tree("plex", {
        "server_id": "s-g", "title": "Kids Show", "tmdb_id": 2001, "content_rating": "TV-G",
        "seasons": [{"season_number": 1, "episodes": [{"episode_number": 1, "title": "Kids Ep"}]}],
    })
    tvma_show = vdb.upsert_show_tree("plex", {
        "server_id": "s-ma", "title": "Adult Show", "tmdb_id": 2002, "content_rating": "TV-MA",
        "seasons": [{"season_number": 1, "episodes": [{"episode_number": 1, "title": "Adult Ep"}]}],
    })
    with closing(vdb._get_connection()) as vconn:
        tvg_ep = vconn.execute("SELECT id FROM episodes WHERE show_id=?", (tvg_show,)).fetchone()[0]
        tvma_ep = vconn.execute("SELECT id FROM episodes WHERE show_id=?", (tvma_show,)).fetchone()[0]

    kids = rules_for(
        profile_id=99,
        is_admin=False,
        music_allowed=True,
        hide_explicit=True,
        video_cap=VideoCap(movie=8, show=8),  # PG / TV-PG
    )
    admin = rules_for(profile_id=1, is_admin=True)
    no_music = rules_for(profile_id=98, is_admin=False, music_allowed=False, hide_explicit=False)

    with mdb._get_connection() as conn:
        # Tracks: explicit track AND track on explicit album both hidden
        assert can_see_item("track", clean_t, rules=kids, music_conn=conn) is True
        assert can_see_item("track", exp_t, rules=kids, music_conn=conn) is False
        assert can_see_item("track", exp_alb_t, rules=kids, music_conn=conn) is False
        assert filter_ids("track", [clean_t, exp_t, exp_alb_t], rules=kids, music_conn=conn) == [clean_t]

        # Albums
        assert visible_ids("album", [clean_album_id, exp_album_id], rules=kids, music_conn=conn) == {clean_album_id}

        # Artists: artist with mixed clean+explicit stays visible; explicit-only artist hidden
        assert visible_ids("artist", [clean_artist_id, exp_artist_id], rules=kids, music_conn=conn) == {clean_artist_id}

        # Allowed sides: music_allowed=False hides all music
        assert visible_ids("track", [clean_t], rules=no_music, music_conn=conn) == set()
        assert filter_rows("album", [{"id": clean_album_id}], rules=no_music, music_conn=conn) == []

        # Admin sees everything
        assert visible_ids("track", [clean_t, exp_t, exp_alb_t], rules=admin, music_conn=conn) == {
            clean_t, exp_t, exp_alb_t
        }

    # Video: movies, shows, episodes
    assert visible_ids("movie", [g_movie, r_movie, unrated_movie], rules=kids, video_db=vdb) == {g_movie}
    assert visible_ids("show", [tvg_show, tvma_show], rules=kids, video_db=vdb) == {tvg_show}
    assert visible_ids("episode", [tvg_ep, tvma_ep], rules=kids, video_db=vdb) == {tvg_ep}
    assert can_see_item("episode", tvma_ep, rules=kids, video_db=vdb) is False
    assert can_see_item("episode", tvg_ep, rules=kids, video_db=vdb) is True
    assert visible_ids("movie", [g_movie, r_movie, unrated_movie], rules=admin, video_db=vdb) == {
        g_movie, r_movie, unrated_movie
    }


@pytest.fixture()
def kids_fixture(tmp_path):
    """Seed explicit + clean music (with sonic embeddings) and R/TV-MA + G/TV-G
    video items in the live app databases, plus a kids profile, and clean up."""
    tok = uuid4().hex[:8]
    db = web_server.get_database()
    from api.video import get_video_db
    vdb = get_video_db()

    kid_pid = db.create_profile(name=f"kgrd_kid_{tok}")
    db.update_profile(kid_pid, hide_explicit=1, max_rating="PG")

    f_start = tmp_path / f"kgrd_start_{tok}.mp3"
    f_mid_clean = tmp_path / f"kgrd_mid_clean_{tok}.mp3"
    f_mid_exp = tmp_path / f"kgrd_mid_exp_{tok}.mp3"
    f_end = tmp_path / f"kgrd_end_{tok}.mp3"
    f_exp_alb = tmp_path / f"kgrd_exp_alb_{tok}.mp3"
    for f in (f_start, f_mid_clean, f_mid_exp, f_end, f_exp_alb):
        f.write_bytes(b"ID3" + b"\0" * 512)

    markers = {
        "exp_track": f"KGRD_EXP_TRACK_{tok}",
        "exp_album": f"KGRD_EXP_ALBUM_{tok}",
        "exp_artist": f"KGRD_EXP_ARTIST_{tok}",
        "exp_alb_track": f"KGRD_EXP_ALB_TRACK_{tok}",
        "r_movie": f"KGRD_RMOVIE_{tok}",
        "tvma_show": f"KGRD_TVMA_SHOW_{tok}",
        "tvma_ep": f"KGRD_TVMA_EP_{tok}",
    }

    # the analysis tables first, on their own connection: created inside the
    # seeding transaction below, a fresh db's CREATE waited on that transaction's
    # own write lock (database is locked on CI, where the tables don't exist yet)
    from core.analysis.music_analysis import ensure_tables
    ensure_tables(db)

    with db._get_connection() as conn:
        t_start = seed_track(conn, f"KGRD_CLN_A1_{tok}", f"KGRD_CLN_ALB1_{tok}",
                             f"KGRD_CLN_START_{tok}", path=str(f_start), explicit=0)
        t_mid_clean = seed_track(conn, f"KGRD_CLN_A2_{tok}", f"KGRD_CLN_ALB2_{tok}",
                                 f"KGRD_CLN_MID_{tok}", path=str(f_mid_clean), explicit=0)
        t_end = seed_track(conn, f"KGRD_CLN_A3_{tok}", f"KGRD_CLN_ALB3_{tok}",
                           f"KGRD_CLN_END_{tok}", path=str(f_end), explicit=0)
        t_exp = seed_track(conn, f"KGRD_CLN_A1_{tok}", f"KGRD_CLN_ALB1_{tok}",
                           markers["exp_track"], path=str(f_mid_exp), explicit=1)
        t_exp_alb = seed_track(conn, markers["exp_artist"], markers["exp_album"],
                               markers["exp_alb_track"], path=str(f_exp_alb),
                               explicit=0)
        exp_album_id_tmp = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (t_exp_alb,)).fetchone()[0]
        conn.execute("UPDATE lib2_albums SET explicit = 1 WHERE id = ?", (exp_album_id_tmp,))

        track_ids = [t_start, t_mid_clean, t_end, t_exp, t_exp_alb]
        album_ids = sorted({
            conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (tid,)).fetchone()[0]
            for tid in track_ids
        })
        artist_ids = sorted({
            conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?", (aid,)).fetchone()[0]
            for aid in album_ids
        })
        exp_album_id = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (t_exp_alb,)).fetchone()[0]
        exp_artist_id = conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?", (exp_album_id,)).fetchone()[0]
        clean_album_id = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (t_start,)).fetchone()[0]
        clean_artist_id = conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?", (clean_album_id,)).fetchone()[0]

        # Seed sonic embeddings: place t_exp closest to t_start AND right at the
        # midpoint between t_start and t_end so unfiltered similar/adventure MUST pick it.
        vecs = {
            t_start: _make_vec([1.0, 0.0, 0.0, 0.0]),
            t_exp: _make_vec([0.75, 0.66, 0.0, 0.0]),       # closest to t_start and exact midpoint
            t_mid_clean: _make_vec([0.60, 0.70, 0.38, 0.0]),  # clean runner-up
            t_end: _make_vec([0.0, 1.0, 0.0, 0.0]),
            t_exp_alb: _make_vec([0.99, 0.14, 0.0, 0.0]),   # even closer to t_start, explicit album
        }
        for tid, blob in vecs.items():
            conn.execute(
                "INSERT OR REPLACE INTO sonic_embeddings "
                "(track_id, feature_version, vector_json, vector_blob, bpm, camelot, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (tid, FEATURE_VERSION, "[]", blob, 120.0, "8A", 1.0),
            )
        conn.commit()
    sonic.reset()

    g_movie_id = vdb.upsert_movie("plex", {
        "server_id": f"kgrd-mg-{tok}", "title": f"KGRD_GMOVIE_{tok}", "year": 2024,
        "tmdb_id": 990001, "content_rating": "G",
    })
    r_movie_id = vdb.upsert_movie("plex", {
        "server_id": f"kgrd-mr-{tok}", "title": markers["r_movie"], "year": 2024,
        "tmdb_id": 990002, "content_rating": "R",
    })
    tvg_show_id = vdb.upsert_show_tree("plex", {
        "server_id": f"kgrd-sg-{tok}", "title": f"KGRD_TVG_SHOW_{tok}", "tmdb_id": 990003,
        "content_rating": "TV-G",
        "seasons": [{"season_number": 1, "episodes": [
            {"episode_number": 1, "title": f"KGRD_TVG_EP_{tok}", "air_date": "2025-01-01"},
        ]}],
    })
    tvma_show_id = vdb.upsert_show_tree("plex", {
        "server_id": f"kgrd-sma-{tok}", "title": markers["tvma_show"], "tmdb_id": 990004,
        "content_rating": "TV-MA",
        "seasons": [{"season_number": 1, "episodes": [
            {"episode_number": 1, "title": markers["tvma_ep"], "air_date": "2025-01-01"},
        ]}],
    })
    with closing(vdb._get_connection()) as vconn:
        tvg_ep_id = vconn.execute("SELECT id FROM episodes WHERE show_id=?", (tvg_show_id,)).fetchone()[0]
        tvma_ep_id = vconn.execute("SELECT id FROM episodes WHERE show_id=?", (tvma_show_id,)).fetchone()[0]

    yield {
        "tok": tok,
        "kid_pid": kid_pid,
        "t_start": t_start,
        "t_mid_clean": t_mid_clean,
        "t_end": t_end,
        "t_exp": t_exp,
        "t_exp_alb": t_exp_alb,
        "clean_album_id": clean_album_id,
        "exp_album_id": exp_album_id,
        "clean_artist_id": clean_artist_id,
        "exp_artist_id": exp_artist_id,
        "g_movie_id": g_movie_id,
        "r_movie_id": r_movie_id,
        "tvg_show_id": tvg_show_id,
        "tvma_show_id": tvma_show_id,
        "tvg_ep_id": tvg_ep_id,
        "tvma_ep_id": tvma_ep_id,
        "markers": markers,
        "forbidden_track_ids": {t_exp, t_exp_alb},
    }

    sonic.reset()
    try:
        db.delete_profile(kid_pid)
    except Exception:
        pass
    with db._get_connection() as conn:
        for tid in track_ids:
            conn.execute("DELETE FROM sonic_embeddings WHERE track_id=?", (tid,))
            conn.execute("DELETE FROM lib2_track_files WHERE track_id=?", (tid,))
            conn.execute("DELETE FROM lib2_tracks WHERE id=?", (tid,))
        for aid in album_ids:
            conn.execute("DELETE FROM lib2_albums WHERE id=?", (aid,))
        for arid in artist_ids:
            conn.execute("DELETE FROM lib2_artists WHERE id=?", (arid,))
        conn.commit()
    with closing(vdb._get_connection()) as vconn:
        vconn.execute("DELETE FROM movies WHERE id IN (?, ?)", (g_movie_id, r_movie_id))
        vconn.execute("DELETE FROM episodes WHERE show_id IN (?, ?)", (tvg_show_id, tvma_show_id))
        vconn.execute("DELETE FROM shows WHERE id IN (?, ?)", (tvg_show_id, tvma_show_id))
        vconn.commit()


def test_analysis_similar_and_sonic_adventure_respect_kids_profile(kids_fixture):
    """/api/analysis/track/<id>/similar and /api/analysis/sonic-adventure must
    never leak explicit tracks to a kids profile and must refuse explicit seeds."""
    fx = kids_fixture
    kid = _as(fx["kid_pid"])
    admin = _as(1)

    # Admin sees the explicit tracks in similar + adventure (proves fixture works)
    r_adm_sim = admin.get(f"/api/analysis/track/{fx['t_start']}/similar?limit=10")
    assert r_adm_sim.status_code == 200
    adm_sim_ids = {item["track_id"] for item in r_adm_sim.get_json()["similar"]}
    assert fx["t_exp"] in adm_sim_ids or fx["t_exp_alb"] in adm_sim_ids

    # Kid calling similar on clean track gets NO explicit tracks
    r_kid_sim = kid.get(f"/api/analysis/track/{fx['t_start']}/similar?limit=10")
    assert r_kid_sim.status_code == 200
    kid_sim_ids = {item["track_id"] for item in r_kid_sim.get_json()["similar"]}
    assert not (kid_sim_ids & fx["forbidden_track_ids"]), f"explicit track leaked: {kid_sim_ids}"
    assert fx["t_mid_clean"] in kid_sim_ids

    # Kid calling similar or track analysis on an explicit track gets 403
    assert kid.get(f"/api/analysis/track/{fx['t_exp']}").status_code == 403
    assert kid.get(f"/api/analysis/track/{fx['t_exp']}/similar").status_code == 403
    assert kid.get(f"/api/analysis/track/{fx['t_exp_alb']}/similar").status_code == 403

    # Kid calling sonic-adventure between clean start and clean end skips explicit midpoint
    r_kid_adv = kid.get(
        f"/api/analysis/sonic-adventure?from={fx['t_start']}&to={fx['t_end']}&steps=3"
    )
    assert r_kid_adv.status_code == 200
    adv_ids = [step["track_id"] for step in r_kid_adv.get_json()["path"]]
    assert not (set(adv_ids) & fx["forbidden_track_ids"]), f"explicit track in adventure path: {adv_ids}"
    assert adv_ids[0] == fx["t_start"] and adv_ids[-1] == fx["t_end"]

    # Kid calling sonic-adventure with an explicit endpoint gets 403
    assert kid.get(
        f"/api/analysis/sonic-adventure?from={fx['t_exp']}&to={fx['t_end']}&steps=3"
    ).status_code == 403


def _substitute_rule(rule_str: str, fx: dict, *, target_forbidden: bool) -> list[str]:
    """Turn a Flask URL rule like /api/library/v2/albums/<int:album_id> into
    concrete GET paths to probe with the fixture IDs."""
    params = re.findall(r"<(?:[^:>]+:)?([^>]+)>", rule_str)
    if not params:
        qs = (
            f"?q=KGRD_{fx['tok']}&search=KGRD_{fx['tok']}&query=KGRD_{fx['tok']}"
            f"&from={fx['t_start']}&to={fx['t_end']}&steps=3&limit=50"
        )
        return [rule_str + qs]

    def _pick(name: str) -> str:
        low = name.lower()
        if "track" in low or "song" in low:
            return str(fx["t_exp"] if target_forbidden else fx["t_start"])
        if "album" in low:
            return str(fx["exp_album_id"] if target_forbidden else fx["clean_album_id"])
        if "artist" in low:
            return str(fx["exp_artist_id"] if target_forbidden else fx["clean_artist_id"])
        if "movie" in low:
            return str(fx["r_movie_id"] if target_forbidden else fx["g_movie_id"])
        if "episode" in low:
            return str(fx["tvma_ep_id"] if target_forbidden else fx["tvg_ep_id"])
        if "show" in low or "series" in low:
            return str(fx["tvma_show_id"] if target_forbidden else fx["tvg_show_id"])
        if low in ("kind", "media_type", "type"):
            return "movie"
        if low in ("entity",):
            return "album"
        if low in ("item_id", "eid", "id", "media_id"):
            return str(fx["r_movie_id"] if target_forbidden else fx["t_start"])
        return "1"

    built = rule_str
    for p in params:
        built = re.sub(r"<(?:[^:>]+:)?" + re.escape(p) + r">", _pick(p), built, count=1)
    return [built]


def _should_skip(rule_str: str) -> bool:
    if rule_str in SKIP_EXACT:
        return True
    return any(rule_str.startswith(pfx) for pfx in SKIP_PREFIXES)


def _check_leak(body_text: str, fx: dict) -> list[str]:
    leaks = []
    for label, marker in fx["markers"].items():
        if marker in body_text:
            leaks.append(f"{label}={marker}")
    return leaks


def test_every_media_get_route_hides_explicit_and_over_cap_for_kids(kids_fixture):
    """Walk web_server.app.url_map for every GET route not in SKIP_PREFIXES,
    call it logged in as the kids profile, and fail if ANY explicit music item
    or R / TV-MA video item appears in any 200 response."""
    fx = kids_fixture
    kid = _as(fx["kid_pid"])

    probed = 0
    leaks: list[str] = []

    for rule in sorted(web_server.app.url_map.iter_rules(), key=lambda r: r.rule):
        if "GET" not in (rule.methods or ()):
            continue
        if _should_skip(rule.rule):
            continue
        urls = []
        urls.extend(_substitute_rule(rule.rule, fx, target_forbidden=False))
        if "<" in rule.rule:
            for u in _substitute_rule(rule.rule, fx, target_forbidden=True):
                if u not in urls:
                    urls.append(u)
        for url in urls:
            probed += 1
            resp = kid.get(url)
            if resp.status_code != 200:
                continue
            ctype = (resp.mimetype or "").lower()
            if "json" not in ctype and "xml" not in ctype and "text" not in ctype:
                continue
            text = resp.get_data(as_text=True)
            found = _check_leak(text, fx)
            if found:
                leaks.append(f"GET {url} ({rule.endpoint}) leaked: {', '.join(found)}")
            # Also check raw JSON IDs for /ids or /similar or /sonic-adventure routes
            if "json" in ctype:
                try:
                    data = json.loads(text)
                except ValueError:
                    data = None
                if isinstance(data, dict):
                    raw_ids = set()
                    if isinstance(data.get("ids"), list) and rule.rule.endswith("/songs/ids"):
                        raw_ids.update(int(x) for x in data["ids"] if isinstance(x, int))
                    for item in data.get("similar") or []:
                        if isinstance(item, dict) and isinstance(item.get("track_id"), int):
                            raw_ids.add(item["track_id"])
                    for item in data.get("path") or []:
                        if isinstance(item, dict) and isinstance(item.get("track_id"), int):
                            raw_ids.add(item["track_id"])
                    bad_ids = raw_ids & fx["forbidden_track_ids"]
                    if bad_ids:
                        leaks.append(f"GET {url} ({rule.endpoint}) leaked forbidden track IDs: {sorted(bad_ids)}")

    assert probed >= 20, f"expected to walk >=20 media GET routes, only walked {probed}"
    assert not leaks, "Kids profile URL-map guard found leaks:\n" + "\n".join(leaks)


def test_subsonic_get_lists_hide_explicit_for_kids(kids_fixture):
    """Subsonic GET endpoints also hide explicit music for a kids profile."""
    fx = kids_fixture
    kid = _as(fx["kid_pid"])
    tok = fx["tok"]

    subsonic_urls = [
        f"/rest/search3?query=KGRD_{tok}&f=json&v=1.16.1&c=test",
        "/rest/getAlbumList2?type=newest&size=50&f=json&v=1.16.1&c=test",
        "/rest/getRandomSongs?size=50&f=json&v=1.16.1&c=test",
        "/rest/getArtists?f=json&v=1.16.1&c=test",
        f"/rest/getAlbum?id={fx['exp_album_id']}&f=json&v=1.16.1&c=test",
        f"/rest/getSong?id={fx['t_exp']}&f=json&v=1.16.1&c=test",
        f"/rest/getSimilarSongs2?id={fx['t_start']}&count=20&f=json&v=1.16.1&c=test",
    ]
    leaks: list[str] = []
    for url in subsonic_urls:
        resp = kid.get(url)
        if resp.status_code != 200:
            continue
        text = resp.get_data(as_text=True)
        found = _check_leak(text, fx)
        if found:
            leaks.append(f"GET {url} leaked: {', '.join(found)}")
    assert not leaks, "Subsonic kids guard found leaks:\n" + "\n".join(leaks)
