"""store_entities_bulk wrote a whole list in one transaction: on a large
cache (14 indexes, each REPLACE touching all of them) that held the write
lock for seconds while every other writer waited. The rows are now prepared
and checked first, and written a short transaction per chunk."""

from __future__ import annotations

from contextlib import closing

import pytest

from core.metadata.cache import MetadataCache


@pytest.fixture
def cache_and_db(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'cache.db'))
    from core.metadata import cache as cache_module
    from database.music_database import MusicDatabase
    monkeypatch.setattr(cache_module, '_cache_instance', None, raising=False)
    db = MusicDatabase(str(tmp_path / 'cache.db'))
    result = MetadataCache()
    monkeypatch.setattr(result, '_get_db', lambda: db)
    return result, db


def _artist(i):
    return (f'a{i}', {'id': f'a{i}', 'name': f'Artist {i}', 'genres': [], 'popularity': 10})


def _traced(db, statements):
    real = db._get_connection

    def traced():
        conn = real()
        conn.set_trace_callback(statements.append)
        return conn
    return traced


def test_a_long_list_is_written_a_chunk_per_transaction(cache_and_db, monkeypatch):
    import core.metadata.cache as cache_module
    cache, db = cache_and_db
    monkeypatch.setattr(cache_module, 'BULK_STORE_CHUNK', 10)
    statements = []
    monkeypatch.setattr(db, '_get_connection', _traced(db, statements))
    cache.store_entities_bulk('spotify', 'artist', [_artist(i) for i in range(35)])
    with closing(db._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM metadata_cache_entities "
                            "WHERE source='spotify' AND entity_type='artist'").fetchone()[0] == 35
    assert sum(1 for s in statements if s == 'COMMIT') >= 4


def test_skip_if_exists_reads_before_any_write_and_skips_repeats(cache_and_db, monkeypatch):
    cache, db = cache_and_db
    cache.store_entities_bulk('spotify', 'artist', [_artist(1)])
    statements = []
    monkeypatch.setattr(db, '_get_connection', _traced(db, statements))
    items = [_artist(1), _artist(2), ('a2', {'id': 'a2', 'name': 'Other name'}), _artist(3)]
    cache.store_entities_bulk('spotify', 'artist', items, skip_if_exists=True)
    first_write = next(i for i, s in enumerate(statements) if s.lstrip().upper().startswith(('INSERT', 'BEGIN')))
    assert not [s for s in statements[first_write:] if s.lstrip().upper().startswith('SELECT 1 FROM METADATA_CACHE')]
    with closing(db._get_connection()) as conn:
        names = dict(conn.execute("SELECT entity_id, name FROM metadata_cache_entities "
                                  "WHERE source='spotify' AND entity_type='artist'").fetchall())
    assert names == {'a1': 'Artist 1', 'a2': 'Artist 2', 'a3': 'Artist 3'}
