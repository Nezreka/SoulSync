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
