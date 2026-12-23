"""#2956: AcoustID named the right song, and the check still held it back over
how the title or the artist is written."""

import pytest

from core.matching import audio_verification as av

WANTED = 'Steel Haze (Rusted Pride) (from "Armored Core VI") - Synthwave Arrangement'


@pytest.mark.parametrize("found", ['Steel Haze (Rusted Pride) (From “Armored Core VI”)',
                                   'Steel Haze (Rusted Pride) (From "Armored Core VI")'])
@pytest.mark.parametrize("wanted", [WANTED, WANTED.replace(" - Synthwave Arrangement", " (Synthwave Arrangement)")])
def test_an_arrangement_is_the_tail_of_a_title(wanted, found):
    out = av.evaluate(wanted, 'CthulhuSeeker', [{'title': found, 'artist': 'CthulhuSeeker'}], fingerprint_score=1.0)
    assert out.decision == av.Decision.PASS, out.reason


def _artist(wanted, found, title="QUEEN"):
    return av.evaluate(title, wanted, [{'title': title, 'artist': found}], fingerprint_score=1.0).decision


@pytest.mark.parametrize("wanted, found", [
    ('二口魔菜 Futakuchi Mana', '二口魔菜'), ('二口魔菜', '二口魔菜 Futakuchi Mana'),
    ('Futakuchi Mana 二口魔菜', 'Futakuchi Mana'),
])
def test_a_name_in_both_scripts_is_the_name_in_one(wanted, found):
    assert _artist(wanted, found) == av.Decision.PASS


@pytest.mark.parametrize("wanted, found", [
    ('二口魔菜 Futakuchi Mana', '初音ミク'),
    ('二口魔菜 Futakuchi Mana', 'Yamada Kenji'),
    ('初音ミク feat. Someone', 'Someone'),
])
def test_another_name_is_not(wanted, found):
    assert _artist(wanted, found) != av.Decision.PASS
