"""#2373: with strict genre filtering on, a genre off the whitelist becomes its
nearest parent that is on it, instead of being dropped (Pop Punk -> Punk
Rock). one Max genres limits every path, after roll-up and duplicates, and
Write Tags rewrites a file that still carries what the filter removes."""

from __future__ import annotations

import pytest

from core.genre_filter import filter_genres
from core.genre_tree import builtin_parents, explain_rollup, max_genres, nearest_allowed, parse_overrides


class Cfg:
    def __init__(self, **values):
        self.values = {k.replace("__", "."): v for k, v in values.items()}

    def get(self, key, default=None):
        return self.values.get(key, default)


def strict(**more):
    return Cfg(genre_whitelist__enabled=True, **more)


def test_the_reporters_example():
    cfg = strict(genre_whitelist__genres=["Pop", "Punk Rock", "Alternative Rock", "Rock"])
    got = filter_genres(["Pop", "Pop Punk", "Alternative", "Teen Pop", "seen live"], cfg)
    # pop punk -> punk rock, teen pop -> pop (already kept), seen live dropped
    assert got[:2] == ["Pop", "Punk Rock"] and "seen live" not in got
    assert got.count("Pop") == 1


def test_the_nearest_parent_only():
    cfg = strict(genre_whitelist__genres=["Punk Rock", "Rock"])
    assert filter_genres(["Pop Punk"], cfg) == ["Punk Rock"]


def test_no_parent_on_the_list_drops_it():
    cfg = strict(genre_whitelist__genres=["Jazz"])
    assert filter_genres(["Pop Punk", "seen live"], cfg) == []


def test_roll_up_switched_off_drops_as_before():
    cfg = strict(genre_whitelist__genres=["Rock"], genre_whitelist__roll_up=False)
    assert filter_genres(["Pop Punk", "Rock"], cfg) == ["Rock"]


def test_strict_off_changes_nothing():
    assert filter_genres(["Pop Punk", "seen live"], Cfg()) == ["Pop Punk", "seen live"]


def test_the_issues_tree_fixes():
    tree = builtin_parents()
    assert tree["dance pop"] == "pop"
    assert tree["contemporary r and b"] == "r and b"


def test_your_own_lines_win_and_a_loop_ends():
    assert parse_overrides(["Hyperpop -> Pop", "bad line", "x → y", "a => a"]) == {"hyperpop": "pop", "x": "y"}
    cfg = strict(genre_whitelist__genres=["Pop", "Rock"], genre_whitelist__parents=["pop punk -> pop"])
    assert filter_genres(["Pop Punk"], cfg) == ["Pop"]
    loop = {"a": "b", "b": "a"}
    assert nearest_allowed("a", {"c"}, loop) is None


def test_one_max_genres_with_the_jobs_value_as_fallback():
    assert max_genres(Cfg()) == 5
    assert max_genres(Cfg(**{"repair__jobs__genre_enrichment__settings": {"max_genres": 3}})) == 3
    assert max_genres(Cfg(genre_whitelist__max_genres=2,
                          **{"repair__jobs__genre_enrichment__settings": {"max_genres": 3}})) == 2
    assert max_genres(Cfg(genre_whitelist__max_genres=99)) == 5
    assert max_genres(Cfg(genre_whitelist__max_genres=True)) == 5


def test_the_cleanup_preview_says_what_happened():
    cfg = strict(genre_whitelist__genres=["Pop", "Punk Rock"])
    original = ["Pop", "Pop Punk", "seen live"]
    rolled, dropped = explain_rollup(original, filter_genres(original, cfg), cfg)
    assert rolled == {"Pop Punk": "Punk Rock"} and dropped == ["seen live"]


def test_enrichment_rolls_up_before_its_fuzzy_match():
    from core.genre_tree import builtin_parents as tree
    from core.metadata.genre_enrichment import propose_genres
    got = propose_genres([], [{"raw_genre": "Pop Punk", "source": "lastfm"}], ["Punk Rock"], 5, parents=tree())
    assert got["added_genres"] == ["Punk Rock"]


@pytest.mark.parametrize("enabled,expect_subset", [(True, False), (False, True)])
def test_write_tags_narrows_a_file_the_filter_cleans(monkeypatch, enabled, expect_subset):
    """'Pop' never replaced 'Pop, Teen Pop, Dance-Pop': the file held every
    genre soulsync would write. with strict on, its extras are what the
    cleanup removes, so it's written"""
    import core.metadata.common as common
    from core.tag_writer import genre_write_value_is_subset_of_existing
    monkeypatch.setattr(common, "get_config_manager",
                        lambda: Cfg(genre_whitelist__enabled=enabled, genre_whitelist__genres=["Pop"]))
    assert genre_write_value_is_subset_of_existing("Pop, Teen Pop, Dance-Pop", "Pop") is expect_subset


def test_a_clean_richer_file_is_still_left_alone(monkeypatch):
    import core.metadata.common as common
    from core.tag_writer import genre_write_value_is_subset_of_existing
    monkeypatch.setattr(common, "get_config_manager",
                        lambda: Cfg(genre_whitelist__enabled=True, genre_whitelist__genres=["Pop", "Rock"]))
    assert genre_write_value_is_subset_of_existing("Pop, Rock", "Pop") is True
