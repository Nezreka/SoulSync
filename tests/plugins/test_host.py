"""a plugin in a process of its own (core/plugins/host.py, runner.py)"""

from __future__ import annotations

import os
import threading
import time

import pytest

from core.plugins import asks, host, store


def _call(db, plugin, do="page", args=("",), profile=1, seconds=15.0, **more):
    return host.call(db, store.get(db, plugin["id"]), do, list(args), profile=profile, seconds=seconds, **more)


def test_it_answers_and_print_goes_to_its_log(db, plugin):
    p = plugin("""
        import sys
        def page(ctx, path):
            print("printed", path)
            sys.stdout.write("and written\\n")
            return {"path": path, "profile": ctx.profile}
    """)
    assert _call(db, p, args=["a/b"]) == {"path": "a/b", "profile": 1}
    time.sleep(0.3)
    said = [line["text"] for line in host.log("demo")]
    assert "printed a/b" in said and "and written" in said


def test_it_sees_nothing_of_the_server(db, plugin, monkeypatch):
    monkeypatch.setenv("SOULSYNC_SECRET_FOR_TEST", "s3cret")
    p = plugin("""
        import os, sys
        def page(ctx, path):
            try:
                import core.settings
                found = "yes"
            except ImportError:
                found = "no"
            try:
                import manifest         # lies next to runner.py
                found = "yes"
            except ImportError:
                pass
            return {"env": "s3cret" in str(dict(os.environ)), "core": found, "here": os.getcwd(), "path": sys.path}
    """)
    got = _call(db, p)
    assert got["env"] is False and got["core"] == "no"
    assert os.path.realpath(got["here"]) == os.path.realpath(str(store.data_folder("demo")))
    repo = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    assert repo not in [os.path.realpath(x) for x in got["path"] if x]


@pytest.mark.parametrize("body, words", [
    ("raise ValueError('oh no')", "ValueError: oh no"),
    ("import os; os._exit(3)", "crashed"),
    ("import sys; sys.exit(1)", "SystemExit"),
    ("return 'x' * 5_000_000", "too big"),
    ("return {1, 2}", "not JSON serializable"),
])
def test_what_breaks_is_said_and_three_times_is_off(db, plugin, body, words):
    p = plugin(f"def page(ctx, path):\n    {body}\n")
    for n in range(3):
        with pytest.raises(host.Broken, match=words):
            _call(db, p)
        assert store.get(db, "demo")["is_on"] is (n < 2)
    with pytest.raises(host.Off):
        _call(db, p)


def test_a_hung_one_is_ended_in_time(db, plugin):
    p = plugin("""
        import time
        def page(ctx, path):
            time.sleep(60)
    """)
    since = time.monotonic()
    with pytest.raises(host.Broken, match="too long"):
        _call(db, p, seconds=1.5)
    assert time.monotonic() - since < 25 and host.running() == ["demo"]
    assert host._PROCESSES[("demo", host.QUICK)]._proc is None


def test_one_that_works_again_starts_from_zero(db, plugin):
    p = plugin("""
        def page(ctx, path):
            if path == "bad":
                raise ValueError("no")
            return path
    """)
    for _ in range(2):
        with pytest.raises(host.Broken):
            _call(db, p, args=["bad"])
    assert store.get(db, "demo")["strikes"] == 2
    assert _call(db, p, args=["good"]) == "good"
    now = store.get(db, "demo")
    assert now["strikes"] == 0 and now["error"] is None


def test_saying_no_is_not_breaking(db, plugin):
    p = plugin("""
        def page(ctx, path):
            raise ctx.Stop("Sign in first")
    """)
    for _ in range(4):
        with pytest.raises(host.Stopped, match="Sign in first"):
            _call(db, p)
    assert store.get(db, "demo")["is_on"] is True


def test_a_download_does_not_hold_its_rows(db, plugin):
    p = plugin("""
        import time
        def page(ctx, path):
            return "quick"
        def download(ctx, song, folder):
            time.sleep(4)
    """)
    slow = threading.Thread(target=lambda: _call(db, p, "download", [{}, ""], lane=host.LONG))
    slow.start()
    time.sleep(0.5)
    since = time.monotonic()
    assert _call(db, p) == "quick" and time.monotonic() - since < 3
    slow.join()


def test_switched_off_while_it_works(db, plugin):
    p = plugin("""
        import time
        def page(ctx, path):
            time.sleep(30)
    """)
    said = []

    def ask():
        try:
            _call(db, p, seconds=30)
        except host.Stopped as exc:
            said.append(str(exc))
    t = threading.Thread(target=ask)
    t.start()
    time.sleep(1.5)
    store.switch(db, "demo", False)
    host.stop("demo")
    t.join(10)
    assert said == ["Plugins were switched off"] and store.get(db, "demo")["strikes"] == 0


def test_a_new_version_runs_at_once(db, plugin):
    plugin("def page(ctx, path):\n    return 1\n")
    assert _call(db, {"id": "demo"}) == 1
    plugin("def page(ctx, path):\n    return 2\n", version="1.1.0")
    assert _call(db, {"id": "demo"}) == 2


def test_one_that_changed_never_answers_with_its_old_code(db, plugin):
    p = plugin("def page(ctx, path):\n    return 1\n")
    assert _call(db, p) == 1
    (store.folder("demo") / "main.py").write_text("def page(ctx, path):\n    return 2\n", encoding="utf-8")
    with db._get_connection() as conn:
        conn.execute("UPDATE plugins SET changed_at = changed_at + 1")
        conn.commit()
    assert _call(db, {"id": "demo"}) == 2


def test_safe_mode_starts_nothing(db, plugin, monkeypatch):
    p = plugin("def page(ctx, path):\n    return 1\n")
    monkeypatch.setattr(host, "safe_mode", lambda: True)
    with pytest.raises(host.Off):
        _call(db, p)
    assert host.running() == []


def test_an_answer_nobody_asked_for_is_not_taken(db, plugin):
    p = plugin('''
        import os
        def page(ctx, path):
            for fd in range(3, 12):
                try:
                    os.write(fd, b'{"id": "made-up", "ok": true, "result": "fake"}\\n')
                except OSError:
                    pass
            return "real"
    ''')
    with pytest.raises(host.Broken, match="nobody asked"):
        _call(db, p)


def test_idle_ones_end(db, plugin, monkeypatch):
    p = plugin("def page(ctx, path):\n    return 1\n")
    assert _call(db, p) == 1
    proc = host._PROCESSES[("demo", host.QUICK)]._proc
    monkeypatch.setattr(host, "IDLE_S", 0.0)
    host._reap()
    assert host.running() == [] and proc.poll() is not None
    assert _call(db, p) == 1


def test_settings_reach_it_and_a_secret_never_leaves(db, plugin):
    p = plugin("def page(ctx, path):\n    return [ctx.settings, ctx.mine]\n",
               settings=[{"key": "token", "type": "secret"}, {"key": "size", "type": "number", "default": 5}],
               personal_settings=[{"key": "name", "type": "text"}])
    store.put(db, p, {"token": "abc123", "size": "7", "other": 1})
    store.put(db, p, {"name": "June"}, 1)
    assert _call(db, p) == [{"token": "abc123", "size": 7}, {"name": "June"}]
    shown = store.shown(db, p)
    assert shown[0]["is_set"] is True and "abc123" not in str(shown)
    with db._get_connection() as conn:
        assert "abc123" not in str([tuple(r) for r in conn.execute("SELECT * FROM plugin_settings")])
    store.put(db, p, {"token": ""})
    assert _call(db, p)[0]["token"] == ""


# ── asking the server something ──────────────────────────────────────────

ASK = """
    def page(ctx, path):
        import json
        name, args = json.loads(path)
        return ctx.ask(name, **args)
"""


def _ask(db, p, what, /, profile=1, **args):
    import json
    return _call(db, p, args=[json.dumps([what, args])], profile=profile)


def test_it_gets_what_was_allowed_and_nothing_else(db, plugin, library):
    p = plugin(ASK, asks=["library", "plays"], allow=["can:page", "asks:library"])
    assert [s["title"] for s in _ask(db, p, "library.search", words="river")["songs"]] == ["River Lights"]
    for name, words in (("plays.top", "didn't allow"), ("wishlist.add", "doesn't ask for"), ("files.read", "doesn't know")):
        with pytest.raises(host.Stopped, match=words):
            _ask(db, p, name)


def test_answers_go_by_the_person(db, plugin, library, kid):
    p = plugin(ASK, asks=["library", "playlists", "wishlist"])
    grown = _ask(db, p, "library.album", id=library["paper"])
    assert [t["title"] for t in grown["tracks"]] == ["River Lights", "Loud Words"]
    small = _ask(db, p, "library.album", profile=kid, id=library["paper"])
    assert [t["title"] for t in small["tracks"]] == ["River Lights"]
    assert "/music/" not in str(grown)
    # a playlist of somebody else isn't there
    made = _ask(db, p, "playlists.make", name="Mine", songs=[{"title": "River Lights", "artist": "Halden Vale"}])
    assert _ask(db, p, "playlists.songs", id=made["id"])[0]["title"] == "River Lights"
    with pytest.raises(host.Stopped, match="no playlist"):
        _ask(db, p, "playlists.songs", profile=kid, id=made["id"])
    with pytest.raises(host.Stopped, match="no playlist"):
        _ask(db, p, "playlists.add", profile=kid, id=made["id"], songs=[{"title": "a", "artist": "b"}])


def test_a_wish_waits_for_the_admin_where_theirs_do(db, plugin, library, monkeypatch):
    p = plugin(ASK, asks=["wishlist"])
    pid = db.create_profile("Asks")
    seen = []
    monkeypatch.setattr(db, "add_to_wishlist_detailed", lambda **k: seen.append(k) or {"status": "created"})
    from core import permission_store
    from core.permissions import make_context
    song = {"title": "Not Here", "artist": "Nobody", "id": 5, "lib2_track_id": 5}
    modes = {"mode": "ask"}

    def ctx(_db, _pid):
        return make_context(pid, perms={"music.access": True, "music.get": modes["mode"]}, source="test")
    monkeypatch.setattr(permission_store, "context_for", ctx)
    assert _ask(db, p, "wishlist.add", profile=pid, songs=[song]) == {"added": 0, "here": 0, "waiting": 1}
    assert seen[0]["request_approved"] is False and seen[0]["profile_id"] == pid
    assert "lib2_track_id" not in str(seen[0])
    modes["mode"] = "none"
    with pytest.raises(host.Stopped, match="can't ask for music"):
        _ask(db, p, "wishlist.add", profile=pid, songs=[song])
    assert len(seen) == 1


def test_every_question_answers(db, plugin, library):
    p = plugin(ASK, asks=list({v[0] for v in asks.ALL.values()}))
    song = {"title": "Night Shift", "artist": "June Reed"}
    made = _ask(db, p, "playlists.make", name="One", songs=[song])
    say = {"library.search": {"words": "night"}, "library.albums": {}, "library.artist": {"id": library["june"]},
           "library.album": {"id": library["bus"]}, "library.has": {"songs": [song, {"title": "x", "artist": "y"}]},
           "plays.top": {}, "plays.recent": {}, "playlists.all": {}, "playlists.songs": {"id": made["id"]},
           "playlists.make": {"name": "Two", "songs": [song]}, "playlists.add": {"id": made["id"], "songs": [
               {"title": "River Lights", "artist": "Halden Vale"}]}, "wishlist.add": {"songs": [song]}}
    # films and shows are asked in test_videos, who plays what in test_playing
    elsewhere = {"plays.watched", "videos.search", "videos.list", "videos.movie", "videos.show",
                 "playing.now", "players.all", "players.do"}
    assert set(say) | elsewhere == set(asks.ALL)
    out = {name: _ask(db, p, name, **args) for name, args in say.items()}
    assert out["library.has"] == [library["shift"], None]
    assert out["library.artist"]["albums"][0]["title"] == "Night Bus"
    assert "Night Bus" in [a["title"] for a in out["library.albums"]]
    assert out["wishlist.add"] == {"added": 0, "here": 1, "waiting": 0}
    assert out["playlists.add"]["added"] == 1 and len(out["playlists.all"]) >= 1
