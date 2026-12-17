"""A music library folder taken out on purpose (#2827): its records are
confirmed only when asked, only under that folder, and a file that is
somewhere else is followed or folded, never confirmed."""

from __future__ import annotations

from contextlib import closing

import pytest

from core.library2 import removed_root as rr
from core.library2 import scan
from database.music_database import MusicDatabase


class _Config:
    def __init__(self, values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture()
def lib(tmp_path, monkeypatch):
    kept = tmp_path / "music"
    kept.mkdir()
    (kept / "keep.txt").write_text("x")
    removed = tmp_path / "music2"          # out of settings, unmounted: not on disk
    away = tmp_path / "music3"             # still in settings, the share dropped
    config = _Config({"soulseek.transfer_path": str(kept),
                      "library.music_paths": [str(kept), str(away)]})
    monkeypatch.setattr("core.settings.config_manager", config, raising=False)
    db = MusicDatabase(database_path=str(tmp_path / "music.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    synced = []
    monkeypatch.setattr("core.library2.monitor_sync.sync_scanned_tracks_wishlist",
                        lambda _db, ids, profile_id=1: synced.append((profile_id, sorted(ids)))
                        or {"tracks": len(ids), "mirrored": len(ids)})
    return {"db": db, "kept": kept, "removed": removed, "away": away, "synced": synced}


def _album(conn, title, artist="Artist"):
    ar = conn.execute("SELECT id FROM lib2_artists WHERE name=?", (artist,)).fetchone()
    ar = ar[0] if ar else conn.execute("INSERT INTO lib2_artists(name) VALUES(?)",
                                       (artist,)).lastrowid
    return conn.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,?)",
                        (ar, title)).lastrowid


def _track(conn, album, title, n, monitored=0):
    return conn.execute(
        "INSERT INTO lib2_tracks(album_id,title,track_number,disc_number,duration,monitored)"
        " VALUES(?,?,?,1,200000,?)", (album, title, n, monitored)).lastrowid


def _file(conn, track, path, size=7, state="active"):
    return conn.execute(
        "INSERT INTO lib2_track_files(track_id,path,size,format,is_primary,file_state)"
        " VALUES(?,?,?,'mp3',1,?)", (track, str(path), size, state)).lastrowid


def _states(lib):
    with closing(lib["db"]._get_connection()) as conn:
        return {r["id"]: (r["file_state"] or "active", r["path"], r["track_id"])
                for r in conn.execute("SELECT id, file_state, path, track_id FROM lib2_track_files")}


def _seed(lib):
    """the reporter's library: songs only in the removed folder (one wanted),
    one also in the kept library as a second track, one moved into the kept
    library, a song on the dropped share, and the kept library's own song"""
    kept, removed, away = lib["kept"], lib["removed"], lib["away"]
    moved_live = kept / "Artist/Moved/01 Moved.mp3"
    moved_live.parent.mkdir(parents=True)
    moved_live.write_bytes(b"1234567")
    twin_live = kept / "Various/Shared Album/02 Shared Song.mp3"
    twin_live.parent.mkdir(parents=True)
    twin_live.write_bytes(b"twin-bytes")
    own_live = kept / "Artist/Own/01 Own.mp3"
    own_live.parent.mkdir(parents=True)
    own_live.write_bytes(b"own")
    with closing(lib["db"]._get_connection()) as conn:
        gone_album = _album(conn, "Gone")
        wanted = _track(conn, gone_album, "Wanted", 1, monitored=1)
        plain = _track(conn, gone_album, "Plain", 2)
        shared_album = _album(conn, "Shared")
        old_shared = _track(conn, shared_album, "Shared", 2, monitored=1)
        new_shared = _track(conn, shared_album, "Shared", 2)
        moved_track = _track(conn, _album(conn, "Moved"), "Moved", 1)
        away_track = _track(conn, _album(conn, "Away"), "Away", 1)
        own_track = _track(conn, _album(conn, "Own"), "Own", 1)
        ids = {
            "wanted": _file(conn, wanted, removed / "Gone Artist/Gone/01 Wanted.mp3"),
            "plain": _file(conn, plain, removed / "Gone Artist/Gone/02 Plain.mp3",
                           state="missing_suspected"),
            "shared": _file(conn, old_shared, removed / "Gone Artist/Shared/02 Shared.mp3", size=99),
            "twin": _file(conn, new_shared, twin_live, size=10),
            "moved": _file(conn, moved_track, removed / "Artist/Moved/01 Moved.mp3"),
            "away": _file(conn, away_track, away / "Away Artist/Away/01 Away.mp3"),
            "own": _file(conn, own_track, own_live, size=3),
        }
        from core.library2.monitor_rules import record_rule
        from core.library2.wanted import recompute_wanted
        for track in (wanted, old_shared):
            record_rule(conn, "track", track, True, "user_explicit")
        recompute_wanted(conn, track_ids=[wanted, plain, old_shared, new_shared,
                                          moved_track, away_track, own_track])
        conn.commit()
    return {**ids, "tracks": {"wanted": wanted, "plain": plain, "old_shared": old_shared,
                              "new_shared": new_shared, "moved": moved_track}}


def test_the_scan_alone_never_confirms_a_removed_folder(lib):
    """the reporter's 759 records: the folder is gone, so the guard reads it
    as storage that is away and nothing advances to confirmed"""
    s = _seed(lib)
    for _ in range(3):
        scan.rescan_files(lib["db"])
    states = _states(lib)
    for key in ("wanted", "plain", "away"):
        assert states[s[key]][0] != "missing_confirmed", key


def test_preview_counts_what_a_reconcile_would_do(lib):
    s = _seed(lib)
    before = _states(lib)
    out = rr.preview(lib["db"], str(lib["removed"]))
    assert out["files"] == 4 and out["open_files"] == 4 and out["tracks"] == 4
    # the moved file resolves in the kept library: there, left alone
    assert out["still_there"] == 1
    assert out["unavailable_files"] == 3 and out["unavailable_tracks"] == 3
    assert out["copy_elsewhere_tracks"] == 1 and out["twins_to_fold"] == 1
    assert out["lost_tracks"] == 2
    assert out["reacquire_tracks"] == 1, "only the wanted song with no copy is looked for again"
    assert out["released_tracks"] == 0
    assert _states(lib) == before, "a preview writes nothing"
    assert s


def test_reconcile_confirms_only_that_folder(lib):
    s = _seed(lib)
    out = rr.reconcile(lib["db"], str(lib["removed"]))
    states = _states(lib)
    assert states[s["wanted"]][0] == "missing_confirmed"
    assert states[s["plain"]][0] == "missing_confirmed"
    # the dropped share is still in settings: not this folder, never touched
    assert states[s["away"]][0] == "active"
    assert states[s["own"]][0] == "active"
    # the file that moved into the kept library is followed, not confirmed
    assert states[s["moved"]][0] == "active"
    assert states[s["moved"]][1] == str(lib["kept"] / "Artist/Moved/01 Moved.mp3")
    # the song with a second track in the kept library folds onto it
    assert states[s["shared"]][0] == "deleted"
    assert states[s["twin"]] == ("active", str(lib["kept"] / "Various/Shared Album/02 Shared Song.mp3"),
                                 s["tracks"]["old_shared"])
    assert out["confirmed"] == 2 and out["folded"] == 1 and out["repointed"] == 1
    # the songs that changed go to the wanted mirror, like Refresh & Scan
    assert lib["synced"] and s["tracks"]["wanted"] in lib["synced"][0][1]
    # nothing on disk was touched
    assert (lib["kept"] / "Various/Shared Album/02 Shared Song.mp3").exists()


def test_a_folder_still_in_settings_is_refused(lib):
    _seed(lib)
    for root in (lib["away"], lib["away"] / "Artist", lib["kept"]):
        with pytest.raises(rr.StillConfigured):
            rr.preview(lib["db"], str(root))
        with pytest.raises(rr.StillConfigured):
            rr.reconcile(lib["db"], str(root))
    assert rr.count_under(lib["db"], str(lib["away"] / "Away Artist"))["files"] == 0, (
        "a folder inside one still in settings has nothing to ask about")
    with pytest.raises(ValueError):
        rr.check_root("/")


def test_a_folder_holding_a_kept_one_only_takes_the_rest(lib):
    """removing a parent never reaches a library folder still in settings"""
    s = _seed(lib)
    rr.reconcile(lib["db"], str(lib["kept"].parent))
    states = _states(lib)
    assert states[s["away"]][0] == "active"
    assert states[s["own"]][0] == "active"
    assert states[s["wanted"]][0] == "missing_confirmed"


def test_count_under_is_records_only(lib):
    _seed(lib)
    assert rr.count_under(lib["db"], str(lib["removed"]))["files"] == 4
    # settings asks before it saves: the folder being taken out still counts
    assert rr.count_under(lib["db"], str(lib["away"]))["files"] == 1


def test_tools_lists_folders_removed_before(lib):
    _seed(lib)
    folders = rr.removed_folders(lib["db"])
    assert [f["root"] for f in folders] == [str(lib["removed"]).replace("\\", "/")]
    assert folders[0]["files"] == 4


def test_tools_skips_a_folder_whose_files_are_found(lib, tmp_path):
    """records under an old spelling of a folder that's still reachable are a
    move (Update File Locations), not a removed folder"""
    live = tmp_path / "elsewhere/Artist/Album/01 Song.mp3"
    live.parent.mkdir(parents=True)
    live.write_bytes(b"x")
    with closing(lib["db"]._get_connection()) as conn:
        _file(conn, _track(conn, _album(conn, "Album"), "Song", 1), live)
        conn.commit()
    assert rr.removed_folders(lib["db"]) == []


@pytest.fixture()
def api(lib):
    import time

    from flask import Flask, g

    from api import removed_root as endpoint

    endpoint._state.update({"status": "idle", "action": None, "result": None,
                            "error": None, "stop": False})
    endpoint.configure(get_database_=lambda: lib["db"])
    app = Flask(__name__)
    app.secret_key = "test"

    @app.before_request
    def _who():
        g.is_admin = True

    app.register_blueprint(endpoint.create_blueprint())
    client = app.test_client()

    def wait():
        for _ in range(400):
            state = client.get("/api/library/removed-folders/status").get_json()
            if state["status"] != "running":
                return state
            time.sleep(0.05)
        raise AssertionError("job never finished")
    return {"client": client, "wait": wait}


def test_the_endpoints_preview_then_reconcile(lib, api):
    s = _seed(lib)
    client = api["client"]
    refused = client.post("/api/library/removed-folders/preview", json={"root": str(lib["away"])})
    assert refused.status_code == 409 and refused.get_json()["configured"] is True
    assert client.post("/api/library/removed-folders/preview", json={}).status_code == 400

    assert client.post("/api/library/removed-folders/preview",
                       json={"root": str(lib["removed"])}).status_code == 200
    done = api["wait"]()
    assert done["status"] == "done" and done["result"]["unavailable_files"] == 3
    assert _states(lib)[s["wanted"]][0] == "active", "a preview confirms nothing"

    assert client.post("/api/library/removed-folders/reconcile",
                       json={"root": str(lib["removed"])}).status_code == 200
    done = api["wait"]()
    assert done["result"]["confirmed"] == 2
    assert _states(lib)[s["wanted"]][0] == "missing_confirmed"
    listed = client.get("/api/library/removed-folders").get_json()["folders"]
    assert listed == [], "nothing open is left under the folder"
