"""#2487 side note: the default strict-filter list named three genres twice."""
from core.genre_filter import DEFAULT_GENRES


def test_each_default_genre_is_listed_once():
    assert len(DEFAULT_GENRES) == len(set(DEFAULT_GENRES))
    assert {"Soundtrack", "Film Score", "Bossa Nova"} <= set(DEFAULT_GENRES)
