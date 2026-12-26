"""a wish with no profile of its own uses its kind's default (new movies use /
new shows use) in the drain, rss and search now: the profile it's searched
under, the cutoff its owned copy is judged by and the folder its profile
files it in. 06ffdc8fb meant it to; the wishlist rows carry no ``kind``, so
it never got there. a library's default profile still comes first.
"""

from __future__ import annotations

import pytest

import core.video.libraries as libs
import core.video.quality_profile as qp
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
        return []

    vpw.auto_video_process_wishlist(
        {"_automation_id": "a", "max_concurrent": 1, "max_simultaneous_downloads": 10},
        _Deps(), media_type=media_type, active_keys=lambda mt: set(), search=search,
        enqueue=lambda *a, **k: False, record_outcome=lambda *a, **k: None,
        record_note=lambda *a, **k: None)
    return seen


def _kind_default(db, kind, *, cut="1080p", library="main", default_cut="720p"):
    """Default's cutoff, and a named profile set as the kind's default."""
    qp.save(db, dict(qp.load(db), cutoff_resolution=default_cut))
    named = qp.save_named(db, None, "New %s use" % kind, {"cutoff_resolution": cut, "library": library})
    qp.set_kind_default(db, kind, named["id"])
    return named["id"]


def _set_resolution(db, path, resolution):
    conn = db._get_connection()
    conn.execute("UPDATE media_files SET resolution=? WHERE relative_path=?", (resolution, path))
    conn.commit()
    conn.close()


def _movie(db, tmdb, res=None, server="plex"):
    db.add_movie_to_wishlist(tmdb, "Movie %s" % tmdb, year="2020", status="wanted")
    if res:
        db.upsert_movie(server, {"server_id": "m%s" % tmdb, "tmdb_id": tmdb, "title": "Movie %s" % tmdb,
                                 "file": {"relative_path": "m%s.mkv" % tmdb, "size_bytes": 5}})
        _set_resolution(db, "m%s.mkv" % tmdb, res)
    return db.movie_wishlist_to_download()[0]


def _episode(db, tmdb, res=None, server="plex"):
    db.add_episodes_to_wishlist(tmdb, "Show %s" % tmdb,
                                [{"season_number": 1, "episode_number": 1, "air_date": "2020-01-01"}])
    if res:
        db.upsert_show_tree(server, {"server_id": "s%s" % tmdb, "tmdb_id": tmdb, "title": "Show %s" % tmdb,
                                     "seasons": [{"season_number": 1, "episodes": [
                                         {"server_id": "e%s" % tmdb, "episode_number": 1, "title": "E1",
                                          "file": {"relative_path": "e%s.mkv" % tmdb, "size_bytes": 5}}]}]})
        _set_resolution(db, "e%s.mkv" % tmdb, res)
    return db.episode_wishlist_to_download()[0]


# ── the profile it's searched under, and the folder that profile files it in ──

def test_an_unpicked_movie_is_searched_under_new_movies_use(db):
    _kind_default(db, "movie", cut="2160p")
    row = _movie(db, 1)
    assert "kind" not in row                      # the wishlist row says nothing about its kind
    assert qp.load_for_item(db, row)["cutoff_resolution"] == "2160p"


def test_an_unpicked_episode_is_searched_under_new_shows_use(db):
    _kind_default(db, "show", cut="2160p")
    row = _episode(db, 9)
    assert qp.load_for_item(db, row)["cutoff_resolution"] == "2160p"
    _kind_default(db, "movie", cut="480p")        # a movie's default is not an episode's
    assert qp.load_for_item(db, row)["cutoff_resolution"] == "2160p"


@pytest.mark.parametrize("make", [_movie, _episode])
def test_a_kind_default_that_saves_to_4k_files_it_in_4k(db, make):
    kind = "movie" if make is _movie else "show"
    _kind_default(db, kind, library="4k")
    assert vpw._default_profile_library(make(db, 3)) == "4k"


def test_a_library_default_still_comes_before_the_kind_default(db):
    _kind_default(db, "movie", cut="1080p")
    named = qp.save_named(db, None, "Library pick", {"cutoff_resolution": "2160p"})
    main = next(lib for lib in libs.list_libraries(db, "movie") if lib["builtin"] == "main")
    libs.update_library(db, main["id"], {"options": {"quality_profile_id": named["id"]}})
    assert qp.load_for_item(db, _movie(db, 1))["cutoff_resolution"] == "2160p"


def test_a_pick_of_its_own_still_comes_first(db):
    _kind_default(db, "movie", cut="1080p")
    own = qp.save_named(db, None, "Own", {"cutoff_resolution": "480p"})
    row = dict(_movie(db, 1), quality_profile_id=own["id"])
    assert qp.load_for_item(db, row)["cutoff_resolution"] == "480p"


# ── the cutoff its owned copy is judged by ──

@pytest.mark.parametrize("server", ["plex", "jellyfin"])
def test_an_owned_movie_below_new_movies_use_is_searched_for_an_upgrade(db, server):
    _kind_default(db, "movie", cut="1080p", default_cut="720p")
    _movie(db, 1, "720p", server)
    assert ("movie", "1") in _drain("movie")
    assert db.wishlist_has("movie", tmdb_id=1)


@pytest.mark.parametrize("server", ["plex", "jellyfin"])
def test_an_owned_episode_at_new_shows_use_is_not_upgraded_toward_defaults(db, server):
    _kind_default(db, "show", cut="1080p", default_cut="2160p")
    _episode(db, 9, "1080p", server)
    assert ("episode", "9", 1, 1) not in _drain("episode")
