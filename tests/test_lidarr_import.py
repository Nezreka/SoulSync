"""coming from lidarr: read lidarr, never change it, bring in what's picked"""

from __future__ import annotations

import pytest

from core import lidarr_import as li


class _Resp:
    def __init__(self, code, data):
        self.status_code, self._data = code, data

    def json(self):
        if isinstance(self._data, Exception):
            raise self._data
        return self._data


class _Session:
    """a lidarr that only answers GETs: anything else would be a change"""

    def __init__(self, routes, code=200):
        self.routes, self.code, self.asked = routes, code, []

    def get(self, url, params=None, headers=None, timeout=None):
        assert headers == {"X-Api-Key": "key"}
        path = url.split("/api/v1/", 1)[1]
        self.asked.append(path)
        return _Resp(self.code, self.routes.get(path, []))


class _Cfg:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


def _lidarr(tmp_path, code=200):
    music = tmp_path / "music"
    music.mkdir()
    routes = {
        "rootfolder": [{"path": str(music), "name": "Music", "freeSpace": 10},
                       {"path": "/data/hidden", "name": "Other"}],
        "artist": [
            {"artistName": "Massive Attack", "foreignArtistId": "mb-ma", "monitored": True, "rootFolderPath": str(music)},
            {"artistName": "Portishead", "foreignArtistId": "mb-ph", "monitored": False, "rootFolderPath": str(music)},
            {"artistName": "No Id", "foreignArtistId": "", "monitored": True, "rootFolderPath": "/data/hidden"},
        ],
        "wanted/missing": {"totalRecords": 42},
    }
    return li.LidarrReader("http://lidarr:8686/", "key", session=_Session(routes, code)), music


def test_it_needs_an_address_and_a_key():
    with pytest.raises(li.LidarrImportError):
        li.LidarrReader("", "key")
    with pytest.raises(li.LidarrImportError):
        li.LidarrReader("lidarr:8686", "key")


def test_a_refused_key_says_so(tmp_path):
    reader, _ = _lidarr(tmp_path, code=401)
    with pytest.raises(li.LidarrImportError, match="refused the API key"):
        reader.get("artist")


def test_preview_says_what_lidarr_has_and_what_soulsync_sees(tmp_path):
    reader, music = _lidarr(tmp_path)
    got = li.preview(reader, _Cfg())
    roots = {r["name"]: r for r in got["roots"]}
    assert roots["Music"]["visible"] is True and roots["Music"]["artists"] == 2
    assert roots["Other"]["visible"] is False
    assert got["artists"]["total"] == 3 and got["artists"]["monitored"] == 2 and got["artists"]["with_mbid"] == 2
    assert got["missing_albums"] == 42
    # only reads
    assert set(reader.session.asked) <= {"rootfolder", "artist", "wanted/missing"}


def test_a_folder_already_in_soulsync_is_marked(tmp_path):
    reader, music = _lidarr(tmp_path)
    got = li.preview(reader, _Cfg(**{"library.music_paths": [str(music)]}))
    assert next(r for r in got["roots"] if r["name"] == "Music")["already_added"] is True


def test_folders_are_added_read_only_by_default_and_never_twice(tmp_path):
    reader, music = _lidarr(tmp_path)
    lib = tmp_path / "library"
    cfg = _Cfg(**{"soulseek.transfer_path": str(lib), "library.music_paths": []})
    plan = li.plan_folders([{"path": str(music)}, {"path": "/not/here"}], cfg)
    assert plan["music_paths"] == [str(music)] and plan["read_only_paths"] == [str(music)]
    assert plan["refused"][0]["path"] == "/not/here"
    cfg.values["library.music_paths"] = plan["music_paths"]
    cfg.values["library.read_only_paths"] = plan["read_only_paths"]
    again = li.plan_folders([{"path": str(music)}], cfg)
    assert again["added"] == [] and again["music_paths"] == [str(music)]


def test_a_writable_choice_and_a_folder_holding_the_library(tmp_path):
    reader, music = _lidarr(tmp_path)
    cfg = _Cfg(**{"soulseek.transfer_path": str(music / "Transfer")})
    # read-only would hold the library: refused, with why
    plan = li.plan_folders([{"path": str(music), "read_only": True}], cfg)
    assert plan["added"] == [] and "holds" in plan["refused"][0]["why"]
    # writable is the user's call
    plan = li.plan_folders([{"path": str(music), "read_only": False}], cfg)
    assert plan["added"] == [{"path": str(music), "read_only": False, "new": True}]
    assert plan["read_only_paths"] == []


def test_read_only_folders_never_nest(tmp_path):
    from core.library.read_only import problems
    (tmp_path / "music" / "Jazz").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    top, inner = str(tmp_path / "music"), str(tmp_path / "music" / "Jazz")
    cfg = _Cfg(**{"library.music_paths": [], "library.read_only_paths": [inner]})
    # a folder holding a read-only one takes its place
    plan = li.plan_folders([{"path": top}], cfg)
    assert plan["read_only_paths"] == [top]
    assert problems(plan["read_only_paths"], []) == []
    # a folder inside one is already read-only: added as a music folder only
    cfg = _Cfg(**{"library.music_paths": [], "library.read_only_paths": [top]})
    plan = li.plan_folders([{"path": inner}], cfg)
    assert plan["read_only_paths"] == [top] and plan["music_paths"] == [inner]
    assert plan["added"] == [{"path": inner, "read_only": True, "new": True}]
    # and nothing changes when it's already both
    cfg = _Cfg(**{"library.music_paths": [inner], "library.read_only_paths": [top]})
    assert li.plan_folders([{"path": inner}], cfg)["added"] == []


class _Db:
    def __init__(self, have=()):
        self.have, self.added = set(have), []

    def is_artist_in_watchlist(self, artist_id, profile_id=1, artist_name=None):
        return artist_id in self.have

    def add_artist_to_watchlist(self, artist_id, artist_name, profile_id=1, source=None):
        assert source == "musicbrainz"
        self.added.append((artist_id, artist_name, profile_id))
        return True


def test_monitored_artists_join_the_watchlist_by_musicbrainz_id(tmp_path):
    reader, _ = _lidarr(tmp_path)
    db = _Db(have={"mb-ma"})
    got = li.import_artists(reader, db, profile_id=3)
    assert got == {"added": 0, "already": 1, "skipped": 1}
    db = _Db()
    got = li.import_artists(reader, db, profile_id=3, monitored_only=False)
    assert got == {"added": 2, "already": 0, "skipped": 1}
    assert db.added == [("mb-ma", "Massive Attack", 3), ("mb-ph", "Portishead", 3)]
