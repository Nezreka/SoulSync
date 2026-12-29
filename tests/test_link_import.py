"""copying the music behind another soulsync's link (core/player/link_import.py):
what isn't here lands in the import folder, an album at a time, and nothing the
other server says is taken at its word"""

from __future__ import annotations

import io
import json
import os
import time
import wave

import pytest

web_server = pytest.importorskip("web_server")

from core.friends import copies_out as OUT  # noqa: E402
from core.library2 import same_songs  # noqa: E402
from core.player import follow_origin as O  # noqa: E402
from core.player import link_import as L  # noqa: E402
from tests.test_playlist_follows import ORIGIN, _as, _db, _Web, member, net, shelf  # noqa: E402,F401


def _wav(seconds=1):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 8000, 0, "NONE", ""))
        w.writeframes(b"\0\1" * 8000 * seconds)
    return out.getvalue()


WAV = _wav()


@pytest.fixture
def there(shelf, net, tmp_path, monkeypatch):  # noqa: F811
    """the album on the other server, with real sound in its files. nothing
    copies until a test says work"""
    with _db()._get_connection() as conn:
        for key in ("one", "two", "rude"):
            song = tmp_path / f"{key}.wav"
            song.write_bytes(WAV)
            conn.execute("UPDATE lib2_track_files SET path = ?, format = 'wav' WHERE track_id = ?", (str(song), shelf[key]))
        conn.commit()
    OUT._live.clear()
    monkeypatch.setattr(OUT, "limits", lambda: {"total_kbps": 0, "at_once": 3})
    monkeypatch.setattr(L, "wake", lambda db: None)
    monkeypatch.setattr(same_songs, "owned_among", lambda conn, songs: set())
    said = []
    monkeypatch.setattr(L, "_say", lambda *a: said.append(a))
    shelf["said"], shelf["root"] = said, tmp_path / "Import"
    yield shelf
    with _db()._get_connection() as conn:
        conn.execute("DELETE FROM link_imports")
        conn.commit()


def _share(kind, ident, files=True, **more):
    r = _as(1).post("/api/share-links", json={"kind": kind, "id": ident, "files": files, **more})
    assert r.status_code == 201, r.data
    return r.get_json()


def _copy(shared, who=1):
    return _as(who).post("/api/link-imports", json={"url": ORIGIN + shared["path"]})


def _work(shelf, copy, **more):  # noqa: F811
    L.work(_db(), L.get(_db(), copy["id"]), root=str(shelf["root"]), sleep=more.pop("sleep", lambda s: None))
    return L.view(L.get(_db(), copy["id"]))


def _found(shelf):  # noqa: F811
    return sorted(os.path.relpath(os.path.join(d, f), shelf["root"]).replace("\\", "/")
                  for d, _, files in os.walk(shelf["root"]) for f in files)


def test_an_album_is_copied_into_the_import_folder(there):
    shared = _share("album", there["album"])
    look = _as(1).post("/api/link-imports/preview", json={"url": ORIGIN + shared["path"]}).get_json()["preview"]
    assert (look["kind"], look["title"], look["files"], look["count"]) == ("album", "Share Album", True, 3)
    r = _copy(shared)
    assert r.status_code == 201
    got = _work(there, r.get_json()["copy"])
    assert (got["state"], got["copied"], got["failed"], got["total"]) == ("done", 3, 0, 3)
    assert _found(there) == [f"Share Band - Share Album/0{n} {t}.wav" for n, t in ((1, "First"), (2, "Second"), (3, "Third"))]
    assert (there["root"] / "Share Band - Share Album" / "01 First.wav").read_bytes() == WAV
    assert there["said"] == [("Share Album", 3, 0)]
    # it was a one-time link, and it's used up now
    again = _copy(shared)
    assert again.status_code == 404 and "opened it already" in again.get_json()["message"]


def test_what_is_here_is_left_out(there, monkeypatch):
    monkeypatch.setattr(same_songs, "owned_among", lambda conn, songs: {n for n, s in enumerate(songs) if s["title"] != "Second"})
    got = _work(there, _copy(_share("album", there["album"])).get_json()["copy"])
    assert (got["copied"], got["owned"]) == (1, 2)
    assert _found(there) == ["Share Band - Share Album/02 Second.wav"]


def test_what_counts_as_here(shelf):  # noqa: F811
    def song(title, album="Share Album", ms=200000):
        return {"title": title, "album": album, "artist": "Share Band", "album_artist": "share band", "duration_ms": ms}

    def here(*songs):
        with _db()._get_connection() as conn:
            return set(same_songs.owned_among(conn, songs))
    assert here(song("First (Remastered 2011)"), song("Fourth"), song("Nowhere")) == {0}
    # both in the link: only the one that's really here
    assert here(song("First"), song("First (Live)")) == {0}
    # on another album it's the same one when it's as long
    assert here(song("First", "Best Of", 201500), song("First", "Best Of", 240000)) == {0}
    # and nobody's name says nothing
    assert here({**song("First", "Hits"), "artist": "Various Artists", "album_artist": "Various Artists"}) == set()


def test_a_link_without_downloads_is_not_used_up_by_asking(there):
    shared = _share("album", there["album"], files=False)
    r = _copy(shared)
    assert r.status_code == 409 and "can't be copied" in r.get_json()["message"]
    assert _as(1).get("/api/share-links").get_json()["links"][0]["state"] == "waiting"


def test_it_takes_the_right_to_bring_in_music(there, member):  # noqa: F811
    from core import permission_store
    db = _db()
    with db._get_connection() as conn:
        tid = conn.execute("SELECT id FROM permission_templates ORDER BY id LIMIT 1").fetchone()[0]
    permission_store.change_profile(db, db.get_profile(member), {"template_id": tid, "set": {"music.import": False}})
    shared = _share("album", there["album"])
    assert _copy(shared, who=member).status_code == 403
    assert _as(member).post("/api/link-imports/preview", json={"url": ORIGIN + shared["path"]}).status_code == 403
    copy = _copy(shared).get_json()["copy"]
    permission_store.change_profile(db, db.get_profile(member), {"template_id": tid, "set": {"music.import": True}})
    assert _as(member).get("/api/link-imports").get_json()["copies"] == []
    assert _as(member).post(f"/api/link-imports/{copy['id']}/stop").status_code == 404


def test_a_song_goes_on_where_it_broke_off(there, net):  # noqa: F811
    copy = _copy(_share("track", there["one"])).get_json()["copy"]
    path = "/" + _address(copy).lstrip("/")
    asked = []
    real = O._open

    def half(method, url, *, headers=None, body=None, home=False):
        if path in url and not asked:
            asked.append(None)
            return _Web(200, {}, WAV[:5000])
        if path in url:
            asked.append(headers.get("Range"))
        return real(method, url, headers=headers, body=body, home=home)
    O._open = half
    try:
        assert _work(there, copy)["copied"] == 1
    finally:
        O._open = real
    assert asked == [None, "bytes=5000-"]
    assert (there["root"] / "Share Band - Share Album" / "01 First.wav").read_bytes() == WAV


def _address(copy):
    return L._paths(L.get(_db(), copy["id"]))[0]


@pytest.mark.parametrize("body", [WAV + b"more", b"<html>" + b" " * (len(WAV) - 6), b""], ids=["more", "a page", "nothing"])
def test_what_is_not_the_song_it_said_is_thrown_away(there, net, body):  # noqa: F811
    copy = _copy(_share("track", there["one"])).get_json()["copy"]
    net.answer[_address(copy)] = lambda: _Web(200, {}, body)
    got = _work(there, copy)
    assert (got["state"], got["failed"], got["copied"]) == ("done", 1, 0)
    assert _found(there) == []


def test_it_waits_while_the_other_server_is_busy_and_stops_when_it_is_told(there, net):  # noqa: F811
    copy = _copy(_share("album", there["album"])).get_json()["copy"]
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 4:
            assert _as(1).post(f"/api/link-imports/{copy['id']}/stop").status_code == 200
    net.answer[_address(copy)] = lambda: _Web(503, {}, b"{}")
    got = _work(there, copy, sleep=sleep)
    assert slept == [L.BUSY_WAIT] * 4 and got["state"] == "stopped"
    assert _found(there) == [] and there["said"] == []


def test_the_link_ending_keeps_what_came(there):
    shared = _share("playlist", there["mine"], mode="stream")
    copy = _copy(shared).get_json()["copy"]
    real, n = L._pull, []

    def pull(*a):
        n.append(1)
        if len(n) == 2:
            _as(1).delete(f"/api/share-links/{shared['link']['id']}")
        return real(*a)
    L._pull = pull
    try:
        got = _work(there, copy)
    finally:
        L._pull = real
    assert got["state"] == "stopped" and got["copied"] == 1 and "ended" in got["note"]
    assert len(_found(there)) == 1


def test_a_restart_goes_on_and_a_visit_that_is_over_does_not(there, monkeypatch):
    copy = _copy(_share("album", there["album"])).get_json()["copy"]
    # cut off in the middle of the first album
    folder = there["root"] / "Share Band - Share Album"
    folder.mkdir(parents=True)
    (folder / "01 First.wav.part").write_bytes(WAV[:100])
    got = _work(there, copy)
    assert got["copied"] == 3 and len(_found(there)) == 3 and folder.is_dir()
    # and an album of that name with something in it is left alone
    second = _copy(_share("album", there["album"])).get_json()["copy"]
    _work(there, second)
    assert (there["root"] / "Share Band - Share Album (2)").is_dir()
    third = _copy(_share("album", there["album"])).get_json()["copy"]
    now = time.time()
    monkeypatch.setattr(L.time, "time", lambda: now + 25 * 3600)
    assert "24 hours" in _work(there, third)["note"]


def test_no_room_no_copy(there, monkeypatch):
    copy = _copy(_share("album", there["album"])).get_json()["copy"]
    monkeypatch.setattr(L.shutil, "disk_usage", lambda p: type("U", (), {"free": 1000}))
    assert "enough room" in _work(there, copy)["note"]


def test_only_files_that_make_sense_are_asked_for():
    good = {"id": 5, "title": "A", "artist": "B", "album": "C", "name": "B - A.flac", "size": 10,
            "url": "/api/shared/get/1.2.5.abc", "number": 3, "disc": 2}
    assert O._file(good)["ext"] == ".flac" and O._file(good)["number"] == 3
    for bad in ({"url": "http://evil.test/x"}, {"url": "/api/shared/get/../../x"}, {"size": 0}, {"size": "9"},
                {"size": O.MAX_FILE + 1}, {"title": ""}, {"url": None}):
        assert O._file({**good, **bad}) is None, bad
    odd = O._file({**good, "number": -4, "disc": 1e9, "name": "../../../a.exe"})
    assert odd["number"] is None and odd["disc"] == 1 and odd["ext"] == ".exe"
    assert "/" not in L._name({**odd, "title": "../../etc/passwd"}) and "\\" not in L._name({**odd, "title": "..\\x"})


def test_the_addresses_are_not_readable_in_the_database(there):
    copy = _copy(_share("track", there["one"])).get_json()["copy"]
    with _db()._get_connection() as conn:
        row = conn.execute("SELECT songs_json, paths_sealed FROM link_imports WHERE id = ?", (copy["id"],)).fetchone()
    assert "/api/shared/get" not in row[0] and "/api/shared/get" not in row[1]
    assert json.loads(row[0])[0]["title"] == "First"
    _work(there, copy)
    assert L.get(_db(), copy["id"])["paths_sealed"] is None
