"""#2566: On Repeat, Repeat Rewind, the blends, the mood mixes and each
Because You Listen To shelf are SoulSync Discovery kinds, so a music app gets
them as playlists that renew. each reads exactly what Discover shows."""

import pytest

from core.personalized import generators  # noqa: F401 - registers every kind
from core.personalized.generators import discover_shelves as DS
from core.personalized.specs import get_registry
from core.personalized.types import PlaylistConfig

DEPS = {'database': object(), 'get_current_profile_id': lambda: 2}
CFG = PlaylistConfig(limit=50)


def _song(name, artist='Artist'):
    return {'name': name, 'artists': [{'name': artist}],
            'album': {'name': 'Album', 'images': [{'url': '/c.jpg'}]},
            'duration_ms': 200000, 'owned': True}


@pytest.fixture
def for_you(monkeypatch):
    import core.personalized.for_you as FY
    seen = []
    monkeypatch.setattr(FY, 'build_for_you', lambda db, pid, moments: seen.append(pid) or {'mixes': [
        {'key': 'on_repeat', 'name': 'On Repeat', 'tracks': [_song('A'), _song('B')]},
        {'key': 'blend_4', 'name': 'Ana + Sam', 'tracks': [_song('C')]},
    ]})
    return seen


def test_the_kinds_are_listed_for_soulsync_discovery():
    kinds = get_registry().kinds()
    for kind in ('for_you', 'mood_mix', 'because_you_listen'):
        assert kind in kinds
    # the picker's group headings: the first two are all variant
    from core.personalized.api import list_kinds
    fams = {k['kind']: k['family'] for k in list_kinds()['kinds']}
    assert fams['for_you'] == 'For You' and fams['mood_mix'] == 'Moods'
    assert fams['because_you_listen'] is None


def test_on_repeat_and_blends_read_discovers_own_cards(for_you):
    tracks = DS.generate_for_you(DEPS, 'on_repeat', CFG)
    assert [t.track_name for t in tracks] == ['A', 'B']
    assert tracks[0].artist_name == 'Artist' and tracks[0].album_cover_url == '/c.jpg'
    assert for_you == [2]   # the playlist's profile, not someone else's
    assert DS.for_you_variants(DEPS) == ['on_repeat', 'blend_4']
    spec = get_registry().get('for_you')
    assert spec.display_name('on_repeat') == 'On Repeat'
    assert spec.display_name('blend_4') == 'Ana + Sam'


def test_a_blend_that_stopped_sharing_is_empty(for_you):
    assert DS.generate_for_you(DEPS, 'blend_9', CFG) == []
    with pytest.raises(ValueError):
        DS.generate_for_you(DEPS, 'flow', CFG)


def test_moods(monkeypatch):
    import core.discovery.moods as M
    monkeypatch.setattr(M, 'get_or_build_mood_mixes', lambda db, pid: {'mixes': [
        {'key': 'mood_chill', 'name': 'Chill', 'tracks': [_song('Slow')]}]})
    assert [t.track_name for t in DS.generate_mood(DEPS, 'chill', CFG)] == ['Slow']
    assert DS.generate_mood(DEPS, 'focus', CFG) == []   # too few tagged songs today
    assert DS.mood_variants(DEPS) == [m['key'] for m in M.MOODS]
    assert get_registry().get('mood_mix').display_name('chill') == 'Chill Mix'
    with pytest.raises(ValueError):
        DS.generate_mood(DEPS, 'angry', CFG)


def test_because_you_listen_to_one_playlist_per_artist(monkeypatch):
    import core.discovery.bylt_store as B
    monkeypatch.setattr(B, 'read_generation', lambda db, profile_id: {'sections': [
        {'seed_key': 'deezer:27', 'seed_name': 'Daft Punk', 'tracks': [
            {'track_id': 'dz1', 'track_name': 'One', 'artist_name': 'Justice',
             'deezer_track_id': 'dz1', 'source': 'deezer', 'duration_ms': 1000},
            {'track_id': '', 'track_name': 'No id'}]},
        {'seed_key': 'name:air', 'seed_name': 'Air', 'tracks': []},
    ]})
    assert DS.bylt_variants(DEPS) == ['deezer:27', 'name:air']
    tracks = DS.generate_bylt(DEPS, 'deezer:27', CFG)
    assert [(t.track_name, t.deezer_track_id) for t in tracks] == [('One', 'dz1')]
    assert DS.generate_bylt(DEPS, 'deezer:99', CFG) == []   # rotated off
    spec = get_registry().get('because_you_listen')
    assert spec.display_name('deezer:27') == 'Because You Listen To Daft Punk'
    assert DS.bylt_label('name:boards of canada') == 'Boards Of Canada'
