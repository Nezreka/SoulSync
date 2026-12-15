"""The audiobook search language filter: one key per language, and the route.

Hermetic: the catalogue client and the audiobook database are patched, nothing
reaches Audible, Apple or a real database file.
"""

from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

from api.audiobooks import create_audiobooks_blueprint
from core.audiobook_client import apple_result_to_item, marketplaces_for_language, product_to_item
from core.audiobook_language import (
    language_facets,
    language_key,
    language_label,
    language_matches,
)


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,key", [
    # what Audible actually returns: lowercase english names
    ("english", "en"), ("german", "de"), ("french", "fr"), ("spanish", "es"),
    ("japanese", "ja"), ("dutch", "nl"), ("chinese", "zh"),
    ("brazilian_portuguese", "pt-br"), ("portuguese", "pt"),
    ("mandarin_chinese", "zh"),
    # what people and other tools type
    ("English", "en"), ("EN", "en"), ("eng", "en"), ("en-GB", "en"), ("en_us", "en"),
    ("de", "de"), ("deu", "de"), ("ger", "de"), ("Deutsch", "de"),
    ("Español", "es"), ("espanol", "es"), ("castellano", "es"), ("spa", "es"),
    ("Français", "fr"), ("fre", "fr"), ("pt-BR", "pt-br"), ("pt_br", "pt-br"),
    ("jpn", "ja"), ("Nederlands", "nl"), ("zh-TW", "zh-tw"),
])
def test_language_key_maps_names_codes_and_native_names_to_one_key(raw, key):
    assert language_key(raw) == key


@pytest.mark.parametrize("raw", ["", None, "  ", "und", "unknown", "UND"])
def test_language_key_is_empty_for_no_language(raw):
    assert language_key(raw) == ""


def test_an_unmapped_language_keeps_its_own_key_and_a_readable_label():
    assert language_key("Klingon") == "klingon"
    assert language_label("klingon") == "Klingon"
    assert language_label("pt-br") == "Brazilian Portuguese"


def test_a_regional_edition_counts_as_the_bare_language_not_the_reverse():
    assert language_matches("brazilian_portuguese", "pt")
    assert language_matches("brazilian_portuguese", "pt-br")
    assert not language_matches("portuguese", "pt-br")
    assert not language_matches("english", "de")
    assert not language_matches("", "en")


def test_facets_count_each_language_most_common_first_and_skip_unknowns():
    facets = language_facets(["english", "English", "eng", "german", "", "und", "french"])
    assert facets[0] == {"key": "en", "label": "English", "count": 3}
    assert [f["key"] for f in facets[1:]] == ["fr", "de"]  # ties by label
    assert all(f["count"] for f in facets)


def test_facets_keep_a_selected_language_the_results_do_not_have():
    facets = language_facets(["english"], selected="de")
    assert {"key": "de", "label": "German", "count": 0} in facets


def test_marketplaces_for_language_names_the_stores_that_sell_it():
    assert marketplaces_for_language("deutsch") == ["de"]
    assert set(marketplaces_for_language("en")) == {"us", "uk", "ca", "au", "in"}
    assert marketplaces_for_language("klingon") == []
    assert marketplaces_for_language("") == []


def test_apple_results_report_no_language_rather_than_their_country():
    item = apple_result_to_item({"collectionId": 1, "collectionName": "A Book", "country": "USA"})
    assert item.language == ""


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------

@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(create_audiobooks_blueprint())
    stub = MagicMock()
    stub.is_owned.return_value = False
    with patch("api.audiobooks.get_audiobook_db", return_value=stub):
        yield app.test_client()


@pytest.fixture
def catalog():
    fake = MagicMock()
    with patch("api.audiobooks.get_audiobook_client", return_value=fake):
        yield fake


def _book(asin, language):
    return product_to_item({"asin": asin, "title": f"Book {asin}", "language": language})


def _mixed():
    return [_book("E1", "english"), _book("G1", "german"), _book("E2", "english"),
            _book("S1", "spanish"), _book("G2", "german")]


def test_search_without_a_language_lists_the_languages_present(client, catalog):
    catalog.search_with_fallback.return_value = (_mixed(), "audible")
    body = client.get("/api/audiobooks/search?q=hail").get_json()
    assert len(body["results"]) == 5
    assert body["language"] == ""
    assert [(f["key"], f["count"]) for f in body["languages"]] == [("en", 2), ("de", 2), ("es", 1)]
    assert body["results"][1]["language_key"] == "de"
    catalog.search.assert_not_called()


@pytest.mark.parametrize("spelling", ["de", "german", "Deutsch", "ger"])
def test_search_with_a_language_keeps_only_books_in_it(client, catalog, spelling):
    catalog.search_with_fallback.return_value = (_mixed(), "audible")
    body = client.get(f"/api/audiobooks/search?q=hail&language={spelling}").get_json()
    assert [r["asin"] for r in body["results"]] == ["G1", "G2"]
    assert body["language"] == "de"
    assert body["language_applies"] is True
    # the facets still describe everything read, so the control can switch
    assert {f["key"] for f in body["languages"]} == {"en", "de", "es"}
    assert body["language_storefronts"] == ["de"]
    assert body["storefront"] == "us" and body["storefront_language"] == "en"


def test_a_language_search_reads_deeper_than_one_page_and_dedupes(client, catalog):
    page1 = [_book(f"E{n}", "english") for n in range(50)]
    page2 = [_book("E0", "english")] + [_book(f"G{n}", "german") for n in range(49)]
    page3 = [_book("G99", "german")]
    catalog.search_with_fallback.return_value = (page1, "audible")
    catalog.search.side_effect = [page2, page3]
    body = client.get("/api/audiobooks/search?q=hail&language=de").get_json()
    assert len(body["results"]) == 50
    assert catalog.search_with_fallback.call_args.kwargs["limit"] == 50
    assert [c.kwargs["page"] for c in catalog.search.call_args_list] == [2, 3]
    en = next(f for f in body["languages"] if f["key"] == "en")
    assert en["count"] == 50  # E0 on page two is not counted twice


def test_a_language_search_stops_at_a_short_page(client, catalog):
    catalog.search_with_fallback.return_value = ([_book("G1", "german")], "audible")
    client.get("/api/audiobooks/search?q=hail&language=de")
    catalog.search.assert_not_called()


def test_page_two_of_a_language_search_reads_the_next_window(client, catalog):
    catalog.search_with_fallback.return_value = ([], "audible")
    client.get("/api/audiobooks/search?q=hail&language=de&page=2")
    assert catalog.search_with_fallback.call_args.kwargs["page"] == 4


def test_apple_results_are_not_filtered_and_say_so(client, catalog):
    apple = apple_result_to_item({"collectionId": 9, "collectionName": "Apple Book"})
    catalog.search_with_fallback.return_value = ([apple], "apple")
    body = client.get("/api/audiobooks/search?q=hail&language=de").get_json()
    assert [r["title"] for r in body["results"]] == ["Apple Book"]
    assert body["language_applies"] is False
    assert body["languages"] == [{"key": "de", "label": "German", "count": 0}]


def test_an_empty_language_is_no_filter(client, catalog):
    catalog.search_with_fallback.return_value = (_mixed(), "audible")
    body = client.get("/api/audiobooks/search?q=hail&language=").get_json()
    assert len(body["results"]) == 5
    assert body["language_storefronts"] == []
