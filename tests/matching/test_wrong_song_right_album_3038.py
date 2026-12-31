"""#3038: "Blood Bank" was wished for and "Blood Bank - 04 - Woods.flac" was
downloaded: the title was found in the album's name, and with the right artist
and an equal length any song of the album passed."""

from types import SimpleNamespace as N

import pytest

from core.matching_engine import MusicMatchingEngine

PASS = 0.63


def _score(title, artist, album, path, seconds=285):
    track = N(id="x", duration_ms=285000, artists=[artist], album=album, name=title)
    result = N(username="peer", filename=path, duration=seconds, quality="flac", bitrate=900,
               size=30000000, title=None, artist=None, album=None)
    return MusicMatchingEngine().calculate_slskd_match_confidence(track, result)


@pytest.mark.parametrize("title, artist, album, path", [
    ("Blood Bank", "Bon Iver", "Blood Bank", r"Bon Iver\Blood Bank (2009)\Bon Iver - Blood Bank - 04 - Woods.flac"),
    ("Blood Bank", "Bon Iver", "Blood Bank", r"Bon Iver\Blood Bank\04 - Woods.flac"),
    ("Blood Bank", "Bon Iver", "Blood Bank", r"Bon Iver\Blood Bank\Bon Iver - Blood Bank - 1-04. Woods.flac"),
    ("Paranoid", "Black Sabbath", "Paranoid", r"Black Sabbath\Paranoid\Black Sabbath - 02 - Planet Caravan.flac"),
    ("Bad Company", "Bad Company", "Bad Company", r"Bad Company\1974\Bad Company - 04 - Ready for Love.flac"),
    ("Iron Man", "Black Sabbath", "Paranoid", r"Black Sabbath\Paranoid\05 - Electric Funeral.flac"),
])
def test_another_song_of_the_album_is_refused(title, artist, album, path):
    assert _score(title, artist, album, path) == 0.0


@pytest.mark.parametrize("title, artist, album, path", [
    ("Blood Bank", "Bon Iver", "Blood Bank", r"Bon Iver\Blood Bank (2009)\Bon Iver - Blood Bank - 01 - Blood Bank.flac"),
    ("Blood Bank", "Bon Iver", "Blood Bank", r"Bon Iver\Blood Bank\01.flac"),
    ("Blood Bank", "Bon Iver", "Blood Bank", r"Bon Iver\Blood Bank\Track 01.flac"),
    ("Blood Bank", "Bon Iver", "Blood Bank", r"Bon Iver\Blood Bank\Bon Iver - Blod Bnak.flac"),
    ("22", "Taylor Swift", "Red", r"Taylor Swift\Red\Taylor Swift - 22 - Live.flac"),
    ("22", "Taylor Swift", "Red", r"Taylor Swift\Red\Taylor Swift - Red - 06 - 22.flac"),
    ("99 Problems", "Jay-Z", "The Black Album", r"Jay-Z\The Black Album\Jay-Z - 99 Problems.flac"),
    ("ARMAGEDDON (ALT edition)", "ALT BLK ERA", "ARMAGEDDON (ALT edition)",
     r"ALT BLK ERA\ALT BLK ERA - ARMAGEDDON (ALT edition) - 1 - ARMAGEDDON.flac"),
    ("夜に駆ける", "YOASOBI", "THE BOOK", r"YOASOBI\THE BOOK\02 - 夜に駆ける.flac"),
])
def test_the_song_itself_still_passes(title, artist, album, path):
    assert _score(title, artist, album, path) > PASS
