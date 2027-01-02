"""a show kept in another season order (#3224): which episode gets which
number, and what its files are called then. the change itself is in
test_season_order_change_3224.py
"""

from __future__ import annotations

import os

import pytest

from core.video import season_order as so
from core.video import season_order_files as sof
from core.video.season_order import Order, Row


def _place(listed, episodes):
    return {r.tmdb: r.here for r in so.number(listed, dict.fromkeys(episodes, ""))}


# ── numbers ──────────────────────────────────────────────────────────────────

def test_an_episode_the_order_lacks_counts_on_from_the_one_before():
    got = _place({(1, 1): (1, 1), (1, 2): (1, 2), (1, 4): (2, 1)}, [(1, 1), (1, 2), (1, 3), (1, 4), (1, 5)])
    assert got == {(1, 1): (1, 1), (1, 2): (1, 2), (1, 3): (1, 3), (1, 4): (2, 1), (1, 5): (2, 2)}


def test_one_in_the_middle_goes_to_the_end_of_its_season():
    got = _place({(1, 1): (1, 1), (1, 3): (1, 2), (1, 4): (1, 3)}, [(1, 1), (1, 2), (1, 3), (1, 4)])
    assert got[(1, 2)] == (1, 4) and len(set(got.values())) == 4


def test_a_season_the_order_knows_nothing_of_is_the_next_one():
    got = _place({(1, 1): (1, 1), (1, 2): (2, 1)}, [(1, 1), (1, 2), (2, 1), (2, 2)])
    assert (got[(2, 1)], got[(2, 2)]) == ((3, 1), (3, 2))


def test_specials_keep_their_number_unless_it_is_taken():
    got = _place({(1, 1): (1, 1), (1, 2): (0, 1)}, [(0, 1), (0, 2), (1, 1), (1, 2)])
    assert got[(0, 2)] == (0, 2) and got[(0, 1)][0] == 0 and len(set(got.values())) == 4


def test_the_three_numbers_of_an_episode():
    o = Order("g", "DVD", [Row((1, 1), (1, 1), (1, 1), "", True), Row((2, 1), (1, 2), (1, 2), "", True),
                           Row((2, 2), (2, 1), (1, 3), "", True), Row((0, 1), (0, 1), (0, 1), "", True)], tmdb_id=5)
    assert (o.here((2, 1)), o.tmdb((2, 2)), o.release((2, 2)), o.from_release((1, 3))) == (
        (2, 2), (2, 1), (1, 3), (2, 2))
    assert o.here((9, 9)) is None and o.tmdb(("x", None)) is None
    assert [o.absolute(n) for n in ((1, 1), (2, 1), (2, 2), (0, 1))] == [1, 2, 3, None]
    assert o.release_map()[(1, 3)] == (2, 2)
    assert so.file_under(o, 1, [{"episode_number": 1}, {"episode_number": 2}, {"episode_number": 7}]) == {
        1: [{"episode_number": 1, "season_number": 1}], 2: [{"episode_number": 1, "season_number": 2}]}


def test_the_library_is_read_by_the_day_an_episode_aired():
    tmdb = {(1, n): "2011-01-%02d" % n for n in range(1, 7)}
    # a server that follows TVDB cut the one season in two
    library = {**{(1, n): "2011-01-%02d" % n for n in range(1, 4)}, **{(2, n): "2011-01-%02d" % (n + 3) for n in (1, 2, 3)}}
    assert so.library_to_tmdb(library, tmdb) == {
        **{(1, n): (1, n) for n in (1, 2, 3)}, **{(2, n): (1, n + 3) for n in (1, 2, 3)}}
    # the same numbers, and one nobody has a day for
    assert so.library_to_tmdb({(1, 1): "2011-01-01", (1, 2): None}, tmdb) == {(1, 1): (1, 1), (1, 2): (1, 2)}


# ── names ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, old, new, want", [
    ("Show - S01E14 - Title.mkv", [(1, 14)], [(2, 1)], "Show - S02E01 - Title.mkv"),
    ("show.s01e14.1080p.x264-GRP.mkv", [(1, 14)], [(2, 1)], "show.s02e01.1080p.x264-GRP.mkv"),
    ("Show 1x14.mkv", [(1, 14)], [(2, 1)], "Show 2x01.mkv"),
    ("Show Season 1 Episode 4.avi", [(1, 4)], [(2, 1)], "Show Season 2 Episode 1.avi"),
    ("Show S01E014.mkv", [(1, 14)], [(2, 1)], "Show S02E001.mkv"),
    ("Show - S01E14-E15 - Two.mkv", [(1, 14), (1, 15)], [(2, 1), (2, 2)], "Show - S02E01-E02 - Two.mkv"),
    ("Show - S01E14E15.mkv", [(1, 14), (1, 15)], [(2, 1), (2, 2)], "Show - S02E01E02.mkv"),
    ("Show - S01E14-S01E15.mkv", [(1, 14), (1, 15)], [(2, 1), (2, 2)], "Show - S02E01-S02E02.mkv"),
    ("Show 1x14-1x15.mkv", [(1, 14), (1, 15)], [(2, 1), (2, 2)], "Show 2x01-2x02.mkv"),
    ("Show - S01E14-E16.mkv", [(1, 14), (1, 15), (1, 16)], [(2, 1), (2, 2), (2, 3)], "Show - S02E01-E03.mkv"),
    ("Show - S01E05.mkv", [(1, 14)], [(2, 1)], None),
    ("Show - S01E141.mkv", [(1, 14)], [(2, 1)], None),
])
def test_only_the_number_in_a_name_changes(name, old, new, want):
    assert sof.swap_number(name, old, new) == want


def test_a_resolution_after_a_double_is_not_one_of_its_episodes():
    assert sof.swap_number("Show S01E14 - 720p.mkv", [(1, 14), (1, 720)], [(2, 1), (2, 2)]) == "Show S02E01 - 720p.mkv"


def test_season_folders_are_found_and_named_like_the_others():
    have = ["Season 1", "Extras", "season 2"]
    assert sof.season_dir(2, have) == "season 2"
    assert sof.season_dir(3, have) == "Season 3"
    assert sof.season_dir(3, ["Show S01", "Show S02"]) == "Show S03"
    assert sof.season_dir(10, ["Season 01"]) == "Season 10"
    assert sof.season_dir(0, ["Season 01"]) == "Specials"
    assert sof.season_dir(4, []) == "Season 04"


def test_where_a_file_goes(tmp_path):
    d = str(tmp_path / "Show")

    def go(rel, **kw):
        return os.path.relpath(sof.renamed(os.path.join(d, *rel.split("/")), [(1, 5)], [(2, 1)], show_dir=d,
                                           dirs=["Season 01"], **kw), d).replace("\\", "/")
    assert go("Season 01/Show - S01E05 - Five.mkv") == "Season 02/Show - S02E01 - Five.mkv"
    assert go("Show S01E05.mkv") == "Show S02E01.mkv"                # no season folders: none are made
    assert go("Season 01/Show.S01E05-GRP/show.s01e05-grp.mkv") == "Season 02/Show.S02E01-GRP/show.s02e01-grp.mkv"
    named = os.path.join(d, "Season 2", "By the template.mkv")
    assert go("Season 01/05.mkv", template=named) == "Season 02/By the template.mkv"
    assert go("Season 01/Show - S01E05.mkv", template=named, conforms=True) == "Season 2/By the template.mkv"
    with pytest.raises(ValueError):
        go("Season 01/05.mkv")


def test_what_goes_along_with_a_video():
    names = ["A S01E01.mkv", "A S01E01.en.srt", "A S01E01-thumb.jpg", "A S01E01.nfo", "A S01E01.Extended.mkv",
             "A S01E01.Extended.en.srt", "A S01E010.srt", "A S01E01 notes.txt"]
    videos = ["A S01E01.mkv", "A S01E01.Extended.mkv"]
    assert sof.beside("A S01E01.mkv", names, videos) == ["A S01E01.en.srt", "A S01E01-thumb.jpg", "A S01E01.nfo"]
    assert sof.beside("A S01E01.Extended.mkv", names, videos) == ["A S01E01.Extended.en.srt"]


def test_the_numbers_inside_an_nfo():
    one = "<episodedetails><title>A</title><season>1</season>\n<episode> 14 </episode></episodedetails>"
    two = one.replace("14", "15")
    got = sof.renumber_nfo(one + two, [(1, 14), (1, 15)], [(2, 1), (2, 2)])
    assert got.count("<season>2</season>") == 2 and "<episode> 1 </episode>" in got and "<episode> 2 </episode>" in got
    assert sof.renumber_nfo(one, [(3, 3)], [(2, 1)]) is None
    # put back though it never got there: both blocks still have their old numbers
    assert sof.renumber_nfo(one + two, [(1, 15), (1, 16)], [(1, 14), (1, 15)]) is None
    assert sof.renumber_nfo("<movie><season>1</season><episode>14</episode></movie>", [(1, 14)], [(2, 1)]) is None


# ── moving ───────────────────────────────────────────────────────────────────

def _disk(tmp_path, *names):
    for n in names:
        p = tmp_path / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(n)
    return lambda *pairs: [(str(tmp_path / a), str(tmp_path / b)) for a, b in pairs]


def _all(tmp_path):
    return {p.relative_to(tmp_path).as_posix(): p.read_text() for p in tmp_path.rglob("*") if p.is_file()}


def test_a_chain_and_a_ring_of_names(tmp_path):
    at = _disk(tmp_path, "a", "b", "c", "x", "y")
    moves = at(("a", "b"), ("b", "c"), ("c", "d"), ("x", "y"), ("y", "x"))
    todo = sof.steps(moves)
    assert sof.taken(moves, os.path.lexists) == []
    sof.Mover(todo).forward()
    after = _all(tmp_path)
    assert after == {"b": "a", "c": "b", "d": "c", "x": "y", "y": "x"}
    assert sof.Mover(todo).back(len(todo)) == []
    assert _all(tmp_path) == {n: n for n in "abcxy"}


def test_a_name_that_stays_or_is_wanted_twice_is_said(tmp_path):
    at = _disk(tmp_path, "a", "b", "c")
    assert sof.taken(at(("a", "c")), os.path.lexists) == at(("a", "c"))
    assert sof.taken(at(("a", "d"), ("b", "d")), os.path.lexists) == at(("a", "d"), ("b", "d"))


@pytest.mark.parametrize("stop", range(7))
def test_cut_off_anywhere_everything_goes_back(tmp_path, stop):
    at = _disk(tmp_path, "s1/a", "s1/b", "s2/x", "s2/y")
    todo = sof.steps(at(("s1/a", "s1/b"), ("s1/b", "s2/x"), ("s2/x", "s3/z"), ("s2/y", "s2/y2")))
    nfo = tmp_path / "s3" / "z"
    (tmp_path / "s2" / "x").write_text("<episodedetails><season>1</season><episode>5</episode></episodedetails>")
    before = _all(tmp_path)
    todo.append([str(nfo), [[1, 5]], [[2, 1]], "nfo"])
    saved = []

    class Stop(BaseException):
        pass

    def save(i):
        saved.append(i)

    def move(a, b):
        os.rename(a, b)
        if len(saved) == stop:
            raise Stop      # the power went right after the move
    mover = sof.Mover(todo, save, move)
    try:
        mover.forward()
    except Stop:
        pass
    again = sof.Mover(todo)
    assert again.back(again.cut_off_at(saved[-1] if len(saved) <= stop else len(todo))) == []
    assert _all(tmp_path) == before


def test_a_move_never_lands_on_a_file(tmp_path):
    at = _disk(tmp_path, "a", "b")
    with pytest.raises(FileExistsError):
        sof.Mover([list(at(("a", "b"))[0])]).forward()
    assert _all(tmp_path) == {"a": "a", "b": "b"}
