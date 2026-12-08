"""#2490 + #2493: one status vocabulary for overlay conditions, and Airing.

TMDB stores 'Returning Series', TVDB 'continuing', and a rule saved as
'returning' never matched either, so status banners went missing on applied
posters while the editor's sample preview showed them. the provider's word
goes through one normalizer now (stored status untouched), and a show whose
season is mid-run reads as Airing, from its episodes' air dates."""
from datetime import date, timedelta

import pytest

from core.video.overlays.apply import used_fields, values_signature
from core.video.overlays.compositor import _passes_when
from core.video.overlays.fields import canonical_status
from database.video_database import VideoDatabase

TODAY = date(2026, 12, 7)


def _d(days):
    return (TODAY + timedelta(days=days)).isoformat()


@pytest.mark.parametrize("raw,word", [
    ("Returning Series", "Returning"), ("continuing", "Returning"), ("Continuing", "Returning"),
    ("Ended", "Ended"), ("Canceled", "Canceled"), ("Cancelled", "Canceled"),
    ("In Production", "Upcoming"), ("Planned", "Upcoming"), ("Pilot", "Upcoming"),
    ("upcoming", "Upcoming"), (None, None), ("", None),
])
def test_every_provider_word_lands_on_one(raw, word):
    assert canonical_status(raw, today=TODAY) == word


def test_a_movie_is_released_or_upcoming():
    assert canonical_status("Released", kind="movie") == "Released"
    assert canonical_status("Post Production", kind="movie") == "Upcoming"
    assert canonical_status("Rumored", kind="movie") == "Upcoming"


def test_airing_needs_an_episode_just_out_and_one_coming():
    mid_run = dict(last_aired=_d(-3), next_airing=_d(4), today=TODAY)
    assert canonical_status("Returning Series", **mid_run) == "Airing"
    # between seasons: the next one is months off
    assert canonical_status("Returning Series", last_aired=_d(-200), next_airing=_d(90), today=TODAY) == "Returning"
    # a finale with nothing scheduled
    assert canonical_status("Returning Series", last_aired=_d(-2), next_airing=None, today=TODAY) == "Returning"
    # the provider's ended or canceled stands, whatever the dates
    assert canonical_status("Ended", **mid_run) == "Ended"
    assert canonical_status("Canceled", **mid_run) == "Canceled"


def test_nothing_aired_yet_is_upcoming_and_a_stale_upcoming_is_returning():
    assert canonical_status("Returning Series", last_aired=None, next_airing=_d(30), today=TODAY) == "Upcoming"
    assert canonical_status("In Production", last_aired=_d(-400), next_airing=None, today=TODAY) == "Returning"
    # no dates at all: the provider's word
    assert canonical_status("Returning Series", today=TODAY) == "Returning"


@pytest.mark.parametrize("saved", ["returning", "Returning", "Returning Series", "continuing"])
@pytest.mark.parametrize("stored", ["Returning Series", "Returning", "continuing"])
def test_a_status_rule_matches_whichever_word_either_side_uses(saved, stored):
    layer = {"when": {"field": "status", "op": "eq", "value": saved}}
    assert _passes_when(layer, {"status": stored})
    assert not _passes_when({"when": {"field": "status", "op": "neq", "value": saved}}, {"status": stored})
    assert not _passes_when({"when": {"field": "status", "op": "eq", "value": "ended"}}, {"status": stored})
    # a missing status matches no 'is', and every 'is not'
    assert not _passes_when(layer, {"status": None})
    assert _passes_when({"when": {"field": "status", "op": "neq", "value": saved}}, {})


def test_a_condition_field_is_part_of_what_triggers_a_re_render():
    definition = {"layers": [
        {"type": "text", "text": "AIRING", "when": {"field": "status", "op": "eq", "value": "airing"}},
        {"type": "row", "fields": ["imdb", "rt"]}]}
    assert used_fields(definition)[0] == {"status", "imdb", "rt"}
    assert values_signature(definition, {"status": "Airing"}) != values_signature(definition, {"status": "Returning"})


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _show(db, status, air_dates):
    conn = db._get_connection()
    try:
        sid = conn.execute("INSERT INTO shows(title, status) VALUES ('Dexter: Resurrection', ?)",
                           (status,)).lastrowid
        season = conn.execute("INSERT INTO seasons(show_id, season_number) VALUES (?, 1)", (sid,)).lastrowid
        for i, day in enumerate(air_dates, start=1):
            conn.execute("INSERT INTO episodes(show_id, season_id, season_number, episode_number, air_date) "
                         "VALUES (?, ?, 1, ?, ?)", (sid, season, i, day))
        conn.commit()
        return sid, season
    finally:
        conn.close()


def test_the_real_title_values_carry_the_normalized_status_and_keep_the_raw_one(db):
    today = date.today()
    sid, season = _show(db, "Returning Series",
                        [(today - timedelta(days=d)).isoformat() for d in (10, 3)]
                        + [(today + timedelta(days=4)).isoformat()])
    data = db.overlay_sample_data("show", sid)
    assert data["status"] == "Airing" and data["status_raw"] == "Returning Series"
    # a season shows its show's status, which the editor offers for seasons
    assert db.overlay_sample_data("season", season)["status"] == "Airing"
    # the stored status is never rewritten
    conn = db._get_connection()
    try:
        assert conn.execute("SELECT status FROM shows WHERE id=?", (sid,)).fetchone()[0] == "Returning Series"
    finally:
        conn.close()


def test_a_show_between_seasons_reads_returning(db):
    today = date.today()
    sid, _ = _show(db, "Returning Series", [(today - timedelta(days=300)).isoformat()])
    assert db.overlay_sample_data("show", sid)["status"] == "Returning"
