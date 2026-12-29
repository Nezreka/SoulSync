"""the list of what this server can do (api/bootstrap.py, #3142): it only says
what is really there, and only to somebody who belongs here."""

from __future__ import annotations

import pytest

from core.api_contract import API_FEATURES, build_bootstrap_payload

web_server = pytest.importorskip("web_server")


def test_every_feature_is_a_route_of_the_real_server():
    routes = {rule.rule for rule in web_server.app.url_map.iter_rules()}
    assert not {name: route for name, route in API_FEATURES.items() if route not in routes}


def test_a_feature_without_its_route_is_not_promised():
    said = build_bootstrap_payload(["/api/player/explore", "/api/other"], server_version="3.7.6",
                                   sides={"music": True, "games": False})
    assert said["api"] == {"version": 1, "features": ["music.explore"]}
    assert said["server"] == {"version": "3.7.6", "sides": {"music": True, "games": False}}


def test_the_names_an_app_out_there_asks_for_stay():
    """add to this list, never take away: an old app keeps asking"""
    assert {"api.bootstrap", "music.explore", "music.favorites", "music.playlist_folders", "music.credits",
            "music.blend", "music.endless", "music.hear", "music.shared_playlists", "player.skins",
            "friends.servers", "friends.profiles", "guide.favorites"} <= set(API_FEATURES)


def test_signed_in_and_paired_only(monkeypatch):
    from core.connect.device_access import device_access
    from core.permissions import declared_access
    view = web_server.app.view_functions["bootstrap_contract.get_health_bootstrap"]
    assert declared_access(view)[0] == "signed_in"
    assert device_access(view) == "playback"
    from core.security.session_profile import no_profile_request_is_blocked
    assert no_profile_request_is_blocked("/api/health/bootstrap", "GET")


def test_what_it_answers(monkeypatch):
    from core import sides
    monkeypatch.setattr(sides, "off_sides", lambda: ["games"])
    with web_server.app.test_client() as client:
        said = client.get("/api/health/bootstrap")
    assert said.status_code == 200 and said.headers["Cache-Control"] == "no-store"
    body = said.get_json()
    assert body["api"]["features"] == list(API_FEATURES)
    assert body["server"]["sides"]["games"] is False and body["server"]["sides"]["music"] is True
    assert web_server.SOULSYNC_VERSION.startswith(body["server"]["version"])

def test_the_key_is_the_one_whoami_answers_are_signed_with():
    """an app keeps it, and takes another address only when this server answers there"""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from core.connect.identity import b64url_decode
    with web_server.app.test_client() as client:
        key = client.get("/api/health/bootstrap").get_json()["server"]["key"]
        said = client.get("/api/devices/whoami?c=" + "a" * 32).get_json()
    Ed25519PublicKey.from_public_bytes(b64url_decode(key)).verify(
        b64url_decode(said["sig"]), f"soulsync-whoami-v1\n{'a' * 32}\n{said['public_url']}".encode())


def test_no_key_is_no_reason_to_answer_nothing(monkeypatch):
    import core.connect.server_key as identity

    def broken(*_a, **_k):
        raise RuntimeError("the database is locked")
    monkeypatch.setattr(identity, "server_identity", broken)
    with web_server.app.test_client() as client:
        said = client.get("/api/health/bootstrap")
    assert said.status_code == 200 and "key" not in said.get_json()["server"]
