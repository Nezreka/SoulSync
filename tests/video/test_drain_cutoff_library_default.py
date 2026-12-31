"""an owned wish with no profile of its own is judged against its library's
default profile's cutoff, the same profile the drain searches it under
(load_for_item), whether or not some other row in the pass carries a
profile. the drain, search now and rss sync all judge it the same way.

the drain tests run the real drain over the real wishlist queries; only the
search and the enqueue are faked. the control tests open the gate on purpose
(a second wish with a profile of its own in the same pass) and pass without
the fix too.
"""

from __future__ import annotations

import pytest

import core.video.libraries as libs
import core.video.quality_profile as qp
import core.video.rss_sync as rss
import core.video.wishlist_search as ws
from core.automation.handlers import video_process_wishlist as vpw
from database.video_database import VideoDatabase


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(libs, "title_tags", lambda db, kind, tmdb_id: {"genres": [], "keywords": []})
    monkeypatch.setattr(vpw, "_backfill_movie_available_dates", lambda *a, **k: None)


@pytest.fixture()
def db(tmp_path):
    import api.video as videoapi
    vdb = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    vdb.set_setting("movies_path", "/media/movies")
    vdb.set_setting("tv_path", "/media/tv")
    videoapi._video_db = vdb
    try:
        yield vdb
    finally:
        videoapi._video_db = None


class _Deps:
    def update_progress(self, *a, **k):
        pass


def _drain(media_type):
    seen = []

    def search(item, mt):
        seen.append(vpw.item_key(item, mt))
        return []                      # nothing found: only what was searched matters

    vpw.auto_video_process_wishlist(
        {"_automation_id": "a", "max_concurrent": 1, "max_simultaneous_downloads": 10},
        _Deps(), media_type=media_type, active_keys=lambda mt: set(), search=search,
        enqueue=lambda *a, **k: False, record_outcome=lambda *a, **k: None,
        record_note=lambda *a, **k: None)
    return seen


def _search_now(db, media_type, monkeypatch):
    """what search now's background prep (search all) keeps to search"""
    monkeypatch.setattr(vpw, "_default_active_keys", lambda mt: set())
    rows = (db.movie_wishlist_to_download(due_only=False) if media_type == "movie"
            else db.episode_wishlist_to_download(due_only=False))
    todo = ws._prepare(rows, media_type, user_initiated=False)
    ws._finish(todo, media_type)
    return [vpw.item_key(it, media_type) for it in todo]


def _rss(db, monkeypatch):
    """what rss sync ranks a release for: an owned row at its cutoff never gets there"""
    db.set_setting("download_mode", "torrent")
    ranked = []
    monkeypatch.setattr(rss, "_prescreen", lambda hits, titles: hits)
    monkeypatch.setattr(rss, "_rank", lambda pool, item, mt: ranked.append(vpw.item_key(item, mt)) or [])
    monkeypatch.setattr(vpw, "_default_active_keys", lambda mt: set())
    rss._rss_pass_inner(fetch=lambda: [{"title": "x", "protocol": "torrent", "guid": "g"}],
                        log=lambda *a: None, extto=False)
    return ranked


def _set_resolution(db, path, resolution):
    conn = db._get_connection()
    conn.execute("UPDATE media_files SET resolution=? WHERE relative_path=?", (resolution, path))
    conn.commit()
    conn.close()


def _profiles(db, *, default_cut, library_cut, kind):
    """Default's cutoff, and a named profile set as the main library's default."""
    qp.save(db, dict(qp.load(db), cutoff_resolution=default_cut))
    named = qp.save_named(db, None, "Library pick", {"cutoff_resolution": library_cut})
    main = next(lib for lib in libs.list_libraries(db, kind) if lib["builtin"] == "main")
    libs.update_library(db, main["id"], {"options": {"quality_profile_id": named["id"]}})
    return named["id"]


def _owned_movie(db, tmdb, res, server="plex", **wish):
    db.add_movie_to_wishlist(tmdb, "Movie %s" % tmdb, year="2020", status="wanted", **wish)
    db.upsert_movie(server, {"server_id": "m%s" % tmdb, "tmdb_id": tmdb, "title": "Movie %s" % tmdb,
                             "file": {"relative_path": "m%s.mkv" % tmdb, "size_bytes": 5}})
    _set_resolution(db, "m%s.mkv" % tmdb, res)


def _owned_episode(db, tmdb, res, server="plex"):
    db.add_episodes_to_wishlist(tmdb, "Show %s" % tmdb,
                                [{"season_number": 1, "episode_number": 1, "air_date": "2020-01-01"}])
    db.upsert_show_tree(server, {"server_id": "s%s" % tmdb, "tmdb_id": tmdb, "title": "Show %s" % tmdb,
                                 "seasons": [{"season_number": 1, "episodes": [
                                     {"server_id": "e%s" % tmdb, "episode_number": 1, "title": "E1",
                                      "file": {"relative_path": "e%s.mkv" % tmdb, "size_bytes": 5}}]}]})
    _set_resolution(db, "e%s.mkv" % tmdb, res)


def _set_pick(db, kind, tmdb, pid):
    conn = db._get_connection()
    conn.execute("UPDATE video_wishlist SET quality_profile_id=? WHERE kind=? AND tmdb_id=?", (pid, kind, tmdb))
    conn.commit()
    conn.close()


# ── the library's cutoff is higher than Default's: the owned copy should upgrade ──

@pytest.mark.parametrize("server", ["plex", "jellyfin"])
def test_a_movie_below_its_library_cutoff_is_searched_for_an_upgrade(db, server):
    _profiles(db, default_cut="720p", library_cut="1080p", kind="movie")
    _owned_movie(db, 1, "720p", server)
    # what the drain searches this row under: its library's profile
    assert qp.load_for_item(db, db.movie_wishlist_to_download()[0])["cutoff_resolution"] == "1080p"
    assert ("movie", "1") in _drain("movie")
    assert db.wishlist_has("movie", tmdb_id=1)


@pytest.mark.parametrize("server", ["plex", "jellyfin"])
def test_an_episode_below_its_library_cutoff_is_searched_for_an_upgrade(db, server):
    _profiles(db, default_cut="720p", library_cut="1080p", kind="show")
    _owned_episode(db, 9, "720p", server)
    assert ("episode", "9", 1, 1) in _drain("episode")
    assert db.wishlist_has("episode", tmdb_id=9, season_number=1, episode_number=1)


def test_control_the_same_movie_is_searched_once_another_wish_has_a_profile(db):
    pid = _profiles(db, default_cut="720p", library_cut="1080p", kind="movie")
    _owned_movie(db, 1, "720p")
    db.add_movie_to_wishlist(2, "Movie 2", year="2020", status="wanted")
    _set_pick(db, "movie", 2, pid)          # any row with a profile opens the gate
    assert ("movie", "1") in _drain("movie")


# ── the library's cutoff is lower than Default's: the owned copy is done ──

@pytest.mark.parametrize("server", ["plex", "jellyfin"])
def test_a_movie_at_its_library_cutoff_is_not_upgraded_toward_defaults(db, server):
    _profiles(db, default_cut="2160p", library_cut="1080p", kind="movie")
    _owned_movie(db, 1, "1080p", server)
    assert ("movie", "1") not in _drain("movie")


@pytest.mark.parametrize("server", ["plex", "jellyfin"])
def test_an_episode_at_its_library_cutoff_is_not_upgraded_toward_defaults(db, server):
    _profiles(db, default_cut="2160p", library_cut="1080p", kind="show")
    _owned_episode(db, 9, "1080p", server)
    assert ("episode", "9", 1, 1) not in _drain("episode")


def test_control_at_its_library_cutoff_once_another_wish_has_a_profile(db):
    pid = _profiles(db, default_cut="2160p", library_cut="1080p", kind="movie")
    _owned_movie(db, 1, "1080p")
    db.add_movie_to_wishlist(2, "Movie 2", year="2020", status="wanted")
    _set_pick(db, "movie", 2, pid)
    assert ("movie", "1") not in _drain("movie")


# ── search now (search all) and rss sync judge it the same way ──

@pytest.mark.parametrize("server", ["plex", "jellyfin"])
def test_search_now_judges_an_owned_movie_by_its_library_cutoff(db, server, monkeypatch):
    _profiles(db, default_cut="720p", library_cut="1080p", kind="movie")
    _owned_movie(db, 1, "720p", server)
    assert ("movie", "1") in _search_now(db, "movie", monkeypatch)


@pytest.mark.parametrize("server", ["plex", "jellyfin"])
def test_search_now_leaves_an_owned_episode_at_its_library_cutoff(db, server, monkeypatch):
    _profiles(db, default_cut="2160p", library_cut="1080p", kind="show")
    _owned_episode(db, 9, "1080p", server)
    assert ("episode", "9", 1, 1) not in _search_now(db, "episode", monkeypatch)


@pytest.mark.parametrize("server", ["plex", "jellyfin"])
def test_rss_judges_an_owned_movie_by_its_library_cutoff(db, server, monkeypatch):
    _profiles(db, default_cut="720p", library_cut="1080p", kind="movie")
    _owned_movie(db, 1, "720p", server)
    assert ("movie", "1") in _rss(db, monkeypatch)


@pytest.mark.parametrize("server", ["plex", "jellyfin"])
def test_rss_leaves_an_owned_episode_at_its_library_cutoff(db, server, monkeypatch):
    _profiles(db, default_cut="2160p", library_cut="1080p", kind="show")
    _owned_episode(db, 9, "1080p", server)
    _owned_movie(db, 2, "720p", server)     # something for rss to rank, so a quiet pass proves nothing
    assert _rss(db, monkeypatch) == [("movie", "2")]


# ── nothing set: the one global read stays ──

def test_with_no_library_default_the_rows_are_not_read_one_by_one(db, monkeypatch):
    qp.save(db, dict(qp.load(db), cutoff_resolution="1080p"))
    _owned_movie(db, 1, "720p")
    _owned_movie(db, 2, "1080p")
    calls = []
    monkeypatch.setattr(vpw, "_cutoff_rank_for_item", lambda item: calls.append(item) or 0)
    assert vpw.per_item_cutoff(db.movie_wishlist_to_download(), "movie") is None
    assert _drain("movie") == [("movie", "1")]      # below Default's cutoff: searched; at it: not
    assert _search_now(db, "movie", monkeypatch) == [("movie", "1")]
    assert calls == []
