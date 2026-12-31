"""#3060, #992: a new sign in never used its code while an old token was
saved. an expired one was renewed first, with the new app's keys, and spotify
calls that "invalid_client", whatever anybody pasted."""
from __future__ import annotations

import time

import pytest

from core.settings import config_manager

ID, OTHER = "0123456789abcdef0123456789abcdef", "f" * 32


@pytest.fixture
def web():
    return pytest.importorskip("web_server")


@pytest.fixture
def spotify(web, monkeypatch, tmp_path):
    """the config, and a spotify that knows one app"""
    import spotipy.oauth2
    from core import spotify_token_cache
    data = {"spotify": {"client_id": ID, "client_secret": ID, "redirect_uri": "http://x/callback"}}
    monkeypatch.setattr(config_manager, "config_data", data)
    monkeypatch.setattr(config_manager, "_save_config", lambda *a, **k: None)
    monkeypatch.setattr(spotify_token_cache.DatabaseTokenCache.__init__, "__defaults__", (str(tmp_path / "none"),))
    asked = []

    def renew(self, refresh_token):
        asked.append("old token")
        raise spotipy.oauth2.SpotifyOauthError("error: invalid_client, error_description: Invalid client")

    class Answer:
        def raise_for_status(self):
            pass

        def json(self):
            return {"access_token": "new", "refresh_token": "new", "expires_in": 3600,
                    "scope": data.get("gives", web.SPOTIFY_OAUTH_SCOPE)}

    def post(_self, _url, data=None, **_k):
        asked.append(data["code"])
        return Answer()

    monkeypatch.setattr(spotipy.oauth2.SpotifyOAuth, "refresh_access_token", renew)
    monkeypatch.setattr(spotipy.oauth2.requests.Session, "post", post)
    monkeypatch.setattr(web, "_oauth_callback_allowed", lambda *a, **k: True)
    monkeypatch.setattr(web, "add_activity_item", lambda *a, **k: None)
    data["asked"] = asked
    return data


def _old(web, **more):
    return {"access_token": "old", "refresh_token": "old", "scope": web.SPOTIFY_OAUTH_SCOPE,
            "expires_at": int(time.time()) - 60, **more}


class _Client:
    signed_in = True

    def __init__(self):
        self.sp = object()

    def is_spotify_authenticated(self):
        return self.signed_in

    def _invalidate_auth_cache(self):
        pass


def test_the_new_code_is_used_and_not_the_old_token(web, spotify, monkeypatch):
    monkeypatch.setattr(web, "get_spotify_client", _Client)
    monkeypatch.setattr(web, "spotify_enrichment_worker", None)
    monkeypatch.setattr(web, "spotify_client", None)
    spotify["spotify"]["token_info"] = _old(web)
    answer = web.app.test_client().get("/callback?code=fresh")
    assert answer.status_code == 200 and b"Successful" in answer.data
    assert spotify["asked"] == ["fresh"]
    assert config_manager.get("spotify.token_info")["access_token"] == "new"


def test_signing_in_with_another_account_changes_the_account(web, spotify, monkeypatch):
    """a token that still works was handed back too: the old account stayed"""
    monkeypatch.setattr(web, "get_spotify_client", _Client)
    monkeypatch.setattr(web, "spotify_enrichment_worker", None)
    monkeypatch.setattr(web, "spotify_client", None)
    spotify["spotify"]["token_info"] = _old(web, expires_at=int(time.time()) + 3000)
    web.app.test_client().get("/callback?code=fresh")
    assert config_manager.get("spotify.token_info")["access_token"] == "new"


def test_a_ban_from_before_doesnt_call_the_new_sign_in_unconfirmed(web, spotify, monkeypatch):
    from core import spotify_client as client
    monkeypatch.setattr(client, "_premium_wall_until", time.time() + 9999)
    monkeypatch.setattr(client, "_rate_limit_until", time.time() + 9999)
    monkeypatch.setattr(web, "spotify_enrichment_worker", None)
    monkeypatch.setattr(web, "spotify_client", None)

    class Asks(_Client):
        def is_spotify_authenticated(self):
            return not (client._premium_wall_active() or client._is_globally_rate_limited())

    monkeypatch.setattr(web, "get_spotify_client", Asks)
    assert b"Successful" in web.app.test_client().get("/callback?code=fresh").data


def test_the_permission_to_write_playlists_stays(web, spotify, monkeypatch):
    """#945: given on the sign in for exporting, and kept when it's renewed"""
    from core.spotify_client import SPOTIFY_EXPORT_SCOPE, SPOTIFY_OAUTH_SCOPE, SpotifyClient, SpotifySignIn
    monkeypatch.setattr(web, "get_spotify_client", _Client)
    monkeypatch.setattr(web, "spotify_enrichment_worker", None)
    monkeypatch.setattr(web, "spotify_client", None)
    spotify["spotify"]["token_info"] = _old(web, expires_at=int(time.time()) + 3000)
    spotify["gives"] = SPOTIFY_EXPORT_SCOPE
    web.app.test_client().get("/callback?code=fresh")
    client = SpotifyClient()
    assert client.has_write_scope() and isinstance(client.sp.auth_manager, SpotifySignIn)
    renewed = client.sp.auth_manager._add_custom_values_to_token_info({"expires_in": 1, "scope": SPOTIFY_EXPORT_SCOPE})
    assert "playlist-modify-public" in renewed["scope"]
    # and one that never got it hasn't it
    spotify["gives"] = SPOTIFY_OAUTH_SCOPE
    web.app.test_client().get("/callback?code=fresh")
    assert not SpotifyClient().has_write_scope()


def test_a_profiles_sign_in_uses_its_code_too(web, spotify, monkeypatch, tmp_path):
    import json
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / ".spotify_cache_profile_2").write_text(json.dumps(_old(web)))
    monkeypatch.setattr(web.metadata_registry, "get_spotify_client_for_profile", lambda _p: _Client())
    page = web._complete_profile_spotify_auth(2, "fresh")
    assert "now connected" in page and spotify["asked"] == ["fresh"]


def test_a_token_of_another_app_counts_as_none(web, spotify):
    from core.spotify_token_cache import DatabaseTokenCache
    cache = DatabaseTokenCache(config_manager)
    cache.save_token_to_cache({"access_token": "at"})
    assert cache.get_cached_token()["access_token"] == "at"
    config_manager.config_data["spotify"]["client_id"] = OTHER
    assert cache.get_cached_token() is None
    # put back by hand, it's there again
    config_manager.config_data["spotify"]["client_id"] = f' "{ID}" '
    assert cache.get_cached_token()["access_token"] == "at"
    # one saved before this carries no mark and stays good
    config_manager.config_data["spotify"].update(client_id=OTHER, token_info={"access_token": "older"})
    assert cache.get_cached_token()["access_token"] == "older"


def test_disconnect_really_drops_the_sign_in(web, spotify):
    from core.spotify_token_cache import DatabaseTokenCache
    cache = DatabaseTokenCache(config_manager)
    cache.save_token_to_cache({"access_token": "at"})
    cache.clear()
    assert cache.get_cached_token() is None and not config_manager.get("spotify.token_info")
    # and an import can write one into the emptied place
    config_manager.apply_config_dict({"spotify": {"token_info": {"access_token": "moved"}}})
    assert cache.get_cached_token()["access_token"] == "moved"


def test_the_sign_in_is_kept_locked(spotify):
    data = {"spotify": {"token_info": {"access_token": "at"}}}
    kept = config_manager._encrypt_sensitive(data)
    assert kept["spotify"]["token_info"].startswith("gAAAAA")
    assert config_manager._decrypt_sensitive(kept) == data
