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


@pytest.mark.parametrize("preferred, has, worker, ends", [
    # the preferred source's worker replaces what another left there
    ("itunes", "deezer", "itunes", (["Electronic"], "itunes")),
    # the rest follow by confidence: discogs before deezer, whoever is preferred
    ("itunes", "deezer", "discogs", (["Electronic"], "discogs")),
    ("itunes", "deezer", "audiodb", (["Electro"], "deezer")),
    ("deezer", "deezer", "itunes", (["Electro"], "deezer")),
    # its own stay, a worker only fills
    ("deezer", "deezer", "deezer", (["Electro"], "deezer")),
    # a media server's rank after every source
    ("itunes", "jellyfin", "audiodb", (["Electronic"], "audiodb")),
    # nobody knows who wrote these: a file's tags, or a person
    ("itunes", None, "itunes", (["Electro"], None)),
    # no order: fill only, as ever
    ("", "deezer", "itunes", (["Electro"], "deezer")),
    ("", "itunes", "deezer", (["Electro"], "itunes")),
])
def test_a_worker_follows_the_order_too(lib, preferred, has, worker, ends):
    """#3211: a worker's genres only ever filled an empty field, so the first one there stayed"""
    db, album_id, cfg = lib
    cfg[genre_source.PREFERRED_KEY] = preferred
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET genres=?, genres_source=? WHERE id=?", ('["Electro"]', has, album_id))
        write_provider_enrichment(conn, entity_type="album", entity_id=album_id, service=worker,
                                  backfill={"genres": json.dumps(["Electronic"])})
    assert _genres(db, album_id) == ends


@pytest.mark.parametrize("says", [None, ""])
def test_a_worker_without_genres_or_a_locked_album_changes_nothing(lib, says):
    db, album_id, cfg = lib
    cfg[genre_source.PREFERRED_KEY] = "itunes"
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET genres='[\"Electro\"]', genres_source='deezer' WHERE id=?", (album_id,))
        write_provider_enrichment(conn, entity_type="album", entity_id=album_id, service="itunes",
                                  backfill={"genres": says})
        conn.execute("UPDATE lib2_albums SET genres_locked=1 WHERE id=?", (album_id,))
        write_provider_enrichment(conn, entity_type="album", entity_id=album_id, service="itunes",
                                  backfill={"genres": '["Electronic"]'})
    assert _genres(db, album_id) == (["Electro"], "deezer")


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


@pytest.mark.parametrize("fetch_order", [("deezer", "itunes"), ("itunes", "deezer")])
def test_a_refresh_keeps_the_preferred_sources_genres(lib, monkeypatch, fetch_order):
    """a refresh asks every source the album is matched on; with deezer
    preferred its genres stay, whichever answers last"""
    from core.library2 import native_enrich, provider_adapters
    from core.library2.provider_adapters import DescriptiveMetadataProviderResult as R

    db, album_id, cfg = lib
    cfg[genre_source.PREFERRED_KEY] = "deezer"
    answers = {"deezer": ("Electro",), "itunes": ("Electronic",)}
    monkeypatch.setattr(provider_adapters, "fetch_descriptive_metadata",
                        lambda kind, ids, source_order=None: R(
                            provider=next(iter(ids)), provider_entity_id=next(iter(ids.values())),
                            genres=answers[next(iter(ids))]))
    for source in fetch_order:
        with closing(db._get_connection()) as conn, conn:
            native_enrich.refresh_native_entity_metadata(conn, "album", album_id, {source: "1"})
    assert _genres(db, album_id) == (["Electro"], "deezer")


def test_a_media_server_sync_records_its_genres_and_follows_the_order(lib):
    from core.library2.media_server_sync import upsert_album

    db, album_id, cfg = lib
    with closing(db._get_connection()) as conn, conn:
        artist_id = conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?",
                                 (album_id,)).fetchone()[0]

    def sync(genres):
        with closing(db._get_connection()) as conn, conn:
            return upsert_album(conn.cursor(), server_source="plex", server_id="p1",
                                artist_id=artist_id, title="Thunder's Legacy",
                                genres_json=json.dumps(genres), allow_create=True)

    synced = sync(["Rock"])
    assert _genres(db, synced) == (["Rock"], "plex")
    cfg[genre_source.PREFERRED_KEY] = "deezer"
    _write(db, synced, "deezer", ["Electro"])
    assert sync(["Rock"]) == synced                     # the server ranks last
    assert _genres(db, synced) == (["Electro"], "deezer")
    cfg[genre_source.PREFERRED_KEY] = ""                # no order: the server's, as before
    sync(["Rock"])
    assert _genres(db, synced) == (["Rock"], "plex")


def test_an_import_is_not_recorded_as_a_media_server(lib):
    """imports reach upsert_album as "soulsync", but their genres are a
    provider's: they stay unowned (as before the order), never "soulsync",
    and a ranked provider's genres aren't blocked or replaced by the label"""
    from core.library2.media_server_sync import upsert_album

    db, album_id, cfg = lib
    with closing(db._get_connection()) as conn, conn:
        artist_id = conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?",
                                 (album_id,)).fetchone()[0]
        new_id = upsert_album(conn.cursor(), server_source="soulsync", server_id="s1",
                              artist_id=artist_id, title="Another One",
                              genres_json=json.dumps(["Rock"]), allow_create=True)
    assert _genres(db, new_id) == (["Rock"], None)
    cfg[genre_source.PREFERRED_KEY] = "deezer"
    _write(db, new_id, "itunes", ["Electronic"])          # unowned genres can be replaced
    assert _genres(db, new_id) == (["Electronic"], "itunes")
