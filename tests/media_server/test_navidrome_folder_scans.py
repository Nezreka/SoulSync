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

def test_written_folders_and_new_records_are_the_plan_not_updated_at(monkeypatch):
    # background work stamps updated_at on thousands of rows an hour; asked
    # alone, the catalogue named more folders than the limit
    asked = []
    monkeypatch.setattr(sp, "changed_folders", lambda conn, since, limit=0, added_only=False:
                        asked.append(added_only) or ["/app/Transfer/A/B", "/app/Transfer/C/D"])
    plan = sp.plan_folder_scan(None, "navidrome", "t", ["/music"], roots=_ROOTS, added_only=True,
                               max_folders=500, written=["/app/Transfer/A/B", "/app/Transfer/A/B"])
    # an album that came in without being named is still in the plan: it was
    # added before the next scan's cutoff and no later one would have found it
    assert plan == ["/music/A/B", "/music/C/D"]
    assert asked == [True]


def test_without_written_folders_the_catalogue_still_says(monkeypatch):
    monkeypatch.setattr(sp, "changed_folders", lambda conn, since, limit=0, **_k: ["/app/Transfer/C/D"])
    assert sp.plan_folder_scan(None, "navidrome", "t", ["/music"], roots=_ROOTS,
                               written=None) == ["/music/C/D"]


def _downloads_manager(monkeypatch, since="2026-12-25 20:00:00"):
    calls, planned = [], []
    client = SimpleNamespace(folder_scan_limit=500,
                             trigger_folder_scan=lambda folders: calls.append(("folders", folders)) or True,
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


def test_with_nothing_kept_the_whole_library_is_scanned_once(monkeypatch):
    # nobody knows what else came in since the server last looked
    mgr, calls, planned = _downloads_manager(monkeypatch, since=None)
    mgr.note_written("/app/Transfer/A/B/01 - Song.flac")
    mgr._execute_scan()
    assert calls == [("full",)]
    mgr._reset_scan_state()
    mgr.note_written("/app/Transfer/A/B/01 - Song.flac")
    mgr._execute_scan()
    assert calls[-1] == ("folders", ["/music/A/B"])


def test_the_folders_outlive_a_restart(monkeypatch):
    # a song that got better keeps its record: afterwards nothing says it changed
    mgr, _calls, _planned = _downloads_manager(monkeypatch)
    mgr.note_written("/app/Transfer/A/B/01 - Song.flac")
    mgr.request_scan("moved", scope="downloads", folders=["/app/Transfer/A/Old"])
    mgr._timer.cancel()
    mgr.note_tagged("/app/Transfer/E/F/1.flac")
    mgr.shutdown()

    again, calls, planned = _downloads_manager(monkeypatch)
    left = []
    monkeypatch.setattr(again, "_folder_scan_plan", lambda _c, _s, _since, gone=(): (
        planned.append(set(again._scan_written)), left.append(set(gone)), ["/music/A/B"])[-1])
    again._execute_scan()
    assert planned == [{"/app/Transfer/A/B"}] and left == [{"/app/Transfer/A/Old"}]
    assert list(again._tagged_folders) == ["/app/Transfer/E/F"]


def test_a_scan_that_did_not_happen_does_not_start_the_gap(monkeypatch):
    mgr, _calls, _planned = _downloads_manager(monkeypatch)
    monkeypatch.setattr(mgr, "_folder_scan_plan", lambda *_a, **_k: [])
    mgr._execute_scan()
    assert getattr(mgr, "_last_scan_end", None) is None
    monkeypatch.setattr(mgr, "_get_active_media_client", lambda: (None, None))
    mgr._execute_scan()
    assert getattr(mgr, "_last_scan_end", None) is None


def test_what_is_asked_for_while_planning_is_not_lost(monkeypatch):
    mgr, calls, _planned = _downloads_manager(monkeypatch)

    def plan(*_a, **_k):
        mgr.request_scan("a manual scan", scope="full")
        return []
    monkeypatch.setattr(mgr, "_folder_scan_plan", plan)
    mgr._execute_scan()
    assert calls == [] and mgr._timer is not None
    mgr._timer.cancel()
    mgr._execute_scan()
    assert calls == [("full",)]


# ── new tags ───────────────────────────────────────────────────────────────

@pytest.fixture()
def tagging(monkeypatch, tmp_path):
    """a scan manager on a navidrome that takes four folders at a time"""
    calls = []
    client = SimpleNamespace(
        trigger_folder_scan=lambda folders: calls.append(folders) or True,
        trigger_library_scan=lambda: calls.append("full") or True, folder_scan_limit=4,
        get_music_library_locations=lambda: ["/music"],
        get_scan_state=lambda: {"scanning": False, "last_scan": None})
    mgr = wsm.WebScanManager(media_server_engine=None, delay_seconds=60)
    monkeypatch.setattr(mgr, "_get_active_media_client", lambda: (client, "navidrome"))
    monkeypatch.setattr(mgr, "_start_periodic_completion_check", lambda: None)
    monkeypatch.setattr(mgr, "_saved_trigger_utc", lambda: "2026-12-25 20:00:00")
    monkeypatch.setattr(mgr, "_save_trigger_utc", lambda value: None)
    monkeypatch.setattr("database.music_database.get_database", lambda: SimpleNamespace(
        _get_connection=lambda: SimpleNamespace(close=lambda: None)))
    monkeypatch.setattr(sp, "server_pairs", lambda conn, server: [])
    monkeypatch.setattr(sp, "learn_roots", lambda pairs: [(str(tmp_path / "Music"), "/music")])
    monkeypatch.setattr(sp, "to_server_folder", lambda folder, roots: (
        "/music" + folder[len(roots[0][0]):].replace("\\", "/") if folder.startswith(roots[0][0]) else None))
    monkeypatch.setattr(sp, "changed_folders", lambda *a, **k: [])

    def album(name, where="Music"):
        (tmp_path / where / name).mkdir(parents=True, exist_ok=True)
        return str(tmp_path / where / name / "1.flac")

    def scan():
        mgr._execute_scan()
        mgr._reset_scan_state()
        return calls[-1] if calls else None
    return SimpleNamespace(mgr=mgr, calls=calls, album=album, scan=scan)


def test_new_tags_go_in_with_the_next_scan(tagging):
    # a server that is only told of new files never reads them
    tagging.mgr.note_tagged(tagging.album("Tagged"))
    tagging.mgr.note_written(tagging.album("New"))
    assert tagging.scan() == ["/music/New", "/music/Tagged"]
    tagging.mgr.note_written(tagging.album("Next"))
    assert tagging.scan() == ["/music/Next"], "only once"


def test_many_new_tags_never_ask_for_the_whole_library(tagging):
    for n in range(6):
        tagging.mgr.note_tagged(tagging.album(f"T{n}"))
    tagging.mgr.note_written(tagging.album("New"))
    assert tagging.scan() == ["/music/New", "/music/T0", "/music/T1", "/music/T2"]
    assert tagging.scan() == ["/music/T3", "/music/T4", "/music/T5"], "the rest with the next one"


def test_a_download_tagged_on_its_way_in_is_no_library_folder(tagging):
    tagging.mgr.note_tagged(tagging.album("abc", where="Staging"))
    tagging.mgr.note_written(tagging.album("New"))
    assert tagging.scan() == ["/music/New"]


def test_a_whole_library_scan_reads_all_new_tags(tagging):
    tagging.mgr.note_tagged(tagging.album("Tagged"))
    tagging.mgr.request_scan("manual", scope="full")
    tagging.mgr._timer.cancel()
    tagging.mgr._execute_scan()
    assert tagging.calls == ["full"] and not tagging.mgr._tagged_folders


def test_new_tags_the_server_did_not_take_are_not_lost(tagging, monkeypatch):
    path = tagging.album("Tagged")
    tagging.mgr.note_tagged(path)
    client, _name = tagging.mgr._get_active_media_client()
    with monkeypatch.context() as away:
        away.setattr(client, "trigger_folder_scan", lambda folders: False)
        away.setattr(client, "trigger_library_scan", lambda: False)
        tagging.mgr._execute_scan()
    assert tagging.scan() == ["/music/Tagged"]


# ── what tells it ──────────────────────────────────────────────────────────

def test_an_import_names_its_folder_and_the_one_it_replaced(monkeypatch):
    from core.library import after_moves
    mgr = wsm.WebScanManager(media_server_engine=None, delay_seconds=60)
    after_moves.imported("/m/A/New/1.flac", ["/m/A/Old/1.mp3", ""], mgr)
    assert mgr._written_folders == {"/m/A/New"} and mgr._left_folders == {"/m/A/Old"}
    after_moves.imported("/m/A/New/2.flac", (), None)       # no server at all
    monkeypatch.setattr(after_moves, "_of_the_server", lambda name: mgr)
    after_moves.imported("/m/B/New/1.flac")
    assert "/m/B/New" in mgr._written_folders


def test_the_import_and_every_tag_write_tell_it(monkeypatch):
    import inspect
    import core.imports.pipeline as pipeline
    from core.library import after_moves, server_look
    body = inspect.getsource(pipeline._post_process_matched_download)
    # the simple download and the matched one
    assert body.count("after_moves.imported(") == 2
    told = []
    monkeypatch.setattr(after_moves, "_of_the_server",
                        lambda name: SimpleNamespace(note_tagged=told.append))
    server_look.tagged("/m/A/B/1.flac")
    assert told == ["/m/A/B/1.flac"]


def test_more_moved_folders_than_navidrome_takes_are_not_cut_to_fit():
    # a list cut off below the limit read as the whole of it
    from core.library import after_moves
    assert after_moves._ENOUGH > NavidromeClient.folder_scan_limit
    assert wsm.WebScanManager.MANY_FOLDERS > NavidromeClient.folder_scan_limit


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
