"""#2961: an album downloaded song by song has a track gain in every file, so
the loudness check never visited it and it never got an album gain."""

import json
import shutil
import subprocess

import pytest

from core import loudness as L
from core.library2 import loudness_worker as W
from core.replaygain import read_replaygain_tags, write_album_gain, write_replaygain_tags


def _album(conn, paths, gains):
    """an album whose files already carry these track gains, primary files"""
    album = conn.execute("SELECT id FROM lib2_albums WHERE title='Views'").fetchone()[0]
    tracks = [r[0] for r in conn.execute(
        "SELECT id FROM lib2_tracks WHERE album_id=? ORDER BY track_number", (album,)).fetchall()]
    for number in range(len(tracks), len(paths)):
        tracks.append(conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number, duration) "
                                   "VALUES(?, ?, ?, 200000)", (album, f"Extra {number}", 90 + number)).lastrowid)
    marks = ",".join("?" * len(tracks))
    conn.execute(f"DELETE FROM lib2_track_files WHERE track_id IN ({marks})", tracks)
    conn.execute(f"UPDATE lib2_tracks SET duration=200000 WHERE id IN ({marks})", tracks)
    files = []
    for track, path, gain in zip(tracks, paths, gains):
        files.append((track, _own(conn, track, path, gain)))
    conn.commit()
    return album, files


def _own(conn, track, path, gain, album_gain=None):
    tags = {"replaygain_track_gain": f"{gain:+.2f} dB", "replaygain_track_peak": "0.9"}
    if album_gain is not None:
        tags["replaygain_album_gain"] = f"{album_gain:+.2f} dB"
    fid = conn.execute("INSERT INTO lib2_track_files(track_id, path, format, is_primary, tags_json) "
                       "VALUES(?, ?, 'flac', 1, ?)", (track, path, json.dumps(tags))).lastrowid
    conn.commit()
    return fid


def _no_ffmpeg(path):
    raise AssertionError("ffmpeg isn't needed: every song has a gain")


def _run(db, album, **kw):
    return W.measure_album(db, album, measure=_no_ffmpeg, resolve=lambda p: p, reference=-18.0, **kw)


def test_an_album_with_track_gains_only_is_visited_once(legacy_db, imported_conn):
    album, files = _album(imported_conn, ["/m/1.flac", "/m/2.flac"], [-8.0, -4.0])
    assert W.next_album_without_gain(imported_conn, 0) == album
    assert _run(legacy_db, album)["album"] == 2
    assert W.next_album_without_gain(imported_conn, 0) is None
    gains = {v["album_gain"] for v in L.for_files(imported_conn, [f[1] for f in files], reference=-18.0).values()}
    assert len(gains) == 1 and -8.0 < gains.pop() < -4.0


def test_the_worker_takes_albums_after_songs(legacy_db, imported_conn):
    album, _ = _album(imported_conn, ["/m/1.flac", "/m/2.flac"], [-8.0, -4.0])
    # nothing left without a gain of its own
    imported_conn.execute("UPDATE lib2_track_files SET tags_json='{\"replaygain_track_gain\": \"-5 dB\"}' "
                          "WHERE tags_json IS NULL OR tags_json NOT LIKE '%replaygain%'")
    imported_conn.commit()
    worker = W.LoudnessWorker(legacy_db)
    seen = []
    while (job := worker._next()) is not None:
        seen.append(job)
        assert len(seen) < 20
    assert (album, None) in seen


def test_the_songs_are_walked_once_a_pass_not_for_every_album(legacy_db, monkeypatch):
    walks, albums = [], [7, 8, 9]
    monkeypatch.setattr(W, "next_backlog_file", lambda conn, after, now=None, skip=None: walks.append(after))
    monkeypatch.setattr(W, "next_album_without_gain",
                        lambda conn, after: next((a for a in albums if a > after), None))
    worker = W.LoudnessWorker(legacy_db)
    assert [worker._next() for _ in range(4)] == [(7, None), (8, None), (9, None), None]
    assert len(walks) == 1
    # the next pass looks at everything again
    assert worker._next() == (7, None)
    assert walks == [0, 0]


@pytest.mark.parametrize("gains, albums", [([-8.0], None), ([-8.0, -4.0], [-6.0, -6.0])])
def test_a_single_and_a_tagged_album_are_not(imported_conn, gains, albums):
    album, files = _album(imported_conn, [f"/m/{i}.flac" for i in range(len(gains))], gains)
    for (track, fid), own in zip(files, albums or []):
        imported_conn.execute("UPDATE lib2_track_files SET tags_json=? WHERE id=?", (json.dumps(
            {"replaygain_track_gain": "-5 dB", "replaygain_album_gain": f"{own} dB"}), fid))
    imported_conn.commit()
    assert W.next_album_without_gain(imported_conn, 0) != album


def test_an_album_with_an_unmeasured_song_waits(imported_conn):
    album, files = _album(imported_conn, ["/m/1.flac", "/m/2.flac"], [-8.0, -4.0])
    imported_conn.execute("UPDATE lib2_track_files SET tags_json='{}' WHERE id=?", (files[0][1],))
    imported_conn.commit()
    assert W.next_album_without_gain(imported_conn, 0) != album


# ── into real files ──

def _flac(path, gain, album_gain=None):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                    str(path)], check=True)
    assert write_replaygain_tags(str(path), gain, -1.0, album_gain, -0.5 if album_gain is not None else None)
    return str(path)


@pytest.fixture
def writing(monkeypatch):
    monkeypatch.setattr(W, "writes_on", lambda config_manager=None: True)


def _tag(path):
    return L.from_tags(read_replaygain_tags(path))


def test_the_album_gain_goes_in_and_follows_a_new_song(legacy_db, imported_conn, tmp_path, writing):
    paths = [_flac(tmp_path / f"{i}.flac", g) for i, g in enumerate([-8.0, -4.0])]
    album, files = _album(imported_conn, paths, [-8.0, -4.0])
    assert _run(legacy_db, album, write_tags=True)["written"] == 2
    first = {_tag(p)["album_gain"] for p in paths}
    assert len(first) == 1 and None not in first
    # the songs' own gains are as they were
    assert [_tag(p)["track_gain"] for p in paths] == [-8.0, -4.0]

    # a third song arrives: the album is another one now
    third = _flac(tmp_path / "3.flac", -12.0)
    track = imported_conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number, duration) "
                                  "VALUES(?, 'Late', 99, 200000)", (album,)).lastrowid
    _own(imported_conn, track, third, -12.0)
    assert W.next_album_without_gain(imported_conn, 0) == album
    assert _run(legacy_db, album, write_tags=True)["written"] == 3
    second = {_tag(p)["album_gain"] for p in [*paths, third]}
    assert len(second) == 1 and second != first


def test_another_taggers_album_gain_stays(legacy_db, imported_conn, tmp_path, writing):
    theirs, ours = _flac(tmp_path / "1.flac", -8.0, -6.5), _flac(tmp_path / "2.flac", -4.0)
    album, files = _album(imported_conn, [theirs, ours], [-8.0, -4.0])
    imported_conn.execute("UPDATE lib2_track_files SET tags_json=? WHERE id=?", (json.dumps(
        {"replaygain_track_gain": "-8 dB", "replaygain_album_gain": "-6.5 dB"}), files[0][1]))
    imported_conn.commit()
    _run(legacy_db, album, write_tags=True)
    _run(legacy_db, album, write_tags=True)
    assert _tag(theirs)["album_gain"] == -6.5
    assert _tag(ours)["album_gain"] is not None


def test_turned_on_later_the_album_gains_are_queued(legacy_db, imported_conn):
    album, files = _album(imported_conn, ["/m/1.flac", "/m/2.flac"], [-8.0, -4.0])
    _run(legacy_db, album)
    assert {r["file_id"] for r in W.next_unwritten(imported_conn, 0)} >= {f[1] for f in files}


@pytest.mark.parametrize("ext", ["flac", "mp3", "m4a", "opus", "ogg"])
def test_a_new_track_gain_takes_the_old_album_gain_off(tmp_path, ext):
    path = _flac(tmp_path / f"song.{ext}", -8.0, -6.0)
    assert _tag(path)["album_gain"] == -6.0
    assert write_replaygain_tags(path, -5.0, -1.0, new_track_gain=True)
    assert _tag(path) == {"track_gain": -5.0, "track_peak": _tag(path)["track_peak"],
                          "album_gain": None, "album_peak": None}
    assert write_album_gain(path, -7.0, -0.5)
    assert _tag(path)["album_gain"] == -7.0 and _tag(path)["track_gain"] == -5.0
