"""recommended stations: owned top artists as one-click radio cards."""

import pytest

from core.discovery.stations import build_stations
from database.music_database import MusicDatabase


@pytest.fixture
def db(tmp_path):
    d = MusicDatabase(str(tmp_path / 'm.db'))
    conn = d._get_connection()
    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists (id, name, name_key, image_url, spotify_id) "
                "VALUES (1, 'Daft Punk', 'daft punk', 'http://dp.jpg', 'sp1')")
    cur.execute("INSERT INTO lib2_artists (id, name, name_key, spotify_id) "
                "VALUES (2, 'Justice', 'justice', 'sp2')")
    cur.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (10, 'A', 1)")
    cur.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (20, 'B', 2)")

    def _owned(title, album_id, path):
        cur.execute("INSERT INTO lib2_tracks (title, album_id) VALUES (?, ?)",
                    (title, album_id))
        cur.execute(
            "INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) "
            "VALUES (?, ?, 1, 'active')", (cur.lastrowid, path))

    for i in range(5):
        _owned(f'DP {i}', 10, f'/m/dp{i}.flac')
    # justice owns only TWO playable tracks - below the station floor
    for i in range(2):
        _owned(f'J {i}', 20, f'/m/j{i}.flac')
    for artist, n in (('Daft Punk', 30), ('Justice', 20), ('Unowned Star', 50)):
        for i in range(n):
            cur.execute("INSERT INTO listening_history (title, artist, played_at) "
                        "VALUES ('x', ?, datetime('now', ?))", (artist, f'-{i} hours'))
    cur.execute("INSERT INTO similar_artists (source_artist_id, similar_artist_name, "
                "similarity_rank, profile_id) VALUES ('sp1', 'Justice', 1, 1)")
    cur.execute("INSERT INTO similar_artists (source_artist_id, similar_artist_name, "
                "similarity_rank, profile_id) VALUES ('sp1', 'SebastiAn', 2, 1)")
    conn.commit()
    conn.close()
    return d


def test_stations_are_owned_playable_artists_with_companions(db):
    stations = build_stations(db)
    names = [s['name'] for s in stations]
    # unowned star is heard most but cannot be a station; justice has too few
    # playable tracks to hold one
    assert names == ['Daft Punk']
    dp = stations[0]
    # ids stay EXACTLY as the catalogue stores them (TEXT after the
    # artists_new migration; jellyfin installs hold GUIDs) - the #1185 lesson
    assert str(dp['artist_id']) == '1'
    # thumbs now pass through normalize_image_url - external urls become
    # cache-proxied (/api/image-cache/<key>), media-server-relative ones
    # become loadable. either way: browser-safe, never raw and never empty.
    assert dp['image_url'].startswith(('/api/image-cache/', 'http://dp.jpg'))


def test_only_playable_companions_earn_a_with_credit(db):
    """S03: "With X" claimed artists the library could not play.

    Justice has playable tracks, so it can genuinely turn up in the queue.
    SebastiAn is not in the library at all - naming it under "With" promised
    something the radio tiers were never going to deliver.
    """
    dp = build_stations(db)[0]
    assert dp['with'] == ['Justice']
    assert dp['related'] == ['SebastiAn']


def test_a_station_reports_how_much_it_can_play(db):
    assert build_stations(db)[0]['playable_tracks'] == 5


def test_empty_history_means_no_stations(tmp_path):
    d = MusicDatabase(str(tmp_path / 'empty.db'))
    assert build_stations(d) == []


def test_cyrillic_played_artist_is_a_station(tmp_path):
    """SQLite LOWER() does not fold Cyrillic, so a python .lower() probe
    missed every played artist whose name is not ASCII."""
    from core.text.normalize import artist_name_key

    d = MusicDatabase(str(tmp_path / 'cyr.db'))
    conn = d._get_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO lib2_artists (id, name, name_key, spotify_id) VALUES (1, ?, ?, 'sp-k')",
        ('Кирпичи', artist_name_key('Кирпичи')))
    cur.execute(
        "INSERT INTO lib2_artists (id, name, name_key) VALUES (2, ?, ?)",
        ('ДДТ', artist_name_key('ДДТ')))
    cur.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (10, 'Новые Кирпы', 1)")
    cur.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (20, 'Актриса Весна', 2)")

    def _owned(title, album_id, path):
        cur.execute("INSERT INTO lib2_tracks (title, album_id) VALUES (?, ?)", (title, album_id))
        cur.execute(
            "INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) "
            "VALUES (?, ?, 1, 'active')", (cur.lastrowid, path))

    for i in range(4):
        _owned(f'к{i}', 10, f'/m/k{i}.flac')
    _owned('д0', 20, '/m/d0.flac')
    for i in range(6):
        cur.execute(
            "INSERT INTO listening_history (title, artist, played_at) "
            "VALUES ('x', 'Кирпичи', datetime('now', ?))", (f'-{i} hours',))
    cur.execute(
        "INSERT INTO similar_artists (source_artist_id, similar_artist_name, "
        "similarity_rank, profile_id) VALUES ('sp-k', 'ДДТ', 1, 1)")
    conn.commit()
    conn.close()

    stations = build_stations(d)
    assert [s['name'] for s in stations] == ['Кирпичи']
    assert stations[0]['with'] == ['ДДТ']
