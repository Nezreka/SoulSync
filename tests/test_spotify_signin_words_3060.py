"""#3060: "invalid_client" was all a failed spotify sign in said. it means a
wrong id, a wrong secret, or saved ones we can't read any more."""
from __future__ import annotations

import pytest

from core.help import health
from core.metadata.spotify_signin import id_problem, why_refused
from core.settings import config_manager

ID = "0123456789abcdef0123456789abcdef"
SAID = "error: invalid_client, error_description: Invalid client"


def test_a_client_id_that_is_none_is_named():
    said = why_refused(SAID, {"client_id": "my app", "client_secret": ID})
    assert "isn't a Spotify client ID" in said and "6 characters" in said
    assert "config.json changes nothing" in said and "my app" not in said


def test_the_other_reasons_have_their_own_words():
    assert "client ID and client secret" in why_refused(SAID, {"client_id": ID, "client_secret": ID})
    assert "doesn't accept the client secret" in why_refused(
        "error: invalid_client, error_description: Invalid client secret", {"client_id": ID, "client_secret": ID})
    assert ".encryption_key" in why_refused(SAID, {"client_id": "gAAAAABx", "client_secret": "gAAAAABx"})
    assert why_refused("error: invalid_grant, error_description: Invalid redirect URI", {}) == \
        "error: invalid_grant, error_description: Invalid redirect URI"


def test_a_real_id_has_no_problem():
    assert id_problem({"client_id": ID}) == ""


@pytest.fixture
def page():
    web_server = pytest.importorskip("web_server")
    return web_server.app.test_client()


@pytest.mark.parametrize("url", ["/callback?error=", "/tidal/callback?error=", "/tidal/callback?error=x&error_description=",
                                 "/deezer/callback?error_reason="])
def test_the_pages_show_the_providers_words_as_text(page, url):
    """anyone can open these, with anything behind the question mark"""
    answer = page.get(url + "<script>alert(1)</script>")
    assert answer.status_code == 400
    assert b"<script>alert" not in answer.data and b"&lt;script&gt;" in answer.data


def test_the_callback_says_which_key_is_wrong(page, monkeypatch):
    import spotipy.oauth2
    import web_server
    monkeypatch.setattr(web_server, "_oauth_callback_allowed", lambda *a, **k: True)
    monkeypatch.setattr(config_manager, "get_spotify_config",
                        lambda: {"client_id": "my app", "client_secret": ID, "redirect_uri": "http://x/callback"})

    def refuse(self, code=None, **_k):
        raise spotipy.oauth2.SpotifyOauthError(SAID)

    monkeypatch.setattr(spotipy.oauth2.SpotifyOAuth, "get_access_token", refuse)
    seen = []
    monkeypatch.setattr(web_server, "add_activity_item", lambda *a, **k: seen.append(a))
    answer = page.get("/callback?code=abc")
    assert answer.status_code == 400 and b"a Spotify client ID" in answer.data
    assert "a Spotify client ID" in seen[-1][2]


@pytest.fixture
def saved(monkeypatch):
    data = {"spotify": {"client_id": "gAAAAABlocked", "client_secret": "gAAAAABlocked"},
            "plex": {"token": "fine"}, "lastfm": {"api_key": "gAAAAABlocked"}}
    monkeypatch.setattr(config_manager, "config_data", data)
    return data


def test_a_login_nobody_can_unlock_doesnt_look_saved(saved):
    shown = config_manager.redacted_config()
    assert shown["spotify"] == {"client_id": "", "client_secret": ""}
    assert shown["plex"]["token"] == config_manager.REDACTED_SENTINEL
    assert saved["spotify"]["client_id"] == "gAAAAABlocked"     # the old key file still opens it


def test_health_names_the_logins_it_cant_read(saved):
    health.reset()
    found = health.check_saved_logins()
    assert [f["id"] for f in found] == ["services.logins_unreadable"] and found[0]["severity"] == "error"
    assert found[0]["detail"].endswith("Last.fm, Spotify.")
    saved["spotify"] = saved["lastfm"] = {}
    assert health.check_saved_logins() == []


def test_health_warns_about_an_id_that_is_none():
    health.reset()
    health.configure(spotify_status=lambda: {}, config_get=lambda k, d=None: {"spotify.client_id": "my app"}.get(k, d))
    assert "services.spotify_client_id" in [f["id"] for f in health.check_metadata()]
    health.configure(config_get=lambda k, d=None: {"spotify.client_id": f' "{ID}" '}.get(k, d))
    assert "services.spotify_client_id" not in [f["id"] for f in health.check_metadata()]
    health.reset()
