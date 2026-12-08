"""#2491: soulsync's own pages show the poster an overlay run just pushed.

plex took the new art, but soulsync kept serving the old one: its title row
still named the old thumb path and its image cache held the old copy, until a
scan and a hard refresh. apply, remove and reset all go through
push_poster_bytes, which now follows the new thumb path and forgets the old
cached copies (every size), for that one title only."""
from urllib.parse import quote

import pytest

from core.image_cache import ImageCache
from core.video.overlays import service
from database.video_database import VideoDatabase

OLD = "/library/metadata/77/thumb/1700000000"
NEW = "/library/metadata/77/thumb/1765000000"


def _plex_url(path, width):
    return ("http://plex:32400/photo/:/transcode?width=%d&height=%d&url=%s&X-Plex-Token=t"
            % (width, width * 3 // 2, quote(path, safe="")))


def test_forget_drops_every_cached_size_of_one_poster_and_nothing_else(tmp_path):
    cache = ImageCache(tmp_path / "cache")
    for w in (140, 300):
        cache.store_bytes(_plex_url(OLD, w), b"old poster")
    other = _plex_url("/library/metadata/78/thumb/1700000000", 300)
    cache.store_bytes(other, b"someone else")
    assert cache.forget_matching({OLD, quote(OLD, safe="")}) == 2
    with cache._db() as conn:
        left = [r["original_url"] for r in conn.execute("SELECT original_url FROM image_cache")]
    assert left == [other]
    # a fragment too short to be one title's is refused
    assert cache.forget_matching({"/a"}) == 0


@pytest.fixture()
def db(tmp_path):
    vdb = VideoDatabase(database_path=str(tmp_path / "video.db"))
    conn = vdb._get_connection()
    try:
        conn.execute("INSERT INTO movies(id, title, server_source, server_id, poster_url) "
                     "VALUES (1, 'Heat', 'plex', '77', ?)", (OLD,))
        conn.execute("INSERT INTO movies(id, title, server_source, server_id, poster_url) "
                     "VALUES (2, 'Ronin', 'jellyfin', 'abcdef12', '/Items/abcdef12/Images/Primary')")
        conn.execute("INSERT INTO movies(id, title, server_source, server_id, poster_url) "
                     "VALUES (3, 'Thief', 'plex', '79', 'https://image.tmdb.org/t/p/w500/x.jpg')")
        conn.commit()
    finally:
        conn.close()
    return vdb


@pytest.fixture()
def forgot(monkeypatch):
    seen = []

    class Cache:
        def forget_matching(self, fragments):
            seen.append(set(fragments))
            return 1

    monkeypatch.setattr("core.image_cache.get_image_cache", lambda: Cache())
    return seen


def _poster(db, item_id):
    return db.get_art_ref("movie", item_id, "poster")["poster_url"]


def test_a_plex_push_follows_the_new_thumb_and_forgets_the_old_copies(db, forgot, monkeypatch):
    monkeypatch.setattr("core.video.sources.set_video_poster",
                        lambda *a, **k: {"ok": True, "poster_key": "upload-1", "thumb": NEW})
    assert service.push_poster_bytes(db, "movie", 1, b"jpeg") == "upload-1"
    assert _poster(db, 1) == NEW
    assert forgot == [{OLD, quote(OLD, safe="")}]


def test_a_jellyfin_push_forgets_its_one_image_slot(db, forgot, monkeypatch):
    monkeypatch.setattr("core.video.sources.set_video_poster", lambda *a, **k: {"ok": True})
    assert service.push_poster_bytes(db, "movie", 2, b"jpeg") == "ok"
    assert "/Items/abcdef12/Images/Primary" in forgot[0]


def test_a_failed_push_changes_nothing(db, forgot, monkeypatch):
    monkeypatch.setattr("core.video.sources.set_video_poster", lambda *a, **k: {"ok": False})
    assert service.push_poster_bytes(db, "movie", 1, b"jpeg") is None
    assert _poster(db, 1) == OLD and forgot == []


def test_a_poster_the_library_picked_elsewhere_is_left_alone(db, forgot, monkeypatch):
    monkeypatch.setattr("core.video.sources.set_video_poster",
                        lambda *a, **k: {"ok": True, "thumb": "/library/metadata/79/thumb/1"})
    service.push_poster_bytes(db, "movie", 3, b"jpeg")
    assert _poster(db, 3) == "https://image.tmdb.org/t/p/w500/x.jpg"


def test_a_run_forgets_its_old_posters_once_at_the_end(db, forgot, monkeypatch):
    """an apply over thousands of titles must not scan the image cache once
    per poster: the run hands its whole batch over when it ends"""
    monkeypatch.setattr("core.video.sources.set_video_poster",
                        lambda *a, **k: {"ok": True, "thumb": None})
    with service.poster_refresh_batch():
        service.push_poster_bytes(db, "movie", 1, b"jpeg")
        service.push_poster_bytes(db, "movie", 2, b"jpeg")
        assert forgot == []
    assert len(forgot) == 1
    assert OLD in forgot[0] and "/Items/abcdef12/Images/Primary" in forgot[0]
