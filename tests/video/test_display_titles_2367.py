"""#2367: choose which title the library shows.

How to Train Your Dragon is "Dragons" in france. the library showed the
server's title, always. Settings picks the server's (default), the original
one, or a country's; only what you see changes, movies.title stays the
server's because searches and grabs read it."""

from __future__ import annotations

import pytest

from core.player import catalog
from core.video import display_titles as dt
from database.video_database import VideoDatabase

DRAGON = {"name": "How to Train Your Dragon", "original_name": "How to Train Your Dragon",
          "regional": {"FR": ["Dragons", "Dragons 1"], "DE": ["Drachenzähmen leicht gemacht"]}}
TITAN = {"name": "Attack on Titan", "original_name": "進撃の巨人", "regional": {}}


@pytest.mark.parametrize("raw, want", [
    ("", ""), (None, ""), ("original", "original"), ("Original", "original"),
    ("fr", "FR"), ("FR", "FR"), ("xx1", ""), ("france", ""),
])
def test_the_setting_is_the_server_original_or_a_country(raw, want):
    assert dt.normalize_mode(raw) == want


def test_pick_reads_the_country_translation_first_and_falls_back_to_none():
    assert dt.pick("FR", None, DRAGON["regional"]) == "Dragons"
    assert dt.pick("FR", None, '{"FR": ["Dragons"]}') == "Dragons"
    assert dt.pick("IT", None, DRAGON["regional"]) is None
    assert dt.pick("original", "進撃の巨人", {}) == "進撃の巨人"
    assert dt.pick("", "x", DRAGON["regional"]) is None


@pytest.fixture()
def db(tmp_path, monkeypatch):
    # a test never starts the background pass
    monkeypatch.setattr(dt, "maybe_backfill", lambda force=False: False)
    d = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    conn = d._get_connection()
    conn.execute("INSERT INTO movies (server_source, server_id, title, year, tmdb_id, has_file) "
                 "VALUES ('plex', '1', 'How to Train Your Dragon', 2010, 10191, 1)")
    conn.execute("INSERT INTO movies (server_source, server_id, title, year, tmdb_id, has_file) "
                 "VALUES ('plex', '2', 'Some Film', 2011, 555, 1)")
    conn.commit()
    conn.close()
    return d


def _names(db):
    conn = db._get_connection()
    dt.store(conn, "movie", 10191, DRAGON)
    conn.commit()
    conn.close()


def _titles(db):
    conn = db._get_connection()
    try:
        return {r[0]: r[1] for r in catalog.owned_movies(conn)}
    finally:
        conn.close()


def test_off_shows_the_servers_title(db):
    _names(db)
    assert set(_titles(db).values()) == {"How to Train Your Dragon", "Some Film"}


def test_a_country_shows_its_title_and_a_title_without_one_keeps_the_servers(db):
    _names(db)
    db.set_setting(dt.SETTING, "FR")
    assert set(_titles(db).values()) == {"Dragons", "Some Film"}
    # the stored title is untouched: searches and grabs read it
    conn = db._get_connection()
    assert conn.execute("SELECT title FROM movies WHERE tmdb_id = 10191").fetchone()[0] \
        == "How to Train Your Dragon"
    conn.close()


def test_payloads_get_display_title_and_keep_title(db):
    _names(db)
    db.set_setting(dt.SETTING, "FR")
    items = [{"tmdb_id": 10191, "title": "How to Train Your Dragon"},
             {"tmdb_id": "555", "title": "Some Film"}, {"tmdb_id": None, "title": "Loose"}]
    conn = db._get_connection()
    dt.annotate(conn, "movie", items)
    conn.close()
    assert [i["display_title"] for i in items] == ["Dragons", "Some Film", "Loose"]
    assert items[0]["title"] == "How to Train Your Dragon"


def test_backfill_asks_only_for_titles_without_names(db):
    _names(db)
    asked = []

    def identity(kind, tmdb_id):
        asked.append((kind, tmdb_id))
        return TITAN if tmdb_id == 555 else {}

    assert dt.backfill(db, identity=identity) == 1
    assert asked == [("movie", 555)]
    db.set_setting(dt.SETTING, "original")
    assert "進撃の巨人" in _titles(db).values()
    # a second pass has nothing left to ask
    asked.clear()
    assert dt.backfill(db, identity=identity) == 0 and asked == []
