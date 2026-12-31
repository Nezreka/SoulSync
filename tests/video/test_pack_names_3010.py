"""#3010: a pack for a show that isn't in the library yet. its files carry a
number but no season ('Hellsing Ultimate 10', '[DragonMax] Kids On The Slope -
1080p - 06'), and only the show's episode list says which episode that is. the
library has the list for its own shows; for any other show it comes from TMDB."""

import json
import os
import sqlite3

import pytest

from core.video import download_monitor as dm
from core.video.release_parse import has_absolute_episode
from core.video.season_pack import map_pack

EP = 400 * 1024 * 1024


@pytest.fixture(autouse=True)
def _small_files(monkeypatch):
    import core.video.season_pack as sp
    monkeypatch.setattr(sp, "MIN_EPISODE_BYTES", 1024)


class TMDB:
    """a show's seasons as {number: episodes}; season 0 is its specials"""

    def __init__(self, seasons, broken=()):
        self.seasons, self.broken, self.asked = seasons, broken, []

    def tmdb_detail(self, kind, tmdb_id):
        self.asked.append(("detail", tmdb_id))
        return {"seasons": [{"season_number": n} for n in self.seasons]}

    def tmdb_season(self, tmdb_id, n):
        self.asked.append(("season", n))
        if n in self.broken or n not in self.seasons:
            return None
        return {"episodes": [{"episode_number": e, "title": "Episode %d" % e,
                              "air_date": "20%02d-01-%02d" % (10 + n, e)}
                             for e in range(1, self.seasons[n] + 1)]}


class DB:
    """a library without the show"""

    def __init__(self, hint=None):
        self.added, self.hint = [], hint

    def _get_connection(self):
        conn = sqlite3.connect(":memory:")
        conn.executescript("""
            CREATE TABLE shows(id INTEGER, tmdb_id INTEGER, series_type TEXT, pack_numbering TEXT, monitored INTEGER);
            CREATE TABLE seasons(show_id INTEGER, season_number INTEGER, monitored INTEGER);
            CREATE TABLE episodes(show_id INTEGER, season_number INTEGER, episode_number INTEGER,
                                  air_date TEXT, title TEXT, has_file INTEGER);
            CREATE TABLE video_wishlist(kind TEXT, tmdb_id INTEGER, season_number INTEGER, status TEXT,
                                        profile_id INTEGER);""")
        return conn

    def owns_show(self, tmdb_id):
        return False

    def show_type_hint(self, tmdb_id):
        return {"series_type": self.hint or "standard"}

    def add_video_download(self, rec):
        self.added.append(rec)
        return 100 + len(self.added)

    def update_video_download(self, dl_id, **fields):
        pass

    def record_download_history(self, row):
        pass

    def remove_from_wishlist(self, kind, **kw):
        pass


@pytest.fixture
def tmdb(monkeypatch):
    def use(engine):
        import core.video.enrichment.engine as eng
        monkeypatch.setattr(eng, "get_video_enrichment_engine", lambda: engine)
        return engine
    return use


def place(tmp_path, names, *, season=None, db=None, by_hand=True, sizes=None):
    """place these files as a whole pack; (the patch, {(s, e): file name})"""
    folder = tmp_path / "pack"
    folder.mkdir()
    for n in names:
        p = folder / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * (sizes or {}).get(n, 4096))
    placed = {}

    def organize(dl, src, *, _pre_persist_dest=False):
        ctx = json.loads(dl["search_ctx"])
        placed[(ctx["season"], ctx["episode"])] = os.path.basename(src)
        return {"status": "completed", "dest_path": "/tv/" + os.path.basename(src)}

    dl = {"id": 7, "kind": "show", "title": "The Show", "media_id": "44", "media_source": "tmdb",
          "search_ctx": json.dumps({"scope": "season" if season is not None else "series",
                                    "season": season, "title": "The Show", "picked_by_user": by_hand})}
    out = dm._make_pack_importer(db or DB(), organize)(dl, str(folder), None)
    return out, placed


HELLSING = ["Hellsing Ultimate %02d.mkv" % n for n in range(1, 11)]
SLOPE = ["[DragonMax] Kids On The Slope - 1080p - %02d.mkv" % n for n in range(1, 13)]


@pytest.mark.parametrize("names,count", [(HELLSING, 10), (SLOPE, 12)])
def test_the_reported_packs_are_placed_with_no_season_picked(tmp_path, tmdb, names, count):
    tmdb(TMDB({0: 3, 1: count}))
    out, placed = place(tmp_path, names)
    assert out["status"] == "completed", out
    assert placed == {(1, n): names[n - 1] for n in range(1, count + 1)}


def test_a_pack_grabbed_by_soulsync_reads_the_same(tmp_path, tmdb):
    tmdb(TMDB({1: 12}))
    out, placed = place(tmp_path, SLOPE, by_hand=False)
    assert out["status"] == "completed" and len(placed) == 12


def test_a_show_with_several_seasons_is_never_guessed(tmp_path, tmdb):
    tmdb(TMDB({1: 10, 2: 10}))
    out, placed = place(tmp_path, HELLSING[:3])
    assert placed == {} and out["status"] == "import_failed"
    # and it says what to do about it
    assert "no season (3 files checked)" in out["error"] and "fill in the season" in out["error"]


def test_the_season_you_type_is_enough(tmp_path, tmdb):
    tmdb(TMDB({1: 10, 2: 10}))
    _out, placed = place(tmp_path, HELLSING[:3], season=2)
    assert sorted(placed) == [(2, 1), (2, 2), (2, 3)]


def test_an_anime_counts_through_its_seasons(tmp_path, tmdb):
    tmdb(TMDB({0: 2, 1: 12, 2: 12}))
    _out, placed = place(tmp_path, ["[Group] The Show - 12.mkv", "[Group] The Show - 13 (1080p).mkv"],
                         db=DB(hint="anime"))
    assert sorted(placed) == [(1, 12), (2, 1)]


def test_an_anime_with_a_season_missing_from_tmdb_is_not_counted_wrong(tmp_path, tmdb):
    tmdb(TMDB({1: 12, 2: 12}, broken=(1,)))
    out, placed = place(tmp_path, ["[Group] The Show - 03.mkv"], db=DB(hint="anime"))
    assert placed == {} and out["status"] == "import_failed"


def test_a_group_that_counts_each_season_from_one(tmp_path, tmdb):
    # you said season 2: '- 05' is its fifth episode, though the list says S01E05
    tmdb(TMDB({1: 12, 2: 12}))
    names = ["[Group] The Show - %02d.mkv" % n for n in (5, 6)]
    _out, placed = place(tmp_path, names, season=2, db=DB(hint="anime"))
    assert sorted(placed) == [(2, 5), (2, 6)]


def test_a_season_soulsync_asked_for_is_not_your_word_for_it(tmp_path, tmdb):
    tmdb(TMDB({1: 12, 2: 12}))
    out, placed = place(tmp_path, ["[Group] The Show - 05.mkv"], season=2, db=DB(hint="anime"), by_hand=False)
    assert placed == {} and out["status"] == "import_failed"


def test_a_number_the_season_does_not_have_is_left_out(tmp_path, tmdb):
    tmdb(TMDB({1: 12, 2: 6}))
    _out, placed = place(tmp_path, ["[Group] The Show - %02d.mkv" % n for n in (5, 9)], season=2,
                         db=DB(hint="anime"))
    assert sorted(placed) == [(2, 5)]


def test_files_named_by_date_find_their_episode(tmp_path, tmdb):
    tmdb(TMDB({1: 9, 2: 9}))
    _out, placed = place(tmp_path, ["The.Show.2012.01.04.1080p.mkv"])
    assert sorted(placed) == [(2, 4)]


def test_a_pack_that_names_its_episodes_asks_nothing(tmp_path, tmdb):
    engine = tmdb(TMDB({1: 10}))
    _out, placed = place(tmp_path, ["The.Show.S01E01.mkv", "The.Show.S01E02.mkv", "leftover.mkv"])
    assert sorted(placed) == [(1, 1), (1, 2)] and engine.asked == []


def test_tmdb_down_leaves_the_pack_for_you(tmp_path, tmdb):
    class Down:
        def tmdb_detail(self, *a):
            raise OSError("no network")
        tmdb_season = tmdb_detail
    tmdb(Down())
    out, placed = place(tmp_path, HELLSING[:2])
    assert placed == {} and out["status"] == "import_failed"


# ── two files with one number ────────────────────────────────────────────────

def test_a_movie_with_a_number_does_not_take_an_episodes_place(tmp_path, tmdb):
    tmdb(TMDB({1: 10}))
    names = HELLSING[:3] + ["Hellsing The Movie 1.mkv", "Hellsing The Dawn 2.mkv"]
    _out, placed = place(tmp_path, names, sizes={"Hellsing The Movie 1.mkv": 90000, "Hellsing The Dawn 2.mkv": 2000})
    assert placed == {(1, n): HELLSING[n - 1] for n in (1, 2, 3)}


@pytest.mark.parametrize("order", [1, -1])
def test_the_file_left_out_is_kept_and_named(order):
    files = [{"path": "/dl/p/" + n, "size_bytes": s} for n, s in
             [("Show 01.mkv", EP), ("Show 02.mkv", EP), ("Show Movie 1.mkv", 9 * EP)]][::order]
    out = map_pack(files, want_season=1, root="/dl/p")
    assert os.path.basename(out["claimed"][(1, 1)]["path"]) == "Show 01.mkv"
    assert [(os.path.basename(s["path"]), s.get("unplaced")) for s in out["skipped"]] == [("Show Movie 1.mkv", True)]


def test_two_copies_of_one_episode_the_bigger_wins():
    files = [{"path": "/dl/p/" + n, "size_bytes": s} for n, s in
             [("a/Show 01.mkv", EP), ("b/Show 01.mkv", 2 * EP), ("a/Show 02.mkv", EP)]]
    out = map_pack(files, want_season=1, root="/dl/p")
    assert out["claimed"][(1, 1)]["path"] == "/dl/p/b/Show 01.mkv"


def test_a_file_that_says_its_episode_beats_a_bare_number():
    files = [{"path": "/dl/p/Show S01E01.mkv", "size_bytes": EP}, {"path": "/dl/p/Show 1.mkv", "size_bytes": 5 * EP}]
    out = map_pack(files, want_season=1, root="/dl/p")
    assert out["claimed"][(1, 1)]["path"] == "/dl/p/Show S01E01.mkv"
    assert out["skipped"][0]["unplaced"]


# ── the number after the quality ─────────────────────────────────────────────

@pytest.mark.parametrize("name,number,want", [
    ("[DragonMax] Kids On The Slope - 1080p - 06.mkv", 6, True),
    ("[DragonMax] Kids On The Slope - 1080p - 06", 6, True),
    ("[DragonMax] Kids On The Slope - 1080p - 06v2 [ABCD1234].mkv", 6, True),
    ("[DragonMax] Kids On The Slope - 1080p - 06.mkv", 1, False),
    ("[DragonMax] Kids On The Slope - 1080p - 01 - 12.mkv", 12, False),    # a range
    ("[DragonMax] Kids On The Slope - 1080p - 01-12.mkv", 12, False),
    ("Kids On The Slope - 1080p - 2012.mkv", 2012, False),                 # a year
    ("Show 1080p DDP5.1.mkv", 1, False),
    ("Show 1080p-10.mkv", 10, False),
])
def test_a_number_after_the_quality(name, number, want):
    assert has_absolute_episode(name, number) is want


# ── a folder of soulseek transfers ───────────────────────────────────────────

def test_soulseek_files_are_read_by_the_same_rules(tmdb):
    tmdb(TMDB({1: 10}))
    files = [{"filename": "@@abc\\Anime\\Hellsing Ultimate\\" + n, "size": EP} for n in HELLSING[:2]]
    row = {"kind": "show", "media_id": "44", "media_source": "tmdb", "search_ctx": {"scope": "series"}}
    assert dm.read_names(DB(), row, files) == {(1, 1): files[0], (1, 2): files[1]}
