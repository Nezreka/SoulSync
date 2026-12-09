"""#2506: a curated mirror keeps your arrangement through a refresh."""
from core.playlists.curated import merge_refresh


def S(*names):
    return [{'source_track_id': n, 'track_name': n, 'artist_name': 'a'} for n in names]


def M(name):
    return {'track_name': name, 'artist_name': 'me', 'origin': 'manual', 'source_track_id': 'man-' + name}


def names(rows):
    return [r['track_name'] for r in rows]


def stored(*rows):
    out = []
    for r in rows:
        out.append(r if isinstance(r, dict) else dict(S(r)[0], origin='source'))
    return out


def test_the_issue_example_keeps_x_and_y_through_refreshes():
    current = stored('A', 'B', 'C', M('X'), 'D', 'E', M('Y'))
    out = merge_refresh(current, S('A', 'B', 'C', 'D', 'E'))
    assert names(out) == ['A', 'B', 'C', 'X', 'D', 'E', 'Y']
    assert names(merge_refresh(out, S('A', 'B', 'C', 'D', 'E'))) == names(out)


def test_a_new_source_song_goes_after_its_source_neighbour_and_your_rows():
    current = stored('A', 'C', M('X'), 'E')
    out = merge_refresh(current, S('A', 'B', 'C', 'D', 'E'))
    assert names(out) == ['A', 'B', 'C', 'X', 'D', 'E']


def test_your_order_wins_over_the_source_order():
    current = stored('C', 'A', 'B')
    assert names(merge_refresh(current, S('A', 'B', 'C'))) == ['C', 'A', 'B']


def test_a_dropped_source_song_goes_unless_kept():
    current = stored('A', 'B', 'C')
    assert names(merge_refresh(current, S('A', 'C'))) == ['A', 'C']
    kept = merge_refresh(current, S('A', 'C'), keep_removed=True)
    assert names(kept) == ['A', 'B', 'C']
    assert [r['origin'] for r in kept] == ['source', 'kept', 'source']


def test_a_kept_song_the_source_brings_back_is_a_source_song_again():
    current = stored('A', dict(S('B')[0], origin='kept'), 'C')
    out = merge_refresh(current, S('A', 'B', 'C'), keep_removed=True)
    assert [r['origin'] for r in out] == ['source', 'source', 'source']


def test_a_song_you_removed_stays_gone():
    current = stored('A', 'C')
    out = merge_refresh(current, S('A', 'B', 'C'), hidden=['B'])
    assert names(out) == ['A', 'C']


def test_a_song_new_at_the_top_goes_before_the_first_source_song():
    current = stored(M('X'), 'A', 'B')
    assert names(merge_refresh(current, S('Z', 'A', 'B'))) == ['X', 'Z', 'A', 'B']


def test_repeats_are_counted():
    current = stored('A', 'A', 'B')
    assert names(merge_refresh(current, S('A', 'B'))) == ['A', 'B']
    assert names(merge_refresh(stored('A', 'B'), S('A', 'B', 'A'))) == ['A', 'B', 'A']


def test_fresh_source_data_lands_but_the_date_added_stays():
    current = [dict(S('A')[0], origin='source', added_at='2026-01-01 00:00:00', album_name='old')]
    fresh = [dict(S('A')[0], album_name='new')]
    out = merge_refresh(current, fresh)
    assert out[0]['album_name'] == 'new' and out[0]['added_at'] == '2026-01-01 00:00:00'


def test_an_empty_mirror_takes_the_source_as_is():
    assert names(merge_refresh([], S('A', 'B'))) == ['A', 'B']
