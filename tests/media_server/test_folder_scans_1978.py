"""After downloads, scan only the folders that changed (#1978).

SoulSync asked the media server for a whole-library scan after every
download run. Plex and Jellyfin can scan one folder, but need it as THEY see
it, and a wrong folder means a new album that silently never shows up. So
the translation is learned from files the catalogue knows in both forms, and
anything uncertain falls back to the whole-library scan.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import core.web_scan_manager as wsm
from core.library2 import scan_paths as sp


# ── learning where the server sees SoulSync's folders ──────────────────────

def _pairs(n=5, local="H:\\Music", server="/mnt/musicBackup"):
    return [(f"{local}\\Artist {i}\\Album\\01 - Song.flac",
             f"{server}/Artist {i}/Album/01 - Song.flac") for i in range(n)]


def test_a_windows_library_on_a_linux_plex_is_learned():
    roots = sp.learn_roots(_pairs())
    assert sp.to_server_folder("H:\\Music\\New Artist\\New Album", roots) == \
        "/mnt/musicBackup/New Artist/New Album"
    assert sp.to_server_folder("h:/music/New Artist/New Album", roots) == \
        "/mnt/musicBackup/New Artist/New Album"


@pytest.mark.parametrize("server, folder", [
    ("/music", "/music/New Artist/New Album"),                       # docker's usual one
    ("/mnt/music", "/mnt/music/New Artist/New Album"),
    ("/mnt/Music", "/mnt/Music/New Artist/New Album"),
])
def test_the_servers_own_spelling_of_the_library_folder_is_kept(server, folder):
    """linux has no /Music when the folder is /music: the scan found nothing
    there, and the new album stayed out until the next whole scan"""
    roots = sp.learn_roots(_pairs(server=server))
    assert sp.to_server_folder("H:\\Music\\New Artist\\New Album", roots) == folder


def test_an_artist_spelled_in_another_case_does_not_move_the_root():
    pairs = _pairs(server="/music") + [
        ("H:\\Music\\ABBA\\Gold\\1.flac", "/music/Abba/Gold/1.flac")]
    assert sp.to_server_folder("H:\\Music\\ABBA\\Gold", sp.learn_roots(pairs)) == "/music/ABBA/Gold"


def test_a_few_odd_files_are_not_a_root():
    pairs = _pairs() + [("D:\\Other\\Artist\\Album\\x.flac", "/elsewhere/Artist/Album/x.flac")]
    roots = sp.learn_roots(pairs)
    assert sp.to_server_folder("D:\\Other\\Artist\\Album", roots) is None


def test_a_folder_no_root_covers_has_no_server_path():
    assert sp.to_server_folder("E:\\Downloads\\Album", sp.learn_roots(_pairs())) is None


def test_a_unc_server_path_keeps_its_form():
    pairs = [(f"/music/A{i}/B/c.flac", f"\\\\nas\\music\\A{i}\\B\\c.flac") for i in range(4)]
    assert sp.to_server_folder("/music/New/Album", sp.learn_roots(pairs)) == \
        "\\\\nas\\music\\New\\Album"


def test_a_folder_inside_a_library_location():
    assert sp.location_for("/mnt/musicBackup/A/B", ["/mnt/musicBackup"]) == "/mnt/musicBackup"
    assert sp.location_for("/mnt/musicBackup", ["/mnt/musicBackup"]) is None
    assert sp.location_for("/mnt/other/A", ["/mnt/musicBackup"]) is None


# ── the plan, against a real catalogue ──────────────────────────────────────

@pytest.fixture()
def conn(tmp_path):
    from core.library2.schema import ensure_library_v2_schema
    from tests.lib2_seed import row_conn, track
    c = row_conn(str(tmp_path / "lib2.db"))
    ensure_library_v2_schema(c)
    for i in range(5):
        tid = track(c, f"Artist {i}", "Album", "Song", path=f"H:\\Music\\Artist {i}\\Album\\01.flac")
        c.execute("INSERT INTO lib2_media_server_mappings(entity_type, entity_id, server_source,"
                  " server_id, server_path) VALUES('track', ?, 'plex', ?, ?)",
                  (tid, str(tid), f"/mnt/musicBackup/Artist {i}/Album/01.flac"))
    c.execute("UPDATE lib2_track_files SET added_at='2026-01-01 00:00:00',"
              " updated_at='2026-01-01 00:00:00'")
    c.commit()
    yield c
    c.close()


def _new_album(conn, artist, album, n=2):
    from tests.lib2_seed import track
    for k in range(n):
        track(conn, artist, album, f"Song {k}", path=f"H:\\Music\\{artist}\\{album}\\{k}.flac")
    conn.commit()


def test_the_new_albums_are_planned_as_plex_sees_them(conn):
    _new_album(conn, "New Artist", "First")
    _new_album(conn, "New Artist", "Second")
    plan = sp.plan_folder_scan(conn, "plex", "2026-06-01 00:00:00", ["/mnt/musicBackup"])
    assert sorted(plan) == ["/mnt/musicBackup/New Artist/First", "/mnt/musicBackup/New Artist/Second"]


def test_nothing_changed_is_a_whole_library_scan(conn):
    assert sp.plan_folder_scan(conn, "plex", "2026-06-01 00:00:00", ["/mnt/musicBackup"]) is None


def test_too_many_folders_is_a_whole_library_scan(conn, monkeypatch):
    monkeypatch.setattr(sp, "MAX_FOLDERS", 2)
    for a in ("One", "Two", "Three"):
        _new_album(conn, a, "Album", n=1)
    assert sp.plan_folder_scan(conn, "plex", "2026-06-01 00:00:00", ["/mnt/musicBackup"]) is None


def test_a_folder_outside_the_servers_libraries_is_a_whole_library_scan(conn):
    _new_album(conn, "New Artist", "First")
    assert sp.plan_folder_scan(conn, "plex", "2026-06-01 00:00:00", ["/mnt/elsewhere"]) is None


def test_nothing_learned_tries_the_folder_as_it_is(conn):
    # a server that sees SoulSync's own paths has no mapping rows to learn from
    from tests.lib2_seed import track
    conn.execute("DELETE FROM lib2_media_server_mappings")
    track(conn, "Same", "Box", "S", path="/music/Same/Box/1.flac")
    conn.commit()
    assert sp.plan_folder_scan(conn, "plex", "2026-06-01 00:00:00", ["/music"]) == ["/music/Same/Box"]


# ── files that moved: where they were counts too ────────────────────────────

@pytest.fixture()
def on_disk(tmp_path):
    """a library on this disk, that the server sees at /mnt/music"""
    from core.library2.schema import ensure_library_v2_schema
    from tests.lib2_seed import row_conn, track
    library = tmp_path / "Music"
    c = row_conn(str(tmp_path / "lib2.db"))
    ensure_library_v2_schema(c)
    for i in range(5):
        (library / f"Artist {i}" / "Album").mkdir(parents=True)
        tid = track(c, f"Artist {i}", "Album", "Song", path=str(library / f"Artist {i}" / "Album" / "1.flac"))
        c.execute("INSERT INTO lib2_media_server_mappings(entity_type, entity_id, server_source,"
                  " server_id, server_path) VALUES('track', ?, 'plex', ?, ?)",
                  (tid, str(tid), f"/mnt/music/Artist {i}/Album/1.flac"))
    c.execute("UPDATE lib2_track_files SET added_at='2026-01-01 00:00:00', updated_at='2026-01-01 00:00:00'")
    c.commit()
    yield c, library
    c.close()


def _move(c, library, artist, old, new):
    import shutil
    (library / artist).mkdir(exist_ok=True)
    shutil.move(library / artist / old, library / artist / new)
    c.execute("UPDATE lib2_track_files SET path=?, updated_at=CURRENT_TIMESTAMP WHERE path=?",
              (str(library / artist / new / "1.flac"), str(library / artist / old / "1.flac")))
    c.commit()
    return str(library / artist / old)


def _plan(c, *also):
    return sp.plan_folder_scan(c, "plex", "2026-06-01 00:00:00", ["/mnt/music"], also=also)


def test_the_artist_is_scanned_when_an_albums_folder_is_gone(on_disk):
    c, library = on_disk
    left = _move(c, library, "Artist 1", "Album", "Album (2001)")
    # the new folder lies in the artist's, so it isn't named twice
    assert _plan(c, left) == ["/mnt/music/Artist 1"]
    assert _plan(c) == ["/mnt/music/Artist 1/Album (2001)"], "alone the old album stayed on the server"


def test_a_folder_that_is_still_there_is_scanned_itself(on_disk):
    c, library = on_disk
    assert _plan(c, str(library / "Artist 2" / "Album")) == ["/mnt/music/Artist 2/Album"]


def test_an_artist_that_is_gone_means_the_whole_library(on_disk):
    c, library = on_disk
    (library / "Artist 3" / "Album").rmdir()
    (library / "Artist 3").rmdir()
    assert _plan(c, str(library / "Artist 3" / "Album")) is None


# ── the scan manager: folders for downloads, everything otherwise ──────────

class _Client:
    def __init__(self, folder_ok=True, there=True):
        self.folder_ok = folder_ok
        self.there = there
        self.calls = []

    def trigger_folder_scan(self, folders):
        self.calls.append(("folders", list(folders)))
        return self.folder_ok and self.there

    def trigger_library_scan(self):
        self.calls.append(("full",))
        return self.there


@pytest.fixture()
def manager(monkeypatch):
    client = _Client()
    engine = SimpleNamespace(client=lambda name: client)
    mgr = wsm.WebScanManager(media_server_engine=engine, delay_seconds=60)
    monkeypatch.setattr(mgr, "_get_active_media_client", lambda: (client, "plex"))
    monkeypatch.setattr(mgr, "_start_periodic_completion_check", lambda: None)
    mgr.left, mgr.since = [], []

    def plan(_client, _server, since, left_folders=()):
        mgr.left.append(set(left_folders))
        mgr.since.append(since)
        return ["/mnt/musicBackup/New/Album"]
    monkeypatch.setattr(mgr, "_folder_scan_plan", plan)
    clock = (f"scan {n}" for n in range(1, 1000))
    monkeypatch.setattr(mgr, "_utc_now", lambda margin_seconds=0: next(clock))

    class _Timer:
        def __init__(self, delay, fn):
            self.fn = fn
            self.daemon = True

        def start(self):
            pass

        def cancel(self):
            pass

    monkeypatch.setattr(wsm.threading, "Timer", _Timer)
    mgr.client = client
    # the last trigger time kept across restarts: in memory here
    kept = {}
    monkeypatch.setattr(mgr, "_saved_trigger_utc", lambda: kept.get("at"))
    monkeypatch.setattr(mgr, "_save_trigger_utc", lambda value: kept.__setitem__("at", value))
    mgr.kept = kept

    def run(scope):
        mgr.request_scan("test", scope=scope)
        mgr._timer.fn()
        mgr._reset_scan_state()

    mgr.run = run
    return mgr


def test_the_first_scan_after_a_restart_is_the_whole_library(manager):
    # downloads from before the restart may never have been scanned
    manager.run("downloads")
    assert manager.client.calls == [("full",)]


def test_downloads_then_scan_only_their_folders(manager):
    manager.run("downloads")
    manager.run("downloads")
    assert manager.client.calls[-1] == ("folders", ["/mnt/musicBackup/New/Album"])
    assert manager.last_scan_kind == "folders"


def test_a_manual_request_in_the_window_scans_everything(manager):
    manager.run("downloads")
    manager.request_scan("downloads", scope="downloads")
    manager.request_scan("manual", scope="full")
    manager._timer.fn()
    assert manager.client.calls[-1] == ("full",)


def test_a_refused_folder_scan_falls_back_to_the_whole_library(manager):
    manager.client.folder_ok = False
    manager.run("downloads")
    manager.run("downloads")
    assert manager.client.calls[-2:] == [("folders", ["/mnt/musicBackup/New/Album"]), ("full",)]
    assert manager.last_scan_kind == "full"


def test_the_folders_files_moved_from_go_into_the_next_plan(manager):
    manager.run("downloads")
    manager.request_scan("3 files moved", scope="downloads", folders={"/m/A/Old"})
    manager.request_scan("1 file moved", scope="downloads", folders=["/m/B/Old"])
    manager._timer.fn()
    manager.request_scan("while it scans", scope="downloads", folders=["/m/C/Old"])
    manager._reset_scan_state()
    manager.run("downloads")
    manager.run("downloads")
    assert manager.left == [{"/m/A/Old", "/m/B/Old"}, {"/m/C/Old"}, set()]


def test_the_plan_is_told_where_files_moved_from(monkeypatch):
    told = {}
    monkeypatch.setattr(sp, "server_pairs", lambda conn, server: [])
    monkeypatch.setattr(sp, "plan_folder_scan", lambda *_a, **how: told.update(how) or ["/mnt/music/A"])
    monkeypatch.setattr("database.music_database.get_database", lambda: SimpleNamespace(
        _get_connection=lambda: SimpleNamespace(close=lambda: None)))
    client = SimpleNamespace(trigger_folder_scan=lambda folders: True,
                             get_music_library_locations=lambda: ["/mnt/music"])
    mgr = wsm.WebScanManager(media_server_engine=None, delay_seconds=60)
    assert mgr._folder_scan_plan(client, "plex", "then", {"/m/A/Old"}) == ["/mnt/music/A"]
    assert told["also"] == {"/m/A/Old"}


def _refuses(manager, monkeypatch):
    manager.client.there = False


def _breaks(manager, monkeypatch):
    def broken(_folders):
        raise OSError("connection refused")
    monkeypatch.setattr(manager.client, "trigger_folder_scan", broken)


def _is_gone(manager, monkeypatch):
    monkeypatch.setattr(manager, "_get_active_media_client", lambda: (None, None))


@pytest.mark.parametrize("fails", [_refuses, _breaks, _is_gone])
def test_a_scan_the_server_did_not_take_is_made_up_for(manager, monkeypatch, fails):
    """the albums of that window were left out of every later folder scan"""
    manager.run("downloads")
    with monkeypatch.context() as while_away:
        fails(manager, while_away)
        manager.request_scan("1 file moved", scope="downloads", folders=["/m/A/Old"])
        manager._timer.fn()
    manager.client.there = True
    manager.request_scan("1 file moved", scope="downloads", folders=["/m/B/Old"])
    manager._timer.fn()
    assert manager.client.calls[-1][0] == "folders"
    assert manager.since[-1] == "scan 1", "from the last one it took"
    assert manager.left[-1] == {"/m/A/Old", "/m/B/Old"}


def test_the_first_scan_stays_the_whole_library_until_the_server_took_one(manager):
    manager.client.there = False
    manager.run("downloads")
    manager.client.there = True
    manager.run("downloads")
    assert manager.client.calls == [("full",), ("full",)]


# ── plex: each folder goes to the section that holds it ────────────────────

def test_plex_scans_each_folder_in_its_own_section_or_nothing():
    from core.plex_client import PlexClient

    class _Section:
        def __init__(self, title, locations):
            self.title, self.locations, self.updated = title, locations, []

        def update(self, path=None):
            self.updated.append(path)

    music, more = _Section("Music", ["/mnt/musicBackup"]), _Section("More", ["/mnt/more"])
    client = PlexClient.__new__(PlexClient)
    client.music_library = music
    client.ensure_connection = lambda: True
    client._get_music_sections = lambda: [music, more]

    assert client.trigger_folder_scan(["/mnt/more/A/B", "/mnt/musicBackup/C/D"]) is True
    assert more.updated == ["/mnt/more/A/B"] and music.updated == ["/mnt/musicBackup/C/D"]

    assert client.trigger_folder_scan(["/mnt/musicBackup/E/F", "/nowhere/G"]) is False
    assert music.updated == ["/mnt/musicBackup/C/D"], "nothing triggered when one folder has no section"
