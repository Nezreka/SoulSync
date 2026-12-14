"""#2720: the movie Get panel asks where one movie stands: the profile's wish
and the newest download of it, whichever id the download was started under."""

import sqlite3

from database.video_database import VideoDatabase


def _db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "v.db"))


def test_nothing_known(tmp_path):
    assert _db(tmp_path).movie_get_state(949) == {"wish": None, "download": None}


def test_wish_and_newest_download(tmp_path):
    db = _db(tmp_path)
    db.add_movie_to_wishlist(949, "Heat", year=1995, profile_id=1)
    db.add_video_download({"kind": "movie", "title": "Heat", "media_id": "949", "media_source": "tmdb",
                           "status": "failed", "error": "stalled"})
    newest = db.add_video_download({"kind": "movie", "title": "Heat", "media_id": "949", "media_source": "tmdb",
                                    "status": "downloading", "release_title": "Heat.1995.1080p"})
    db.update_video_download(newest, progress=40.0)
    # another movie's download is not this one's
    db.add_video_download({"kind": "movie", "title": "Other", "media_id": "950", "media_source": "tmdb",
                           "status": "downloading"})
    st = db.movie_get_state(949, profile_id=1)
    assert st["wish"]["status"] == "wanted"
    assert (st["download"]["id"], st["download"]["status"], st["download"]["progress"]) == (newest, "downloading", 40.0)
    # another profile's wish is theirs
    assert db.movie_get_state(949, profile_id=2)["wish"] is None


def test_a_library_regrab_counts(tmp_path):
    db = _db(tmp_path)
    conn = sqlite3.connect(str(tmp_path / "v.db"))
    cur = conn.execute("INSERT INTO movies (title, tmdb_id) VALUES ('Heat', 949)")
    conn.commit()
    lib_id = cur.lastrowid
    conn.close()
    dl = db.add_video_download({"kind": "movie", "title": "Heat", "media_id": str(lib_id), "media_source": "library"})
    db.update_video_download(dl, status="failed", error="no seeders")
    assert db.movie_get_state(949)["download"]["error"] == "no seeders"
