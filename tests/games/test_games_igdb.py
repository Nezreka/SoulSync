"""Tests for the IGDB client (P1a): token lifecycle, match preference,
field parsing, and typed failure surfaces — all against a fake HTTP
transport, no network.
"""

from __future__ import annotations

import pytest

from core.games.errors import AuthError, HttpError, NotConfiguredError
from core.games.igdb import IGDBClient
from tests.games.fake_http import FakeHTTP, FakeResponse


class FakeClock:
    def __init__(self):
        self.now = 1_000_000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _raw_game(**overrides) -> dict:
    raw = {
        "id": 1234,
        "name": "Alpha Quest",
        "slug": "alpha-quest",
        "summary": "A quest, alphabetically first.",
        "rating": 87.5,
        "first_release_date": 788918400,  # 1995-01-01 UTC
        "genres": [{"name": "Role-playing (RPG)"}, {"name": "Adventure"}],
        "alternative_names": [{"name": "Alpha Quest DX"}],
        "cover": {"url": "//images.igdb.com/igdb/image/upload/t_thumb/co1234.jpg"},
        "involved_companies": [
            {"company": {"name": "Dev House"}, "developer": True, "publisher": False},
            {"company": {"name": "Pub House"}, "developer": False, "publisher": True},
        ],
        "multiplayer_modes": [
            {"offlinemax": 2, "onlinemax": 0, "offlinecoop": True,
             "splitscreen": True},
            {"offlinemax": 1, "onlinemax": 4, "onlinecoop": True},
        ],
    }
    raw.update(overrides)
    return raw


def _client(http: FakeHTTP, clock: FakeClock) -> IGDBClient:
    return IGDBClient(
        "cid", "sekret", http=http, clock=clock, sleeper=clock.sleep, min_interval=0,
    )


def _wired(http: FakeHTTP, games_response: FakeResponse) -> None:
    http.add("POST", "id.twitch.tv",
             FakeResponse(200, json_data={"access_token": "tok1", "expires_in": 3600}))
    http.add("POST", "api.igdb.com", games_response)


def test_token_is_fetched_once_and_cached(tmp_path) -> None:
    http, clock = FakeHTTP(), FakeClock()
    _wired(http, FakeResponse(200, json_data=[_raw_game()]))
    client = _client(http, clock)
    assert client.match_game("Alpha Quest")["igdb_id"] == 1234
    assert client.match_game("Alpha Quest")["igdb_id"] == 1234
    assert len(http.calls_to("id.twitch.tv")) == 1
    assert len(http.calls_to("api.igdb.com")) == 2


def test_token_is_refreshed_before_expiry(tmp_path) -> None:
    http, clock = FakeHTTP(), FakeClock()
    tokens = iter(["tok1", "tok2"])
    http.add("POST", "id.twitch.tv",
             lambda call: FakeResponse(200, json_data={
                 "access_token": next(tokens), "expires_in": 3600}))
    http.add("POST", "api.igdb.com", FakeResponse(200, json_data=[_raw_game()]))
    client = _client(http, clock)
    client.match_game("Alpha Quest")
    clock.now += 3600 - 30  # inside the 60s refresh margin
    client.match_game("Alpha Quest")
    assert len(http.calls_to("id.twitch.tv")) == 2
    auth = http.calls_to("api.igdb.com")[-1]["headers"]["Authorization"]
    assert auth == "Bearer tok2"


def test_match_prefers_exact_name_over_igdb_rank() -> None:
    http, clock = FakeHTTP(), FakeClock()
    _wired(http, FakeResponse(200, json_data=[
        _raw_game(id=9, name="Alpha Quest II", slug="alpha-quest-ii"),
        _raw_game(),
    ]))
    match = _client(http, clock).match_game("Alpha Quest")
    assert match["igdb_id"] == 1234


def test_match_accepts_an_alternative_name() -> None:
    http, clock = FakeHTTP(), FakeClock()
    _wired(http, FakeResponse(200, json_data=[_raw_game()]))
    match = _client(http, clock).match_game("Alpha Quest DX")
    assert match["igdb_id"] == 1234


def test_match_falls_back_to_slug() -> None:
    http, clock = FakeHTTP(), FakeClock()
    _wired(http, FakeResponse(200, json_data=[
        _raw_game(name="Alpha Quest - Special Edition",
                  slug="alpha-quest-special-edition", alternative_names=[]),
    ]))
    match = _client(http, clock).match_game("Alpha Quest Special Edition")
    assert match["igdb_id"] == 1234


def test_no_exact_or_slug_match_returns_none() -> None:
    http, clock = FakeHTTP(), FakeClock()
    _wired(http, FakeResponse(200, json_data=[
        _raw_game(id=9, name="Alpha Quest II", slug="alpha-quest-ii",
                  alternative_names=[]),
    ]))
    assert _client(http, clock).match_game("Alpha Quest") is None


def test_parse_fields_players_companies_cover() -> None:
    http, clock = FakeHTTP(), FakeClock()
    _wired(http, FakeResponse(200, json_data=[_raw_game()]))
    (game,) = _client(http, clock).search_games("Alpha Quest")
    assert game["genres"] == ["Role-playing (RPG)", "Adventure"]
    assert game["release_date"] == "1995-01-01"
    assert game["developer"] == "Dev House"
    assert game["publisher"] == "Pub House"
    assert game["rating"] == 87.5
    assert game["max_players_offline"] == 2
    assert game["max_players_online"] == 4
    assert game["coop"] is True
    assert game["splitscreen"] is True
    assert game["cover_url"] == (
        "https://images.igdb.com/igdb/image/upload/t_cover_big/co1234.jpg"
    )


def test_api_401_drops_token_and_reauths_once() -> None:
    http, clock = FakeHTTP(), FakeClock()
    tokens = iter(["tok1", "tok2"])
    http.add("POST", "id.twitch.tv",
             lambda call: FakeResponse(200, json_data={
                 "access_token": next(tokens), "expires_in": 3600}))
    attempts = {"n": 0}

    def games(call):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return FakeResponse(401)
        return FakeResponse(200, json_data=[_raw_game()])

    http.add("POST", "api.igdb.com", games)
    match = _client(http, clock).match_game("Alpha Quest")
    assert match["igdb_id"] == 1234
    assert len(http.calls_to("id.twitch.tv")) == 2


def test_rejected_credentials_raise_auth_error() -> None:
    http, clock = FakeHTTP(), FakeClock()
    http.add("POST", "id.twitch.tv", FakeResponse(401))
    with pytest.raises(AuthError):
        _client(http, clock).match_game("Alpha Quest")


def test_persistent_503_raises_http_error_after_retries() -> None:
    http, clock = FakeHTTP(), FakeClock()
    _wired(http, FakeResponse(503))
    with pytest.raises(HttpError) as caught:
        _client(http, clock).match_game("Alpha Quest")
    assert caught.value.status == 503
    assert len(http.calls_to("api.igdb.com")) == 3  # initial + 2 retries
    assert clock.sleeps == [0.5, 1.0]  # backoff between the attempts


def test_unconfigured_client() -> None:
    client = IGDBClient(None, None, http=FakeHTTP(), min_interval=0)
    assert client.enabled is False
    with pytest.raises(NotConfiguredError):
        client.match_game("Alpha Quest")
