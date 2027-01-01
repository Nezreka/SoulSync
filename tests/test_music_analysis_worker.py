"""the music analysis job: what it picks next, which bpm and key win, and
when it writes into a file."""

from __future__ import annotations

import json
import time

import numpy as np
import pytest

from core.analysis import features, sonic, worker
from database.music_database import MusicDatabase
from tests import lib2_seed as seed


def _result(bpm=128.0, key="Am", conf=0.8, vec=None):
    return {"duration_s": 200.0, "peak_db": -1.0, "leading_silence_s": 0.0, "trailing_silence_s": 0.0,
            "mix_in_s": 0.5, "mix_out_s": 199.0, "waveform": [1] * 200, "bpm": bpm,
            "bpm_confidence": conf, "key": key, "key_confidence": conf,
            "features": vec if vec is not None else list(np.random.default_rng(int(bpm)).normal(size=144)),
            "feature_version": features.FEATURE_VERSION, "camelot": features.CAMELOT.get(key)}


@pytest.fixture()
def db(tmp_path):
    d = MusicDatabase(str(tmp_path / "m.db"))
    from core.analysis.music_analysis import ensure_tables
    ensure_tables(d)
    sonic.reset()
    yield d
    sonic.reset()


def _files(db):
    with db._get_connection() as conn:
        return {r["track_id"]: r["id"] for r in conn.execute("SELECT id, track_id FROM lib2_track_files")}


class Settings:
    def __init__(self, **v):
        self.v = dict(v)

    def get(self, k, d=None):
        return self.v.get(k, d)

    def set(self, k, val):
        self.v[k] = val


def make(db, analyze=None, written=None, root_healthy=lambda p: False, **cfg):
    seen = []

    def fake(path):
        seen.append(path)
        return (analyze or (lambda p: _result()))(path)

    def write(path, bpm, key):
        (written if written is not None else []).append((path, bpm, key))
        return True
    w = worker.MusicAnalysisWorker(db, Settings(**cfg), analyze=fake, resolve=lambda p: p,
                                   write_tags=write, gate=lambda: None, root_healthy=root_healthy)
    return w, seen


# ── which bpm and key win ───────────────────────────────────────────────────

def test_a_sane_tag_wins_then_the_providers_then_the_analysis():
    r = _result(bpm=86.0, key="C")
    assert worker.choose(r, {"bpm": "128"}, 127.0)["bpm_source"] == "tag"
    assert worker.choose(r, {"bpm": "128"}, 127.0)["bpm"] == 128.0
    assert worker.choose(r, {"bpm": "9999"}, 127.0)["bpm_source"] == "metadata"
    assert worker.choose(r, {}, None) | {} == worker.choose(r, {}, None)
    got = worker.choose(r, {}, None)
    assert (got["bpm"], got["bpm_source"]) == (86.0, "analysis")


def test_a_key_tag_in_any_spelling_wins():
    r = _result(key="C")
    for tag, want in (("8A", "Am"), ("A minor", "Am"), ("Abm", "G#m"), (["Fmaj"], "F")):
        got = worker.choose(r, {"initialkey": tag}, None)
        assert (got["key"], got["key_source"]) == (want, "tag")
    got = worker.choose(r, {"initialkey": "nonsense"}, None)
    assert (got["key"], got["key_source"], got["camelot"]) == ("C", "analysis", "8B")


# ── the order ───────────────────────────────────────────────────────────────

def test_newest_first_then_new_arrivals_jump_the_backlog_then_a_play_jumps_everything(db):
    with db._get_connection() as conn:
        old = [seed.track(conn, "A", "Old", f"o{i}") for i in range(3)]
        conn.commit()
    w, seen = make(db)
    w.step()
    assert seen[-1].endswith(f"/{old[2]}.flac"), "the newest file goes first"
    with db._get_connection() as conn:
        new = seed.track(conn, "B", "New", "fresh")
        conn.commit()
    w.step()
    assert seen[-1].endswith(f"/{new}.flac"), "something added just now jumps the backlog"
    w.bump(old[0], _files(db)[old[0]])
    w.step()
    assert seen[-1].endswith(f"/{old[0]}.flac"), "a song someone played goes next"
    w.step()
    assert seen[-1].endswith(f"/{old[1]}.flac"), "then the backlog carries on, newest to oldest"
    assert not w.step() and w.waiting == "all caught up"


def test_an_analyzed_song_is_saved_with_where_each_answer_came_from(db):
    with db._get_connection() as conn:
        t = seed.track(conn, "A", "X", "s", bpm=127.0)
        conn.commit()
    w, _ = make(db, analyze=lambda p: _result(bpm=86.0, key="Am"))
    assert w.step()
    with db._get_connection() as conn:
        row = dict(conn.execute("SELECT * FROM lib2_music_analysis WHERE track_id = ?", (t,)).fetchone())
        emb = conn.execute("SELECT vector_blob, feature_version FROM sonic_embeddings WHERE track_id = ?",
                           (t,)).fetchone()
    assert (row["bpm"], row["bpm_source"], row["analysis_bpm"]) == (127.0, "metadata", 86.0)
    assert (row["musical_key"], row["key_source"]) == ("Am", "analysis")
    assert row["feature_version"] == features.FEATURE_VERSION
    assert len(np.frombuffer(emb[0], dtype="<f4")) == 144


def test_a_failure_is_retried_three_times_a_day_apart(db, monkeypatch):
    with db._get_connection() as conn:
        seed.track(conn, "A", "X", "broken")
        conn.commit()

    def boom(path):
        raise RuntimeError("bad file")
    w, seen = make(db, analyze=boom)
    assert w.step()
    fresh, _ = make(db, analyze=boom)  # a restart: no cursor to hide behind
    assert not fresh.step(), "it isn't tried again straight away"
    clock = [time.time() + worker.RETRY_AFTER_S + 5]
    monkeypatch.setattr(worker.time, "time", lambda: clock[0])
    w2, seen2 = make(db, analyze=boom)
    assert w2.step(), "a day later it gets another go"
    clock[0] += worker.RETRY_AFTER_S + 5
    w3, _ = make(db, analyze=boom)
    assert w3.step()
    clock[0] += worker.RETRY_AFTER_S + 5
    w4, _ = make(db, analyze=boom)
    assert not w4.step(), "three tries, then it's parked"


def test_no_room_waits_and_says_why(db):
    with db._get_connection() as conn:
        seed.track(conn, "A", "X", "s")
        conn.commit()
    w = worker.MusicAnalysisWorker(db, Settings(), analyze=lambda p: _result(), resolve=lambda p: p,
                                   gate=lambda: "a stream is being converted on the CPU")
    assert not w.step()
    assert w.waiting == "a stream is being converted on the CPU"


# ── writing into files ──────────────────────────────────────────────────────

def test_tags_go_only_into_new_files_and_only_what_is_missing(db):
    since = time.time() - 60
    with db._get_connection() as conn:
        old = seed.track(conn, "A", "X", "old")
        new = seed.track(conn, "A", "X", "new")
        tagged = seed.track(conn, "A", "X", "tagged")
        conn.execute("UPDATE lib2_track_files SET added_at = '2020-01-01 00:00:00' WHERE track_id = ?", (old,))
        conn.execute("UPDATE lib2_track_files SET tags_json = ? WHERE track_id = ?",
                     (json.dumps({"bpm": "120", "initialkey": "Am"}), tagged))
        conn.commit()
    written = []
    w, _ = make(db, written=written, **{worker.WRITE_SINCE_KEY: since})
    while w.step():
        pass
    paths = [p for p, _b, _k in written]
    assert any(p.endswith(f"/{new}.flac") for p in paths), "a new file gets its missing bpm and key"
    assert not any(p.endswith(f"/{old}.flac") for p in paths), "an old file is left alone by default"
    assert not any(p.endswith(f"/{tagged}.flac") for p in paths), "a file that has both is never touched"


def test_all_mode_writes_old_files_and_off_writes_none(db):
    with db._get_connection() as conn:
        old = seed.track(conn, "A", "X", "old")
        conn.execute("UPDATE lib2_track_files SET added_at = '2020-01-01 00:00:00' WHERE track_id = ?", (old,))
        conn.commit()
    written = []
    w, _ = make(db, written=written, **{worker.WRITE_KEY: "all"})
    w.step()
    assert written
    with db._get_connection() as conn:
        conn.execute("DELETE FROM lib2_music_analysis")
        conn.commit()
    written.clear()
    w, _ = make(db, written=written, **{worker.WRITE_KEY: "off"})
    w.step()
    assert not written


def test_an_unsure_answer_never_goes_into_a_file(db):
    with db._get_connection() as conn:
        seed.track(conn, "A", "X", "s")
        conn.commit()
    written = []
    w, _ = make(db, analyze=lambda p: _result(conf=0.2), written=written, **{worker.WRITE_KEY: "all"})
    w.step()
    assert not written


# ── sounds like ─────────────────────────────────────────────────────────────

def test_similar_songs_are_diverse_and_skip_other_copies(db):
    base = np.random.default_rng(1).normal(size=144)
    with db._get_connection() as conn:
        seed_id = seed.track(conn, "A", "One", "Song")
        same_artist = [seed.track(conn, "A", "Two", f"a{i}") for i in range(5)]
        copy = seed.track(conn, "A", "Live", "Song")
        others = [seed.track(conn, f"B{i}", "X", f"b{i}") for i in range(4)]
        far = [seed.track(conn, f"C{i}", "Y", f"c{i}") for i in range(6)]
        rng = np.random.default_rng(2)
        rows = [(seed_id, base)] + [(t, base + rng.normal(scale=0.05, size=144)) for t in same_artist + [copy]]
        rows += [(t, base + rng.normal(scale=0.2, size=144)) for t in others]
        rows += [(t, rng.normal(size=144) * 3) for t in far]
        for t, v in rows:
            worker.save(conn, t, 0, _result(vec=list(v)), worker.choose(_result(), {}, None))
        conn.commit()
    got = [r["track_id"] for r in sonic.similar_tracks(db, seed_id, limit=8)]
    assert copy not in got, "another copy of the same song isn't a suggestion"
    assert sum(1 for t in got if t in same_artist) == sonic.PER_ARTIST
    assert set(others) <= set(got)
    only_others = sonic.similar_tracks(db, seed_id, limit=5, other_artists_only=True)
    assert not {r["track_id"] for r in only_others} & set(same_artist + [copy])


# ── a drive that's gone, a run of failures ──────────────────────────────────

def _attempts(db):
    with db._get_connection() as conn:
        return {r[0]: r[1] for r in conn.execute("SELECT track_id, attempts FROM lib2_music_analysis")}


def test_a_file_that_cant_be_reached_isnt_a_failure_and_a_run_of_them_rests(db):
    """a nas that's off: every song failed in a tight loop, three passes
    later the whole library was parked for good"""
    with db._get_connection() as conn:
        tracks = [seed.track(conn, "A", "X", f"s{i}") for i in range(6)]
        conn.commit()
    w, seen = make(db)
    w._resolve = lambda p: None
    steps = 0
    while w.step():
        steps += 1
    assert steps == worker.UNREACHABLE_STREAK, "it rests after a few, not the whole library"
    assert not seen and not _attempts(db), "nothing was tried or counted against a file"
    assert "reachable" in w.waiting
    # the drive comes back: after the rest, the ones it skipped are looked at
    w._resolve = lambda p: p
    w._rest_until = 0
    w._unreachable.clear()
    for _ in range(2):  # the rest of this pass, then the next one from the top
        while w.step():
            pass
    assert {int(p.rsplit("/", 1)[1].split(".")[0]) for p in seen} == set(tracks)


def test_dead_records_on_a_drive_that_is_there_are_skipped_and_the_live_ones_analysed(db):
    """Discord, Dec 17: a library with thousands of stale records (renamed
    outside SoulSync, a server's made-up path) said "the music files aren't
    reachable right now" forever. three missing FILES in a row are not a
    missing drive: the library folder decides that"""
    with db._get_connection() as conn:
        live = [seed.track(conn, "A", "X", f"live{i}") for i in range(3)]
        dead = [seed.track(conn, "B", "Y", f"dead{i}") for i in range(10)]
        conn.commit()
    files = _files(db)
    w, seen = make(db, root_healthy=lambda p: True)
    w._resolve = lambda p: None if any(p.endswith(f"/{t}.flac") for t in dead) else p
    while w.step():
        pass
    assert w.waiting == "all caught up", "it never rested: the drive is there"
    assert {int(p.rsplit("/", 1)[1].split(".")[0]) for p in seen} == set(live)
    assert w.stats["missing"] == 10 and w.stats["unreachable"] == 0
    assert not _attempts(db).keys() & set(dead), "a missing file is not a failed song"
    # skipped for now, looked at again on a later pass
    assert {files[t] for t in dead} <= set(w._unreachable)


def test_files_the_scan_already_found_missing_are_not_asked_for(db):
    with db._get_connection() as conn:
        tracks = [seed.track(conn, "A", "X", f"s{i}") for i in range(3)]
        files = {r["track_id"]: r["id"] for r in conn.execute("SELECT id, track_id FROM lib2_track_files")}
        conn.execute("UPDATE lib2_track_files SET file_state='missing_confirmed' WHERE id=?", (files[tracks[0]],))
        conn.execute("UPDATE lib2_track_files SET file_state='missing_suspected' WHERE id=?", (files[tracks[1]],))
        conn.commit()
    w, seen = make(db)
    while w.step():
        pass
    assert [int(p.rsplit("/", 1)[1].split(".")[0]) for p in seen] == [tracks[2]]
    assert w.stats["unreachable"] == 0 and w.stats["missing"] == 0


def test_a_drive_that_goes_away_mid_song_isnt_a_failure(db):
    with db._get_connection() as conn:
        seed.track(conn, "A", "X", "s")
        conn.commit()
    gone = []

    def boom(path):
        gone.append(True)
        raise RuntimeError("ffmpeg: no such file")
    w, _ = make(db, analyze=boom)
    w._resolve = lambda p: None if gone else p
    assert w.step()
    assert not _attempts(db) and w.stats["unreachable"] == 1


def test_a_run_of_failures_rests_longer_each_time(db, monkeypatch):
    with db._get_connection() as conn:
        for i in range(worker.FAIL_STREAK * 2 + 1):
            seed.track(conn, "A", "X", f"s{i}")
        conn.commit()

    def boom(path):
        raise RuntimeError("bad")
    w, _ = make(db, analyze=boom)
    now = [time.time()]
    monkeypatch.setattr(worker.time, "time", lambda: now[0])
    n = 0
    while w.step():
        n += 1
    assert n == worker.FAIL_STREAK and "in a row failed" in w.waiting
    first = w._rest_until - now[0]
    now[0] = w._rest_until + 1
    while w.step():
        n += 1
    assert n == worker.FAIL_STREAK * 2
    assert w._rest_until - now[0] == pytest.approx(first * 2)


def test_the_backlog_starts_over_from_the_top_once_it_reaches_the_bottom(db, monkeypatch):
    """the cursor never went back up in a session: a failure due another go
    waited for a restart"""
    with db._get_connection() as conn:
        t = seed.track(conn, "A", "X", "s")
        conn.commit()
    tries = []

    def flaky(path):
        tries.append(path)
        if len(tries) == 1:
            raise RuntimeError("bad")
        return _result()
    w, _ = make(db, analyze=flaky)
    assert w.step() and not w.step()
    later = time.time() + worker.RETRY_AFTER_S + 5
    monkeypatch.setattr(worker.time, "time", lambda: later)
    assert w.step(), "a day later the same session gives it another go"
    assert len(tries) == 2 and _attempts(db)[t] == 0


def test_switched_off_means_off_even_as_text():
    w = worker.MusicAnalysisWorker(None, Settings(**{worker.ENABLED_KEY: "false"}))
    assert not w.enabled()
    w = worker.MusicAnalysisWorker(None, Settings(**{worker.ENABLED_KEY: True}))
    assert w.enabled()


# ── the live strip asks every few seconds ───────────────────────────────────

def test_status_counts_are_kept_a_little_while(db):
    """three COUNT(*)s over 300k rows every 3 s, per open pane"""
    with db._get_connection() as conn:
        seed.track(conn, "A", "X", "s")
        conn.commit()
    w, _ = make(db)
    opened = []
    real = db._get_connection

    def counting():
        opened.append(1)
        return real()
    # the live strip never waits on the count: the first ask has no numbers
    # yet and starts one in the background
    assert w.status(max_age=45)["total"] is None
    w._counts.settle()
    db._get_connection = counting
    try:
        st = w.status(max_age=45)
        assert not opened, "it counted again"
        assert st["total"] == 1
        w.status()  # asked for fresh numbers: it counts
        assert opened
    finally:
        del db._get_connection


# ── a song analysed on demand (a sonic adventure or radio from it) ────────────

def test_a_song_asked_for_is_analysed_now_and_joins_the_index_at_once(db):
    """a big library is a few percent analysed for weeks; a sonic adventure or
    a radio from a song the job hasn't reached analyses that song on the spot,
    and the live index has it without waiting for the 5 minute rebuild"""
    base = np.random.default_rng(1).normal(size=144)
    with db._get_connection() as conn:
        known = [seed.track(conn, f"K{i}", "X", f"k{i}") for i in range(6)]
        for i, t in enumerate(known):
            worker.save(conn, t, 0, _result(vec=list(base + i)), worker.choose(_result(), {}, None))
        late = seed.track(conn, "L", "New", "late")
        conn.commit()
    assert not sonic.in_index(db, late)            # built now, without it
    seen = []
    ok = worker.analyze_now(db, late, resolve=lambda p: p,
                            analyze=lambda p: seen.append(p) or _result(vec=list(base + 0.01)))
    assert ok is True and len(seen) == 1
    assert sonic.in_index(db, late)                # joined the live index, no rebuild
    near = [r["track_id"] for r in sonic.similar_tracks(db, late, limit=3)]
    assert near and near[0] == known[0]
    with db._get_connection() as conn:
        a = conn.execute("SELECT error, tags_written FROM lib2_music_analysis WHERE track_id = ?", (late,)).fetchone()
    assert a["error"] is None and a["tags_written"] == 0   # saved like the job does, no file written


def test_a_song_that_cant_be_analysed_now_says_no(db):
    with db._get_connection() as conn:
        t = seed.track(conn, "L", "New", "late")
        gone = seed.track(conn, "M", "Gone", "nofile", owned=False)
        conn.commit()
    assert worker.analyze_now(db, gone, resolve=lambda p: p, analyze=lambda p: _result()) is False

    def boom(p):
        raise RuntimeError("ffmpeg died")
    assert worker.analyze_now(db, t, resolve=lambda p: p, analyze=boom) is False
    assert worker.analyze_now(db, t, resolve=lambda p: None, analyze=lambda p: _result()) is False


# ── what people play, and files that were replaced ──────────────────────────
def _played(conn, track_id, when):
    conn.execute("INSERT INTO listening_history (title, artist, played_at, lib2_track_id) VALUES ('x', 'x', ?, ?)",
                 (when, track_id))


def test_songs_people_play_then_their_playlists_go_before_the_rest(db):
    with db._get_connection() as conn:
        songs = [seed.track(conn, "A", "Old", f"o{i}", legacy_track_id=f"srv-{i}") for i in range(6)]
        conn.execute("INSERT INTO mirrored_playlists (id, source, source_playlist_id, name) VALUES (1, 'file', 'x', 'x')")
        _played(conn, songs[0], "2026-12-01 10:00:00")
        _played(conn, songs[1], "2026-12-20 10:00:00")
        _played(conn, songs[1], "2024-01-01 10:00:00")
        for n, (link, kind) in enumerate((("srv-2", "server"), (str(songs[3]), "library"), (None, None))):
            conn.execute("INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, extra_data)"
                         " VALUES (1, ?, 'x', 'x', ?)",
                         (n, json.dumps({"library_track_id": link, "library_track_id_kind": kind})))
        conn.execute("INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, extra_data)"
                     " VALUES (1, 9, 'x', 'x', 'not json')")
        conn.commit()
    w, seen = make(db)
    while w.step():
        pass
    order = [int(p.rsplit("/", 1)[1].split(".")[0]) for p in seen]
    assert order == [songs[1], songs[0], songs[3], songs[2], songs[5], songs[4]]


def test_a_long_list_of_played_songs_is_worked_through_a_batch_at_a_time(db, monkeypatch):
    monkeypatch.setattr(worker, "WANTED_BATCH", 2)
    with db._get_connection() as conn:
        songs = [seed.track(conn, "A", "Old", f"o{i}") for i in range(7)]
        for i in range(5):
            _played(conn, songs[i], f"2026-12-0{i + 1} 10:00:00")
        conn.commit()
    looks = []
    real = worker.wanted_files
    monkeypatch.setattr(worker, "wanted_files", lambda *a, **k: looks.append(1) or real(*a, **k))
    w, seen = make(db)
    while w.step():
        pass
    order = [int(p.rsplit("/", 1)[1].split(".")[0]) for p in seen]
    assert order == [songs[4], songs[3], songs[2], songs[1], songs[0], songs[6], songs[5]]
    assert len(looks) == 3, "not looked up again for every song"


def test_a_played_song_that_cant_be_reached_doesnt_hold_up_the_others(db, monkeypatch):
    monkeypatch.setattr(worker, "WANTED_BATCH", 1)
    with db._get_connection() as conn:
        songs = [seed.track(conn, "A", "Old", f"o{i}") for i in range(4)]
        _played(conn, songs[0], "2026-12-01 10:00:00")
        _played(conn, songs[1], "2026-12-20 10:00:00")
        conn.commit()
    w, seen = make(db, root_healthy=lambda p: True)
    w._resolve = lambda p: None if p.endswith(f"/{songs[1]}.flac") else p
    for _ in range(4):
        assert w.step()
    order = [int(p.rsplit("/", 1)[1].split(".")[0]) for p in seen]
    assert order == [songs[0], songs[3], songs[2]]
    assert not w.step()


def _replace_file(conn, track_id, keep_old=False):
    if not keep_old:
        conn.execute("UPDATE lib2_track_files SET file_state = 'deleted', is_primary = 0 WHERE track_id = ?", (track_id,))
    return conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?, ?, 1)",
                        (track_id, f"/m/better/{track_id}.flac")).lastrowid


def test_a_song_whose_file_was_replaced_is_analysed_again(db):
    with db._get_connection() as conn:
        t = seed.track(conn, "A", "X", "s")
        conn.commit()
    w, seen = make(db)
    assert w.step() and not w.step()
    with db._get_connection() as conn:
        new = _replace_file(conn, t)
        conn.commit()
    assert w.step() and seen[-1] == f"/m/better/{t}.flac"
    with db._get_connection() as conn:
        assert conn.execute("SELECT file_id FROM lib2_music_analysis WHERE track_id = ?", (t,)).fetchone()[0] == new
    fresh, _ = make(db)
    assert not fresh.step(), "once"


def test_the_copy_that_plays_is_the_one_analysed_and_only_once(db):
    with db._get_connection() as conn:
        t = seed.track(conn, "A", "X", "s")
        conn.commit()
    w, _ = make(db)
    assert w.step()
    with db._get_connection() as conn:
        _replace_file(conn, t, keep_old=True)   # the better copy plays now, the old one stays
        conn.commit()
    again, seen = make(db)
    while again.step():
        pass
    assert seen == [f"/m/better/{t}.flac"]


def test_two_copies_that_both_say_they_play_dont_take_turns(db):
    with db._get_connection() as conn:
        t = seed.track(conn, "A", "X", "s")
        _replace_file(conn, t, keep_old=True)
        conn.commit()
        conn.execute("UPDATE lib2_track_files SET is_primary = 1")
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM lib2_track_files WHERE is_primary = 1").fetchone()[0] == 2
    w, _ = make(db)
    assert w.step()
    again, seen = make(db)
    assert not again.step() and not seen


def test_a_replacement_that_fails_gets_its_own_three_tries(db, monkeypatch):
    with db._get_connection() as conn:
        t = seed.track(conn, "A", "X", "s")
        conn.commit()
    w, _ = make(db)
    assert w.step()
    with db._get_connection() as conn:
        _replace_file(conn, t)
        conn.commit()

    def boom(path):
        raise RuntimeError("bad file")
    clock = [time.time()]
    monkeypatch.setattr(worker.time, "time", lambda: clock[0])
    tries = 0
    for _ in range(6):
        again, _seen = make(db, analyze=boom)
        tries += bool(again.step())
        clock[0] += worker.RETRY_AFTER_S + 5
    assert tries == 3


def test_a_song_given_up_on_gets_another_go_with_a_new_file(db, monkeypatch):
    with db._get_connection() as conn:
        t = seed.track(conn, "A", "X", "s")
        conn.commit()

    def boom(path):
        raise RuntimeError("bad file")
    clock = [time.time()]
    monkeypatch.setattr(worker.time, "time", lambda: clock[0])

    def tries():
        n = 0
        for _ in range(5):
            w, _seen = make(db, analyze=boom)
            n += bool(w.step())
            clock[0] += worker.RETRY_AFTER_S + 5
        return n
    assert tries() == 3
    with db._get_connection() as conn:
        _replace_file(conn, t)
        conn.commit()
    assert tries() == 3


def test_the_playlist_songs_drive_the_lookup_not_every_file(db):
    """for ORDER BY f.id the planner walked every file of the library newest
    first and looked each up among the playlist songs: 130-450 s on 1.2M
    files, with no playlist tracks at all. the songs drive the join"""
    statements = []
    with db._get_connection() as conn:
        for i in range(3):
            seed.track(conn, "A", "Old", f"o{i}")
        conn.commit()
        raw = getattr(conn, '_conn', None) or getattr(conn, 'connection', None) or conn
        raw.set_trace_callback(statements.append)
        worker.wanted_files(conn)
        raw.set_trace_callback(None)
        playlist_sql = next(s for s in statements if "mirrored_playlist_tracks" in s)
        plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + playlist_sql)]
    assert not any(step.startswith("SCAN f") for step in plan), plan
