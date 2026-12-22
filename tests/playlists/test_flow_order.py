"""a playlist in the order its songs follow each other best."""

import numpy as np
import pytest

from core.analysis import sonic
from core.playlists import flow_order as F
from core.playlists import user_playlists as up


def _index(ids, vecs, *, bpm=None, keys=None, artist=None):
    v = np.array(vecs, np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    n = len(ids)
    return sonic.Index(np.array(ids), v, np.array(bpm or [np.nan] * n, np.float32), keys or [None] * n,
                       np.array(artist or range(1, n + 1)), [f"s{i}" for i in ids], None)


def _line(n):
    """songs along one line of sound: 0 next to 1 next to 2 ..."""
    return [[np.cos(i * 1.2 / n), np.sin(i * 1.2 / n)] for i in range(n)]


def test_it_walks_through_the_sound_from_the_first_song():
    idx = _index(range(1, 9), _line(8))
    ids = [1, 6, 3, 8, 2, 7, 4, 5]
    out = F.order_positions(ids, idx)
    assert [ids[i] for i in out["order"]] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert out["changed"] and out["analysed"] == out["total"] == 8


def test_every_song_stays_and_unheard_ones_keep_what_they_follow():
    idx = _index(range(1, 7), _line(6))
    ids = [None, 1, 5, None, 3, 6, None, None, 2, 4]
    out = F.order_positions(ids, idx)
    assert sorted(out["order"]) == list(range(10)) and out["analysed"] == 6
    order = out["order"]
    assert order[:2] == [0, 1]
    assert order[order.index(2) + 1] == 3 and order[order.index(5) + 1:order.index(5) + 3] == [6, 7]


def test_a_list_too_long_to_work_out_is_left_as_it_is(monkeypatch):
    idx = _index(range(1, 9), _line(8))
    monkeypatch.setattr(F, "MAX_SONGS", 7)
    assert F.order_positions([1, 6, 3, 8, 2, 7, 4, 5], idx) == {
        "order": list(range(8)), "analysed": 8, "total": 8, "changed": False}


def test_a_song_thats_in_twice_stays_in_twice():
    idx = _index(range(1, 6), _line(5))
    out = F.order_positions([1, 4, 2, 4, 5, 3], idx)
    assert sorted(out["order"]) == list(range(6))


def test_an_order_that_already_flows_is_left_alone():
    idx = _index(range(1, 7), _line(6))
    out = F.order_positions([1, 2, 3, 4, 5, 6], idx)
    assert out["order"] == list(range(6)) and out["changed"] is False


@pytest.mark.parametrize("ids", [[], [1], [1, 2], [None] * 5, [1, None, 2]])
def test_too_little_to_go_on_changes_nothing(ids):
    out = F.order_positions(ids, _index([1, 2, 3], _line(3)))
    assert out["order"] == list(range(len(ids))) and out["changed"] is False


def test_one_artist_is_spread_out():
    vecs = [[1, 0.001 * i] for i in range(8)]
    idx = _index(range(1, 9), vecs, artist=[1, 1, 1, 1, 2, 3, 4, 5])
    out = F.order_positions([1, 2, 3, 4, 5, 6, 7, 8], idx)
    who = [int(idx.artist[i]) for i in out["order"]]
    assert all(a != b for a, b in zip(who, who[1:], strict=False))


def test_the_pairs_cost_what_the_radio_says_they_cost():
    rng = np.random.default_rng(2)
    keys = ["8A", "8B", "3A", None, "9A", "12B", "1B", None, "8A", "2A"]
    bpm = [120, 60, 0, np.nan, 122, 90, 180, 128, 121, 240]
    idx = _index(range(1, 11), rng.normal(size=(10, 5)), keys=keys, bpm=bpm)
    rows = np.arange(10)
    slow = np.array([1 - idx.vecs @ idx.vecs[i] - sonic._nudge_between(idx, i, rows) for i in rows])
    ours = F._costs(idx, rows)
    off = ~np.eye(10, dtype=bool)
    assert np.allclose(ours[off], ((slow + slow.T) / 2)[off], atol=1e-5)


def test_a_playlist_goes_there_and_back(tmp_path, monkeypatch):
    from database.music_database import MusicDatabase
    db = MusicDatabase(database_path=str(tmp_path / "m.db"))
    pid = up.create_playlist(db, 1, "Mix")
    pl = db.get_mirrored_playlist(pid)
    names = ["a", "d", "b", "e", "c"]
    up._write(db, pl, [{"track_name": n, "artist_name": f"by {n}"} for n in names])
    monkeypatch.setattr("core.playlists.library_ids.library_ids",
                        lambda _db, rows: ["abcde".index(r["track_name"]) + 1 for r in rows])
    monkeypatch.setattr(sonic, "get_index", lambda _db: _index(range(1, 6), _line(5)))
    out = F.flow_order(db, pl)
    up.reorder_tracks(db, pl, out["order"])
    now = [r["track_name"] for r in up._stored_tracks(db, pid)]
    assert now == list("abcde")
    # what the page does for undo: each song back where it was
    back = [out["order"].index(i) + 1 for i in range(1, 6)]
    up.reorder_tracks(db, pl, back)
    assert [r["track_name"] for r in up._stored_tracks(db, pid)] == names


def test_who_may_ask_for_a_playlists_order(tmp_path, monkeypatch):
    """whoever may open it: its owner and someone it's shared with, not a
    stranger. and asking changes nothing"""
    from flask import Flask

    import api.mirrored_playlists as mpl
    from core.playlists import collab
    from database.music_database import MusicDatabase
    db = MusicDatabase(database_path=str(tmp_path / "m.db"))
    kim, ann, bob = (db.create_profile(name=n) for n in ("kim", "ann", "bob"))
    pid = up.create_playlist(db, kim, "Mix")
    pl = db.get_mirrored_playlist(pid)
    up._write(db, pl, [{"track_name": n, "artist_name": f"by {n}"} for n in "adbec"])
    collab.add_member(db, pl, kim, ann, "viewer")
    monkeypatch.setattr("core.playlists.library_ids.library_ids",
                        lambda _db, rows: ["abcde".index(r["track_name"]) + 1 for r in rows])
    monkeypatch.setattr(sonic, "get_index", lambda _db: _index(range(1, 6), _line(5)))
    monkeypatch.setattr(mpl, "get_database", lambda: db)
    monkeypatch.setattr(mpl, "_mirror_scope_profile_id", lambda: mpl.get_current_profile_id())
    app = Flask(__name__)
    app.register_blueprint(mpl.create_blueprint())

    def ask(who, playlist=pid):
        monkeypatch.setattr(mpl, "get_current_profile_id", lambda: who)
        return app.test_client().get(f"/api/mirrored-playlists/{playlist}/flow-order")

    for who in (kim, ann):
        body = ask(who).get_json()
        assert body["success"] and body["order"] == [1, 3, 5, 2, 4] and body["analysed"] == 5
    assert ask(bob).status_code == 404 and ask(kim, 9999).status_code == 404
    assert [r["track_name"] for r in up._stored_tracks(db, pid)] == list("adbec")
