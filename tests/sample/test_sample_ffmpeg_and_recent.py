"""discord report (Specialmed): sample studio's library panel said "search
failed" before any search, and every m4a said "analysis failed".

- the empty panel asked /api/library/recently-added for tracks, but that path
  is the dashboard's album rail and never answered with tracks
- decoding mp3/m4a/opus ran a bare "ffmpeg", which only works where ffmpeg is
  on PATH, not with the copy soulsync keeps in tools/
"""

from __future__ import annotations

import os

import pytest

from core.sample import analyze


def test_ffmpeg_on_path_wins(monkeypatch):
    monkeypatch.setattr(analyze.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    assert analyze.ffmpeg_bin() == "/usr/bin/ffmpeg"


def test_ffmpeg_falls_back_to_the_tools_copy(monkeypatch):
    monkeypatch.setattr(analyze.shutil, "which", lambda name: None)
    tools = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(analyze.__file__)))), "tools")
    want = os.path.join(tools, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    monkeypatch.setattr(analyze.os.path, "isfile", lambda p: p == want)
    assert analyze.ffmpeg_bin() == want


def test_no_ffmpeg_says_so(monkeypatch):
    monkeypatch.setattr(analyze.shutil, "which", lambda name: None)
    monkeypatch.setattr(analyze.os.path, "isfile", lambda p: False)
    with pytest.raises(RuntimeError, match="ffmpeg isn't installed"):
        analyze.ffmpeg_bin()


def test_lossy_decode_runs_the_found_ffmpeg(monkeypatch, tmp_path):
    song = tmp_path / "song.m4a"
    song.write_bytes(b"x")
    monkeypatch.setattr(analyze, "ffmpeg_bin", lambda: "/opt/soulsync/tools/ffmpeg")
    ran = {}

    class _Proc:
        returncode = 1
        stdout = b""
        stderr = b"nope"

    def fake_run(cmd, **kw):
        ran["cmd"] = cmd
        return _Proc()

    monkeypatch.setattr(analyze.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError):
        analyze.decode_mono(str(song))
    assert ran["cmd"][0] == "/opt/soulsync/tools/ffmpeg"


def test_render_decodes_with_the_found_ffmpeg(monkeypatch, tmp_path):
    from core.sample import render

    song = tmp_path / "song.m4a"
    song.write_bytes(b"not audio")
    monkeypatch.setattr(render, "ffmpeg_bin", lambda: "/opt/soulsync/tools/ffmpeg")
    ran = []

    class _Proc:
        returncode = 1
        stdout = b""
        stderr = b"nope"

    monkeypatch.setattr(render.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or _Proc())
    with pytest.raises(RuntimeError):
        render.decode_stereo(str(song))
    with pytest.raises(RuntimeError):
        render.decode_region(str(song), 0, 1)
    assert [cmd[0] for cmd in ran] == ["/opt/soulsync/tools/ffmpeg"] * 2


def test_recent_library_tracks_are_serialized_tracks(monkeypatch):
    import api.sample as sample_api

    asked = {}

    class _DB:
        def api_get_recently_added(self, entity_type, limit):
            asked.update(entity_type=entity_type, limit=limit)
            return [{"id": 7, "title": "ISSA", "artist_name": "Sido", "duration": 144000}]

    monkeypatch.setattr(sample_api, "get_database", lambda: _DB())
    tracks = sample_api.recent_library_tracks(50)
    assert asked == {"entity_type": "tracks", "limit": 50}
    assert tracks[0]["id"] == "7" and tracks[0]["title"] == "ISSA"


def _traced(db):
    """a raw connection to ``db`` that records every statement it runs."""
    seen = []
    conn = db._open_connection()
    conn.set_trace_callback(seen.append)
    return conn, seen


def test_recent_tracks_walk_the_added_index_and_keep_the_order(tmp_path, monkeypatch):
    """review 5 perf: ORDER BY COALESCE(added_at, updated_at) matched no index,
    so the panel read and sorted every owned track (6 s on 300k). the newest
    ids now come off idx_lib2_tracks_added_order, and the order is the same."""
    from core.library2.queries import ensure_song_sort_indexes
    from database.music_database import MusicDatabase
    from tests.lib2_seed import track

    db = MusicDatabase(str(tmp_path / "music.db"))
    with db._get_connection() as conn:
        old = track(conn, "A", "Old", "old", path="/m/old.flac", added_at="2026-01-01 00:00:00")
        new = track(conn, "A", "New", "new", path="/m/new.flac", added_at="2026-03-01 00:00:00")
        tie_low = track(conn, "B", "Tie", "tie1", path="/m/t1.flac", added_at="2026-02-01 00:00:00")
        tie_high = track(conn, "B", "Tie", "tie2", path="/m/t2.flac", added_at="2026-02-01 00:00:00")
        # no added_at: it still sorts by updated_at, between new and the ties
        undated = track(conn, "C", "Undated", "undated", path="/m/u.flac")
        conn.execute("UPDATE lib2_tracks SET added_at = NULL, updated_at = '2026-02-15 00:00:00'"
                     " WHERE id = ?", (undated,))
        # a catalogue row with no file is nobody's recent addition
        track(conn, "D", "Wanted", "wanted", owned=False, added_at="2026-04-01 00:00:00")
        ensure_song_sort_indexes(conn)
        conn.commit()

    conn, seen = _traced(db)
    monkeypatch.setattr(db, "_get_connection", lambda: conn)
    rows = db.api_get_recently_added("tracks", limit=10)
    query = next(s for s in seen if "lib2_tracks e" in s)
    plan = [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + query)]
    assert any("idx_lib2_tracks_added_order" in p for p in plan), plan
    assert not any(p.startswith("SCAN e") for p in plan), plan

    # same order as before; a tie on added_at now breaks newest id first
    assert [int(r["id"]) for r in rows] == [new, undated, tie_high, tie_low, old]
    assert rows[0]["file_path"] == "/m/new.flac" and rows[0]["album_title"] == "New"


def test_recent_tracks_look_each_one_up_instead_of_reading_every_file(tmp_path, monkeypatch):
    """from 3.51 sqlite makes a join of a one-table EXISTS and builds a bloom
    filter over every file before it looks at the first track: 1.5 s for the
    newest 50 of 300k songs, only with docker's sqlite. a LIMIT inside keeps it
    an EXISTS. a small library doesn't show it, so this checks the text"""
    from core.library2.queries import ensure_song_sort_indexes
    from database.music_database import MusicDatabase
    from tests.lib2_seed import track

    db = MusicDatabase(str(tmp_path / "music.db"))
    with db._get_connection() as conn:
        for n in range(5):
            track(conn, "A", "Album", f"t{n}", path=f"/m/{n}.flac", added_at=f"2026-01-0{n + 1} 00:00:00")
        ensure_song_sort_indexes(conn)
        conn.commit()
    conn, seen = _traced(db)
    monkeypatch.setattr(db, "_get_connection", lambda: conn)
    assert len(db.api_get_recently_added("tracks", limit=3)) == 3
    query = next(s for s in seen if "lib2_tracks e" in s)
    inside = query[query.index("EXISTS (SELECT 1 FROM lib2_track_files owned_f"):]
    assert "LIMIT 1)" in inside[:inside.index("ORDER BY")]
