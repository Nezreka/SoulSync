"""A wishlist track's failed attempt is counted when its task fails, not only
when the whole batch ends (a restart mid-batch lost them)."""

from core.downloads import lifecycle as lc
from core.downloads import wishlist_failed as wf


def _info(track_id='sp1'):
    return {'track_name': 'Song', 'track_data': {'id': track_id, 'name': 'Song'},
            'failure_reason': 'No matching track found'}


def test_a_wishlist_batch_failure_is_stamped_right_away(monkeypatch):
    calls = []
    import core.wishlist.processing as wp
    import core.wishlist.service as ws
    monkeypatch.setattr(ws, 'get_wishlist_service', lambda: 'svc')
    monkeypatch.setattr(wp, 'record_failed_attempt',
                        lambda svc, data, reason, pid, **k: calls.append((svc, data['id'], reason, pid)))
    info = _info()
    ran = []
    assert lc.stamp_wishlist_failure_now({'playlist_id': 'wishlist', 'profile_id': 2}, info,
                                         start=lambda fn: (ran.append(1), fn()))
    assert info['attempt_stamped'] is True
    assert calls == [('svc', 'sp1', 'No matching track found', 2)]


def test_other_batches_keep_the_batch_end_stamp():
    for batch in ({'playlist_id': 'abc'}, {'playlist_id': 'wishlist', 'requeue_failed_to_wishlist': False}):
        info = _info()
        assert not lc.stamp_wishlist_failure_now(batch, info, start=lambda fn: fn())
        assert 'attempt_stamped' not in info


def test_the_batch_end_does_not_count_a_stamped_track_twice(monkeypatch):
    stamped = []
    monkeypatch.setattr(wf, '_record_failed_attempt',
                        lambda svc, data, reason, pid: stamped.append(data.get('id')))
    monkeypatch.setattr(wf, '_resolve_failed_track_requeue_provenance',
                        lambda batch, data, batch_context=None: ('wishlist', {}))

    class Svc:
        def add_failed_track_from_modal(self, **kw):
            return {'created': False, 'status': 'skipped', 'reason': 'duplicate'}

    early, late = _info('a'), _info('b')
    early['attempt_stamped'] = True
    wf.add_failed_tracks_to_wishlist({'playlist_id': 'wishlist', 'profile_id': 1},
                                     [early, late], Svc())
    assert stamped == ['b']


def test_past_the_add_cap_a_stamped_track_is_not_counted_again(monkeypatch):
    stamped = []
    monkeypatch.setattr(wf, '_record_failed_attempt',
                        lambda svc, data, reason, pid: stamped.append(data.get('id')))
    monkeypatch.setattr(wf, '_resolve_failed_track_requeue_provenance',
                        lambda batch, data, batch_context=None: ('wishlist', {}))

    class Svc:
        def add_failed_track_from_modal(self, **kw):
            return {'created': False, 'status': 'skipped', 'reason': 'duplicate'}

    tracks = [_info(f't{i}') for i in range(52)]
    tracks[50]['attempt_stamped'] = True
    wf.add_failed_tracks_to_wishlist({'playlist_id': 'wishlist', 'profile_id': 1}, tracks, Svc())
    assert 't50' not in stamped and 't51' in stamped and len(stamped) == 51
