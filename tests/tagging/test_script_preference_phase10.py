"""Phase 10 tests: preferred script/language, MB detailed aliases, Pseudo-Release
scoring, and YouTube OST title parsing."""

from __future__ import annotations

from types import SimpleNamespace

from core import album_consistency as AC
from core import youtube_track_meta as YTM
from core.metadata import script_preference as SP
from core.musicbrainz_service import MusicBrainzService


def test_select_preferred_name_original_english_romanised():
    aliases = [
        {"name": "\u6fa4\u91ce\u5f18\u4e4b", "locale": "ja", "primary": True, "type": "Artist name"},
        {"name": "Sawano Hiroyuki", "locale": "ja", "primary": False, "type": "Artist name"},
        {"name": "Hiroyuki Sawano", "locale": "en", "primary": True, "type": "Artist name"},
    ]
    assert SP.select_preferred_name("\u6fa4\u91ce\u5f18\u4e4b", aliases, preference="original") == "\u6fa4\u91ce\u5f18\u4e4b"
    assert SP.select_preferred_name("\u6fa4\u91ce\u5f18\u4e4b", aliases, preference="english") == "Hiroyuki Sawano"
    assert SP.select_preferred_name("\u6fa4\u91ce\u5f18\u4e4b", aliases, preference="romanised") == "Hiroyuki Sawano"

    # When canonical is already Latin and preference is romanised, keep canonical.
    assert SP.select_preferred_name("Aphex Twin", aliases, preference="romanised") == "Aphex Twin"
    # Preferred YTMusic language helper.
    assert SP.preferred_ytmusic_language("original") is None
    assert SP.preferred_ytmusic_language("english") == "en"
    assert SP.preferred_ytmusic_language("romanised") == "en"


def test_musicbrainz_resolve_artist_aliases_detailed_preserves_locale_and_primary():
    svc = object.__new__(MusicBrainzService)
    svc.mb_client = SimpleNamespace(
        get_artist=lambda mbid, includes=None, raise_on_error=True: {
            "name": "\u5742\u672c\u9f8d\u4e00",
            "aliases": [
                {"name": "Ryuichi Sakamoto", "sort-name": "Sakamoto, Ryuichi", "locale": "en", "primary": True, "type": "Artist name"},
                {"name": "\u3055\u304b\u3082\u3068 \u308a\u3085\u3046\u3044\u3061", "locale": "ja", "primary": False, "type": "Search hint"},
            ],
        }
    )
    detailed = svc.resolve_artist_aliases_detailed("11111111-2222-3333-4444-555555555555")
    assert detailed is not None
    assert len(detailed) == 2
    assert detailed[0]["locale"] == "en"
    assert detailed[0]["primary"] is True
    assert SP.select_preferred_name("\u5742\u672c\u9f8d\u4e00", detailed, preference="english") == "Ryuichi Sakamoto"


def test_pseudo_release_wins_when_english_or_romanised_preferred():
    official_jp = {
        "title": "\u30da\u30eb\u30bd\u30ca5 \u30aa\u30ea\u30b8\u30ca\u30eb\u30fb\u30b5\u30a6\u30f3\u30c9\u30c8\u30e9\u30c3\u30af",
        "status": "Official",
        "country": "JP",
        "date": "2017-01-17",
        "media": [{"format": "CD", "tracks": [{} for _ in range(10)]}],
        "text-representation": {"language": "jpn", "script": "Jpan"},
    }
    pseudo_en = {
        "title": "Persona 5 Original Soundtrack",
        "status": "Pseudo-Release",
        "country": "JP",
        "date": "2017-01-17",
        "media": [{"format": "CD", "tracks": [{} for _ in range(10)]}],
        "text-representation": {"language": "eng", "script": "Latn"},
    }

    # Default ('original'): Official beats Pseudo-Release.
    assert AC._score_release(official_jp, 10, preferred_script="original") > AC._score_release(
        pseudo_en, 10, preferred_script="original"
    )
    # English or Romanised: English/Latin Pseudo-Release beats Official JP release.
    assert AC._score_release(pseudo_en, 10, preferred_script="english") > AC._score_release(
        official_jp, 10, preferred_script="english"
    )
    assert AC._score_release(pseudo_en, 10, preferred_script="romanised") > AC._score_release(
        official_jp, 10, preferred_script="romanised"
    )


def test_youtube_ost_title_parsing_does_not_treat_ost_prefix_as_artist():
    album, num, title = YTM.parse_ost_title("Persona 5 OST 01 - Wake Up, Get Up, Get Out There")
    assert album == "Persona 5"
    assert num == 1
    assert title == "Wake Up, Get Up, Get Out There"

    artist, derived_title = YTM.derive_artist_and_title(
        {"title": "Persona 5 OST 01 - Wake Up, Get Up, Get Out There", "uploader": "RandomRipper"}
    )
    assert artist == ""
    assert derived_title == "Wake Up, Get Up, Get Out There"

    # Normal "Artist - Title" still splits as before.
    a2, t2 = YTM.derive_artist_and_title({"title": "Daft Punk - Aerodynamic"})
    assert a2 == "Daft Punk"
    assert t2 == "Aerodynamic"
