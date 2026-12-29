"""TMDB and TVDB both cut a show into seasons, only at other places (#3036).

Hunter x Hunter (2011) is 62/74/12 on TMDB and 58/78/12 on TVDB. the sync took
TMDB's S1E59-62 for a lumped tail and filed them under S2E1-4, which are TMDB's
own S2E1-4: four episodes were gone, and the ones there had the wrong names.
"""

import datetime as dt
import json

import pytest

from core.video import numbering
from core.video.enrichment.engine import VideoEnrichmentEngine
from core.video.enrichment.worker import VideoEnrichmentWorker
from database.video_database import VideoDatabase

START = dt.date(2011, 10, 2)


def _day(i):
    return (START + dt.timedelta(weeks=i)).isoformat()


def _cut(*sizes):
    """{season: [{episode_number, title, air_date}]}: one show of weekly
    episodes named by their place in it, cut in seasons of these sizes"""
    out, i = {}, 0
    for s, n in enumerate(sizes, 1):
        out[s] = [{"episode_number": e, "title": "Story %d" % (i + e), "overview": "o%d" % (i + e),
                   "air_date": _day(i + e - 1)} for e in range(1, n + 1)]
        i += n
    return out


HXH_TMDB, HXH_TVDB = _cut(62, 74, 12), _cut(58, 78, 12)


class _Source:
    enabled = True

    def __init__(self, seasons):
        self.seasons = seasons


class FakeTVDB(_Source):
    def season_episodes(self, _series, season):
        return [dict(e) for e in self.seasons.get(season, [])]


class FakeTMDB(_Source):
    def season_episodes(self, _tv, season):
        if season not in self.seasons:
            raise RuntimeError("404")
        return {"episodes": [dict(e) for e in self.seasons[season]]}


@pytest.fixture
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "v.db"))


@pytest.fixture(autouse=True)
def tvdb(monkeypatch):
    fake = FakeTVDB(HXH_TVDB)
    monkeypatch.setattr(numbering, "_default_client", lambda _db: fake)
    return fake


def _sql(db, sql, *args):
    conn = db._get_connection()
    try:
        out = conn.execute(sql, args).fetchall()
        conn.commit()
        return [tuple(r) for r in out]
    finally:
        conn.close()


def _show(db, cut=None, *, title="Hunter x Hunter", own=None):
    """a show the server has as ``cut`` numbers it ({season: [episode]}), or
    one it doesn't have at all"""
    seasons = [{"season_number": s, "server_id": "s%d" % s, "episodes": [
        {"server_id": "p%d-%d" % (s, e["episode_number"]), "episode_number": e["episode_number"],
         "title": e["title"], "file": {"relative_path": "/tv/s%02de%02d.mkv" % (s, e["episode_number"])}}
        for e in eps if own is None or own(s, e["episode_number"])]} for s, eps in (cut or {}).items()]
    show_id = db.upsert_show_tree("plex", {"server_id": title, "title": title, "seasons": seasons})
    _sql(db, "UPDATE shows SET tmdb_id=46298, tvdb_id=252322 WHERE id=?", show_id)
    return show_id


def _sync(db, show_id, seasons=HXH_TMDB, only=None):
    VideoEnrichmentWorker(db, "tmdb", FakeTMDB(seasons))._cascade_episodes(
        show_id, 46298, only or sorted(seasons), mark_synced=not only,
        tmdb_seasons=sorted(seasons) if only else None)


def _list(db, show_id):
    return {(s, e): (t, a) for s, e, t, a in _sql(
        db, "SELECT season_number, episode_number, title, air_date FROM episodes "
            "WHERE show_id=? AND season_number>0", show_id)}


def _as(cut):
    return {(s, e["episode_number"]): (e["title"], e["air_date"]) for s, eps in cut.items() for e in eps}


# ── the sync ──

def test_a_show_tmdb_cuts_itself_stays_as_tmdb_has_it(db):
    show_id = _show(db)
    _sync(db, show_id)
    assert _list(db, show_id) == _as(HXH_TMDB)          # was: S1 of 58, S2E1-4 named after S1E59-62


def test_what_the_old_sync_left_is_put_right(db):
    show_id = _show(db)
    # as it was written before: the tail on S2E1-4, then TMDB's own S2 over it
    db.backfill_episodes(show_id, 1, HXH_TMDB[1][:58])
    db.backfill_episodes(show_id, 2, [dict(e, episode_number=n) for n, e in enumerate(HXH_TMDB[1][58:], 1)],
                         overwrite_air_date=True)
    db.backfill_episodes(show_id, 2, HXH_TMDB[2], overwrite_air_date=True)
    assert _list(db, show_id)[(2, 1)][0] == "Story 59"
    _sync(db, show_id)
    assert _list(db, show_id) == _as(HXH_TMDB)
    assert _sql(db, "SELECT overview FROM episodes WHERE show_id=? AND season_number=2 "
                    "AND episode_number=1", show_id) == [("o63",)]


def test_seasons_tmdb_no_longer_has_go_and_their_wishes_move(db):
    """Dragon Ball Z Kai: TMDB had it in one piece, then in two seasons. the
    split made of the one piece stayed: 265 episodes of a 159 episode show"""
    one, two = _cut(26, 27, 25, 20, 35, 26), _cut(98, 61)
    numbering._default_client(None).seasons = one
    show_id = _show(db, title="Kai")
    for s, eps in one.items():
        db.backfill_episodes(show_id, s, eps)
    # one named in japanese is still the same evening's episode
    _sql(db, "UPDATE episodes SET title='もっと強く' WHERE show_id=? AND season_number=6 AND episode_number=26",
         show_id)
    db.add_episodes_to_wishlist(46298, "Kai", [
        {"season_number": 5, "episode_number": 1, "air_date": two[2][0]["air_date"]}])
    _sync(db, show_id, two)
    assert _list(db, show_id) == _as(two)
    assert _sql(db, "SELECT season_number FROM seasons WHERE show_id=? AND season_number>0 ORDER BY 1",
                show_id) == [(1,), (2,)]
    assert _sql(db, "SELECT season_number, episode_number FROM video_wishlist") == [(2, 1)]


def test_a_server_numbered_by_tvdb_goes_by_tvdb_as_a_whole(db):
    show_id = _show(db, HXH_TVDB, own=lambda s, e: (s, e) not in ((2, 3), (3, 12)))
    _sync(db, show_id)
    got = _list(db, show_id)
    assert got == _as(HXH_TVDB)                         # right dates, and the two it lacks are listed once
    assert sorted(_sql(db, "SELECT season_number, episode_number FROM episodes WHERE show_id=? "
                           "AND has_file=0 AND season_number>0", show_id)) == [(2, 3), (3, 12)]


def test_a_few_owned_episodes_say_it_by_their_names(db):
    # every number here is on both: only the names tell the two apart
    few = lambda s, e: s == 2 and e <= 5                # noqa: E731
    by_tvdb = _show(db, HXH_TVDB, own=few)
    _sync(db, by_tvdb)
    assert _list(db, by_tvdb) == _as(HXH_TVDB)


def test_a_server_numbered_by_tmdb_keeps_tmdbs(db):
    show_id = _show(db, HXH_TMDB, own=lambda s, e: s == 2 and e <= 5)
    _sync(db, show_id)
    assert _list(db, show_id) == _as(HXH_TMDB)


def test_the_nightly_refresh_of_one_season_knows_the_others(db):
    show_id = _show(db)
    _sync(db, show_id, only=[1])
    assert _list(db, show_id) == {k: v for k, v in _as(HXH_TMDB).items() if k[0] == 1}


def test_an_announced_empty_season_is_no_season_yet(db):
    """TMDB lists a season 2 with nothing in it and still has it all in season
    1: that is the lump the split is for"""
    lump = {**_cut(148), 2: []}
    show_id = _show(db)
    _sync(db, show_id, lump)
    assert _list(db, show_id) == _as(HXH_TVDB)


# ── the TVDB gap fill ──

class _Worker:
    enabled = True

    def __init__(self, client):
        self.client = client


def _fill(db, show_id, tvdb_client, seasons):
    engine = VideoEnrichmentEngine.__new__(VideoEnrichmentEngine)
    engine.db, engine.workers = db, {"tvdb": _Worker(tvdb_client)}
    engine._cascade_tvdb_episodes(show_id, 252322, seasons)


def test_tvdb_never_fills_in_another_episode(db, tvdb):
    show_id = _show(db)
    bare = {s: [dict(e, overview=None) for e in eps] for s, eps in HXH_TMDB.items()}
    _sync(db, show_id, bare)
    _fill(db, show_id, tvdb, [1, 2, 3])
    assert _list(db, show_id) == _as(HXH_TMDB)           # was: S2E75-78 on top, episodes it had
    said = dict(_sql(db, "SELECT season_number*1000+episode_number, overview FROM episodes WHERE show_id=?",
                     show_id))
    assert said[1001] == "o1" and said[3001] == "o137"   # the same episode on both: filled
    assert said[2001] is None                            # TVDB's S2E1 is S1E59 here


def test_tvdb_still_adds_an_episode_tmdb_lacks(db):
    show_id = _show(db)
    _sync(db, show_id, {1: _cut(10)[1]})
    _fill(db, show_id, FakeTVDB(_cut(12)), [1])
    assert sorted(_list(db, show_id)) == [(1, e) for e in range(1, 13)]


def _tvdb_match(db, show_id, seasons):
    VideoEnrichmentWorker(db, "tvdb", FakeTVDB(seasons))._cascade_episodes(show_id, 252322, sorted(seasons))


def test_the_tvdb_worker_fills_gaps_too(db):
    # its client answers with a bare list, so every season of every show ended
    # in "'list' object has no attribute 'get'"
    show_id = _show(db)
    _sync(db, show_id, {1: _cut(10)[1]})
    _tvdb_match(db, show_id, _cut(12))
    assert sorted(_list(db, show_id)) == [(1, e) for e in range(1, 13)]


@pytest.mark.parametrize("has", [None, HXH_TMDB, HXH_TVDB], ids=["not here", "cut like tmdb", "cut like tvdb"])
def test_tvdb_first_ends_the_same_as_tmdb_first(db, has):
    after = []
    for title, order in (("tmdb first", (_sync, _tvdb_match)), ("tvdb first", (_tvdb_match, _sync))):
        show_id = _show(db, has, title=title)
        for step in order:
            step(db, show_id, HXH_TVDB if step is _tvdb_match else HXH_TMDB)
        after.append(_list(db, show_id))
    assert after[0] == after[1] == _as(has or HXH_TMDB)


# ── the shows already hit go through the sync once more ──

def test_only_the_shows_it_hit_are_synced_again(db):
    doubled, lost, fine = (_show(db, title=t) for t in ("Kai", "Hunter", "Fine"))
    for i, sid in enumerate((doubled, lost, fine)):
        _sql(db, "UPDATE shows SET tmdb_id=?, tvdb_id=?, episodes_synced=1 WHERE id=?", 100 + i, 200 + i, sid)
    db.backfill_episodes(doubled, 1, HXH_TMDB[1])
    db.backfill_episodes(doubled, 4, [dict(HXH_TMDB[1][60], episode_number=1)])
    for sid in (lost, fine):
        db.backfill_episodes(sid, 2, HXH_TMDB[2])
    for tvdb_id, cut in ((201, HXH_TVDB), (202, HXH_TMDB)):
        _sql(db, "INSERT INTO tvdb_episode_cache (tvdb_id, season_number, episodes) VALUES (?, 2, ?)",
             tvdb_id, json.dumps([[e["episode_number"], e["air_date"]] for e in cut[2]]))
    _sql(db, "DELETE FROM video_settings WHERE key='season_cut_resync_done'")
    conn = db._get_connection()
    try:
        from database.video_database import SCHEMA_VERSION
        VideoDatabase._run_data_migrations(conn, SCHEMA_VERSION)
        conn.commit()
    finally:
        conn.close()
    assert dict(_sql(db, "SELECT title, episodes_synced FROM shows")) == {"Kai": 0, "Hunter": 0, "Fine": 1}


# ── pairing two numberings ──

def _pairs(ours, theirs):
    flat = lambda c: [((s, e["episode_number"]), e["air_date"]) for s, eps in c.items() for e in eps]  # noqa: E731
    return numbering.align(flat(ours), flat(theirs))


def test_two_cuts_of_one_show_pair_up():
    onto = _pairs(HXH_TMDB, HXH_TVDB)
    assert len(onto) == 148
    assert (onto[(1, 58)], onto[(1, 59)], onto[(2, 1)], onto[(3, 12)]) == ((1, 58), (2, 1), (2, 5), (3, 12))


def test_a_date_missing_or_a_day_late_goes_by_its_place():
    ours, theirs = _cut(10), _cut(5, 5)
    ours[1][3]["air_date"] = None
    ours[1][6]["air_date"] = (dt.date.fromisoformat(_day(6)) + dt.timedelta(days=1)).isoformat()
    onto = _pairs(ours, theirs)
    assert onto[(1, 4)] == (1, 4) and onto[(1, 7)] == (2, 2)


def test_what_does_not_fit_is_left_out():
    ours, theirs = _cut(10), _cut(5, 5)
    for i in (3, 4):
        ours[1][i]["air_date"] = None
    del theirs[1][3]                                     # two there, one here: no telling which
    onto = _pairs(ours, theirs)
    assert (1, 4) not in onto and (1, 5) not in onto and onto[(1, 6)] == (2, 1)
