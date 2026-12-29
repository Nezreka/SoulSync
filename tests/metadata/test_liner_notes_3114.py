"""who made a record: the credits on an album's page, what one person worked on,
reviews from critiquebrainz, and handing an album to picard."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

import api.music_extras as extras
from core import provider_cache
from core.integrations import picard
from core.metadata import critiquebrainz, liner_notes
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed

REL, GROUP = "3c8cbdc8-555f-3987-8f03-6baf9488d1b0", "b1392450-e666-3926-a536-22c65f834433"
GODRICH, YORKE, BLAIR = ("%08d-9857-49e2-ab8e-b57b01038103" % n for n in (1, 2, 3))
ALARMS, SAMPLER, MIX, UNOWNED = ("%08d-aabf-4e5e-8817-5dd007503166" % n for n in (11, 12, 13, 14))


def _who(ident, name):
    return {"id": ident, "name": name}


def _credit(name):
    return [{"name": name, "joinphrase": ""}]


# as musicbrainz answers /release/<id>, cut down
RELEASE = {
    "id": REL, "title": "OK Computer", "release-group": {"id": GROUP},
    "relations": [{"type": "mastering", "artist": _who(BLAIR, "Chris Blair"), "attributes": []}],
    "media": [{"tracks": [{"title": "No Surprises", "recording": {"title": "No Surprises", "relations": [
        {"type": "producer", "artist": _who(GODRICH, "Nigel Godrich"), "attributes": ["executive"]},
        {"type": "producer", "artist": _who(GODRICH, "Nigel Godrich"), "attributes": ["co"]},
        {"type": "engineer", "artist": _who(GODRICH, "Nigel Godrich"), "attributes": []},
        {"type": "instrument", "artist": _who(YORKE, "Thom Yorke"), "attributes": ["piano", "guitar"]},
        {"type": "samples material", "direction": "backward",
         "recording": {"id": SAMPLER, "title": "Sampler", "artist-credit": _credit("Somebody")}},
        {"type": "remix", "direction": "backward",
         "recording": {"id": MIX, "title": "No Surprises (mix)", "artist-credit": _credit("Radiohead")}},
        {"type": "performance", "work": {"relations": [
            {"type": "writer", "artist": _who(YORKE, "Thom Yorke"), "attributes": []}]}},
    ]}}]}],
}
PERSON = {"id": GODRICH, "name": "Nigel Godrich", "disambiguation": "producer", "country": "GB", "relations": [
    {"type": "producer", "recording": {"id": ALARMS, "title": "No Surprises", "artist-credit": _credit("Radiohead")}},
    {"type": "producer", "recording": {"id": MIX, "title": "No Surprises", "artist-credit": _credit("Radiohead")}},
    {"type": "producer", "recording": {"id": UNOWNED, "title": "Lost Cause", "artist-credit": _credit("Beck")}},
    {"type": "producer", "release_group": {"id": GROUP, "title": "OK Computer", "artist-credit": _credit("Radiohead")}},
    {"type": "mix", "recording": {"id": ALARMS, "title": "No Surprises", "artist-credit": _credit("Radiohead")}},
    {"type": "tour manager", "recording": {"id": UNOWNED, "title": "x"}},
]}


class FakeMB:
    def __init__(self):
        self.asked, self.down = [], False

    def _answer(self, what, ident, value):
        self.asked.append((what, ident))
        if self.down:
            raise ConnectionError("busy")
        return value

    def get_release(self, ident, includes=None, raise_on_error=False):
        assert raise_on_error and "recording-level-rels" in includes    # per song credits come with it alone
        return self._answer("release", ident, RELEASE if ident == REL else None)

    def get_release_group(self, ident, includes=None):
        return self._answer("group", ident, {"releases": [
            {"id": UNOWNED, "status": "Bootleg", "date": "1996"}, {"id": REL, "status": "Official", "date": "1997"}]})

    def get_artist(self, ident, includes=None, raise_on_error=False):
        return self._answer("artist", ident, PERSON)


@pytest.fixture
def it(tmp_path, monkeypatch):
    kept = {}

    def cached(provider, method, args, ttl, fetch, **_k):
        key = (provider, method, str(sorted((args or {}).items())))
        if key in kept:
            return kept[key], "fresh"
        try:
            value = fetch()
        except Exception:  # noqa: BLE001
            value = None
        if value is not None:
            kept[key] = value
        return value, "network" if value is not None else "none"
    monkeypatch.setattr(provider_cache, "cached", cached)
    mb = FakeMB()
    monkeypatch.setattr(liner_notes, "client", lambda: mb)
    db = MusicDatabase(str(tmp_path / "m.db"))
    seed = Seed(db)
    band = seed.artist("Radiohead")
    album = seed.album(band, "OK Computer", year=1997)
    song = seed.track(album, "No Surprises", n=10, path="/m/10.flac")
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_albums SET musicbrainz_id=?, musicbrainz_release_group_id=? WHERE id=?",
                     (REL, GROUP, album))
        conn.execute("UPDATE lib2_artists SET name_key='radiohead' WHERE id=?", (band,))
        conn.commit()
    monkeypatch.setattr(extras, "get_database", lambda: db)
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: False)
    app = Flask(__name__)
    app.register_blueprint(extras.bp)
    yield SimpleNamespace(db=db, mb=mb, http=app.test_client(), album=album, song=song, band=band)


def _set(it, sql, *args):
    with it.db._get_connection() as conn:
        conn.execute(sql, args)
        conn.commit()


def test_an_albums_credits_by_what_they_did(it):
    notes = it.http.get(f"/api/player/music/albums/{it.album}/liner-notes").get_json()
    by = {g["group"]: [(p["name"], p["roles"], p["tracks"]) for p in g["people"]] for g in notes["credits"]}
    assert by == {
        "produced": [("Nigel Godrich", ["executive producer", "co-producer"], ["No Surprises"])],
        "written": [("Thom Yorke", ["writer"], ["No Surprises"])],
        "mixed": [("Chris Blair", ["mastering"], [])],
        "engineered": [("Nigel Godrich", ["engineer"], ["No Surprises"])],
        "performed": [("Thom Yorke", ["piano, guitar"], ["No Surprises"])]}
    assert notes["relations"]["sampled_by"][0]["title"] == "Sampler"
    assert notes["relations"]["remixes"][0]["title"] == "No Surprises (mix)"
    assert (notes["release_mbid"], notes["release_group_mbid"]) == (REL, GROUP)


def test_a_sample_you_own_can_be_opened(it):
    _set(it, "UPDATE lib2_tracks SET musicbrainz_id=? WHERE id=?", SAMPLER, it.song)
    row = it.http.get(f"/api/player/music/albums/{it.album}/liner-notes").get_json()["relations"]["sampled_by"][0]
    assert (row["track_id"], row["album_id"]) == (it.song, it.album)


def test_an_album_with_only_its_group_takes_the_first_official_release(it):
    _set(it, "UPDATE lib2_albums SET musicbrainz_id=NULL WHERE id=?", it.album)
    _set(it, "UPDATE lib2_albums SET musicbrainz_release_group_id=? WHERE id=?", GROUP, it.album)
    assert it.http.get(f"/api/player/music/albums/{it.album}/liner-notes").get_json()["credits"]
    assert it.mb.asked == [("group", GROUP), ("release", REL)]


def test_a_failed_lookup_is_asked_again(it):
    url = f"/api/player/music/albums/{it.album}/liner-notes"
    it.mb.down = True
    assert it.http.get(url).get_json()["failed"] is True
    it.mb.down = False
    assert it.http.get(url).get_json()["credits"]
    it.http.get(url)
    assert len(it.mb.asked) == 2                            # then it's kept


def test_an_album_musicbrainz_doesnt_know_asks_nothing(it):
    _set(it, "UPDATE lib2_albums SET musicbrainz_id=NULL, musicbrainz_release_group_id=NULL WHERE id=?", it.album)
    notes = it.http.get(f"/api/player/music/albums/{it.album}/liner-notes").get_json()
    assert notes["credits"] == [] and it.mb.asked == []


def test_a_persons_page_lists_your_songs_first_and_once(it):
    who = it.http.get(f"/api/player/music/credits/{GODRICH}").get_json()
    produced, mixed = who["groups"]
    assert (who["name"], who["about"], produced["group"], mixed["group"]) == (
        "Nigel Godrich", "producer", "produced", "mixed")
    # found by name: the file has no musicbrainz id. two recordings, one song
    assert [(s["track_id"], s["album"], s["roles"]) for s in produced["songs"]] == [
        (it.song, "OK Computer", ["producer"])]
    assert [(a["album_id"], a["title"]) for a in produced["albums"]] == [(it.album, "OK Computer")]
    assert [(m["title"], m["artist"]) for m in produced["more"]] == [("Lost Cause", "Beck")]


def test_a_persons_page_keeps_what_the_profile_may_not_play_out_of_yours(it, monkeypatch):
    monkeypatch.setattr("core.player.playlists.playable_ids", lambda *a, **k: set())
    produced = it.http.get(f"/api/player/music/credits/{GODRICH}").get_json()["groups"][0]
    assert produced["songs"] == [] and produced["albums"] == []


def test_a_person_links_to_their_artist_page(it):
    _set(it, "UPDATE lib2_artists SET musicbrainz_id=? WHERE id=?", GODRICH, it.band)
    assert it.http.get(f"/api/player/music/credits/{GODRICH}").get_json()["artist_id"] == it.band


def test_no_answer_and_no_id_are_told_apart(it):
    it.mb.down = True
    assert it.http.get(f"/api/player/music/credits/{GODRICH}").status_code == 502
    assert it.http.get("/api/player/music/credits/nobody").status_code == 400


# ── critiquebrainz ────────────────────────────────────────────────────────

ANSWER = {"count": 2, "average_rating": {"count": 1, "rating": 4.5}, "reviews": [
    {"id": "r1", "text": "# Yes\n*OK Computer* is [great](http://x).", "rating": 5, "source": "BBC",
     "license_id": "CC BY-NC-SA 3.0", "info_url": "https://creativecommons.org/licenses/by-nc-sa/3.0/",
     "user": {"display_name": "Jon"}},
    {"id": "r2", "text": "", "rating": None}]}


def test_reviews_name_their_author_source_and_licence(it, monkeypatch):
    sent = []
    monkeypatch.setattr(critiquebrainz, "outage_call", lambda _s, _get, _url, **k: sent.append(k["params"]) or
                        SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: ANSWER))
    out = it.http.get(f"/api/player/music/critiquebrainz?album={it.album}").get_json()
    assert [(r["text"], r["author"], r["source"], r["licence"]) for r in out["reviews"]] == [
        ("Yes OK Computer is great.", "Jon", "BBC", "CC BY-NC-SA 3.0")]
    assert (out["rating"], out["ratings"], out["total"]) == (4.5, 1, 2)
    assert out["write_url"].endswith(f"/review/write/release_group/{GROUP}/")
    assert (sent[0]["entity_id"], sent[0]["entity_type"]) == (GROUP, "release_group")


def test_reviews_that_failed_say_so_and_an_unknown_artist_asks_nothing(it, monkeypatch):
    def down(*_a, **_k):
        raise ConnectionError("down")
    monkeypatch.setattr(critiquebrainz, "outage_call", down)
    assert it.http.get(f"/api/player/music/critiquebrainz?album={it.album}").get_json()["failed"] is True
    unknown = it.http.get(f"/api/player/music/critiquebrainz?artist={it.band}").get_json()
    assert unknown["reviews"] == [] and "failed" not in unknown and unknown["write_url"] is None


# ── picard ────────────────────────────────────────────────────────────────



def test_picard_gets_the_albums_release_and_its_songs(it, monkeypatch):
    sent = []
    monkeypatch.setattr(picard.requests, "get",
                        lambda url, params=None, timeout=None: sent.append((url, params["id"])) or
                        SimpleNamespace(status_code=200))
    out = picard.open_in_picard(release_mbid=REL, recording_mbids=[ALARMS, "not-an-id"])
    assert out["opened"] and sent == [("http://127.0.0.1:8000/openalbum", REL),
                                      ("http://127.0.0.1:8000/opennat", ALARMS)]


def test_the_route_takes_library_ids(it, monkeypatch):
    sent = []
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: True)
    monkeypatch.setattr(extras, "open_in_picard", lambda **k: sent.append(k) or {"opened": True})
    _set(it, "UPDATE lib2_tracks SET musicbrainz_id=? WHERE id=?", ALARMS, it.song)
    it.http.post("/api/player/music/picard/open", json={"album_id": it.album, "port": "8123"})
    it.http.post("/api/player/music/picard/open", json={"track_ids": [it.song]})
    assert sent == [{"release_mbid": REL, "recording_mbids": [], "port": 8123},
                    {"release_mbid": "", "recording_mbids": [ALARMS], "port": 0}]
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: False)
    assert it.http.post("/api/player/music/picard/open", json={"album_id": it.album}).status_code == 403


def test_without_picard_musicbrainz_opens_it_on_your_computer(monkeypatch):
    def refused(*_a, **_k):
        raise picard.requests.ConnectionError("refused")
    monkeypatch.setattr(picard.requests, "get", refused)
    out = picard.open_in_picard(release_mbid=REL, port=8123)
    assert not out["opened"] and out["links"] == [f"https://musicbrainz.org/release/{REL}?tport=8123"]
    assert picard.open_in_picard()["error"] == "no_id"
