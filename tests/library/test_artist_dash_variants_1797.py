"""one artist split in two on unicode hyphens (#1797).

musicbrainz spells alt-J with a U+2010 hyphen, apple/deezer with ascii '-'.
the standalone scanner keyed artists on lower().strip() and the post-scan
merge grouped on the exact name, so files tagged from either source landed
under two artists. both now fold dash variants for the grouping only: the
stored display name is untouched, and a variant spelling won't merge when a
provider id disagrees.
"""

import threading

import pytest

import core.library_scope as scope_mod
import core.soulsync_client as ss_mod
from core.soulsync_client import SoulSyncClient
from core.text.normalize import fold_marks
from database.music_database import MusicDatabase

UNICODE = 'alt‐J'
ASCII = 'alt-J'


def test_the_fold_only_touches_hyphens_among_dashes():
    assert fold_marks(UNICODE) == ASCII
    assert fold_marks(''.join(['a', chr(0x2011), 'b', chr(0x2012), 'c', chr(0x2013), 'd',
                               chr(0x2212), 'e', chr(0xfe63), 'f', chr(0xff0d), 'g'])) == 'a-b-c-d-e-f-g'
    # an em dash separates, it is no hyphen
    assert fold_marks('Sigur Rós — live') == 'Sigur Rós — live'
    assert fold_marks('') == '' and fold_marks(None) == ''


# ── scanner ──────────────────────────────────────────────────────────────────

def _tags(album, artist):
    return {'title': 't', 'artist': artist, 'album_artist': artist, 'album': album,
            'track_number': 1, 'disc_number': 1, 'year': '2012', 'genre': '',
            'duration_ms': 1000, 'bitrate': 320}


def test_the_scan_files_both_spellings_under_one_artist(tmp_path, monkeypatch):
    (tmp_path / 'a').mkdir()
    (tmp_path / 'b').mkdir()
    (tmp_path / 'a' / '1.flac').write_bytes(b'')
    (tmp_path / 'b' / '1.flac').write_bytes(b'')
    tags = {str(tmp_path / 'a' / '1.flac'): _tags('An Awesome Wave', UNICODE),
            str(tmp_path / 'b' / '1.flac'): _tags('This Is All Yours', ASCII)}
    monkeypatch.setattr(ss_mod, '_read_tags', lambda p: tags[p])

    client = SoulSyncClient.__new__(SoulSyncClient)
    client._transfer_path = str(tmp_path)
    client._progress_callback = None
    client._scan_lock = threading.Lock()

    artists = client._scan_transfer()
    assert len(artists) == 1
    assert artists[0].title in (UNICODE, ASCII)    # a real spelling, not the key
    assert sorted(a.title for a in artists[0].albums()) == ['An Awesome Wave', 'This Is All Yours']


# ── post-scan merge ──────────────────────────────────────────────────────────
# Library v2 port: the merge folds catalogue artists (lib2_artists). Their
# provider ids are the musicbrainz_id column and the external_ids JSON.

import json

from core.library2.importer import normalize_name

MB, DZ, OTHER = 1, 2, 3


@pytest.fixture
def db(tmp_path, monkeypatch):
    d = MusicDatabase(str(tmp_path / 'lib.db'))
    monkeypatch.setattr('database.music_database.get_database', lambda *a, **k: d)
    scope_mod.invalidate_library_scope_cache()
    yield d
    scope_mod.invalidate_library_scope_cache()


def _artist(db, aid, name, musicbrainz_id=None, **external):
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, server_source, musicbrainz_id,"
                     " external_ids) VALUES (?, ?, ?, 'soulsync', ?, ?)",
                     (aid, name, normalize_name(name), musicbrainz_id, json.dumps(external)))
        conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title, server_source)"
                     " VALUES (?, ?, ?, 'soulsync')", (aid * 100, aid, f'album {aid}'))
        conn.commit()


def _artists(db):
    with db._get_connection() as conn:
        return {r['id']: r['name'] for r in conn.execute("SELECT id, name FROM lib2_artists")}


def _album_owner(db, album_id):
    with db._get_connection() as conn:
        return conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id = ?",
                            (album_id,)).fetchone()[0]


def test_the_merge_joins_dash_variants_and_keeps_the_keepers_name(db):
    _artist(db, MB, UNICODE, musicbrainz_id='fc7bbf00')
    _artist(db, DZ, ASCII, deezer='1606315')
    _artist(db, OTHER, 'Alt-Country')

    result = db.merge_duplicate_artists()

    assert result['artists_merged'] == 1
    survivors = _artists(db)
    assert set(survivors) == {MB, OTHER} or set(survivors) == {DZ, OTHER}
    keeper = next(k for k in survivors if k != OTHER)
    assert survivors[keeper] == {MB: UNICODE, DZ: ASCII}[keeper]
    assert _album_owner(db, MB * 100) == keeper and _album_owner(db, DZ * 100) == keeper
    with db._get_connection() as conn:
        row = conn.execute("SELECT musicbrainz_id, external_ids FROM lib2_artists WHERE id = ?",
                           (keeper,)).fetchone()
    assert row['musicbrainz_id'] == 'fc7bbf00'
    assert json.loads(row['external_ids'])['deezer'] == '1606315'


def test_a_variant_with_a_conflicting_provider_id_stays_separate(db):
    _artist(db, MB, UNICODE, musicbrainz_id='mbid-one')
    _artist(db, DZ, ASCII, musicbrainz_id='mbid-two')

    assert db.merge_duplicate_artists()['artists_merged'] == 0
    assert _artists(db) == {MB: UNICODE, DZ: ASCII}


def test_exact_name_duplicates_with_conflicting_ids_stay_separate(db):
    """review 5 W2-WJ-1: this asserted a merge before. the importer keeps a
    same-named artist with a different id apart on purpose, so a scan must
    not fold it back."""
    _artist(db, MB, ASCII, musicbrainz_id='mbid-one')
    _artist(db, DZ, ASCII, musicbrainz_id='mbid-two')

    assert db.merge_duplicate_artists()['artists_merged'] == 0
    assert _artists(db) == {MB: ASCII, DZ: ASCII}
    assert _album_owner(db, MB * 100) == MB and _album_owner(db, DZ * 100) == DZ


def test_exact_name_duplicates_without_a_conflict_still_merge(db):
    _artist(db, MB, ASCII, musicbrainz_id='mbid-one')
    _artist(db, DZ, ASCII, deezer='1606315')

    assert db.merge_duplicate_artists()['artists_merged'] == 1
    assert len(_artists(db)) == 1


def test_a_third_twin_is_checked_against_ids_the_keeper_took_over(db):
    """review 5 W2-WJ-1: once the keeper takes a donor's spotify id, a third
    row with another spotify id is a different artist."""
    _artist(db, MB, ASCII, musicbrainz_id='mbid-one')
    _artist(db, DZ, ASCII, spotify='sp-one')
    _artist(db, OTHER, ASCII, spotify='sp-two')

    assert db.merge_duplicate_artists()['artists_merged'] == 1
    assert len(_artists(db)) == 2


def test_a_merged_artists_dismissed_finding_follows_the_keeper(db):
    """review 5 W2-WJ-4: a dismissal filed on the donor kept naming the
    deleted id, so the next job run raised it again on the keeper."""
    _artist(db, MB, ASCII, musicbrainz_id='mbid-one')
    _artist(db, DZ, ASCII)
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO repair_findings(job_id, finding_type, status, entity_type, entity_id, title)"
            " VALUES('artist_job', 'missing_art', 'dismissed', 'artist', ?, 't')", (f"lib2:{DZ}",))
        conn.commit()

    assert db.merge_duplicate_artists()['artists_merged'] == 1
    with db._get_connection() as conn:
        ids = [r[0] for r in conn.execute("SELECT entity_id FROM repair_findings")]
    assert ids == [f"lib2:{MB}"]
