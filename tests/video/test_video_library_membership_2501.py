"""#2501: a movie with files in more than one video library belongs to each.

Plex keeps a 1080p and a 4K version as one movie; SoulSync's Movies and Movies
4K libraries hold one file each. The movie stays one title (one row, one
poster) but is in both libraries: the library filters and their counts, the
library manager, the movie page, ownership of each library's wishlist row,
which file an upgrade may replace, which copies count as "extra", and the
per-library switches that act on one file all follow the file's own library.
"""

from __future__ import annotations

import os

import pytest

import core.video.libraries as libs
from database.video_database import VideoDatabase


@pytest.fixture(autouse=True)
def _no_tmdb(monkeypatch):
    monkeypatch.setattr(libs, "title_tags", lambda db, kind, tmdb_id: {"genres": [], "keywords": []})


@pytest.fixture()
def db(tmp_path):
    vdb = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    vdb.set_setting("movies_path", "/media/movies")
    vdb.set_setting("tv_path", "/media/tv")
    vdb.set_setting("movies_4k_enabled", "1")
    vdb.set_setting("movies_4k_path", "/media/movies-4k")
    return vdb


def _lib(db, builtin, kind="movie"):
    return next(x for x in libs.list_libraries(db, kind) if x["builtin"] == builtin)


def _movie(db, sid, tmdb, files, title=None):
    return db.upsert_movie("plex", {
        "server_id": sid, "title": title or f"Film {tmdb}", "tmdb_id": tmdb,
        "files": [{"relative_path": p, "resolution": r, "size_bytes": z} for p, r, z in files]})


HD = "/media/movies/{t}/{t}.1080p.mkv"
UHD = "/media/movies-4k/{t}/{t}.2160p.mkv"


def _reporter_library(db):
    """the reporter's shape, small: 1080p only, both, 4K only, and one in
    no library folder"""
    ids = {}
    for n in range(1, 5):                                  # 1080p only
        ids[f"hd{n}"] = _movie(db, f"hd{n}", 100 + n, [(HD.format(t=f"hd{n}"), "1080p", 5)])
    for n in range(1, 4):                                  # both, one Plex movie
        t = f"both{n}"
        ids[t] = _movie(db, t, 200 + n, [(HD.format(t=t), "1080p", 5), (UHD.format(t=t), "2160p", 50)])
    for n in range(1, 3):                                  # 4K only
        t = f"uhd{n}"
        ids[t] = _movie(db, t, 300 + n, [(UHD.format(t=t), "2160p", 50)])
    ids["legacy"] = _movie(db, "legacy", 400, [("/old/legacy/legacy.mkv", "720p", 3)])
    libs.attribute_files(db)
    return ids


def _filter_total(db, lib_id):
    out = db.query_library("movie", video_library=lib_id, limit=500)
    return out["pagination"]["total_count"]


# ── membership by file ───────────────────────────────────────────────────────

@pytest.mark.parametrize("reverse", [False, True], ids=["scan-order", "reversed"])
def test_bulk_attribution_maps_windows_paths_before_matching_libraries(db, reverse):
    from core.video import drive_map

    main, four_k = _lib(db, "main")["id"], _lib(db, "4k")["id"]
    comedy = libs.create_library(db, {"kind": "movie", "name": "Stand-Up", "path": "/media/comedy"})["id"]
    hd = r"M:\Libraries\1080p\Film\Film.1080p.mkv"
    uhd = r"M:\Libraries\4K\Film\Film.2160p.mkv"
    stand_up = r"M:\Libraries\Comedy/Stand-Up.mkv"
    legacy = r"N:\Legacy\Old.mkv"
    drive_map.save(db, [
        {"server": r"M:\Libraries\1080p", "local": "/media/movies"},
        {"server": r"M:\Libraries\4K", "local": "/media/movies-4k"},
        {"server": r"M:\Libraries\Comedy", "local": "/media/comedy"},
    ])
    versions = [(hd, "1080p", 5), (uhd, "2160p", 50)]
    movies = [("stand-up", 100, [(stand_up, "1080p", 8)]),
              ("film", 200, versions), ("old", 300, [(legacy, "720p", 3)])]
    if reverse:
        versions.reverse()
        movies.reverse()
    titles = {sid: _movie(db, sid, tmdb, files) for sid, tmdb, files in movies}

    def attribution():
        conn = db.connect()
        try:
            return (
                dict(conn.execute("SELECT relative_path, library_id FROM video_file_libraries")),
                {tuple(r) for r in conn.execute("SELECT title_id, library_id, files FROM video_title_memberships")},
                dict(conn.execute("SELECT server_id, video_library_id FROM movies")),
            )
        finally:
            conn.close()

    libs.attribute_files(db)
    bulk = attribution()
    assert bulk == (
        {hd: main, uhd: four_k, stand_up: comedy, legacy: None},
        {(titles["film"], main, 1), (titles["film"], four_k, 1), (titles["stand-up"], comedy, 1)},
        {"film": four_k, "stand-up": comedy, "old": None},
    )
    for movie_id in titles.values():
        libs.attribute_title(db, "movie", movie_id)
    assert attribution() == bulk


def test_bulk_attribution_honors_a_more_specific_mapping_for_one_file(db):
    from core.video import drive_map

    main, four_k = _lib(db, "main")["id"], _lib(db, "4k")["id"]
    hd, uhd = "M:/Libraries/Film/Film.1080p.mkv", "M:/Libraries/Film/Film.2160p.mkv"
    drive_map.save(db, [
        {"server": "M:/Libraries", "local": "/media/movies"},
        {"server": uhd, "local": "/media/movies-4k/Film/Film.2160p.mkv"},
    ])
    mid = _movie(db, "film", 200, [(hd, "1080p", 5), (uhd, "2160p", 50)])

    libs.attribute_files(db)

    assert [(m["id"], m["files"], m["main"]) for m in libs.memberships(db, "movie", mid)] == [
        (four_k, 1, True), (main, 1, False),
    ]


@pytest.mark.parametrize("local", ["/media/movies", pytest.param(
    "//media/movies", id="posix-double-slash",
    marks=pytest.mark.skipif(os.name != "posix", reason="double slash semantics are POSIX-specific"),
)])
def test_bulk_attribution_does_not_reuse_a_lookup_for_an_exact_library_root(db, local):
    from core.video import drive_map

    main = _lib(db, "main")["id"]
    drive_map.save(db, [{"server": "M:/elsewhere/Film.mkv", "local": local}])
    inside = _movie(db, "mapped", 100, [("M:/elsewhere/Film.mkv", "1080p", 5)])
    outside = _movie(db, "unmapped", 200, [(local.rsplit("/", 1)[0] + "/Other.mkv", "1080p", 5)])

    libs.attribute_files(db)

    assert [m["id"] for m in libs.memberships(db, "movie", inside)] == [main]
    assert libs.memberships(db, "movie", outside) == []


@pytest.mark.skipif(os.name != "posix", reason="backslashes are literal on POSIX")
def test_bulk_attribution_preserves_unmapped_literal_backslashes(db):
    main = _lib(db, "main")["id"]
    inside = _movie(db, "inside", 100, [("/media/movies/Film.mkv", "1080p", 5)])
    outside = _movie(db, "outside", 200, [(r"/media/movies\Other.mkv", "1080p", 5)])

    libs.attribute_files(db)

    assert [m["id"] for m in libs.memberships(db, "movie", inside)] == [main]
    assert libs.memberships(db, "movie", outside) == []


def test_bulk_attribution_maps_windows_episode_paths(db):
    from core.video import drive_map

    db.set_setting("tv_4k_enabled", "1")
    db.set_setting("tv_4k_path", "/media/tv-4k")
    main, four_k = _lib(db, "main", "show")["id"], _lib(db, "4k", "show")["id"]
    drive_map.save(db, [
        {"server": r"M:\TV\HD", "local": "/media/tv"},
        {"server": r"M:\TV\4K", "local": "/media/tv-4k"},
    ])
    sid = db.upsert_show_tree("plex", {
        "server_id": "show", "title": "Show",
        "seasons": [{"season_number": 1, "episodes": [
            {"server_id": f"ep{n}", "episode_number": n, "files": [{"relative_path": path}]}
            for n, path in enumerate(
                [r"M:\TV\HD\Show\S01E01.mkv", r"M:\TV\4K\Show\S01E02.mkv", r"M:\TV\4K\Show\S01E03.mkv"], 1)
        ]}],
    })

    libs.attribute_files(db)

    assert [(m["id"], m["files"], m["main"]) for m in libs.memberships(db, "show", sid)] == [
        (four_k, 2, True), (main, 1, False),
    ]


def test_a_movie_with_both_versions_is_in_both_libraries(db):
    _reporter_library(db)
    main, four_k = _lib(db, "main")["id"], _lib(db, "4k")["id"]
    # the reporter's expectation: Movies = 1080p only + both; Movies 4K = both + 4K only
    assert _filter_total(db, main) == 4 + 3
    assert _filter_total(db, four_k) == 3 + 2
    # and once in the whole collection
    assert db.query_library("movie", limit=500)["pagination"]["total_count"] == 4 + 3 + 2 + 1


def test_the_main_library_is_still_the_largest_files(db):
    ids = _reporter_library(db)
    four_k = _lib(db, "4k")["id"]
    conn = db._get_connection()
    try:
        main_of = conn.execute("SELECT video_library_id FROM movies WHERE id=?", (ids["both1"],)).fetchone()[0]
        legacy = conn.execute("SELECT video_library_id FROM movies WHERE id=?", (ids["legacy"],)).fetchone()[0]
    finally:
        conn.close()
    assert main_of == four_k and legacy is None
    assert [m["name"] for m in libs.memberships(db, "movie", ids["both1"])] == ["Movies 4K", "Movies"]


def test_memberships_follow_the_files_on_the_next_attribution(db):
    ids = _reporter_library(db)
    main = _lib(db, "main")["id"]
    # the 1080p file of both1 is deleted on the server: next scan, Movies drops it
    _movie(db, "both1", 201, [(UHD.format(t="both1"), "2160p", 50)])
    libs.attribute_files(db)
    assert _filter_total(db, main) == 4 + 2
    assert [m["name"] for m in libs.memberships(db, "movie", ids["both1"])] == ["Movies 4K"]


# ── ownership: each library's row by that library's file ─────────────────────

def test_the_movies_row_is_owned_by_its_1080p_file_when_4k_is_a_wanted_copy(db):
    _reporter_library(db)
    four_k = _lib(db, "4k")["id"]
    db.add_movie_to_wishlist(201, "both1")
    libs.add_copy(db, "movie", 201, four_k, title="both1")
    rows = {r["video_library_id"]: r for r in db.movie_wishlist_to_download(due_only=False)
            if r["tmdb_id"] == 201}
    # before #2501 the movie row sat in Movies 4K only, so the Movies row
    # read as missing and the 1080p would be grabbed again
    assert rows[None]["owned"] == 1 and rows[None]["owned_resolutions"] == "1080p"
    assert rows[four_k]["owned"] == 1 and rows[four_k]["owned_resolutions"] == "2160p"


def test_an_upgrade_only_looks_at_the_file_in_its_own_library(db, monkeypatch):
    import core.video.download_monitor as dm
    import core.video.path_resolver as pr
    _reporter_library(db)
    monkeypatch.setattr(pr, "resolve_video_file_path", lambda p, *a, **k: p)
    # the title's own download, filed into Movies (no copy wanted anywhere):
    # before, the largest file (the 4K) was the one it landed beside and replaced
    own = dm._owned_library_dir(db, {"kind": "movie", "media_id": "201", "media_source": "tmdb",
                                     "target_dir": "/media/movies"})
    four = dm._owned_library_dir(db, {"kind": "movie", "media_id": "201", "media_source": "tmdb",
                                      "target_dir": "/media/movies-4k"})
    assert own == "/media/movies/both1" and four == "/media/movies-4k/both1"
    # a movie in one library only: every file, as before
    hd = dm._owned_library_dir(db, {"kind": "movie", "media_id": "101", "media_source": "tmdb",
                                    "target_dir": "/media/movies-4k"})
    assert hd == "/media/movies/hd1"


# ── extra copies: one per library is not an extra ────────────────────────────

def test_versions_in_two_libraries_are_not_extra_copies(db):
    from core.video import library_actions
    ids = _reporter_library(db)
    plan = library_actions.extra_copies_plan(db, "movie", ids["both1"], disk=_NoDisk())
    assert plan["groups"] == []
    # a real duplicate inside one library still is one
    _movie(db, "both1", 201, [(HD.format(t="both1"), "1080p", 5),
                              ("/media/movies/both1/both1.720p.mkv", "720p", 3),
                              (UHD.format(t="both1"), "2160p", 50)])
    libs.attribute_files(db)
    plan = library_actions.extra_copies_plan(db, "movie", ids["both1"], disk=_NoDisk())
    assert len(plan["groups"]) == 1
    assert [r["filename"] for r in plan["groups"][0]["remove"]] == ["both1.720p.mkv"]


def test_the_library_manager_counts_and_filters_by_file(db):
    from core.video import library_manager
    _reporter_library(db)
    main, four_k = _lib(db, "main")["id"], _lib(db, "4k")["id"]
    library_manager.forget(db)
    rows = library_manager._snapshot(db, "movies", None)
    both = next(r for r in rows if r["tmdb_id"] == 201)
    assert both["video_library_ids"] == [four_k, main] and both["extra_copies"] == 0
    facets = library_manager.facets(db, "movies")
    assert facets["library_counts"] == {str(main): 7, str(four_k): 5}
    test = library_manager._compile({"video_library": str(main)}, None)
    assert sum(1 for r in rows if test(r)) == 7


class _NoDisk:
    def locate(self, row):
        return row.get("relative_path")


# ── the title's own wish, with no copies wanted (review of #2501) ────────────

def _set_filed(db, tmdb, lib_id):
    conn = db._get_connection()
    try:
        conn.execute("UPDATE video_wishlist SET filed_library_id=? WHERE tmdb_id=? AND kind='movie' "
                     "AND video_library_id IS NULL", (lib_id, tmdb))
        conn.commit()
    finally:
        conn.close()


def _own_row(db, tmdb):
    return next(r for r in db.movie_wishlist_to_download(due_only=False)
                if r["tmdb_id"] == tmdb and r["video_library_id"] is None)


def test_a_4k_file_never_stands_in_for_the_movies_wish(db):
    main = _lib(db, "main")["id"]
    _movie(db, "mix", 500, [("/media/movies/mix/mix.720p.mkv", "720p", 5),
                            ("/media/movies-4k/mix/mix.2160p.mkv", "2160p", 50)])
    _movie(db, "only4k", 501, [("/media/movies-4k/only4k/only4k.2160p.mkv", "2160p", 50)])
    libs.attribute_files(db)
    for tmdb in (500, 501):
        db.add_movie_to_wishlist(tmdb, f"t{tmdb}")
        _set_filed(db, tmdb, main)
    # filed into Movies: the 720p owns it, the 2160p in Movies 4K doesn't count
    # toward the cutoff; a 4K-only title reads as missing in Movies
    assert _own_row(db, 500)["owned_resolutions"] == "720p"
    assert _own_row(db, 501)["owned"] == 0


def test_a_wish_whose_library_is_unknown(db):
    _movie(db, "mix", 500, [("/media/movies/mix/mix.720p.mkv", "720p", 5),
                            ("/media/movies-4k/mix/mix.2160p.mkv", "2160p", 50)])
    _movie(db, "only4k", 501, [("/media/movies-4k/only4k/only4k.2160p.mkv", "2160p", 50)])
    libs.attribute_files(db)
    db.add_movie_to_wishlist(500, "mix")
    db.add_movie_to_wishlist(501, "only4k")
    # in two libraries: the default library's file (Movies)
    assert _own_row(db, 500)["owned_resolutions"] == "720p"
    # in one library: any file, as before #2501 (a 4K-profile title files there)
    assert _own_row(db, 501)["owned"] == 1


# ── keeping it current, and the other versions left alone ─────────────────────

def test_a_move_leaves_the_other_librarys_version_alone(db, monkeypatch):
    from core.video import bulk_ops, file_ops
    ids = _reporter_library(db)
    main = _lib(db, "main")["id"]
    monkeypatch.setattr(file_ops, "_locate", lambda db, row, *a: row["relative_path"])
    plan = bulk_ops.move_plan(db, "movie", ids["both1"], main)
    skipped = {s["filename"]: s["reason"] for s in plan.get("skipped", [])}
    assert "both1.2160p.mkv" in skipped and "Movies 4K" in skipped["both1.2160p.mkv"]
    assert not any(m["filename"] == "both1.2160p.mkv" for m in plan.get("moves", []))


def test_a_landed_file_counts_for_its_library_at_once(db):
    four_k = _lib(db, "4k")["id"]
    mid = _movie(db, "hd9", 109, [(HD.format(t="hd9"), "1080p", 5)])
    libs.attribute_files(db)
    db.own_landed_movie("plex", owned_id="ss:x", row_id=mid, tmdb_id=109,
                        file={"relative_path": UHD.format(t="hd9"), "resolution": "2160p", "size_bytes": 50})
    libs.attribute_title(db, "movie", mid)
    assert {m["name"] for m in libs.memberships(db, "movie", mid)} == {"Movies", "Movies 4K"}
    assert _filter_total(db, four_k) == 1


def test_no_copy_is_offered_in_a_library_it_is_already_in(db, monkeypatch):
    import api.player_stream as ps
    import api.video as videoapi
    ids = _reporter_library(db)
    monkeypatch.setattr(videoapi, "get_video_db", lambda: db)
    assert ps._copy_offer("movie", {"item_id": ids["both1"]}) is None


# ── #2571: a windows server's paths on linux ─────────────────────────────────

def test_windows_server_paths_go_to_each_files_own_library(db):
    """plex on windows, soulsync in linux docker: M:\\Libraries\\... mapped to
    /media/Libraries/... os.path.dirname of a backslash path is '' on linux,
    so every file used to share the first file's library (all of the
    reporter's movies landed in Stand-Up Comedy)"""
    from core.video import drive_map
    db.set_setting("movies_path", "/media/Libraries/Movies/1080p")
    db.set_setting("movies_4k_path", "/media/Libraries/Movies/4K")
    comedy = libs.create_library(db, {"kind": "movie", "name": "Stand-Up Comedy",
                                      "path": "/media/Libraries/Stand-Up Comedy"})["id"]
    drive_map.save(db, [{"server": "M:\\Libraries", "local": "/media/Libraries", "kind": "movie"}])
    main, four_k = _lib(db, "main")["id"], _lib(db, "4k")["id"]
    # the comedy file first: it used to set the cached '' folder for the rest
    stand = _movie(db, "s", 501, [("M:\\Libraries\\Stand-Up Comedy\\Bit\\Bit.mkv", "1080p", 5)])
    hd = _movie(db, "h", 502, [("M:\\Libraries\\Movies\\1080p\\Film\\Film.mkv", "1080p", 5)])
    both = _movie(db, "b", 503, [("M:\\Libraries\\Movies\\1080p\\Two\\Two.mkv", "1080p", 5),
                                 ("M:/Libraries/Movies/4K/Two/Two.mkv", "2160p", 50)])
    lost = _movie(db, "l", 504, [("Q:\\Elsewhere\\Lost\\Lost.mkv", "1080p", 5)])
    libs.attribute_files(db)
    conn = db.connect()
    try:
        got = {r[0]: r[1] for r in conn.execute("SELECT id, video_library_id FROM movies")}
        members = sorted(tuple(r) for r in conn.execute("SELECT title_id, library_id FROM video_title_memberships "
                                      "WHERE kind='movie'").fetchall())
    finally:
        conn.close()
    assert got[stand] == comedy and got[hd] == main and got[both] == four_k
    # an unmapped path inherits nobody's library
    assert got[lost] is None
    assert members == sorted([(stand, comedy), (hd, main), (both, main), (both, four_k)])
    # one title at a time agrees with the bulk pass
    libs.attribute_title(db, "movie", both)
    conn = db.connect()
    try:
        again = sorted(tuple(r) for r in conn.execute("SELECT title_id, library_id FROM video_title_memberships "
                                    "WHERE kind='movie'").fetchall())
    finally:
        conn.close()
    assert again == members

