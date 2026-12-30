"""the plugins that come with SoulSync (core/plugins/ready)"""

from __future__ import annotations

import importlib.util
import json
import threading
from datetime import date, datetime, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core.plugins import host, installer, places, store
from tests.plugins.test_videos import films  # noqa: F401 - a fixture

ALL = [m["id"] for m in installer.ready()]


def _add(db, ident, **settings):
    seen = installer.look(db, source=f"soulsync:{ident}")
    out = installer.install(db, seen["look"], [w["what"] for w in seen["wants"]])
    if settings:
        store.put(db, out, settings)
    return store.get(db, ident)


def _module(ident):
    spec = importlib.util.spec_from_file_location(f"ready_{ident.replace('-', '_')}", installer.READY / ident / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def web():
    """a small web server: what it was sent, and what it answers"""
    class Answers(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(server.says)

        def do_POST(self):
            server.got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(server.status)
            self.end_headers()

        def log_message(self, *_a):
            pass
    server = HTTPServer(("127.0.0.1", 0), Answers)
    server.got, server.says, server.status = [], b"", 200
    server.url = f"http://127.0.0.1:{server.server_port}/hook"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("ident", ALL)
def test_every_one_goes_in_and_starts(db, ident):
    plugin = _add(db, ident)
    assert plugin["source"] == f"soulsync:{ident}" and plugin["manifest"]["author"] == "SoulSync"
    assert plugin["manifest"]["description"] and plugin["is_on"]
    with pytest.raises(host.Broken, match="has no nothing"):    # it starts, and has no such function
        host.call(db, plugin, "nothing", [], profile=1, seconds=10, trial=True)


def test_one_that_does_not_come_with_it(db):
    for source in ("soulsync:nope", "soulsync:../..", "soulsync:"):
        with pytest.raises(installer.InstallError, match="doesn't come with SoulSync"):
            installer.look(db, source=source)


def test_they_follow_an_update_of_soulsync(db, monkeypatch):
    plugin = _add(db, "lights", address="http://example.invalid/x")
    old = {**plugin["manifest"], "version": "0.9.0"}
    (store.folder("lights") / "main.py").write_text("def event(*a): pass")
    store.keep(db, old, source="soulsync:lights", ref="0.9.0", allowed=plugin["allowed"], on=False)
    assert installer.as_new_as_us(db) == 1 and installer.as_new_as_us(db) == 0
    now = store.get(db, "lights")
    assert (now["manifest"]["version"], now["is_on"]) == (plugin["manifest"]["version"], False), "off stays off"
    assert "_send" in (store.folder("lights") / "main.py").read_text()
    assert store.settings(db, now)["address"] == "http://example.invalid/x"
    # one that wants more than somebody said yes to waits for them
    less = {**old, "asks": [], "events": ["import_completed"]}
    store.keep(db, less, source="soulsync:lights", ref="0.9.0", allowed=["can:events"], on=True)
    assert installer.as_new_as_us(db) == 0
    assert store.get(db, "lights")["newer"] == plugin["manifest"]["version"]


def test_github_is_not_asked_about_them(db, monkeypatch):
    _add(db, "lights")
    monkeypatch.setattr(installer, "_github", lambda path: pytest.fail("asked"))
    assert installer.find_newer(db, force=True) == 0


def test_lights(db, web):
    from core.plugins import background
    _add(db, "lights", address=web.url, players=["Living Room TV"])
    about = {"state": "started", "kind": "movie", "title": "Paper Boats", "player": "Living Room TV", "position_s": 0,
             "duration_s": 5700, "subtitle": "", "playing": True}
    background._tell(db, "playback_changed", about, 1)
    background._tell(db, "playback_changed", {**about, "kind": "song"}, 1)          # music is off at first
    background._tell(db, "playback_changed", {**about, "player": "A phone"}, 1)     # not this one
    assert web.got == [{"state": "started", "kind": "movie", "title": "Paper Boats", "player": "Living Room TV",
                        "position_s": 0, "duration_s": 5700}]
    store.put(db, store.get(db, "lights"), {"titles": False})
    background._tell(db, "playback_changed", {**about, "state": "paused"}, 1)
    assert web.got[1]["state"] == "paused" and "title" not in web.got[1]


def test_lights_say_what_is_wrong(db, web):
    def test():
        return host.call(db, store.get(db, "lights"), "test", [], profile=1, seconds=10, trial=True)
    _add(db, "lights")
    with pytest.raises(host.Stopped, match="need an address"):
        test()
    store.put(db, store.get(db, "lights"), {"address": web.url})
    assert test() == "It took the test" and web.got[-1]["state"] == "test"
    web.status = 404
    with pytest.raises(host.Stopped, match="answered 404"):
        test()


def _feed(*articles):
    when = format_datetime(datetime.now(timezone.utc))
    items = "".join(f"<item><title>{t}</title><link>{u}</link><pubDate>{when}</pubDate><description>{d}</description>"
                    f'<media:thumbnail url="https://example.com/a.jpg"/></item>' for t, u, d in articles)
    return (f'<rss xmlns:media="http://search.yahoo.com/mrss/" version="2.0"><channel><title>The Paper - News</title>{items}'
            "</channel></rss>").encode()


def test_artist_news(db, web, library):
    web.says = _feed(("Halden Vale announce a tour", "https://example.com/1", "Dates."),
                     ("A new “June Reed” video", "https://example.com/2", "Not about her."),
                     ("Something else", "https://example.com/3", "With &lt;b&gt;June Reed&lt;/b&gt; on drums."),
                     ("Not safe", "javascript:alert(1)", ""), ("Haldens", "https://example.com/4", ""))
    plugin = _add(db, "artist-news", feeds=[web.url])
    store.put(db, plugin, {"names": ["Halden Vale", "June Reed"]}, 1)
    [home] = places.rows(db, 1, "home")["sections"]
    assert [(i["title"], i["kind"]) for i in home["items"]] == [("Halden Vale announce a tour", "url"), ("Something else", "url")]
    assert home["items"][0]["subtitle"] == "The Paper · just now" and home["items"][0]["image"]
    [artist] = places.rows(db, 1, "artist", library["june"])["sections"]
    assert [i["title"] for i in artist["items"]] == ["Something else"]
    # a magazine that is down keeps what it had
    web.says = b"nope"
    page = host.call(db, store.get(db, "artist-news"), "tick", [], profile=1, seconds=10)
    assert page == "4 articles"


def test_magazines_say_who_an_article_is_about(db, web, library):
    """also in atom, which has other words for everything"""
    now = datetime.now(timezone.utc).isoformat()
    web.says = f"""<feed xmlns="http://www.w3.org/2005/Atom"><title>Loud - Magazine</title>
      <entry><title>Out of nowhere</title><link rel="self" href="https://example.com/no"/>
        <link rel="alternate" href="https://example.com/5"/><published>{now}</published><category term="june reed"/>
        <content type="html">&lt;img src="https://example.com/p.jpg"&gt; A record.</content></entry>
      <entry><title>Not about anybody</title><link href="https://example.com/6"/><updated>{now}</updated></entry></feed>""".encode()
    _add(db, "artist-news", feeds=[web.url])
    [row] = places.rows(db, 1, "artist", library["june"])["sections"]
    assert [(i["title"], i["url"], i["image"], i["subtitle"]) for i in row["items"]] == [
        ("Out of nowhere", "https://example.com/5", "https://example.com/p.jpg", "Loud · just now")]


@pytest.mark.parametrize("title, name", [
    ("Music News | First For Music News | NME", "NME"), ("RSS: News", "Example"), ("Stereogum", "Stereogum"), ("", "Example")])
def test_the_name_of_a_magazine(title, name):
    assert _module("artist-news")._name(title, "https://www.example.com/feed") == name


def test_album_birthdays(db, library):
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_albums SET year = ? WHERE id = ?", (date.today().year - 25, library["paper"]))
        conn.execute("UPDATE lib2_albums SET year = ? WHERE id = ?", (date.today().year - 3, library["bus"]))
        conn.commit()
    _add(db, "album-birthdays")
    [home] = places.rows(db, 1, "home")["sections"]
    assert [(i["id"], i["subtitle"]) for i in home["items"]] == [(library["paper"], "Halden Vale · 25 years")]
    assert [s["title"] for s in places.page(db, 1, "album-birthdays", "")["sections"]] == ["25 years"]


def test_movie_night(db, films):  # noqa: F811
    from core.player import progress
    _add(db, "movie-night")
    [row] = places.rows(db, 1, "movies")["sections"]
    [button] = row["buttons"]

    def pick(**form):
        return places.act(db, 1, "movie-night", "pick", {"about": button["about"]}, {"genre": "Anything", "good": False, **form})
    where = pick(genre="Comedy")["page"]
    page = places.page(db, 1, "movie-night", where)
    assert page["title"] == "Paper Boats" and "95 min" in page["subtitle"] and page["sections"][0]["items"][0]["id"] == 1
    play, another, _other = page["sections"][0]["buttons"]
    assert places.act(db, 1, "movie-night", "play", {"about": play["about"]}, {})["play"]["items"][0]["item_id"] == "1"
    assert pick(minutes=100)["page"].startswith("1/movie/")
    # the same wish again. there is only one that fits, so it's that one
    assert places.act(db, 1, "movie-night", "again", {"about": another["about"]}, {})["page"] == where
    others = pick()["page"].split("/")[0]
    again = places.act(db, 1, "movie-night", "again", {"about": {"wish": {
        "kind": "movie", "genre": "Anything", "minutes": None, "good": False}, "not": int(others)}}, {})["page"]
    assert {others, again.split("/")[0]} == {"1", "2"}, "never the one that was turned down"
    progress.finish(films.player, 1, "movie", "1", 5700)
    with pytest.raises(host.Stopped, match="Nothing in your library fits"):
        pick(genre="Comedy")


# ── film music ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("album, film, fits", [
    ("Up (Original Motion Picture Soundtrack)", "Up", True), ("Upstairs (Original Soundtrack)", "Up", False),
    ("Heat: Music From the Motion Picture", "Heat", True), ("Heat Wave (Soundtrack)", "Heat", False),
    ("The Score", "The Score", True), ("Paper Boats", "Paper Boats", False),
    ("Harbor (Music from the Television Series)", "Harbor", True), ("Harbor, Vol. 2 (Original Score)", "Harbor", True),
    ("Paper Boats 2 Fast (Original Score)", "Paper Boats", False), ("Anything", "", False)])
def test_whose_music_it_is(album, film, fits):
    assert _module("film-music")._fits(album, film) is fits


def test_film_music_on_both_pages(db, films, library):  # noqa: F811
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_albums SET title = 'Paper Boats (Original Motion Picture Soundtrack)' WHERE id = ?",
                     (library["paper"],))
        conn.commit()
    _add(db, "film-music")
    [movie] = places.rows(db, 1, "movie", 1)["sections"]
    assert [(i["kind"], i["id"]) for i in movie["items"]] == [("album", library["paper"])]
    [album] = places.rows(db, 1, "album", library["paper"])["sections"]
    assert [(i["kind"], i["id"]) for i in album["items"]] == [("movie", 1)]
    assert places.rows(db, 1, "album", library["bus"])["sections"] == []
    out = places.act(db, 1, "film-music", "play", {"kind": "movie", "id": 1}, {})
    assert {i["item_id"] for i in out["play"]["items"]} == {str(library["river"]), str(library["loud"])}


def test_film_music_that_is_not_here(tmp_path, monkeypatch):
    main = _module("film-music")
    asked = []

    class Ctx:
        folder, Stop = str(tmp_path), host.Stopped

        def ask(self, what, **more):
            asked.append((what, more))
            return {"added": 1, "waiting": 1, "here": 0}

    def musicbrainz(what, args):
        asked.append(what)
        if what == "release":
            return {"releases": [{"status": "Official", "media": [{"tracks": [
                {"title": "Boats", "length": 1000, "artist-credit": [{"name": "Ana", "joinphrase": " & "}, {"name": "Bo"}]},
                {"title": "Oars"}]}]}]}
        return {"release-groups": [
            {"id": "g1", "title": "Paper Boats: Original Score", "first-release-date": "2019-05-01", "artist-credit": [{"name": "Ana"}]},
            {"id": "g2", "title": "Paper Boats", "first-release-date": "1988"}, {"id": "g3", "title": "Paper Boats Two (Score)"}]}
    monkeypatch.setattr(main, "_ask", musicbrainz)
    for _ in range(2):
        found = main._elsewhere(Ctx(), "Paper Boats", 2019, "movie")
    assert found == [{"id": "g1", "title": "Paper Boats: Original Score", "artist": "Ana"}]
    assert asked == ["release-group"], "asked once a month"
    said = main.action(Ctx(), "get", found[0], {})
    assert said["message"] == "2 songs asked for, 1 wait for an admin"
    assert [(s["title"], s["artist"]) for s in asked[-1][1]["songs"]] == [("Boats", "Ana & Bo"), ("Oars", "Ana")]
