"""Listening history, play counts and the media-server link.

A play count arrives keyed by the media server's own id, and a history row has
only a title and an artist name. Both have to land on a catalogue row, so v2
carries the server's id (`server_source` + `server_id`) and `listening_history`
carries the catalogue id next to the server one (§50.4.4.25).
"""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from core.library2.importer import normalize_name
from core.listening_stats_worker import ListeningStatsWorker
from database.music_database import MusicDatabase


@pytest.fixture()
def db(tmp_path) -> MusicDatabase:
    return MusicDatabase(database_path=str(tmp_path / "listening.db"))


def _track(db, *, title='Uprising', artist='Muse', server_source=None,
           server_id=None, genres=None, legacy_track_id=None) -> int:
    with closing(db._get_connection()) as conn:
        artist_id = conn.execute(
            "INSERT INTO lib2_artists(name, name_key, genres) VALUES(?,?,?)",
            (artist, normalize_name(artist), json.dumps(genres or []))).lastrowid
        album_id = conn.execute(
            "INSERT INTO lib2_albums(primary_artist_id, title, origin) "
            "VALUES(?,'The Resistance','library')", (artist_id,)).lastrowid
        track_id = conn.execute(
            "INSERT INTO lib2_tracks(album_id, title, server_source, server_id,"
            "                        legacy_track_id) VALUES(?,?,?,?,?)",
            (album_id, title, server_source, server_id, legacy_track_id)).lastrowid
        conn.commit()
        return int(track_id)


def _worker(db) -> ListeningStatsWorker:
    worker = ListeningStatsWorker.__new__(ListeningStatsWorker)
    worker.db = db
    return worker


# ── play counts ────────────────────────────────────────────────────────────

def test_play_counts_reach_the_catalogue_through_the_server_id(db):
    track_id = _track(db, server_source='plex', server_id='rk-42')

    updates = _worker(db)._map_play_counts_to_db({'rk-42': 7}, 'plex')

    assert updates == [{'db_track_id': 'rk-42', 'lib2_track_id': track_id,
                        'play_count': 7, 'last_played': None}]


def test_a_server_id_only_counts_for_its_own_server(db):
    """Rating keys are small integers — two servers hand out the same ones."""
    _track(db, server_source='plex', server_id='7')

    assert _worker(db)._map_play_counts_to_db({'7': 3}, 'jellyfin') == []


def test_play_counts_use_requested_mapping_when_another_server_was_seen_last(db):
    track_id = _track(db, server_source='jellyfin', server_id='j-track')
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO lib2_media_server_mappings "
            "(entity_type,entity_id,server_source,server_id) "
            "VALUES('track',?,'plex','p-track')", (track_id,),
        )

    updates = _worker(db)._map_play_counts_to_db({'p-track': 4}, 'plex')

    assert updates[0]['lib2_track_id'] == track_id


def test_a_track_the_catalogue_never_saw_is_skipped(db):
    _track(db, server_source='plex', server_id='rk-1')

    assert _worker(db)._map_play_counts_to_db({'unknown': 5}, 'plex') == []


def test_update_track_play_counts_writes_the_catalogue_row(db):
    track_id = _track(db, server_source='plex', server_id='rk-42')

    db.update_track_play_counts([
        {'db_track_id': 'rk-42', 'lib2_track_id': track_id,
         'play_count': 9, 'last_played': '2026-08-12T10:00:00'}])

    with closing(db._get_connection()) as conn:
        row = conn.execute(
            "SELECT play_count, last_played FROM lib2_tracks WHERE id=?",
            (track_id,)).fetchone()
    assert (row[0], row[1]) == (9, '2026-08-12T10:00:00')


def _counts(db, ids):
    with closing(db._get_connection()) as conn:
        return {r[0]: (r[1], r[2]) for r in conn.execute(
            f"SELECT id, play_count, last_played FROM lib2_tracks "
            f"WHERE id IN ({','.join('?' for _ in ids)})", ids)}


def _traced(db, monkeypatch):
    """every statement the database's connections run from here on"""
    seen = []
    real = db._get_connection

    def traced():
        conn = real()
        conn.set_trace_callback(seen.append)
        return conn
    monkeypatch.setattr(db, "_get_connection", traced)
    return seen


def test_unchanged_play_counts_take_no_write_lock(db, monkeypatch):
    """every poll sends the server's whole count list (7,768 rows live) and
    every row was rewritten in one transaction, ~10 s of write lock every 30
    minutes. a count that didn't move is not written at all."""
    ids = [_track(db, title=f"t{i}", server_source='plex', server_id=f"rk-{i}") for i in range(3)]
    counts = [{'lib2_track_id': t, 'play_count': 4, 'last_played': None} for t in ids]
    db.update_track_play_counts(counts)

    seen = _traced(db, monkeypatch)
    db.update_track_play_counts(counts)
    assert not [s for s in seen if s.lstrip().upper().startswith(("UPDATE", "BEGIN"))], seen


def test_play_counts_are_written_in_short_transactions(db, monkeypatch):
    import database.music_database as mdb
    from tests.write_lock_guard import LockProbe, transactions

    monkeypatch.setattr(mdb, "_PLAY_COUNT_WRITE_BATCH", 4)
    ids = [_track(db, title=f"t{i}", server_source='plex', server_id=f"rk-{i}") for i in range(10)]
    probe = LockProbe(str(db.database_path))
    monkeypatch.setattr(mdb, "_yield_to_writers", probe)
    seen = _traced(db, monkeypatch)

    db.update_track_play_counts(
        [{'lib2_track_id': t, 'play_count': n + 1, 'last_played': f"2026-12-0{n % 9 + 1}"}
         for n, t in enumerate(ids)])

    # 10 rows, 4 a transaction, and nobody locked out between them
    assert [len(tx) for tx in transactions(seen)] == [4, 4, 2]
    assert probe.held == [False, False]
    # every row landed
    assert _counts(db, ids) == {t: (n + 1, f"2026-12-0{n % 9 + 1}") for n, t in enumerate(ids)}


def test_play_counts_keep_the_last_entry_and_skip_unknown_rows(db, monkeypatch):
    a = _track(db, title="a", server_source='plex', server_id="rk-a")
    b = _track(db, title="b", server_source='plex', server_id="rk-b")
    db.update_track_play_counts([{'lib2_track_id': a, 'play_count': 1, 'last_played': None},
                                 {'lib2_track_id': b, 'play_count': 2, 'last_played': None}])
    seen = _traced(db, monkeypatch)
    db.update_track_play_counts([
        {'lib2_track_id': a, 'play_count': 5, 'last_played': None},
        {'lib2_track_id': a, 'play_count': 6, 'last_played': 'x'},   # later entry wins
        {'lib2_track_id': str(b), 'play_count': 3, 'last_played': None},  # an id as text
        {'lib2_track_id': 999999, 'play_count': 9, 'last_played': None},  # no such row
    ])
    assert _counts(db, [a, b]) == {a: (6, 'x'), b: (3, None)}
    updates = [s for s in seen if s.lstrip().upper().startswith("UPDATE")]
    assert len(updates) == 2 and not any("999999" in s for s in updates)


# ── history rows ───────────────────────────────────────────────────────────

def test_a_history_event_stores_the_catalogue_id(db):
    track_id = _track(db)

    db.insert_listening_events([{
        'track_id': 'rk-42', 'title': 'Uprising', 'artist': 'Muse',
        'album': 'The Resistance', 'played_at': '2026-08-12T10:00:00',
        'server_source': 'plex', 'lib2_track_id': track_id,
    }])

    with closing(db._get_connection()) as conn:
        assert conn.execute(
            "SELECT lib2_track_id FROM listening_history").fetchone()[0] == track_id


def test_the_history_resolver_matches_across_accents(db):
    """A server reports whatever its tags say; the catalogue's fold is the one
    that has to be forgiving (iss29-D13)."""
    track_id = _track(db, title='Hyperballad', artist='Björk')

    resolved = _worker(db)._resolve_db_track_ids_batch(
        [{'title': 'hyperballad', 'artist': 'BJÖRK'}])

    assert resolved == {('hyperballad', 'björk'): track_id}


def test_genre_breakdown_reads_the_catalogue(db):
    track_id = _track(db, genres=['Rock', 'Alternative'])
    db.insert_listening_events([{
        'track_id': 'rk-42', 'title': 'Uprising', 'artist': 'Muse',
        'played_at': '2026-08-12T10:00:00', 'server_source': 'plex',
        'lib2_track_id': track_id,
    }])

    genres = {g['genre'] for g in db.get_genre_breakdown('all')}

    assert genres == {'Rock', 'Alternative'}


def test_old_history_rows_find_their_catalogue_row(db):
    """Rows written before the catalogue link existed carry the LEGACY track id.
    lib2's own back-reference maps them over — no legacy table is read for it,
    and running the migration twice changes nothing."""
    track_id = _track(db, legacy_track_id=555)
    with closing(db._get_connection()) as conn:
        conn.execute(
            "INSERT INTO listening_history(track_id, title, artist, played_at,"
            "                              server_source, db_track_id)"
            " VALUES('rk-9','Uprising','Muse','2026-08-01T10:00:00','plex',555)")
        conn.commit()

    db._initialize_database()  # idempotent; carries the backfill

    with closing(db._get_connection()) as conn:
        assert conn.execute(
            "SELECT lib2_track_id FROM listening_history").fetchone()[0] == track_id


def test_the_history_resolver_matches_a_non_ascii_capital_title(db):
    """review 5 R5-A-1: the key was python lower(), the catalogue side
    sqlite's ascii-only LOWER(), so 98 live plex plays of titles like
    'LO QUE LE PASÓ A HAWAii' never linked"""
    track_id = _track(db, title='LO QUE LE PASÓ A HAWAii', artist='Bad Bunny')

    resolved = _worker(db)._resolve_db_track_ids_batch(
        [{'title': 'LO QUE LE PASÓ A HAWAii', 'artist': 'Bad Bunny'},
         {'title': 'Éblouie par la nuit', 'artist': 'Bad Bunny'}])

    assert resolved == {('lo que le pasó a hawaii', 'bad bunny'): track_id}
