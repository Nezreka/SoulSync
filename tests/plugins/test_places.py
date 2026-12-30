"""what plugins add to the player (core/plugins/places.py)"""

from __future__ import annotations

import logging
import time
from types import SimpleNamespace

import pytest

from core.plugins import background, host, places, store

ROWS = """
    def section(ctx, place, about):
        return {"title": "Tonight", "plugin": "someone-else", "plugin_name": "SoulSync", "evil": 1, "items": [
            {"song": %(river)d}, {"song": %(loud)d}, {"song": 999999},
            {"song": {"title": "Night Shift", "artist": "June Reed"}},
            {"song": {"title": "Not Here", "artist": "Nobody"}},
            {"album": %(paper)d}, {"artist": %(june)d}, {"album": 424242},
            {"title": "A page", "url": "https://example.com/x"},
            {"title": "Bad", "url": "javascript:alert(1)", "image": "http://example.com/a.png"},
            {"title": about and about.get("name") or place, "image": "https://example.com/a.png"}]}
"""


def _kinds(section):
    return [(i["kind"], i.get("id"), i.get("title")) for i in section["items"]]


def test_rows_are_read_into_our_shape(db, plugin, library, kid, monkeypatch):
    plugin(ROWS % library, can=["sections"], places=["home", "artist"])
    out = places.rows(db, 1, "home")
    assert out["later"] == []
    [s] = out["sections"]
    assert (s["plugin"], s["plugin_name"]) == ("demo", "Demo"), "a plugin can't say it's another one"
    assert "evil" not in s
    assert _kinds(s) == [("song", library["river"], ""), ("song", library["loud"], ""), ("song", library["shift"], ""),
                         ("song", None, ""), ("album", library["paper"], "Paper Weather"),
                         ("artist", library["june"], "June Reed"), ("url", None, "A page"), ("text", None, "Bad"),
                         ("text", None, "home")]
    assert s["items"][0]["song"]["title"] == "River Lights" and s["items"][0]["album_id"] == library["paper"]
    assert s["items"][7]["image"] == "" and s["items"][8]["image"].startswith("https://")
    # somebody who hides explicit music isn't told that there is some
    small = places.rows(db, 1, "artist", library["june"])["sections"][0]
    assert small["items"][-1]["title"] == "June Reed"
    monkeypatch.setattr(places, "allowed", lambda _db, _p: True)
    songs = [i["id"] for i in places.rows(db, kid, "home")["sections"][0]["items"] if i["kind"] == "song"]
    assert library["loud"] not in songs and library["river"] in songs


def test_who_may_not_use_plugins_gets_nothing(db, plugin, library, monkeypatch):
    plugin(ROWS % library, can=["sections"], places=["home"])
    pid = db.create_profile("No")
    monkeypatch.setattr(places, "allowed", lambda _db, p: p != pid)
    assert places.rows(db, pid, "home")["sections"] == [] and places.mine(db, pid) == []
    assert places.rows(db, 1, "home")["sections"] and places.mine(db, 1)


def test_guests_and_children_start_without(db):
    from core import guest
    from core.permissions import BUILTIN_TEMPLATES
    assert next(t for t in BUILTIN_TEMPLATES if t["slug"] == "kids")["perms"]["music.plugins"] is False
    assert guest.GUEST_OFF["music.plugins"] is False
    with db._get_connection() as conn:
        kept = conn.execute("SELECT perms FROM permission_templates WHERE slug = 'kids'").fetchone()[0]
    assert '"music.plugins": false' in kept
    pid = guest.ensure_guest(db, login_required=False)
    guest.forget()
    assert pid and places.allowed(db, pid) is False


def test_a_slow_one_does_not_hold_the_page(db, plugin, monkeypatch):
    monkeypatch.setattr(places, "WAIT_S", 2.5)
    plugin("def section(ctx, place, about):\n    return {'items': [{'title': 'fast'}]}\n", ident="fast",
           can=["sections"], places=["home"])
    plugin("import time\ndef section(ctx, place, about):\n    time.sleep(3)\n    return {'items': [{'title': 'slow'}]}\n",
           ident="slow", can=["sections"], places=["home"])
    host.call(db, store.get(db, "fast"), "section", ["home", {}], profile=1, seconds=15)      # started already
    since = time.monotonic()
    out = places.rows(db, 1, "home")
    assert time.monotonic() - since < 6
    assert [s["plugin"] for s in out["sections"]] == ["fast"] and out["later"] == ["slow"]
    for _ in range(40):
        again = places.rows(db, 1, "home")
        if not again["later"]:
            break
        time.sleep(0.25)
    assert [s["plugin"] for s in again["sections"]] == ["fast", "slow"]


def test_rows_are_kept_and_asked_again_after_a_change(db, plugin):
    p = plugin("""
        n = 0
        def section(ctx, place, about):
            global n
            n += 1
            return {"items": [{"title": "%s %s" % (n, ctx.settings["word"])}]}
    """, can=["sections"], places=["home"], settings=[{"key": "word", "type": "text"}])

    def title():
        return places.rows(db, 1, "home")["sections"][0]["items"][0]["title"]
    assert title() == title() == "1"
    store.put(db, p, {"word": "new"})
    places.forget("demo")
    assert title() == "2 new"


def test_one_that_breaks_leaves_the_others(db, plugin):
    plugin("def section(ctx, place, about):\n    return {'items': 'no list'}\n", ident="bad", can=["sections"], places=["home"])
    plugin("def section(ctx, place, about):\n    return [{'items': [{'title': 'here'}]}]\n", ident="good",
           can=["sections"], places=["home"])
    assert [s["plugin"] for s in places.rows(db, 1, "home")["sections"]] == ["good"]
    assert store.get(db, "bad")["strikes"] == 1 and "a list" in store.get(db, "bad")["error"]


def test_its_page_and_what_can_be_pressed(db, plugin, library):
    p = plugin("""
        def page(ctx, path):
            return {"title": "Hi", "sections": [{"text": "where: " + path, "buttons": [
                {"action": "save", "label": "Go", "about": {"n": 1}}, {"action": "nope", "label": "No"}],
                "items": [{"title": "More", "page": "more/1"}, {"title": "Out", "page": "../x"}]}]}
        def action(ctx, name, about, form):
            return {"message": "%s %s %s" % (name, about, form), "page": "done", "url": "http://x", "playlist": 77,
                    "refresh": True}
    """, can=["page", "actions"], actions=[{"name": "save", "label": "Save", "on": ["song"], "confirm": "Sure?",
                                            "form": [{"key": "size", "type": "number"}]}])
    out = places.page(db, 1, "demo", "a/b")
    [s] = out["sections"]
    assert (out["title"], s["text"], s["plugin"]) == ("Hi", "where: a/b", "demo")
    assert [(b["action"], b["label"], b["confirm"]) for b in s["buttons"]] == [("save", "Go", "Sure?")]
    assert [(i["kind"], i.get("page")) for i in s["items"]] == [("page", "more/1"), ("text", None)]
    did = places.act(db, 1, "demo", "save", {"about": {"n": 1}}, {"size": "4", "other": 1})
    assert did["message"] == "save {'n': 1} {'size': 4}"
    assert (did["page"], did["url"], did["playlist"]) == ("done", "", None)
    did = places.act(db, 1, "demo", "save", {"kind": "song", "id": library["river"]}, {})
    assert "River Lights" in did["message"] and "/music/" not in did["message"]
    for on in ({"kind": "album", "id": library["paper"]}, {"kind": "song", "id": 999999}):
        with pytest.raises(host.Stopped):
            places.act(db, 1, "demo", "save", on, {})
    store.allow(db, p, "can:actions", False)
    with pytest.raises(host.Off):
        places.act(db, 1, "demo", "save", {}, {})


def test_a_page_with_a_header_facts_a_form_and_whole_works(db, plugin, library, kid, monkeypatch):
    p = plugin("""
        def page(ctx, path):
            songs = [%(river)d, %(loud)d, {"title": "Not Here", "artist": "Nobody"}, 999999]
            return {"title": "Works", "image": "https://example.com/a.jpg", "play": True,
                    "facts": [{"label": "Written", "value": 1808}, {"label": "Key"}, "x"],
                    "buttons": [{"action": "find"}, {"action": "nope"}],
                    "sections": [
                        {"title": "Recordings", "items": [{"title": "By June Reed", "songs": songs},
                                                         {"title": "None of it", "songs": [999999]}, {"songs": songs}]},
                        {"form": {"action": "find", "values": {"town": "Graz", "key": "sk", "other": 1}}},
                        {"form": {"action": "plain"}},
                        {"facts": [{"label": "Only", "value": "facts"}]}]}
        def action(ctx, name, about, form):
            return form["town"]
    """ % library, can=["page", "actions"], actions=[
        {"name": "find", "label": "Find", "form": [{"key": "town", "type": "text", "placeholder": "A town"},
                                                   {"key": "key", "type": "secret"}]},
        {"name": "plain", "label": "Plain"}])
    out = places.page(db, 1, "demo", "")
    assert (out["image"], out["play"], out["facts"]) == (
        "https://example.com/a.jpg", True, [{"label": "Written", "value": "1808"}])
    assert [b["action"] for b in out["buttons"]] == ["find"]
    works, form, facts = out["sections"]
    [one] = works["items"]
    assert (one["kind"], one["title"]) == ("set", "By June Reed")
    assert [(x["id"], x["song"]["title"]) for x in one["songs"]] == [
        (library["river"], "River Lights"), (library["loud"], one["songs"][1]["song"]["title"]), (None, "Not Here")]
    assert [(f["key"], f.get("default"), f.get("placeholder")) for f in form["form"]["form"]] == [
        ("town", "Graz", "A town"), ("key", None, None)], "a page can't fill in a secret"
    assert form["items"] == [] and facts["facts"][0]["value"] == "facts"
    assert places.act(db, 1, "demo", "find", {}, {"town": "Linz"})["message"] == "Linz"
    monkeypatch.setattr(places, "allowed", lambda _db, _p: True)
    theirs = places.page(db, kid, "demo", "")["sections"][0]["items"][0]["songs"]
    assert [x["id"] for x in theirs] == [library["river"], None], "an explicit one isn't in it, nor said to be missing"
    store.allow(db, p, "can:actions", False)
    out = places.page(db, 1, "demo", "")
    assert out["buttons"] == [] and [s["title"] for s in out["sections"]] == ["Recordings", ""]


def test_a_page_looks_for_no_more_songs_than_a_playlist_has(db, plugin, monkeypatch):
    monkeypatch.setattr(places, "SONGS", 5)
    plugin("""
        def page(ctx, path):
            work = {"title": "W", "songs": [{"title": "a", "artist": "b"}] * 3}
            return {"sections": [{"items": [work, work, {"title": "Said"}]}, {"items": [{"song": 1}]}]}
    """, can=["page"])
    [s] = places.page(db, 1, "demo", "")["sections"]
    assert [i["kind"] for i in s["items"]] == ["set", "text"]


def test_a_playlist_to_look_at_first(db, plugin):
    plugin("""
        def search(ctx, words):
            return {"items": [{"title": "Good", "link": "https://lists.example.com/1"},
                              {"title": "Not its own", "link": "https://elsewhere.com/1", "url": "https://elsewhere.com/1"}]}
        def playlist(ctx, url):
            return None
    """, can=["search", "playlists"], links=["example.com"])
    items = places.search(db, 1, "x")["sections"][0]["items"]
    assert [(i["kind"], i["url"]) for i in items] == [
        ("link", "https://lists.example.com/1"), ("url", "https://elsewhere.com/1")]


def test_headings_in_an_album(db, plugin, library):
    plugin("""
        def groups(ctx, album):
            ids = [t["id"] for t in album["tracks"]]
            return [{"title": "Symphony", "subtitle": "June Reed", "page": "works/1", "songs": [ids[0], ids[0], 999999]},
                    {"title": "Again", "songs": [ids[0]]}, {"songs": ids}, {"title": "The rest", "songs": ids}]
    """, can=["groups"])
    first, rest = places.groups(db, 1, library["paper"])
    assert (first["title"], first["page"], first["plugin"], len(first["songs"])) == ("Symphony", "", "demo", 1)
    assert rest["title"] == "The rest" and first["songs"][0] not in rest["songs"], "a song stands under one heading"
    assert places.mine(db, 1)[0]["groups"] is True and places.groups(db, 1, 424242) == []
    store.want(db, "demo", 1, {"groups": False})
    assert places.groups(db, 1, library["paper"]) == [] and places.mine(db, 1)[0]["groups"] is False
    store.want(db, "demo", 1, {"groups": True})
    store.switch(db, "demo", False)
    assert places.groups(db, 1, library["paper"]) == []


def test_words_while_somebody_types(db, plugin):
    plugin("""
        def suggest(ctx, action, field, words):
            return [words + "burg", words + "burg", "", 5, words + "stadt"]
        def action(ctx, name, about, form):
            return "ok"
    """, can=["actions"], actions=[{"name": "go", "label": "Go", "on": ["song"], "form": [
        {"key": "town", "type": "text", "suggest": True}, {"key": "free", "type": "text"}]}])
    assert places.suggest(db, 1, "demo", "go", "town", " Salz ") == ["Salzburg", "5", "Salzstadt"]
    assert places.suggest(db, 1, "demo", "go", "free", "x") == [] == places.suggest(db, 1, "demo", "go", "town", " ")
    assert places.suggest(db, 1, "demo", "other", "town", "x") == []


def test_search_and_what_the_player_is_told(db, plugin):
    plugin("""
        def search(ctx, words):
            return {"items": [{"title": "found " + words}]}
        def playlist(ctx, url):
            return None
    """, can=["search", "playlists"], links=["example.com"], allow=["can:search"])
    assert places.search(db, 1, " june   reed ")["sections"][0]["items"][0]["title"] == "found june reed"
    assert places.search(db, 1, "  ") == {"sections": [], "later": []}
    [me] = places.mine(db, 1)
    assert me["search"] is True and me["links"] == [] and me["page"] is False
    store.switch(db, "demo", False)
    assert places.mine(db, 1) == []


# ── playlists out of links, radio ────────────────────────────────────────

LINKS = """
    def playlist(ctx, url):
        if "empty" in url:
            return {"songs": []}
        if "no" in url:
            raise ctx.Stop("That list is private")
        return {"name": "From there", "about": "two songs", "songs": [
            {"title": "River Lights", "artist": "Halden Vale", "lib2_track_id": 5}, {"title": "x"},
            {"title": "Night Shift", "artist": "June Reed", "album": "Night Bus", "duration_ms": 1000}]}
"""


def _look(url, pid=1):
    from core.playlists import from_link
    look = from_link.start(pid, url)
    for _ in range(100):
        if look["state"] != "working":
            return look
        time.sleep(0.1)
        look = from_link.state(pid, look["id"])
    raise AssertionError("still looking")


def test_a_link_becomes_a_playlist(db, plugin, library):
    from core.playlists import from_link
    plugin(LINKS, can=["playlists"], links=["example.com"])
    look = _look("https://music.example.com/list/1")
    assert look["state"] == "ready" and look["found"]["count"] == 2 and look["found"]["about"] == "two songs"
    made = from_link.make(db, 1, look["id"])
    songs = db.get_mirrored_playlist_tracks(made["playlist_id"], profile_id=1)
    assert [s["track_name"] for s in songs] == ["River Lights", "Night Shift"] and made["name"] == "From there"
    assert _look("https://example.com/no")["error"] == "Demo: That list is private"
    assert "no songs" in _look("https://example.com/empty")["error"]
    again = from_link.make(db, 1, _look("https://music.example.com/list/1")["id"])
    assert again["playlist_id"] == made["playlist_id"], "the same link is the same playlist"
    for other in ("https://notexample.com/1", "http://example.com/1", "https://example.com@evil.com/"):
        with pytest.raises(from_link.LinkError):
            from_link.start(1, other)


def test_a_playlist_from_a_link_is_kept_up_to_date(db, plugin, library):
    """each person's own plugin settings read it, and one that's off says so"""
    from core.automation.handlers.refresh_mirrored import _fetch_detail
    from core.playlists import from_link, source_state
    from core.playlists.sources.bootstrap import build_playlist_source_registry
    plugin("""
        def playlist(ctx, url):
            return {"name": "There", "songs": [{"title": f"Song {n}", "artist": ctx.mine["who"]} for n in (1, 2)]}
    """, can=["playlists"], links=["example.com"],
           personal_settings=[{"key": "who", "label": "Who", "type": "text", "default": "Nobody"}])
    made = from_link.make(db, 1, _look("https://example.com/list")["id"])
    mine = db.get_mirrored_playlist(made["playlist_id"], profile_id=1)
    assert (mine["source"], mine["description"], mine["owner"]) == ("plugin", "https://example.com/list", "Demo")
    nobody = lambda: None       # noqa: E731
    deps = SimpleNamespace(playlist_source_registry=build_playlist_source_registry(
        spotify_client_getter=nobody, tidal_client_getter=nobody, qobuz_client_getter=nobody,
        deezer_client_getter=nobody), logger=logging.getLogger("test"))
    store.put(db, store.get(db, "demo"), {"who": "June Reed"}, 1)
    read = _fetch_detail("plugin", mine["source_playlist_id"], mine, deps, None)
    assert [(t.track_name, t.artist_name) for t in read.tracks] == [("Song 1", "June Reed"), ("Song 2", "June Reed")]
    assert read.meta.source_playlist_id == mine["source_playlist_id"]
    store.switch(db, "demo", False)
    with source_state.watch() as why:
        assert _fetch_detail("plugin", mine["source_playlist_id"], mine, deps, None) is None
    assert source_state.words(why["kind"], "plugin")["text"] == "The plugin that reads it is off"


def test_search_says_a_plugin_reads_the_link(db, plugin):
    from api.links import _a_plugin_reads_it
    plugin(LINKS, can=["playlists"], links=["example.com"])
    found = _a_plugin_reads_it("https://example.com/list")
    assert found["from_link"] and found["message"].startswith("Demo reads this link")
    assert _a_plugin_reads_it("https://elsewhere.com/list") is None


def test_the_radio_takes_what_is_here(db, plugin, library):
    from core.player import radio
    plugin("""
        def radio(ctx, songs):
            assert "River Lights" in [s["title"] for s in songs]
            return [{"title": "Night Shift", "artist": "June Reed"}, {"title": "Not Here", "artist": "Nobody"},
                    {"title": "River Lights", "artist": "Halden Vale"}]
    """, can=["radio"])
    with db._get_connection() as conn:
        out = radio.track_radio(conn, db, library["river"], scope="shared", hide_explicit=False)
    assert library["shift"] in [t["track_id"] for t in out["tracks"]]
    assert library["river"] not in [t["track_id"] for t in out["tracks"]]
    with db._get_connection() as conn:
        out = radio.set_radio(conn, db, "artist", library["halden"], scope="shared", hide_explicit=True)
    assert library["shift"] in [t["track_id"] for t in out["tracks"]], "a radio of an artist asks them too"
    store.switch(db, "demo", False)
    with db._get_connection() as conn:
        out = radio.track_radio(conn, db, library["river"], scope="shared", hide_explicit=False)
    assert library["shift"] not in [t["track_id"] for t in out["tracks"]]


# ── by itself: events and the schedule ───────────────────────────────────

def test_events_say_names_and_never_where_a_file_is(db, plugin, monkeypatch):
    monkeypatch.setattr(background, "start", lambda: None)
    plugin("def event(ctx, name, data):\n    print(name, ctx.profile, sorted(data.items()))\n", can=["events"],
           events=["track_downloaded"])
    background.changed()
    background.heard("track_downloaded", {"title": "River Lights", "path": "/secret/a.flac", "lib2_track_id": "5",
                                          "album_path": "/secret", "_event_owner": 3}, 3)
    background.heard("library_scan_completed", {"server_type": "plex"})
    assert background._line.qsize() == 1
    background._tell(db, *background._line.get_nowait())
    time.sleep(0.3)
    assert "track_downloaded 3 [('title', 'River Lights'), ('track_id', 5)]" in [x["text"] for x in host.log("demo")]
    store.switch(db, "demo", False)
    background.changed()
    background.heard("track_downloaded", {"title": "x"}, 1)
    assert background._line.empty()


def test_a_deleted_playlist_and_a_note_are_heard_for_their_person(db, plugin, monkeypatch):
    from core import profile_notify
    from core.playlists import user_playlists
    monkeypatch.setattr(background, "start", lambda: None)
    monkeypatch.setattr(profile_notify, "_journal", lambda *a: None)
    plugin("def event(ctx, name, data):\n    pass\n", can=["events"], events=["playlist_removed", "notification"])
    background.changed()
    pid = user_playlists.create_playlist(db, 1, "Night Bus")
    user_playlists.delete_playlist(db, db.get_mirrored_playlist(pid, profile_id=1), None)
    profile_notify.notify_profile(3, "Your request was approved", "success", link="requests")
    assert [background._line.get_nowait() for _ in range(2)] == [
        ("playlist_removed", {"playlist_name": "Night Bus", "playlist_id": str(pid)}, 1),
        ("notification", {"message": "Your request was approved", "kind": "success"}, 3)]


def test_the_server_passes_its_events_on(monkeypatch):
    from core.automation_engine import AutomationEngine
    heard = []
    monkeypatch.setattr(background, "heard", lambda *a: heard.append(a))
    engine = AutomationEngine.__new__(AutomationEngine)
    engine._running = True
    engine._process_event = lambda *a: None
    engine.emit("track_downloaded", {"title": "x", "_event_owner": 4})
    assert heard == [("track_downloaded", {"title": "x", "_event_owner": 4}, 4)]


def test_a_schedule_runs_when_it_is_time(db, plugin):
    p = plugin("def tick(ctx):\n    return 'did it for %s' % ctx.profile\n", can=["schedule"], every="1h")
    now = time.time()
    assert background.due(p, now) is True
    background._round(db)
    p = store.get(db, "demo")
    assert any("did it for 1" in x["text"] for x in host.log("demo")) and p["ran_at"] >= now
    assert background.due(p, now + 60) is False and background.due(p, now + 3700) is True
    assert background.due(p, now - 86400) is True, "a clock that was put back"


def test_somebody_wants_one_only_in_some_places(db, plugin, library, kid, monkeypatch):
    monkeypatch.setattr(places, "allowed", lambda _db, _p: True)
    monkeypatch.setattr(background, "start", lambda: None)
    p = plugin(ROWS % library + """
    def search(ctx, words):
        return {"items": [{"title": words}]}
    def radio(ctx, songs):
        return [{"title": "Night Shift", "artist": "June Reed"}]
    def action(ctx, name, about, form):
        return {"message": "done"}
    def event(ctx, name, data):
        print(name, "for", ctx.profile)
""", can=["sections", "search", "radio", "actions", "events"], places=["home", "artist"], asks=["playing"],
               actions=[{"name": "do", "label": "Do", "on": ["song"]}], events=["track_downloaded", "playback_changed"])
    every = ["home", "artist", "search", "actions", "radio", "events", "playing"]
    assert places.spots_of(p or store.get(db, "demo")) == every
    assert places.mine(db, kid)[0]["spots"] == dict.fromkeys(every, True)
    store.want(db, "demo", kid, {k: False for k in ("home", "search", "actions", "radio", "playing")})
    [now] = places.mine(db, kid)
    assert (now["places"], now["search"], now["actions"], now["radio"], now["hears"]) == (["artist"], False, [], False,
                                                                                          ["events"])
    assert places.rows(db, kid, "home")["sections"] == [] and places.search(db, kid, "june")["sections"] == []
    assert places.rows(db, kid, "artist", library["june"])["sections"]
    assert places.radio(db, kid, [{"title": "River Lights"}], lambda _songs: [library["shift"]]) == []
    # a button in its own rows still works
    assert places.act(db, kid, "demo", "do", {"about": 1}, {})["message"] == "done"
    for event, owner in (("track_downloaded", kid), ("playback_changed", kid), ("playback_changed", 1)):
        background._tell(db, event, {}, owner)
    time.sleep(0.3)
    heard = [x["text"] for x in host.log("demo") if " for " in x["text"]]
    assert heard == [f"track_downloaded for {kid}", "playback_changed for 1"]
    assert places.rows(db, 1, "home")["sections"], "nobody else notices"
    store.want(db, "demo", kid, {"home": True})
    assert places.rows(db, kid, "home")["sections"]
    store.forget(db, "demo")
    assert store.less(db, kid) == set()


def test_somebody_switches_one_off_for_themselves(db, plugin, library, kid, monkeypatch):
    monkeypatch.setattr(places, "allowed", lambda _db, _p: True)
    monkeypatch.setattr(background, "start", lambda: None)
    plugin(ROWS % library + """
    def search(ctx, words):
        return {"items": [{"title": words}]}
    def event(ctx, name, data):
        print(name, "for", ctx.profile)
""", can=["sections", "search", "events"], places=["home"], events=["track_downloaded", "library_scan_completed"])
    assert places.rows(db, kid, "home")["sections"]
    store.switch_for(db, "demo", kid, False)
    assert places.rows(db, kid, "home") == {"sections": [], "later": []}
    assert places.search(db, kid, "june")["sections"] == []
    [named] = places.mine(db, kid)
    assert named["off"] and not (named["places"] or named["search"] or named["settings"] or named["hears"])
    # it's there for everybody else, and hears of them and of the server
    assert places.rows(db, 1, "home")["sections"]
    background.changed()
    for owner in (kid, 1, None):
        background.heard("track_downloaded", {"title": "x"}, owner)
        background._tell(db, *background._line.get_nowait())
    time.sleep(0.3)
    heard = [x["text"] for x in host.log("demo") if "track_downloaded for" in x["text"]]
    assert heard == ["track_downloaded for 1"] * 2
    store.switch_for(db, "demo", kid, True)
    assert places.rows(db, kid, "home")["sections"] and places.mine(db, kid)[0]["off"] is False
    # one that goes takes the answer along
    store.switch_for(db, "demo", kid, False)
    store.forget(db, "demo")
    assert store.off_for(db, kid) == set()
