"""many playlist files at once and the watched folder (#3156)."""

from __future__ import annotations

import io
import json
import os
import time
import zipfile
from pathlib import Path

import pytest

import web_server
from core.playlists import file_folder, file_lists
from core.playlists.track_origin import clean_origin, origin_ids

CASES = json.loads((Path(__file__).parents[1] / "fixtures" / "playlist_files.json").read_text(encoding="utf-8"))
CSV = "Title,Artist\nRiver Lights,Ada Moss\n"


def _zip(files) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return out.getvalue()


# ── reading ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_reads_what_the_page_reads(case):
    # the same file is held against the page's reader in -sync.import.test.ts
    (found,) = file_lists.read(case["file"], case["text"].encode("utf-8"))
    assert found["tracks"] == case["tracks"]
    if "title" in case:
        assert found["name"] == case["title"]


def test_one_table_with_every_playlist_in_it():
    text = ("Track name,Artist name,Playlist name\n"
            "A,Ada Moss,Drive\nB,Ada Moss,Gym\nC,Ada Moss,Drive\n")
    found = file_lists.read("My Library.csv", text.encode())
    assert [(p["name"], [t["track_name"] for t in p["tracks"]]) for p in found] == [
        ("Drive", ["A", "C"]), ("Gym", ["B"])]
    assert found[0]["key"] != found[1]["key"]
    # one of them deleted at the source: the other is still the same playlist
    (alone,) = file_lists.read("My Library.csv", text.replace("B,Ada Moss,Gym\n", "").encode())
    assert alone["key"] == found[0]["key"]


def test_the_same_file_again_is_the_same_playlist():
    a, b = (file_lists.read("Gym.csv", (CSV + more).encode())[0] for more in ("", "Two Lane Road,Ada Moss\n"))
    assert a["key"] == b["key"]
    assert a["key"] != file_lists.read("Gym.m3u", b"Ada Moss - River Lights.mp3\n")[0]["key"]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_alphabets(encoding):
    (found,) = file_lists.read("x.csv", "Title,Artist\nJóga,Björk\n".encode(encoding))
    assert (found["tracks"][0]["track_name"], found["tracks"][0]["artist_name"]) == ("Jóga", "Björk")


@pytest.mark.parametrize("name,data,says", [
    ("x.csv", b"Video ID,Added\nabc,2020\n", "no column for the song's title and the artist. It says: Video ID, Added"),
    ("x.csv", b"Title,Album\nA,B\n", "no column for the artist"),
    ("x.csv", b"Title,Artist\n", "no songs"),
    ("x.csv", b"", "empty"),
    ("x.csv", b"PK\x03\x04\x00\x00\x00", "isn't a text file"),
    ("x.txt", b"one\ntwo\n", 'no line reads "Artist - Title"'),
    ("x.m3u", b"#EXTM3U\n", "no songs"),
    ("x.pdf", b"x", "SoulSync reads CSV"),
])
def test_says_why_not(name, data, says):
    with pytest.raises(file_lists.Unreadable) as e:
        file_lists.read(name, data)
    assert says in str(e.value)


def test_a_zip_gives_what_it_can():
    data = _zip({"music/Gym.csv": CSV, "Drive.m3u": "Ada Moss - River Lights.mp3\n", "bad.csv": "x,y\n1,2\n",
                 "cover.jpg": "x", "__MACOSX/music/._Gym.csv": "x", ".hidden.csv": CSV})
    found = file_lists.read_any("all.zip", io.BytesIO(data))
    assert [p["name"] for p in found["playlists"]] == ["Gym", "Drive"]
    assert [u["file"] for u in found["unreadable"]] == ["bad.csv"]


def test_a_zip_that_is_none_or_holds_nothing(monkeypatch):
    assert "can't be opened" in file_lists.read_any("a.zip", io.BytesIO(b"nope"))["unreadable"][0]["error"]
    empty = file_lists.read_any("a.zip", io.BytesIO(_zip({"a.jpg": "x"})))
    assert "no CSV, TSV, TXT or M3U file" in empty["unreadable"][0]["error"]
    assert file_lists.read_any("a.zip", io.BytesIO(_zip({"newpipe.db": "x"})))["newpipe"]
    # a small zip can unpack into a disk full
    monkeypatch.setattr(file_lists, "MAX_FILE_BYTES", 1000)
    monkeypatch.setattr(file_lists, "MAX_ZIP_BYTES", 2500)
    bomb = file_lists.read_any("a.zip", io.BytesIO(_zip({f"{i}.csv": "x" * 5000 for i in range(9)})))
    assert bomb["playlists"] == [] and "unpacked it is bigger" in bomb["unreadable"][-1]["error"]


def test_a_songs_own_id_goes_to_the_exact_lookup():
    song = {"track_name": "A", "artist_name": "B"}
    spotify = dict(song, source_track_id="spotify:track:0flxRcIYyhr9teLBjouwQ8")
    assert origin_ids(None, "file", spotify) == {"spotify": "0flxRcIYyhr9teLBjouwQ8"}
    assert origin_ids(None, "file", dict(song, source_track_id="isrc:USS1Z9900001")) == {"isrc": "USS1Z9900001"}
    # a made up id is none (#901)
    assert origin_ids(None, "file", dict(song, source_track_id="file:3d0e2993")) == {}
    # kept as my own playlist it comes along
    assert clean_origin("file", spotify["source_track_id"]) == {"source": "spotify", "id": "0flxRcIYyhr9teLBjouwQ8"}
    assert clean_origin("file", "file:3d0e2993") is None


def test_an_isrc_is_looked_up_and_has_to_be_by_that_artist(monkeypatch):
    from core.discovery import isrc_match
    from core.discovery.direct_match import direct_source_match

    class Hit:
        name, artists = "River Lights", ["Ada Moss"]
    monkeypatch.setattr(isrc_match, "_deezer_isrc", lambda client, code: Hit() if code == "USS1Z9900001" else None)
    look = lambda artist: direct_source_match("isrc", "deezer", False, "USS1Z9900001",  # noqa: E731
                                              fallback_client=object(), artist=artist)
    assert look("Ada Moss").name == "River Lights"
    assert look("Somebody Else") is None


# ── the folder ──────────────────────────────────────────────────────────────

class Config(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)

    def set(self, key, value):
        self[key] = value


@pytest.fixture
def drop(tmp_path, monkeypatch):
    folder = tmp_path / "drop"
    config = Config({file_folder.KEY: {"on": True, "path": str(folder), "profile_id": 3},
                     "soulseek.transfer_path": str(tmp_path / "music")})
    saved = []
    service = file_folder.FileFolder(config, lambda playlist, profile_id: saved.append((playlist["name"], profile_id)))
    service.saved, service.folder, service.waits = saved, folder, 0
    service.waiting = lambda: service.waits
    assert file_folder.not_writable(str(folder)) is None

    def put(name, data, age=60):
        path = folder / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        os.utime(path, (time.time() - age,) * 2)
    service.put = put
    return service


def _all(service, looks=20):
    for _ in range(looks):
        service.look()


def test_files_go_in_one_by_one_and_move_away(drop):
    drop.put("b.csv", CSV, age=90)
    drop.put("a.csv", CSV, age=60)
    drop.put("bad.csv", "x,y\n1,2\n", age=50)
    drop.put("notes.pdf", "x")
    assert drop.look() is True      # just arrived: seen, not taken
    assert drop.saved == []
    drop.look()
    assert drop.saved == [("b", 3)]  # the oldest first, one a time
    _all(drop)
    assert drop.saved == [("b", 3), ("a", 3)]
    assert sorted(p.name for p in (drop.folder / "processed").iterdir()) == ["a.csv", "b.csv"]
    assert sorted(p.name for p in (drop.folder / "failed").iterdir()) == ["bad.csv", "bad.csv.error.txt"]
    assert "no column for" in (drop.folder / "failed" / "bad.csv.error.txt").read_text(encoding="utf-8")
    # what isn't ours stays where it is
    assert [p.name for p in drop.folder.iterdir() if p.is_file()] == ["notes.pdf"]
    status = drop.status()
    assert (status["waiting"], status["done"], [f["file"] for f in status["failed"]]) == (0, 2, ["bad.csv"])


def test_a_file_still_being_copied_waits(drop):
    drop.put("a.csv", CSV, age=0)
    _all(drop, 3)
    assert drop.saved == []
    drop.put("a.csv", CSV + "B,C\n", age=60)
    drop.look()
    assert drop.saved == []         # another size than at the last look
    drop.look()
    assert drop.saved == [("a", 3)]


def test_the_next_file_waits_while_songs_are_looked_up(drop):
    drop.put("a.csv", CSV)
    drop.waits = file_folder.MAX_WAITING
    _all(drop, 3)
    assert drop.saved == []
    drop.waits = 0
    drop.look()
    assert drop.saved == [("a", 3)]


def test_the_same_name_twice_keeps_both_files(drop):
    for _ in range(2):
        drop.put("a.csv", CSV)
        _all(drop, 3)
    assert len(drop.saved) == 2
    assert len(list((drop.folder / "processed").iterdir())) == 2


def test_a_zip_that_mostly_worked_is_done_with_a_note(drop):
    drop.put("all.zip", _zip({"Gym.csv": CSV, "bad.csv": "x,y\n1,2\n"}))
    _all(drop, 3)
    assert drop.saved == [("Gym", 3)]
    assert (drop.folder / "processed" / "all.zip").exists()
    assert (drop.folder / "failed" / "all.zip.error.txt").read_text(encoding="utf-8").startswith("bad.csv: ")


def test_a_file_that_cannot_be_moved_is_not_imported_again(drop, monkeypatch):
    def stuck(*_a):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(file_folder.shutil, "move", stuck)
    drop.put("a.csv", CSV)
    _all(drop, 5)
    assert drop.saved == [("a", 3)]
    assert "a.csv was read, but it can't be moved away" in drop.status()["problem"]
    (drop.folder / "a.csv").unlink()
    drop.look()
    assert drop.status()["problem"] is None


def test_a_file_nobody_can_open_doesnt_hold_up_the_others(drop, monkeypatch):
    real = file_lists.read_any

    def read(name, source):
        if name == "a.csv":
            raise PermissionError(13, "in use")
        return real(name, source)
    monkeypatch.setattr(file_folder.file_lists, "read_any", read)
    drop.put("a.csv", CSV, age=90)
    drop.put("b.csv", CSV, age=60)
    _all(drop, 3)
    assert drop.saved == [("b", 3)] and (drop.folder / "a.csv").exists()


def test_a_share_that_is_away_is_not_made_anew(drop, tmp_path):
    drop.config[file_folder.KEY]["path"] = str(tmp_path / "gone")
    drop.look()
    assert drop.problem == "The folder isn't there right now."
    assert not (tmp_path / "gone").exists()


def test_never_a_folder_soulsync_keeps_music_in(tmp_path):
    config = Config({"soulseek.transfer_path": str(tmp_path / "music"),
                     "soulseek.download_path": str(tmp_path / "dl")})
    for bad, says in ((tmp_path / "music", "music library"), (tmp_path / "music" / "Playlists", "music library"),
                      (tmp_path / "dl" / "x", "download folder")):
        assert says in file_folder.refused(str(bad), config)
    assert "whole path" in file_folder.refused(file_folder.resolve("playlists"), config)
    assert file_folder.refused(str(tmp_path / "musical"), config) is None


def test_the_thread_only_runs_while_its_on(drop):
    drop.start()
    try:
        assert drop.running
        drop.put("a.csv", CSV)
        drop.nudge()
        until = time.time() + 10
        while not drop.saved and time.time() < until:
            time.sleep(0.05)
        assert drop.saved == [("a", 3)]
    finally:
        drop.stop()
    drop._thread.join(5)
    assert not drop.running
    drop.config[file_folder.KEY]["on"] = False
    drop.start()
    assert not drop.running


# ── the routes ──────────────────────────────────────────────────────────────

def test_the_page_gets_the_playlists_and_saves_nothing():
    admin = web_server.app.test_client()
    answer = admin.post("/api/import/playlist-files", data={"file": [
        (io.BytesIO(CSV.encode()), "Gym.csv"), (io.BytesIO(b"x,y\n1,2\n"), "bad.csv"),
        (io.BytesIO(_zip({"Drive.csv": CSV})), "all.zip")]}).get_json()
    assert [(p["name"], p["track_count"]) for p in answer["playlists"]] == [("Gym", 1), ("Drive", 1)]
    assert [u["file"] for u in answer["unreadable"]] == ["bad.csv"]
    newpipe = admin.post("/api/import/playlist-files", data={"file": (io.BytesIO(_zip({"newpipe.db": "x"})), "n.zip")})
    assert newpipe.get_json()["newpipe"] is True
    assert admin.post("/api/import/playlist-files", data={}).status_code == 400


def test_the_folder_is_turned_on_and_off(tmp_path, monkeypatch):
    import api.playlist_files as routes
    config = Config({"soulseek.transfer_path": str(tmp_path / "music")})
    service = file_folder.FileFolder(config, lambda *_a: None)
    monkeypatch.setattr(routes, "config_manager", config)
    monkeypatch.setattr(file_folder, "_service", service)
    monkeypatch.setattr(routes, "defer_or_start", lambda worker, db: worker.start())
    admin = web_server.app.test_client()
    where = "/api/import/playlist-folder"
    assert admin.get(where).get_json()["on"] is False
    bad = admin.post(where, json={"on": True, "path": str(tmp_path / "music")})
    assert bad.status_code == 400 and "music library" in bad.get_json()["error"] and not service.running
    try:
        good = admin.post(where, json={"on": True, "path": str(tmp_path / "drop")}).get_json()
        assert good["on"] and good["running"] and (tmp_path / "drop" / "processed").is_dir()
    finally:
        off = admin.post(where, json={"on": False, "path": str(tmp_path / "drop")}).get_json()
    assert not off["on"] and not off["running"]
    assert admin.post(where, json={"on": "yes"}).status_code == 400


def test_the_folder_is_the_admins(monkeypatch):
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda *a, **k: False)
    member = web_server.app.test_client()
    for method, where in (("get", ""), ("post", ""), ("post", "/look")):
        assert getattr(member, method)("/api/import/playlist-folder" + where).status_code == 403
