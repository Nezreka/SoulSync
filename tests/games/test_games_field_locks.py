"""#2778 #2780: where each field came from, locks that hold on every write
path, a source priority, and online requests only for what's missing."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from core.games import field_state
from core.games.enrichment import GamesEnrichment
from core.games.migration import count_needing_online, games_needing_online
from core.games.service import GamesLibrary
from database.games_database import GamesDatabase
from tests.games.fake_http import PNG_BYTES, FakeHTTP, FakeResponse


class StubIGDB:
    enabled = True

    def __init__(self, match=None):
        self.match = match
        self.calls = 0

    def match_game(self, title, system=None):
        self.calls += 1
        return self.match


class StubSS:
    enabled = True

    def __init__(self, art=None):
        self.art = art or {}
        self.calls = 0

    @staticmethod
    def supports_system(system):
        return True

    def lookup_by_hash(self, system, **kw):
        self.calls += 1
        return {"art": dict(self.art)} if self.art else None

    def lookup_by_name(self, system, rom_name, region=None):
        return None


_IGDB = {
    "igdb_id": 7, "name": "Alpha Quest IGDB", "slug": "alpha", "summary": "from igdb",
    "genres": ["Platform"], "release_date": "1995-01-01", "developer": "Dev", "publisher": "Pub",
    "rating": 80.0, "max_players_offline": 1, "max_players_online": None, "coop": False,
    "splitscreen": False, "cover_url": "https://igdb.example/cover.jpg",
}


def _alpha(library: GamesLibrary) -> int:
    return next(g["id"] for g in library.db.list_games() if g["name"] == "Alpha Quest (USA)")


def _enricher(library, tmp_path, igdb, ss) -> GamesEnrichment:
    http = FakeHTTP()
    http.add("GET", "ss.example", FakeResponse(200, content=PNG_BYTES))
    http.add("GET", "igdb.example", FakeResponse(200, content=PNG_BYTES))
    from core.games.artcache import GamesArtCache

    return GamesEnrichment(library.db, igdb=igdb, screenscraper=ss,
                           art_cache=GamesArtCache(tmp_path / "art", http=http))


def test_a_locked_field_holds_against_every_write_path(library: GamesLibrary) -> None:
    gid = _alpha(library)
    library.db.upsert_metadata(gid, {"name": "My Title", "summary": "mine"}, source="user")
    with library.db.connect() as conn:
        field_state.set_locks(conn, [gid], ["name"], True)
        conn.commit()
    # the scraper's write path
    library.db.upsert_metadata(gid, {"name": "IGDB Title", "genres": '["Platform"]'})
    # an old write path that knows nothing of locks
    with library.db.connect() as conn:
        conn.execute("UPDATE game_metadata SET name = 'raw', publisher = 'P' WHERE game_id = ?", (gid,))
        conn.commit()
    meta = library.db.get_metadata(gid)
    assert meta["name"] == "My Title"
    # unlocked fields in the same writes still land
    assert meta["genres"] == '["Platform"]' and meta["publisher"] == "P"


def test_locked_art_is_kept_and_the_override_is_explicit(library: GamesLibrary) -> None:
    gid = _alpha(library)
    library.db.record_art(gid, "boxart", "gamelist", "./box.png", "/art/a.png")
    library.db.upsert_metadata(gid, {"cover_url": "https://x/cover.jpg"})
    with library.db.connect() as conn:
        field_state.set_locks(conn, [gid], ["art:boxart", "summary"], True)
        conn.commit()
    library.db.record_art(gid, "boxart", "screenscraper", "https://ss/box.png", "/art/b.png")
    library.db.upsert_metadata(gid, {"cover_url": "https://y/other.jpg"})
    with library.db.connect() as conn:
        conn.execute("DELETE FROM game_art WHERE game_id = ?", (gid,))
        conn.commit()
    assert library.db.art_for(gid, "boxart")["local_path"] == "/art/a.png"
    assert library.db.get_metadata(gid)["cover_url"] == "https://x/cover.jpg"
    # the override: one field, replaced, still locked, source user
    with library.db.connect() as conn:
        field_state.override_field(conn, gid, "summary", "hand written")
        conn.commit()
        state = field_state.states_for(conn, gid)["summary"]
    assert library.db.get_metadata(gid)["summary"] == "hand written"
    assert state == {**state, "source": "user", "locked": True}


def test_source_priority_fills_but_never_downgrades(library: GamesLibrary) -> None:
    gid = _alpha(library)
    library.db.upsert_metadata(gid, {"summary": "from igdb", "developer": "Dev"}, source="igdb")
    # a collection's gamelist outranks online by default
    library.db.upsert_metadata(gid, {"summary": "from gamelist"}, source="gamelist")
    assert library.db.get_metadata(gid)["summary"] == "from gamelist"
    # online can't take it back, but fills what's empty
    library.db.upsert_metadata(gid, {"summary": "igdb again", "publisher": "Pub"}, source="igdb")
    meta = library.db.get_metadata(gid)
    assert (meta["summary"], meta["publisher"]) == ("from gamelist", "Pub")
    # a hand edit beats every source, locked or not
    library.db.upsert_metadata(gid, {"developer": "Me"}, source="user")
    library.db.upsert_metadata(gid, {"developer": "Gamelist Dev"}, source="gamelist")
    assert library.db.get_metadata(gid)["developer"] == "Me"
    # replace=False only fills
    library.db.upsert_metadata(gid, {"publisher": "GL Pub", "rating": 50.0}, source="gamelist", replace=False)
    meta = library.db.get_metadata(gid)
    assert (meta["publisher"], meta["rating"]) == ("Pub", 50.0)
    # the order is the user's: online first makes igdb win over gamelist
    library.db.set_setting(field_state.KEY_PRIORITY, json.dumps(["online", "romm", "gamelist"]))
    library.db.upsert_metadata(gid, {"summary": "igdb wins now"}, source="igdb")
    assert library.db.get_metadata(gid)["summary"] == "igdb wins now"
    with library.db.connect() as conn:
        assert field_state.states_for(conn, gid)["summary"]["source"] == "igdb"


def test_a_refresh_fills_an_unlocked_genre_and_keeps_a_locked_title_and_cover(
    library: GamesLibrary, tmp_path: Path
) -> None:
    gid = _alpha(library)
    library.db.upsert_metadata(gid, {"name": "Curated", "summary": "kept"}, source="gamelist")
    library.db.record_art(gid, "boxart", "gamelist", "./box.png", "/art/curated.png")
    with library.db.connect() as conn:
        field_state.set_locks(conn, [gid], ["name", "art:boxart"], True)
        conn.commit()
    igdb, ss = StubIGDB(_IGDB), StubSS({"boxart": "https://ss.example/box.png",
                                        "screenshot": "https://ss.example/shot.png"})
    result = _enricher(library, tmp_path, igdb, ss).enrich_game(gid)
    meta = library.db.get_metadata(gid)
    assert meta["name"] == "Curated" and json.loads(meta["genres"]) == ["Platform"]
    # the gamelist description outranks igdb: not replaced
    assert meta["summary"] == "kept"
    assert library.db.art_for(gid, "boxart")["local_path"] == "/art/curated.png"
    assert library.db.art_for(gid, "screenshot")["source"] == "screenscraper"
    assert result["state"] == "enriched"


def test_gaps_only_asks_for_nothing_when_complete_and_keeps_the_description(
    library: GamesLibrary, tmp_path: Path
) -> None:
    gid = _alpha(library)
    full = {"summary": "s", "genres": '["A"]', "release_date": "1990", "developer": "d", "publisher": "p"}
    library.db.upsert_metadata(gid, {**full, "enrichment_state": "enriched"}, source="gamelist")
    for kind in ("boxart", "screenshot", "title_screen"):
        library.db.record_art(gid, kind, "gamelist", None, f"/art/{kind}.png")
    igdb, ss = StubIGDB(_IGDB), StubSS({"boxart": "https://ss.example/box.png"})
    enricher = _enricher(library, tmp_path, igdb, ss)
    assert enricher.enrich_game(gid, only_missing=True)["state"] == "complete"
    assert igdb.calls == 0 and ss.calls == 0

    # a missing cover: only art is asked for, the description is untouched
    with library.db.connect() as conn:
        conn.execute("DELETE FROM game_art WHERE game_id = ? AND kind = 'boxart'", (gid,))
        conn.commit()
    res = enricher.enrich_game(gid, only_missing=True)
    assert igdb.calls == 0 and ss.calls == 1
    assert res["art"] == {"boxart": "screenscraper"}
    assert library.db.get_metadata(gid)["summary"] == "s"


def test_gaps_only_never_replaces_and_a_miss_keeps_the_state(library: GamesLibrary, tmp_path: Path) -> None:
    gid = _alpha(library)
    library.db.upsert_metadata(gid, {"summary": "mine", "enrichment_state": "enriched"}, source="gamelist")
    igdb = StubIGDB(None)
    enricher = _enricher(library, tmp_path, igdb, StubSS())
    enricher.enrich_game(gid, only_missing=True)
    assert igdb.calls == 1
    meta = library.db.get_metadata(gid)
    assert meta["enrichment_state"] == "enriched" and meta["summary"] == "mine"
    igdb.match = {**_IGDB, "summary": "online"}
    enricher.enrich_game(gid, only_missing=True)
    meta = library.db.get_metadata(gid)
    assert meta["summary"] == "mine" and meta["developer"] == "Dev"


def test_the_count_before_starting(library: GamesLibrary, tmp_path: Path) -> None:
    gid = _alpha(library)
    assert count_needing_online(library.db) == {"owned": 0, "needs_online": 0, "complete": 0}
    with library.db.connect() as conn:
        rom = conn.execute("SELECT id FROM game_roms WHERE game_id = ?", (gid,)).fetchone()[0]
        conn.commit()
    library.db.record_external_file(rom, str(tmp_path / "a.sfc"), archive_member=None, size=1, sha1="x")
    assert count_needing_online(library.db)["needs_online"] == 1
    full = {"summary": "s", "genres": '["A"]', "release_date": "1990", "developer": "d", "publisher": "p"}
    library.db.upsert_metadata(gid, full, source="gamelist")
    for kind in ("boxart", "screenshot", "title_screen"):
        library.db.record_art(gid, kind, "gamelist", None, f"/art/{kind}.png")
    assert count_needing_online(library.db) == {"owned": 1, "needs_online": 0, "complete": 1}
    assert games_needing_online(library.db) == []


def test_an_older_database_gets_the_tables_and_triggers(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    GamesDatabase(str(path))
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TRIGGER trg_game_meta_lock_name")
        conn.execute("DROP TABLE game_field_state")
        conn.execute("PRAGMA user_version = 14")
    from database import games_database

    games_database._initialized_paths.discard(str(path.resolve()))
    GamesDatabase(str(path))
    with sqlite3.connect(path) as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert {"game_field_state", "game_media_refs", "game_import_links", "trg_game_meta_lock_name",
                "trg_game_art_lock_update", "idx_game_import_links_game"} <= names
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 15


@pytest.mark.parametrize("raw,expected", [
    (None, ("gamelist", "romm", "online")),
    ('["online","gamelist"]', ("online", "gamelist", "romm")),
    ("romm, bogus, romm", ("romm", "gamelist", "online")),
])
def test_priority_parsing(raw, expected) -> None:
    assert field_state.parse_priority(raw) == expected
    assert field_state.rank("user", expected) == 0


def test_routes_edit_lock_bulk_protect_and_priority(library: GamesLibrary) -> None:
    from flask import Flask

    import api.games as gamesapi

    gid = _alpha(library)
    others = [g["id"] for g in library.db.list_games() if g["id"] != gid]
    gamesapi._games_library = library
    try:
        app = Flask(__name__)
        app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
        c = app.test_client()
        url = f"/api/games/metadata/{gid}/fields"
        out = c.post(url, json={"field": "name", "value": "Hand Typed", "lock": True}).get_json()
        name = next(f for f in out["fields"] if f["field"] == "name")
        assert name == {**name, "value": "Hand Typed", "source": "user", "locked": True}
        library.db.upsert_metadata(gid, {"name": "IGDB"}, source="igdb")
        assert library.db.get_metadata(gid)["name"] == "Hand Typed"
        # editing a locked field through the panel is the explicit override
        c.post(url, json={"field": "name", "value": "Second Edit"})
        assert library.db.get_metadata(gid)["name"] == "Second Edit"
        assert c.post(url, json={"field": "release_date", "value": "soon"}).status_code == 400
        assert c.post(url, json={"field": "bogus", "lock": True}).status_code == 400
        assert c.post(url, json={"field": "art:boxart", "value": "x"}).status_code == 400

        res = c.post("/api/games/metadata/locks", json={"game_ids": others + [999999], "fields": "all"}).get_json()
        assert res["games"] == len(others)
        with library.db.connect() as conn:
            assert field_state.states_for(conn, others[0])["art:boxart"]["locked"] is True
        assert c.post("/api/games/metadata/locks", json={"game_ids": "x", "fields": "all"}).status_code == 400
        # by scope: imported games (none yet), a console's owned games
        res = c.post("/api/games/metadata/locks", json={"scope": "imported", "fields": ["name"]}).get_json()
        assert res["games"] == 0
        assert c.post("/api/games/metadata/locks", json={"scope": "system", "fields": "all"}).status_code == 400

        got = c.post("/api/games/metadata/priority", json={"order": ["romm", "online"]}).get_json()
        assert got["order"] == ["romm", "online", "gamelist"]
        assert c.get("/api/games/metadata/gaps").get_json()["owned"] == 0
    finally:
        gamesapi._games_library = None


def test_the_write_filter_itself_drops_locked_fields(library: GamesLibrary) -> None:
    """the triggers are the second wall; the filter is the first (and keeps a
    locked field's source from being stamped)"""
    gid = _alpha(library)
    library.db.upsert_metadata(gid, {"name": "Mine"}, source="user")
    with library.db.connect() as conn:
        field_state.set_locks(conn, [gid], ["name", "summary"], True)
        out = field_state.filter_writable(conn, gid, {"name": "X", "summary": "Y", "slug": "s"}, "user")
    assert out == {"slug": "s"}
