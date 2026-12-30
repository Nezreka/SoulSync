"""plugins that hear what is played, and drive players (core/plugins/players.py)"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.plugins import background, host, players, store
from core.plugins import manifest as M

HEARS = """
    import json
    def event(ctx, name, about):
        with open(ctx.folder + "/heard.json", "a") as f:
            f.write(json.dumps([name, about, ctx.profile]) + "\\n")
    def section(ctx, place, about):
        return {"title": "Now", "items": [{"title": json.dumps(ctx.ask("playing.now"))}]}
"""


@pytest.fixture
def ears(db, plugin, monkeypatch):
    from core.player import browsers, presence, remote
    monkeypatch.setattr("core.personalized.listening_privacy.private_context", lambda *_a: False)
    for one in (players, browsers, remote):
        one._reset_for_tests()
    presence._sessions.clear()
    plugin(HEARS, can=["events", "sections"], places=["home"], asks=["playing"], events=["playback_changed", "played"])

    def heard():
        while not background._live.empty():
            background._hear_one(db, 0.1)
        kept = Path(store.data_folder("demo")) / "heard.json"
        out = [json.loads(line) for line in kept.read_text().splitlines()] if kept.exists() else []
        if kept.exists():
            kept.unlink()
        return out
    yield heard
    presence._sessions.clear()


def _beat(db, session="tab1", *, profile=1, item="7", kind="track", playing=True, position=5.0, remote=False, **more):
    from core.player import browsers, presence
    body = {"session": session, "item_type": kind, "item_id": item, "position": position, "duration": 200,
            "playing": playing, "meta": {"title": "River Lights", "subtitle": "Halden Vale", "parent_title": "Paper Weather"},
            "client": {"device": "Firefox", "platform": "Linux"}, **more}
    if remote:
        body["remote"] = {"key": "k", "volume": 60, "muted": False}
    s = presence.beat(profile, body)
    players.beat(db, s)
    if remote:
        browsers.beat(profile, body)
    return s


def test_it_hears_start_pause_resume_and_stop_once_each(db, ears):
    _beat(db, playing=False)
    assert ears() == [], "opened, and not started yet"
    states = []
    for playing in (True, True, False, False, True):
        _beat(db, playing=playing)
        states += [a["state"] for _, a, _ in ears()]
    players.stopped(db, 1, "tab1")
    [[name, about, who]] = ears()
    assert states == ["started", "paused", "resumed"]
    assert (name, who, about["state"], about["playing"]) == ("playback_changed", 1, "stopped", False)
    assert (about["kind"], about["id"], about["artist"], about["album"]) == ("song", 7, "Halden Vale", "Paper Weather")
    assert about["player"] == "Firefox on Linux" and about["duration_s"] == 200


def test_skipping_through_songs_tells_where_it_ended_up(db, ears):
    for n in range(5):
        _beat(db, item=str(n + 1))
    assert [a["id"] for _, a, _ in ears()] == [5]


def test_a_player_that_went_without_a_word_has_stopped(db, ears):
    from core.player import presence
    _beat(db)
    ears()
    presence._sessions.clear()
    players.sweep(db)
    assert [a["state"] for _, a, _ in ears()] == ["stopped"] and not players.known()


def test_nobody_hears_what_is_private(db, ears, monkeypatch):
    monkeypatch.setattr("core.personalized.listening_privacy.in_private_session", lambda _db, p: p == 1)
    _beat(db)
    players.played(db, 1, "movie", 3, {"title": "Sintel"})
    assert ears() == []


def test_nobody_hears_a_playlist_that_stays_out_of_the_history(db, ears, monkeypatch):
    asked = []
    monkeypatch.setattr("core.personalized.listening_privacy.private_context",
                        lambda _db, who, where: asked.append((who, where)) or bool(where))
    _beat(db, context={"kind": "playlist", "id": 5})
    assert ears() == [] and asked[0][0] == 1 and "5" in str(asked[0][1])
    _beat(db, "tab2")
    assert len(ears()) == 1


def test_nobody_hears_a_guest(db, ears, monkeypatch):
    monkeypatch.setattr("core.guest.is_guest", lambda who, *_a: who == 1)
    _beat(db)
    assert ears() == []


def test_who_switched_it_off_is_not_heard(db, ears):
    pid = db.create_profile("Ana")
    store.switch_for(db, "demo", pid, False)
    _beat(db, profile=pid)
    assert ears() == []
    _beat(db, "tab2")
    assert len(ears()) == 1


def test_without_the_admins_yes_it_hears_nothing(db, ears):
    store.allow(db, store.get(db, "demo"), "asks:playing", False)
    background.changed()
    assert not background.wanted("playback_changed")
    _beat(db)
    assert ears() == [] and background._live.empty()


def test_what_was_watched_or_heard(db, ears):
    players.played(db, 1, "episode", "12", {"title": "Pilot", "subtitle": "S1 E1", "parent_id": "4", "parent_title": "Harbor"})
    [[name, about, _]] = ears()
    assert name == "played" and about == {
        "kind": "episode", "id": 12, "title": "Pilot", "subtitle": "S1 E1", "of": "Harbor", "show_id": 4}


def test_a_logged_song_is_told(db, ears):
    from core.playback.record_play import record_play
    record_play(db, 1, {"id": "plex-1", "lib2_track_id": 7, "title": "River Lights", "artist": "Halden Vale",
                        "duration_seconds": 200}, played_at="2026-12-29 20:00:00", duration_ms=200000)
    [[name, about, _]] = ears()
    assert name == "played" and (about["id"], about["title"]) == (7, "River Lights")


def test_the_manifest_has_to_say_it_is_about_people():
    raw = {"id": "demo", "name": "D", "version": "1.0.0", "can": ["events"], "events": ["played"]}
    with pytest.raises(M.ManifestError, match="'asks' needs 'playing'"):
        M.read(raw)
    assert M.read({**raw, "asks": ["playing"]})["events"] == ["played"]


# ── driving ──────────────────────────────────────────────────────────────

DRIVES = """
    def action(ctx, name, what, form):
        return {"message": str(ctx.ask("players.do", **what))}
    def page(ctx, path):
        return {"sections": [{"text": str(ctx.ask("players.all"))}]}
"""


@pytest.fixture
def wheel(db, ears, plugin):
    from core.plugins import places
    plugin(DRIVES, ident="wheel", can=["actions", "page"], asks=["players", "library"],
           actions=[{"name": "go", "label": "Go"}])

    def go(profile=1, **what):
        return places.act(db, profile, "wheel", "go", {"about": what}, {})["message"]
    return go


def test_it_drives_the_browser_that_plays(db, wheel, library):
    from core.player import browsers
    _beat(db, remote=True)
    assert "Firefox on Linux" in wheel(do="pause")
    wheel(do="volume", percent=30, player="browser:tab1")
    wheel(do="seek", seconds=90)
    wheel(do="put", how="next", items=[{"song": library["river"]}, {"song": {"title": "Night Shift", "artist": "June Reed"}},
                                       {"song": 999999}, {"song": [1]}, {"movie": "x"}])
    pause, volume, seek, put = browsers.orders(1, "tab1")
    assert (pause["action"], volume["args"], seek["args"]) == ("pause", {"percent": 30}, {"ms": 90000})
    assert put["args"]["how"] == "next"
    assert [(i["item_id"], i["meta"]["title"]) for i in put["args"]["items"]] == [
        (str(library["river"]), "River Lights"), (str(library["shift"]), "Night Shift")]


def test_nobody_drives_somebody_elses_player(db, wheel):
    pid = db.create_profile("Ana")
    _beat(db, profile=pid, remote=True)
    with pytest.raises(host.Stopped, match="Nothing is playing"):
        wheel(do="pause")
    with pytest.raises(host.Stopped, match="isn't there"):
        wheel(do="pause", player="browser:tab1")


def test_a_browser_that_takes_no_orders_is_only_seen(db, wheel):
    _beat(db)
    with pytest.raises(host.Stopped, match="can't do that"):
        wheel(do="pause", player="browser:tab1")


def test_a_tv_gets_one_after_the_other(db, wheel, library):
    from core.player import remote
    remote.wait("9", 0)
    _beat(db, "tv", device_id=None)
    from core.player import presence
    s = presence._sessions[(1, "tv")]
    s.device_id = "9"
    wheel(do="put", items=[{"song": library["river"]}, {"song": library["shift"]}])
    sent = remote.take("9")
    assert [c["action"] for c in sent] == ["play_item", "enqueue"]
    assert sent[0]["args"]["title"] == "River Lights" and sent[0]["args"]["item_type"] == "track"


@pytest.mark.parametrize("what, words", [({"do": "explode"}, "do has to be"), ({"do": "seek", "seconds": "x"}, "seconds"),
                                         ({"do": "put", "items": []}, "items has to be"),
                                         ({"do": "put", "items": [{"song": 5}], "how": "later"}, "how has to be")])
def test_what_makes_no_sense_is_said(db, wheel, what, words):
    _beat(db, remote=True)
    with pytest.raises(host.Stopped, match=words):
        wheel(**what)
