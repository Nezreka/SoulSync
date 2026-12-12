"""#2506 end to end on a real database: a curated mirror keeps the songs
you put in, where you put them, through its source's refreshes; a plain
mirror is untouched."""
import pytest

from core.playlists import user_playlists as up
from database.music_database import MusicDatabase


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "curated.db"))


def src(*names):
    return [{'track_name': n, 'artist_name': 'Band', 'album_name': '', 'source_track_id': 'am:' + n}
            for n in names]


def mirror(db, *names):
    return db.mirror_playlist('apple_music', 'pl.1', 'Mine', src(*names), profile_id=1)


def rows(db, pid):
    return [(r['track_name'], r.get('origin')) for r in db.get_mirrored_playlist_tracks(pid)]


def names(db, pid):
    return [n for n, _o in rows(db, pid)]


def curate(db, pid, **kw):
    assert db.update_mirrored_playlist_preferences(pid, profile_id=1, curated=True, **kw) == 'ok'
    return db.get_mirrored_playlist(pid)


def test_the_issue_example(db):
    pid = mirror(db, 'A', 'B', 'C', 'D', 'E')
    pl = curate(db, pid)
    up.add_tracks(db, pl, [{'track_name': 'X', 'artist_name': 'Local'}], at=4)       # after C
    up.add_tracks(db, pl, [{'track_name': 'Y', 'artist_name': 'Gone'}])              # a placeholder, at the end
    assert names(db, pid) == ['A', 'B', 'C', 'X', 'D', 'E', 'Y']
    for _ in range(2):
        mirror(db, 'A', 'B', 'C', 'D', 'E')
    assert rows(db, pid) == [('A', None), ('B', None), ('C', None), ('X', 'manual'),
                             ('D', None), ('E', None), ('Y', 'manual')]
    mirror(db, 'A', 'B', 'C', 'C2', 'D', 'E')                                      # the source adds one
    assert names(db, pid) == ['A', 'B', 'C', 'X', 'C2', 'D', 'E', 'Y']
    assert db.get_mirrored_playlist(pid)['track_count'] == 8


def test_a_placeholder_gets_an_id_so_it_can_be_matched(db):
    pid = mirror(db, 'A')
    up.add_tracks(db, curate(db, pid), [{'track_name': 'Y', 'artist_name': 'Gone'}])
    y = db.get_mirrored_playlist_tracks(pid)[-1]
    assert y['source_track_id'], "identify and the manual match key on source_track_id"


def test_your_order_survives_a_refresh(db):
    pid = mirror(db, 'A', 'B', 'C')
    up.reorder_tracks(db, curate(db, pid), [3, 1, 2])
    mirror(db, 'A', 'B', 'C')
    assert names(db, pid) == ['C', 'A', 'B']


def test_a_removed_source_song_stays_out_and_keep_removed_keeps_dropped_ones(db):
    pid = mirror(db, 'A', 'B', 'C')
    pl = curate(db, pid, keep_removed=True)
    up.remove_track(db, pl, 2)                     # you take B out
    mirror(db, 'A', 'B', 'C')
    assert names(db, pid) == ['A', 'C']
    mirror(db, 'A')                                # the source drops C: kept
    assert rows(db, pid) == [('A', None), ('C', 'kept')]


def test_a_plain_mirror_is_its_source(db):
    pid = mirror(db, 'A', 'B', 'C')
    mirror(db, 'C', 'B')
    assert names(db, pid) == ['C', 'B']
    # its songs aren't edited here until it's curated
    assert not up.is_editable(db.get_mirrored_playlist(pid))


def test_turning_curation_off_hands_the_list_back_to_the_source(db):
    pid = mirror(db, 'A', 'B')
    pl = curate(db, pid)
    up.add_tracks(db, pl, [{'track_name': 'X', 'artist_name': 'Local'}], at=1)
    db.update_mirrored_playlist_preferences(pid, profile_id=1, curated=False)
    mirror(db, 'A', 'B')
    assert names(db, pid) == ['A', 'B']


def test_an_own_playlist_still_edits_as_before(db):
    pid = up.create_playlist(db, 1, 'Mine')
    pl = db.get_mirrored_playlist(pid)
    up.add_tracks(db, pl, [{'track_name': 'A', 'artist_name': 'x'}, {'track_name': 'B', 'artist_name': 'x'}])
    up.add_tracks(db, db.get_mirrored_playlist(pid), [{'track_name': 'C', 'artist_name': 'x'}], at=2)
    assert rows(db, pid) == [('A', None), ('C', None), ('B', None)]
    assert db.get_mirrored_playlist(pid)['source'] == 'soulsync'


def test_an_id_less_source_matches_its_own_rows(db):
    """a file import or an itunes song has no id: it's stored under a file:
    id, and a refresh must find it there, not add it again (the review
    reproduced [A, B, A kept, B kept, X] after one refresh)"""
    def idless(*n):
        return [{'track_name': x, 'artist_name': 'Band', 'album_name': ''} for x in n]

    pid = db.mirror_playlist('file', 'list.m3u', 'Import', idless('A', 'B'), profile_id=1)
    pl = curate(db, pid, keep_removed=True)
    up.add_tracks(db, pl, [{'track_name': 'X', 'artist_name': 'Local'}])
    for _ in range(3):
        db.mirror_playlist('file', 'list.m3u', 'Import', idless('A', 'B'), profile_id=1)
    assert rows(db, pid) == [('A', None), ('B', None), ('X', 'manual')]
    up.remove_track(db, db.get_mirrored_playlist(pid), 1)          # take A out
    db.mirror_playlist('file', 'list.m3u', 'Import', idless('A', 'B'), profile_id=1)
    assert names(db, pid) == ['B', 'X']


def test_a_rejected_preference_saves_none_of_it(db):
    """curation goes in the same statement as the rest: a bad quality
    profile in the same request leaves it off"""
    pid = mirror(db, 'A')
    out = db.update_mirrored_playlist_preferences(pid, profile_id=1, curated=True, quality_profile_id=99999)
    assert out == 'unknown_quality_profile'
    assert not db.get_mirrored_playlist(pid)['curated']


def test_handing_it_back_forgets_what_you_removed(db):
    pid = mirror(db, 'A', 'B')
    up.remove_track(db, curate(db, pid), 1)
    assert db.get_mirrored_playlist(pid)['curated_hidden']
    db.update_mirrored_playlist_preferences(pid, profile_id=1, curated=False)
    assert db.get_mirrored_playlist(pid)['curated_hidden'] is None


def test_an_edit_keeps_the_mirrors_owner(db):
    pid = db.mirror_playlist('apple_music', 'pl.1', 'Mine', src('A'), profile_id=1, owner='Apple Music')
    up.add_tracks(db, curate(db, pid), [{'track_name': 'X', 'artist_name': 'Local'}])
    assert db.get_mirrored_playlist(pid)['owner'] == 'Apple Music'


def test_a_copy_starts_plain(db):
    """where a curated row came from belongs to that playlist: a copy into
    My Playlists or a request list carries no origin"""
    pid = mirror(db, 'A')
    up.add_tracks(db, curate(db, pid), [{'track_name': 'X', 'artist_name': 'Local'}])
    copied = up.copy_mirror(db, db.get_mirrored_playlist(pid), 1)
    new_id = copied.get('id') or copied.get('playlist_id')
    assert [o for _n, o in rows(db, new_id)] == [None, None]
    req = db.copy_to_request_list(pid, profile_id=1)
    assert [o for _n, o in rows(db, req)] == [None, None]
