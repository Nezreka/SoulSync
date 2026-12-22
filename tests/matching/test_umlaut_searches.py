""""Über den Wolken" is filed as "Ueber den Wolken" as often as with the letter.
Folding the accent off searched only for "Uber", which finds neither."""

from types import SimpleNamespace as NS

import pytest

from core.download_plugins.album_bundle import _release_has_artist_token, album_title_relevance
from core.download_plugins.query_variants import other_spellings
from core.downloads import validation
from core.matching_engine import MusicMatchingEngine
from core.text.normalize import spell_out_umlauts

engine = MusicMatchingEngine()


def queries(name, artist, album=""):
    return [q.lower() for q in engine.generate_download_queries(
        NS(id="x", name=name, artists=[artist], album=album, duration_ms=200_000))]


@pytest.mark.parametrize("text,spelled", [
    ("Über den Wolken", "Ueber den Wolken"), ("Die Ärzte", "Die Aerzte"), ("MØ", "MOe"),
    ("Tromsø", "Tromsoe"), ("Ålesund", "Aalesund"),
    ("U\u0308ber", "Ueber"),                       # the mark as a character of its own
    ("Beyoncé", "Beyoncé"), ("Uber", "Uber"), ("さくら", "さくら"), ("", ""),
])
def test_only_these_letters_are_spelled_out(text, spelled):
    assert spell_out_umlauts(text) == spelled


def test_the_searches_ask_for_both_spellings():
    got = queries("Über den Wolken", "Reinhard Mey")
    assert "reinhard mey uber den wolken" in got
    assert "reinhard mey ueber den wolken" in got
    # an extra question, never the first one
    assert got.index("reinhard mey ueber den wolken") > got.index("reinhard mey uber den wolken")
    assert "die aerzte westerland" in queries("Westerland", "Die Ärzte")
    assert other_spellings("Die Ärzte Auch") == ["Die Arzte Auch", "Die Aerzte Auch"]


@pytest.mark.parametrize("name,artist", [("Halo", "Beyoncé"), ("Blue Monday", "New Order"), ("さくら", "森山直太朗")])
def test_other_titles_get_no_extra_search(name, artist):
    got = queries(name, artist)
    assert len(got) == len(set(got)) and not any("ae" in q or "oe" in q for q in got)
    assert other_spellings("Beyoncé Lemonade") == ["Beyonce Lemonade"]


def test_a_file_under_the_spelled_out_artist_is_taken(monkeypatch):
    monkeypatch.setattr(validation, "matching_engine", engine)
    words = validation._artist_word_sets(["Die Ärzte"])
    assert validation._path_names_an_artist("Die Aerzte\\Auch\\01 - Westerland.flac", words)
    assert validation._path_names_an_artist("Die Ärzte\\Auch\\01 - Westerland.flac", words)
    assert not validation._path_names_an_artist("Die Toten Hosen\\Auch\\01 - Westerland.flac", words)


def test_an_album_release_under_the_spelled_out_name_is_the_album():
    assert album_title_relevance("Reinhard_Mey-Ueber_den_Wolken-DE-CD-FLAC", "Über den Wolken") == 1.0
    assert album_title_relevance("Reinhard_Mey-Uber_den_Wolken-DE-CD-FLAC", "Über den Wolken") == 1.0
    assert album_title_relevance("Reinhard Mey - Mein Achtel Lorbeerblatt", "Über den Wolken") < 0.6
    assert _release_has_artist_token("Motoerhead-Overkill-CD-FLAC", "Motörhead")
    assert not _release_has_artist_token("Overkill-Horrorscope-CD-FLAC", "Motörhead")
