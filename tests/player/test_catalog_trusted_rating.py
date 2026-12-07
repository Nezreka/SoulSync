"""the library's Top 10 ranked tmdb averages with no votes behind them, so it
was all 10.0s nobody had heard of (Dec 5). the catalog's rating, which the
web player and the app rank and show, now weighs votes."""

from core.player.catalog import PRIOR_MEAN, trusted_rating


def test_a_ten_from_two_votes_does_not_beat_a_classic():
    obscure = trusted_rating(10.0, None, 3.5, 2)          # Celebrity Beef
    classic = trusted_rating(8.7, 9.3, 9.0, 36355)        # Shawshank
    assert classic > 8.9
    assert obscure <= 6.5 < classic


def test_tmdb_alone_counts_for_a_quarter():
    assert trusted_rating(10.0) == round((10.0 + 3 * PRIOR_MEAN) / 4, 1)


def test_imdb_without_trakt_votes_goes_halfway_to_the_middle():
    """an unreleased title with a hyped IMDb score (WAR (2026) at 9.0)"""
    assert trusted_rating(7.3, 9.0, None, None) == round((9.0 + PRIOR_MEAN) / 2, 1)


def test_many_votes_keep_their_score():
    assert trusted_rating(9.0, 9.5, 9.5, 60181) == 9.5


def test_nothing_known_is_no_rating():
    assert trusted_rating(None) is None
    assert trusted_rating(0, 0, 0, 0) is None
    assert trusted_rating("junk", "x", "y", "z") is None
