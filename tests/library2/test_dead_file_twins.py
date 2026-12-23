"""A Dead File whose song is right there: the finding says where, and "use
the file that's there" makes them one (core/library2/dead_file_twins)."""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from core.library2 import dead_file_twins as twins
from database.music_database import MusicDatabase


class _Config:
    def __init__(self, root):
        self.values = {"library.music_paths": [root], "soulseek.transfer_path": root}

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture()
def lib(tmp_path, monkeypatch):
    root = tmp_path / "music"
    root.mkdir()
    (root / "keep.txt").write_text("x")
    config = _Config(str(root))
    monkeypatch.setattr("core.settings.config_manager", config, raising=False)
    db = MusicDatabase(database_path=str(tmp_path / "music.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    return {"db": db, "root": root, "config": config}


def _album(conn, title="FS3: VIRTUA CLOUDS 3", artist="FIGURE SKATER"):
    ar = conn.execute("SELECT id FROM lib2_artists WHERE name=?", (artist,)).fetchone()
    ar = ar[0] if ar else conn.execute("INSERT INTO lib2_artists(name) VALUES(?)", (artist,)).lastrowid
    return conn.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,?)",
                        (ar, title)).lastrowid


def _track(conn, album, title="Camu tao - death", n=4, duration=201000, plays=0):
    return conn.execute(
        "INSERT INTO lib2_tracks(album_id,title,track_number,disc_number,duration,play_count)"
        " VALUES(?,?,?,1,?,?)", (album, title, n, duration, plays)).lastrowid


def _file(conn, track, path, state="active", size=7):
    return conn.execute(
        "INSERT INTO lib2_track_files(track_id,path,size,format,is_primary,file_state)"
        " VALUES(?,?,?,'mp3',1,?)", (track, str(path), size, state)).lastrowid


def _disk(lib, rel, data=b"mp3data"):
    path = lib["root"] / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _seed_twins(lib, *, twin_n=4, twin_title="Camu tao - death", twin_duration=201500,
                same_album=True, years=(None, None)):
    """the old track (dead record, plays on it) and a second track of the
    same song that a scan made when the file turned up under a new name"""
    live = _disk(lib, "FIGURE SKATER/FS3 VIRTUA CLOUDS 3/04 Camu tao - death.mp3")
    with closing(lib["db"]._get_connection()) as conn:
        album = _album(conn)
        old = _track(conn, album, plays=12)
        dead = _file(conn, old, lib["root"] / "FIGURE SKATER/FS3: VIRTUA CLOUDS 3/04 - Camu tao - death.mp3",
                     state="missing_confirmed", size=9)
        other_album = album if same_album else _album(conn, "FS3 VIRTUA CLOUDS 3")
        for album_id, year in zip((album, other_album), years, strict=True):
            if year:
                conn.execute("UPDATE lib2_albums SET year=? WHERE id=?", (year, album_id))
        new = _track(conn, other_album, title=twin_title, n=twin_n, duration=twin_duration, plays=3)
        live_id = _file(conn, new, live)
        conn.execute("INSERT INTO lib2_media_server_mappings(entity_type,entity_id,server_source,server_id)"
                     " VALUES('track',?,'navidrome','nd-2')", (new,))
        conn.commit()
    return {"old": old, "new": new, "dead": dead, "live": live, "live_id": live_id}


def _twin(lib, file_id, **kw):
    with closing(lib["db"]._get_connection()) as conn:
        return twins.find_live_twin(conn, file_id, **kw)


def test_a_second_track_of_the_same_song_is_found_and_folded_into_the_old_one(lib):
    s = _seed_twins(lib)
    twin = _twin(lib, s["dead"])
    assert twin and twin["kind"] == twins.TWIN_TRACK and twin["track_id"] == s["new"]
    assert twin["live_path"] == str(s["live"])

    out = twins.use_live_file(lib["db"], s["dead"])
    assert out["success"] and out["action"] == "folded_twin"
    with closing(lib["db"]._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_tracks WHERE id=?", (s["new"],)).fetchone()[0] == 0
        files = {r["id"]: (r["track_id"], r["file_state"]) for r in conn.execute(
            "SELECT id, track_id, file_state FROM lib2_track_files")}
        assert files[s["live_id"]] == (s["old"], "active"), "the live file is the old track's now"
        assert files[s["dead"]][1] == "deleted"
        plays = conn.execute("SELECT play_count FROM lib2_tracks WHERE id=?", (s["old"],)).fetchone()[0]
        assert plays == 15, "the plays of both records are kept"
        mapped = conn.execute("SELECT entity_id FROM lib2_media_server_mappings WHERE server_id='nd-2'"
                              ).fetchone()[0]
        assert mapped == s["old"], "the server's id for the song follows it"
    assert s["live"].exists(), "no file is ever touched"


def test_another_track_number_is_another_song(lib):
    s = _seed_twins(lib, twin_n=5)
    assert _twin(lib, s["dead"]) is None
    assert not twins.use_live_file(lib["db"], s["dead"])["success"]


def test_a_length_far_off_is_another_recording(lib):
    s = _seed_twins(lib, twin_duration=260000)
    assert _twin(lib, s["dead"]) is None


def test_another_title_is_another_song(lib):
    s = _seed_twins(lib, twin_title="Camu tao - life")
    assert _twin(lib, s["dead"]) is None


def test_an_album_row_of_the_same_name_counts_as_the_same_album(lib):
    """the scan that adopted the file made its own album row for it"""
    s = _seed_twins(lib, same_album=False)
    assert _twin(lib, s["dead"])["track_id"] == s["new"]


def test_an_album_of_the_same_name_from_another_year_is_another_release(lib):
    """#2110: two releases of one name are two releases"""
    s = _seed_twins(lib, same_album=False, years=(1994, 2008))
    assert _twin(lib, s["dead"]) is None


def test_two_twins_are_a_question_not_an_answer(lib):
    s = _seed_twins(lib)
    other = _disk(lib, "FIGURE SKATER/FS3 copy/04 Camu tao - death.mp3")
    with closing(lib["db"]._get_connection()) as conn:
        album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (s["old"],)).fetchone()[0]
        _file(conn, _track(conn, album, duration=201200), other)
        conn.commit()
    assert _twin(lib, s["dead"]) is None


def test_a_spare_record_of_a_track_that_has_its_file_is_dropped(lib):
    live = _disk(lib, "A/B/01 - Song.mp3")
    with closing(lib["db"]._get_connection()) as conn:
        track = _track(conn, _album(conn, "B", "A"), title="Song", n=1)
        dead = _file(conn, track, lib["root"] / "A/Old/01 - Song (old).mp3", state="missing_confirmed")
        keep = _file(conn, track, live)
        conn.commit()
    twin = _twin(lib, dead)
    assert twin["kind"] == twins.SAME_TRACK and twin["file_id"] == keep
    out = twins.use_live_file(lib["db"], dead)
    assert out["action"] == "dropped_spare_record"
    with closing(lib["db"]._get_connection()) as conn:
        states = dict(conn.execute("SELECT id, file_state FROM lib2_track_files").fetchall())
    assert states == {dead: "deleted", keep: "active"}


def test_a_record_a_fallback_finds_is_pointed_at_its_file(lib):
    """"use the file that's there" on a finding whose file turns out to be
    there, renamed: the record names it, live again, same record"""
    live = _disk(lib, "FIGURE SKATER/FS3 VIRTUA CLOUDS 3/04 Camu tao - death.mp3")
    stored = "FIGURE SKATER/FS3: VIRTUA CLOUDS 3/04 - Camu tao - death.mp3"
    with closing(lib["db"]._get_connection()) as conn:
        track = _track(conn, _album(conn))
        dead = _file(conn, track, stored, state="missing_confirmed")
        conn.commit()
    out = twins.use_live_file(lib["db"], dead)
    assert out["action"] == "found_again" and out["live_path"] == str(live)
    with closing(lib["db"]._get_connection()) as conn:
        row = conn.execute("SELECT path, file_state FROM lib2_track_files WHERE id=?", (dead,)).fetchone()
    assert tuple(row) == ("FIGURE SKATER/FS3 VIRTUA CLOUDS 3/04 Camu tao - death.mp3", "active"), \
        "the record keeps its own spelling (relative here), now naming the real file"


def test_where_looked_is_the_absolute_path_under_each_library_folder(lib):
    assert twins.where_looked("A/B/c.mp3", lib["config"]) == [str(lib["root"] / "A" / "B" / "c.mp3")]
    assert twins.where_looked("/abs/c.mp3", lib["config"]) == ["/abs/c.mp3"]


def test_the_dead_file_finding_says_where_it_looked_and_where_the_song_is(lib):
    from core.repair_jobs.dead_file_cleaner import file_dead_findings
    s = _seed_twins(lib)
    made = []
    subject = {"file_id": s["dead"], "track_id": s["old"], "title": "Camu tao - death",
               "artist_name": "FIGURE SKATER", "path": "FIGURE SKATER/gone/04.mp3"}
    file_dead_findings(lambda **kw: made.append(kw) or True, [subject],
                       db=lib["db"], config_manager=lib["config"])
    details = made[0]["details"]
    assert details["looked_at"] == [str(lib["root"] / "FIGURE SKATER" / "gone" / "04.mp3")]
    assert details["live_twin"]["path"] == str(s["live"])
    assert "Use the file that's there" in made[0]["description"]


def test_the_finding_fix_uses_the_file_that_is_there(lib):
    from core.repair_worker import DEAD_FILE_USE_LIVE_ACTION, RepairWorker
    s = _seed_twins(lib)
    worker = RepairWorker.__new__(RepairWorker)
    worker.db = lib["db"]
    worker._config_manager = lib["config"]
    worker.transfer_folder = str(lib["root"])
    out = worker._fix_dead_file("track", f"lib2:{s['old']}", str(lib["root"] / "gone.mp3"), {
        "_fix_action": DEAD_FILE_USE_LIVE_ACTION, "library_v2": {"file_id": s["dead"]}})
    assert out["success"] and out["action"] == "folded_twin"


def test_a_rescan_settles_a_clear_twin_by_itself(lib, monkeypatch):
    """Dead File Cleaner's rescan: one clear twin (same album, number, title,
    length) is settled without anyone asking; the dead record never becomes
    a finding"""
    from core.library2 import paths
    real = paths.resolve_lib2_path
    monkeypatch.setattr(paths, "resolve_lib2_path", lambda p, config_manager=None: real(p, lib["config"]))
    from core.library2.scan import rescan_files
    s = _seed_twins(lib)
    with closing(lib["db"]._get_connection()) as conn:
        conn.execute("UPDATE lib2_track_files SET file_state='active' WHERE id=?", (s["dead"],))
        conn.commit()
    stats = rescan_files(lib["db"], file_ids=[s["dead"], s["live_id"]], outage_guard=False)
    assert stats.get("dead_twins_settled") == 1
    with closing(lib["db"]._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0] == 1
        assert conn.execute("SELECT track_id FROM lib2_track_files WHERE id=?",
                            (s["live_id"],)).fetchone()[0] == s["old"]


def test_a_rescan_leaves_a_twin_known_only_by_bytes_for_a_person(lib):
    """no track number on the dead track: the bytes agree, but the scan only
    folds by itself when the number does. the finding offers it instead"""
    s = _seed_twins(lib)
    with closing(lib["db"]._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET track_number=NULL WHERE id=?", (s["old"],))
        conn.execute("UPDATE lib2_track_files SET size=7 WHERE id=?", (s["dead"],))
        conn.commit()
    assert _twin(lib, s["dead"], strict=True) is None
    assert _twin(lib, s["dead"])["track_id"] == s["new"]


def test_details_json_round_trips(lib):
    s = _seed_twins(lib)
    assert json.loads(json.dumps(_twin(lib, s["dead"])))["kind"] == "twin_track"


def _scan_lib(lib, monkeypatch):
    from core.library2 import paths
    real = paths.resolve_lib2_path
    monkeypatch.setattr(paths, "resolve_lib2_path", lambda p, config_manager=None: real(p, lib["config"]))
    healthy = paths.missing_path_root_is_healthy
    monkeypatch.setattr(paths, "missing_path_root_is_healthy",
                        lambda p, config_manager=None: healthy(p, lib["config"]))


def test_a_rescan_points_a_record_a_fallback_finds_at_the_file(lib, monkeypatch):
    """the report's own record: a made-up path the resolver now finds. the
    scan brings it back and the record names the real file from then on"""
    _scan_lib(lib, monkeypatch)
    from core.library2.scan import rescan_files
    _disk(lib, "FIGURE SKATER/FS3 VIRTUA CLOUDS 3/04 Camu tao - death.mp3")
    with closing(lib["db"]._get_connection()) as conn:
        track = _track(conn, _album(conn))
        dead = _file(conn, track, "FIGURE SKATER/FS3: VIRTUA CLOUDS 3/04 - Camu tao - death.mp3",
                     state="missing_confirmed")
        conn.commit()
    stats = rescan_files(lib["db"], file_ids=[dead], outage_guard=False)
    assert stats["recovered"] == 1 and stats["path_repointed"] == 1
    with closing(lib["db"]._get_connection()) as conn:
        row = conn.execute("SELECT path, file_state FROM lib2_track_files WHERE id=?", (dead,)).fetchone()
    assert tuple(row) == ("FIGURE SKATER/FS3 VIRTUA CLOUDS 3/04 Camu tao - death.mp3", "active")


def test_a_drive_that_is_away_never_folds_anything(lib, monkeypatch):
    s = _seed_twins(lib)
    out = twins.settle_unambiguous(lib["db"], [{"id": s["dead"], "track_id": s["old"],
                                                 "path": "/gone/x.mp3"}],
                                   root_healthy=lambda p: False)
    assert out == {}
    assert _twin(lib, s["dead"])["track_id"] == s["new"], "still there for a person to answer"
