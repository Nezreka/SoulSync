"""the tv home's hero preview (core/player/hero_preview.py, Dec 16): which
clip plays while focus rests on a title. part way in: the 30 s before the
resume point. a show on an unstarted episode: the end of the one before,
"Previously" (before its credits when they're marked). otherwise the
trailer, or nothing. throwaway sqlite only."""
from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest
from flask import Flask

import api.player_playlists as PP
import api.player_stream as PS
from core.player import hero_preview as HP
from core.player import progress

# ── the rule (pure) ──────────────────────────────────────────────────────


def test_resume_clip_is_the_30s_before_the_place():
    assert HP.resume_clip(1200.0) == (1170.0, 1200.0)
    assert HP.resume_clip(40.0) == (10.0, 40.0)
    assert HP.resume_clip(12.0) == (0.0, 12.0)


def test_tail_clip_stops_where_the_credits_start():
    assert HP.tail_clip(2700.0) == (2670.0, 2700.0)
    assert HP.tail_clip(2700.0, 2600.0) == (2570.0, 2600.0)
    # a credits marker in the first minute is a cold open's: the end stands
    assert HP.tail_clip(2700.0, 30.0) == (2670.0, 2700.0)
    # past the end is junk
    assert HP.tail_clip(2700.0, 2800.0) == (2670.0, 2700.0)
    # an unknown length is no clip, never a guess
    assert HP.tail_clip(None) is None
    assert HP.tail_clip(20.0) is None


def test_part_way_in_plays_the_30s_before_and_play_carries_on():
    p = HP.plan(("movie", "7"), 1200.0, trailer_key="abc")
    assert p["mode"] == HP.RESUME and p["label"] is None
    assert p["clip"] == {"item_type": "movie", "item_id": "7", "start": 1170.0, "end": 1200.0}
    assert p["play"] == {"item_type": "movie", "item_id": "7", "start": 1200.0}
    assert p["trailer"] is None


def test_under_30s_in_plays_the_trailer_and_play_starts_at_the_top():
    for place in (0.0, 15.0, 29.9):
        p = HP.plan(("movie", "7"), place, trailer_key="abc")
        assert p["mode"] == HP.TRAILER
        assert p["trailer"] == {"key": "abc", "url": "/api/player/trailer/abc/stream"}
        assert p["play"] == {"item_type": "movie", "item_id": "7", "start": 0.0}
        assert p["clip"] is None


def test_no_trailer_is_the_art_never_a_guessed_clip():
    p = HP.plan(("movie", "7"), 0.0)
    assert p["mode"] == HP.NONE and p["clip"] is None and p["trailer"] is None
    assert p["play"]["start"] == 0.0


def test_unstarted_next_episode_plays_previously_and_play_starts_it_from_the_top():
    prev = {"item_id": "41", "start": 2570.0, "end": 2600.0}
    p = HP.plan(("episode", "42"), 0.0, previous=prev, trailer_key="abc")
    assert p["mode"] == HP.PREVIOUSLY and p["label"] == "Previously"
    assert p["clip"] == {"item_type": "episode", "item_id": "41", "start": 2570.0, "end": 2600.0}
    assert p["play"] == {"item_type": "episode", "item_id": "42", "start": 0.0}


def test_part_watched_next_episode_resumes_over_previously():
    prev = {"item_id": "41", "start": 2570.0, "end": 2600.0}
    p = HP.plan(("episode", "42"), 600.0, previous=prev)
    assert p["mode"] == HP.RESUME
    assert p["clip"]["item_id"] == "42" and p["play"]["start"] == 600.0


def test_a_show_with_nothing_to_continue_has_no_play():
    p = HP.plan(None, 0.0, trailer_key="abc")
    assert p["mode"] == HP.TRAILER and p["play"] is None


def test_previously_is_only_for_episodes():
    p = HP.plan(("movie", "7"), 0.0, previous={"item_id": "1", "start": 0.0, "end": 30.0}, trailer_key="k")
    assert p["mode"] == HP.TRAILER


# ── the reads ────────────────────────────────────────────────────────────

@pytest.fixture
def vdb(tmp_path):
    from database.video_database import VideoDatabase
    return VideoDatabase(str(tmp_path / "video.db"))


@pytest.fixture
def pdb(tmp_path):
    from database.player_database import PlayerDatabase
    return PlayerDatabase(str(tmp_path / "player.db"))


def _library(vdb):
    """a movie and a show: S1E1, S1E2, S1E3 owned, a special last"""
    with vdb._get_connection() as conn:
        mid = conn.execute("INSERT INTO movies (title, has_file, runtime_minutes) VALUES ('Dune', 1, 155)").lastrowid
        sid = conn.execute("INSERT INTO shows (title) VALUES ('Severance')").lastrowid
        s0 = conn.execute("INSERT INTO seasons (show_id, season_number) VALUES (?, 0)", (sid,)).lastrowid
        s1 = conn.execute("INSERT INTO seasons (show_id, season_number) VALUES (?, 1)", (sid,)).lastrowid
        conn.execute("INSERT INTO episodes (show_id, season_id, season_number, episode_number, has_file, runtime_minutes) "
                     "VALUES (?, ?, 0, 1, 1, 20)", (sid, s0))
        eps = [conn.execute("INSERT INTO episodes (show_id, season_id, season_number, episode_number, has_file, "
                            "runtime_minutes) VALUES (?, ?, 1, ?, 1, 50)", (sid, s1, n)).lastrowid for n in (1, 2, 3)]
        conn.commit()
    return mid, sid, eps


def _watched_on_server(vdb, ep_id, when="2026-12-01 10:00:00"):
    with vdb._get_connection() as conn:
        conn.execute("UPDATE episodes SET play_count = 1, last_viewed_at = ? WHERE id = ?", (when, ep_id))
        conn.commit()


def _episode_file(vdb, ep_id, runtime_s, credits_at=None):
    with vdb._get_connection() as conn:
        fid = conn.execute("INSERT INTO media_files (episode_id, relative_path, size_bytes, runtime_seconds) "
                           "VALUES (?, ?, 1000, ?)", (ep_id, f"s1/e{ep_id}.mkv", runtime_s)).lastrowid
        if credits_at is not None:
            conn.execute("INSERT INTO video_segments (media_file_id, kind, start_s, end_s, source) "
                         "VALUES (?, 'credits', ?, ?, 'sidecar')", (fid, credits_at, runtime_s))
        conn.commit()
    return fid


def _build(vdb, pdb, kind, item_id, *, guest=False, trailer="tk1", asked=None):
    def trailer_for(k, i):
        if asked is not None:
            asked.append((k, i))
        return trailer
    return HP.build(vdb, pdb, kind=kind, item_id=item_id, profile_id=1, watcher_rows=None,
                    guest=guest, trailer_for=trailer_for)


def test_movie_part_way_in_the_player(vdb, pdb):
    mid, _sid, _eps = _library(vdb)
    progress.save(pdb, 1, "movie", str(mid), 1200, 9300)
    p = _build(vdb, pdb, "movie", mid)
    assert p["mode"] == HP.RESUME
    assert (p["clip"]["start"], p["clip"]["end"]) == (1170.0, 1200.0)
    assert p["play"] == {"item_type": "movie", "item_id": str(mid), "start": 1200.0}


def test_movie_part_way_on_the_media_server(vdb, pdb):
    mid, _sid, _eps = _library(vdb)
    with vdb._get_connection() as conn:
        conn.execute("UPDATE movies SET view_offset_ms = 600000, last_viewed_at = '2026-12-01 10:00:00' "
                     "WHERE id = ?", (mid,))
        conn.commit()
    assert _build(vdb, pdb, "movie", mid)["clip"]["end"] == 600.0


def test_movie_barely_started_gets_its_trailer(vdb, pdb):
    mid, _sid, _eps = _library(vdb)
    progress.save(pdb, 1, "movie", str(mid), 20, 9300)
    asked = []
    p = _build(vdb, pdb, "movie", mid, asked=asked)
    assert p["mode"] == HP.TRAILER and p["trailer"]["key"] == "tk1"
    assert asked == [("movie", mid)]
    assert p["play"]["start"] == 0.0


def test_movie_without_a_trailer_keeps_its_art(vdb, pdb):
    mid, _sid, _eps = _library(vdb)
    assert _build(vdb, pdb, "movie", mid, trailer=None)["mode"] == HP.NONE


def test_show_on_an_unstarted_episode_plays_the_end_of_the_last_one(vdb, pdb):
    _mid, sid, eps = _library(vdb)
    _watched_on_server(vdb, eps[0])
    _episode_file(vdb, eps[0], 2950.0, credits_at=2900.0)
    asked = []
    p = _build(vdb, pdb, "show", sid, asked=asked)
    assert p["mode"] == HP.PREVIOUSLY and p["label"] == "Previously"
    assert p["clip"] == {"item_type": "episode", "item_id": str(eps[0]), "start": 2870.0, "end": 2900.0}
    assert p["play"] == {"item_type": "episode", "item_id": str(eps[1]), "start": 0.0}
    # previously plays: no trailer lookup (a tmdb call) on the way
    assert asked == []


def test_previously_without_marked_credits_ends_at_the_files_end(vdb, pdb):
    _mid, sid, eps = _library(vdb)
    _watched_on_server(vdb, eps[0])
    _episode_file(vdb, eps[0], 2950.0)
    assert _build(vdb, pdb, "show", sid)["clip"]["end"] == 2950.0


def test_previously_falls_back_to_the_listed_runtime(vdb, pdb):
    _mid, sid, eps = _library(vdb)
    _watched_on_server(vdb, eps[0])
    # no file row: runtime_minutes 50
    assert _build(vdb, pdb, "show", sid)["clip"] == {
        "item_type": "episode", "item_id": str(eps[0]), "start": 2970.0, "end": 3000.0}


def test_finished_in_the_player_counts_as_watched(vdb, pdb):
    _mid, _sid, eps = _library(vdb)
    progress.finish(pdb, 1, "episode", str(eps[0]), 2950)
    p = _build(vdb, pdb, "episode", eps[1])
    assert p["mode"] == HP.PREVIOUSLY and p["clip"]["item_id"] == str(eps[0])
    assert p["clip"]["end"] == 2950.0


def test_show_on_a_part_watched_episode_resumes_it(vdb, pdb):
    _mid, sid, eps = _library(vdb)
    _watched_on_server(vdb, eps[0])
    progress.save(pdb, 1, "episode", str(eps[1]), 600, 3000)
    # the player pushes its place to the library (watched.sync_progress)
    with vdb._get_connection() as conn:
        conn.execute("UPDATE episodes SET view_offset_ms = 600000, last_viewed_at = '2026-12-02 10:00:00' "
                     "WHERE id = ?", (eps[1],))
        conn.commit()
    p = _build(vdb, pdb, "show", sid)
    assert p["mode"] == HP.RESUME
    assert p["clip"] == {"item_type": "episode", "item_id": str(eps[1]), "start": 570.0, "end": 600.0}
    assert p["play"]["start"] == 600.0


def test_show_never_watched_gets_the_trailer_and_no_play(vdb, pdb):
    _mid, sid, _eps = _library(vdb)
    asked = []
    p = _build(vdb, pdb, "show", sid, asked=asked)
    assert p["mode"] == HP.TRAILER and p["play"] is None
    assert asked == [("show", sid)]


def test_an_episode_whose_previous_was_skipped_never_spoils_it(vdb, pdb):
    _mid, sid, eps = _library(vdb)
    _watched_on_server(vdb, eps[0])
    # E2 never watched: E3's hero shows the show's trailer, not E2's ending
    asked = []
    p = _build(vdb, pdb, "episode", eps[2], asked=asked)
    assert p["mode"] == HP.TRAILER
    assert asked == [("show", sid)]
    assert p["play"] == {"item_type": "episode", "item_id": str(eps[2]), "start": 0.0}


def test_a_first_episode_has_no_previously(vdb, pdb):
    _mid, _sid, eps = _library(vdb)
    assert _build(vdb, pdb, "episode", eps[0])["mode"] == HP.TRAILER


def test_the_guest_gets_trailers_only(vdb, pdb):
    mid, sid, eps = _library(vdb)
    progress.save(pdb, 1, "movie", str(mid), 1200, 9300)
    _watched_on_server(vdb, eps[0])
    assert _build(vdb, pdb, "movie", mid, guest=True)["mode"] == HP.TRAILER
    p = _build(vdb, pdb, "show", sid, guest=True)
    assert p["mode"] == HP.TRAILER and p["play"] is None


# ── the route ────────────────────────────────────────────────────────────

@pytest.fixture
def client(vdb, pdb, monkeypatch):
    import api.player as P
    import api.video.kids as kids
    import core.video.enrichment.engine as E
    import core.video.watch_scope as WS
    monkeypatch.setattr(PP, "_pdb", lambda: pdb)
    monkeypatch.setattr(PP, "_vdb", lambda: vdb)
    monkeypatch.setattr(kids, "video_cap", lambda: None)
    monkeypatch.setattr(P, "_is_guest", lambda pid: False)
    monkeypatch.setattr(WS, "current_watcher", lambda: SimpleNamespace(rows=None))
    monkeypatch.setattr(E, "get_video_enrichment_engine",
                        lambda: SimpleNamespace(item_trailer=lambda k, i: "dQw4w9WgXcQ"))
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(PP.bp)
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["profile_id"] = 1
    return c


def test_route_answers_the_plan(client, vdb, pdb):
    mid, _sid, _eps = _library(vdb)
    progress.save(pdb, 1, "movie", str(mid), 1200, 9300)
    body = client.get(f"/api/player/preview/movie/{mid}").get_json()
    assert body["success"] is True
    assert body["preview"]["mode"] == "resume"
    assert body["preview"]["play"]["start"] == 1200.0


def test_route_refuses_other_kinds_and_missing_episodes(client):
    assert client.get("/api/player/preview/home/1").status_code == 400
    # a youtube id that isn't one
    assert client.get("/api/player/preview/youtube/1").status_code == 400
    assert client.get("/api/player/preview/episode/999").status_code == 404


def test_route_signs_the_trailer_for_a_player_without_headers(client, vdb, monkeypatch):
    mid, _sid, _eps = _library(vdb)
    tr = client.get(f"/api/player/preview/movie/{mid}").get_json()["preview"]["trailer"]
    assert tr["url"] == "/api/player/trailer/dQw4w9WgXcQ/stream"
    signed = tr["stream_url"]
    assert signed.startswith("/api/player/token-trailer/dQw4w9WgXcQ/stream?ct=")
    proxied = []
    monkeypatch.setattr(PP, "_proxy_trailer", lambda key: (proxied.append(key) or "ok"))
    assert client.get(signed).status_code == 200
    assert proxied == ["dQw4w9WgXcQ"]
    # the token is bound to its key: another trailer, or none, is refused
    ct = signed.split("ct=", 1)[1]
    assert client.get(f"/api/player/token-trailer/otherKey123/stream?ct={ct}").status_code == 401
    assert client.get("/api/player/token-trailer/dQw4w9WgXcQ/stream").status_code == 401
    assert proxied == ["dQw4w9WgXcQ"]


def test_route_holds_back_a_title_the_profile_cant_have(client, vdb, monkeypatch):
    import api.video.kids as kids
    mid, _sid, _eps = _library(vdb)
    monkeypatch.setattr(kids, "video_cap", lambda: object())
    monkeypatch.setattr(kids, "library_title_allowed", lambda db, k, i, cap: False)
    monkeypatch.setattr(kids, "restricted_response", lambda kind=None: (("no", 403)))
    assert client.get(f"/api/player/preview/movie/{mid}").status_code == 403


# ── youtube: the 30 s before the place, else its opening ─────────────────

YT = "dQw4w9WgXcQ"


def test_youtube_part_way_plays_the_30s_before_and_play_carries_on():
    p = HP.youtube_plan(YT, 400.0, 600.0)
    assert p["mode"] == HP.RESUME and p["label"] is None and p["trailer"] is None
    assert p["clip"] == {"item_type": "youtube", "item_id": YT, "start": 370.0, "end": 400.0}
    assert p["play"] == {"item_type": "youtube", "item_id": YT, "start": 400.0}


def test_youtube_unstarted_or_barely_started_plays_its_opening_from_the_top():
    for place in (0.0, 12.0, 29.9):
        p = HP.youtube_plan(YT, place, 600.0)
        assert p["mode"] == HP.START
        assert p["clip"] == {"item_type": "youtube", "item_id": YT, "start": 0.0, "end": 30.0}
        assert p["play"] == {"item_type": "youtube", "item_id": YT, "start": 0.0}
    # shorter than the clip: all of it; an unknown length: the first 30 s
    assert HP.youtube_plan(YT, 0.0, 18.0)["clip"]["end"] == 18.0
    assert HP.youtube_plan(YT, 0.0, None)["clip"]["end"] == 30.0


def test_youtube_not_downloaded_has_no_clip():
    p = HP.youtube_plan(YT, 400.0, 600.0, downloaded=False)
    assert p["mode"] == HP.NONE and p["clip"] is None and p["play"] is None


def _yt_downloaded(vdb, video_id=YT, duration="10:00"):
    with vdb._get_connection() as conn:
        conn.execute("INSERT INTO video_download_history (kind, source, outcome, media_id, dest_path) "
                     "VALUES ('youtube', 'youtube', 'completed', ?, '/yt/x.webm')", (video_id,))
        if duration is not None:
            conn.execute("INSERT INTO youtube_channel_videos (channel_id, youtube_id, duration) "
                         "VALUES ('UCx', ?, ?)", (video_id, duration))
        conn.commit()


def test_youtube_build_reads_the_players_place(vdb, pdb):
    _yt_downloaded(vdb)
    progress.save(pdb, 1, "youtube", YT, 300, 600)
    p = HP.build_youtube(vdb, pdb, video_id=YT, profile_id=1)
    assert p["mode"] == HP.RESUME and p["clip"]["start"] == 270.0 and p["play"]["start"] == 300.0
    # the guest records nothing: the opening
    assert HP.build_youtube(vdb, pdb, video_id=YT, profile_id=1, guest=True)["mode"] == HP.START


def test_youtube_build_finished_starts_over_and_reads_the_badge_length(vdb, pdb):
    _yt_downloaded(vdb)
    progress.finish(pdb, 1, "youtube", YT, 600)
    p = HP.build_youtube(vdb, pdb, video_id=YT, profile_id=1)
    assert p["mode"] == HP.START and p["clip"]["end"] == 30.0 and p["play"]["start"] == 0.0
    # the catalog's length is badge text
    _yt_downloaded(vdb, "shortVid01", duration="0:20")
    assert HP.build_youtube(vdb, pdb, video_id="shortVid01", profile_id=1)["clip"]["end"] == 20.0


def test_youtube_build_not_downloaded_or_pruned_is_the_art(vdb, pdb):
    progress.save(pdb, 1, "youtube", YT, 300, 600)
    assert HP.build_youtube(vdb, pdb, video_id=YT, profile_id=1)["mode"] == HP.NONE
    _yt_downloaded(vdb)
    with vdb._get_connection() as conn:
        conn.execute("UPDATE video_download_history SET pruned_at = '2026-12-01' WHERE media_id = ?", (YT,))
        conn.commit()
    assert HP.build_youtube(vdb, pdb, video_id=YT, profile_id=1)["mode"] == HP.NONE


def test_youtube_route_answers_the_plan(client, vdb, pdb):
    _yt_downloaded(vdb)
    progress.save(pdb, 1, "youtube", YT, 300, 600)
    body = client.get(f"/api/player/preview/youtube/{YT}").get_json()
    assert body["success"] is True
    assert body["preview"]["mode"] == "resume" and body["preview"]["play"]["start"] == 300.0
    assert body["preview"]["clip"]["item_type"] == "youtube"


def test_youtube_route_keeps_youtubes_own_gate(client, vdb, monkeypatch):
    """the same rule as the youtube pages: no video access, no preview"""
    import api.player as P
    _yt_downloaded(vdb)
    monkeypatch.setattr(P, "_youtube_gate", lambda: ("no", 403))
    assert client.get(f"/api/player/preview/youtube/{YT}").status_code == 403


def test_youtube_route_guest_gets_the_opening(client, vdb, pdb, monkeypatch):
    import api.player as P
    _yt_downloaded(vdb)
    progress.save(pdb, 1, "youtube", YT, 300, 600)
    monkeypatch.setattr(P, "_is_guest", lambda pid: True)
    assert client.get(f"/api/player/preview/youtube/{YT}").get_json()["preview"]["mode"] == "start"


# ── a preview isn't someone watching ─────────────────────────────────────

@pytest.mark.parametrize("item", ["movie/7", f"youtube/{YT}"])
@pytest.mark.parametrize("route", ["stream", "token_stream"])
def test_a_preview_stream_is_kept_out_of_server_activity(route, item, monkeypatch):
    """the call site: both stream routes skip the served note on ?preview=1"""
    noted = []
    monkeypatch.setattr(PS, "_note_served", lambda *a, **k: noted.append(a))
    monkeypatch.setattr(PS, "_admin_stopped", lambda *a: None)
    monkeypatch.setattr(PS, "_send_source", lambda item_type, source: "bytes")
    source = SimpleNamespace(mode="file", path="/x.mkv", mime="video/x-matroska", extra={})
    import core.player.playable as playable
    monkeypatch.setattr(playable, "resolve", lambda *a, **k: source)
    monkeypatch.setattr(PS, "_resolve_cast_source", lambda t, i: (1, None, source, None))
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(PS.bp)
    c = app.test_client()
    path = f"/api/player/stream/{item}" if route == "stream" else f"/api/player/token-stream/{item}?ct=x"
    sep = "&" if "?" in path else "?"
    assert c.get(path + sep + "preview=1").status_code == 200
    assert noted == []
    assert c.get(path).status_code == 200
    assert len(noted) == 1


def test_the_preview_route_is_open_to_paired_devices():
    """roku and the tv app call it with their device token"""
    from core.connect.device_access import PLAYBACK, device_access
    assert device_access(PP.player_hero_preview) == PLAYBACK
    assert device_access(PP.player_hero_preview_youtube) == PLAYBACK
    # the signed trailer route takes no device token: ?ct= is the credential
    assert "_verify_cast_token" in inspect.getsource(PP.player_token_trailer_stream)
