"""scripts/measure_picks.py: the listening it asks for is really hidden"""

from array import array

import pytest

np = pytest.importorskip("numpy")

from scripts import measure_picks as M  # noqa: E402


class Chart:
    def find(self, _name, mbid):
        return int(mbid)


def _range(rows):
    starts, artist, plays = [0], [], []
    for had in rows.values():
        artist += had
        plays += had.values()
        starts.append(len(artist))
    return {"users": np.array(list(rows)), "starts": np.array(starts), "artist": np.array(artist, dtype=np.int32),
            "plays": np.array(plays, dtype=np.float32)}


def _data(user):
    had = {a: 10.0 for a in range(20)}
    return {"ids": [str(i) for i in range(40)], "names": [f"artist {i}" for i in range(40)],
            # everything ever holds the hidden weeks too
            "all_time": _range({user: {**had, 3: 14.0, 30: 4.0, 31: 2.0, 32: 5.0}}),
            "quarter": _range({user: {3: 9.0, 5: 99.0}}),
            "month": _range({user: {3: 4.0, 30: 4.0, 31: 1.0, 32: 2.0}}), "this_month": _range({user: {31: 1.0}})}


def test_what_somebody_found_later_is_not_told_before():
    (one,) = M.tests(_data(8), Chart(), most=10, half=1)
    before = {at: (total, lately) for at, total, lately in one["plays"]}
    assert before[3] == (10, 9)             # the plays of the hidden weeks are off
    assert before[5] == (10, 10)            # nobody played more lately than ever
    assert 30 not in before and 31 not in before
    # 32 had been played before those weeks: no find
    assert one["found"] == {30, 31} and before[32][0] == 3


def test_only_listeners_the_map_has_not_seen_are_asked():
    assert M.tests(_data(9), Chart(), most=10, half=1) == []
    assert M.tests(_data(8), Chart(), most=10, half=0) == []        # the other half is for trying things out


def test_the_map_is_drawn_without_them(monkeypatch):
    data = {"ids": ["a", "b", "c"], "names": ["A", "B", "C"], "all_time": _range({8: {0: 5.0, 2: 1.0}, 9: {1: 7.0, 2: 3.0}})}
    seen = {}
    monkeypatch.setattr(M.B, "draw", lambda who, *, fewest: seen.update(who=who) or {})
    M.map_without(data, 1)
    who = seen["who"]
    assert (who.count, list(who.heard), list(who.artist), list(who.plays)) == (1, [0, 1, 1], [1, 2], [7.0, 3.0])


def test_every_range_uses_the_same_numbers_for_artists():
    ids, names = {}, []
    line = b'{"user_id": %d, "data": [{"artist_mbid": "%s", "artist_name": "%s", "listen_count": 2}]}'
    first, second = M.People(ids, names), M.People(ids, names)
    first.add(line % (1, b"x", b"X"))
    second.add(line % (2, b"y", b"Y"))
    second.add(b"not a listener")
    assert (list(first.artist), list(second.artist), list(second.users)) == ([0], [1], [2])
    assert second.heard == array("q", [0, 1])
