"""#2487: a genre source order, so a library keeps one genre vocabulary.

album genres came from whichever provider ran last and had any, so one album
said "Electronic" (iTunes) and the next "Electro" (Deezer). every provider
write records who wrote the genres now; with an order set, a provider only
replaces genres written by one that ranks the same or lower. no order (the
default): the last writer wins, as before."""
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.library2 import genre_source
from core.library2.native_enrich import _apply_descriptive_metadata
from core.library2.provider_writes import write_provider_enrichment
from core.library2.schema import ensure_library_v2_schema
from tests.lib2_seed import RowDb, album


class Cfg(dict):
    def get(self, key, default=None):
        return super().get(key, default)


@pytest.fixture()
def lib(tmp_path, monkeypatch):
    db = RowDb(str(tmp_path / "library.db"))
    with closing(db._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
        album_id = album(conn, "Metal Scar Radio", "Thunder's Legacy")
    cfg = Cfg()
    monkeypatch.setattr(genre_source, "_config", lambda: cfg)
    return db, album_id, cfg


def _write(db, album_id, provider, genres):
    meta = SimpleNamespace(genres=genres, provider=provider)
    with closing(db._get_connection()) as conn, conn:
        _apply_descriptive_metadata(conn, "album", album_id, meta, provider=provider)


def _genres(db, album_id):
    with closing(db._get_connection()) as conn:
        row = conn.execute("SELECT genres, genres_source FROM lib2_albums WHERE id=?", (album_id,)).fetchone()
    return json.loads(row[0] or "[]"), row[1]


def test_without_an_order_the_last_writer_wins_as_before(lib):
    db, album_id, _cfg = lib
    _write(db, album_id, "itunes", ["Electronic"])
    _write(db, album_id, "deezer", ["Electro"])
    assert _genres(db, album_id) == (["Electro"], "deezer")


def test_with_an_order_a_lower_ranked_source_does_not_replace(lib):
    db, album_id, cfg = lib
    cfg[genre_source.ORDER_KEY] = ["itunes", "deezer"]
    _write(db, album_id, "itunes", ["Electronic"])
    _write(db, album_id, "deezer", ["Electro"])
    assert _genres(db, album_id) == (["Electronic"], "itunes")
    # a higher ranked one does
    cfg[genre_source.ORDER_KEY] = ["deezer", "itunes"]
    _write(db, album_id, "deezer", ["Electro"])
    assert _genres(db, album_id) == (["Electro"], "deezer")


def test_genres_from_before_can_be_replaced_once(lib):
    db, album_id, cfg = lib
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET genres=? WHERE id=?", (json.dumps(["Pop"]), album_id))
    cfg[genre_source.ORDER_KEY] = ["itunes"]
    _write(db, album_id, "audiodb", ["Electronica"])
    assert _genres(db, album_id) == (["Electronica"], "audiodb")


def test_the_backfill_records_its_source_and_follows_the_order(lib):
    db, album_id, cfg = lib
    cfg[genre_source.UNIFY_KEY] = True
    with closing(db._get_connection()) as conn, conn:
        write_provider_enrichment(conn, entity_type="album", entity_id=album_id, service="deezer",
                                  backfill={"genres": json.dumps(["Electro", "Films/Games", "Film Scores"])})
    assert _genres(db, album_id) == (["Electronic", "Soundtrack"], "deezer")


def test_the_settings_page_picks_one_source_first(lib):
    """the page stores one preferred source; the rest follow by confidence"""
    db, album_id, cfg = lib
    cfg[genre_source.PREFERRED_KEY] = "itunes"
    assert genre_source.source_order()[:3] == ["itunes", "discogs", "spotify"]
    _write(db, album_id, "itunes", ["Electronic"])
    _write(db, album_id, "deezer", ["Electro"])
    assert _genres(db, album_id) == (["Electronic"], "itunes")


def test_unified_names_are_opt_in():
    assert genre_source.unify(["Electro", "Electronic", "Game Scores", "Film Scores"]) == \
        ["Electronic", "Soundtrack"]
    assert genre_source.rank("deezer", ["itunes"]) > genre_source.rank("itunes", ["itunes"])
    assert genre_source.may_replace(None, "audiodb", ["itunes"])
