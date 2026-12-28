"""A show card's x/y eps (Library grid, Watchlist): the total is what you
have plus what you still want. Unaired episodes and unmonitored ones are not
gaps, and specials are never episodes (#3031)."""

from __future__ import annotations

from database.video_database import VideoDatabase

PAST, FUTURE = "2020-01-01", "2999-01-01"


def _db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _ahsoka(db):
    """S1 owned (2 eps), S2 announced but unaired (2), Specials aired, not owned (2)."""
    return db.upsert_show_tree("plex", {"server_id": "s1", "title": "Ahsoka", "tmdb_id": 114461,
                                        "seasons": [
        {"season_number": 1, "server_id": "se1", "episodes": [
            {"episode_number": n, "server_id": "e1%d" % n, "air_date": PAST,
             "file": {"relative_path": "s1e%d.mkv" % n}} for n in (1, 2)]},
        {"season_number": 2, "server_id": "se2", "episodes": [
            {"episode_number": n, "server_id": "e2%d" % n, "air_date": FUTURE} for n in (1, 2)]},
        {"season_number": 0, "server_id": "se0", "episodes": [
            {"episode_number": n, "server_id": "e0%d" % n, "air_date": PAST} for n in (1, 2)]}]})


def _card(db):
    it = db.query_library("shows", search="Ahsoka")["items"][0]
    return it["owned_count"], it["episode_count"]


def test_unaired_episodes_and_specials_are_not_counted(tmp_path):
    db = _db(tmp_path)
    _ahsoka(db)
    # S1 owned. S2 has not aired, and the two Specials are extras
    assert _card(db) == (2, 2)


def test_unmonitored_episodes_are_not_counted(tmp_path):
    db = _db(tmp_path)
    sid = _ahsoka(db)
    db.backfill_episodes(sid, 1, [{"episode_number": 3, "title": "E3", "air_date": PAST}])
    assert _card(db) == (2, 3)
    db.set_season_monitored(sid, 1, False)
    assert _card(db) == (2, 2)


def test_an_aired_monitored_gap_still_counts(tmp_path):
    db = _db(tmp_path)
    sid = _ahsoka(db)
    db.set_season_monitored(sid, 0, False)
    db.backfill_episodes(sid, 1, [{"episode_number": 3, "title": "E3", "air_date": PAST}])
    assert _card(db) == (2, 3)


def test_an_owned_file_in_an_unmonitored_season_still_counts(tmp_path):
    db = _db(tmp_path)
    sid = _ahsoka(db)
    db.set_season_monitored(sid, 1, False)
    assert _card(db) == (2, 2)                     # owned never outruns the total


def test_the_watchlist_card_counts_the_same_way(tmp_path):
    db = _db(tmp_path)
    sid = _ahsoka(db)
    db.set_season_monitored(sid, 0, False)
    db.add_to_watchlist("show", 114461, "Ahsoka", library_id=sid)
    show = next(w for w in db.list_watchlist("show") if w["tmdb_id"] == 114461)
    assert (show["owned_count"], show["episode_count"]) == (2, 2)


def _missing(db):
    return [it["title"] for it in db.query_library("shows", status="missing")["items"]]


def test_the_missing_filter_uses_the_cards_rule(tmp_path):
    """a show whose card reads 2/2 is not in Missing (#2018 follow-up)"""
    db = _db(tmp_path)
    sid = _ahsoka(db)
    assert _card(db) == (2, 2)
    assert _missing(db) == []                    # unaired S2 and the Specials aren't gaps
    db.backfill_episodes(sid, 1, [{"episode_number": 3, "title": "E3", "air_date": PAST}])
    assert _missing(db) == ["Ahsoka"]


# ── the show's own page (#3031) ─────────────────────────────────────────────

def _with_specials(db, *, regular=2, specials=3, owned_specials=1):
    file = lambda n: {"file": {"relative_path": f"{n}.mkv"}}  # noqa: E731
    return db.upsert_show_tree("plex", {"server_id": "s1", "title": "Show", "tmdb_id": 7, "seasons": [
        {"season_number": 1, "server_id": "se1", "episodes": [
            {"episode_number": n, "server_id": "a%d" % n, "air_date": PAST, **file("a%d" % n)}
            for n in range(1, regular + 1)]},
        {"season_number": 0, "server_id": "se0", "episodes": [
            {"episode_number": n, "server_id": "b%d" % n, "air_date": PAST,
             **(file("b%d" % n) if n <= owned_specials else {})} for n in range(1, specials + 1)]}]})


def _numbers(d):
    return d["episode_owned"], d["episode_total"], d["special_owned"], d["special_total"]


def test_a_complete_show_is_not_missing_its_specials(tmp_path):
    db = _db(tmp_path)
    sid = _with_specials(db)
    assert _numbers(db.show_detail(sid)) == (2, 2, 1, 3)
    # the season itself still says what is in it
    zero = next(s for s in db.show_detail(sid)["seasons"] if s["season_number"] == 0)
    assert (zero["episode_owned"], zero["episode_total"]) == (1, 3)


def test_watched_means_the_episodes_and_no_special_stands_in_for_one(tmp_path):
    db = _db(tmp_path)
    sid = _with_specials(db)
    eps = {(s["season_number"], e["episode_number"]): e["id"]
           for s in db.show_detail(sid)["seasons"] for e in s["episodes"]}
    db.set_watch_state("episode", eps[(1, 1)], True)
    db.set_watch_state("episode", eps[(0, 1)], True)
    d = db.show_detail(sid)
    assert (d["watched_episodes"], d["watched"]) == (1, False)
    db.set_watch_state("episode", eps[(1, 2)], True)
    d = db.show_detail(sid)
    assert (d["watched_episodes"], d["watched"]) == (2, True)


def test_a_show_that_is_nothing_but_specials_counts_them(tmp_path):
    db = _db(tmp_path)
    sid = _with_specials(db, regular=0)
    assert _numbers(db.show_detail(sid)) == (1, 3, 0, 0)


def test_guide_matches_marathon_without_watch_or_file_details(tmp_path):
    from core.player.guide.channels import marathon_items, marathon_seasons
    db = _db(tmp_path)
    sid = _ahsoka(db)
    full, small = db.show_detail(sid), db.show_detail(sid, guide=True)
    assert marathon_items(small) == marathon_items(full)
    assert marathon_seasons(small) == marathon_seasons(full) == [1, 1]
    assert "versions" not in small["seasons"][0]["episodes"][0]


def test_marathon_uses_owned_sibling_once(tmp_path):
    from core.player.guide.channels import marathon_items
    db = _db(tmp_path)
    sid = _ahsoka(db)
    sibling = db.upsert_show_tree("plex", {"server_id": "other", "title": "Ahsoka HD",
        "tmdb_id": 114461, "seasons": [{"season_number": 2, "server_id": "other2",
        "episodes": [{"episode_number": 1, "server_id": "other21", "title": "On disk",
                      "file": {"relative_path": "s2e1.mkv"}}]}]})
    assert sibling != sid
    for show in (sid, sibling):
        full = marathon_items(db.show_detail(show))
        assert len(full) == 3
        assert marathon_items(db.show_detail(show, guide=True)) == full
