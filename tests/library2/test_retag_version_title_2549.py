"""#2549: a version qualifier in a title is never dropped, and a dropped one heals.

a file tagged "Wish Liszt (Toy Shop Madness) (Instrumental)" sat under a
library title without the "(Instrumental)". a Full Retag had written the
provider's plain name onto the row, re-tag then offered the plain title for
the file, the mirrored playlist that wants the instrumental stopped seeing it
owned (owned matches on the title) and the Wanted tab listed it. the next scan
offered the word back: a loop.

the rule (version_words.drops_version_qualifier): one title is the other plus a
bracketed or " - " qualifier holding a recording word. re-tag, Make it perfect,
a Full Retag and the media server sync keep the fuller title, and the scan
gives the library row its file's qualifier back. a title set by hand wins.
"""

import json
from contextlib import closing

from mutagen.flac import FLAC

from core.library2 import retag
from core.library2.validation import settle_scan_findings, validate_tags
from core.library2.version_words import drops_version_qualifier
from core.tag_writer import build_tag_diff, keeps_version_title, write_tags_to_file
from tests.library2.test_metadata_consistency import (  # noqa: F401 - fixtures
    _no_cover_art_artist_name_search, library, observe,
)

INSTRUMENTAL = 'Wish Liszt (Toy Shop Madness) (Instrumental)'
PLAIN = 'Wish Liszt (Toy Shop Madness)'


def _title_row(file_title, db_title, keep=True, **db_data):
    rows = build_tag_diff({'title': file_title}, {'title': db_title, **db_data},
                          keep_version_titles=keep)
    return next(d for d in rows if d['file_key'] == 'title')


def _set_file_title(path, title):
    audio = FLAC(path)
    audio['title'] = [title]
    audio.save()


def _track_title(db, track_id=7):
    with closing(db._get_connection()) as conn:
        return conn.execute('SELECT title FROM lib2_tracks WHERE id=?', (track_id,)).fetchone()[0]


def _hand_set_title(db, title, track_id=7):
    from core.library2.metadata_overrides import set_field_override
    with closing(db._get_connection()) as conn, conn:
        set_field_override(conn, entity_type='track', entity_id=track_id, field_name='title', value=title)


# --- the rule ---------------------------------------------------------------

def test_only_a_qualifier_counts():
    assert drops_version_qualifier(INSTRUMENTAL, PLAIN)
    assert drops_version_qualifier('Song - Live at Wembley', 'song')
    assert drops_version_qualifier('Song [Acoustic Version]', 'Song')
    # a different song that shares a version word is a wrong title (M1)
    assert not drops_version_qualifier('Live Forever', 'Wonderwall')
    assert not drops_version_qualifier('Live Forever', 'Forever')
    assert not drops_version_qualifier('Song (Live)', 'Song (Acoustic)')
    # a remaster is the same recording
    assert not drops_version_qualifier('Song (Remastered 2009)', 'Song')


# --- re-tag's diff, writer and check ----------------------------------------

def test_the_diff_keeps_the_qualifier_and_says_why():
    row = _title_row(INSTRUMENTAL, PLAIN)
    assert (row['changed'], row['protected'], row.get('reason')) == (False, True, 'version_word')


def test_a_wrong_title_is_still_fixed():
    row = _title_row('Live Forever', 'Wonderwall')
    assert row['changed'] is True and 'reason' not in row


def test_the_diff_still_adds_a_qualifier_the_file_lacks():
    assert _title_row(PLAIN, INSTRUMENTAL)['changed'] is True


def test_a_hand_set_title_still_writes():
    assert _title_row(INSTRUMENTAL, PLAIN, _title_hand_set=True)['changed'] is True
    assert _title_row(INSTRUMENTAL, PLAIN, _manual_fields={'title': INSTRUMENTAL})['changed'] is True


def test_only_retag_asks_for_the_guard():
    """an import or album upgrade writing a new file still takes the
    library's title (S3)"""
    assert _title_row(INSTRUMENTAL, PLAIN, keep=False)['changed'] is True


def test_the_writer_keeps_the_qualifier_only_for_retag(library):
    _db, path, _cfg = library
    _set_file_title(path, INSTRUMENTAL)
    assert write_tags_to_file(str(path), {'title': PLAIN}, embed_cover=False,
                              keep_version_titles=True)['success'] is True
    assert FLAC(path)['title'] == [INSTRUMENTAL]
    # the album upgrade's swap passes nothing: the library title writes
    write_tags_to_file(str(path), {'title': PLAIN}, embed_cover=False)
    assert FLAC(path)['title'] == [PLAIN]


def test_a_retag_of_the_track_keeps_the_qualifier(library):
    db, path, _cfg = library
    _set_file_title(path, 'Track 7 (Instrumental)')
    retag.write_tags(db, [7], embed_cover=False, options=retag.retag_options({'fields': ['title']}))
    assert FLAC(path)['title'] == ['Track 7 (Instrumental)']


def test_a_hand_set_plain_title_is_written_by_retag(library):
    """the override table is read directly: a hand-set title equal to the
    catalogue's carries no _manual_fields entry, and still wins"""
    db, path, _cfg = library
    _set_file_title(path, 'Track 7 (Instrumental)')
    _hand_set_title(db, 'Track 7')
    retag.write_tags(db, [7], embed_cover=False, options=retag.retag_options({'fields': ['title']}))
    assert FLAC(path)['title'] == ['Track 7']


def test_the_preview_lists_the_kept_title(library):
    db, path, _cfg = library
    _set_file_title(path, 'Track 7 (Instrumental)')
    with closing(db._get_connection()) as conn:
        contexts = retag.track_contexts(conn, [7], lyrics=False)
    entry = retag.tag_preview(contexts)[0]
    assert [(d['file_key'], d['reason']) for d in entry['kept']] == [('title', 'version_word')]
    assert not [d for d in entry['diff'] if d['file_key'] == 'title']


def test_the_check_calls_it_a_difference_not_a_fault(library):
    db, path, cfg = library
    with closing(db._get_connection()) as conn:
        checks = validate_tags(conn, 1, {'title': 'Track 7 (Instrumental)'}, cfg)['checks']
        assert checks['title'] == 'differs'
        assert validate_tags(conn, 1, {'title': 'Live Forever'}, cfg)['checks']['title'] == 'mismatch'


def test_an_applied_strip_finding_verifies_done(library):
    from core.library2.validation import finding_verified
    db, path, cfg = library
    snapshot = {'title': 'Track 7 (Instrumental)'}
    with closing(db._get_connection()) as conn:
        validation = validate_tags(conn, 1, snapshot, cfg)
        assert json.loads(json.dumps(validation['checks']))['title'] == 'differs'
        row = {'tags_json': json.dumps({**snapshot, '_validation': validation})}
        finding = {'finding_type': 'library_retag', 'details': {'required_fields': ['title']}}
        assert finding_verified(conn, finding, [row]) is True


# --- the heal: the scan gives the row its file's qualifier back -------------

def _renamed_by_a_retag(db, *, provider_title='Track 7', verified='verified', spotify='sp7'):
    """the story a heal trusts: a provider id on the row, the provider's
    stored tracklist calling the slot "Track 7", and a verified file"""
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_tracks SET spotify_id=? WHERE id=7", (spotify,))
        conn.execute("UPDATE lib2_track_files SET verification_status=? WHERE id=1", (verified,))
        conn.execute("UPDATE lib2_albums SET tracklist_json=? WHERE id=1", (json.dumps(
            [{'title': provider_title, 'track_number': 7, 'disc_number': 1}]),))


def _heals(db):
    from core.library2.title_heals import list_title_heals
    with closing(db._get_connection()) as conn:
        return [(h['old_title'], h['new_title'], bool(h['undone_at'])) for h in list_title_heals(conn)]


def test_the_scan_heals_a_renamed_title_and_records_it(library):
    db, path, _cfg = library
    _renamed_by_a_retag(db)
    _set_file_title(path, 'Track 7 (Instrumental)')
    row = observe(library)
    assert _track_title(db) == 'Track 7 (Instrumental)'
    assert json.loads(row['tags_json'])['_validation']['checks']['title'] == 'correct'
    assert _heals(db) == [('Track 7', 'Track 7 (Instrumental)', False)]


def test_the_list_of_heals_is_for_an_admin(library):
    from flask import Flask
    from api.library_v2 import register_library_v2_routes
    db, path, cfg = library
    _renamed_by_a_retag(db)
    _set_file_title(path, 'Track 7 (Instrumental)')
    observe(library)
    profile = {'id': 7}
    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: db, config_get=cfg.get,
                               config_manager=cfg, profile_id_getter=lambda: profile['id'])
    client = app.test_client()
    refused = client.get('/api/library/v2/title-heals')
    assert refused.status_code == 403
    assert 'heals' not in (refused.get_json() or {})
    profile['id'] = 1
    listed = client.get('/api/library/v2/title-heals')
    assert listed.status_code == 200
    assert [h['new_title'] for h in listed.get_json()['heals']] == ['Track 7 (Instrumental)']


def test_a_heal_shows_in_the_history_and_undoes_for_good(library):
    from core.library2.history_feed import scoped_history
    from core.library2.title_heals import undo_title_heal
    db, path, _cfg = library
    _renamed_by_a_retag(db)
    _set_file_title(path, 'Track 7 (Instrumental)')
    observe(library)
    with closing(db._get_connection()) as conn, conn:
        event = next(e for e in scoped_history(conn, scope='track', entity_id=7)
                     if e['event_type'] == 'title_healed')
        assert event['detail'] == 'Track 7 \u2192 Track 7 (Instrumental)'
        assert undo_title_heal(conn, event['heal_id'])['success'] is True
    assert _track_title(db) == 'Track 7'
    observe(library)  # the next scan holds the undo
    assert _track_title(db) == 'Track 7'
    assert _heals(db) == [('Track 7', 'Track 7 (Instrumental)', True)]


def test_a_live_album_track_with_no_retag_history_is_not_renamed(library):
    """an enriched live album passes every other gate: a provider id, a stored
    tracklist calling the slot "Track 7", a verified file "Track 7 - Live".
    the album says live (title, type or secondary type), so the file's word
    is the album's context and the row stays"""
    db, path, _cfg = library
    _renamed_by_a_retag(db)
    _set_file_title(path, 'Track 7 - Live')
    with closing(db._get_connection()) as conn:
        studio = tuple(conn.execute("SELECT title, album_type FROM lib2_albums WHERE id=1").fetchone())
    for album in ({'title': 'Live at Wembley'}, {'album_type': 'live'},
                  {'secondary_types': '["Live"]'}, {'title': 'MTV Unplugged'}):
        with closing(db._get_connection()) as conn, conn:
            conn.execute("UPDATE lib2_albums SET title=?, album_type=?, secondary_types=? WHERE id=1",
                         (album.get('title', studio[0]), album.get('album_type', studio[1]),
                          album.get('secondary_types', '[]')))
        observe(library)
        assert _track_title(db) == 'Track 7', album
        assert _heals(db) == [], album
    # the same file on the studio album is the story a heal is for
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET title=?, album_type=?, secondary_types='[]' WHERE id=1",
                     studio)
    observe(library)
    assert _track_title(db) == 'Track 7 - Live'


def test_each_part_of_the_story_is_needed(library):
    db, path, _cfg = library
    _set_file_title(path, 'Track 7 (Instrumental)')
    for broken in ({'verified': 'unverified'}, {'verified': None}, {'spotify': None},
                   {'provider_title': 'Track 7 (Instrumental)'}, {'provider_title': 'Another Song'}):
        _renamed_by_a_retag(db, **broken)
        observe(library)
        assert _track_title(db) == 'Track 7', broken
    _renamed_by_a_retag(db, verified='human_verified')
    observe(library)
    assert _track_title(db) == 'Track 7 (Instrumental)'


def test_the_scan_leaves_a_wrong_title_and_a_hand_set_one(library):
    db, path, _cfg = library
    _renamed_by_a_retag(db)
    _set_file_title(path, 'Live Forever')
    observe(library)
    assert _track_title(db) == 'Track 7'
    _set_file_title(path, 'Track 7 (Instrumental)')
    _hand_set_title(db, 'Track 7 (Radio)')
    observe(library)
    assert _track_title(db) == 'Track 7'


def test_an_own_library_file_never_renames_the_shared_title(library):
    db, path, _cfg = library
    _renamed_by_a_retag(db)
    _set_file_title(path, 'Track 7 (Instrumental)')
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_track_files SET owner_profile_id=2 WHERE id=1")
    observe(library)
    assert _track_title(db) == 'Track 7'


def test_a_second_file_that_is_not_the_primary_never_heals(library):
    db, path, _cfg = library
    _renamed_by_a_retag(db)
    _set_file_title(path, 'Track 7 (Instrumental)')
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_track_files SET is_primary=0 WHERE id=1")
        conn.execute("INSERT INTO lib2_track_files(id,track_id,path,format,is_primary) VALUES(2,7,?,'flac',1)",
                     (str(path) + '.other.flac',))
    observe(library)
    assert _track_title(db) == 'Track 7'


def test_a_heal_that_cannot_read_never_breaks_the_scan():
    """the heal's own read sits inside its guard: a database without the
    tables answers "no heal", the tag cache write goes on"""
    import sqlite3
    from core.library2.title_heals import heal_version_title
    assert heal_version_title(sqlite3.connect(':memory:'), 1, 'Track 7 (Instrumental)') is False


def test_a_title_taken_back_is_not_healed_again(library):
    """whoever took it back, and wherever: the file still has the wrong name"""
    from core.library2 import field_history
    db, path, _cfg = library
    _renamed_by_a_retag(db)
    _set_file_title(path, 'Track 7 (Instrumental)')
    observe(library)
    assert _track_title(db) == 'Track 7 (Instrumental)'
    with closing(db._get_connection()) as conn, conn:
        field_history.revert(conn, entity=('track', 7), fields=['title'])
    observe(library)
    assert _track_title(db) == 'Track 7'


def test_an_old_strip_finding_settles(library):
    db, path, cfg = library
    _set_file_title(path, 'Track 7 (Instrumental)')
    observe(library)
    with closing(db._get_connection()) as conn, conn:
        conn.execute('DELETE FROM repair_findings')
        payload = {'validation': {'file_id': 1, 'track_id': 7, 'album_id': 1,
                                  'checks': {'title': 'mismatch'}, 'source': 'scan'}}
        conn.execute(
            "INSERT INTO repair_findings(job_id,finding_type,severity,entity_type,entity_id,file_path,"
            "title,description,details_json) VALUES('library_retag','library_retag','info','track',"
            "'lib2:7',?,'Metadata issues','x',?)", (str(path), json.dumps(payload)))
    assert settle_scan_findings(db, cfg)['closed'] == 1


def _wanted_instrumental(db, *, shares_recording):
    """the playlist's instrumental: a wanted, fileless track. on the owned
    track's recording (a hard id) or on its own"""
    from core.library2.wanted import ensure_wanted_schema
    with closing(db._get_connection()) as conn, conn:
        ensure_wanted_schema(conn.cursor())
        conn.execute("INSERT INTO lib2_albums(id,primary_artist_id,title) VALUES(2,1,'Playlist Single')")
        conn.execute("INSERT INTO lib2_tracks(id,album_id,title,track_number,disc_number,monitored)"
                     " VALUES(20,2,'Track 7 (Instrumental)',1,1,1)")
        conn.execute("INSERT INTO lib2_release_editions(id,release_group_id,track_count,disc_count) VALUES(2,2,1,1)")
        if not shares_recording:
            conn.execute("INSERT INTO lib2_recordings(id,title) VALUES(20,'Track 7 (Instrumental)')")
        conn.execute("INSERT INTO lib2_release_tracks(release_edition_id,recording_id,track_id,track_number,"
                     "disc_number) VALUES(2,?,20,1,1)", (7 if shares_recording else 20,))
        conn.execute("INSERT INTO lib2_wanted_tracks(profile_id,track_id,wanted,reason,projection_version)"
                     " VALUES(1,20,1,'track',2)")


def _missing(db):
    from core.library2.wanted_views import list_missing
    with closing(db._get_connection()) as conn:
        return [r['track_id'] for r in list_missing(conn)[0]]


def test_the_wanted_row_clears_after_the_heal(library):
    """end to end: owned matches on the recording AND the title, so the
    instrumental stays in Missing while the owned row says "Track 7"; the
    scan heals the row and Missing lets it go"""
    db, path, _cfg = library
    _wanted_instrumental(db, shares_recording=True)
    _renamed_by_a_retag(db)
    _set_file_title(path, 'Track 7 (Instrumental)')
    assert _missing(db) == [20]
    observe(library)
    assert _missing(db) == []


def test_a_wanted_row_on_another_recording_stays_listed(library):
    """no shared hard id, no link: the heal fixes the owned title and the
    wanted row stays. the user removes or unmonitors it (the reply says so)"""
    db, path, _cfg = library
    _wanted_instrumental(db, shares_recording=False)
    _renamed_by_a_retag(db)
    _set_file_title(path, 'Track 7 (Instrumental)')
    observe(library)
    assert _track_title(db) == 'Track 7 (Instrumental)'
    assert _missing(db) == [20]


# --- the writers that put the plain title on the row ------------------------

def test_a_full_retag_keeps_the_rows_qualifier(library):
    from types import SimpleNamespace
    from core.library2.native_enrich import _apply_descriptive_metadata
    db, _path, _cfg = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_tracks SET title='Track 7 (Instrumental)' WHERE id=7")
        _apply_descriptive_metadata(conn, 'track', 7, SimpleNamespace(title='Track 7'))
        _apply_descriptive_metadata(conn, 'track', 8, SimpleNamespace(title='Wonderwall'))
    assert _track_title(db) == 'Track 7 (Instrumental)'
    assert _track_title(db, 8) == 'Wonderwall'


def test_the_media_server_sync_keeps_the_rows_qualifier(library):
    from core.library2.media_server_sync import upsert_track
    db, path, _cfg = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_tracks SET title='Track 7 (Instrumental)' WHERE id=7")
        conn.execute("UPDATE lib2_track_files SET file_state='active' WHERE id=1")
        tid = upsert_track(conn.cursor(), server_source='plex', server_id='p7', album_id=1, artist_id=1,
                           title='Track 7', track_number=7, file_path=str(path), allow_create=True)
    assert tid == 7
    assert _track_title(db) == 'Track 7 (Instrumental)'


def test_make_it_perfect_keeps_the_files_qualifier(library):
    """from the scan's stored snapshot, not a fresh read: the snapshot says
    "(Instrumental)" while the file on disk was since changed"""
    from core.metadata.make_perfect import _build_track_desired_fields
    db, path, _cfg = library
    _set_file_title(path, 'Track 7 (Instrumental)')
    stored = observe(library)['tags_json']
    _set_file_title(path, 'Track 7')
    row = {'track_id': 7, 'title': 'Track 7', 'file_id': 1, 'tags_json': stored}
    with closing(db._get_connection()) as conn:
        assert 'title' not in _build_track_desired_fields(conn, row, str(path))
        assert _build_track_desired_fields(conn, {**row, 'file_id': None}, str(path))['title'] == 'Track 7'
    _hand_set_title(db, 'Track 7')
    with closing(db._get_connection()) as conn:
        assert _build_track_desired_fields(conn, row, str(path))['title'] == 'Track 7'


def test_a_wish_with_no_album_is_a_single(library):
    """the import files an album-less download as a single named after it;
    the wish was an "album" of one"""
    from core.library2.materialize import materialize_from_spotify_track
    db, _path, _cfg = library
    with closing(db._get_connection()) as conn, conn:
        result = materialize_from_spotify_track(conn, {
            'id': 'sp-wish', 'name': PLAIN, 'track_number': 16,
            'artists': [{'name': 'Artist'}]})
        album = conn.execute('SELECT title, album_type, album_type_known FROM lib2_albums WHERE id=?',
                             (result['album_id'],)).fetchone()
        named = materialize_from_spotify_track(conn, {
            'id': 'sp-two', 'name': 'Other', 'artists': [{'name': 'Artist'}],
            'album': {'name': 'A Record'}})
        named_type = conn.execute('SELECT album_type FROM lib2_albums WHERE id=?',
                                  (named['album_id'],)).fetchone()[0]
        said = materialize_from_spotify_track(conn, {
            'id': 'sp-three', 'name': 'Third', 'artists': [{'name': 'Artist'}],
            'album': {'name': 'Third', 'album_type': 'single'}})
        said_single = conn.execute('SELECT album_type, album_type_known FROM lib2_albums WHERE id=?',
                                   (said['album_id'],)).fetchone()
    # the invented single is a guess a provider may still correct; a provider's
    # own "single" is its word
    assert tuple(album) == (PLAIN, 'single', 0)
    assert named_type == 'album'
    assert tuple(said_single) == ('single', 1)


def test_keeps_version_title_is_the_narrow_rule():
    assert keeps_version_title(INSTRUMENTAL, PLAIN)
    assert not keeps_version_title('Live Forever', 'Wonderwall')
