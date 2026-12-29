"""A Spotify ban outlives a restart: Spotify still holds it, so we have to."""

import json
import time

import pytest

from core import spotify_client as SC
from database.music_database import get_database

_STATE = {"_rate_limit_until": 0, "_rate_limit_retry_after": 0, "_rate_limit_endpoint": None,
          "_rate_limit_set_at": 0, "_rate_limit_ban_ended_at": 0, "_rate_limit_hit_count": 0,
          "_rate_limit_first_hit": 0, "_saved_ban_read": False}


@pytest.fixture
def restart(monkeypatch):
    """forget what's in memory, as a new process would, and start the client"""
    monkeypatch.setattr(SC.SpotifyClient, "_setup_client", lambda self: None)
    for name, value in _STATE.items():
        monkeypatch.setattr(SC, name, value)

    def again():
        for name, value in _STATE.items():
            setattr(SC, name, value)
        return SC.SpotifyClient()
    get_database().delete_metadata(SC._BAN_KEY)
    yield again
    get_database().delete_metadata(SC._BAN_KEY)


def test_a_ban_still_holds_after_a_restart(restart):
    SC._set_global_rate_limit(20000, "get_artist_albums", has_real_header=True)
    client = restart()
    assert client.is_rate_limited()
    info = client.get_rate_limit_info()
    assert 19900 < info["remaining_seconds"] <= 20000
    assert info["endpoint"] == "get_artist_albums"


def test_a_ban_that_ran_out_while_down_leaves_the_rest_of_the_cooldown(restart):
    get_database().set_metadata(SC._BAN_KEY, json.dumps({"until": time.time() - 600}))
    client = restart()
    assert not client.is_rate_limited()
    assert 0 < client.get_post_ban_cooldown_remaining() <= SC._POST_BAN_COOLDOWN - 600


def test_an_old_ban_is_over(restart):
    get_database().set_metadata(SC._BAN_KEY, json.dumps({"until": time.time() - 9999}))
    client = restart()
    assert not client.is_rate_limited()
    assert client.get_post_ban_cooldown_remaining() == 0


def test_a_wrong_clock_cannot_make_it_longer(restart):
    saved = {"until": time.time() + 5 * 365 * 86400, "retry_after": 3600, "endpoint": "search"}
    get_database().set_metadata(SC._BAN_KEY, json.dumps(saved))
    assert 3500 < restart().get_rate_limit_info()["remaining_seconds"] <= 3600


def test_signing_in_again_forgets_it_for_good(restart):
    SC._set_global_rate_limit(20000, "search", has_real_header=True)
    SC.forget_refusals()
    assert not restart().is_rate_limited()


@pytest.mark.parametrize("saved", ["not json", "[]", '{"until": "soon"}', "{}"])
def test_a_damaged_value_doesnt_stop_the_start(restart, saved):
    get_database().set_metadata(SC._BAN_KEY, saved)
    assert not restart().is_rate_limited()
