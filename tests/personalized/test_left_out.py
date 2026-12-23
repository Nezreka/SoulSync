"""keeping a song, an artist, a playlist or a mix out of your taste, while its
plays go on counting (dec 22 2026). on a real MusicDatabase."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from core.personalized import left_out as L
from core.playback.record_play import record_play
from database.music_database import MusicDatabase

NOW = datetime(2026, 12, 22, 12, 0)


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / 'm.db'))


def play(db, artist, title, *, days=1, profile=1, context=None, lib2=None, n=0):
    at = (NOW - timedelta(days=days, minutes=n)).strftime('%Y-%m-%d %H:%M:%S')
    track = {'id': f'{artist}-{title}-{n}', 'title': title, 'artist': artist, 'lib2_track_id': lib2}
    out = record_play(db, profile, track, played_at=at, context=context)
    assert out['private'] is False
    return out['play_id']


def taste(db, profile=1):
    return {a['name']: a['play_count'] for a in db.get_top_artists('all', 50, profile_id=profile, taste=True)}


def stats(db, profile=1):
    return {a['name']: a['play_count'] for a in db.get_top_artists('all', 50, profile_id=profile)}


def own_pile(db, name='Sam'):
    with db._get_connection() as conn:
        pid = conn.execute("INSERT INTO profiles (name, lastfm_username) VALUES (?, ?)", (name, name)).lastrowid
        conn.commit()
    return pid


def test_an_artist_left_out_still_counts_but_not_for_taste(db):
    for n in range(3):
        play(db, 'Sleepy Sounds', f'Rain {n}')
    play(db, 'Low', 'Sunflower')
    made = L.leave_out(db, 1, 'artist', 'Sleepy Sounds')
    assert made['plays'] == 3
    assert taste(db) == {'Low': 1}
    assert stats(db) == {'Sleepy Sounds': 3, 'Low': 1}
    # and what is played from now on
    play(db, 'sleepy sounds', 'Rain 9')
    play(db, 'Low', 'Lullaby')
    assert taste(db) == {'Low': 2}
    assert L.put_back(db, 1, made['id']) is True
    assert taste(db) == {'Sleepy Sounds': 4, 'Low': 2}


def test_a_name_in_a_credit(db):
    play(db, 'Earth feat. Someone', 'Drone')
    play(db, 'Earth, Wind & Fire', 'September')
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (name, name_key) VALUES ('Earth, Wind & Fire', 'earth, wind & fire')")
        conn.commit()
    L.leave_out(db, 1, 'artist', 'Earth')
    assert taste(db) == {'Earth, Wind & Fire': 1}


def test_a_song_whichever_version(db):
    play(db, 'Low', 'Lullaby')
    play(db, 'Low', 'Lullaby (Live)', n=1)
    play(db, 'Low', 'Sunflower')
    play(db, 'Other', 'Lullaby')
    assert L.leave_out(db, 1, 'track', 'Lullaby', artist='Low')['plays'] == 2
    assert taste(db) == {'Low': 1, 'Other': 1}


def test_a_song_by_more_than_one_artist(db):
    play(db, 'Low, Dirty Three', 'Down by the River')
    play(db, 'Dirty Three, Low', 'Down by the River')
    L.leave_out(db, 1, 'track', 'Down by the River', artist='Low')
    assert taste(db) == {'Dirty Three, Low': 1}, 'the one it is counted for is the first'


def test_a_mix_is_the_same_mix_however_its_name_is_written(db):
    """discover says on_repeat, the player on-repeat"""
    play(db, 'Low', 'a', context={'type': 'mix', 'id': 'on_repeat'})
    play(db, 'Low', 'b', context={'type': 'mix', 'id': 'on-repeat'})
    play(db, 'Low', 'c', context={'type': 'mix', 'id': 'flow'})
    assert L.leave_out(db, 1, 'mix', 'On Repeat', key='on_repeat')['plays'] == 2
    assert taste(db) == {'Low': 1}


def test_two_people_with_their_own_plays(db):
    sam, kim = own_pile(db, 'Sam'), own_pile(db, 'Kim')
    for pid in (sam, kim):
        play(db, 'Low', 'Lullaby', profile=pid)
    L.leave_out(db, sam, 'artist', 'Low')
    play(db, 'Low', 'Sunflower', profile=kim)
    assert (taste(db, sam), taste(db, kim)) == ({}, {'Low': 2})


def test_your_artists_keeps_the_ones_you_follow(db):
    """a name there for its plays goes, one you follow on spotify stays"""
    for name, sources in (('Sleepy Sounds', ['lastfm']), ('Low', ['lastfm', 'spotify']), ('Burial', ['listenbrainz'])):
        for source in sources:
            db.upsert_liked_artist(artist_name=name, source_service=source, profile_id=1)

    def yours():
        got = db.get_liked_artists(1, matched_only=False)
        assert got['total'] == len(got['artists'])
        return {a['artist_name'] for a in got['artists']}
    assert yours() == {'Sleepy Sounds', 'Low', 'Burial'}
    L.leave_out(db, 1, 'artist', 'sleepy sounds')
    L.leave_out(db, 1, 'artist', 'Low')
    assert yours() == {'Low', 'Burial'}


def test_what_was_started_from_a_playlist_or_a_mix(db):
    sleep, mix = {'type': 'playlist', 'id': 7}, {'type': 'mix', 'id': 'mood_sleep'}
    play(db, 'Low', 'A', context=sleep)
    play(db, 'Low', 'A', n=1)
    play(db, 'Low', 'B', context=mix)
    play(db, 'Low', 'C', context={'type': 'playlist', 'id': 8})
    assert L.leave_out(db, 1, 'playlist', 'Sleep', key=7)['plays'] == 1
    assert L.leave_out(db, 1, 'mix', 'Sleep mix', key='mood_sleep')['plays'] == 1
    assert taste(db) == {'Low': 2}
    play(db, 'Low', 'D', context=sleep)
    assert taste(db) == {'Low': 2} and stats(db) == {'Low': 5}


def test_each_reason_stands_on_its_own(db):
    play(db, 'Low', 'A', context={'type': 'playlist', 'id': 7})
    artist = L.leave_out(db, 1, 'artist', 'Low')
    playlist = L.leave_out(db, 1, 'playlist', 'Sleep', key=7)
    L.put_back(db, 1, artist['id'])
    assert taste(db) == {}
    L.put_back(db, 1, playlist['id'])
    assert taste(db) == {'Low': 1}


def test_somebody_elses_taste_is_theirs(db):
    sam = own_pile(db)
    play(db, 'Low', 'A')
    play(db, 'Low', 'A', profile=sam)
    made = L.leave_out(db, sam, 'artist', 'Low')
    assert taste(db) == {'Low': 1} and taste(db, sam) == {}
    # not theirs to undo, and not on their list
    assert L.put_back(db, 1, made['id']) is False
    assert L.items(db, 1) == [] and [i['name'] for i in L.items(db, sam)] == ['Low']
    assert L.artists(db, sam) == {'low'} and L.artists(db, 1) == set()
    assert L.fingerprint(db, 1) == '' and L.fingerprint(db, sam) == '[["artist", "low"]]'


def test_people_on_one_pile_share_a_taste(db):
    with db._get_connection() as conn:
        kid = conn.execute("INSERT INTO profiles (name) VALUES ('Kid')").lastrowid
        conn.commit()
    play(db, 'Low', 'A')
    L.leave_out(db, kid, 'artist', 'Low')
    assert taste(db) == {} and L.artists(db, 1) == {'low'}
    play(db, 'Low', 'B')
    assert taste(db) == {}


def test_plays_that_move_to_another_pile(db):
    """a profile links its media server account: its plays become its own"""
    from core.listening_scope import reattribute_media_plays
    sam = own_pile(db)
    db.insert_listening_events([{'track_id': '1', 'title': 'A', 'artist': 'Low', 'server_source': 'plex',
                                 'played_at': '2026-12-20 10:00:00', 'server_account_id': '55', 'profile_id': 1}])
    L.leave_out(db, sam, 'artist', 'Low')
    assert taste(db) == {'Low': 1}
    with db._get_connection() as conn:
        conn.execute("UPDATE profiles SET plex_account_id = '55' WHERE id = ?", (sam,))
        conn.commit()
    assert reattribute_media_plays(db) == 1
    assert taste(db, sam) == {} and stats(db, sam) == {'Low': 1}


def test_an_imported_play_too(db):
    L.leave_out(db, 1, 'artist', 'Low')
    db.insert_listening_events([{'track_id': '1', 'title': 'A', 'artist': 'Low', 'server_source': 'lastfm',
                                 'played_at': '2026-12-20 10:00:00', 'profile_id': 1}])
    assert taste(db) == {} and stats(db) == {'Low': 1}


@pytest.mark.parametrize('kind, name, more', [
    ('artist', '', {}), ('track', 'A', {}), ('playlist', 'Sleep', {}), ('playlist', 'Sleep', {'key': 'x'}),
    ('mix', 'Mix', {'key': ' '}), ('album', 'LP', {'artist': 'Low'}),
])
def test_what_says_nothing_is_refused(db, kind, name, more):
    assert L.leave_out(db, 1, kind, name, **more) is None
    assert L.items(db, 1) == []


def test_twice_is_once(db):
    first = L.leave_out(db, 1, 'artist', 'low')
    again = L.leave_out(db, 1, 'artist', 'Low')
    assert first['id'] == again['id'] and [i['name'] for i in L.items(db, 1)] == ['Low']


def test_with_nothing_left_out_history_is_read_as_it_was(db):
    play(db, 'Low', 'A')
    with db._get_connection() as conn:
        assert L.plays_from(conn) == 'listening_history'
        L.leave_out(db, 1, 'artist', 'Low')
        assert L.plays_from(conn) == 'taste_plays'
        # the index alone still answers it
        plan = ' '.join(r[3] for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT lib2_track_id, COUNT(*) FROM taste_plays "
            "WHERE profile_id = 1 AND played_at >= '2026-01-01' GROUP BY lib2_track_id"))
    assert 'USING COVERING INDEX idx_listening_profile_played_track' in plan


def test_a_change_makes_the_mixes_again(db):
    from core.discovery.feedback import Taste
    before = Taste.load(db, 1).fingerprint()
    made = L.leave_out(db, 1, 'artist', 'Low')
    assert Taste.load(db, 1).fingerprint() != before
    L.put_back(db, 1, made['id'])
    assert Taste.load(db, 1).fingerprint() == before


# ── who reads it ────────────────────────────────────────────────────────────

def library(db, artist, songs, genres='["jazz"]'):
    with db._get_connection() as conn:
        a = conn.execute("INSERT INTO lib2_artists (name, name_key, genres) VALUES (?, ?, ?)",
                         (artist, artist.lower(), genres)).lastrowid
        out = []
        for n in range(songs):
            al = conn.execute("INSERT INTO lib2_albums (primary_artist_id, title, year, album_type, origin) "
                              "VALUES (?, ?, 2015, 'album', 'library')", (a, f'LP {n}')).lastrowid
            t = conn.execute("INSERT INTO lib2_tracks (album_id, title, duration) VALUES (?, ?, 200000)",
                             (al, f'{artist} song {n}')).lastrowid
            conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?, ?, 1)",
                         (t, f'/m/{t}.flac'))
            out.append(t)
        conn.commit()
    return out


def test_every_reader_of_taste(db):
    """one artist played a lot and left out: nobody who learns from history
    sees the plays, and radio still knows they were heard"""
    from core.personalized import for_you as F
    from core.personalized.daily_mixes import _owned_tracks_for, _session_plays
    from core.personalized.moments import Shelf
    from core.personalized.recipe_library import Library
    from core.personalized.sound_mixes import _artist_plays
    from core.radio.smart import listening, listening_factor
    low, sleepy = library(db, 'Low', 2), library(db, 'Sleepy', 2, '["ambient"]')
    for n in range(4):
        play(db, 'Low', 'Low song 0', lib2=low[0], days=0.2, n=n)
        play(db, 'Sleepy', 'Sleepy song 0', lib2=sleepy[0], days=0.2, n=n)
    L.leave_out(db, 1, 'artist', 'Sleepy')
    since = '2026-01-01 00:00:00'
    with db._get_connection() as conn:
        assert F._plays(conn, 1, since) == {str(low[0]): 4}
        assert F._top_artists(conn, 1, since, 10) == ['Low'] and F._artists(conn, 1, since) == {'low'}
        assert list(_artist_plays(conn, 1, NOW).values()) == [4]
        heard = listening(conn, 1, [low[0], sleepy[0], sleepy[1]], NOW)
        shelf = Shelf(db, 1, NOW).read(conn)
    assert heard[low[0]][0] == 4 and heard[sleepy[0]][0] == 0 and sleepy[1] not in heard
    assert heard[sleepy[0]][1] < 1 and listening_factor(*heard[sleepy[0]]) == 0.15
    assert {t for t, _at in shelf.lately} == {low[0]} and set(shelf.this_year) == {low[0]}
    assert shelf.plays(sleepy[0]) == 0 and sleepy[0] in shelf.last and ('Sleepy', 'Sleepy song 0') in shelf.names
    assert Library(db, 1).plays() == {low[0]: 4}
    assert {s for s, _at in _session_plays(db, 1, {'low', 'sleepy'}, {'low', 'sleepy'})} == {'low'}
    counts = {t['name']: t['play_count'] for ts in _owned_tracks_for(db, ['Low', 'Sleepy'], 1).values() for t in ts}
    assert counts['Low song 0'] == 4 and counts['Sleepy song 0'] == 0
    genres = db.get_genre_breakdown('all', profile_id=1, taste=True)
    assert [g['genre'] for g in genres] == ['jazz']
    assert {g['genre'] for g in db.get_genre_breakdown('all', profile_id=1)} == {'jazz', 'ambient'}


# ── the routes ──────────────────────────────────────────────────────────────

@pytest.fixture()
def client(db, monkeypatch):
    flask = pytest.importorskip('flask')
    import api.discover_routes as R
    monkeypatch.setattr(R, 'get_database', lambda: db)
    monkeypatch.setattr(R, 'get_current_profile_id', lambda: 1)
    app = flask.Flask(__name__)
    app.register_blueprint(R.bp)
    return app.test_client()


def test_the_routes(db, client):
    play(db, 'Low', 'A')
    made = client.post('/api/discover/left-out', json={'kind': 'artist', 'name': 'Low'}).get_json()
    assert made == {'success': True, 'id': 1, 'plays': 1}
    rows = client.get('/api/discover/left-out').get_json()['items']
    assert [(r['id'], r['kind'], r['name']) for r in rows] == [(1, 'artist', 'Low')]
    assert client.delete('/api/discover/left-out/1').get_json() == {'success': True}
    assert client.delete('/api/discover/left-out/1').status_code == 404
    assert client.post('/api/discover/left-out', json={'kind': 'track', 'name': 'A'}).status_code == 400


def test_a_playlist_has_to_be_theirs(db, client):
    sam = own_pile(db)
    mine = db.mirror_playlist(source='spotify', source_playlist_id='a', name='Mine', tracks=[], profile_id=1)
    theirs = db.mirror_playlist(source='spotify', source_playlist_id='b', name='Theirs', tracks=[], profile_id=sam)
    ask = {'kind': 'playlist', 'name': 'x'}
    assert client.post('/api/discover/left-out', json={**ask, 'key': mine}).status_code == 200
    assert client.post('/api/discover/left-out', json={**ask, 'key': theirs}).status_code == 404
    assert client.post('/api/discover/left-out', json={**ask, 'key': 'nope'}).status_code == 404
