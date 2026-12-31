"""a playlist's picture on its way to another server, and a copy of its songs.

both servers are this app, like in test_playlist_follows: the asks of the one
go into the other through a test client."""

from __future__ import annotations

import io
import json
import os
import time

import pytest

web_server = pytest.importorskip("web_server")

from PIL import Image  # noqa: E402

from core.player import follow_origin as O  # noqa: E402
from core.player import playlist_catalog as CAT  # noqa: E402
from core.player import playlist_follows as F  # noqa: E402
from core.player import share_cover as SC  # noqa: E402
from core.player import share_links as SL  # noqa: E402
from core.player import shared_covers as COVERS  # noqa: E402
from tests.test_playlist_follows import (  # noqa: E402, F401
    ORIGIN,
    _anyone,
    _as,
    _change,
    _db,
    _follow,
    _follows,
    _link,
    _nobody,
    _share_playlist,
    _sync,
    _titles,
    _token,
    _Web,
    member,
    net,
    shelf,
)

RED, BLUE = (200, 30, 30), (30, 30, 200)


@pytest.fixture(autouse=True)
def fresh():
    import api.playlist_catalog as route

    def clean():
        COVERS.forget()
        SC.forget()
        route._searches.clear()
        route._entries.clear()
    clean()
    yield
    clean()


def _png(colour, size=(300, 200)):
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "PNG")
    return out.getvalue()


def _give_picture(playlist_id, colour, who=1):
    r = _as(who).post(f"/api/user-playlists/{playlist_id}/cover", data={"file": (io.BytesIO(_png(colour)), "a.png")},
                      content_type="multipart/form-data")
    assert r.status_code == 200, r.data


def _colour(data, kind="JPEG"):
    with Image.open(io.BytesIO(data)) as img:
        assert img.format == kind and img.width == img.height
        return img.convert("RGB").getpixel((img.width // 2, img.height // 2))


def _near(got, want):
    return all(abs(a - b) < 12 for a, b in zip(got, want, strict=True))


# ── going out ────────────────────────────────────────────────────────────

def test_a_link_hands_out_the_picture_you_gave_it(shelf):
    _give_picture(shelf["mine"], RED)
    shared = _share_playlist(shelf["mine"])            # a list only: its picture goes with it all the same
    got = _anyone(f"/api/shared/{_token(shared)}/cover")
    assert got.status_code == 200 and got.headers["Content-Type"] == "image/jpeg"
    assert got.headers["X-Content-Type-Options"] == "nosniff" and _near(_colour(got.data), RED)
    # its page shows it, and so does the chat the link was sent in
    card = _anyone(f"/api/shared/{_token(shared)}").get_json()
    assert card["art"].startswith(f"/api/shared/{_token(shared)}/cover?v=")
    page = _anyone(f"/share/{_token(shared)}").get_data(as_text=True)
    assert 'property="og:image"' in page and f"/api/shared/{_token(shared)}/cover?v=" in page


def test_another_picture_has_another_stamp(shelf):
    before = _db().get_mirrored_playlist(shelf["mine"], profile_id=1)
    assert SC.stamp(before) is None
    _give_picture(shelf["mine"], RED)
    first = SC.stamp(_db().get_mirrored_playlist(shelf["mine"], profile_id=1))
    _change("UPDATE mirrored_playlists SET image_url = image_url || '9' WHERE id = ?", shelf["mine"])
    assert first and SC.stamp(_db().get_mirrored_playlist(shelf["mine"], profile_id=1)) != first


def test_a_link_that_ended_shows_no_picture(shelf):
    _give_picture(shelf["mine"], RED)
    shared = _share_playlist(shelf["mine"])
    assert _as(1).delete(f"/api/share-links/{shared['link']['id']}").status_code == 200
    assert _anyone(f"/api/shared/{_token(shared)}/cover").status_code == 404


def test_one_without_a_picture_says_so(shelf):
    _change("UPDATE mirrored_playlists SET image_url = NULL, cover_tiles = '[]' WHERE id = ?", shelf["mine"])
    shared = _share_playlist(shelf["mine"])
    got = _anyone(f"/api/shared/{_token(shared)}/cover")
    assert got.status_code == 404 and got.get_json()["error"] == "no_cover"
    assert _anyone(f"/api/shared/{_token(shared)}").get_json()["art"] is None


def test_four_songs_covers_make_one(monkeypatch):
    colours = {"/a": RED, "/b": BLUE, "/c": BLUE, "/d": RED}
    monkeypatch.setattr(SC, "_raw", lambda address: _png(colours[address]))
    playlist = {"image_url": None, "cover_tiles": json.dumps(["/a", "/b", "/c", "/d"])}
    with Image.open(io.BytesIO(SC.picture(playlist))) as img:
        quarter = img.width // 4
        assert _near(img.getpixel((quarter, quarter)), RED) and _near(img.getpixel((3 * quarter, quarter)), BLUE)
        assert _near(img.getpixel((3 * quarter, 3 * quarter)), RED)
    # three aren't a collage: the first one
    assert _near(_colour(SC.picture({**playlist, "cover_tiles": json.dumps(["/b", "/a", "/c"])})), BLUE)


def test_what_is_no_picture_never_leaves(monkeypatch):
    monkeypatch.setattr(SC, "_raw", lambda address: b"<svg onload=alert(1)>")
    assert SC.picture({"image_url": "http://h.test/a.svg"}) is None


# ── coming in ────────────────────────────────────────────────────────────

def test_a_followed_playlist_brings_its_picture(shelf, member, net):
    _give_picture(shelf["mine"], RED)
    follow = _follow(member, _share_playlist(shelf["mine"]))
    local = _db().get_mirrored_playlist(follow["playlist_id"], profile_id=member)
    assert local["image_url"].startswith(follow["cover"] + "?v=")
    got = _as(member).get(local["image_url"])
    assert got.status_code == 200 and _near(_colour(got.data), RED)
    # kept: the other server isn't asked again
    asked = len(net.asked)
    assert _as(member).get(local["image_url"]).status_code == 200 and len(net.asked) == asked


def test_a_new_picture_over_there_arrives_with_the_next_look(shelf, member, net):
    _give_picture(shelf["mine"], RED)
    follow = _follow(member, _share_playlist(shelf["mine"]))
    assert _near(_colour(_as(member).get(follow["cover"]).data), RED)
    _give_picture(shelf["mine"], BLUE)
    _change("UPDATE mirrored_playlists SET image_url = image_url || '7' WHERE id = ?", shelf["mine"])
    _sync(member, follow)
    assert _near(_colour(_as(member).get(follow["cover"]).data), BLUE)
    local = _db().get_mirrored_playlist(follow["playlist_id"], profile_id=member)
    assert local["image_url"].endswith(SC.stamp(_db().get_mirrored_playlist(shelf["mine"], profile_id=1)))


def test_a_server_that_is_gone_leaves_the_picture_there_was(shelf, member, net):
    _give_picture(shelf["mine"], RED)
    follow = _follow(member, _share_playlist(shelf["mine"]))
    assert _as(member).get(follow["cover"]).status_code == 200
    path = COVERS.kept(follow["cover"].rsplit("/", 1)[1])
    os.utime(path, (time.time() - 3 * 86400,) * 2)
    net.answer["/cover"] = O.NotRead(O.UNREACHABLE)
    assert _near(_colour(_as(member).get(follow["cover"]).data), RED)
    # and nobody waits for it twice
    asked = len(net.asked)
    _as(member).get(follow["cover"])
    assert len(net.asked) == asked


@pytest.mark.parametrize("said", [_Web(200, {"Content-Type": "text/html"}, b"<script>"),
                                  _Web(200, {"Content-Type": "image/png"}, b"not a picture"),
                                  _Web(200, {"Content-Type": "image/svg+xml"}, b"<svg onload=alert(1)>"),
                                  _Web(404, {"Content-Type": "application/json"}, b"{}")])
def test_what_another_server_calls_a_picture_is_not_believed(shelf, member, net, said):
    _give_picture(shelf["mine"], RED)
    follow = _follow(member, _share_playlist(shelf["mine"]))
    net.answer["/cover"] = said
    assert _as(member).get(follow["cover"]).status_code == 404


def test_only_known_links_are_asked(shelf, member, net):
    got = _as(member).get("/api/playlist-covers/" + "a" * 32)
    assert got.status_code == 404 and got.headers["Cache-Control"] == "no-store" and net.asked == []
    assert _as(member).get("/api/playlist-covers/..%2f..%2fetc").status_code == 404
    assert _nobody().get("/api/playlist-covers/" + "a" * 32).status_code in (401, 403, 404)


def test_a_key_is_never_a_way_out_of_the_folder(shelf):
    (COVERS._folder().parent / "secret.jpg").write_bytes(b"x")
    assert COVERS.kept("../secret") is None


def test_a_strangers_address_never_leads_home(shelf, member, monkeypatch):
    asked = []

    def read(origin, token, *, home=False):
        asked.append(home)
        return None
    monkeypatch.setattr(O, "read_cover", read)
    address = COVERS.remember("https://them.example", "t" * 24)
    assert _as(1).get(address).status_code == 404 and asked == [False]


def test_old_pictures_nobody_shows_go(shelf, member, net):
    _give_picture(shelf["mine"], RED)
    follow = _follow(member, _share_playlist(shelf["mine"]))
    _as(member).get(follow["cover"])
    used, unused = COVERS.kept(follow["cover"].rsplit("/", 1)[1]), COVERS._file("b" * 32)
    unused.write_bytes(used.read_bytes())
    for path in (used, unused):
        os.utime(path, (time.time() - 90 * 86400,) * 2)
    COVERS._tidied = 0.0
    COVERS._tidy(_db())
    assert used.is_file() and not unused.exists()


# ── a copy ───────────────────────────────────────────────────────────────

def _copy(who, shared, **more):
    return _as(who).post("/api/playlist-follows/copy", json={"url": _link(shared), **more})


@pytest.mark.parametrize("mode", ["mirror", "stream"])
def test_a_copy_is_your_own_and_follows_nothing(shelf, member, net, mode):
    _give_picture(shelf["mine"], RED)
    _change("UPDATE mirrored_playlists SET description = 'for the road' WHERE id = ?", shelf["mine"])
    r = _copy(member, _share_playlist(shelf["mine"], mode=mode))
    assert r.status_code == 201, r.data
    made = r.get_json()["playlist"]
    assert made["name"] == "Admin Mix" and made["track_count"] == 4 and _follows(member) == []
    local = _db().get_mirrored_playlist(made["id"], profile_id=member)
    assert local["source"] == "soulsync" and local["description"] == "for the road"
    assert _titles(member, {"playlist_id": made["id"]}) == ["First", "Second", "Third", "Missing Song"]
    # its picture is its own file, whatever happens over there
    picture = _as(member).get(local["image_url"])
    assert local["image_url"].startswith(f"/api/user-playlists/{made['id']}/cover")
    assert _near(_colour(picture.data, "WEBP"), RED)
    _as(member).delete(f"/api/user-playlists/{made['id']}")


def test_copying_twice_makes_two_with_names_of_their_own(shelf, member, net):
    shared = _share_playlist(shelf["mine"])
    names = [_copy(member, shared).get_json()["playlist"]["name"] for _ in range(2)]
    assert names == ["Admin Mix", "Admin Mix (2)"]


def test_a_link_that_does_not_answer_copies_nothing(shelf, member, net):
    before = len(_db().get_mirrored_playlists(profile_id=member))
    net.answer["/tracks"] = O.NotRead(O.UNREACHABLE)
    assert _copy(member, _share_playlist(shelf["mine"])).status_code == 502
    assert _as(member).post("/api/playlist-follows/copy", json={"url": "hello"}).status_code == 400
    assert len(_db().get_mirrored_playlists(profile_id=member)) == before


# ── the catalog ──────────────────────────────────────────────────────────

def _entry(token="tok1234567890abcd", **more):
    return {"entry_key": token, "publisher_fingerprint": "fp", "name": "Road Songs", "description": "for driving",
            "owner_name": "Them", "server_name": "Their SoulSync", "mode": "mirror", "track_count": 9,
            "tracks": [{"title": "First", "artist": "Share Band", "album": "Share Album", "duration_ms": 1000}]
            + [{"title": f"Song {n}", "artist": f"Stranger {n}", "album": "", "duration_ms": 1000} for n in range(8)],
            "share_url": f"https://them.example/share/{token}", "published_at": 1700000000,
            "updated_at": 1700000100, **more}


@pytest.fixture
def catalog(monkeypatch):
    seen = {"asks": [], "results": [_entry()]}

    def search(config, q, limit, offset, **kw):
        seen["asks"].append(q)
        return True, {"results": seen["results"]}
    monkeypatch.setattr(CAT, "configured", lambda config: True)
    monkeypatch.setattr(CAT, "search_catalog", search)
    return seen


def test_the_catalog_opens_without_a_word_to_search_for(shelf, member, catalog):
    got = _as(member).get("/api/playlist-catalog/search").get_json()
    entry = got["results"][0]
    assert catalog["asks"] == [""] and got["more"] is False
    # a first look, and what it has to do with this library
    assert len(entry["tracks"]) == 6 and entry["track_count"] == 9
    assert (entry["artists"], entry["artists_here"]) == (9, 1)
    assert entry["cover"] == f"/api/playlist-covers/{entry['key']}"
    # opened again a moment later, nobody asks the cloud a second time
    _as(member).get("/api/playlist-catalog/search")
    assert catalog["asks"] == [""]


def test_an_opened_entry_says_which_songs_are_here(shelf, member, catalog):
    key = _as(member).get("/api/playlist-catalog/search").get_json()["results"][0]["key"]
    got = _as(member).get(f"/api/playlist-catalog/entries/{key}").get_json()
    assert len(got["entry"]["tracks"]) == 9 and got["have"] == [True] + [False] * 8
    assert _as(member).get("/api/playlist-catalog/entries/" + "c" * 32).status_code == 404


def test_the_apps_see_every_picture_in_the_catalog(shelf, member, catalog, monkeypatch):
    """an app sends its token along with a picture too, and your own playlist
    was a letter on a colour there"""
    import web_server
    from core.connect import device_tokens as T
    _give_picture(shelf["mine"], RED)
    shared = _share_playlist(shelf["mine"])
    catalog["results"] = [_entry(_token(shared)), _entry()]
    monkeypatch.setattr(O, "read_cover", lambda *a, **k: None)
    token, device = T.create(_db(), name="the living room")
    assert T.pick_profile(_db(), device, member)
    app = web_server.app.test_client()

    def ask(path):
        return app.get(path, headers={"X-Device-Token": token})
    own, theirs = [e["cover"] for e in ask("/api/playlist-catalog/search").get_json()["results"]]
    picture = ask(own)
    assert picture.status_code == 200 and _near(_colour(picture.data), RED)
    # theirs has none, which isn't the same as being turned away
    assert ask(theirs).get_json()["error"] == "no_cover"
    T.revoke(_db(), device)


def test_your_own_entry_leads_to_your_playlist(shelf, member, catalog):
    shared = _share_playlist(shelf["mine"])
    catalog["results"] = [_entry(_token(shared))]
    mine = _as(1).get("/api/playlist-catalog/search").get_json()["results"][0]
    assert mine["from_here"] and mine["playlist_id"] == shelf["mine"]
    assert mine["cover"] == f"/api/shared/{_token(shared)}/cover"
    # somebody else here: it's this server's, not theirs. also when the one who found it opens it for them
    theirs = _as(member).get(f"/api/playlist-catalog/entries/{mine['key']}").get_json()["entry"]
    assert theirs["from_here"] and theirs["playlist_id"] is None


def test_the_page_says_what_you_follow_and_where_it_is(shelf, member, net, catalog, monkeypatch):
    monkeypatch.setattr(O, "outside", lambda origin: True)
    shared = _share_playlist(shelf["mine"])
    follow = _follow(member, shared)
    catalog["results"] = [_entry(share_url=_link(shared))]
    # the other server is this one here, so its own link would be known as that
    monkeypatch.setattr(SL, "by_token", lambda db, token: None)
    entry = _as(member).get("/api/playlist-catalog/search").get_json()["results"][0]
    assert entry["already_followed"] and entry["follow"] == {"id": follow["id"], "mode": "mirror",
                                                             "playlist_id": follow["playlist_id"]}


def test_publishing_is_seen_at_once(shelf, member, catalog, monkeypatch):
    _as(member).get("/api/playlist-catalog/search")
    monkeypatch.setattr(CAT, "set_published", lambda *a, **k: {"published": True, "last_error": None, "user_tags": []})
    _share_playlist(shelf["mine"])
    monkeypatch.setattr("api.playlist_catalog.rules.accepted", lambda db, pid: True)
    assert _as(1).post("/api/playlist-catalog/publish",
                       json={"playlist_id": shelf["mine"], "published": True}).status_code == 200
    _as(member).get("/api/playlist-catalog/search")
    assert catalog["asks"] == ["", ""]


def test_a_few_huge_lists_push_the_old_ones_out(monkeypatch):
    import api.playlist_catalog as route
    monkeypatch.setattr(route, "_MOST_SONGS_KEPT", 10)
    for n in range(4):
        route._keep_entry({"key": str(n), "tracks": [{}] * 4})
    assert list(route._entries) == ["2", "3"]


def test_a_follow_kept_from_before_pictures_still_lists(shelf, member, net):
    follow = _follow(member, _share_playlist(shelf["mine"]))
    row = F.get(_db(), follow["id"], member)
    assert F.by_link(_db(), row["follow_key"])[0]["id"] == follow["id"] and ORIGIN == row["origin"]
