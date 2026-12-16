"""The audiobook search language filter: one key per language, and the route.

Hermetic: the catalogue client and the audiobook database are patched, nothing
reaches Audible, Apple or a real database file.
"""

import sqlite3
import threading
import time
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

from api.audiobooks import create_audiobooks_blueprint
from core.audiobook_client import (
    AudiobookClient,
    SearchWindow,
    apple_result_to_item,
    marketplaces_for_language,
    product_to_item,
)
from core.audiobook_database import AudiobookDatabase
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
    # variants that belong to one language, and ones that are their own
    ("nb", "no"), ("nn", "no"), ("nynorsk", "no"), ("nob", "no"),
    ("castilian_spanish", "es"), ("es-419", "es"), ("european_portuguese", "pt"),
    ("cantonese", "yue"), ("zh-HK", "yue"), ("yue", "yue"),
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


def test_cantonese_is_not_chinese():
    assert not language_matches("cantonese", "zh")
    assert not language_matches("mandarin_chinese", "yue")


def test_a_selected_language_counts_what_choosing_it_keeps():
    # three Brazilian Portuguese books: choosing Portuguese keeps all three,
    # so its pill must not say 0 above three cards
    values = ["brazilian_portuguese"] * 3 + ["english"]
    facets = {f["key"]: f["count"] for f in language_facets(values, selected="pt")}
    assert facets["pt"] == 3
    assert facets["pt-br"] == 3
    assert {f["key"]: f["count"] for f in language_facets(values, selected="pt-br")}["pt-br"] == 3


def test_marketplaces_for_language_names_the_stores_that_sell_it():
    assert marketplaces_for_language("deutsch") == ["de"]
    assert set(marketplaces_for_language("en")) == {"us", "uk", "ca", "au", "in"}
    assert marketplaces_for_language("klingon") == []
    assert marketplaces_for_language("") == []


def test_apple_results_report_no_language_rather_than_their_country():
    item = apple_result_to_item({"collectionId": 1, "collectionName": "A Book", "country": "USA"})
    assert item.language == ""
    assert item.to_dict()["language"] == ""


# ---------------------------------------------------------------------------
# The one-time clean-up of stored country "languages"
# ---------------------------------------------------------------------------

def _languages(path):
    conn = sqlite3.connect(path)
    try:
        wish = dict(conn.execute("SELECT asin, language FROM audiobook_wishlist"))
        lib = dict(conn.execute(
            "SELECT asin, CASE WHEN json_valid(catalog_book) "
            "THEN json_extract(catalog_book, '$.language') END FROM audiobook_library"))
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    return wish, lib, version


def test_stored_country_languages_are_cleared_once(tmp_path):
    path = str(tmp_path / "audiobooks.db")
    db = AudiobookDatabase(path)
    db.add_to_wishlist({"asin": "A1", "title": "Book A1", "language": "english"})
    db.add_to_wishlist({"asin": "A2", "title": "Book A2", "language": "german"})
    db.close()
    conn = sqlite3.connect(path)
    conn.execute("UPDATE audiobook_wishlist SET language = 'USA' WHERE asin = 'A2'")
    conn.execute(
        "INSERT INTO audiobook_library (asin, title, path, imported_at, catalog_book) VALUES "
        "('L1', 'Apple', '/x/1', 0, '{\"source\": \"apple\", \"language\": \"GBR\"}'), "
        "('L2', 'Audible', '/x/2', 0, '{\"source\": \"audible\", \"language\": \"english\"}')"
    )
    conn.execute("PRAGMA user_version = 0")
    conn.commit()
    conn.close()

    AudiobookDatabase(path)._ensure_schema()
    wish, lib, version = _languages(path)
    assert wish == {"A1": "english", "A2": ""}
    assert lib == {"L1": "", "L2": "english"}
    assert version == 1

    # a malformed match is left alone, not an error that stops the clean-up
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO audiobook_library (asin, title, path, imported_at, catalog_book) VALUES "
        "('L3', 'Broken', '/x/3', 0, '{\"source\": \"apple\", broken')"
    )
    conn.execute("PRAGMA user_version = 0")
    conn.commit()
    conn.close()
    AudiobookDatabase(path)._ensure_schema()
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT catalog_book FROM audiobook_library WHERE asin = 'L3'").fetchone()[0] \
        == '{"source": "apple", broken'
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    conn.close()

    # once: a value written after the clean-up is left alone
    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM audiobook_library WHERE asin = 'L3'")
    conn.execute("UPDATE audiobook_wishlist SET language = 'FRA' WHERE asin = 'A1'")
    conn.commit()
    conn.close()
    AudiobookDatabase(path)._ensure_schema()
    assert _languages(path)[0]["A1"] == "FRA"


class _FailingLibraryUpdate:
    """A cursor whose library UPDATE fails, the way a SQLite without json1 does."""

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, *args):
        if sql.startswith("UPDATE audiobook_library"):
            raise sqlite3.OperationalError("no such function: json_valid")
        return self._cursor.execute(sql, *args)


def test_a_failed_clean_up_stays_owed(tmp_path):
    path = str(tmp_path / "audiobooks.db")
    db = AudiobookDatabase(path)
    db.add_to_wishlist({"asin": "A1", "title": "Book A1", "language": "english"})
    conn = db._connect()
    conn.execute("UPDATE audiobook_wishlist SET language = 'USA'")
    conn.execute("PRAGMA user_version = 0")
    conn.commit()

    db._apply_data_migrations(_FailingLibraryUpdate(conn.cursor()))
    conn.commit()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    db.close()

    # the next open finishes it
    AudiobookDatabase(path)._ensure_schema()
    wish, _lib, version = _languages(path)
    assert wish == {"A1": ""} and version == 1


# ---------------------------------------------------------------------------
# The search window: several catalogue pages, one store
# ---------------------------------------------------------------------------

def _products(prefix, count, language="english"):
    return [{"asin": f"{prefix}{n}", "title": f"{prefix} {n}", "language": language}
            for n in range(count)]


_HOSTS = {"api.audible.com": "us", "api.audible.co.uk": "uk",
          "api.audible.com.au": "au", "api.audible.de": "de"}


class _FakeCatalog:
    """Stands in for _get_json: answers per store and 0-based page offset."""

    def __init__(self, pages, total=None, down=()):
        self.pages = pages          # {(store, page_offset): [products]}; missing = shed
        self.total = total
        self.down = set(down)       # stores that never answer
        self.calls = []
        self.timeouts = []
        self.lock = threading.Lock()

    apple = None                    # iTunes results, when a test wants Apple to answer

    def __call__(self, url, params, ttl, label, result_key=None, timeout=12):
        if "itunes.apple.com" in url:
            with self.lock:
                self.calls.append(("apple", params.get("term")))
            return {"results": self.apple} if self.apple is not None else None
        store = _HOSTS[url.split("/")[2]]
        with self.lock:
            self.calls.append((store, params["page"]))
            self.timeouts.append((params["page"], timeout))
        if store in self.down:
            return None
        products = self.pages.get((store, params["page"]))
        if products is None:
            return None
        data = {"products": products, "response_groups": ["x"]}
        if self.total is not None:
            data["total_results"] = self.total
        return data


@pytest.fixture
def window_client():
    c = AudiobookClient()
    c._pace = lambda: None
    with patch("core.audiobook_client.time.sleep"):
        yield c


def test_window_reads_follow_on_pages_from_the_store_that_answered(window_client):
    fake = _FakeCatalog({
        ("uk", 0): _products("U", 50),
        ("uk", 1): _products("V", 50),
        ("uk", 2): _products("W", 10),
        # the US store would answer page two, but it never answered page one
        ("us", 1): _products("X", 50),
    })
    window_client._get_json = fake
    window = window_client.search_window("hail", marketplace="us", pages=3)
    assert window.storefront == "uk"
    assert {store for store, page in fake.calls if page > 0} == {"uk"}
    assert len(window.items) == 110 and window.complete and not window.has_more
    # follow-on pages wait less than the first
    assert {t for page, t in fake.timeouts if page > 0} == {6}


def test_a_shed_follow_on_page_is_an_incomplete_read_not_the_end(window_client):
    fake = _FakeCatalog({("us", 0): _products("A", 50), ("us", 2): _products("C", 50)})
    window_client._get_json = fake          # page offset 1 never answers
    window = window_client.search_window("hail", marketplace="us", pages=3)
    assert window.complete is False
    assert window.has_more is True
    assert len(window.items) == 100
    # retried on the same store, never on another
    assert [c for c in fake.calls if c[1] == 1] == [("us", 1), ("us", 1)]


def test_a_full_page_with_an_unusable_product_is_still_full(window_client):
    page = _products("A", 49) + [{"title": "no asin"}]
    fake = _FakeCatalog({("us", 0): page, ("us", 1): _products("B", 5)})
    window_client._get_json = fake
    window = window_client.search_window("hail", marketplace="us", pages=3)
    assert ("us", 1) in fake.calls
    assert len(window.items) == 54


def test_total_results_stops_the_window_early(window_client):
    fake = _FakeCatalog({("us", 0): _products("A", 50), ("us", 1): _products("B", 50)}, total=100)
    window_client._get_json = fake
    window = window_client.search_window("hail", marketplace="us", pages=3)
    assert ("us", 2) not in fake.calls
    assert window.complete and not window.has_more


def test_a_short_first_page_reads_nothing_more(window_client):
    fake = _FakeCatalog({("us", 0): _products("A", 7)})
    window_client._get_json = fake
    window = window_client.search_window("hail", marketplace="us", pages=3)
    assert fake.calls == [("us", 0)]
    assert len(window.items) == 7 and window.complete and not window.has_more


def test_follow_on_pages_are_fetched_in_parallel(window_client):
    started = threading.Barrier(2, timeout=5)
    fake = _FakeCatalog({("us", 0): _products("A", 50), ("us", 1): _products("B", 50),
                         ("us", 2): _products("C", 50)})

    def get(url, params, *args, **kwargs):
        if params["page"] > 0:
            started.wait()          # both follow-on pages must be in flight at once
        return fake(url, params, *args, **kwargs)

    window_client._get_json = get
    window = window_client.search_window("hail", marketplace="us", pages=3)
    assert len(window.items) == 150 and window.has_more


def test_a_window_that_no_store_answered_is_incomplete(window_client):
    fake = _FakeCatalog({}, down=("us", "uk", "au"))
    window_client._get_json = fake
    with patch.object(window_client, "search_apple", return_value=[]):
        window = window_client.search_window("hail", marketplace="us", pages=3)
    assert window.items == [] and window.complete is False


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
    catalog.search_window.assert_not_called()


@pytest.mark.parametrize("spelling", ["de", "german", "Deutsch", "ger"])
def test_search_with_a_language_keeps_only_books_in_it(client, catalog, spelling):
    catalog.search_window.return_value = SearchWindow(items=_mixed(), storefront="us")
    body = client.get(f"/api/audiobooks/search?q=hail&language={spelling}").get_json()
    assert [r["asin"] for r in body["results"]] == ["G1", "G2"]
    assert body["language"] == "de"
    assert body["language_applies"] is True
    assert body["complete"] is True
    # the facets still describe everything read, so the control can switch
    assert {f["key"] for f in body["languages"]} == {"en", "de", "es"}
    assert body["language_storefronts"] == ["de"]
    assert body["storefront"] == "us" and body["storefront_language"] == "en"


def test_any_with_facets_counts_the_same_window_a_language_reads(client, catalog):
    pool = [_book(f"E{n}", "english") for n in range(30)] + [_book(f"G{n}", "german") for n in range(12)]
    catalog.search_window.return_value = SearchWindow(items=pool, storefront="us")
    any_body = client.get("/api/audiobooks/search?q=hail&facets=1&limit=20").get_json()
    de_body = client.get("/api/audiobooks/search?q=hail&language=de").get_json()
    assert len(any_body["results"]) == 20
    assert len(de_body["results"]) == 12
    assert any_body["languages"] == de_body["languages"]
    assert {f["key"]: f["count"] for f in any_body["languages"]}["de"] == 12


def test_page_two_reads_the_next_window(client, catalog):
    catalog.search_window.return_value = SearchWindow(items=[])
    client.get("/api/audiobooks/search?q=hail&language=de&page=2")
    assert catalog.search_window.call_args.kwargs["first_page"] == 4
    assert catalog.search_window.call_args.kwargs["pages"] == 3


def test_an_incomplete_read_is_reported(client, catalog):
    catalog.search_window.return_value = SearchWindow(items=[_book("E1", "english")],
                                                      complete=False, has_more=True)
    body = client.get("/api/audiobooks/search?q=hail&language=de").get_json()
    assert body["results"] == []
    assert body["complete"] is False and body["has_more"] is True


def test_apple_results_are_not_filtered_and_say_so(client, catalog):
    apple = apple_result_to_item({"collectionId": 9, "collectionName": "Apple Book", "country": "USA"})
    catalog.search_window.return_value = SearchWindow(items=[apple], source="apple")
    body = client.get("/api/audiobooks/search?q=hail&language=de").get_json()
    assert [r["title"] for r in body["results"]] == ["Apple Book"]
    assert body["results"][0]["language"] == ""
    assert body["language_applies"] is False
    assert body["languages"] == [{"key": "de", "label": "German", "count": 0}]


def test_an_empty_language_is_no_filter(client, catalog):
    catalog.search_with_fallback.return_value = (_mixed(), "audible")
    body = client.get("/api/audiobooks/search?q=hail&language=").get_json()
    assert len(body["results"]) == 5
    assert body["language_storefronts"] == []


_APPLE_ITEM = {"collectionId": 77, "collectionName": "Apple Only Book", "country": "USA"}


def test_a_window_falls_back_to_real_apple_results(window_client):
    fake = _FakeCatalog({("us", 0): []})
    fake.apple = [_APPLE_ITEM]
    window_client._get_json = fake
    window = window_client.search_window("hail", marketplace="us", pages=3)
    assert window.source == "apple"
    assert [i.title for i in window.items] == ["Apple Only Book"]
    assert window.items[0].language == ""
    assert window.complete


def test_a_narrator_window_never_asks_apple(window_client):
    fake = _FakeCatalog({("us", 0): []})
    fake.apple = [_APPLE_ITEM]
    window_client._get_json = fake
    window = window_client.search_window("ray porter", search_type="narrator", marketplace="us")
    assert window.items == [] and window.source == "audible"
    assert not [c for c in fake.calls if c[0] == "apple"]


def test_a_later_window_never_asks_apple(window_client):
    fake = _FakeCatalog({("us", 3): []})
    fake.apple = [_APPLE_ITEM]
    window_client._get_json = fake
    window = window_client.search_window("hail", marketplace="us", first_page=4, pages=3)
    assert window.items == [] and window.source == "audible"
    assert not [c for c in fake.calls if c[0] == "apple"]


def test_parallel_follow_on_pages_still_start_spaced_by_the_pacer():
    """Real _get_json and real _pace: only the HTTP session is faked."""
    client = AudiobookClient()
    starts = {}
    started = threading.Barrier(2, timeout=5)
    pages = {0: _products("A", 50), 1: _products("B", 50), 2: _products("C", 50)}

    def get(url, params=None, timeout=None):
        offset = params["page"]
        starts[offset] = time.monotonic()
        if offset > 0:
            started.wait()          # both follow-on pages in flight at once
        resp = MagicMock()
        resp.json.return_value = {"products": pages[offset], "response_groups": ["x"]}
        return resp

    client._session.get = get
    window = client.search_window("hail", marketplace="us", pages=3)
    assert len(window.items) == 150
    gap = abs(starts[2] - starts[1])
    assert gap >= 0.15, gap          # _MIN_REQUEST_GAP is 0.2s
