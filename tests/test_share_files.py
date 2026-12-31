"""downloading the music behind a link (core/player/share_files.py): off until
the maker says so, only for who may let people, and only what the link holds"""

from __future__ import annotations

import io
import time
import zipfile

import pytest

web_server = pytest.importorskip("web_server")

from core.friends import copies_out as OUT  # noqa: E402
from core.player import share_files as SF  # noqa: E402
from core.player import share_links as SL  # noqa: E402
from tests.test_playlist_share_links import (  # noqa: E402,F401
    BYTES, _allow, _anyone, _as, _db, _share_playlist, member, shelf)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    OUT._live.clear()
    monkeypatch.setattr(OUT, "_away_kbps", lambda: 0)
    monkeypatch.setattr(OUT, "limits", lambda: {"total_kbps": 0, "at_once": 3})
    yield
    OUT._live.clear()


def _share(kind, ident, pid=1, **more):
    r = _as(pid).post("/api/share-links", json={"kind": kind, "id": ident, **more})
    assert r.status_code == 201, r.data
    return r.get_json()


def _open(shared):
    r = _anyone(shared["path"].replace("/share/", "/api/shared/") + "/open", "POST")
    assert r.status_code == 200, r.data
    return r.get_json()["key"]


def _files(key):
    return _anyone("/api/shared/files", key=key)


def test_a_link_gives_no_files_until_it_is_switched_on(shelf):
    shared = _share("album", shelf["album"])
    assert shared["link"]["files"] is False
    door = shared["path"].replace("/share/", "/api/shared/")
    assert _anyone(door).get_json()["files"] is False
    key = _open(shared)
    assert _files(key).status_code == 403
    r = _as(1).post(f"/api/share-links/{shared['link']['id']}/files", json={"on": True})
    assert r.get_json()["link"]["files"] is True
    got = _files(key).get_json()
    assert [s["title"] for s in got["songs"]] == ["First", "Second", "Third"] and got["busy"] is False
    assert got["all"]["name"] == "Share Band - Share Album.zip"
    # and off again: the addresses that were given out stop too
    assert _as(1).post(f"/api/share-links/{shared['link']['id']}/files", json={"on": False}).status_code == 200
    assert _anyone(got["songs"][0]["url"]).status_code == 403


def test_a_song_comes_as_the_file_it_is_and_goes_on_where_it_stopped(shelf):
    got = _files(_open(_share("track", shelf["one"], files=True))).get_json()
    assert got["all"] is None and [s["name"] for s in got["songs"]] == ["Share Band - First.mp3"]
    url = got["songs"][0]["url"]
    r = _anyone(url)
    assert r.status_code == 200 and r.data == BYTES and r.content_length == len(BYTES)
    assert "attachment" in r.headers["Content-Disposition"] and "Share%20Band%20-%20First.mp3" in r.headers["Content-Disposition"]
    part = _anyone(url, headers={"Range": "bytes=4-"})
    assert part.status_code == 206 and part.data == BYTES[4:]
    assert _anyone(url, headers={"Range": f"bytes={len(BYTES)}-"}).status_code == 416


def test_an_album_comes_as_one_zip_in_its_order(shelf):
    whole = _files(_open(_share("album", shelf["album"], files=True))).get_json()["all"]
    r = _anyone(whole["url"])
    assert r.status_code == 200 and r.mimetype == "application/zip" and len(r.data) == whole["size"] == r.content_length
    with zipfile.ZipFile(io.BytesIO(r.data)) as z:
        assert z.testzip() is None
        assert [n for n in z.namelist() if "cover" not in n] == [f"Share Band - Share Album/0{n} {t}.mp3" for n, t in ((1, "First"), (2, "Second"), (3, "Third"))]
    assert not OUT._live


def test_a_playlist_that_plays_from_here_can_and_a_list_cannot(shelf):
    r = _as(1).post("/api/share-links", json={"kind": "playlist", "id": shelf["mine"], "files": True})
    assert r.status_code == 400 and r.get_json()["error"] == "no_files"
    shared = _share_playlist(shelf["mine"], mode="stream", files=True)
    got = _files(_open(shared)).get_json()
    assert got["songs"] and got["all"]["name"].endswith(".zip")
    # a new address keeps the switch
    turned = _as(1).post(f"/api/share-links/{shared['link']['id']}/rotate").get_json()
    assert turned["link"]["files"] is True
    assert _anyone(got["all"]["url"]).status_code == 410


def test_a_published_playlist_gives_none(shelf, monkeypatch):
    shared = _share_playlist(shelf["mine"], mode="stream", files=True)
    key = _open(shared)
    assert _files(key).status_code == 200
    from core.player import playlist_catalog as CAT
    monkeypatch.setattr(CAT, "state_of", lambda *a: {"published": True, "last_error": None})
    assert _files(key).status_code == 403
    r = _as(1).post(f"/api/share-links/{shared['link']['id']}/files", json={"on": True})
    assert r.status_code == 409 and "catalog" in r.get_json()["message"]


def test_it_takes_the_right_and_stops_without_it(shelf, member):
    kim = member
    _allow(kim, True)
    r = _as(kim).post("/api/share-links", json={"kind": "track", "id": shelf["one"], "files": True})
    assert r.status_code == 403
    _allow(kim, True, **{"share.files": True})
    shared = _share("track", shelf["one"], pid=kim, files=True)
    url = _files(_open(shared)).get_json()["songs"][0]["url"]
    assert _anyone(url).status_code == 200
    _allow(kim, True, **{"share.files": False})
    assert _anyone(url).status_code == 403


def test_what_the_maker_may_not_hear_is_not_in_it(shelf, member):
    kim = member
    _allow(kim, True, **{"share.files": True})
    shared = _share("album", shelf["album"], pid=kim, files=True)
    key = _open(shared)
    assert len(_files(key).get_json()["songs"]) == 3
    _allow(kim, True, **{"share.files": True, "music.hide_explicit": True})
    assert [s["title"] for s in _files(key).get_json()["songs"]] == ["First", "Second"]


def test_an_address_is_good_for_what_it_says_and_no_longer(shelf, monkeypatch):
    shared = _share("album", shelf["album"], files=True)
    url = _files(_open(shared)).get_json()["songs"][0]["url"]
    ident = str(shelf["one"])
    assert _anyone(url.replace(f".{ident}.", f".{shelf['out']}.")).status_code == 404
    assert _anyone(url[:-1] + ("0" if url[-1] != "0" else "1")).status_code == 404
    for bad in ("x", "1.2.all.", "1.2.all.é", "a.b.c.d"):
        assert _anyone(f"/api/shared/get/{bad}").status_code == 404, bad
    # signed right, but for a song that isn't in the link
    from api.share_links import _secret
    row = SL.by_id(_db(), shared["link"]["id"])
    with web_server.app.app_context():
        secret = _secret()
    out = SF.address(secret, {"id": row["id"], "visit_until": row["visit_until"]}, shelf["out"])
    assert _anyone(out).status_code == 404
    now = time.time()
    monkeypatch.setattr(SF.time, "time", lambda: now + 25 * 3600)
    assert _anyone(url).status_code == 410


def test_only_so_many_at_once(shelf):
    shared = _share("album", shelf["album"], files=True)
    key = _open(shared)
    link = shared["link"]["id"]
    held = [SF.Sending(link, iter([b"x"])) for _ in range(SF.PER_LINK)]
    got = _files(key).get_json()
    assert got["busy"] is True
    assert _anyone(got["all"]["url"]).status_code == 503
    held[0].close()
    assert _files(key).get_json()["busy"] is False
    held[1].close()
    assert not OUT._live


def test_it_goes_as_fast_as_the_copies_for_friends_leave_room(monkeypatch):
    monkeypatch.setattr(OUT, "limits", lambda: {"total_kbps": 8000, "at_once": 3})
    slept, now = [], [100.0]

    def sleep(s):
        slept.append(s)
        now[0] += s
    out = SF.Sending(1, iter([b"x" * 250_000] * 5), sleep=sleep, clock=lambda: now[0])
    assert sum(map(len, out)) == 1_250_000
    out.close()
    # 8000 kbps is a megabyte a second
    assert sum(slept) == pytest.approx(1.25, abs=0.01)
