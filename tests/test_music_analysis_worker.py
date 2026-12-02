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


def make(db, analyze=None, written=None, **cfg):
    seen = []

    def fake(path):
        seen.append(path)
        return (analyze or (lambda p: _result()))(path)

    def write(path, bpm, key):
        (written if written is not None else []).append((path, bpm, key))
        return True
    w = worker.MusicAnalysisWorker(db, Settings(**cfg), analyze=fake, resolve=lambda p: p,
                                   write_tags=write, gate=lambda: None)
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
