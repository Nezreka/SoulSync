"""plugins as a source of songs (core/download_plugins/plugins.py)"""

from __future__ import annotations

import threading
import time

import pytest

from core.download_plugins import plugins as D
from core.plugins import host, store

CODE = """
    import os, time
    def find(ctx, song):
        return [{"id": "a:b/%s" % song["title"], "title": song["title"] or song["words"], "artist": song["artist"] or "x",
                 "format": "FLAC", "size": 2000, "duration_ms": 1000, "sample_rate": 44100, "bit_depth": 16},
                {"id": "", "title": "no id", "artist": "x"}, {"id": "2", "title": "no artist"}, "nonsense"]
    def download(ctx, song, folder):
        kind = song["id"]
        if kind == "says no":
            raise ctx.Stop("Not in your country")
        if kind == "nothing":
            return None
        with open(os.path.join(folder, "cover.jpg"), "wb") as f:
            f.write(b"1")
        with open(os.path.join(folder, "s.flac"), "wb") as f:
            f.write(b"0" * 1000)
            f.flush()
            if kind == "slow":
                time.sleep(20)
            f.write(b"0" * 1000)
        if kind == "outside":
            return "../../library.db"
        return "s.flac"
"""


class _Engine:
    def __init__(self):
        self.records = {}
        self.worker = self

    def get_record(self, _source, ident):
        return self.records.get(ident)

    def update_record(self, _source, ident, changes):
        self.records[ident].update(changes)

    def dispatch(self, *, target_id, display_name, original_filename, impl_callable, extra_record_fields, source_name):
        self.records["d1"] = {"state": "InProgress", "size": extra_record_fields["size"]}
        self.job = (impl_callable, target_id, display_name)
        return "d1"


@pytest.fixture
def source(db, plugin, tmp_path, monkeypatch):
    from core.settings import config_manager
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: str(tmp_path / "in")
                        if key == "soulseek.download_path" else default)
    plugin(CODE, can=["downloads"])
    s = D.PluginDownloadPlugin()
    s.set_engine(_Engine())
    return s


def _run(s, key):
    import asyncio
    asyncio.run(s.download(D.NAME, f"demo:{key}||June Reed - Night Shift", 2000))
    run, target, name = s._engine.job
    return run("d1", target, name)


def test_what_it_finds_looks_like_any_result(db, source):
    [found] = source._search("june reed night shift", {"title": "Night Shift", "artist": "June Reed"})
    assert (found.username, found.title, found.artist, found.quality, found.size) == (
        "plugin", "Night Shift", "June Reed", "flac", 2000)
    head, _, words = found.filename.partition("||")
    assert head == "demo:a%3Ab%2FNight%20Shift" and words == "June Reed - Night Shift"
    assert source.is_configured() is True
    store.switch(db, "demo", False)
    assert source.is_configured() is False and source._search("x", {}) == []


def test_one_song_comes_over_and_nothing_else(db, source, tmp_path):
    path = _run(source, "fine")
    assert path == str(tmp_path / "in" / "June Reed - Night Shift.flac")
    assert [p.name for p in (tmp_path / "in").iterdir()] == ["June Reed - Night Shift.flac"]
    assert _run(source, "fine").endswith("(2).flac"), "never over one that waits for its import"
    assert not list((store.data_folder("demo") / ".songs").iterdir())
    assert _run(source, "outside").endswith("(3).flac"), "a name can't lead out of the folder"


@pytest.mark.parametrize("key, words", [("says no", "Not in your country"), ("nothing", "no songs")])
def test_what_goes_wrong_is_said(source, key, words):
    with pytest.raises(RuntimeError, match=words):
        _run(source, key)


def test_a_cancelled_one_ends_at_once(source):
    said = []

    def go():
        try:
            _run(source, "slow")
        except RuntimeError as exc:
            said.append(str(exc))
    t = threading.Thread(target=go)
    t.start()
    for _ in range(100):
        if source._engine.records.get("d1", {}).get("transferred"):
            break
        time.sleep(0.1)
    assert source._engine.records["d1"]["progress"] == 50.0
    import asyncio
    since = time.monotonic()
    asyncio.run(source.cancel_download("d1"))
    t.join(10)
    assert said == ["Cancelled"] and time.monotonic() - since < 8
    assert store.get(D._db(), "demo")["strikes"] == 0


ALBUM = """
    import os, time
    def album(ctx, album, folder):
        def put(name, size=100):
            to = os.path.join(folder, *name.split("/"))
            os.makedirs(os.path.dirname(to), exist_ok=True)
            with open(to, "wb") as f:
                f.write(b"0" * size)
        kind = album["title"]
        if kind == "Not here":
            return None
        if kind == "Says no":
            raise ctx.Stop("Not in your country")
        assert album["songs"][0] == {"title": "One", "artist": "June Reed", "track": 1, "disc": 1, "duration_ms": 1000}
        put("01 One.flac")
        put("cover.jpg")
        put("empty.flac", 0)
        if kind == "Slow":
            time.sleep(20)
        put("cd2/a.flac")
        if kind == "Told":
            return [{"file": "cd2/a.flac", "title": "Two: again/", "track": 1, "disc": 2}]
"""
SONGS = [{"name": "One", "artists": [{"name": "June Reed"}], "track_number": 1, "disc_number": 1, "duration_ms": 1000},
         {"name": "Two: again/", "artists": ["June Reed"], "track_number": 1, "disc_number": 2}, {"name": ""}]


@pytest.fixture
def albums(source, plugin):
    plugin(ALBUM, id="whole", can=["albums"])
    return source


def _fetch(source, tmp_path, title, said=None, **more):
    return source.download_album_to_staging(title, "June Reed", str(tmp_path / "staging"),
                                            (said.append if said is not None else None), expected_tracks=SONGS, **more)


def test_a_whole_album_comes_over(albums, tmp_path):
    said = []
    out = _fetch(albums, tmp_path, "Night Bus", said, release_year="2021", quality_profile_id=1)
    assert out["success"] and out["partial"] is False and (out["expected_count"], out["completed_count"]) == (2, 2)
    there = sorted(p.relative_to(tmp_path / "staging").as_posix() for p in (tmp_path / "staging").rglob("*") if p.is_file())
    assert there == ["01 One.flac", "a.flac"], "songs only, and none that is empty"
    assert [s["state"] for s in said if s["state"] != "downloading"] == ["searching", "staged"]
    assert not list((store.data_folder("whole") / ".songs").iterdir())


def test_it_can_say_which_file_is_which_song(albums, tmp_path):
    _fetch(albums, tmp_path, "Told")
    assert [p.parent.name for p in (tmp_path / "staging").rglob("01 - Two*.flac")] == ["Disc 2"]
    out = _fetch(albums, tmp_path, "Told")
    assert any(f.endswith("(2).flac") for f in out["files"]), "never over a file that is there"


@pytest.mark.parametrize("title, words", [("Not here", "No plugin has this album"), ("Says no", "Not in your country")])
def test_an_album_it_doesnt_have_is_left_to_the_others(db, albums, tmp_path, title, words):
    out = _fetch(albums, tmp_path, title)
    assert not out["success"] and out["fallback"] is True and out["error"] == words
    assert store.get(db, "whole")["strikes"] == 0


def test_a_cancelled_album_ends_at_once(db, albums, tmp_path):
    since = time.monotonic()
    out = _fetch(albums, tmp_path, "Slow", still_wanted=lambda: time.monotonic() - since < 1)
    assert not out["success"] and time.monotonic() - since < 12
    assert store.get(db, "whole")["strikes"] == 0 and not (tmp_path / "staging").exists()


def test_the_album_order_knows_who_takes_albums(db, albums, monkeypatch):
    from types import SimpleNamespace

    from core.acquisition import catalog
    from core.downloads.master import _resolve_album_bundle_sources
    friends = []
    monkeypatch.setattr(catalog, "_searched", lambda name: name in friends)

    def order(mode, them=()):
        said = {"download_source.mode": mode, "download_source.hybrid_order": list(them)}
        return _resolve_album_bundle_sources(SimpleNamespace(get=lambda key, default=None: said.get(key, default)))
    assert order("soulseek") == ["soulseek", "plugin"]
    assert order("torrent") == ["torrent"], "one that takes whole releases stays alone"
    assert order("tidal") == [], "a source of songs is asked first, song by song"
    assert order("hybrid", ["torrent", "soulseek"]) == ["torrent", "soulseek", "plugin"]
    assert order("hybrid", ["plugin", "tidal"]) == ["plugin"]
    assert order("hybrid", ["soulseek", "tidal"]) == ["soulseek"]
    friends.append("friend")
    assert order("soulseek") == ["soulseek"], "a friend's server is asked before them"
    friends.clear()
    store.switch(db, "whole", False)
    assert order("soulseek") == ["soulseek"] and order("hybrid", ["plugin", "tidal"]) == []


def test_every_list_of_sources_knows_it():
    from core.download_plugins.registry import build_default_registry
    from core.downloads import candidate_pool, failed_blocklist, live_detail, source_policy
    assert build_default_registry().get_spec("plugin").display_name == "Plugins"
    assert "plugin" in candidate_pool._SERVICE_USERNAMES and "plugin" in failed_blocklist._SERVICE_USERNAMES
    assert "plugin" in source_policy.STREAMING_SOURCE_NAMES and live_detail.SOURCE_LABELS["plugin"] == "Plugin"


def test_it_is_asked_after_your_own_sources():
    from core.downloads.source_policy import place_friends
    assert place_friends("soulseek", [], True, name="plugin") == ("hybrid", ["soulseek", "plugin"])
    assert place_friends(*place_friends("tidal", [], True), True, name="plugin") == ("hybrid", ["tidal", "friend", "plugin"])
    assert place_friends("hybrid", ["plugin", "tidal"], True, name="plugin") == ("hybrid", ["plugin", "tidal"])
    assert place_friends("torrent", [], True, name="plugin") == ("torrent", [])


def test_safe_mode_takes_it_out(source, monkeypatch):
    monkeypatch.setattr(host, "safe_mode", lambda: True)
    assert source.is_configured() is False and source._search("x", {"title": "x"}) == []
