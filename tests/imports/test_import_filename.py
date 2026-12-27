import pytest

from core.imports.filename import parse_filename_metadata


@pytest.mark.parametrize(
    "filename,expected",
    [
        (
            "01 - Artist One - Title One.mp3",
            {"artist": "Artist One", "title": "Title One", "album": "", "track_number": 1},
        ),
        (
            "Artist Two - Title Two.flac",
            {"artist": "Artist Two", "title": "Title Two", "album": "", "track_number": None},
        ),
        (
            r"Artist Three\Album Three\03 - Title Three.ogg",
            {"artist": "", "title": "Title Three", "album": "Album Three", "track_number": 3},
        ),
        (
            "Loose Song.wav",
            {"artist": "", "title": "Loose Song", "album": "", "track_number": None},
        ),
        (
            "Jay-Z - 99 Problems.mp3",
            {"artist": "Jay-Z", "title": "99 Problems", "album": "", "track_number": None},
        ),
        (
            "03 - Anti-Hero.flac",
            {"artist": "", "title": "Anti-Hero", "album": "", "track_number": 3},
        ),
        (
            "03. Anti-Hero.flac",
            {"artist": "", "title": "Anti-Hero", "album": "", "track_number": 3},
        ),
        (
            "03. Taylor Swift - Anti-Hero.flac",
            {"artist": "Taylor Swift", "title": "Anti-Hero", "album": "", "track_number": 3},
        ),
        (
            "1-03 - Blink-182 – Dammit.flac",
            {"artist": "Blink-182", "title": "Dammit", "album": "", "track_number": 3},
        ),
        (
            "04 – Semi-Charmed Life.flac",
            {"artist": "", "title": "Semi-Charmed Life", "album": "", "track_number": 4},
        ),
        (
            "02-07 - Song.flac",
            {"artist": "", "title": "Song", "album": "", "track_number": 7},
        ),
        # No spaced dash anywhere: the first one is the separator
        (
            "01-daft_punk-one_more_time.mp3",
            {"artist": "daft_punk", "title": "one_more_time", "album": "", "track_number": 1},
        ),
        (
            "Artist Four-Title Four.mp3",
            {"artist": "Artist Four", "title": "Title Four", "album": "", "track_number": None},
        ),
    ],
)
def test_parse_filename_metadata_handles_common_patterns(filename, expected):
    parsed = parse_filename_metadata(filename)

    assert parsed["artist"] == expected["artist"]
    assert parsed["title"] == expected["title"]
    assert parsed["album"] == expected["album"]
    assert parsed["track_number"] == expected["track_number"]
