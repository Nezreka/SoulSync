"""Two spellings of one title are not a wrong download.

A library AcoustID scan reported "Night Train - Live Studio Ver. 2" against
the fingerprint's "Night Train (live studio ver. 2)" (41%) as a wrong song.
"""
from __future__ import annotations

import pytest

from core.matching.audio_verification import similarity


@pytest.mark.parametrize("a, b", [
    ("Night Train - Live Studio Ver. 2", "Night Train (live studio ver. 2)"),
    ("Blue Hour - Someone Remodel", "Blue Hour (Someone Remodel)"),
    ("Harbour - Anna & Ben Noise F.M.", "Harbour (Anna & Ben Noise F.M.)"),
    ("Paper B Skit", "Paper B (skit)"),
])
def test_dash_tail_and_brackets_are_one_title(a, b):
    assert similarity(a, b) == 1.0
    assert similarity(b, a) == 1.0


@pytest.mark.parametrize("a, b", [
    ("The Snow", "My Own Way"),
    ("Small Town (feat. Someone)", "Never Again"),
    ("Locked In", "Twins"),
    ("Intro", "Intro A.B.C.D.E.F.G.H.I. 2"),
])
def test_different_songs_stay_apart(a, b):
    assert similarity(a, b) < 0.7
