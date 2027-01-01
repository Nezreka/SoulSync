"""a soundcloud playlist as a mirror: read it, keep it, refresh it, and get the
songs no catalog has as the upload they are (#3207)."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from core.discovery import exact_upload as X
from core.discovery.manual_match import is_drifted_for_redo, should_rediscover
from core.playlists import from_link, soundcloud_sets as S, source_state
from core.playlists.source_refs import describe_mirrored_source_ref, normalize_mirrored_source_ref, only_a_hint, said_about
from core.playlists.sources.base import to_mirror_track_dict
from core.playlists.sources.soundcloud import SoundCloudPlaylistSource
from core.playlists.track_origin import origin_ids
from database.music_database import MusicDatabase

PAGE = "https://soundcloud.com/some-dj/sets/night-bus"
SECRET = "s-AbC123xyz"


def _row(n, **more):
    return {"id": n, "title": f"Song {n}", "duration": 200_000 + n, "full_duration": 200_000 + n, "policy": "ALLOW",
            "permalink_url": f"https://soundcloud.com/some-dj/song-{n}", "user": {"username": "Some DJ"},
            "artwork_url": f"https://i1.sndcdn.com/a{n}-large.jpg", **more}


class SoundCloud:
    """their api, as much of it as is asked: the first five songs named, the rest numbers"""

    def __init__(self, rows, gone=(), **more):
        self.rows, self.gone, self.asked = rows, set(gone), []
        self.about = {"id": 77, "kind": "playlist", "title": "Night Bus", "user": {"username": "Some DJ"},
                      "artwork_url": None, **more}

    def __call__(self, path, query):
        self.asked.append((path, query))
        if path == "resolve":
            return {**self.about, "tracks": self.rows[:5] + [{"id": r["id"], "kind": "track"} for r in self.rows[5:]]}
        want = [int(i) for i in query["ids"].split(",")]
        assert path == "tracks" and len(want) <= 50
        # not in the order they were asked for
        return [r for r in reversed(self.rows) if r["id"] in want and r["id"] not in self.gone]


class _Refused(Exception):
    def __init__(self, status):
        super().__init__(status)
        self.cause = SimpleNamespace(status=status)


@pytest.fixture
def there(monkeypatch):
    """a soundcloud to read from: there(rows) puts it in place"""
    from contextlib import contextmanager
    now = {}

    @contextmanager
    def _own():
        yield now["sc"]
    monkeypatch.setattr(S, "_soundcloud", _own)

    def put(rows, **more):
        now["sc"] = SoundCloud(rows, **more)
        return now["sc"]
    return put


# ── the link ──

@pytest.mark.parametrize("url,secret", [
    (PAGE, None), (PAGE + "/", None), ("soundcloud.com/some-dj/sets/night-bus?si=abc&utm_source=clipboard", None),
    ("https://m.soundcloud.com/some-dj/sets/night-bus", None), (f"{PAGE}/{SECRET}", SECRET),
    (f"{PAGE}/{SECRET}?si=1", SECRET), (f"{PAGE}?secret_token={SECRET}", SECRET)])
def test_a_sets_link_is_one_whatever_way_it_was_copied(url, secret):
    link = S.parse_link(url)
    assert link["secret"] == secret and link["url"] == (f"{PAGE}/{secret}" if secret else PAGE)
    assert S.key_of(link) == S.key_of(S.parse_link(PAGE))
    assert from_link.kind_of(url) == "soundcloud"


@pytest.mark.parametrize("url", [
    "", None, "night bus", "https://soundcloud.com/some-dj/song-1", "https://soundcloud.com/some-dj/likes",
    "https://soundcloud.com/some-dj/sets", "https://soundcloud.com.evil.example/a/sets/b", "ftp://soundcloud.com/a/sets/b",
    "https://soundcloud.com/a/sets/b/c", "https://soundcloud.com/a/sets/b%2F..%2Fc", "https://evilsoundcloud.com/a/sets/b"])
def test_and_other_links_are_not(url):
    assert S.parse_link(url) is None and from_link.kind_of(url) is None


def test_a_short_link_only_ever_follows_soundcloud():
    asked = []

    def get(url, **kw):
        asked.append(url)
        assert kw["allow_redirects"] is False
        return SimpleNamespace(headers={"Location": hops[len(asked) - 1]})
    hops = [f"{PAGE}?si=1"]
    assert S.parse_link(S.expand("https://on.soundcloud.com/AbCd1", get))["url"] == PAGE
    asked.clear()
    hops = ["http://192.168.1.1/admin"]
    with pytest.raises(S.SetError):
        S.read("https://on.soundcloud.com/AbCd1", ask=lambda *_: pytest.fail("asked"), get=get)
    assert asked == ["https://on.soundcloud.com/AbCd1"]


# ── the songs ──

def test_every_song_comes_in_order_and_fifty_at_a_time():
    sc = SoundCloud([_row(n) for n in range(1, 121)])
    found = S.read(PAGE, ask=sc)
    assert [s["title"] for s in found["tracks"]] == [f"Song {n}" for n in range(1, 121)]
    assert [p for p, _ in sc.asked] == ["resolve", "tracks", "tracks", "tracks"]
    assert found["name"] == "Night Bus" and found["owner"] == "Some DJ"
    assert found["image_url"] == "https://i1.sndcdn.com/a1-t500x500.jpg"


def test_a_song_taken_down_since_is_left_out():
    found = S.read(PAGE, ask=SoundCloud([_row(n) for n in range(1, 9)], gone=[7]))
    assert [s["id"] for s in found["tracks"]] == ["1", "2", "3", "4", "5", "6", "8"]


def test_half_a_set_is_never_handed_over_as_all_of_it():
    sc = SoundCloud([_row(n) for n in range(1, 80)])

    def ask(path, query):
        if len(sc.asked) == 2:
            raise OSError("timed out")
        return sc(path, query)
    with pytest.raises(OSError):
        S.read(PAGE, ask=ask)


def test_a_private_set_is_asked_for_with_its_secret():
    sc = SoundCloud([_row(n, **({"secret_token": "s-own1"} if n == 6 else {})) for n in range(1, 8)])
    found = S.read(f"{PAGE}/{SECRET}", ask=sc)
    assert sc.asked[0] == ("resolve", {"url": f"{PAGE}/{SECRET}"})
    assert sc.asked[1][1] == {"ids": "6,7", "playlistId": 77, "playlistSecretToken": SECRET}
    assert found["tracks"][5]["upload"]["url"] == "https://soundcloud.com/some-dj/song-6/s-own1"


@pytest.mark.parametrize("row,artist,title,album", [
    ({"title": "Kid Cudi - Day 'N' Nite (Flip)"}, "Kid Cudi", "Day 'N' Nite (Flip)", None),
    ({"title": "Just A Mix"}, "Some DJ", "Just A Mix", None),
    ({"title": "World On Fire", "publisher_metadata": {"artist": "The Royal Concept", "album_title": "Royal"}},
     "The Royal Concept", "World On Fire", "Royal"),
    ({"title": "the royal concept - World On Fire", "publisher_metadata": {"artist": "The Royal Concept"}},
     "The Royal Concept", "World On Fire", None),
    # the dash belongs to the title, the label says who it's by
    ({"title": "Intro - Live", "publisher_metadata": {"artist": "A Band"}}, "A Band", "Intro - Live", None)])
def test_who_a_song_is_by(row, artist, title, album):
    song = S.read(PAGE, ask=SoundCloud([_row(1, **row)]))["tracks"][0]
    assert (song["artist"], song["title"], song["album"]) == (artist, title, album)


def test_a_preview_is_known_for_one():
    song = S.read(PAGE, ask=SoundCloud([_row(1, policy="SNIP", duration=30_000, full_duration=215_000)]))["tracks"][0]
    assert song["duration_ms"] == 215_000 and song["upload"]["whole"] is False


@pytest.mark.parametrize("status,error", [(404, S.SetGone), (403, S.SetGone), (401, S.SetGone), (500, _Refused)])
def test_a_set_that_isnt_there_says_so_and_an_outage_doesnt(status, error):
    def ask(*_):
        raise _Refused(status)
    with pytest.raises(error):
        S.read(PAGE, ask=ask)


def test_a_link_that_opens_something_else_is_refused():
    with pytest.raises(S.SetError):
        S.read(PAGE, ask=lambda *_: {"kind": "track", "id": 1, "title": "x"})


def test_yt_dlp_still_has_what_we_ask_it_with():
    """it's theirs and it moves: this fails the day it does"""
    import yt_dlp
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        reader = ydl.get_info_extractor("SoundcloudSet")
        assert callable(reader._call_api) and callable(reader.initialize)
        assert reader._API_V2_BASE.startswith("https://api-v2.soundcloud.com") and isinstance(reader._HEADERS, dict)


# ── the mirror ──

def _look(url, profile=1):
    look = from_link.start(profile, url)
    for _ in range(200):
        look = from_link.state(profile, look["id"])
        if look["state"] != "working":
            return look
        time.sleep(0.01)
    raise AssertionError("still working")


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "m.db"))


def test_a_pasted_link_becomes_a_playlist_that_knows_its_uploads(there, db):
    there([_row(1, publisher_metadata={"isrc": "US-UM7-13-09542", "artist": "A"}), _row(2)])
    look = _look(f"{PAGE}/{SECRET}")
    assert look["state"] == "ready", look["error"]
    assert look["found"]["name"] == "Night Bus" and look["found"]["refreshes"] is True
    assert look["found"]["about"] == "By Some DJ on SoundCloud."
    made = from_link.make(db, 1, look["id"])
    row = db.get_mirrored_playlist(made["playlist_id"])
    assert row["source"] == "soundcloud" and row["description"] == f"{PAGE}/{SECRET}"
    assert describe_mirrored_source_ref(row).source_ref_status == "ok"
    tracks = db.get_mirrored_playlist_tracks(made["playlist_id"])
    assert [t["source_track_id"] for t in tracks] == ["1", "2"]
    assert origin_ids(db, "soundcloud", tracks[0]) == {"isrc": "USUM71309542"}
    assert origin_ids(db, "soundcloud", tracks[1]) == {}
    # the same link again is the same playlist, whichever way it was copied
    assert from_link.make(db, 1, _look(PAGE)["id"])["playlist_id"] == made["playlist_id"]


def test_links_that_lead_nowhere_say_why(there, monkeypatch):
    there([])
    assert "no songs" in _look(PAGE)["error"]
    monkeypatch.setattr(S, "expand", lambda url, get=None: "https://soundcloud.com/some-dj/song-1")
    assert _look("https://on.soundcloud.com/AbCd1")["error"] == S.NOT_A_SET


def test_a_match_survives_the_link_being_read_again(there, db):
    there([_row(1), _row(2)])
    pid = from_link.make(db, 1, _look(PAGE)["id"])["playlist_id"]
    first = db.get_mirrored_playlist_tracks(pid)[0]
    db.update_mirrored_track_extra_data(first["id"], {"discovered": True, "provider": "spotify", "matched_data": {"id": "abc"}})
    from_link.make(db, 1, _look(PAGE)["id"])
    extra = json.loads(db.get_mirrored_playlist_tracks(pid)[0]["extra_data"])
    assert extra["matched_data"] == {"id": "abc"} and extra["upload"]["url"].endswith("/song-1")


def test_starting_over_forgets_the_match_and_keeps_the_upload(there, db):
    there([_row(1)])
    pid = from_link.make(db, 1, _look(PAGE)["id"])["playlist_id"]
    db.update_mirrored_track_extra_data(db.get_mirrored_playlist_tracks(pid)[0]["id"],
                                        {"discovered": True, "exact_upload": True, "matched_data": {"id": "x"}})
    assert db.clear_mirrored_playlist_discovery(pid) == 1
    extra = json.loads(db.get_mirrored_playlist_tracks(pid)[0]["extra_data"])
    assert set(extra) == {"discovered", "upload"} and extra["discovered"] is False and only_a_hint(extra)


def test_a_refresh_reads_the_link_and_notes_a_set_that_went_away(there, monkeypatch):
    there([_row(1), _row(2), _row(3)])
    got = SoundCloudPlaylistSource().refresh_playlist(PAGE)
    assert [t.track_name for t in got.tracks] == ["Song 1", "Song 2", "Song 3"] and got.meta.source_url == PAGE

    def gone(*_a, **_k):
        raise S.SetGone(S.GONE)
    monkeypatch.setattr(S, "read", gone)
    with source_state.watch() as box:
        assert SoundCloudPlaylistSource().refresh_playlist(PAGE) is None
    assert box["kind"] == source_state.HIDDEN


def test_the_link_can_be_changed_by_hand():
    ref = normalize_mirrored_source_ref("soundcloud", f"{PAGE}?secret_token={SECRET}")
    assert ref.source_playlist_id == S.key_of(S.parse_link(PAGE)) and ref.description == f"{PAGE}/{SECRET}"
    with pytest.raises(ValueError):
        normalize_mirrored_source_ref("soundcloud", "https://soundcloud.com/some-dj/song-1")


# ── who sees the link ──

def test_a_shared_playlist_never_shows_the_link_it_came_from():
    for source in ("soundcloud", "youtube", "plugin", "spotify_public", "itunes_link", "setlistfm"):
        assert said_about({"source": source, "description": f"{PAGE}/{SECRET}"}) == ""
    assert said_about({"source": "user", "description": "songs for the bus"}) == "songs for the bus"
    assert said_about({"source": "spotify", "description": "https://my.page is mine"}) == "https://my.page is mine"
    assert said_about({"source": "soundcloud", "description": None}) == ""


def test_a_share_page_of_one_holds_no_secret(there, db):
    from core.player import share_links
    there([_row(1, secret_token="s-own1")])
    pid = from_link.make(db, 1, _look(f"{PAGE}/{SECRET}")["id"])["playlist_id"]
    link, _token = share_links.create_playlist(db, 1, pid, "mirror")
    with db._get_connection() as conn:
        row = dict(conn.execute("SELECT * FROM share_links WHERE id = ?", (link["id"],)).fetchone())
    said = json.dumps([row["about_json"], share_links.playlist_metadata(db, row),
                       share_links.playlist_metadata(db, row, for_server=True)])
    assert "Song 1" in said and "s-own1" not in said and SECRET not in said and "soundcloud.com" not in said


# ── a song no catalog has ──

UPLOAD = {"url": "https://soundcloud.com/some-dj/flip", "uploader": "Some DJ", "title": "A - B (Flip)", "isrc": None, "whole": True}


@pytest.fixture
def downloads(monkeypatch):
    monkeypatch.setattr(X, "_downloads", lambda: True)


def test_it_is_the_upload_itself(downloads):
    from core.wishlist.soundcloud_exact import exact_source_for, is_exact_id
    got = X.exact_upload("soundcloud", "901", {"upload": UPLOAD}, "B (Flip)", "A", 180_000)
    song = got["matched_data"]
    assert is_exact_id(song["id"]) and song["name"] == "B (Flip)" and song["artists"] == [{"name": "A"}]
    block = exact_source_for(song)
    assert block["sc_id"] == "901" and block["permalink_url"] == UPLOAD["url"] and block["added_via"] == "playlist"
    # and it stays that, pass after pass, whatever the catalog in use
    assert not should_rediscover(got) and not is_drifted_for_redo(got, "deezer")


@pytest.mark.parametrize("source,track_id,upload", [
    ("youtube", "901", UPLOAD), ("soundcloud", "file:abc", UPLOAD), ("soundcloud", "901", None),
    ("soundcloud", "901", {**UPLOAD, "whole": False}), ("soundcloud", "901", {**UPLOAD, "url": ""})])
def test_anything_else_is_searched_for(downloads, source, track_id, upload):
    assert X.exact_upload(source, track_id, {"upload": upload}, "B", "A", 1) is None


def test_and_so_is_every_song_when_soundcloud_isnt_a_download_source(monkeypatch):
    monkeypatch.setattr(X, "_downloads", lambda: False)
    assert X.exact_upload("soundcloud", "901", {"upload": UPLOAD}, "B", "A", 1) is None


def test_the_id_alone_finds_the_upload_again(there, db, downloads):
    from core.wishlist.soundcloud_exact import exact_source_for
    there([_row(901)])
    pid = from_link.make(db, 1, _look(PAGE)["id"])["playlist_id"]
    track = db.get_mirrored_playlist_tracks(pid)[0]
    db.update_mirrored_track_extra_data(track["id"], X.exact_upload(
        "soundcloud", track["source_track_id"], json.loads(track["extra_data"]), "Song 901", "Some DJ", 1))
    assert exact_source_for({"id": "soundcloud_exact_901"}, db, 1)["permalink_url"].endswith("/song-901")


def test_only_a_hint():
    assert only_a_hint({"discovered": False, "upload": {}}) and only_a_hint('{"spotify_hint": {"id": "1"}}')
    for extra in (None, "", "nope", {}, {"discovered": False}, {"discovered": True, "upload": {}},
                  {"upload": {}, "server_placement_with": 1}):
        assert not only_a_hint(extra)


def test_the_mirror_row_carries_the_upload(there):
    there([_row(1)])
    row = to_mirror_track_dict(SoundCloudPlaylistSource().get_playlist(PAGE).tracks[0])
    assert row["source_track_id"] == "1" and json.loads(row["extra_data"])["upload"]["title"] == "Song 1"


# ── a link pasted in the search ──

def test_the_search_reads_a_set_at_once_and_offers_the_playlist(there):
    from core.search.link_resolver import parse_any_music_link, resolve_music_link
    sc = there([_row(n) for n in range(1, 61)])
    got = resolve_music_link(PAGE, client_resolver=lambda _n: None, http_get=lambda _u: None, fallback_catalogs=())
    assert got["available"] and got["from_link"] is True and len(got["tracks"]) == 60 and len(sc.asked) == 3
    assert parse_any_music_link(f"{PAGE}/{SECRET}").canonical_url == f"{PAGE}/{SECRET}"


# ── looking songs up: the same two ways every mirror goes ──

def _no_catalog_knows(worker, **more):
    import importlib
    helpers = importlib.import_module(f"tests.discovery.test_discovery_{worker}")
    return helpers, helpers._build_deps(**more)


def test_a_refresh_that_finds_nothing_keeps_the_upload(downloads):
    from core.discovery.playlist import run_playlist_discovery_worker
    rows = [{"id": n, "track_name": "B (Flip)", "artist_name": "A", "duration_ms": 1, "source_track_id": "901",
             "extra_data": json.dumps({"discovered": False, "upload": {**UPLOAD, "whole": whole}})}
            for n, whole in ((1, True), (2, False))]
    _h, deps = _no_catalog_knows("playlist", tracks_by_playlist={"p": rows})
    run_playlist_discovery_worker([{"id": "p", "name": "Night Bus", "source": "soundcloud"}], deps=deps)
    kept = dict(deps._db.extra_data_writes)
    assert kept[1]["exact_upload"] is True and kept[1]["matched_data"]["id"] == "soundcloud_exact_901"
    # thirty seconds of a song are no song: guessed at, like everywhere else
    assert kept[2]["wing_it_fallback"] is True


def test_and_so_does_the_identify_window(downloads):
    from core.discovery.youtube import run_youtube_discovery_worker
    states = {}
    helpers, deps = _no_catalog_knows("youtube", states=states)
    for key in ("mirrored_7", "h1"):
        helpers._seed_state(key, states, tracks=[{**helpers._track("B (Flip)", "A"), "id": "901", "db_track_id": 5,
                                                  "extra_data": {"upload": UPLOAD}}])
        states[key]["playlist"]["source"] = "soundcloud"
        run_youtube_discovery_worker(key, deps)
    shown = states["mirrored_7"]["discovery_results"][0]
    assert (shown["status"], shown["status_class"]) == ("Exact upload", "found")
    assert states["h1"]["discovery_results"][0]["status"] != "Exact upload"
    (row, kept), = deps._db.mirrored_updates
    assert row == 5 and kept["exact_upload"] is True and not should_rediscover(kept)
