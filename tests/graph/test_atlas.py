"""where everybody sits: nobody on anybody, groups together, and a map made
again is still the map you know"""

import numpy as np

from core.graph import atlas


def _three_groups(each=30, seed=1):
    rng = np.random.default_rng(seed)
    a, b = [], []
    for g in range(3):
        for i in range(each):
            for j in rng.choice(each, 6, replace=False):
                if i != j:
                    a.append(g * each + min(i, j))
                    b.append(g * each + max(i, j))
    pairs = sorted(set(zip(a, b, strict=True)))
    a, b = np.array(pairs).T
    return 3 * each, a, b, np.ones(len(a))


def test_who_belongs_together_is_found():
    n, a, b, w = _three_groups()
    group = atlas.groups(n, a, b, w)
    assert len(set(group.tolist())) == 3
    for g in range(3):
        assert len(set(group[g * 30:(g + 1) * 30].tolist())) == 1


def test_somebody_without_company_is_in_no_group():
    n, a, b, w = _three_groups()
    group = atlas.groups(n + 4, a, b, w)
    assert (group[-4:] == -1).all()


def test_nobody_lies_on_anybody():
    n, a, b, w = _three_groups(each=60)
    size = np.linspace(.3, 1.6, 60)
    inside = np.arange(60)
    at = atlas.island(*atlas.within(n, inside, a, b, w), size)
    apart = np.sqrt(((at[:, None] - at[None]) ** 2).sum(2))
    least = size[:, None] + size[None]
    np.fill_diagonal(apart, 99)
    assert (apart > least * .93).all()


def test_an_island_made_again_stays_as_it_was():
    n, a, b, w = _three_groups(each=60)
    size = np.full(60, .6)
    links = atlas.within(n, np.arange(60), a, b, w)
    first = atlas.island(*links, size)
    again = atlas.island(*links, size, before=first)
    assert np.abs(first - again).max() < .5


def test_islands_keep_their_distance_and_their_place():
    radius = np.array([12.0, 9.0, 7.0, 5.0, 3.0])
    ties = np.zeros((5, 5))
    middle = atlas.world(radius, ties)
    apart = np.sqrt(((middle[:, None] - middle[None]) ** 2).sum(2))
    np.fill_diagonal(apart, 999)
    assert (apart >= radius[:, None] + radius[None]).all()
    again = atlas.world(radius, ties, before=middle)
    assert np.abs(again - middle).max() < 1e-6


def test_the_shore_has_a_place_for_everybody():
    at, far = atlas.shore(np.zeros(70), .8, 10.0)
    apart = np.sqrt(((at[:, None] - at[None]) ** 2).sum(2))
    np.fill_diagonal(apart, 99)
    out = np.sqrt((at ** 2).sum(1))
    assert (apart > 1.6 * .97).all() and (out > 10).all() and far >= out.max()


def test_an_empty_map_is_no_trouble():
    none = np.zeros(0, int)
    assert len(atlas.groups(0, none, none, np.zeros(0))) == 0
    assert atlas.world(np.zeros(0), np.zeros((0, 0))).shape == (0, 2)
