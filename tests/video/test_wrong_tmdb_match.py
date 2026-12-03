"""a library title is never matched to the most popular film with that name.

Boulder's library: "The Super" (2018 horror, file
The.Super.2018.WEB-DL.x264-FGT.mp4, imdb tt7889242, no year from plex) was
matched to The Super Mario Galaxy Movie (tmdb 1226863): the matcher searched
TMDB by the name alone and took the first hit. these pin the fix (imdb id
first, the year from the file name, a real name match, unsure = unmatched)
and the Wrong Matches job that puts the titles it already got wrong right.
"""

from __future__ import annotations

import json

import pytest

from core.video.enrichment import match_guard as mg
from core.video.enrichment.clients import TMDBClient, TVDBClient
from core.video.enrichment.worker import VideoEnrichmentWorker
from core.video.enrichment.engine import VideoEnrichmentEngine
from core.video.repair import wrong_matches as wm
from core.video.repair.base import JobContext, JobResult
from database.video_database import VideoDatabase

SUPER_PATH = ("/mnt/easystore2/PLEX/MOVIES/Movies/The.Super.2018.WEB-DL.x264-FGT/"
              "The.Super.2018.WEB-DL.x264-FGT.mp4")

# TMDB's own answer for "The Super" with no year (Dec 2026), popularity order
SEARCH_NO_YEAR = [
    {"id": 1226863, "title": "The Super Mario Galaxy Movie",
     "original_title": "The Super Mario Galaxy Movie", "release_date": "2026-04-01"},
    {"id": 502356, "title": "The Super Mario Bros. Movie",
     "original_title": "The Super Mario Bros. Movie", "release_date": "2023-04-05"},
    {"id": 463022, "title": "The Super", "original_title": "The Super", "release_date": "2018-11-08",
     "overview": "a building super"},
    {"id": 53287, "title": "The Super", "original_title": "The Super", "release_date": "1991-10-04"},
    {"id": 71027, "title": "The Super", "original_title": "The Super", "release_date": "2010-11-14"},
    {"id": 1337274, "title": "The Super", "original_title": "The Super", "release_date": "2025-09-27"},
]


class _Resp:
    def __init__(self, data, status=200):
        self._data, self.status_code = data, status

    def raise_for_status(self):
        if self.status_code >= 400 and self.status_code != 404:
            raise RuntimeError("http %s" % self.status_code)

    def json(self):
        return self._data


class FakeTMDB:
    """requests.get for the TMDB endpoints the matcher uses. records every call."""

    def __init__(self, search=None, find=None, details=None, year_search=None):
        self.search = search or []
        self.year_search = year_search
        self.find = find or {}
        self.details = details or {}
        self.calls = []

    def __call__(self, url, params=None, timeout=None, **_):
        params = dict(params or {})
        params.pop("api_key", None)
        path = url.split("/3", 1)[1]
        self.calls.append((path, params))
        if path.startswith("/find/"):
            return _Resp(self.find.get(path.rsplit("/", 1)[1], {}))
        if path.startswith("/search/"):
            yr = params.get("year") or params.get("first_air_date_year")
            if yr and self.year_search is not None:
                return _Resp({"results": self.year_search})
            if yr:
                key = "release_date" if path == "/search/movie" else "first_air_date"
                return _Resp({"results": [r for r in self.search
                                          if str(r.get(key) or "")[:4] == str(yr)]})
            return _Resp({"results": self.search})
        if path.endswith("/alternative_titles"):
            return _Resp({"titles": [], "results": []})
        tid = int(path.rsplit("/", 1)[1])
        return _Resp(self.details.get(tid, {"id": tid}), 200 if tid in self.details else 404)


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


@pytest.fixture()
def fake_http(monkeypatch):
    import requests

    def install(fake):
        def boom(*a, **k):
            raise AssertionError("no other network")
        monkeypatch.setattr(requests, "get", fake)
        monkeypatch.setattr(requests, "post", boom)
        return fake
    return install


def _client():
    c = TMDBClient.__new__(TMDBClient)
    c.api_key = "k"
    return c


def _super_row(db, **extra):
    item = {"server_id": "20610", "title": "The Super", "imdb_id": "tt7889242",
            "files": [{"relative_path": SUPER_PATH, "size_bytes": 10}]}
    item.update(extra)
    return db.upsert_movie("plex", item)


def _movie(db, mid):
    with db.connect() as c:
        return dict(c.execute("SELECT * FROM movies WHERE id=?", (mid,)).fetchone())


# ── the rules ────────────────────────────────────────────────────────────────

def test_a_name_that_only_starts_the_same_is_not_the_same_name():
    assert not mg.same_title("The Super", "The Super Mario Galaxy Movie")
    assert not mg.same_title("Under the Sun", "Under the Tuscan Sun")
    assert not mg.same_title("Mistress", "Maleficent: Mistress of Evil")
    assert mg.same_title("The Super", "Super")
    assert mg.same_title("Spiderman: No Way Home", "Spider-Man: No Way Home")
    assert mg.same_title("Doctor Who (2005)", "Doctor Who")


def test_the_year_comes_from_the_file_name_when_the_row_has_none():
    assert mg.path_year("The Super", [SUPER_PATH]) == 2018
    assert mg.resolve_year(None, "The Super", [SUPER_PATH]) == 2018
    assert mg.resolve_year(2017, "The Super", [SUPER_PATH]) == 2017     # the row's wins
    # a year in a folder that isn't the title's never counts
    assert mg.path_year("Inception", ["/Movies 2020/Inception/Inception.mkv"]) is None
    # an episode's air date is not the show's year
    assert mg.path_year("The Daily Show", ["/TV/The Daily Show/The.Daily.Show.2024.01.08.mkv"],
                        include_file=False) is None
    assert mg.path_year("1923", ["/TV/1923/Season 1/1923.S01E01.mkv"], include_file=False) is None


def test_pick_takes_the_one_title_with_the_name_and_the_year():
    cands = [{"id": r["id"], "title": r["title"], "original_title": r["original_title"],
              "year": r["release_date"][:4]} for r in SEARCH_NO_YEAR]
    assert mg.pick_candidate("The Super", 2018, cands) == 463022
    assert mg.pick_candidate("The Super", 2019, cands) == 463022       # one year either way
    assert mg.pick_candidate("The Super", 2005, cands) is None          # no year fits
    assert mg.pick_candidate("The Super", None, cands) is None          # four films, no year: a guess
    assert mg.pick_candidate("The Super", None, cands[:2]) is None      # only Mario: never


# ── the matcher ──────────────────────────────────────────────────────────────

def test_the_super_is_not_matched_to_super_mario(db, fake_http):
    """the exact live case: no year on the row, the year in the file name."""
    fake = fake_http(FakeTMDB(search=SEARCH_NO_YEAR,
                              details={463022: {"id": 463022, "title": "The Super",
                                                "release_date": "2018-11-08",
                                                "imdb_id": "tt5884784"}}))
    mid = _super_row(db)
    w = VideoEnrichmentWorker(db, "tmdb", _client())
    assert w.process_one() is True
    row = _movie(db, mid)
    assert row["tmdb_id"] == 463022
    assert row["tmdb_match_status"] == "matched"
    assert row["release_date"] == "2018-11-08"
    # it asked by the row's imdb id before any name search
    assert fake.calls[0][0] == "/find/tt7889242"


def test_an_imdb_id_on_the_row_wins_over_the_name(db, fake_http):
    fake = fake_http(FakeTMDB(search=SEARCH_NO_YEAR,
                              find={"tt7889242": {"movie_results": [{"id": 463022}]}},
                              details={463022: {"id": 463022, "title": "The Super"}}))
    mid = _super_row(db, files=[])
    VideoEnrichmentWorker(db, "tmdb", _client()).process_one()
    assert _movie(db, mid)["tmdb_id"] == 463022
    assert not [c for c in fake.calls if c[0].startswith("/search/")]


def test_a_show_is_found_by_its_tvdb_id(fake_http):
    fake = fake_http(FakeTMDB(find={"81189": {"tv_results": [{"id": 1396}]}},
                              details={1396: {"id": 1396, "name": "Breaking Bad"}}))
    res = _client().match("show", "Breaking Bad", 2008, tvdb_id=81189)
    assert res["id"] == 1396
    assert ("/find/81189", {"external_source": "tvdb_id"}) in fake.calls


def test_a_hit_years_off_is_not_taken(db, fake_http):
    """the row says 2018: the 1991 film with the same name is another film."""
    fake_http(FakeTMDB(search=[SEARCH_NO_YEAR[0], SEARCH_NO_YEAR[3]]))
    mid = _super_row(db, imdb_id=None, files=[], year=2018)
    VideoEnrichmentWorker(db, "tmdb", _client()).process_one()
    row = _movie(db, mid)
    assert row["tmdb_id"] is None
    assert row["tmdb_match_status"] == "not_found"


def test_a_prefix_hit_is_refused_and_left_unmatched(db, fake_http):
    fake_http(FakeTMDB(search=SEARCH_NO_YEAR[:2]))
    mid = _super_row(db, imdb_id=None, files=[])
    VideoEnrichmentWorker(db, "tmdb", _client()).process_one()
    row = _movie(db, mid)
    assert row["tmdb_id"] is None and row["tmdb_match_status"] == "not_found"


def test_tvdb_search_takes_the_same_name_not_the_top_hit(monkeypatch):
    c = TVDBClient.__new__(TVDBClient)
    c.api_key, c._token = "k", "t"
    data = [{"tvdb_id": "1", "name": "The Office Party", "year": "2005"},
            {"tvdb_id": "73244", "name": "The Office", "year": "2005", "overview": "us"},
            {"tvdb_id": "78107", "name": "The Office", "year": "2001"}]
    monkeypatch.setattr(c, "_authed_get", lambda path, params=None: {"data": data})
    assert c.match("show", "The Office", 2005)["id"] == 73244
    assert c.match("show", "The Office", None) is None            # two of them, no year
    assert c.match("show", "Office Party Time", 2005) is None


def test_the_engine_refresh_matches_the_same_way(db):
    """refresh_movie_art on an unmatched title passes the row's ids and its
    file name's year, not the bare name"""
    mid = _super_row(db)
    seen = {}

    class C:
        enabled = True

        def match(self, kind, title, year, known_id=None, **kw):
            seen.update(kind=kind, title=title, year=year, known_id=known_id, **kw)
            return None

    VideoEnrichmentEngine(db, {"tmdb": C()}).refresh_movie_art(mid, with_ratings=False)
    assert seen == {"kind": "movie", "title": "The Super", "year": 2018, "known_id": None,
                    "imdb_id": "tt7889242"}


# ── the repair job ───────────────────────────────────────────────────────────

MARIO = {"name": "The Super Mario Galaxy Movie", "original_name": "The Super Mario Galaxy Movie",
         "year": 2026, "aliases": [], "imdb_id": "tt28650488"}
SUPER = {"name": "The Super", "original_name": "The Super", "year": 2018, "aliases": [],
         "imdb_id": "tt5884784", "title": "The Super"}


def _wrongly_matched(db, **extra):
    mid = _super_row(db, **extra)
    db.enrichment_apply("tmdb", "movie", mid, matched=True, external_id=1226863,
                        metadata={"release_date": "2026-04-01",
                                  "tmdb_collection_name": "The Super Mario Collection"})
    return mid


@pytest.fixture()
def tmdb_seams(monkeypatch):
    state = {"find": None, "search": 463022, "identified": []}
    idents = {1226863: MARIO, 463022: SUPER}
    monkeypatch.setattr(wm, "_tmdb_client", lambda: object())
    monkeypatch.setattr(wm, "_identity", lambda kind, tid: idents.get(tid, {}))
    monkeypatch.setattr(wm, "_find_by_ids", lambda kind, imdb, tvdb: state["find"])
    monkeypatch.setattr(wm, "_search_pick", lambda kind, title, year: state["search"])

    def identify(db, kind, item_id, tmdb_id):
        from core.video.identity import identify as real
        state["identified"].append((kind, item_id, tmdb_id))
        return real(db, kind, item_id, tmdb_id,
                    lookup=lambda k, t: {"title": idents[t]["name"], "year": idents[t]["year"],
                                         "imdb_id": idents[t]["imdb_id"]})
    monkeypatch.setattr(wm, "_identify", identify)
    return state


def _first_pass_done(db):
    db.set_setting(wm.FIRST_PASS_KEY, "1")


def _run(db, settings=None):
    ctx = JobContext(db=db, settings=settings or {"auto_fix": True},
                     create_finding=lambda **kw: db.repair_create_finding("wrong_matches", **kw))
    return wm.WrongMatchesJob().scan(ctx), ctx


def _findings(db):
    return db.repair_get_findings(job_id="wrong_matches", status="pending")["items"]


def test_the_job_re_points_the_super_and_files_nothing(db, tmdb_seams):
    _first_pass_done(db)
    mid = _wrongly_matched(db)
    res, _ = _run(db)
    assert isinstance(res, JobResult) and res.auto_fixed == 1 and res.errors == 0
    row = _movie(db, mid)
    assert row["tmdb_id"] == 463022
    assert row["year"] == 2018
    assert row["tmdb_collection_name"] is None          # the mario collection is gone
    assert "tmdb_id" in json.loads(row["locked_fields"])
    assert _findings(db) == []


def test_a_title_whose_match_the_user_set_is_never_touched(db, tmdb_seams):
    _first_pass_done(db)
    mid = _wrongly_matched(db)
    with db.connect() as c:
        c.execute("UPDATE movies SET locked_fields=? WHERE id=?", (json.dumps(["tmdb_id"]), mid))
        c.commit()
    res, _ = _run(db)
    assert _movie(db, mid)["tmdb_id"] == 1226863
    assert tmdb_seams["identified"] == [] and _findings(db) == [] and res.scanned == 0


def test_a_locked_title_is_listed_not_changed(db, tmdb_seams):
    _first_pass_done(db)
    mid = _wrongly_matched(db)
    db.update_item_fields("movie", mid, {"overview": "mine"})     # locks overview
    _run(db)
    assert _movie(db, mid)["tmdb_id"] == 1226863
    assert tmdb_seams["identified"] == []
    (f,) = _findings(db)
    assert f["finding_type"] == "wrong_match"
    assert f["details"]["right_tmdb_id"] == 463022


def test_a_padlocked_title_is_listed_not_changed(db, tmdb_seams):
    _first_pass_done(db)
    mid = _wrongly_matched(db)
    db.set_hands_off("movie", mid, True)
    _run(db)
    assert _movie(db, mid)["tmdb_id"] == 1226863
    assert len(_findings(db)) == 1


def test_no_sure_match_is_a_finding_and_approving_clears_it(db, tmdb_seams):
    _first_pass_done(db)
    tmdb_seams["search"] = None
    mid = _wrongly_matched(db)
    _run(db)
    assert _movie(db, mid)["tmdb_id"] == 1226863          # nothing guessed
    (f,) = _findings(db)
    assert f["details"]["right_tmdb_id"] is None
    out = wm.WrongMatchesJob().fix(JobContext(db=db), f)
    assert out["success"] and out["action"] == "cleared"
    row = _movie(db, mid)
    assert row["tmdb_id"] is None and row["tmdb_match_status"] == "not_found"


def test_a_right_match_is_left_alone(db, tmdb_seams):
    mid = _super_row(db)
    db.enrichment_apply("tmdb", "movie", mid, matched=True, external_id=463022,
                        metadata={"release_date": "2018-11-08"})
    res, _ = _run(db, {"auto_fix": True, "check_all": True})
    assert res.scanned == 1 and res.auto_fixed == 0
    assert _movie(db, mid)["tmdb_id"] == 463022 and _findings(db) == []


def test_two_films_with_one_name_and_year_on_one_tmdb_id(db, tmdb_seams, monkeypatch):
    """Roommates (2026) twice in the library with two imdb ids, both on one
    TMDB id: TMDB lists the other row's imdb id, so this row is the wrong one
    even though the name and year fit"""
    mine = db.upsert_movie("plex", {"server_id": "a", "title": "Roommates", "imdb_id": "tt39457321"})
    theirs = db.upsert_movie("plex", {"server_id": "b", "title": "Roommates", "year": 2026,
                                      "imdb_id": "tt37540875"})
    for mid in (mine, theirs):
        db.enrichment_apply("tmdb", "movie", mid, matched=True, external_id=1511057,
                            metadata={"release_date": "2026-04-13"})
    room = {"name": "Roommates", "original_name": "Roommates", "year": 2026, "aliases": [],
            "imdb_id": "tt37540875"}
    monkeypatch.setattr(wm, "_identity", lambda kind, tid: room if tid == 1511057 else {})
    tmdb_seams["search"] = None
    _run(db)
    (f,) = _findings(db)
    assert f["details"]["item_id"] == mine
    assert _movie(db, theirs)["tmdb_id"] == 1511057


def test_the_first_run_on_a_server_only_lists_then_later_runs_fix(db, tmdb_seams):
    """Boulder approves the first batch himself: the first sweep re-points
    nothing, even an unlocked title it is sure about"""
    mid = _wrongly_matched(db)
    res, _ = _run(db)
    assert res.auto_fixed == 0 and tmdb_seams["identified"] == []
    assert _movie(db, mid)["tmdb_id"] == 1226863
    (f,) = _findings(db)
    assert f["details"]["right_tmdb_id"] == 463022
    assert db.get_setting(wm.FIRST_PASS_KEY) == "1"
    # the next sweep fixes it and the finding retires
    res, _ = _run(db)
    assert res.auto_fixed == 1
    assert _movie(db, mid)["tmdb_id"] == 463022
    assert _findings(db) == []


def test_a_first_run_that_errors_stays_a_first_run(db, tmdb_seams, monkeypatch):
    _wrongly_matched(db)
    monkeypatch.setattr(wm, "_identity", lambda kind, tid: {})     # tmdb didn't answer
    res, _ = _run(db)
    assert res.errors == 1
    assert db.get_setting(wm.FIRST_PASS_KEY) in (None, "")


def test_approving_a_first_run_finding_re_points_it(db, tmdb_seams):
    mid = _wrongly_matched(db)
    _run(db)
    (f,) = _findings(db)
    out = wm.WrongMatchesJob().fix(JobContext(db=db), f)
    assert out["success"] and out["action"] == "rematched"
    row = _movie(db, mid)
    assert row["tmdb_id"] == 463022 and row["year"] == 2018


def test_the_job_is_registered_and_on_by_default():
    from core.video.repair import get_all_jobs
    from core.video.repair.catalog import VIDEO_FINDING_TYPE_META
    job = get_all_jobs()["wrong_matches"]
    assert job.default_enabled is True
    assert "wrong_match" in VIDEO_FINDING_TYPE_META
