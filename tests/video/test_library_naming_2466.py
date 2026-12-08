"""#2466 part 2: a library with naming templates of its own.

the template is picked by the folder a file is filed under (render_path's
root), inside the renderer, so the importer, mass rename and the naming
check can't pick different ones and rename a file back and forth."""
import os

import pytest

from core.video import libraries as libs
from core.video import organization as org
from database.video_database import VideoDatabase


@pytest.fixture(autouse=True)
def _no_tmdb(monkeypatch):
    monkeypatch.setattr(libs, "title_tags", lambda db, kind, tmdb_id: {"genres": [], "keywords": []})


@pytest.fixture()
def db(tmp_path):
    vdb = VideoDatabase(database_path=str(tmp_path / "video.db"))
    vdb.set_setting("movies_path", str(tmp_path / "movies"))
    vdb.set_setting("tv_path", str(tmp_path / "tv"))
    return vdb


MOVIE = {"title": "Heat", "year": 1995, "quality": "Bluray-1080p", "resolution": "1080p"}
EPISODE = {"series": "Cowboy Bebop", "title": "Cowboy Bebop", "year": 1998, "season": 1, "episode": 5,
           "episode_title": "Ballad of Fallen Angels", "quality": "WEB-1080p", "resolution": "1080p"}


def _standup(db, tmp_path):
    return libs.create_library(db, {"kind": "movie", "name": "Stand-up", "path": str(tmp_path / "standup"),
                                    "naming": {"movie_template": "$title ($year)"}})


def test_a_library_names_its_own_files(db, tmp_path):
    _standup(db, tmp_path)
    s = org.load(db)
    mine = org.render_path("movie", str(tmp_path / "standup"), MOVIE, s, ".mkv")
    assert mine["path"] == os.path.join(str(tmp_path / "standup"), "Heat (1995).mkv")
    # every other library keeps Settings' template
    main = org.render_path("movie", str(tmp_path / "movies"), MOVIE, s, ".mkv")
    assert main["path"] == os.path.join(str(tmp_path / "movies"), "Heat (1995)", "Heat (1995) Bluray-1080p.mkv")


def test_a_folder_inside_the_library_and_the_deepest_library_win(db, tmp_path):
    _standup(db, tmp_path)
    libs.create_library(db, {"kind": "movie", "name": "Specials", "path": str(tmp_path / "standup" / "specials"),
                             "naming": {"movie_template": "$title"}})
    s = org.load(db)
    assert org.library_of(s, str(tmp_path / "standup" / "x"))["path"].endswith("standup")
    assert org.library_of(s, str(tmp_path / "standup" / "specials"))["path"].endswith("specials")
    # a sibling folder whose name starts the same is another folder
    assert org.library_of(s, str(tmp_path / "standup2")) is None


def test_an_anime_show_takes_its_librarys_anime_template(db, tmp_path):
    root = str(tmp_path / "anime-tv")
    libs.create_library(db, {"kind": "show", "name": "Anime", "path": root,
                             "naming": {"episode_template": "$series/$episodetitle",
                                        "anime_episode_template": "$series/E$episode"}})
    s = org.load(db)
    anime = org.for_series_type(s, "anime")
    assert org.render_path("episode", root, EPISODE, anime, ".mkv")["filename"] == "E05.mkv"
    plain = org.render_path("episode", root, EPISODE, s, ".mkv")
    assert plain["filename"] == "Ballad of Fallen Angels.mkv"
    # the folders below the series follow the same library
    assert org.episode_folders_below_series(s, EPISODE, root) == []
    assert org.episode_folders_below_series(s, EPISODE) == ["Season 01"]


def test_questions_asked_before_naming_see_every_template(db, tmp_path):
    libs.create_library(db, {"kind": "movie", "name": "IMDb named", "path": str(tmp_path / "imdb"),
                             "naming": {"movie_template": "$title {imdb-$imdbid}"}})
    s = org.load(db)
    assert any("$imdbid" in t for t in org.templates_in_use(s, "movie"))
    assert not any("$imdbid" in t for t in org.templates_in_use(s, "episode"))


def test_the_naming_page_never_saves_the_libraries_templates(db, tmp_path):
    _standup(db, tmp_path)
    loaded = org.load(db)
    assert org.LIBRARY_NAMING_KEY in loaded
    org.save(db, loaded)   # what the page sends back
    import json
    assert org.LIBRARY_NAMING_KEY not in json.loads(db.get_setting("organization"))


def test_an_empty_template_inherits_and_unknown_keys_drop(db, tmp_path):
    lib = libs.create_library(db, {"kind": "movie", "name": "Kids", "path": str(tmp_path / "kids"),
                                   "naming": {"movie_template": "  ", "bogus": "x"}})
    assert lib["options"]["naming"] == {}
    assert org.library_of(org.load(db), str(tmp_path / "kids")) is None
