"""#2072: a compilation with no album artist tag is one album per track artist
on the server. Album Tag Consistency saw nothing: no two of those rows share
an artist, and each holds one track."""
import json
from types import SimpleNamespace

import pytest
from mutagen.flac import FLAC

from core.repair_jobs.album_tag_consistency import (
    AlbumTagConsistencyJob, folder_split_album_artist, release_folder)
from core.repair_jobs.base import JobContext
from core.repair_worker import RepairWorker
from tests.repair_jobs.test_album_tag_consistency_reporting import _make_flac

ARTISTS = ['Aphex Twin', 'Booka Shade', 'Kraftwerk', 'Noisia']


def _build(conn, folder, artists, *, title='Wipeout Pulse', tags=None, by_artist=False,
           numbers=None):
    folder.mkdir(parents=True, exist_ok=True)
    albums, paths = [], []
    for index, name in enumerate(artists):
        artist = conn.execute('INSERT INTO lib2_artists(name) VALUES(?)', (name,)).lastrowid
        album = conn.execute('INSERT INTO lib2_albums(primary_artist_id,title,year) VALUES(?,?,2007)',
                             (artist, title)).lastrowid
        conn.execute("INSERT INTO lib2_album_artists(album_id,artist_id,role) VALUES(?,?,'primary')",
                     (album, artist))
        number = numbers[index] if numbers else index + 1
        track = conn.execute('INSERT INTO lib2_tracks(album_id,title,track_number) VALUES(?,?,?)',
                             (album, f'Song {index}', number)).lastrowid
        # an organiser that files by track artist: <shelf>/<artist>/<album>/file
        home = folder / name / title if by_artist else folder
        home.mkdir(parents=True, exist_ok=True)
        path = home / f'{index:02d}.flac'
        _make_flac(path, {'album': title, 'title': f'Song {index}', 'artist': name,
                          'date': '2007', **(tags or {})})
        conn.execute('INSERT INTO lib2_track_files(track_id,path) VALUES(?,?)', (track, str(path)))
        albums.append(album)
        paths.append(path)
    conn.commit()
    return albums, paths


@pytest.fixture
def env(imported_conn, legacy_db, tmp_path):
    return SimpleNamespace(conn=imported_conn, db=legacy_db, tmp=tmp_path,
                           cfg=SimpleNamespace(get=lambda _k, default=None: default))


def _scan(env):
    findings = []
    AlbumTagConsistencyJob().scan(JobContext(
        db=env.db, config_manager=env.cfg, transfer_folder=str(env.tmp),
        create_finding=lambda **kw: findings.append(kw) or True))
    return [f for f in findings if f['details'].get('folder_split')]


def test_a_compilation_split_by_track_artist_is_reported_and_unified(env):
    albums, paths = _build(env.conn, env.tmp / 'Wipeout Pulse', ARTISTS)
    findings = _scan(env)
    assert len(findings) == 1
    details = findings[0]['details']
    assert sorted(details['album_ids']) == sorted(albums)
    assert details['inconsistencies'][0]['field'] == 'albumartist'
    assert details['inconsistencies'][0]['canonical'] == 'Various Artists'
    assert details['inconsistencies'][0]['outlier_count'] == 4

    # nobody names its artist: a proposal somebody has to say yes to
    assert details['guessed_owner'] is True and details['owner']['provider'] is None

    out = _apply(env, findings[0])
    assert out['success'], out
    assert all(FLAC(p)['albumartist'] == ['Various Artists'] for p in paths)
    assert FLAC(paths[0])['artist'] == ['Aphex Twin']
    # the library says so first: one album, each performer still on their song
    assert _albums(env, 'Wipeout Pulse') == [('Various Artists', 4)]
    assert _settled(env)


def _apply(env, finding):
    worker = object.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = env.db, env.cfg, str(env.tmp)
    return worker._fix_album_tag_inconsistency('album', finding['entity_id'], None, finding['details'])


def _albums(env, title):
    return [tuple(r) for r in env.conn.execute(
        'SELECT ar.name, COUNT(DISTINCT t.id) FROM lib2_albums al'
        ' JOIN lib2_artists ar ON ar.id=al.primary_artist_id LEFT JOIN lib2_tracks t ON t.album_id=al.id'
        ' WHERE al.title=? GROUP BY al.id ORDER BY al.id', (title,))]


def _settled(env):
    """no job undoes it: Re-tag has no album artist to write, the healer
    nothing to move and the next scan nothing to say"""
    from core.library2 import retag
    from core.library2.release_artist_repair import plan_rehomes
    for track, tags in env.conn.execute('SELECT f.track_id, f.tags_json FROM lib2_track_files f').fetchall():
        assert retag.stored_differences(env.conn, track, json.loads(tags), ['album_artist', 'album']) == {}
    return plan_rehomes(env.conn, fetch_snapshot=None) == [] and _scan(env) == []


def test_the_providers_word_beats_what_the_files_say(env):
    """three artists in one folder looked like a compilation; the release is
    credited to the first two of them"""
    from core.library2 import release_credit
    from tests.library2.test_release_credit import _tracklist
    albums, paths = _build(env.conn, env.tmp / 'Duo EP', ARTISTS[:3], title='Duo EP')
    songs = [(f'Song {i}', [ARTISTS[i], ARTISTS[1]]) for i in range(3)]
    for album in albums[:2]:
        env.conn.execute('UPDATE lib2_albums SET external_ids=? WHERE id=?', ('{"deezer": "9"}', album))
        _tracklist(env.conn, album, 9, songs)
        release_credit.record(env.conn, album, 'deezer', 9, title='Duo EP', artists=ARTISTS[:2])
    env.conn.commit()
    finding, = _scan(env)
    assert finding['details']['inconsistencies'][0]['canonical'] == ARTISTS[0]
    assert finding['details']['guessed_owner'] is False
    assert _apply(env, finding)['success']
    assert {name for name, _n in _albums(env, 'Duo EP')} == {ARTISTS[0]}
    assert all(FLAC(p)['albumartist'] == [ARTISTS[0]] for p in paths)
    assert _settled(env)


def test_the_scan_asks_a_provider_nobody_asked_yet(env, monkeypatch):
    from core.library2 import album_versions, provider_credits
    from tests.library2.test_release_credit import _tracklist
    albums, _paths = _build(env.conn, env.tmp / 'Score', ARTISTS, title='Score')
    env.conn.execute('UPDATE lib2_albums SET external_ids=? WHERE id=?', ('{"deezer": "9"}', albums[1]))
    _tracklist(env.conn, albums[1], 9, [(f'Song {i}', [name]) for i, name in enumerate(ARTISTS)])
    env.conn.commit()
    monkeypatch.setattr(provider_credits, 'ONLINE_REFRESH', True)
    monkeypatch.setattr(album_versions, 'fetch_release_facts',
                        lambda provider, release_id: {'title': 'Score', 'artists': [{'name': 'The Composer', 'id': '7'}]})
    finding, = _scan(env)
    assert finding['details']['owner'] == {'name': 'The Composer', 'id': '7', 'provider': 'deezer'}


def test_pieces_that_each_number_their_songs_from_one_keep_every_song(env):
    _build(env.conn, env.tmp / 'Mix', ARTISTS, title='Mix', numbers=[1, 1, 1, 1])
    finding, = _scan(env)
    assert _apply(env, finding)['success']
    assert _albums(env, 'Mix') == [('Various Artists', 4)] and _settled(env)


def test_an_album_refiled_since_the_scan_is_not_touched(env):
    albums, paths = _build(env.conn, env.tmp / 'Mix', ARTISTS, title='Mix')
    finding, = _scan(env)
    env.conn.execute('UPDATE lib2_albums SET primary_artist_id=(SELECT primary_artist_id FROM lib2_albums'
                     ' WHERE id=?) WHERE id=?', (albums[1], albums[0]))
    env.conn.commit()
    out = _apply(env, finding)
    assert not out['success'] and 'changed' in out['error']
    assert 'albumartist' not in FLAC(paths[0])


def test_the_album_artist_most_files_already_name_wins():
    tags = [{'albumartist_tag': 'DJ Mix'}, {'albumartist_tag': 'DJ Mix'},
            {'albumartist_tag': None, 'artist_tag': 'Guest'}]
    assert folder_split_album_artist(tags) == 'DJ Mix'
    # nobody agrees and only two names: not enough to call it
    assert folder_split_album_artist(
        [{'albumartist_tag': None, 'artist_tag': 'A'}, {'albumartist_tag': None, 'artist_tag': 'B'}]) is None


def test_two_artists_sharing_a_folder_evenly_is_left_alone(env):
    _build(env.conn, env.tmp / 'Split EP', ARTISTS[:2], title='Split EP')
    assert _scan(env) == []


def test_the_same_title_in_two_folders_is_two_albums(env):
    _build(env.conn, env.tmp / 'a' / 'Greatest Hits', ARTISTS[:2], title='Greatest Hits')
    _build(env.conn, env.tmp / 'b' / 'Greatest Hits', ARTISTS[2:], title='Greatest Hits')
    assert _scan(env) == []


def test_different_years_in_one_folder_stay_apart(env):
    _, paths = _build(env.conn, env.tmp / 'Loose', ARTISTS, title='Loose')
    audio = FLAC(paths[0])
    audio['date'] = ['1999']
    audio.save()
    assert _scan(env) == []


def test_one_track_in_each_artist_folder_is_found_across_them(env):
    albums, paths = _build(env.conn, env.tmp / 'music', ARTISTS, by_artist=True)
    findings = _scan(env)
    assert len(findings) == 1
    assert sorted(findings[0]['details']['album_ids']) == sorted(albums)
    assert 'separate artist folders' in findings[0]['description']
    assert findings[0]['details']['inconsistencies'][0]['canonical'] == 'Various Artists'


def test_every_artist_has_a_greatest_hits(env):
    # same title on the same shelf, but each is its own record: they all start at track 1
    _build(env.conn, env.tmp / 'music', ARTISTS, title='Greatest Hits', by_artist=True,
           numbers=[1, 1, 1, 1])
    assert _scan(env) == []


def test_two_artist_folders_are_not_enough_to_call_it_one_record(env):
    _build(env.conn, env.tmp / 'music', ARTISTS[:2], title='Split', by_artist=True)
    assert _scan(env) == []


def test_one_release_id_on_the_tags_is_enough_wherever_the_files_sit(env):
    # no shared folder, no shared shelf, no track numbers that fit: only the tags
    first, _ = _build(env.conn, env.tmp / 'drive a' / 'x', ARTISTS[:2], title='Scattered',
                      tags={'musicbrainz_albumid': 'rel-1'}, numbers=[1, 1])
    second, _ = _build(env.conn, env.tmp / 'drive b' / 'y' / 'z', ARTISTS[2:], title='Scattered',
                       tags={'musicbrainz_albumid': 'rel-1'}, numbers=[1, 1])
    findings = _scan(env)
    assert len(findings) == 1
    assert findings[0]['details']['split_evidence'] == 'release'
    assert sorted(findings[0]['details']['album_ids']) == sorted(first + second)
    assert 'same MusicBrainz release id' in findings[0]['description']


def test_same_title_with_different_release_ids_is_two_records(env):
    _build(env.conn, env.tmp / 'drive a' / 'x', ARTISTS[:2], title='Scattered',
           tags={'musicbrainz_albumid': 'rel-1'}, numbers=[1, 1])
    _build(env.conn, env.tmp / 'drive b' / 'y' / 'z', ARTISTS[2:], title='Scattered',
           tags={'musicbrainz_albumid': 'rel-2'}, numbers=[1, 1])
    # each pair shares a folder and a release, but two artists evenly is not enough to name one
    assert _scan(env) == []


def test_disc_folders_are_one_release():
    assert release_folder('/m/Box/CD1/01.flac') == '/m/Box'
    assert release_folder('/m/Box/Disc 2/01.flac') == '/m/Box'
    assert release_folder('/m/Box/01.flac') == '/m/Box'
    assert release_folder('C:\\m\\Box\\CD 1\\01.flac') == 'C:/m/Box'
