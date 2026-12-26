"""Navidrome scans only the folders finished downloads changed, as Plex and
Jellyfin already did (#1978). A whole-library scan of ~1.2M files took 45
minutes to 3 hours, and with downloads finishing all day the library was
almost always being scanned. Downloads can also be made to wait a while
(media_server.min_scan_interval_minutes) and go in together, and the time of
the last scan is kept across restarts, so the first scan after one no longer
covers the whole library."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import core.web_scan_manager as wsm
from core.library2 import scan_paths as sp
from core.navidrome_client import NavidromeClient


# ── the navidrome client ────────────────────────────────────────────────────

def _client(libraries):
    client = NavidromeClient.__new__(NavidromeClient)
    client._libraries = lambda: libraries
    client.sent = []
    client._make_request = lambda endpoint, params=None, **_k: client.sent.append((endpoint, params)) or {}
    return client


def test_each_folder_goes_as_a_target_inside_its_library():
    client = _client([{"id": 1, "path": "/music"}, {"id": 2, "path": "/music/Classical"}])
    assert client.trigger_folder_scan(["/music/Artist/Album", "/music/Classical/Bach/Mass"]) is True
    assert client.sent == [("startScan", {"target": ["1:Artist/Album", "2:Bach/Mass"]})]


def test_a_folder_in_no_library_triggers_nothing():
    client = _client([{"id": 1, "path": "/music"}])
    assert client.trigger_folder_scan(["/music/A/B", "/elsewhere/C/D"]) is False
    assert client.trigger_folder_scan(["/music"]) is False       # the library itself
    assert client.sent == []


def test_unknown_libraries_mean_the_whole_library():
    client = _client([])
    assert client.get_music_library_locations() == []
    assert client.trigger_folder_scan(["/music/A/B"]) is False


def test_the_plan_takes_navidrome_and_its_larger_limit(monkeypatch):
    told = {}
    monkeypatch.setattr(sp, "server_pairs", lambda conn, server: [])
    monkeypatch.setattr(sp, "plan_folder_scan", lambda *_a, **how: told.update(how) or ["/music/A/B"])
    monkeypatch.setattr("database.music_database.get_database", lambda: SimpleNamespace(
        _get_connection=lambda: SimpleNamespace(close=lambda: None)))
    client = SimpleNamespace(trigger_folder_scan=lambda folders: True, folder_scan_limit=500,
                             get_music_library_locations=lambda: ["/music"])
    mgr = wsm.WebScanManager(media_server_engine=None, delay_seconds=60)
    assert mgr._folder_scan_plan(client, "navidrome", "then") == ["/music/A/B"]
    assert told["max_folders"] == 500


def test_a_plan_with_more_folders_than_its_limit_is_the_whole_library(monkeypatch):
    monkeypatch.setattr(sp, "changed_folders", lambda conn, since, limit=0, **_k: [f"/l/{n}/x" for n in range(limit)])
    assert sp.plan_folder_scan(None, "navidrome", "t", ["/l"], roots=[], max_folders=30) is None


# ── the scan manager: the least time between scans ─────────────────────────

class _Timer:
    made = []

    def __init__(self, delay, fn):
        self.delay, self.fn, self.daemon, self.cancelled = delay, fn, True, False
        type(self).made.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


@pytest.fixture()
def manager(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(wsm.time, "time", lambda: now[0])
    monkeypatch.setattr(wsm.threading, "Timer", _Timer)
    _Timer.made = []
    minutes = {"value": 60}
    monkeypatch.setattr(wsm.WebScanManager, "_min_gap_seconds",
                        classmethod(lambda cls: minutes["value"] * 60))
    mgr = wsm.WebScanManager(media_server_engine=None, delay_seconds=60)
    mgr.now, mgr.minutes = now, minutes
    return mgr


def test_downloads_right_after_a_scan_wait_out_the_gap(manager):
    manager._last_scan_end = manager.now[0] - 600            # ended 10 min ago
    result = manager.request_scan("downloads", scope="downloads")
    assert result["delay_seconds"] == 50 * 60


def test_more_downloads_go_in_with_the_waiting_scan(manager):
    manager._last_scan_end = manager.now[0]
    manager.request_scan("first", scope="downloads")
    manager.now[0] += 1200
    result = manager.request_scan("more", scope="downloads")
    assert len(_Timer.made) == 1 and not _Timer.made[0].cancelled
    assert result["delay_seconds"] == 40 * 60


def test_a_manual_scan_does_not_wait(manager):
    manager._last_scan_end = manager.now[0]
    manager.request_scan("downloads", scope="downloads")
    result = manager.request_scan("manual", scope="full")
    assert result["delay_seconds"] == 60 and _Timer.made[0].cancelled


def test_no_gap_set_keeps_the_plain_debounce(manager):
    manager.minutes["value"] = 0
    manager._last_scan_end = manager.now[0]
    assert manager.request_scan("downloads", scope="downloads")["delay_seconds"] == 60


def test_the_first_scan_since_start_does_not_wait(manager):
    assert manager.request_scan("downloads", scope="downloads")["delay_seconds"] == 60


def test_the_gap_setting_is_read_in_minutes_and_bounded(monkeypatch):
    from core.settings import config_manager
    values = {"media_server.min_scan_interval_minutes": 90}
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: values.get(key, default))
    assert wsm.WebScanManager._min_gap_seconds() == 90 * 60
    values["media_server.min_scan_interval_minutes"] = 99999
    assert wsm.WebScanManager._min_gap_seconds() == 24 * 3600
    values["media_server.min_scan_interval_minutes"] = "nonsense"
    assert wsm.WebScanManager._min_gap_seconds() == 0


# ── after a restart ────────────────────────────────────────────────────────

def test_the_server_stamp_on_the_catalogue_clock():
    assert wsm.WebScanManager._catalogue_time("2026-12-25T22:24:00Z") == "2026-12-25 22:14:00"
    assert wsm.WebScanManager._catalogue_time("2026-12-25T23:24:00+01:00") == "2026-12-25 22:14:00"
    assert wsm.WebScanManager._catalogue_time("garbage") is None
    assert wsm.WebScanManager._catalogue_time(None) is None


def test_the_first_scan_after_a_restart_covers_what_changed_since_the_kept_time(monkeypatch):
    calls, planned = [], []
    client = SimpleNamespace(trigger_folder_scan=lambda folders: calls.append(("folders", folders)) or True,
                             trigger_library_scan=lambda: calls.append(("full",)) or True,
                             get_scan_state=lambda: {"scanning": False, "last_scan": None})
    mgr = wsm.WebScanManager(media_server_engine=None, delay_seconds=60)
    monkeypatch.setattr(mgr, "_get_active_media_client", lambda: (client, "navidrome"))
    monkeypatch.setattr(mgr, "_start_periodic_completion_check", lambda: None)
    monkeypatch.setattr(mgr, "_saved_trigger_utc", lambda: "2026-12-25 20:00:00")
    monkeypatch.setattr(mgr, "_save_trigger_utc", lambda value: None)
    monkeypatch.setattr(mgr, "_folder_scan_plan",
                        lambda _c, _s, since, left=(): planned.append(since) or ["/music/A/B"])
    mgr._execute_scan()
    assert planned == ["2026-12-25 20:00:00"] and calls == [("folders", ["/music/A/B"])]


def test_with_nothing_kept_the_servers_last_scan_says_from_when(monkeypatch):
    planned = []
    client = SimpleNamespace(trigger_folder_scan=lambda folders: True,
                             trigger_library_scan=lambda: True,
                             get_scan_state=lambda: {"scanning": False, "last_scan": "2026-12-25T21:00:00Z"})
    mgr = wsm.WebScanManager(media_server_engine=None, delay_seconds=60)
    monkeypatch.setattr(mgr, "_get_active_media_client", lambda: (client, "navidrome"))
    monkeypatch.setattr(mgr, "_start_periodic_completion_check", lambda: None)
    monkeypatch.setattr(mgr, "_saved_trigger_utc", lambda: None)
    monkeypatch.setattr(mgr, "_save_trigger_utc", lambda value: None)
    monkeypatch.setattr(mgr, "_folder_scan_plan",
                        lambda _c, _s, since, left=(): planned.append(since) or ["/music/A/B"])
    mgr._execute_scan()
    assert planned == ["2026-12-25 20:50:00"]


# ── the folders downloads wrote into ───────────────────────────────────────

_ROOTS = sp.learn_roots([("/app/Transfer/X/Y/1.flac", "/music/X/Y/1.flac")], min_votes=1)

def test_written_folders_are_the_plan_not_the_catalogues_updated_at(monkeypatch):
    # background work stamps updated_at on thousands of rows an hour; asked
    # alone, the catalogue named more folders than the limit
    monkeypatch.setattr(sp, "changed_folders", lambda *a, **k: pytest.fail("updated_at asked"))
    plan = sp.plan_folder_scan(None, "navidrome", "t", ["/music"], roots=_ROOTS,
                               max_folders=500, written=["/app/Transfer/A/B", "/app/Transfer/A/B"])
    assert plan == ["/music/A/B"]


def test_without_written_folders_the_catalogue_still_says(monkeypatch):
    monkeypatch.setattr(sp, "changed_folders", lambda conn, since, limit=0, **_k: ["/app/Transfer/C/D"])
    assert sp.plan_folder_scan(None, "navidrome", "t", ["/music"], roots=_ROOTS,
                               written=None) == ["/music/C/D"]


def _downloads_manager(monkeypatch, since="2026-12-25 20:00:00"):
    calls, planned = [], []
    client = SimpleNamespace(trigger_folder_scan=lambda folders: calls.append(("folders", folders)) or True,
                             trigger_library_scan=lambda: calls.append(("full",)) or True,
                             get_scan_state=lambda: {"scanning": False, "last_scan": None})
    mgr = wsm.WebScanManager(media_server_engine=None, delay_seconds=60)
    monkeypatch.setattr(mgr, "_get_active_media_client", lambda: (client, "navidrome"))
    monkeypatch.setattr(mgr, "_start_periodic_completion_check", lambda: None)
    monkeypatch.setattr(mgr, "_saved_trigger_utc", lambda: since)
    monkeypatch.setattr(mgr, "_save_trigger_utc", lambda value: None)

    def plan(_c, _s, _since, left=()):
        planned.append(set(mgr._scan_written))
        return ["/music/A/B"]
    monkeypatch.setattr(mgr, "_folder_scan_plan", plan)
    return mgr, calls, planned


def test_a_finished_download_names_its_folder_for_the_next_scan(monkeypatch):
    mgr, calls, planned = _downloads_manager(monkeypatch)
    mgr.note_written("/app/Transfer/A/B/01 - Song.flac")
    mgr.note_written("/app/Transfer/A/B/02 - Song.flac")
    mgr._execute_scan()
    assert planned == [{"/app/Transfer/A/B"}]
    mgr._reset_scan_state()
    mgr._execute_scan()                       # the next scan starts empty
    assert planned[-1] == set()


def test_a_scan_the_server_refused_keeps_the_written_folders(monkeypatch):
    mgr, calls, planned = _downloads_manager(monkeypatch)
    mgr.note_written("/app/Transfer/A/B/01 - Song.flac")
    monkeypatch.setattr(mgr, "_get_active_media_client", lambda: (None, None))
    mgr._execute_scan()
    assert mgr._written_folders == {"/app/Transfer/A/B"}


def test_written_folders_plan_even_with_nothing_kept(monkeypatch):
    mgr, calls, planned = _downloads_manager(monkeypatch, since=None)
    mgr.note_written("/app/Transfer/A/B/01 - Song.flac")
    mgr._execute_scan()
    assert calls == [("folders", ["/music/A/B"])]


# ── a downloads scan with nothing new ──────────────────────────────────────

def test_with_nothing_written_only_new_records_count(monkeypatch):
    asked = {}
    monkeypatch.setattr(sp, "changed_folders",
                        lambda conn, since, limit=0, added_only=False: asked.update(added_only=added_only) or [])
    assert sp.plan_folder_scan(None, "navidrome", "t", ["/music"], roots=_ROOTS,
                               added_only=True, empty_ok=True) == []
    assert asked == {"added_only": True}


def test_other_servers_still_scan_everything_when_nothing_changed(monkeypatch):
    monkeypatch.setattr(sp, "changed_folders", lambda *a, **k: [])
    assert sp.plan_folder_scan(None, "plex", "t", ["/music"], roots=_ROOTS) is None


def test_the_catalogue_query_with_added_only_leaves_updated_at_out():
    import sqlite3
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE lib2_track_files (path TEXT, added_at TEXT, updated_at TEXT, file_state TEXT)")
    conn.executemany("INSERT INTO lib2_track_files VALUES (?, ?, ?, 'active')", [
        ("/l/Old/Touched/1.flac", "2026-01-01 00:00:00", "2026-12-26 03:00:00"),
        ("/l/New/Album/1.flac", "2026-12-26 03:00:00", "2026-12-26 03:00:00")])
    assert sp.changed_folders(conn, "2026-12-26 00:00:00", added_only=True) == ["/l/New/Album"]
    assert len(sp.changed_folders(conn, "2026-12-26 00:00:00")) == 2


def test_a_downloads_scan_with_nothing_new_is_not_sent(monkeypatch):
    mgr, calls, planned = _downloads_manager(monkeypatch)
    monkeypatch.setattr(mgr, "_folder_scan_plan", lambda *_a, **_k: [])
    mgr._execute_scan()
    assert calls == []
    assert mgr.get_scan_status()["status"] == "idle"
    assert mgr._last_scan_result["outcome"] == "nothing_new"
