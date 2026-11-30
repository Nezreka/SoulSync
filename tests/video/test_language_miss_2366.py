"""#2366: a downloaded file in none of your languages says so.

the file's audio languages were on its card already; nothing said they weren't
the ones your quality profile asks for. a file whose read tracks name none of
the profile's languages now carries ``language_miss`` (those languages), and
the card offers a search for one that is."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.video import library_manage, quality_profile
from core.video.library_manage import language_miss
from database.video_database import VideoDatabase

PREFER_FR = {"audio_language_mode": "prefer", "audio_languages": ["fr"]}


@pytest.mark.parametrize("profile, langs, want", [
    (PREFER_FR, ["en"], ["fr"]),
    ({"audio_language_mode": "require", "audio_languages": ["fr", "de"]}, ["ja", "en"], ["fr", "de"]),
    (PREFER_FR, ["en", "fr"], None),                  # one french track is enough
    ({"audio_language_mode": "prefer", "audio_languages": ["pt"]}, ["pt-br"], None),
    (PREFER_FR, [], None),                            # untagged says nothing
    (PREFER_FR, None, None),                          # not read yet
    ({"audio_language_mode": "off", "audio_languages": ["fr"]}, ["en"], None),
    ({"audio_language_mode": "prefer", "audio_languages": []}, ["en"], None),
    ({}, ["en"], None),
])
def test_a_miss_is_only_a_read_file_with_none_of_the_asked_languages(profile, langs, want):
    assert language_miss(profile, langs) == want


@pytest.fixture()
def db(tmp_path):
    d = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    d.set_setting("movies_path", str(tmp_path / "Movies"))
    return d


def _file(db, movie_id, path: Path, langs):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 32)
    conn = db._get_connection()
    conn.execute(
        "INSERT INTO media_files (movie_id, relative_path, size_bytes, resolution, video_codec, "
        "audio_codec, audio_languages) VALUES (?,?,?,?,?,?,?)",
        (movie_id, str(path), 32, "1080", "h264", "aac", langs))
    conn.execute("UPDATE movies SET has_file=1 WHERE id=?", (movie_id,))
    conn.commit()
    conn.close()


def test_the_movie_tab_marks_the_copy_that_misses(db, tmp_path, monkeypatch):
    mid = db.upsert_movie("plex", {"server_id": "1", "title": "Dragons", "year": 2010,
                                   "tmdb_id": 10191})
    _file(db, mid, tmp_path / "Movies/Dragons (2010)/Dragons.en.mkv", "en")
    _file(db, mid, tmp_path / "Movies/Dragons (2010)/Dragons.vf.mkv", "fr,en")
    base = quality_profile.default_profile()
    monkeypatch.setattr(quality_profile, "profile_by_id",
                        lambda _db, _pid: {**base, **PREFER_FR})
    tab = library_manage.movie_library(db, mid)
    by_name = {f["filename"]: f["language_miss"] for f in tab["files"]}
    assert by_name == {"Dragons.en.mkv": ["fr"], "Dragons.vf.mkv": None}


def test_a_profile_that_asks_for_no_language_marks_nothing(db, tmp_path):
    mid = db.upsert_movie("plex", {"server_id": "1", "title": "Dragons", "year": 2010,
                                   "tmdb_id": 10191})
    _file(db, mid, tmp_path / "Movies/Dragons (2010)/Dragons.en.mkv", "en")
    tab = library_manage.movie_library(db, mid)
    assert [f["language_miss"] for f in tab["files"]] == [None]
