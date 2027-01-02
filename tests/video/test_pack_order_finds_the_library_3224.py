"""an order TMDB keeps, in a library that is cut the way TVDB has it (#3224).

Hunter x Hunter is 62/74/12 on TMDB and 58/78/12 on TVDB. TMDB's orders name
its own numbers, so in a library that follows TVDB everything past episode 58
was read four episodes off.
"""

from __future__ import annotations

import datetime as dt

import pytest

from core.video import pack_numbering as PN
from tests.video.test_library_manage import db  # noqa: F401 - fixture
from tests.video.test_pack_numbering_refile_3036 import _file, _sql, _where

FIRST = dt.date(2011, 10, 2)


def _cut(*sizes):
    """every episode's number when the show is cut like that, in order"""
    return [(s, e) for s, n in enumerate(sizes, 1) for e in range(1, n + 1)]


def _day(i):
    return (FIRST + dt.timedelta(days=7 * i)).isoformat()


TMDB, TVDB, PACK = _cut(62, 74, 12), _cut(58, 78, 12), _cut(26, 32, 17, 15, 46, 12)


def _group(numbers=TMDB, pack=PACK, day=_day):
    """the 6 season order as TMDB answers it"""
    seasons = {}
    for i, (ps, pe) in enumerate(pack):
        s, e = numbers[i]
        seasons.setdefault(ps, []).append(
            {"season_number": s, "episode_number": e, "order": pe - 1, "air_date": day(i)})
    return {"id": "hxh", "name": "Seasons", "groups": [
        {"name": "Season %d" % s, "order": s, "episodes": eps} for s, eps in seasons.items()]}


def _library(numbers, day=_day):
    return {n: (day(i), "Story %d" % (i + 1)) for i, n in enumerate(numbers)}


def _read(group, library):
    return PN.translation(PN.loads(PN.dumps(PN.build(group))), library)


@pytest.mark.parametrize("numbers", [TMDB, TVDB])
def test_every_episode_goes_where_the_library_has_it(numbers):
    assert _read(_group(), _library(numbers)) == dict(zip(PACK, numbers, strict=True))


def test_a_season_the_library_has_split():
    """Jujutsu Kaisen: one season of 59 on TMDB, three in the library"""
    one, three = _cut(59), _cut(24, 23, 12)
    assert _read(_group(one, three), _library(three)) == {n: n for n in three}


def test_the_raw_numbers_a_pack_left_behind_are_nobodys_episodes():
    """a season only the pack's own numbers made has no days"""
    library = {**_library(TVDB), **{(s, e): (None, None) for s in (4, 5, 6) for e in range(1, 9)}}
    assert _read(_group(), library) == dict(zip(PACK, TVDB, strict=True))


def test_an_episode_with_no_place_is_left_out_not_guessed():
    """TMDB's S02E05 is another episode in this library"""
    library = {k: v for k, v in _library(TVDB).items() if k != TVDB[66]}
    got = _read(_group(), library)
    assert PACK[66] not in got and len(got) == len(PACK) - 1
    assert got[PACK[65]] == TVDB[65] and got[PACK[67]] == TVDB[67]


def test_a_day_that_moved_since_says_nothing():
    """the same numbers on both sides: a show a week late is not cut another way"""
    late = _library(TMDB, day=lambda i: _day(i + 1))
    assert _read(_group(), late) == dict(zip(PACK, TMDB, strict=True))


def test_more_on_one_side_only_says_nothing():
    late = lambda i: _day(i + 1)  # noqa: E731
    assert _read(_group(), _library(TMDB[:100], day=late)) == dict(zip(PACK, TMDB, strict=True))
    more = _library(_cut(62, 74, 12, 5), day=late)
    assert _read(_group(), more) == dict(zip(PACK, TMDB, strict=True))


def test_specials_are_looked_at_on_their_own():
    group = _group()
    group["groups"].append({"name": "Specials", "order": 9, "episodes": [
        {"season_number": 0, "episode_number": n, "order": n, "air_date": "2013-01-0%d" % n} for n in (1, 2)]})
    library = {**_library(TVDB), (0, 1): ("2013-01-02", "b"), (0, 7): ("2013-01-01", "a")}
    got = _read(group, library)
    assert (got[(0, 1)], got[(0, 2)]) == ((0, 7), (0, 1))
    assert got[PACK[70]] == TVDB[70]


def test_an_order_saved_without_days_reads_as_before():
    old = {k: v for k, v in PN.build(_group()).items() if k != "aired"}
    assert PN.translation(old, _library(TVDB)) == dict(zip(PACK, TMDB, strict=True))


def test_tvdbs_orders_follow_a_library_that_changed():
    """picked while the library was TVDB's, cut TMDB's way since"""
    ids = [{"id": i, "season_number": s, "episode_number": e, "air_date": _day(i)} for i, (s, e) in enumerate(TVDB)]
    dvd = [{"id": i, "season_number": s, "episode_number": e, "air_date": _day(i)} for i, (s, e) in enumerate(PACK)]
    built = PN.build_tvdb({"type": "dvd", "name": "DVD Order"}, dvd, ids, _library(TVDB))
    assert PN.translation(built) == PN.translation(built, _library(TVDB)) == dict(zip(PACK, TVDB, strict=True))
    assert PN.translation(built, _library(TMDB)) == dict(zip(PACK, TMDB, strict=True))


# ── in the library ──

def _show(db, numbers=TVDB):
    show_id = db.upsert_show_tree("plex", {"server_id": "hxh", "title": "Hunter", "year": 2011, "seasons": []})
    _sql(db, "UPDATE shows SET tmdb_id=46298, tvdb_id=252322, monitored=1 WHERE id=?", show_id)
    for season in sorted({s for s, _e in numbers}):
        db.backfill_episodes(show_id, season, [
            {"episode_number": e, "title": "Story %d" % (i + 1), "air_date": _day(i)}
            for i, (s, e) in enumerate(numbers) if s == season])
    return show_id


def test_the_files_offered_go_to_the_right_story(db, tmp_path):  # noqa: F811
    show_id = _show(db)
    raw = [PACK[i] for i in (60, 80, 140)]       # S03E03, S04E06, S06E05: as the pack had them
    files = [_file(db, show_id, tmp_path, at, size=100 + n)[0] for n, at in enumerate(raw)]
    db.set_show_pack_numbering(show_id, PN.build(_group()))
    plan = PN.refile_plan(db, show_id, files)
    assert [(m["from"], m["to"], m["title"]) for m in plan["moves"]] == [
        ("S03E03", "S02E03", "Story 61"), ("S04E06", "S02E23", "Story 81"), ("S06E05", "S03E05", "Story 141")]
    assert PN.refile(db, show_id, files)["moved"] == 3
    assert _where(db, show_id) == dict(zip(files, [(2, 3), (2, 23), (3, 5)], strict=True))


def test_a_new_pack_goes_there_too(db):  # noqa: F811
    from core.video import download_monitor as dm
    from tests.video.test_video_pack_movies_extras_2764 import _pack_row
    show_id = _show(db)
    db.set_show_pack_numbering(show_id, PN.build(_group()))
    numbering = dm._pack_show_context(db, _pack_row(media_id="46298", title="Hunter"))["numbering"]
    assert numbering == dict(zip(PACK, TVDB, strict=True))


class _Tmdb:
    asked = 0

    def episode_groups(self, _tv):
        return [{"id": "hxh", "name": "Seasons", "type": 6, "group_count": 6, "episode_count": 148}]

    def episode_group(self, _id):
        self.asked += 1
        return _group()


def test_an_order_picked_before_gets_its_days(tmp_path, monkeypatch):
    from tests.video.test_library_manage import _client
    client, vdb = _client(tmp_path)
    show_id, tmdb = _show(vdb), _Tmdb()
    monkeypatch.setattr("core.video.enrichment.clients.build_clients", lambda _db: {"tmdb": tmdb})
    vdb.set_show_pack_numbering(show_id, {k: v for k, v in PN.build(_group()).items() if k != "aired"})
    url = "/api/video/detail/show/%d/pack-numbering" % show_id
    assert client.get(url).get_json()["current"] == {"id": "hxh", "name": "Seasons"}
    assert len(vdb.show_pack_numbering(show_id)["aired"]) == 148
    client.get(url)
    assert tmdb.asked == 1                        # once


def test_an_order_that_cannot_be_read_again_stays(tmp_path, monkeypatch):
    from tests.video.test_library_manage import _client
    client, vdb = _client(tmp_path)
    show_id, old = _show(vdb), {k: v for k, v in PN.build(_group()).items() if k != "aired"}
    vdb.set_show_pack_numbering(show_id, old)
    for answer in (lambda _self, _id: {"id": "hxh", "groups": []}, lambda _self, _id: 1 / 0):
        monkeypatch.setattr("core.video.enrichment.clients.build_clients",
                            lambda _db, a=answer: {"tmdb": type("T", (_Tmdb,), {"episode_group": a})()})
        got = client.get("/api/video/detail/show/%d/pack-numbering" % show_id).get_json()
        assert got["success"] and got["current"]["id"] == "hxh"
        assert vdb.show_pack_numbering(show_id) == old
