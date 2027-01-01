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
