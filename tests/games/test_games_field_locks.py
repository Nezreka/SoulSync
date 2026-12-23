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
    # the first ask found nothing and is remembered: retry asks again
    enricher.enrich_game(gid, only_missing=True)
    assert igdb.calls == 1
    enricher.enrich_game(gid, only_missing=True, retry=True)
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


def test_a_real_v14_database_upgrades_with_its_data(tmp_path: Path) -> None:
    """dev's v14 schema, with a game, its metadata and art, upgraded in place"""
    from database import games_database

    path = tmp_path / "v14.db"
    v14 = (Path(__file__).parent / "fixtures" / "games_schema_v14.sql").read_text(encoding="utf-8")
    with sqlite3.connect(path) as conn:
        conn.executescript(v14)
        conn.execute("INSERT INTO game_systems (id, code, name) VALUES (1, 'snes', 'SNES')")
        conn.execute("INSERT INTO games (id, system_id, name) VALUES (1, 1, 'Alpha Quest (USA)')")
        conn.execute("INSERT INTO game_roms (game_id, name, size, sha1) VALUES (1, 'a.sfc', 1, 'aa')")
        conn.execute("INSERT INTO game_metadata (game_id, name, summary, enrichment_state) "
                     "VALUES (1, 'Alpha', 'old words', 'enriched')")
        conn.execute("INSERT INTO game_art (game_id, kind, source, local_path) VALUES (1, 'boxart', 'igdb', '/a.png')")
        conn.execute("PRAGMA user_version = 14")
        assert "game_field_state" not in {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    games_database._initialized_paths.discard(str(path.resolve()))
    db = GamesDatabase(str(path))
    with sqlite3.connect(path) as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert {"game_field_state", "game_media_refs", "game_import_links", "trg_game_meta_lock_name",
                "trg_game_art_lock_update", "trg_game_art_lock_insert", "idx_game_import_links_game",
                "idx_game_art_local_path"} <= names
        assert conn.execute("PRAGMA user_version").fetchone()[0] == games_database.SCHEMA_VERSION
    assert db.get_metadata(1)["summary"] == "old words"
    assert db.art_for(1, "boxart")["local_path"] == "/a.png"
    # and the upgraded db enforces locks
    with db.connect() as conn:
        field_state.set_locks(conn, [1], ["summary"], True)
        conn.commit()
    db.upsert_metadata(1, {"summary": "new"})
    assert db.get_metadata(1)["summary"] == "old words"
    # a second start is a no-op
    games_database._initialized_paths.discard(str(path.resolve()))
    GamesDatabase(str(path))


def test_a_field_state_table_from_before_tried_at_gets_the_column(tmp_path: Path) -> None:
    from database import games_database

    path = tmp_path / "early.db"
    GamesDatabase(str(path))
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE game_field_state")
        conn.execute("CREATE TABLE game_field_state (game_id INTEGER NOT NULL, field TEXT NOT NULL, source TEXT, "
                     "locked INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                     "PRIMARY KEY (game_id, field)) WITHOUT ROWID")
    games_database._initialized_paths.discard(str(path.resolve()))
    GamesDatabase(str(path))
    with sqlite3.connect(path) as conn:
        assert "tried_at" in {r[1] for r in conn.execute("PRAGMA table_info(game_field_state)")}


def _raw_schema(order: str) -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.execute("PRAGMA foreign_keys = ON")
    games = "CREATE TABLE games (id INTEGER PRIMARY KEY, system_id INT, name TEXT);"
    meta = ("CREATE TABLE game_metadata (game_id INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE, "
            "name TEXT, summary TEXT, genres TEXT, release_date TEXT, developer TEXT, publisher TEXT, "
            "rating REAL, age_rating TEXT, max_players_offline INT, cover_url TEXT);")
    state = ("CREATE TABLE game_field_state (game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE, "
             "field TEXT NOT NULL, source TEXT, locked INTEGER NOT NULL DEFAULT 0, updated_at TEXT, tried_at TEXT, "
             "PRIMARY KEY (game_id, field)) WITHOUT ROWID;")
    art = ("CREATE TABLE game_art (id INTEGER PRIMARY KEY, game_id INTEGER NOT NULL REFERENCES games(id) "
           "ON DELETE CASCADE, kind TEXT NOT NULL, source TEXT, local_path TEXT, UNIQUE (game_id, kind));")
    c.executescript(games + meta + (state + art if order == "state_first" else art + state))
    field_state.install_lock_triggers(c)
    return c


@pytest.mark.parametrize("order", ["state_first", "art_first"])
def test_deleting_a_game_with_locked_art_works_in_either_cascade_order(order) -> None:
    c = _raw_schema(order)
    c.execute("INSERT INTO games VALUES (1, 1, 'A')")
    c.execute("INSERT INTO game_art (game_id, kind, source, local_path) VALUES (1, 'boxart', 'user', 'x')")
    c.execute("INSERT INTO game_field_state (game_id, field, locked) VALUES (1, 'art:boxart', 1)")
    c.commit()
    # while the game is there the locked art can't be deleted
    c.execute("DELETE FROM game_art WHERE game_id = 1")
    assert c.execute("SELECT COUNT(*) FROM game_art").fetchone()[0] == 1
    c.execute("DELETE FROM games WHERE system_id = 1")
    c.commit()
    assert c.execute("SELECT COUNT(*) FROM game_art").fetchone()[0] == 0


def test_replacing_a_catalog_while_art_is_locked(library: GamesLibrary) -> None:
    gid = _alpha(library)
    library.db.record_art(gid, "boxart", "gamelist", None, "/art/a.png")
    with library.db.connect() as conn:
        field_state.set_locks(conn, [gid], ["art:boxart", "name"], True)
        conn.commit()
    sid = library.db.system_id_for_code("snes")
    stored, _roms = library.db.replace_system_catalog(sid, [{"name": "Only Game (USA)", "roms": []}])
    assert stored == 1
    with library.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM game_art").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM game_field_state").fetchone()[0] == 0


def test_inserting_into_a_locked_art_kind_is_ignored(library: GamesLibrary) -> None:
    gid = _alpha(library)
    with library.db.connect() as conn:
        field_state.set_locks(conn, [gid], ["art:fanart", "art:boxart"], True)
        conn.commit()
    # an empty locked kind stays empty
    library.db.record_art(gid, "fanart", "screenscraper", "u", "/art/f.png")
    assert library.db.art_for(gid, "fanart") is None
    with library.db.connect() as conn:
        field_state.set_locks(conn, [gid], ["art:boxart"], False)
        conn.commit()
    library.db.record_art(gid, "boxart", "gamelist", None, "/art/mine.png")
    with library.db.connect() as conn:
        field_state.set_locks(conn, [gid], ["art:boxart"], True)
        conn.execute("INSERT OR REPLACE INTO game_art (game_id, kind, source, local_path) "
                     "VALUES (?, 'boxart', 'igdb', '/art/other.png')", (gid,))
        conn.commit()
    assert library.db.art_for(gid, "boxart")["local_path"] == "/art/mine.png"


def test_no_writer_replaces_whole_metadata_rows() -> None:
    """INSERT OR REPLACE deletes and re-inserts a row, which no update
    trigger sees: a lock would not hold against it. every writer upserts"""
    import re

    root = Path(__file__).resolve().parents[2]
    offenders = []
    for path in list((root / "core").rglob("*.py")) + list((root / "api").rglob("*.py")) + [
        root / "database" / "games_database.py"
    ]:
        text = path.read_text(encoding="utf-8", errors="replace")
        if re.search(r"(OR\s+REPLACE|REPLACE)\s+INTO\s+game_metadata", text, re.IGNORECASE):
            offenders.append(str(path))
    assert offenders == []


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


def test_gaps_only_does_not_ask_again_for_what_the_sources_lack(library: GamesLibrary, tmp_path: Path) -> None:
    """the real enricher: IGDB has no publisher, ScreenScraper no title
    screen. the next gaps run asks nobody, the count leaves the game out,
    and a forced retry asks again"""
    gid = _alpha(library)
    with library.db.connect() as conn:
        rom = conn.execute("SELECT id FROM game_roms WHERE game_id = ?", (gid,)).fetchone()[0]
    library.db.record_external_file(rom, str(tmp_path / "a.sfc"), archive_member=None, size=1, sha1="x")
    igdb = StubIGDB({**_IGDB, "publisher": None})
    ss = StubSS({"boxart": "https://ss.example/box.png", "screenshot": "https://ss.example/shot.png"})
    enricher = _enricher(library, tmp_path, igdb, ss)
    library._enrichment = enricher
    enricher.enrich_game(gid, only_missing=True)
    assert (igdb.calls, ss.calls) == (1, 1)
    meta = library.db.get_metadata(gid)
    assert meta["publisher"] is None and meta["developer"] == "Dev"
    assert enricher.gaps(gid) == ([], [])
    assert enricher.enrich_game(gid, only_missing=True)["state"] == "complete"
    assert (igdb.calls, ss.calls) == (1, 1)
    assert count_needing_online(library.db)["needs_online"] == 0
    assert games_needing_online(library.db) == []
    enricher.enrich_game(gid, only_missing=True, retry=True)
    assert (igdb.calls, ss.calls) == (2, 2)
    # a field asked long ago is asked again
    with library.db.connect() as conn:
        conn.execute("UPDATE game_field_state SET tried_at = datetime('now', '-40 days') WHERE game_id = ?", (gid,))
        conn.commit()
    assert enricher.gaps(gid) == (["publisher"], ["title_screen"])
    assert count_needing_online(library.db)["needs_online"] == 1


def test_an_outage_is_not_remembered_as_nothing_found(library: GamesLibrary, tmp_path: Path) -> None:
    from core.games.errors import NetworkError

    gid = _alpha(library)

    class DownIGDB(StubIGDB):
        def match_game(self, title, system=None):
            self.calls += 1
            raise NetworkError("igdb down")

    igdb = DownIGDB()
    enricher = _enricher(library, tmp_path, igdb, StubSS())
    enricher.enrich_game(gid, only_missing=True)
    assert enricher.gaps(gid)[0] == ["summary", "genres", "release_date", "developer", "publisher"]
