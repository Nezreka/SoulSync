"""Persistent failed-download blocklist (area F).

Files that terminally failed import (quarantine retries exhausted) are
fingerprinted — SHA1(service | normalized artist | normalized title | size),
Soulseek peers collapsing to 'soulseek' — and skipped by future searches for
90 days. Separate from the user's download blocklist and the quarantine.
Everything fails open.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.downloads import failed_blocklist as fb
from core.downloads.candidate_pool import build_source_rows
from core.downloads.decisions import accept
from database.music_database import MusicDatabase


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / 'm.db'))


def _candidate(**over):
    fields = dict(
        username='somepeer', filename='/music/Tool - Xtal.flac',
        artist='Tool', title='Xtal', size=48203911, bitrate=900,
        quality='FLAC', duration=307, confidence=0.9,
        bit_depth=None, sample_rate=None,
        free_upload_slots=1, upload_speed=100, queue_length=0)
    fields.update(over)
    return SimpleNamespace(**fields)


# ── fingerprinting ───────────────────────────────────────────────────────────

def test_fingerprint_is_stable_and_hex():
    fp = fb.fingerprint('soulseek', 'Tool', 'Xtal', 48203911)
    assert fp == fb.fingerprint('soulseek', 'Tool', 'Xtal', 48203911)
    assert len(fp) == 40 and all(c in '0123456789abcdef' for c in fp)


def test_soulseek_peers_collapse_to_the_soulseek_service():
    assert fb.service_for_username('randompeer') == 'soulseek'
    assert fb.service_for_username('SomePeer') == 'soulseek'
    assert fb.normalize_service('slskd') == 'soulseek'
    assert fb.service_for_username('tidal') == 'tidal'
    a = fb.fingerprint('soulseek', 'Tool', 'Xtal', 1)
    assert fb.fingerprint('slskd', 'Tool', 'Xtal', 1) == a
    assert fb.fingerprint('SoulSeek', 'Tool', 'Xtal', 1) == a
    assert fb.fingerprint('tidal', 'Tool', 'Xtal', 1) != a


def test_artist_and_title_are_normalized():
    a = fb.fingerprint('soulseek', 'Tool', 'Xtal', 1)
    assert fb.fingerprint('soulseek', '  TOOL  ', 'xtal', 1) == a
    assert fb.fingerprint('soulseek', 'Tool', 'Xtal', 2) != a


def test_size_is_part_of_the_identity():
    assert fb.fingerprint('soulseek', 'Tool', 'Xtal', '48203911') == \
        fb.fingerprint('soulseek', 'Tool', 'Xtal', 48203911)
    assert fb.fingerprint('soulseek', 'Tool', 'Xtal', 'nope') == \
        fb.fingerprint('soulseek', 'Tool', 'Xtal', 0)


# ── storage ──────────────────────────────────────────────────────────────────

def test_record_and_is_blocked_roundtrip(db):
    assert fb.record(db, service='soulseek', artist='Tool', title='Xtal',
                      size=48203911, reason='acoustid mismatch')
    assert fb.is_blocked(db, service='soulseek', artist='Tool', title='Xtal',
                         size=48203911)
    assert not fb.is_blocked(db, service='soulseek', artist='Tool', title='Xtal',
                             size=1)                      # different size: not it
    assert not fb.is_blocked(db, service='tidal', artist='Tool', title='Xtal',
                             size=48203911)               # different service


def test_expired_entries_do_not_block(db):
    fb.record(db, service='soulseek', artist='Tool', title='Xtal', size=1)
    with db._get_connection() as conn:
        conn.execute("UPDATE failed_download_blocklist SET expires_at = '2000-01-01 00:00:00'")
        conn.commit()
    assert not fb.is_blocked(db, service='soulseek', artist='Tool', title='Xtal', size=1)
    assert fb.clear_expired(db) == 1
    assert fb.list_entries(db) == []


def test_entries_are_capped_oldest_first(db, monkeypatch):
    monkeypatch.setattr(fb, 'MAX_ENTRIES', 3)
    for i in range(5):
        fb.record(db, service='soulseek', artist='Tool', title=f'Track {i}', size=i)
    entries = fb.list_entries(db)
    assert len(entries) == 3
    assert [e['title'] for e in entries] == ['Track 4', 'Track 3', 'Track 2']


def test_re_recording_refreshes_the_entry(db):
    fb.record(db, service='soulseek', artist='Tool', title='Xtal', size=1, reason='old')
    fb.record(db, service='soulseek', artist='Tool', title='Xtal', size=1, reason='new')
    entries = fb.list_entries(db)
    assert len(entries) == 1 and entries[0]['reason'] == 'new'


def test_remove_unblocks(db):
    fb.record(db, service='soulseek', artist='Tool', title='Xtal', size=1)
    fp = fb.fingerprint('soulseek', 'Tool', 'Xtal', 1)
    assert fb.remove(db, fp)
    assert not fb.is_blocked(db, service='soulseek', artist='Tool', title='Xtal', size=1)
    assert not fb.remove(db, fp)


def test_everything_fails_open():
    class Broken:
        def _get_connection(self):
            raise RuntimeError('db gone')

    broken = Broken()
    assert fb.is_blocked(broken, service='s', artist='a', title='t') is False
    assert fb.record(broken, service='s', artist='a', title='t') is False
    assert fb.list_entries(broken) == []
    assert fb.remove(broken, 'x') is False
    assert fb.clear_expired(broken) == 0
    assert fb.is_candidate_blocked(broken, _candidate()) is False
    assert fb.record_task_giveup(broken, {'track_info': {'artist': 'a', 'track': 't'}}) is False


# ── call sites ───────────────────────────────────────────────────────────────

def test_is_candidate_blocked_matches_the_worker_check(db):
    fb.record(db, service='soulseek', artist='Tool', title='Xtal', size=48203911)
    assert fb.is_candidate_blocked(db, _candidate())
    assert fb.is_candidate_blocked(db, _candidate(), 'soulseek')
    assert not fb.is_candidate_blocked(db, _candidate(username='tidal'))
    assert not fb.is_candidate_blocked(db, _candidate(size=1))


def test_record_task_giveup_fingerprints_the_failed_file(db):
    task = {'username': 'somepeer', 'filename': 'Tool - Xtal.flac',
            'track_info': {'artist': 'Tool', 'track': 'Xtal'},
            'picked_candidate': {'size': 48203911}}
    assert fb.record_task_giveup(db, task, reason='acoustid mismatch')
    assert fb.is_candidate_blocked(db, _candidate())
    # no identity at all: nothing recorded, still fail-open True-ish False
    assert fb.record_task_giveup(db, {}) is False


def _task(candidate, name='Xtal', artists=({'name': 'Aphex Twin'},), **track):
    """a download task as the pipeline really has it: the track under name and
    artists, the picked file next to it (core/downloads/candidates.py)"""
    return {'username': candidate.username, 'filename': candidate.filename,
            'track_info': {'name': name, 'artists': list(artists), **track},
            'picked_candidate': {'size': candidate.size, 'artist': candidate.artist,
                                 'title': candidate.title}}


def test_a_real_task_blocks_the_file_it_downloaded(db):
    # the peer's folder says something else than the catalogue does
    failed = _candidate(filename='AFX\\SAW 85-92\\01 Xtal.flac', artist='AFX', title='Xtal')
    assert fb.record_task_giveup(db, _task(failed), reason='acoustid mismatch')
    assert fb.is_candidate_blocked(db, failed)
    assert fb.is_candidate_blocked(db, _candidate(username='anotherpeer', artist='AFX'))   # the same file
    assert not fb.is_candidate_blocked(db, _candidate(artist='AFX', size=99))              # another copy
    assert not fb.is_candidate_blocked(db, _candidate(artist='AFX', title='Tha'))


@pytest.mark.parametrize('artists', [['Aphex Twin'], [{'name': 'Aphex Twin'}], 'Aphex Twin'])
def test_a_task_that_kept_no_names_of_the_file_goes_by_its_track(db, artists):
    task = {'username': 'somepeer', 'track_info': {'name': 'Xtal', 'artists': artists},
            'picked_candidate': {'size': 5}}
    assert fb.record_task_giveup(db, task)
    assert fb.is_candidate_blocked(db, _candidate(artist='Aphex Twin', size=5))


def test_a_store_track_is_blocked_by_its_id_not_by_its_name(db):
    # a store's row has no size: by name alone the song was blocked there for good
    row = dict(username='tidal', artist='Aphex Twin', title='Xtal', size=0)
    assert fb.record_task_giveup(db, _task(_candidate(filename='111||Aphex Twin - Xtal', **row)))
    assert fb.is_candidate_blocked(db, _candidate(filename='111||Aphex Twin - Xtal', **row))
    assert not fb.is_candidate_blocked(db, _candidate(filename='222||Aphex Twin - Xtal', **row))


def test_one_bad_song_does_not_block_the_release_it_came_in(db):
    release = _candidate(username='usenet', artist='Aphex Twin', title='Selected Ambient Works', size=400_000_000)
    assert fb.record_task_giveup(db, _task(release))
    assert not fb.is_candidate_blocked(db, release)
    single = _candidate(username='usenet', artist='Aphex Twin', title='Xtal', size=30_000_000)
    assert fb.record_task_giveup(db, _task(single))
    assert fb.is_candidate_blocked(db, single)


def test_picking_the_file_by_hand_takes_its_block_off(db):
    failed = _candidate(artist='AFX')
    fb.record_task_giveup(db, _task(failed))
    fb.record(db, service='soulseek', artist='Tool', title='Sober', size=1)
    assert fb.unblock_candidate(db, failed)
    assert not fb.is_candidate_blocked(db, failed)
    assert [e['title'] for e in fb.list_entries(db)] == ['Sober']


def test_asking_for_a_song_again_takes_its_blocks_off(db):
    for artist, title in (('Aphex Twin', 'Xtal'), ('Aphex Twin', 'Xtal [111]'), ('', '01 Aphex Twin Xtal'),
                          ('Aphex Twin', 'Tha'), ('Tool', 'Xtal')):
        fb.record(db, service='soulseek', artist=artist, title=title, size=7)
    assert fb.unblock_song(db, 'Aphex Twin', 'Xtal') == 3
    assert {(e['artist'], e['title']) for e in fb.list_entries(db)} == {('Aphex Twin', 'Tha'), ('Tool', 'Xtal')}
    assert fb.unblock_song(db, 'Tool', '') == 0
    assert fb.unblock_song(object(), 'Tool', 'Xtal') == 0          # fails open


def test_inspector_marks_a_failed_file_and_lets_a_person_pick_it(db):
    # as 'blacklisted' the window said "remove it from the blacklist to use
    # it", which it isn't on, and left no way to try the file again
    fb.record(db, service='soulseek', artist='Tool', title='Xtal', size=48203911)
    rows = build_source_rows(
        [('q', [(_candidate(), accept(0.9))])],
        source_name='soulseek',
        is_blacklisted=lambda u, f: False,
        is_failed_blocked=lambda c: fb.is_candidate_blocked(db, c, 'soulseek'))
    assert rows['candidates'] == []
    assert rows['rejected_total'] == 1
    row = rows['rejected'][0]
    assert row['decision']['code'] == 'quarantined'
    assert row['blacklisted'] is False
    assert rows['rejected_counts'] == {'quarantined': 1}


def test_inspector_without_the_blocklist_hook_accepts_as_before(db):
    rows = build_source_rows(
        [('q', [(_candidate(), accept(0.9))])],
        source_name='soulseek',
        is_blacklisted=lambda u, f: False)
    assert len(rows['candidates']) == 1
    assert rows['rejected_total'] == 0


# ── endpoint payloads ────────────────────────────────────────────────────────

def test_list_route_returns_newest_first_and_honours_limit(db):
    fb.record(db, service='soulseek', artist='Tool', title='Xtal', size=1)
    fb.record(db, service='soulseek', artist='Tool', title='Forty Six & 2', size=2)

    data, status = fb.list_route(db)
    assert status == 200
    assert [e['title'] for e in data['entries']] == ['Forty Six & 2', 'Xtal']

    data, status = fb.list_route(db, limit=1)
    assert status == 200 and len(data['entries']) == 1

    data, status = fb.list_route(db, limit='junk')
    assert status == 200 and len(data['entries']) == 2


def test_delete_route_removes_and_reports_missing(db):
    fp = fb.fingerprint('soulseek', 'Tool', 'Xtal', 1)
    fb.record(db, service='soulseek', artist='Tool', title='Xtal', size=1)

    data, status = fb.delete_route(db, None)
    assert (status, data['message']) == (400, "Missing 'fingerprint' in body.")

    data, status = fb.delete_route(db, '0' * 40)
    assert status == 404

    data, status = fb.delete_route(db, fp)
    assert status == 200
    assert not fb.is_blocked(db, service='soulseek', artist='Tool',
                             title='Xtal', size=1)


def test_a_short_title_leaves_other_songs_alone(db):
    for title in ('One', '01 - One.flac', 'Someone', 'Bones', 'One Vision', 'Phone Home', "Don't Stop"):
        fb.record(db, service='soulseek', artist='Metallica', title=title, size=7)
    assert fb.unblock_song(db, 'Metallica', 'One') == 3
    assert {e['title'] for e in fb.list_entries(db)} == {'Someone', 'Bones', 'Phone Home', "Don't Stop"}
    assert fb.unblock_song(db, 'Metallica', 'Dont Stop') == 1


def test_several_songs_read_the_list_once(db, monkeypatch):
    for title in ('Xtal', 'Tha', 'Pulsewidth'):
        fb.record(db, service='soulseek', artist='Aphex Twin', title=title, size=7)
    reads, real = [], db.list_failed_download_names
    monkeypatch.setattr(db, 'list_failed_download_names', lambda: reads.append(1) or real())
    assert fb.unblock_songs(db, [('Aphex Twin', 'Xtal'), ('Aphex Twin', 'Tha'), ('', '')]) == 2
    assert reads == [1] and [e['title'] for e in fb.list_entries(db)] == ['Pulsewidth']
    assert fb.unblock_songs(db, []) == 0 and reads == [1]
