"""#2764: a show pack that also holds the movies, the specials and the bonus.

'South Park - S01 à S28 + Films + Bonus' is one torrent: every season, the
specials, the South Park movie and a bonus folder. Each file now goes where
it belongs: episodes to the show, specials to season 0, the movie to the
movie library (matched on TMDB, a confident match only, else Needs a hand),
and the bonus files to the show's extras folder. The pack row says what
went where.
"""

from __future__ import annotations

import json
import os

import pytest

from core.video import download_monitor as dm
from core.video.season_pack import extra_folder, map_pack, movie_guess

_BIG = 4096


@pytest.fixture(autouse=True)
def _small_files(monkeypatch):
    # tiny files on disk: the episode floor is for real downloads
    import core.video.season_pack as sp
    monkeypatch.setattr(sp, "MIN_EPISODE_BYTES", 1024)


# ── the mapping ──────────────────────────────────────────────────────────────

def _files(*names):
    return [{"path": "/dl/SP/" + n, "size_bytes": _BIG} for n in names]


def test_movies_in_a_films_folder_or_with_a_year_are_movies():
    out = map_pack(_files(
        "Saison 01/South Park S01E01.mkv",
        "Films/South Park Bigger Longer and Uncut (1999).mkv",
        "South Park - Le Film (1999) MULTi 1080p.mkv",
        "Films/Le Film Sans Annee.mkv",
    ), root="/dl/SP")
    assert (1, 1) in out["claimed"]
    titles = sorted((m["title"], m["year"]) for m in out["movies"])
    assert ("South Park Bigger Longer and Uncut", 1999) in titles
    assert ("South Park Le Film", 1999) in titles
    # a Films folder file with no year still counts as a movie (it goes to a hand)
    assert ("Le Film Sans Annee", None) in titles
    assert not [s for s in out["skipped"] if s.get("unplaced")]


def test_a_dated_daily_episode_is_not_a_movie():
    assert movie_guess("The Daily Show 2024.03.05 1080p.mkv") is None
    assert movie_guess("mystery.mkv") is None


def test_bonus_files_are_extras_with_their_folder():
    out = map_pack(_files(
        "Bonus/Making of.mkv",
        "Featurettes/Creating South Park.mkv",
        "South Park S01E01 Sample.mkv",
    ), root="/dl/SP")
    folders = sorted((os.path.basename(x["path"]), x["folder"]) for x in out["extras"])
    assert folders == [("Creating South Park.mkv", "Featurettes"), ("Making of.mkv", "Other")]
    # a sample is still a sample, not an extra
    assert [os.path.basename(s["path"]) for s in out["skipped"]] == ["South Park S01E01 Sample.mkv"]


def test_a_numbered_special_in_the_bonus_folder_is_season_0():
    out = map_pack(_files("Bonus/South Park S00E03.mkv"), root="/dl/SP")
    assert (0, 3) in out["claimed"] and not out["extras"]


def test_specials_ride_along_with_a_season_pack():
    out = map_pack(_files("Show S01E01.mkv", "Show S00E01.mkv", "Show S02E01.mkv"), want_season=1)
    assert set(out["claimed"]) == {(1, 1), (0, 1)}
    assert [s["why"] for s in out["skipped"]] == ["season 2, but this pack is season 1"]


def test_extra_folder_names():
    assert extra_folder("Behind The Scenes/x.mkv") == "Behind The Scenes"
    assert extra_folder("Deleted Scenes/x.mkv") == "Deleted Scenes"
    assert extra_folder("Trailers/x.mkv") == "Trailers"
    assert extra_folder("Samples/x.mkv") is None
    assert extra_folder("Show S01E01.mkv") is None


def test_a_release_naming_several_seasons_imports_them_all():
    assert dm._names_several_seasons({"release_title": "South Park - S01 à S28 + Films + Bonus [MULTI]"})
    assert dm._names_several_seasons({"release_title": "Show.COMPLETE.1080p"})
    assert not dm._names_several_seasons({"release_title": "Show.S01.1080p"})


def test_anime_and_numbered_names_are_never_movies():
    assert movie_guess("One Piece (1999) - 1071 [1080p].mkv") is None
    assert movie_guess("[SubsPlease] Frieren (2023) - 01 (1080p) [ABCD1234].mkv") is None
    assert movie_guess("Show (2019) - 12v2.mkv") is None
    # a year after a dash is still a year
    assert movie_guess("Spider-Man - 2002.mkv")["year"] == 2002
    # release-group tags aren't the title
    assert movie_guess("[Grp] Some Movie (2010) [1080p].mkv")["title"] == "Some Movie"


def test_many_year_named_files_outside_a_films_folder_stay_unplaced():
    names = ["Show Part %d (2019).mkv" % n for n in range(1, 6)]
    out = map_pack(_files(*names), root="/dl/SP")
    assert out["movies"] == []
    assert len([s for s in out["skipped"] if s.get("unplaced")]) == 5
    # three or fewer are worth a look
    out = map_pack(_files(*names[:3]), root="/dl/SP")
    assert len(out["movies"]) == 3


def test_a_sample_in_the_extras_folder_is_a_sample():
    out = map_pack(_files("Extras/Making of.mkv", "Extras/Sample/Making of.mkv",
                          "Extras/making.of.sample.mkv"), root="/dl/SP")
    assert [os.path.basename(x["path"]) for x in out["extras"]] == ["Making of.mkv"]
    assert len(out["skipped"]) == 2


def test_absolute_numbers_are_read_with_the_shows_list():
    out = map_pack(_files("One Piece (1999) - 1071 [1080p].mkv"), root="/dl/SP",
                   absolute_map={1071: (21, 1)})
    assert (21, 1) in out["claimed"] and out["movies"] == []


# ── the importer ─────────────────────────────────────────────────────────────

_VDB = {}


class _DB:
    """the download bookkeeping faked; the library (shows, seasons, episodes,
    wishlist) is a real video db in tmp, so the pack's show context is real"""

    def __init__(self):
        self.added, self.updates, self.removed = [], [], []
        self.rows = {}
        self._real = _VDB.get("db")

    def _get_connection(self):
        return self._real._get_connection()

    def add_video_download(self, rec):
        self.added.append(rec)
        rid = 100 + len(self.added)
        self.rows[rid] = {**rec, "id": rid}
        return rid

    def update_video_download(self, dl_id, **fields):
        self.updates.append((dl_id, fields))
        if dl_id in self.rows:
            self.rows[dl_id].update(fields)

    def get_import_failed_video_downloads(self):
        return [r for r in self.rows.values() if r.get("status") == "import_failed"]

    def record_download_history(self, row):
        pass

    def remove_from_wishlist(self, kind, **kw):
        self.removed.append((kind, kw))

    def show_tmdb_id(self, mid):
        return 44

    def get_setting(self, k):
        return None


def _pack_row(release="South Park - S01 à S28 + Films + Bonus [MULTI] 1080p", season=1, **over):
    ctx = {"scope": "season", "title": "South Park", "season": season, "year": 1997}
    row = {"id": 7, "kind": "show", "title": "South Park", "source": "torrent",
           "client_ref": "abc", "client_id": "qb1", "quality_profile_id": 5,
           "video_library_id": 3, "release_title": release,
           "search_ctx": json.dumps(ctx), "media_id": "2190", "media_source": "tmdb"}
    row.update(over)
    return row


def _make(tmp_path, names):
    root = tmp_path / "South Park - S01 a S28 + Films + Bonus"
    for n in names:
        p = root / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\0" * _BIG)
    return str(root)


@pytest.fixture
def lib(tmp_path, monkeypatch):
    tv = tmp_path / "tv" / "South Park (1997)"
    movies = tmp_path / "movies"
    movies.mkdir(parents=True)
    seen = []

    def organize(dl, src, *, _pre_persist_dest=False):
        seen.append(dl)
        ctx = json.loads(dl["search_ctx"])
        if dl["kind"] == "movie":
            dest = movies / ("%s (%s)" % (dl["title"], dl["year"])) / os.path.basename(src)
        else:
            dest = tv / ("Season %02d" % ctx["season"]) / os.path.basename(src)
        return {"status": "completed", "dest_path": str(dest), "quality_label": "1080p",
                "import_note": json.dumps({"transfer": "hardlink"})}

    looked = []

    def lookup(title, year):
        looked.append((title, year))
        if "bigger longer" in title.lower():
            return {"tmdb_id": 9473, "title": "South Park: Bigger, Longer & Uncut", "year": 1999}
        return None
    from database.video_database import VideoDatabase
    _VDB["db"] = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    monkeypatch.setattr(dm, "_pack_movie_lookup", lookup)
    monkeypatch.setattr(dm, "_pack_movie_target", lambda db, tid, title: str(movies))
    monkeypatch.setattr(dm, "_movie_profile_id", lambda db: 9)
    yield {"organize": organize, "seen": seen, "looked": looked, "tv": tv, "movies": movies}
    _VDB.clear()


def _seed(seasons, *, tmdb=2190, title="South Park", series_type=None, per_season=2,
          wished=()):
    """the show in the library: {season: monitored}, ``per_season`` episodes
    each, and episode wishlist rows for the seasons in ``wished``"""
    conn = _VDB["db"]._get_connection()
    try:
        conn.execute("INSERT INTO shows (id, title, tmdb_id, monitored, series_type) "
                     "VALUES (1, ?, ?, 1, ?)", (title, tmdb, series_type))
        for n, mon in sorted(seasons.items()):
            conn.execute("INSERT INTO seasons (id, show_id, season_number, monitored) VALUES (?,1,?,?)",
                         (100 + n, n, mon))
            conn.executemany("INSERT INTO episodes (show_id, season_id, season_number, episode_number) "
                             "VALUES (1, ?, ?, ?)", [(100 + n, n, e) for e in range(1, per_season + 1)])
        for n in wished:
            conn.execute("INSERT INTO video_wishlist (kind, tmdb_id, title, season_number, episode_number) "
                         "VALUES ('episode', ?, ?, ?, 1)", (tmdb, title, n))
        conn.commit()
    finally:
        conn.close()


def _eps(lib):
    return sorted((json.loads(d["search_ctx"]).get("season"), json.loads(d["search_ctx"]).get("episode"))
                  for d in lib["seen"] if d["kind"] == "show")


def test_every_piece_goes_to_its_place(tmp_path, lib):
    _seed({0: 1, 1: 1, 2: 1})
    root = _make(tmp_path, [
        "Saison 01/South Park S01E01.mkv",
        "Saison 02/South Park S02E01.mkv",
        "Specials/South Park S00E01.mkv",
        "Films/South Park Bigger Longer and Uncut (1999).mkv",
        "Films/Mystery Movie (2003).mkv",
        "Bonus/Making of.mkv",
    ])
    db = _DB()
    out = dm._make_pack_importer(db, lib["organize"])(_pack_row(), root, None)
    assert out["status"] == "completed"
    # the release names S01 to S28 and you follow season 2: it goes in too
    assert _eps(lib) == [(0, 1), (1, 1), (2, 1)]
    # the movie is filed as the TMDB movie, in the movie library, as its own row
    movie = [d for d in lib["seen"] if d["kind"] == "movie"]
    assert len(movie) == 1 and movie[0]["media_id"] == "9473"
    assert movie[0]["target_dir"] == str(lib["movies"])
    assert movie[0]["title"] == "South Park: Bigger, Longer & Uncut"
    assert json.loads(movie[0]["search_ctx"])["scope"] == "movie"
    assert movie[0]["video_library_id"] is None and movie[0]["poster_url"] is None
    # the unmatched movie waits in Needs a hand with its file
    hand = [r for r in db.added if r.get("status") == "import_failed"]
    assert len(hand) == 1 and hand[0]["kind"] == "movie" and hand[0]["title"] == "Mystery Movie"
    hand_update = [f for _i, f in db.updates if f.get("error")]
    assert hand_update[0]["dest_path"].endswith("Mystery Movie (2003).mkv")
    # the bonus is in the show's extras folder, a real file there
    assert (lib["tv"] / "Other" / "Making of.mkv").exists()
    # the row says what went where, and keeps the pack folder for the hand
    note = json.loads(out["import_note"])["pack"]
    assert note["episodes"] == 2 and note["specials"] == 1
    assert [m["title"] for m in note["movies"]] == ["South Park: Bigger, Longer & Uncut"]
    assert len(note["extras"]) == 1 and note["needs_hand"][0]["file"].endswith("Mystery Movie (2003).mkv")
    assert note["not_placed"] == []
    assert out["_pack_unplaced"] == 1 and out["_pack_imported"] == 4
    assert json.loads(out["import_note"])["transfer"] == "hardlink"


def test_a_pack_movie_is_its_own_movie_row(tmp_path, lib):
    root = _make(tmp_path, ["South Park S01E01.mkv", "Films/South Park Bigger Longer and Uncut (1999).mkv"])
    db = _DB()
    dm._make_pack_importer(db, lib["organize"])(_pack_row(), root, None)
    movie = [d for d in lib["seen"] if d["kind"] == "movie"][0]
    # the movie default profile, not the show's tv one; no client job, no pack id
    assert movie["quality_profile_id"] == 9
    for k in ("id", "client_ref", "client_id"):
        assert k not in movie, k
    rec = [r for r in db.added if r.get("kind") == "movie"][0]
    assert rec["quality_profile_id"] == 9


def test_seasons_you_dont_follow_stay_in_the_download(tmp_path, lib):
    _seed({1: 1, 2: 0, 3: 0}, wished=(3,))
    root = _make(tmp_path, ["South Park S01E01.mkv", "South Park S02E01.mkv",
                            "South Park S03E01.mkv", "South Park S00E01.mkv"])
    out = dm._make_pack_importer(_DB(), lib["organize"])(_pack_row(), root, None)
    assert _eps(lib) == [(1, 1), (3, 1)]
    left = json.loads(out["import_note"])["pack"]["not_placed"]
    assert sorted(os.path.basename(x["file"]) for x in left) == ["South Park S00E01.mkv",
                                                                 "South Park S02E01.mkv"]
    assert all("isn't monitored or wished" in x["why"] for x in left)
    assert out["_pack_unplaced"] == 2


def test_with_no_show_known_only_the_asked_season_goes_in(tmp_path, lib):
    root = _make(tmp_path, ["South Park S01E01.mkv", "South Park S02E01.mkv"])
    out = dm._make_pack_importer(_DB(), lib["organize"])(_pack_row(), root, None)
    assert _eps(lib) == [(1, 1)] and out["_pack_unplaced"] == 1


def test_specials_ride_along_when_placed_by_hand(tmp_path, lib):
    root = _make(tmp_path, ["South Park S01E01.mkv", "South Park S00E01.mkv"])
    row = _pack_row(search_ctx=json.dumps({"scope": "season", "season": 1, "title": "South Park",
                                           "picked_by_user": True}))
    dm._make_pack_importer(_DB(), lib["organize"])(row, root, None)
    assert _eps(lib) == [(0, 1), (1, 1)]


def test_an_anime_pack_is_numbered_by_the_shows_list(tmp_path, lib):
    # an anime show in the library: 3 seasons of 2, absolute 5 and 6 are S03
    _seed({1: 1, 2: 1, 3: 1}, tmdb=37854, title="One Piece", series_type="anime")
    root = _make(tmp_path, ["One Piece (1999) - 05 [1080p].mkv",
                            "One Piece (1999) - 06 [1080p].mkv",
                            # an SxxEyy file in the pack doesn't stop an anime's numbering
                            "One Piece S02E01 Recap.mkv"])
    row = _pack_row(release="One Piece S03 1080p", season=3, title="One Piece", media_id="37854",
                    search_ctx=json.dumps({"scope": "season", "season": 3, "title": "One Piece"}))
    out = dm._make_pack_importer(_DB(), lib["organize"])(row, root, None)
    assert _eps(lib) == [(3, 1), (3, 2)]
    # the season 2 recap is another season: left, counted
    assert lib["looked"] == [] and out["_pack_unplaced"] == 1


def test_numbered_names_without_the_list_are_left_not_looked_up(tmp_path, lib):
    root = _make(tmp_path, ["South Park S01E01.mkv", "Show (2019) - 12.mkv",
                            "[SubsPlease] Frieren (2023) - 01 (1080p).mkv"])
    db = _DB()
    out = dm._make_pack_importer(db, lib["organize"])(_pack_row(), root, None)
    assert lib["looked"] == []
    assert not [r for r in db.added if r.get("status") == "import_failed"]
    assert out["_pack_unplaced"] == 2


def test_a_file_named_like_the_show_is_not_its_movie(tmp_path, lib, monkeypatch):
    # TMDB has a film with the show's name: an unnumbered episode must not become it
    monkeypatch.setattr(dm, "_pack_movie_lookup",
                        lambda t, y: {"tmdb_id": 1, "title": "South Park", "year": 1997})
    root = _make(tmp_path, ["South Park S01E01.mkv", "South Park (1997).mkv"])
    out = dm._make_pack_importer(_DB(), lib["organize"])(_pack_row(), root, None)
    assert not [d for d in lib["seen"] if d["kind"] == "movie"]
    assert out["_pack_unplaced"] == 1


def test_movie_lookups_per_pack_are_capped(tmp_path, lib, monkeypatch):
    monkeypatch.setattr(dm, "MAX_PACK_MOVIE_LOOKUPS", 2)
    root = _make(tmp_path, ["South Park S01E01.mkv"]
                 + ["Films/Film %d (200%d).mkv" % (n, n) for n in range(1, 6)])
    db = _DB()
    out = dm._make_pack_importer(db, lib["organize"])(_pack_row(), root, None)
    assert len(lib["looked"]) == 2
    assert len([r for r in db.added if r.get("status") == "import_failed"]) == 2
    assert out["_pack_unplaced"] == 5


def test_running_the_pack_again_makes_no_second_hand_row(tmp_path, lib):
    root = _make(tmp_path, ["South Park S01E01.mkv", "Films/Mystery Movie (2003).mkv"])
    db = _DB()
    imp = dm._make_pack_importer(db, lib["organize"])
    imp(_pack_row(), root, None)
    imp(_pack_row(), root, None)          # a re-drive, or placed again by hand
    assert len([r for r in db.added if r.get("status") == "import_failed"]) == 1


def test_a_movie_with_no_year_goes_to_a_hand_without_a_lookup(tmp_path, lib):
    root = _make(tmp_path, ["South Park S01E01.mkv", "Films/Le Film.mkv"])
    db = _DB()
    out = dm._make_pack_importer(db, lib["organize"])(_pack_row(), root, None)
    assert lib["looked"] == []
    note = json.loads(out["import_note"])["pack"]
    assert "no year" in note["needs_hand"][0]["why"]


def test_tmdb_not_set_up_is_a_hand_not_a_crash(tmp_path, lib, monkeypatch):
    def down(title, year):
        raise LookupError("TMDB isn't set up, so the movie couldn't be looked up")
    monkeypatch.setattr(dm, "_pack_movie_lookup", down)
    root = _make(tmp_path, ["South Park S01E01.mkv", "Films/South Park Bigger Longer and Uncut (1999).mkv"])
    out = dm._make_pack_importer(_DB(), lib["organize"])(_pack_row(), root, None)
    assert out["status"] == "completed"
    assert "TMDB isn't set up" in json.loads(out["import_note"])["pack"]["needs_hand"][0]["why"]


def test_extras_with_no_show_folder_are_reported_not_lost(tmp_path, lib):
    root = _make(tmp_path, ["Films/South Park Bigger Longer and Uncut (1999).mkv", "Bonus/Making of.mkv"])
    out = dm._make_pack_importer(_DB(), lib["organize"])(_pack_row(), root, None)
    assert out["status"] == "completed"        # the movie went in
    note = json.loads(out["import_note"])["pack"]
    assert note["not_placed"][0]["file"].endswith("Making of.mkv")
    assert "no show folder" in note["not_placed"][0]["why"]
    assert out["_pack_unplaced"] == 1


def test_two_extras_with_one_name_both_go_in(tmp_path, lib):
    _seed({1: 1, 2: 1})
    root = tmp_path / "pk"
    for d, data in (("Saison 01/Bonus", b"a" * 10), ("Saison 02/Bonus", b"b" * 20)):
        (root / d).mkdir(parents=True)
        (root / d / "Making of.mkv").write_bytes(data)
    for n in ("Saison 01/South Park S01E01.mkv", "Saison 02/South Park S02E01.mkv"):
        (root / n).write_bytes(b"\0" * _BIG)
    out = dm._make_pack_importer(_DB(), lib["organize"])(_pack_row(), str(root), None)
    other = lib["tv"] / "Other"
    assert sorted(p.name for p in other.iterdir()) == ["Making of (2).mkv", "Making of.mkv"]
    assert sorted(p.stat().st_size for p in other.iterdir()) == [10, 20]
    assert out["_pack_unplaced"] == 0
    # run again: the same files keep their names, nothing more is made
    dm._make_pack_importer(_DB(), lib["organize"])(_pack_row(), str(root), None)
    assert len(list(other.iterdir())) == 2


def test_a_season_picked_by_hand_is_kept(tmp_path, lib):
    root = _make(tmp_path, ["South Park S01E01.mkv", "South Park S02E01.mkv"])
    row = _pack_row(search_ctx=json.dumps({"scope": "season", "season": 1, "title": "South Park",
                                           "picked_by_user": True}))
    dm._make_pack_importer(_DB(), lib["organize"])(row, root, None)
    assert _eps(lib) == [(1, 1)]


def test_a_small_number_in_a_movie_or_special_is_not_an_episode(tmp_path, lib):
    """the show's list has 39 episodes: a movie named 'Show 2' and a
    'Christmas Special 3' must not be read as absolute episodes 2 and 3, and
    never take S01E02 from the file that names it"""
    _seed({1: 1, 2: 1, 3: 1}, per_season=13)
    root = tmp_path / "pk"
    for name, size in (("Season 1/South Park S01E02.mkv", 4000),
                       ("Films/South Park 2 (2003).mkv", 40000),
                       ("South Park Christmas Special 3.mkv", 8000)):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"\0" * size)
    db = _DB()
    out = dm._make_pack_importer(db, lib["organize"])(_pack_row(), str(root), None)
    shows = [d for d in lib["seen"] if d["kind"] == "show"]
    assert [os.path.basename(d["filename"]) for d in shows] == ["South Park S01E02.mkv"]
    assert _eps(lib) == [(1, 2)]
    # the movie was looked up as a movie (no match: a hand), the special left
    assert lib["looked"] == [("South Park 2", 2003)]
    note = json.loads(out["import_note"])["pack"]
    assert [os.path.basename(x["file"]) for x in note["not_placed"]] == \
        ["South Park Christmas Special 3.mkv"]
    assert out["_pack_unplaced"] == 2         # the special, and the movie waiting on a hand


def test_a_daily_file_whose_date_isnt_known_is_left_not_numbered(tmp_path, lib):
    """a date the show's list doesn't have (newer, or a day off) must not be
    read as an absolute number off its digits: 2024.03.05 is not episode 3"""
    conn = _VDB["db"]._get_connection()
    try:
        conn.execute("INSERT INTO shows (id, title, tmdb_id, monitored, series_type) "
                     "VALUES (1, 'The Daily Show', 2224, 1, 'daily')")
        conn.execute("INSERT INTO seasons (id, show_id, season_number, monitored) VALUES (101, 1, 1, 1)")
        conn.executemany("INSERT INTO episodes (show_id, season_id, season_number, episode_number, air_date) "
                         "VALUES (1, 101, 1, ?, ?)",
                         [(1, "2024-03-04"), (2, "2024-02-01"), (3, "2024-02-02")])
        conn.commit()
    finally:
        conn.close()
    root = _make(tmp_path, ["The.Daily.Show.2024.03.04.Guest.1080p.mkv",
                            "The.Daily.Show.2024.03.05.Guest.1080p.mkv"])
    row = _pack_row(release="The.Daily.Show.2024.03.1080p", title="The Daily Show", media_id="2224",
                    search_ctx=json.dumps({"scope": "series", "title": "The Daily Show"}))
    db = _DB()
    out = dm._make_pack_importer(db, lib["organize"])(row, root, None)
    assert [os.path.basename(d["filename"]) for d in lib["seen"]] == \
        ["The.Daily.Show.2024.03.04.Guest.1080p.mkv"]
    assert _eps(lib) == [(1, 1)]
    assert lib["looked"] == [] and out["_pack_unplaced"] == 1


def test_an_anime_special_doesnt_take_the_real_episode(tmp_path, lib):
    _seed({1: 1}, tmdb=37854, title="One Piece", series_type="anime", per_season=3)
    root = tmp_path / "pk"
    root.mkdir()
    for name, size in (("One Piece (1999) - 01 [1080p].mkv", 4000),
                       ("One Piece (1999) - 02 [1080p].mkv", 4000),
                       ("One Piece Christmas Special 2 [1080p].mkv", 9000),
                       ("One Piece OVA 01 [1080p].mkv", 9000)):
        (root / name).write_bytes(b"\0" * size)
    row = _pack_row(release="One Piece S01 1080p", title="One Piece", media_id="37854",
                    search_ctx=json.dumps({"scope": "season", "season": 1, "title": "One Piece"}))
    out = dm._make_pack_importer(_DB(), lib["organize"])(row, str(root), None)
    shows = sorted(os.path.basename(d["filename"]) for d in lib["seen"] if d["kind"] == "show")
    assert shows == ["One Piece (1999) - 01 [1080p].mkv", "One Piece (1999) - 02 [1080p].mkv"]
    assert out["_pack_unplaced"] == 2


def test_a_list_read_claim_never_displaces_a_named_file():
    # outside the importer too: whatever the sizes, the SxxEyy file keeps its slot
    out = map_pack([{"path": "/p/Show S01E02.mkv", "size_bytes": 2000},
                    {"path": "/p/Show Special 2.mkv", "size_bytes": 9999}],
                   root="/p", absolute_map={2: (1, 2)})
    assert out["claimed"][(1, 2)]["path"] == "/p/Show S01E02.mkv"
    lost = [k for k in out["skipped"] if k["path"] == "/p/Show Special 2.mkv"]
    assert lost and lost[0]["unplaced"] is True


def test_no_absolute_numbers_in_a_films_folder():
    out = map_pack([{"path": "/p/Films/Show 2 (2003).mkv", "size_bytes": 9999}],
                   root="/p", absolute_map={2: (1, 2)})
    assert out["claimed"] == {} and out["movies"][0]["title"] == "Show 2"


def test_show_dir_reads_past_the_season_folder():
    assert dm._show_dir_of(["/tv/Show (2020)/Season 01/x.mkv"]) == "/tv/Show (2020)"
    assert dm._show_dir_of(["/tv/Show (2020)/Specials/x.mkv"]) == "/tv/Show (2020)"
    assert dm._show_dir_of(["/tv/Show (2020)/Series 2/x.mkv"]) == "/tv/Show (2020)"
    assert dm._show_dir_of(["/tv/Show (2020)/x.mkv"]) == "/tv/Show (2020)"
    assert dm._show_dir_of([None]) is None


def test_show_context_reads_the_library(tmp_path):
    """monitored seasons and wished episodes say which seasons you follow;
    the episode list gives the air dates and absolute numbers"""
    from database.video_database import VideoDatabase
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    conn = db._get_connection()
    try:
        conn.execute("INSERT INTO shows (id, title, tmdb_id, monitored) VALUES (1, 'South Park', 2190, 1)")
        for sid, n, mon in ((10, 1, 1), (11, 2, 0), (12, 3, 1)):
            conn.execute("INSERT INTO seasons (id, show_id, season_number, monitored) VALUES (?,1,?,?)",
                         (sid, n, mon))
            conn.execute("INSERT INTO episodes (show_id, season_id, season_number, episode_number, air_date) "
                         "VALUES (1, ?, ?, 1, ?)", (sid, n, "199%d-08-13" % n))
        conn.execute("INSERT INTO video_wishlist (kind, tmdb_id, title, season_number, episode_number) "
                     "VALUES ('episode', 2190, 'South Park', 5, 1)")
        conn.commit()
    finally:
        conn.close()
    conn = db._get_connection()
    try:
        conn.execute("INSERT INTO video_wishlist (kind, tmdb_id, title, season_number, episode_number, "
                     "status) VALUES ('episode', 2190, 'South Park', 6, 1, 'downloaded')")
        conn.execute("INSERT INTO video_wishlist (kind, tmdb_id, title, season_number, episode_number, "
                     "profile_id) VALUES ('episode', 2190, 'South Park', 7, 1, 2)")
        conn.commit()
    finally:
        conn.close()
    ctx = dm._pack_show_context(db, _pack_row(profile_id=1))
    # a downloaded wish and another profile's wish don't count
    assert ctx["wanted_seasons"] == {1, 3, 5}
    assert dm._pack_show_context(db, _pack_row(profile_id=2))["wanted_seasons"] == {1, 3, 7}
    assert ctx["absolute_map"] == {1: (1, 1), 2: (2, 1), 3: (3, 1)}
    assert ctx["air_dates"]["1992-08-13"] == (2, 1)


# ── the real glue: a stubbed TMDB client, the real organizer ─────────────────

def test_the_real_lookup_and_organizer_file_the_movie(tmp_path, monkeypatch):
    from core.video import organization
    from database.video_database import VideoDatabase
    import core.video.enrichment.engine as engine_mod

    class Client:
        def search_pick(self, kind, title, year):
            assert (kind, year) == ("movie", 1999)
            return (9473, "") if "bigger longer" in title.lower() else (None, None)

    class Engine:
        workers = {"tmdb": type("W", (), {"enabled": True, "client": Client()})()}

        def title_identity(self, kind, tmdb_id):
            return {"name": "South Park Bigger Longer and Uncut", "year": 1999}

    monkeypatch.setattr(engine_mod, "get_video_enrichment_engine", lambda: Engine())
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    movies, tv = tmp_path / "Movies", tmp_path / "TV"
    movies.mkdir()
    tv.mkdir()
    db.set_setting("movies_path", str(movies))
    db.set_setting("tv_path", str(tv))
    organization.save(db, {"verify_with_ffprobe": False, "save_artwork": False,
                           "write_nfo": False, "download_subtitles": False})
    root = _make(tmp_path, ["Films/South Park Bigger Longer and Uncut (1999) 1080p.mkv"])
    row = _pack_row(source="usenet")
    out = dm._make_pack_importer(db, dm._make_organizer(db))(row, root, None)
    assert out["status"] == "completed", out
    placed = [p for p in movies.rglob("*.mkv")]
    assert len(placed) == 1 and "1999" in placed[0].name
    rows = [r for r in db.list_video_downloads() if r.get("kind") == "movie"]
    assert len(rows) == 1 and rows[0]["media_id"] == "9473" and rows[0]["status"] == "completed"
    assert rows[0]["quality_profile_id"] is None      # the movie default, not the show's 5


def _title_special(n, title):
    conn = _VDB["db"]._get_connection()
    try:
        conn.execute("UPDATE episodes SET title=? WHERE show_id=1 AND season_number=0 AND episode_number=?",
                     (title, n))
        conn.commit()
    finally:
        conn.close()


def test_a_bonus_file_named_as_a_special_goes_in_as_it(tmp_path, lib):
    """#2857: 'Bonus/South Park - Goin Down to South Park.mkv' is S00E02 by its
    title, not an extra; a bonus with no special of its name stays an extra"""
    _seed({0: 1, 1: 1})
    _title_special(1, "Behind the Scenes Special")
    _title_special(2, "Goin Down to South Park")
    root = _make(tmp_path, ["South Park S01E01.mkv",
                            "Bonus/South Park - Goin Down to South Park.mkv",
                            "Bonus/Making of.mkv"])
    dm._make_pack_importer(_DB(), lib["organize"])(_pack_row(), root, None)
    assert _eps(lib) == [(0, 2), (1, 1)]
    assert (lib["tv"] / "Other" / "Making of.mkv").exists()


def test_a_bonus_named_as_a_special_stays_an_extra_when_specials_arent_followed(tmp_path, lib):
    _seed({0: 0, 1: 1})
    _title_special(2, "Goin Down to South Park")
    root = _make(tmp_path, ["South Park S01E01.mkv", "Bonus/Goin Down to South Park.mkv"])
    dm._make_pack_importer(_DB(), lib["organize"])(_pack_row(), root, None)
    assert _eps(lib) == [(1, 1)]
    assert (lib["tv"] / "Other" / "Goin Down to South Park.mkv").exists()
