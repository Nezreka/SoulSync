"""a download's name in a header, in any alphabet (utils/download_name.py)."""

import pytest
from werkzeug.http import parse_options_header

from utils.download_name import attachment


@pytest.mark.parametrize("name, plain", [
    ("01 - Song.mp3", "01 - Song.mp3"),
    ("01 - 夜に駆ける.mp3", "01.mp3"),
    ("Группа крови.mp3", "download.mp3"),
    ("Don’t Stop.mp3", "Dont Stop.mp3"),
    ('The "Live" One; Pt. 2.mp3', "The Live One; Pt. 2.mp3"),
])
def test_the_real_name_and_a_plain_one(name, plain):
    said = attachment(name)
    assert said.isascii() and f'filename="{plain}"' in said
    assert parse_options_header(said) == ("attachment", {"filename": name})


@pytest.mark.parametrize("name, kept", [
    ("caf\udce9.mp3", "caf?.mp3"),  # latin-1 bytes on a linux disk
    ("夜\udce9.mp3", "夜?.mp3"),
    ("One\nTwo.mp3", "OneTwo.mp3"),
    ("夜\r\nX: 1.mp3", "夜X: 1.mp3"),
])
def test_a_broken_name_still_gives_a_header(name, kept):
    said = attachment(name)
    assert said.isascii() and said.isprintable()
    assert parse_options_header(said) == ("attachment", {"filename": kept})
