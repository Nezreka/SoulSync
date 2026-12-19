"""Tests for the ScreenScraper client (P1a): hash lookup, region art
preference, name fallback shape, and typed failures — fake transport,
no network.
"""

from __future__ import annotations

import pytest

from core.games.errors import (
    AuthError,
    GamesClientError,
    HttpError,
    NotConfiguredError,
)
from core.games.screenscraper import ScreenScraperClient
from tests.games.fake_http import FakeHTTP, FakeResponse

_JEU = {
    "id": 12345,
    "noms": [
        {"region": "eu", "text": "Alpha Quest (EU)"},
        {"region": "us", "text": "Alpha Quest"},
    ],
    "medias": [
        {"type": "box-2D", "region": "eu", "url": "https://img/box-eu.png"},
        {"type": "box-2D", "region": "us", "url": "https://img/box-us.png"},
        {"type": "box-3D", "region": "us", "url": "https://img/box3d-us.png"},
        {"type": "wheel", "region": "wor", "url": "https://img/wheel.png"},
        {"type": "screen", "region": "wor", "url": "https://img/screen.png"},
        {"type": "manuel", "region": "us", "url": "https://img/manual.pdf"},
        {"type": "support", "region": "us", "url": "https://img/ignored.png"},
    ],
}


def _client(http: FakeHTTP, **kwargs) -> ScreenScraperClient:
    return ScreenScraperClient(
        "someuser", "somepass", http=http, min_interval=0, **kwargs
    )


def test_hash_lookup_maps_media_kinds_and_prefers_the_roms_region() -> None:
    http = FakeHTTP()
    http.add("GET", "screenscraper.fr",
             FakeResponse(200, json_data={"response": {"jeu": _JEU}}))
    hit = _client(http).lookup_by_hash(
        "snes", md5="a" * 32, sha1="b" * 40, crc32="c" * 8,
        rom_name="Alpha Quest (USA).sfc", rom_size=65536, region="USA",
    )
    assert hit["screenscraper_id"] == 12345
    assert hit["name"] == "Alpha Quest"
    assert hit["art"]["boxart"] == "https://img/box-us.png"  # USA beats EU
    assert hit["art"]["boxart_3d"] == "https://img/box3d-us.png"
    assert hit["art"]["wheel"] == "https://img/wheel.png"
    assert hit["art"]["screenshot"] == "https://img/screen.png"
    assert hit["art"]["manual"] == "https://img/manual.pdf"
    # The unmapped "support" media type is dropped, not carried through.
    assert "https://img/ignored.png" not in hit["art"].values()
    assert set(hit["art"]) == {"boxart", "boxart_3d", "wheel", "screenshot", "manual"}


def test_hash_lookup_sends_the_api_shape() -> None:
    http = FakeHTTP()
    http.add("GET", "screenscraper.fr",
             FakeResponse(200, json_data={"response": {"jeu": _JEU}}))
    _client(http).lookup_by_hash("snes", md5="a" * 32, crc32="c" * 8,
                                 rom_name="Alpha Quest (USA).sfc", rom_size=65536)
    (call,) = http.calls
    params = call["params"]
    assert params["systemeid"] == 4
    assert params["ssid"] == "someuser"
    assert params["md5"] == "a" * 32
    assert params["crc"] == "c" * 8
    assert params["romnom"] == "Alpha Quest (USA).sfc"
    assert params["romtaille"] == 65536
    assert "devid" not in params  # dev keys only when the user has them


def test_dev_credentials_are_sent_when_configured() -> None:
    http = FakeHTTP()
    http.add("GET", "screenscraper.fr",
             FakeResponse(200, json_data={"response": {"jeu": _JEU}}))
    client = _client(http, dev_id="dev42", dev_password="devpass")
    client.lookup_by_name("snes", "Alpha Quest (USA).sfc")
    params = http.calls[0]["params"]
    assert params["devid"] == "dev42"
    assert params["devpassword"] == "devpass"
    assert params["romnom"] == "Alpha Quest (USA).sfc"


def test_not_found_is_none_not_an_error() -> None:
    http = FakeHTTP()
    http.add("GET", "screenscraper.fr", FakeResponse(404))
    assert _client(http).lookup_by_hash("snes", md5="a" * 32) is None


def test_empty_jeu_body_is_also_a_miss() -> None:
    http = FakeHTTP()
    http.add("GET", "screenscraper.fr",
             FakeResponse(200, json_data={"response": {}}))
    assert _client(http).lookup_by_name("snes", "Nope (USA).sfc") is None


def test_rejected_account_raises_auth_error() -> None:
    http = FakeHTTP()
    http.add("GET", "screenscraper.fr", FakeResponse(403))
    with pytest.raises(AuthError):
        _client(http).lookup_by_hash("snes", md5="a" * 32)


def test_430_is_a_quota_error_not_an_auth_rejection() -> None:
    # 430 is ScreenScraper's quota/rate-limit answer: the account is
    # fine, it is out of calls — an HttpError, never an AuthError.
    http = FakeHTTP()
    http.add("GET", "screenscraper.fr", FakeResponse(430))
    with pytest.raises(HttpError) as caught:
        _client(http).lookup_by_hash("snes", md5="a" * 32)
    assert caught.value.status == 430
    assert "quota" in str(caught.value).lower()


def test_unmapped_system_and_missing_hashes_raise() -> None:
    client = _client(FakeHTTP())
    with pytest.raises(GamesClientError):
        client.lookup_by_hash("gamecube", md5="a" * 32)
    with pytest.raises(GamesClientError):
        client.lookup_by_hash("snes")


def test_unconfigured_client() -> None:
    client = ScreenScraperClient(None, None, http=FakeHTTP(), min_interval=0)
    assert client.enabled is False
    with pytest.raises(NotConfiguredError):
        client.lookup_by_hash("snes", md5="a" * 32)
