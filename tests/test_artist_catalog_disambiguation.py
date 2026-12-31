"""Which releases a library artist has in common with a source's page (#868).

A common name ("Rone" has ~5 artists) was matched by the name alone. The releases
say which one it is: this is the comparison, ``core.library2.whose_artist`` is
who decides by it.
"""

from __future__ import annotations

from core.worker_utils import normalize_release_title, shared_releases


# --- normalization ---------------------------------------------------------

def test_normalize_strips_editions_and_punctuation():
    assert normalize_release_title('Tohu Bohu (Deluxe Edition)') == 'tohu bohu'
    assert normalize_release_title('Mirapolis - Remastered') == 'mirapolis'
    assert normalize_release_title('Room with a View [2020]') == 'room with a view'
    assert normalize_release_title('') == ''


# --- overlap scoring -------------------------------------------------------

def test_overlap_counts_matching_owned_titles():
    owned = ['Tohu Bohu', 'Creatures', 'Mirapolis']
    cand = ['Tohu Bohu (Deluxe)', 'Creatures', 'Spanish Breakfast', 'Motion']
    assert shared_releases(owned, cand) == {'tohu bohu', 'creatures'}


def test_overlap_zero_for_a_different_artists_catalog():
    owned = ['Tohu Bohu', 'Creatures', 'Mirapolis']
    cand = ['Some Other Record', 'Unrelated Album']
    assert not shared_releases(owned, cand)


def test_overlap_zero_when_either_side_empty():
    assert not shared_releases([], ['A']) and not shared_releases(['A'], [])


def test_another_number_is_another_release():
    assert not shared_releases(['Night Drives Vol. 1'], ['Night Drives Vol. 2'])
