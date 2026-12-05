"""#2367: search a title under the name a country knows it by.

How to Train Your Dragon is "Dragons" in france, and french private trackers
index it that way. TMDB has every country's name for a title (its
translations and alternative titles); the country was thrown away, so no
search could ask for france's. Downloads settings now name the countries
whose titles a search asks under too."""

from __future__ import annotations

from core.automation.handlers import video_process_wishlist as wl
from core.video import download_config
from core.video.enrichment.clients import parse_title_identity

DRAGON = {
    "id": 10191, "title": "How to Train Your Dragon",
    "original_title": "How to Train Your Dragon", "release_date": "2010-03-18",
    "alternative_titles": {"titles": [
        {"iso_3166_1": "FR", "title": "Dragons 1"},
        {"iso_3166_1": "DE", "title": "Drachenzähmen leicht gemacht"},
        {"iso_3166_1": "US", "title": "How to Train Your Dragon"},
    ]},
    "translations": {"translations": [
        {"iso_3166_1": "FR", "iso_639_1": "fr", "data": {"title": "Dragons"}},
        {"iso_3166_1": "CA", "iso_639_1": "fr", "data": {"title": "Dragons"}},
        {"iso_3166_1": "US", "iso_639_1": "en", "data": {"title": ""}},
    ]},
}


def test_each_country_keeps_its_own_names_translation_first():
    regional = parse_title_identity("movie", DRAGON)["regional"]
    assert regional["FR"] == ["Dragons", "Dragons 1"]
    assert regional["DE"] == ["Drachenzähmen leicht gemacht"]
    assert regional["CA"] == ["Dragons"]
    # a country that knows it by the english name has it as its own (#2401:
    # leaving it out showed the US an alternative title instead)
    assert regional["US"] == ["How to Train Your Dragon"]


def test_a_response_without_countries_reads_as_before():
    out = parse_title_identity("movie", {"id": 1, "title": "X", "original_title": "X"})
    assert "regional" not in out


def _identity(monkeypatch, countries):
    ident = parse_title_identity("movie", DRAGON)
    monkeypatch.setattr(wl, "tmdb_identity", lambda kind, tmdb: ident)
    monkeypatch.setattr(wl, "_alt_title_countries", lambda: countries)


def test_a_picked_country_adds_its_names_right_after_the_librarys(monkeypatch):
    _identity(monkeypatch, ["FR"])
    assert wl.search_titles("How to Train Your Dragon", "movie", 10191) == [
        "How to Train Your Dragon", "Dragons", "Dragons 1"]


def test_no_country_picked_searches_as_before(monkeypatch):
    _identity(monkeypatch, [])
    assert wl.search_titles("How to Train Your Dragon", "movie", 10191) == [
        "How to Train Your Dragon"]


def test_at_most_two_regional_names_across_every_country(monkeypatch):
    _identity(monkeypatch, ["FR", "DE"])
    assert wl.search_titles("How to Train Your Dragon", "movie", 10191) == [
        "How to Train Your Dragon", "Dragons", "Dragons 1"]


def test_the_setting_keeps_real_country_codes_once_and_at_most_three():
    assert download_config.normalize_countries(["fr", "FR", "de", "xx1", "", None, "it", "es"]) \
        == ["FR", "DE", "IT"]
    assert download_config.normalize_countries('["be"]') == ["BE"]
    assert download_config.normalize_countries("fr, de") == ["FR", "DE"]
    assert download_config.normalize_countries(None) == []
