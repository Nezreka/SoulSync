"""the play-now bridge: mix tracklists resolved against owned tracks."""

import pytest

from core.discovery.playable import resolve_playable_tracks
from database.music_database import MusicDatabase


@pytest.fixture
def db(tmp_path):
    d = MusicDatabase(str(tmp_path / 'm.db'))
    conn = d._get_connection()
    cur = conn.cursor()
    # The native catalogue: a recording plus the FILE row that makes it owned.
    cur.execute("INSERT INTO lib2_artists (id, name, name_key) VALUES (1, 'Daft Punk', 'daft punk')")
    cur.execute("INSERT INTO lib2_artists (id, name, name_key) VALUES (2, 'Justice', 'justice')")
    cur.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (10, 'Discovery', 1)")
    cur.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (11, 'Cross', 2)")

    def _track(track_id, title, album_id, path):
        cur.execute("INSERT INTO lib2_tracks (id, title, album_id) VALUES (?, ?, ?)",
                    (track_id, title, album_id))
        if path:
            cur.execute(
                "INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) "
                "VALUES (?, ?, 1, 'active')", (track_id, path))

    _track(100, 'One More Time', 10, '/m/omt.flac')
    _track(101, 'Aerodynamic', 10, '/m/aero.flac')
    # same title, DIFFERENT artist - must never match on title alone
    _track(102, 'One More Time', 11, '/m/justice-omt.flac')
    # catalogued recording with no file row - unplayable, must not match
    _track(103, 'Digital Love', 10, None)
    conn.commit()
    conn.close()
    return d


def test_resolves_owned_tracks_in_mix_order(db):
    result = resolve_playable_tracks(db, [
        {'artist': 'Daft Punk', 'title': 'Aerodynamic'},
        {'artist': 'daft punk', 'title': 'one more time'},   # case-insensitive
        {'artist': 'Daft Punk', 'title': 'Not Owned Song'},
    ])
    assert result['total'] == 3
    assert result['matched'] == 2
    assert [t['title'] for t in result['tracks']] == ['Aerodynamic', 'One More Time']
    assert [t['title'] for t in result['queue_tracks']] == [
        'Aerodynamic', 'One More Time', 'Not Owned Song'
    ]
    assert result['queue_tracks'][-1]['playback_status'] == 'missing'
    assert all(t['file_path'] for t in result['tracks'])
    assert result['tracks'][0]['artist'] == 'Daft Punk'
    assert result['tracks'][0]['album'] == 'Discovery'


def test_artist_disambiguates_shared_titles(db):
    result = resolve_playable_tracks(db, [{'artist': 'Justice', 'title': 'One More Time'}])
    assert result['matched'] == 1
    assert result['tracks'][0]['file_path'] == '/m/justice-omt.flac'


def test_pathless_rows_never_resolve(db):
    result = resolve_playable_tracks(db, [{'artist': 'Daft Punk', 'title': 'Digital Love'}])
    assert result['matched'] == 0


def test_repeated_tracks_resolve_once(db):
    result = resolve_playable_tracks(db, [
        {'artist': 'Daft Punk', 'title': 'One More Time'},
        {'artist': 'Daft Punk', 'title': 'One More Time'},
    ])
    assert result['matched'] == 1


def test_empty_and_nameless_input(db):
    assert resolve_playable_tracks(db, []) == {
        'tracks': [], 'queue_tracks': [], 'matched': 0, 'total': 0
    }
    result = resolve_playable_tracks(db, [{'artist': '', 'title': 'X'}, {'title': ''}])
    assert result['matched'] == 0

def test_mix_resolution_scans_candidate_titles_once(db):
    class TracedDB:
        def _get_connection(self):
            conn = db._get_connection()
            conn.set_trace_callback(statements.append)
            return conn

    statements = []
    result = resolve_playable_tracks(TracedDB(), [
        {'artist': 'Daft Punk', 'title': 'One More Time'},
        {'artist': 'Justice', 'title': 'One More Time'},
        {'artist': 'Daft Punk', 'title': 'Aerodynamic'},
        {'artist': 'Daft Punk', 'title': 'Missing Song'},
    ])
    # `FROM lib2_tracks t`, not upstream's `FROM tracks t`: the catalogue on
    # this branch is lib2, and the property under test — one scan for the whole
    # mix instead of one per entry — is the same either way.
    selects = [sql for sql in statements if 'FROM lib2_tracks t' in sql]
    assert len(selects) == 1
    assert result['matched'] == 3
    assert [track['file_path'] for track in result['tracks']] == [
        '/m/omt.flac', '/m/justice-omt.flac', '/m/aero.flac'
    ]


# ---- "don't chart": a playlist song the library has, skipped by the player ----

@pytest.fixture
def credited(db):
    """Cardi B's single, credited to her and the game, served by plex"""
    conn = db._get_connection()
    conn.execute("INSERT INTO lib2_artists (id, name, name_key) VALUES (3, 'Cardi B', 'cardi b')")
    conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (12, 'Don’t Chart', 3)")
    conn.execute("INSERT INTO lib2_tracks (id, title, album_id, track_artist, server_source, server_id)"
                 " VALUES (300, 'Don’t Chart', 12, 'Cardi B, Grand Theft Auto VI', 'plex', '591381')")
    conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary, file_state)"
                 " VALUES (300, '/m/cardi/dont-chart.mp3', 1, 'active')")
    conn.commit()
    conn.close()
    return db


def test_a_song_credited_to_several_artists_resolves_by_any_of_them(credited):
    """the playlist says "Cardi B", the track credits "Cardi B, Grand Theft Auto
    VI": the exact match missed and the player skipped a song you own"""
    result = resolve_playable_tracks(credited, [{'artist': 'Cardi B', 'title': 'Don’t Chart'}])
    assert result['matched'] == 1
    assert result['tracks'][0]['file_path'] == '/m/cardi/dont-chart.mp3'
    assert not any(k.startswith('_') for k in result['tracks'][0])


def test_a_playlist_rows_stored_link_plays_that_file(credited):
    """the library check stamps the media server's id; play used to ignore it.
    the link wins even when the row credits someone else"""
    result = resolve_playable_tracks(credited, [
        {'artist': 'Somebody Else', 'title': 'Don’t Chart (from GTAVI: The Album)',
         'library_track_id': '591381'}])
    assert result['matched'] == 1
    assert result['tracks'][0]['file_path'] == '/m/cardi/dont-chart.mp3'


def test_a_link_that_names_another_song_never_plays_it(credited):
    """a catalogue id read as a plex key (or the reverse) lands on whatever
    song has that number: the wrong song played. its title must agree"""
    conn = credited._get_connection()
    conn.execute("INSERT INTO lib2_media_server_mappings (entity_type, entity_id, server_source, server_id)"
                 " VALUES ('track', 300, 'plex', '100')")   # plex key 100 is Don't Chart
    conn.commit()
    conn.close()
    # the row means catalogue track 100 (One More Time); plex's 100 is another song
    result = resolve_playable_tracks(credited, [
        {'artist': 'Daft Punk', 'title': 'One More Time', 'library_track_id': '100'}])
    assert result['tracks'][0]['file_path'] == '/m/omt.flac'
    # a link that agrees with nothing falls back to title + artist
    miss = resolve_playable_tracks(credited, [
        {'artist': 'Daft Punk', 'title': 'Aerodynamic', 'library_track_id': '300'}])
    assert miss['tracks'][0]['file_path'] == '/m/aero.flac'


def test_a_link_through_the_server_mapping_plays_that_file(credited):
    conn = credited._get_connection()
    conn.execute("INSERT INTO lib2_media_server_mappings (entity_type, entity_id, server_source, server_id)"
                 " VALUES ('track', 101, 'jellyfin', 'jf-aero')")
    conn.commit()
    conn.close()
    result = resolve_playable_tracks(credited, [
        {'artist': 'someone', 'title': 'Aerodynamic (Remastered)', 'library_track_id': 'jf-aero'}])
    assert result['tracks'][0]['file_path'] == '/m/aero.flac'


def test_a_bare_catalogue_id_needs_its_title_to_agree(credited):
    """a number might be another track's catalogue id"""
    ok = resolve_playable_tracks(credited, [
        {'artist': 'Daft Punk', 'title': 'Aerodynamic', 'library_track_id': '101'}])
    assert ok['tracks'][0]['file_path'] == '/m/aero.flac'
    wrong = resolve_playable_tracks(credited, [
        {'artist': 'Nobody', 'title': 'Something Else', 'library_track_id': '101'}])
    assert wrong['matched'] == 0


def test_a_cyrillic_title_resolves_to_the_owned_file(db):
    """sqlite LOWER() folds only A-Z. python lower() folds Сибирь to сибирь,
    so the index probe asked for a title the column never stores and Daily
    Mix queued the file as Missing."""
    conn = db._get_connection()
    conn.execute("INSERT INTO lib2_artists (id, name, name_key) VALUES (4, 'ПилОт', 'пилот')")
    conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (13, 'Singles', 4)")
    conn.execute("INSERT INTO lib2_tracks (id, title, album_id) VALUES (400, 'Сибирь', 13)")
    conn.execute(
        "INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) "
        "VALUES (400, '/m/sibir.mp3', 1, 'active')")
    conn.commit()
    conn.close()

    same_case = resolve_playable_tracks(db, [{'artist': 'пилот', 'title': 'Сибирь'}])
    assert same_case['matched'] == 1
    assert same_case['tracks'][0]['file_path'] == '/m/sibir.mp3'
    assert same_case['queue_tracks'][0].get('playback_status') != 'missing'

    other_case = resolve_playable_tracks(db, [{'artist': 'ПилОт', 'title': 'сибирь'}])
    assert other_case['matched'] == 1
    assert other_case['tracks'][0]['file_path'] == '/m/sibir.mp3'


def test_a_lowercase_cyrillic_title_on_a_compilation_still_resolves(db):
    """python lower() used to fold the probe, so a stored 'сибирь' asked for
    as 'Сибирь' matched. the album artist is Various Artists, so the
    name_key fallback never reaches it: the index probe has to."""
    conn = db._get_connection()
    conn.execute("INSERT INTO lib2_artists (id, name, name_key) VALUES (5, 'Various Artists', 'various artists')")
    conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (14, 'Сборник', 5)")
    conn.execute("INSERT INTO lib2_tracks (id, title, album_id, track_artist)"
                 " VALUES (500, 'сибирь', 14, 'ПилОт')")
    conn.execute("INSERT INTO lib2_tracks (id, title, album_id, track_artist)"
                 " VALUES (501, 'éclair', 14, 'Les Ondes')")
    conn.execute(
        "INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) "
        "VALUES (500, '/m/va/sibir.mp3', 1, 'active'), (501, '/m/va/eclair.mp3', 1, 'active')")
    conn.commit()
    conn.close()

    result = resolve_playable_tracks(db, [
        {'artist': 'ПилОт', 'title': 'Сибирь'},
        {'artist': 'Les Ondes', 'title': 'Éclair'},
    ])
    assert result['matched'] == 2
    assert [t['file_path'] for t in result['tracks']] == ['/m/va/sibir.mp3', '/m/va/eclair.mp3']


def test_a_resolved_row_names_its_catalogue_ids(credited):
    """the player sends a bare `id` as the media server's song id and counts
    plays only against lib2_track_id: a playlist on navidrome without a mount
    streamed nothing and its plays never counted"""
    track = resolve_playable_tracks(credited, [{'artist': 'Cardi B', 'title': 'Don’t Chart'}])['tracks'][0]
    assert track['lib2_track_id'] == 300 and track['lib2_artist_id'] == 3


def test_a_linked_songs_title_vote_folds_accents():
    """review 4 R4-C-2: the library check matched "Déjà Vu" to the library's
    "Deja Vu" and stamped the link, then the title vote (case and brackets
    only) rejected it and the song played nothing"""
    from core.discovery.playable import _titles_agree
    assert _titles_agree("Deja Vu", "Déjà Vu")
    assert _titles_agree("Björk Song (Remastered)", "Bjork Song")
    assert not _titles_agree("Deja Vu", "Something Else")
