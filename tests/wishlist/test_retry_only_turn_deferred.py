"""an automatic wishlist turn holding nothing but retries gives way to the
other category while that one still has never-tried tracks, at most a few
turns in a row; otherwise the albums/singles alternation is unchanged."""

import inspect

import core.wishlist.processing as wp


def _cat(tracks, category):
    picked = [t for t in tracks if t['cat'] == category]
    return picked, len(picked)


def _t(cat, retries):
    return {'cat': cat, 'retry_count': retries}


def _pick(stored, tracks, deferred):
    return wp.pick_wishlist_turn(stored, tracks, deferred=deferred, limit=3,
                                 category_filter=_cat)


def test_retry_only_singles_give_way_to_fresh_albums_then_play():
    tracks = [_t('singles', 2), _t('singles', 1), _t('albums', 0), _t('albums', 3)]
    deferred = {}
    # three singles turns in a row go to the albums...
    assert [_pick('singles', tracks, deferred) for _ in range(3)] == ['albums'] * 3
    # ...the fourth plays the retries, and the count starts again
    assert _pick('singles', tracks, deferred) == 'singles'
    assert _pick('singles', tracks, deferred) == 'albums'


def test_the_alternation_is_kept_when_there_is_something_new_or_nothing_new_anywhere():
    deferred = {}
    # a single never tried: singles play
    assert _pick('singles', [_t('singles', 0), _t('singles', 4), _t('albums', 0)], deferred) == 'singles'
    # both categories only retries: plain alternation
    assert _pick('singles', [_t('singles', 2), _t('albums', 1)], deferred) == 'singles'
    # an empty category is left to the existing empty-category branch
    assert _pick('singles', [_t('albums', 0)], deferred) == 'singles'
    # albums only retries, fresh singles waiting: symmetric
    assert _pick('albums', [_t('albums', 2), _t('singles', 0)], deferred) == 'singles'
    # scoped playlist runs are never touched
    assert _pick('playlist', [_t('singles', 3), _t('albums', 0)], deferred) == 'playlist'


def test_only_the_scheduled_unscoped_cycle_uses_it():
    src = inspect.getsource(wp.process_wishlist_automatically)
    assert "if not scoped and not fixed_category and _backoff:" in src
    assert "pick_wishlist_turn(" in src
    assert "turn_candidates(wishlist_tracks, automation_id, release_filter))" in src


def test_release_types_the_run_skips_dont_count_as_never_tried(monkeypatch):
    # fresh albums that are all compilations the run skips (#2685) would take
    # the singles turn and then play nothing
    from core.wishlist import release_filter as rf
    monkeypatch.setattr(rf, 'rules_for', lambda cfg, override=None: {'skip': 'compilation'})
    monkeypatch.setattr(rf, 'split', lambda tracks, rules: (
        [t for t in tracks if not t.get('comp')], {'compilation': 1}))
    tracks = [_t('singles', 2), {**_t('albums', 0), 'comp': True}]
    # a run without an automation searches everything, as before
    assert wp.turn_candidates(tracks, None) == tracks
    assert _pick('singles', wp.turn_candidates(tracks, 'auto-1'), {}) == 'singles'


# -- a turn mixing never-tried tracks with retries plays the new ones ---------

def _hold(cat, tracks, held, cap=20):
    return wp.hold_retries_behind_fresh(cat, tracks, held=held, limit=3, cap=cap)


def test_one_new_single_does_not_drag_its_retries_along():
    tracks = [_t('singles', 0)] + [_t('singles', 2) for _ in range(100)]
    held = {}
    for _ in range(3):
        assert len(_hold('singles', tracks, held)) == 21
    # the fourth turn plays everything, and the count starts again
    assert _hold('singles', tracks, held) == tracks
    assert len(_hold('singles', tracks, held)) == 21


def test_a_held_turn_still_plays_its_least_tried_retries():
    """one new album track played alone, then half an hour idle, with 1,047
    retries waiting"""
    tracks = ([_t('albums', 3) for _ in range(50)] + [_t('albums', 0)]
              + [_t('albums', 1) for _ in range(30)])
    played = _hold('albums', tracks, {})
    assert [t['retry_count'] for t in played] == [0] + [1] * 20
    # few retries: nothing to hold
    few = [_t('albums', 0)] + [_t('albums', 2) for _ in range(20)]
    assert _hold('albums', few, {}) == few


def test_a_turn_of_only_new_or_only_retries_is_played_whole():
    held = {}
    new = [_t('albums', 0), _t('albums', 0)]
    old = [_t('albums', 1), _t('albums', 4)]
    assert _hold('albums', new, held) == new
    assert _hold('albums', old, held) == old
    assert _hold('albums', [], held) == []


def test_only_the_scheduled_unscoped_cycle_holds_retries():
    src = inspect.getsource(wp.process_wishlist_automatically)
    assert "hold_retries_behind_fresh(current_cycle, filtered_tracks)" in src
    i = src.index("hold_retries_behind_fresh(current_cycle, filtered_tracks)")
    assert "if not scoped and not fixed_category and _backoff:" in src[i - 200:i]


# -- an empty scheduled turn plays the other category's never-tried tracks ----

def test_an_empty_scheduled_turn_plays_the_other_categorys_new_tracks():
    src = inspect.getsource(wp.process_wishlist_automatically)
    i = src.index("instead of idling")
    branch = src[i - 1700:i]
    # scheduled runs keep only never-tried tracks of the other category...
    assert "if not _is_user_initiated:" in branch
    assert "for t in turn_candidates(_other, automation_id, release_filter)" in branch
    assert "if _never_tried(t)]" in branch
    # ...and any run with something left switches instead of idling
    assert "if _other:" in branch


# -- a contested turn plays only a few retries ---------------------------------

def test_a_retry_turn_is_short_while_the_other_category_has_new_tracks():
    tracks = [_t('singles', 5) for _ in range(60)] + [_t('singles', 1) for _ in range(30)]
    played = wp.cap_retries_while_fresh_waits(tracks, [_t('albums', 3), _t('albums', 0)], cap=20)
    assert len(played) == 20
    assert all(t['retry_count'] == 1 for t in played)   # the least tried first


def test_new_tracks_are_never_left_out_by_the_retry_cap():
    tracks = [_t('singles', 2) for _ in range(50)] + [_t('singles', 0) for _ in range(40)]
    played = wp.cap_retries_while_fresh_waits(tracks, [_t('albums', 0)], cap=20)
    assert sum(t['retry_count'] == 0 for t in played) == 40
    assert sum(t['retry_count'] > 0 for t in played) == 20


def test_with_nothing_new_waiting_the_retries_play_whole():
    tracks = [_t('singles', 2) for _ in range(50)]
    assert wp.cap_retries_while_fresh_waits(tracks, [_t('albums', 1)], cap=20) == tracks
    assert wp.cap_retries_while_fresh_waits(tracks, [], cap=20) == tracks
