"""Artists whose name is only symbols ("!!!", "†††", "+/-") normalise to
nothing, so every artist check skipped them and refused their songs."""

from types import SimpleNamespace as NS

import pytest

from core.downloads import validation
from core.matching.artist_aliases import symbol_name_in, symbol_names_match
from core.matching_engine import MusicMatchingEngine

BAR = 0.63
engine = MusicMatchingEngine()


def want(name, artist, album="", seconds=240):
    return NS(id="x", name=name, artists=[artist], album=album, duration_ms=seconds * 1000, popularity=0)


def soulseek(w, filename, seconds=240):
    return engine.calculate_slskd_match_confidence(w, NS(
        username="peer", filename=filename, size=30_000_000, bitrate=None, duration=seconds * 1000,
        quality="flac", artist=None, title=None, album=None))


@pytest.mark.parametrize("name,text", [
    ("!!!", "!!!"),
    ("!!!", "!!! (Chk Chk Chk)"),
    ("!!!", "!!! - Louden Up Now (2004) [FLAC]"),
    ("!!!", "04 - !!! - Must Be the Moon.flac"),
    ("!!!", "Maurice Fulton feat. !!!"),
    ("†††", "††† (Crosses)"),
    ("+/-", "+/-"), ("+/-", "+-"), ("+/-", "+_-"), ("+/-", "+ - - Let's Build a Fire"),
    ("???", "___"),
    ("...", "..."), ("&", "&"),
])
def test_the_name_is_found_where_a_name_stands(name, text):
    assert symbol_name_in(name, text)


@pytest.mark.parametrize("name,text", [
    ("!!!", "Stop !!!"), ("!!!", "Stop!!!"), ("!!!", "!!!!"), ("!!!", "!!"), ("!!!", "†††"), ("!!!", ""),
    ("†††", "††"), ("+/-", "+"), ("+/-", "C+ - Song"), ("+/-", "A - B"),
    ("...", "Wait ... What"), ("&", "Simon & Garfunkel"), ("-", "01 - Song"),
    ("???", "Artist"), ("", "!!!"), ("Muse", "Muse"),
])
def test_loose_punctuation_is_not_the_name(name, text):
    assert not symbol_name_in(name, text)


def test_either_side_may_carry_the_longer_name():
    assert symbol_names_match("!!! (Chk Chk Chk)", "!!!")
    assert not symbol_names_match("!!!", "???")
    assert not symbol_names_match("Muse", "Museum")


def test_a_soulseek_file_of_theirs_is_taken():
    w = want("Must Be the Moon", "!!!", "Louden Up Now")
    assert soulseek(w, "!!!\\Louden Up Now\\04 - Must Be the Moon.flac") >= BAR
    assert soulseek(want("Bitches Brew", "†††"), "††† (Crosses)\\†††\\02 - Bitches Brew.flac") >= BAR
    assert soulseek(want("Steal the Blueprints", "+/-"), "+_-\\Let's Build a Fire\\03 - Steal the Blueprints.flac") >= BAR


def test_somebody_elses_song_of_that_name_is_still_refused():
    w = want("Must Be the Moon", "!!!", "Louden Up Now")
    assert soulseek(w, "Some Band\\Moon Songs\\04 - Must Be the Moon.flac") < BAR
    assert soulseek(w, "Some Band\\Moon Songs\\04 - Must Be the Moon !!!.flac") < BAR
    # their own other song
    assert soulseek(w, "!!!\\Louden Up Now\\03 - Pardon My Freedom.flac") < BAR


def test_the_store_score_reads_the_name():
    assert engine.score_track_match("Must Be the Moon", ["!!!"], 240_000,
                                    "Must Be the Moon", ["!!!"], 240_000)[0] >= 0.9
    assert engine.score_track_match("Must Be the Moon", ["!!!"], 240_000,
                                    "Must Be the Moon", ["???"], 240_000)[0] < 0.9


@pytest.mark.parametrize("source", ["tidal", "torrent"])
def test_a_store_or_indexer_hit_passes_the_artist_gate(monkeypatch, source):
    monkeypatch.setattr(validation, "matching_engine", engine)

    def hit(artist):
        return NS(username=source, artist=artist, title="Must Be the Moon", album="", duration=240_000,
                  filename=f"1||{artist} - Must Be the Moon", size=1, quality="flac", bitrate=None,
                  _source_metadata={})

    got = validation._score_streaming_candidates([hit("!!!"), hit("Some Band")], want("Must Be the Moon", "!!!"))
    assert [r.artist for r in got] == ["!!!"]
