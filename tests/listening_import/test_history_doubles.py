"""plays that were told twice, folded back into one.

until october 2026 soulsync passed imported plays on to listenbrainz and
last.fm with their utc time read as local time. for a pacific server they came
back 7 or 8 hours later as plays of their own, and some went around again.
boulder's pile held 153,703 plays, 67,010 of them real.
"""

from __future__ import annotations

import os

import pytest

from core.listening_import.dedup import ensure_import_events_table, insert_import_events
from core.listening_import.history_repair import ONE_PLAY_KEY, one_play_once
from core.listening_scope import SHARED_OWNER
from database.music_database import MusicDatabase


@pytest.fixture()
def db(tmp_path, server_tz):
    server_tz('America/Los_Angeles')
    return MusicDatabase(str(tmp_path / 'music.db'))


def _sql(db, query, *args):
    conn = db._get_connection()
    try:
        rows = conn.execute(query, args).fetchall()
        conn.commit()
        return [tuple(r) for r in rows]
    finally:
        conn.close()


def _play(db, played_at, source='lastfm', title='Roar', artist='Katy Perry', owner=SHARED_OWNER, linked=True, **more):
    """a stored play, with the link its own service has to it"""
    cols = {'track_id': f'{source}-{played_at}', 'title': title, 'artist': artist, 'album': 'Prism',
            'played_at': played_at, 'server_source': source, 'profile_id': owner, **more}
    _sql(db, f"INSERT INTO listening_history ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", *cols.values())
    row = _sql(db, 'SELECT MAX(id) FROM listening_history')[0][0]
    if linked:
        conn = db._get_connection()
        ensure_import_events_table(conn)
        conn.execute("INSERT INTO listening_import_events (source, title, artist, listened_at, history_id, profile_id) "
                     "VALUES (?, ?, ?, CAST(strftime('%s', ?) AS INTEGER), ?, ?)",
                     (source, title.casefold(), artist.casefold(), played_at, row, owner))
        conn.commit()
        conn.close()
    return row


def _left(db):
    return [r[0] for r in _sql(db, 'SELECT id FROM listening_history ORDER BY id')]


def _links(db, play):
    return _sql(db, 'SELECT source, listened_at FROM listening_import_events WHERE history_id = ? '
                    'ORDER BY listened_at', play)


@pytest.mark.parametrize('played, back', [
    ('2026-06-10 04:00:00', '2026-06-10 11:00:00'),   # summer, 7 hours
    ('2025-12-10 04:00:00', '2025-12-10 12:00:01'),   # winter, 8
])
@pytest.mark.parametrize('source', ['lastfm', 'plex', 'soulsync_web'])
def test_a_play_that_came_back_with_the_wrong_clock_goes_into_its_play(db, source, played, back):
    play = _play(db, played, source)
    _play(db, back, 'listenbrainz')
    assert one_play_once(db) == {'doubles': 1}
    assert _left(db) == [play]
    assert [s for s, _ in _links(db, play)] == [source, 'listenbrainz']


def test_one_that_went_around_a_few_times(db):
    play = _play(db, '2026-08-10 04:00:00')
    _play(db, '2026-08-10 11:00:00')
    _play(db, '2026-08-10 18:00:00', 'listenbrainz')
    _play(db, '2026-08-11 01:00:01')
    one_play_once(db)
    assert _left(db) == [play]
    assert len(_links(db, play)) == 4


@pytest.mark.parametrize('linked', [True, False])
def test_the_next_import_does_not_bring_the_copy_back(db, linked):
    """listenbrainz still holds it. it also counts what we took in against
    what it has, so no link may get lost"""
    play = _play(db, '2026-06-10 04:00:00')
    _play(db, '2026-06-10 04:00:01', 'listenbrainz')
    _play(db, '2026-06-10 11:00:00', 'listenbrainz', linked=linked)
    one_play_once(db)
    assert insert_import_events(db, [{'title': 'Roar', 'artist': 'Katy Perry', 'album': 'Prism', 'played_at': at}
                                     for at in ('2026-06-10 04:00:01', '2026-06-10 11:00:00')],
                                'listenbrainz') == 0
    assert _left(db) == [play]
    assert [s for s, _ in _links(db, play)] == ['lastfm', 'listenbrainz', 'listenbrainz']


def test_a_server_on_utc_never_had_the_wrong_clock(tmp_path, server_tz):
    server_tz('UTC')
    db = MusicDatabase(str(tmp_path / 'music.db'))
    rows = [_play(db, '2026-06-10 04:00:00'), _play(db, '2026-06-10 11:00:00', 'listenbrainz')]
    one_play_once(db)
    assert _left(db) == rows


def test_a_song_on_repeat_all_night_stays(db):
    """every five minutes for eight hours: some land on the seven hours too"""
    rows = [_play(db, f'2026-06-10 {4 + m // 60:02d}:{m % 60:02d}:00') for m in range(0, 480, 5)]
    one_play_once(db)
    assert _left(db) == rows


def test_told_twice_within_seconds_the_server_stays(db):
    copy = _play(db, '2026-06-10 04:00:00', artist='Katy Perry, Juicy J', lib2_track_id=7, scrobbled_listenbrainz=1)
    play = _play(db, '2026-06-10 04:00:02', 'plex')
    _play(db, '2026-06-10 04:00:03', 'lastfm')
    one_play_once(db)
    assert _left(db) == [play] and copy != play
    # what a copy knew moves along
    assert _sql(db, 'SELECT artist, lib2_track_id, scrobbled_lastfm, scrobbled_listenbrainz '
                    'FROM listening_history') == [('Katy Perry', 7, 1, 1)]


def test_what_is_not_a_double_stays(db):
    rows = [
        _play(db, '2026-06-10 04:00:00', 'plex', server_account_id='1'),
        _play(db, '2026-06-10 04:00:05', 'plex', server_account_id='1'),      # the server says two
        _play(db, '2026-06-10 04:00:07', 'jellyfin', server_account_id='2'),  # somebody else
        _play(db, '2026-06-10 04:00:20'),                                     # too late to be the same
        _play(db, '2026-06-10 11:00:00', title='Firework'),
        _play(db, '2026-06-10 11:00:00', artist='Someone Else', source='listenbrainz'),
        _play(db, '2026-06-10 11:00:00', 'plex'),                             # a server's own clock was never wrong
        _play(db, '2026-06-10 11:30:00'),
        _play(db, '2026-06-10 11:00:00', 'listenbrainz', owner=3),            # another pile
        _play(db, '2026-06-11 04:00:00', artist=''),
        _play(db, '2026-06-11 04:00:01', 'listenbrainz', artist=''),
    ]
    one_play_once(db)
    assert _left(db) == rows


def test_it_runs_once_and_keeps_a_backup(db, tmp_path):
    _play(db, '2026-06-10 04:00:00')
    _play(db, '2026-06-10 11:00:00', 'listenbrainz')
    assert one_play_once(db) == {'doubles': 1}
    assert db.get_metadata(ONE_PLAY_KEY) == '1'
    assert one_play_once(db) is None
    assert len([f for f in os.listdir(tmp_path) if f.startswith('listening_backup_')]) == 1


def test_links_made_when_a_play_could_hold_one_per_service_move_over(db):
    play = _play(db, '2026-06-10 04:00:00', linked=False)
    _sql(db, 'DROP TABLE IF EXISTS listening_import_events')
    _sql(db, """CREATE TABLE listening_import_events (
        source TEXT NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL, listened_at INTEGER NOT NULL,
        history_id INTEGER NOT NULL, profile_id INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY (profile_id, source, title, artist, listened_at), UNIQUE (history_id, source))""")
    _sql(db, "INSERT INTO listening_import_events VALUES ('lastfm', 'roar', 'katy perry', 5, ?, 3)", play)
    conn = db._get_connection()
    ensure_import_events_table(conn)
    conn.execute("INSERT INTO listening_import_events VALUES ('lastfm', 'roar', 'katy perry', 6, ?, 3)", (play,))
    conn.commit()
    conn.close()
    assert _sql(db, 'SELECT listened_at, profile_id FROM listening_import_events ORDER BY 1') == [(5, 3), (6, 3)]
