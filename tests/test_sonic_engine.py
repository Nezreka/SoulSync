"""the sonic index: directions learned from the library's own records, songs
matched to a set of songs, and the path between two of them"""

from __future__ import annotations

import numpy as np
import pytest

from core.analysis import sonic
from core.analysis.features import FEEL

DB = object()


@pytest.fixture(autouse=True)
def _clean():
    sonic.reset()
    yield
    sonic.reset()


def _put(vecs, *, artist=None, title=None, bpm=None, camelot=None):
    """an index made by hand; the ids are 1, 2, 3 ... in order"""
    v = np.asarray(vecs, np.float32)
    v = v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)
    n = len(v)
    idx = sonic.Index(np.arange(1, n + 1, dtype=np.int64), v,
                      np.array(bpm if bpm is not None else [np.nan] * n, np.float32),
                      list(camelot or [None] * n),
                      np.array(artist if artist is not None else range(100, 100 + n), np.int64),
                      list(title or [f"song {i}" for i in range(n)]))
    sonic._index, sonic._index_db, sonic._stale_since = idx, DB, None
    return idx


def _arc(n, noise=0.0, seed=0):
    """n songs along a quarter circle, first to last"""
    t = np.linspace(0, np.pi / 2, n)
    out = np.stack([np.cos(t), np.sin(t), np.zeros(n), np.zeros(n)], axis=1)
    return out + np.random.default_rng(seed).normal(0, noise, out.shape)


# ── one index for the whole server ──────────────────────────────────────────

class _Handle:
    """what get_database() gives a thread: its own object, the same library"""
    def __init__(self, path):
        self.database_path = path


def test_every_thread_shares_one_index(monkeypatch):
    built = []
    monkeypatch.setattr(sonic, "build", lambda db, **k: built.append(db) or object())
    first = sonic.get_index(_Handle("/data/music.db"))
    assert sonic.get_index(_Handle("/data/music.db")) is first
    assert len(built) == 1
    assert sonic.get_index(_Handle("/data/other.db")) is not first


def test_threads_that_ask_at_once_wait_for_one_build(monkeypatch):
    import threading
    import time
    built = []

    def slow(db, **k):
        built.append(db)
        time.sleep(0.2)
        return object()
    monkeypatch.setattr(sonic, "build", slow)
    got = []
    threads = [threading.Thread(target=lambda: got.append(sonic.get_index(_Handle("/data/music.db"))))
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(built) == 1 and len(got) == 6 and len(set(map(id, got))) == 1


# ── the learned directions ──────────────────────────────────────────────────

def _library(records=120, songs=8, dims=20, seed=1):
    """records differ in the first 4 measures only; the rest is loud noise that
    changes from song to song"""
    rng = np.random.default_rng(seed)
    centre = np.zeros((records, dims))
    centre[:, :4] = rng.normal(0, 1.0, (records, 4))
    Z = np.repeat(centre, songs, axis=0) + rng.normal(0, 0.35, (records * songs, dims))
    Z[:, 4:] += rng.normal(0, 3.0, (records * songs, dims - 4))
    return Z.astype(np.float32), np.repeat(np.arange(records), songs)


def _same_record_at_5(Z, record, P):
    V = Z @ P
    V /= np.linalg.norm(V, axis=1, keepdims=True) + 1e-9
    S = V @ V.T
    np.fill_diagonal(S, -9)
    top = np.argsort(-S, axis=1)[:, :5]
    return float((record[top] == record[:, None]).mean())


def test_learning_beats_the_principal_directions_on_records_it_never_saw():
    Z, record = _library()
    train = record < 80
    P = sonic.learn(Z[train], record[train], dims=4)
    plain = sonic.project(Z[train], dims=4)
    learned = _same_record_at_5(Z[~train], record[~train], P)
    assert learned > 0.3
    assert learned > 3 * _same_record_at_5(Z[~train], record[~train], plain)


def test_a_small_library_has_nothing_to_learn_from():
    Z, record = _library(records=20)
    assert sonic.learn(Z, record) is None
    # songs with no album, or one or two on each, teach nothing either
    assert sonic.learn(Z, np.full(len(Z), -1)) is None
    assert sonic.learn(Z, np.arange(len(Z))) is None


def test_the_feel_columns_are_the_measures_they_say():
    """fingerprint() lists 144 numbers with no names; FEEL points into it. a
    bright hiss against a low hum has to say so in the right columns"""
    pytest.importorskip("librosa")
    from core.analysis.features import SR, chroma_of, fingerprint
    t = np.arange(SR * 6) / SR
    hum = (0.5 * np.sin(2 * np.pi * 50 * t)).astype(np.float32)
    hiss = np.random.default_rng(0).normal(0, 0.05, t.size).astype(np.float32)
    clicks = np.zeros(t.size, np.float32)
    for at in range(0, t.size, SR // 4):
        clicks[at:at + 60] = 0.9
    f = {n: fingerprint([y], SR, 120.0, 0.5, chroma_of([y], SR), k)
         for n, y, k in (("hum", hum, "Am"), ("hiss", hiss, "C"), ("clicks", clicks, "C"))}
    col = {n: {k: v[i] for k, i in FEEL.items()} for n, v in f.items()}
    assert len(f["hum"]) == 144
    assert col["hiss"]["bright"] > 0.3 > col["hum"]["bright"]
    assert col["hiss"]["noisy"] > col["hum"]["noisy"]
    assert col["hum"]["bass"] > 0.9 > col["hiss"]["bass"]
    assert col["clicks"]["drums"] > col["hum"]["drums"]
    assert col["hum"]["loud"] > col["hiss"]["loud"]
    assert col["clicks"]["range"] > col["hiss"]["range"]
    assert (col["hum"]["minor"], col["hiss"]["minor"]) == (1.0, 0.0)


# ── songs like a set of songs ───────────────────────────────────────────────

def test_a_playlist_of_two_kinds_wants_both_not_their_average():
    # 1, 2 ballads; 3, 4 house; 5 a ballad; 6 house; 7 sits right in between
    _put([[1, 0, 0], [1, .05, 0], [0, 1, 0], [.05, 1, 0], [1, .1, 0], [.1, 1, 0], [1, 1, 0]])
    out = sonic.match(DB, {1: 1, 2: 1, 3: 1, 4: 1}, limit=3)
    assert {out[0]["track_id"], out[1]["track_id"]} == {5, 6}
    assert {r["track_id"]: r["because"] for r in out[:2]} == {5: 2, 6: 4}


def test_a_radio_leans_on_the_song_that_counts_most():
    _put([[1, 0, 0], [0, 1, 0], [1, .2, 0], [.2, 1, 0]])
    assert [r["track_id"] for r in sonic.match(DB, {1: 1.0, 2: 0.3}, blend=True)] == [3, 4]
    assert [r["track_id"] for r in sonic.match(DB, {1: 0.3, 2: 1.0}, blend=True)] == [4, 3]


def test_match_leaves_out_what_it_was_told_to():
    _put([[1, 0], [1, .1], [1, .2], [1, .3], [1, .4], [1, .5]],
         artist=[1, 2, 3, 4, 5, 5], title=["a", "b", "c", "d", "e", "f"])
    ids = [r["track_id"] for r in sonic.match(DB, {1: 1}, exclude=[2], skip_artists=[3], allowed_ids={1, 2, 3, 4, 5, 6},
                                              per_artist=1)]
    assert ids == [4, 5]
    assert [r["track_id"] for r in sonic.match(DB, {1: 1}, allowed_ids={1, 6})] == [6]
    assert sonic.match(DB, {99: 1}) == []      # a song the analysis hasn't reached


def test_another_version_is_the_same_song():
    assert sonic.song_title("Take Me to Church (Live in America)") == sonic.song_title("Take Me To Church - Remastered")
    _put([[1, 0], [1, .01], [1, .3]], artist=[1, 1, 2],
         title=[sonic.song_title(t) for t in ("Church", "Church (Live)", "Else")])
    assert [r["track_id"] for r in sonic.match(DB, {1: 1})] == [3]


# ── the path between two songs ──────────────────────────────────────────────

def _steps(path):
    v = sonic._index.vecs
    r = [sonic._index.row[p["track_id"]] for p in path]
    return [float(v[a] @ v[b]) for a, b in zip(r, r[1:])]


def test_the_path_goes_there_in_small_even_steps():
    _put(_arc(40, noise=0.02))
    path = sonic.sonic_adventure(DB, 1, 40, steps=8)
    ids = [p["track_id"] for p in path]
    assert ids[0] == 1 and ids[-1] == 40 and len(ids) == 8 == len(set(ids))
    assert ids == sorted(ids)                  # always forward along the arc
    assert min(_steps(path)) > 0.9
    assert [p["step"] for p in path] == list(range(8))


def test_another_way_uses_other_songs_until_it_runs_out():
    _put(_arc(60, noise=0.02))
    first = [p["track_id"] for p in sonic.sonic_adventure(DB, 1, 60, steps=8)]
    second = [p["track_id"] for p in sonic.sonic_adventure(DB, 1, 60, steps=8, avoid=first)]
    assert not set(first[1:-1]) & set(second[1:-1])
    assert len(second) == 8
    # a library with no other way still answers
    _put(_arc(5))
    again = sonic.sonic_adventure(DB, 1, 5, steps=5, avoid=[2, 3, 4])
    assert [p["track_id"] for p in again] == [1, 2, 3, 4, 5]


def test_one_artist_does_not_take_over_the_path():
    # the big artist sits closest to every point; others sit just beside
    big, others = _arc(30), _arc(30, noise=0.05, seed=3)
    _put(np.vstack([big, others]), artist=[7] * 30 + list(range(100, 130)))
    path = sonic.sonic_adventure(DB, 31, 60, steps=10)
    by = [int(sonic._index.artist[sonic._index.row[p["track_id"]]]) for p in path]
    assert by.count(7) <= 1
    assert all(a != b for a, b in zip(by, by[1:]))


def test_blocked_and_hidden_songs_stay_out_of_the_path():
    _put(_arc(30), artist=[1] + [2] * 14 + [3] * 14 + [4])
    allowed = set(range(1, 31)) - {20, 21, 22}
    ids = [p["track_id"] for p in sonic.sonic_adventure(DB, 1, 30, steps=6, skip_artists=[2], allowed_ids=allowed)]
    assert ids[0] == 1 and ids[-1] == 30 and len(ids) > 3
    assert all(16 <= i <= 29 and i not in (20, 21, 22) for i in ids[1:-1])
    assert sonic.sonic_adventure(DB, 1, 30, allowed_ids={1, 2}) == []


def test_key_and_tempo_break_a_tie():
    # 2 and 3 sound the same; only 3 is in key and in time with both ends
    _put([[1, 0], [1, 1], [1, 1], [0, 1]], bpm=[120, 171, 121, 120], camelot=["8A", "3B", "8A", "9A"])
    assert [p["track_id"] for p in sonic.sonic_adventure(DB, 1, 4, steps=3)] == [1, 3, 4]


@pytest.mark.parametrize("blend", [True, False])
def test_a_big_library_is_held_against_the_seeds_a_part_at_a_time(monkeypatch, blend):
    """200 songs of a playlist against 366,700 was a table of 880 MB, per request"""
    rng = np.random.default_rng(3)
    vecs = rng.normal(size=(500, 8)).astype(np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    n = len(vecs)
    idx = sonic.Index(np.arange(1, n + 1), vecs, np.full(n, np.nan, np.float32), [None] * n,
                      np.arange(n) % 90, [f"s{i}" for i in range(n)])
    monkeypatch.setattr(sonic, "get_index", lambda db: idx)
    seeds = {t: 1.0 + t % 3 for t in range(1, 40)}
    monkeypatch.setattr(sonic, "ROWS_AT_ONCE", 10_000)
    whole = sonic.match("db", seeds, limit=60, blend=blend)
    rows, real = [], sonic.closeness
    monkeypatch.setattr(sonic, "closeness", lambda sims, w, **k: rows.append(len(sims)) or real(sims, w, **k))
    monkeypatch.setattr(sonic, "ROWS_AT_ONCE", 64)
    parts = sonic.match("db", seeds, limit=60, blend=blend)
    assert [(m["track_id"], m["because"]) for m in parts] == [(m["track_id"], m["because"]) for m in whole]
    assert len(whole) == 60 and max(rows) <= 64 and sum(rows) == n
