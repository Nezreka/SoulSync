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
    assert "pick_wishlist_turn(current_cycle, wishlist_tracks)" in src
