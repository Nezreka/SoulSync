"""an untagged file whose name starts with a number: "99 Problems.flac" was
filed as "Problems" and "50 Cent - Many Men.flac" as a song by "Cent"."""
from __future__ import annotations

import pytest

from core.library2.autolink import _fallback_identity
from core.library2.path_drift import split_track_numbering


def _identity(folder, name, others=()):
    folder.mkdir(exist_ok=True)
    for file in (name, *others):
        (folder / file).write_bytes(b"")
    found = _fallback_identity({}, str(folder / name))
    return found["artist"], found["title"]


@pytest.mark.parametrize("name, artist, title", [
    ("99 Problems.flac", "Unknown Artist", "99 Problems"),
    ("7 Rings.flac", "Unknown Artist", "7 Rings"),
    ("50 Ways to Leave Your Lover.mp3", "Unknown Artist", "50 Ways to Leave Your Lover"),
    ("Jay-Z - 99 Problems.flac", "Jay-Z", "99 Problems"),
    ("50 Cent - Many Men.flac", "50 Cent", "Many Men"),
    ("3 Doors Down - Kryptonite.flac", "3 Doors Down", "Kryptonite"),
    # numbered whatever is next to it
    ("01 Song.flac", "Unknown Artist", "Song"),
    ("12 - Song.flac", "Unknown Artist", "Song"),
    ("12. Song.flac", "Unknown Artist", "Song"),
    ("03 99 Problems.flac", "Unknown Artist", "99 Problems"),
    ("1-03 - Song.flac", "Unknown Artist", "Song"),
    ("07 - 50 Cent - Many Men.flac", "50 Cent", "Many Men"),
])
def test_a_loose_file(tmp_path, name, artist, title):
    assert _identity(tmp_path / "loose", name) == (artist, title)


@pytest.mark.parametrize("name, others, title", [
    ("12 Song.flac", ["11 Another.flac", "13 Third.flac"], "Song"),
    ("2 Song.flac", ["1 Another.flac"], "Song"),
    ("12 Song.flac", ["01 Another.flac"], "Song"),
    # numbers that don't count anything
    ("99 Problems.flac", ["7 Rings.flac", "1979.flac", "Song.flac", "99 Problems.lrc"], "99 Problems"),
])
def test_a_file_among_others(tmp_path, name, others, title):
    assert _identity(tmp_path / "album", name, others)[1] == title


def test_the_shared_numbering_rule_is_as_it_was():
    # the moved-file matcher peels either way and compares the number too
    assert split_track_numbering("99 Problems") == (99, "Problems")
