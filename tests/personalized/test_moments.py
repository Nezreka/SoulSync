"""the mixes of the hour, a style, an artist, and the songs you forgot or
never heard (dec 22 2026), on a real MusicDatabase."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from core.personalized import for_you as F
from core.personalized import moments as M
from core.personalized.sound_mixes import Drawer
from database.music_database import MusicDatabase


def utc(*local):
    """the stored time of this moment on the server's clock"""
    return datetime(*local).astimezone(timezone.utc).replace(tzinfo=None)


NOW = utc(2026, 12, 22, 8, 30)         # a tuesday morning


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / 'm.db'))


def artist(db, name, songs=8, genres=('jazz',), year=2015, kind='album', known=None, album='LP', first=None):
    """an artist with an album of songs; their ids"""
    with db._get_connection() as conn:
        row = conn.execute("SELECT id FROM lib2_artists WHERE name = ?", (name,)).fetchone()
        a = row[0] if row else conn.execute(
            "INSERT INTO lib2_artists (name, name_key, genres) VALUES (?, ?, ?)",
            (name, name.lower(), json.dumps(list(genres)))).lastrowid
        titles = [f'{name} song {n}' for n in range(songs)] if isinstance(songs, int) else songs
        ids = []
        for n, title in enumerate(titles):
            # an album holds two songs, so no album is used up
            if n % 2 == 0:
                al = conn.execute(
                    "INSERT INTO lib2_albums (primary_artist_id, title, year, album_type, original_release_date, origin) "
                    "VALUES (?, ?, ?, ?, ?, 'library')", (a, f'{album} {n // 2}', year, kind, first)).lastrowid
            t = conn.execute(
                "INSERT INTO lib2_tracks (album_id, title, duration, enrichment) VALUES (?, ?, 200000, ?)",
                (al, title, json.dumps({'lastfm': {'playcount': known[n]}} if known else {}))).lastrowid
            conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?, ?, 1)",
                         (t, f'/m/{t}.flac'))
            ids.append(t)
        conn.commit()
    return ids


def play(db, tid, when, times=1, owner=1):
    with db._get_connection() as conn:
        who, title = conn.execute(
            "SELECT ar.name, t.title FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
            "JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE t.id = ?", (tid,)).fetchone()
        for n in range(times):
            at = when + timedelta(seconds=n)
            conn.execute("INSERT INTO listening_history (track_id, title, artist, played_at, lib2_track_id, profile_id) "
                         "VALUES (?, ?, ?, ?, ?, ?)",
                         (f'{tid}-{at.isoformat()}-{owner}', title, who, at.strftime('%Y-%m-%d %H:%M:%S'), tid, owner))
        conn.commit()


def ago(days):
    return NOW - timedelta(days=days)


def make(db, what, *args, now=NOW, profile=1):
    shelf = M.Shelf(db, profile, now)
    with db._get_connection() as conn:
        return what(shelf.read(conn), conn, *args)


def titles(card):
    return [t['name'] for t in card['tracks']]


def artists(card):
    return {t['artists'][0]['name'] for t in card['tracks']}


# ── this time of the week ───────────────────────────────────────────────────

def test_a_night_belongs_to_the_day_it_started():
    assert M.slot_of(datetime(2026, 12, 22, 5, 0)).text == 'Tuesday morning'
    assert M.slot_of(datetime(2026, 12, 22, 4, 59)).text == 'Monday night'
    assert M.slot_of(datetime(2026, 12, 22, 12, 0)).text == 'Tuesday afternoon'
    assert M.slot_of(datetime(2026, 12, 22, 17, 0)).text == 'Tuesday evening'
    assert M.slot_of(datetime(2026, 12, 26, 22, 0)).text == 'Saturday night'
    # monday at two is still the weekend
    assert M.slot_of(datetime(2026, 12, 28, 2, 0)).weekend is True


def test_a_song_of_this_day_counts_most_and_an_any_hour_artist_least():
    rows = {t: {'artist_id': t} for t in (1, 2, 3, 4)}
    tue, wed, sat, evening = (datetime(2026, 12, d, h) for d, h in ((15, 8), (16, 8), (19, 8), (15, 20)))
    w = M.slot_weights([(1, tue), (2, wed), (3, sat), (4, tue), *[(4, evening)] * 9], rows, M.Slot(1, 'morning'))
    assert w[1] > w[2] > w[3] > 0
    assert w[1] > w[4]           # one of ten plays is a tuesday morning
    assert M.slot_weights([(4, evening)], rows, M.Slot(1, 'morning')) == {}


def _mornings(db, days=(7, 14, 21), hour_shift=0):
    calm = [t for n in range(4) for t in artist(db, f'Calm {n}')[:4]]
    loud = [t for n in range(4) for t in artist(db, f'Loud {n}', genres=['metal'])[:4]]
    for d in days:
        for n, t in enumerate(calm):
            play(db, t, ago(d) + timedelta(minutes=n, hours=hour_shift))
        for n, t in enumerate(loud):
            play(db, t, ago(d) + timedelta(hours=11, minutes=n))
    return calm, loud


def test_the_moment_is_what_you_play_at_this_hour_of_this_day(db):
    _mornings(db)
    card = make(db, M.moment)
    assert card['key'] == 'moment' and card['name'] == 'Tuesday morning'
    assert card['subtitle'].startswith('What you play on Tuesday mornings: Calm')
    assert artists(card) and all(a.startswith('Calm') for a in artists(card))
    # the evening is another mix
    late = make(db, M.moment, now=NOW + timedelta(hours=11))
    assert late['name'] == 'Tuesday evening' and all(a.startswith('Loud') for a in artists(late))


def test_a_habit_of_every_weekday_goes_by_that(db):
    # a wednesday, a thursday and a friday morning: nothing on a tuesday
    _mornings(db, days=(4, 5, 6))
    assert make(db, M.moment)['name'] == 'Weekday morning'


def test_one_long_morning_is_no_habit(db):
    _mornings(db, days=(7,))
    assert make(db, M.moment) is None


def test_the_moment_holds_for_the_day_and_moves_on_after(db):
    _mornings(db)
    first = titles(make(db, M.moment))
    assert titles(make(db, M.moment, now=NOW + timedelta(minutes=50))) == first
    assert titles(make(db, M.moment, now=NOW + timedelta(days=7))) != first


# ── forgotten, and never heard ──────────────────────────────────────────────

def test_rediscover_is_loved_once_and_silent_for_a_year(db):
    old = [t for n in range(6) for t in artist(db, f'Old {n}', songs=3)]
    for t in old:
        play(db, t, ago(500), times=3)
    twice, lately = artist(db, 'Twice', songs=1)[0], artist(db, 'Lately', songs=1)[0]
    play(db, twice, ago(500), times=2)
    play(db, lately, ago(500), times=9)
    play(db, lately, ago(300))
    # the same song, heard last month from the album it's also on
    copy = artist(db, 'Old 0', songs=['Old 0 song 1'], album='Hits')[0]
    play(db, copy, ago(30))
    got = make(db, M.rediscover)
    assert got['name'] == 'Rediscover' and len(got['tracks']) == 17
    assert not {'Twice song 0', 'Lately song 0', 'Old 0 song 1'} & set(titles(got))


def test_never_played_is_theirs_and_unheard(db):
    for n in range(5):
        ids = artist(db, f'Loved {n}', songs=8)
        play(db, ids[0], ago(20), times=5)
    artist(db, 'Stranger')
    songs = artist(db, 'Loved 5', songs=['Heard', 'New', 'Only (Live at Wembley)', 'Other', 'Retitled'])
    play(db, songs[3], ago(20), times=5)
    play(db, songs[4], ago(20))
    with db._get_connection() as conn:
        conn.execute("UPDATE listening_history SET title = 'Its old title' WHERE lib2_track_id = ?", (songs[4],))
        conn.commit()
    copy = artist(db, 'Loved 5', songs=['Heard'], album='Hits')[0]
    play(db, copy, ago(400))
    got = make(db, M.never_played)
    assert {'Heard', 'Other', 'Retitled', 'Only (Live at Wembley)'} & set(titles(got)) == set()
    assert 'New' in titles(got) and 'Stranger' not in artists(got)
    assert not any(t.endswith('song 0') for t in titles(got))


def test_another_persons_plays_are_theirs(db):
    ids = [t for n in range(6) for t in artist(db, f'Old {n}', songs=3)]
    for t in ids:
        play(db, t, ago(500), times=3, owner=2)
    with db._get_connection() as conn:
        conn.execute("INSERT INTO profiles (id, name) VALUES (2, 'Sam')")
        conn.commit()
    assert make(db, M.rediscover) is None


# ── a style and a decade ────────────────────────────────────────────────────

def _trip_hop(db):
    for n in range(4):
        ids = artist(db, f'Trip {n}', genres=['trip hop', 'pop/rock', 'holiday'], year=2009, first='1996-05-01')
        for t in ids[:3]:
            play(db, t, ago(10))
    artist(db, 'Unheard', genres=['trip hop'], year=1994)
    artist(db, 'Later', genres=['trip hop'], year=2012)
    artist(db, 'Various', genres=['trip hop'], year=1995, kind='compilation')
    artist(db, 'Else', genres=['jazz'], year=1995)


def test_an_era_is_a_style_and_the_years_it_first_came_out(db):
    _trip_hop(db)
    got = make(db, M.eras)
    # holiday and pop/rock are no style, and the same songs aren't two mixes
    assert [(c['key'], c['name']) for c in got] == [('era_1990_trip-hop', '90s Trip Hop')]
    assert artists(got[0]) == {'Trip 0', 'Trip 1', 'Trip 2', 'Trip 3', 'Unheard'}
    assert got[0]['subtitle'].startswith('More of where Trip')


def test_two_artists_are_no_era(db):
    for n in range(2):
        for t in artist(db, f'Trip {n}', genres=['trip hop'], year=1996):
            play(db, t, ago(10))
    for n in range(4):
        artist(db, f'Unheard {n}', genres=['trip hop'], year=1996)
    assert make(db, M.eras) == []


def test_two_styles_of_the_same_songs_are_one_mix(db):
    for n in range(4):
        for t in artist(db, f'Trip {n}', genres=['trip hop', 'downtempo'], year=1996):
            play(db, t, ago(10))
    assert [c['key'] for c in make(db, M.eras)] == ['era_1990_downtempo']


def test_a_style_is_one_mix_however_many_decades_you_play(db):
    for n in range(8):
        for t in artist(db, f'Trip {n}', genres=['trip hop'], year=1996 if n < 4 else 2005, songs=8 if n < 4 else 5):
            play(db, t, ago(10))
    assert [c['key'] for c in make(db, M.eras)] == ['era_1990_trip-hop']


def test_how_a_style_is_written():
    assert M._era_name(1990, 'r&b') == '90s R&B'
    assert M._era_name(2000, 'hip-hop/rap') == '2000s Hip-Hop/Rap'
    assert M._era_key(2020, 'hip-hop/rap') == 'era_2020_hip-hop-rap'
    # a key is part of a link: a style in another script still gets its own
    assert M._era_key(2020, '演歌') != M._era_key(2020, '歌謡曲')
    assert M._genres('["Trip Hop", "trip hop", ""]') == ['trip hop'] and M._genres('Soul, Funk') == ['soul', 'funk']
    assert M._genres(None) == []


# ── the best of somebody ────────────────────────────────────────────────────

def _band(db):
    names = [f'Hit {n}' for n in range(14)]
    ids = artist(db, 'Band', songs=[*names, 'Hit 0 (Live)', 'Deep'], known=[10 ** 6 // (n + 1) for n in range(14)] + [10 ** 7, 5])
    again = artist(db, 'Band', songs=['Hit 1'], known=[10 ** 6], album='Hits')
    return ids, again


def test_the_best_of_is_their_biggest_with_yours_moved_up(db):
    ids, _again = _band(db)
    play(db, ids[0], ago(5))
    play(db, ids[12], ago(5), times=60)
    got = make(db, M.best_of, 1)
    assert got['name'] == 'Best of Band' and got['key'] == 'best_1'
    assert titles(got)[0] == 'Hit 12' and titles(got)[1] == 'Hit 0'       # yours, then the biggest
    assert titles(got).count('Hit 1') == 1 and len(got['tracks']) == 15
    assert titles(got)[-1] == 'Deep'            # the live take is hit 0 over again


def test_a_blocked_artist_is_in_none_of_them(db):
    ids, _again = _band(db)
    play(db, ids[0], ago(5), times=9)
    assert [c['name'] for c in make(db, M.best_ofs)] == ['Best of Band']
    db.add_blocklist_entry(1, 'artist', 'Band')
    assert make(db, M.best_ofs) == [] and make(db, M.best_of, 1) is None


def test_a_song_the_profile_may_not_see_is_left_out(db, monkeypatch):
    ids, _again = _band(db)
    real = Drawer.__init__

    def restricted(self, *a, **k):
        real(self, *a, **k)
        self.allow = lambda asked: {t for t in asked if t != ids[2]}
    monkeypatch.setattr(Drawer, '__init__', restricted)
    assert 'Hit 2' not in titles(make(db, M.best_of, 1))


# ── the shelf ───────────────────────────────────────────────────────────────

def test_a_week_is_one_draw(db):
    for n in range(8):
        for t in artist(db, f'Old {n}', songs=12):
            play(db, t, ago(500), times=3)
    week = titles(make(db, M.rediscover))
    assert len(week) == 24                                   # three of an artist
    assert titles(make(db, M.rediscover, now=NOW + timedelta(days=2))) == week
    assert titles(make(db, M.rediscover, now=NOW + timedelta(days=7))) != week


def test_the_shelf_in_the_order_the_page_shows_it(db, monkeypatch):
    _mornings(db)
    _band(db)
    for t in [t for n in range(6) for t in artist(db, f'Old {n}', songs=3)]:
        play(db, t, ago(500), times=3)
    keys = [m['key'] for m in F.build_for_you(db, 1, now=NOW)['mixes']]
    assert keys[:3] == ['moment', 'on_repeat', 'rediscover'] and 'unplayed' in keys
    assert M.shown(db, 1)['moment'] == 'Tuesday morning' and M.shown(db, 2) == {}
    assert [m['key'] for m in F.build_for_you(db, 1, now=NOW, moments=False)['mixes']] == ['on_repeat']

    # one that breaks leaves the others
    def broken(_shelf, _conn):
        raise RuntimeError('no')
    monkeypatch.setattr(M, 'rediscover', broken)
    after = [m['key'] for m in F.build_for_you(db, 1, now=NOW)['mixes']]
    assert after == [k for k in keys if k != 'rediscover']


def test_one_of_them_by_its_key_on_the_shelf_or_not(db):
    _trip_hop(db)
    _band(db)
    assert M.one(db, 1, 'era_1990_trip-hop', NOW)['name'] == '90s Trip Hop'
    assert M.one(db, 1, 'era_1950_trip-hop', NOW) is None and M.one(db, 1, 'era_1990_polka', NOW) is None
    band = next(a for a in range(1, 20) if (c := M.one(db, 1, f'best_{a}', NOW)) and c['name'] == 'Best of Band')
    assert M.one(db, 1, 'best_999', NOW) is None and M.one(db, 1, 'moment', NOW) is None
    assert [M.is_key(k) for k in (f'best_{band}', 'moment', 'on_repeat', 'best_x', 'era_90_x')] == [
        True, True, False, False, False]


def test_a_synced_one_keeps_its_name(db):
    from types import SimpleNamespace

    from core.personalized.generators import discover_shelves as DS
    from core.personalized.types import PlaylistConfig
    deps = SimpleNamespace(database=db, get_current_profile_id=lambda: 1)
    _band(db)
    got = DS.generate_for_you(deps, 'best_1', PlaylistConfig(limit=5))
    assert [t.artist_name for t in got] == ['Band'] * 5
    assert DS.for_you_label('best_1') == 'Best of Band'
    assert DS.for_you_label('era_1990_trip-hop') == '90s Trip Hop' and DS.for_you_label('best_77') == 'Best of an artist'
    assert DS.generate_for_you(deps, 'best_999', PlaylistConfig(limit=5)) == []


def test_the_player_opens_them_too(db):
    from core.player import discovery as P
    _trip_hop(db)
    assert P._moment_key('era-1990-trip-hop') == 'era_1990_trip-hop' and P._moment_key('best-12') == 'best_12'
    assert P._moment_key('moment') == 'moment'
    assert P._moment_key('blend-2') is None and P._moment_key('on-repeat') is None
    card = P._find(db, 1, 'era-1990-trip-hop')
    assert card['title'] == '90s Trip Hop' if 'title' in card else card['name'] == '90s Trip Hop'
    assert P._find(db, 1, 'era-1950-trip-hop') is None
