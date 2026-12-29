"""identity, encryption at rest, sync + the reclaim flow against a
faked node (the catalog client's transport seam, scripted per test)"""

from __future__ import annotations

import base64
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

from core.player import playlist_catalog as CAT
from core.settings import ConfigManager
from core.social import metasync_social as MS
from database.music_database import MusicDatabase
from database.player_database import PlayerDatabase


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music.db"))
    monkeypatch.setenv("SOULSYNC_CONFIG_PATH", str(tmp_path / "config.json"))
    cm = ConfigManager(str(tmp_path / "config.json"))
    cm.set("metasync.node_url", "http://node.test:8790")
    cm.set("metasync.local_api_key", "local-key")
    return cm


@pytest.fixture
def player_db(tmp_path):
    return PlayerDatabase(str(tmp_path / "player.db"))


@pytest.fixture
def music_db(tmp_path):
    return MusicDatabase(str(tmp_path / "music.db"))


class FakeNode:
    """scripts CAT._call: records (method, path, body), answers per path"""

    def __init__(self, monkeypatch):
        self.calls = []
        self.answers = {}
        monkeypatch.setattr(CAT, "_call", self._call)

    def _call(self, config, method, path, **kw):
        body = kw.get("json") or kw.get("params") or {}
        self.calls.append((method, path, body))
        answer = self.answers.get((method, path))
        if callable(answer):
            answer = answer(method, path, body)
        ok, said = answer if answer is not None else (True, {})
        # a change is answered the way the node does it (service._social_write)
        return ok, {"ok": True, "pools": [{"pool": "sin", "ok": True}], "result": said} if ok and method != "GET" else said

    def calls_to(self, path):
        return [c for c in self.calls if c[1] == path]


def _b64url_decode(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def test_identity_made_once_and_private_key_never_plaintext(player_db, config, tmp_path):
    row = MS.ensure_local_profile(player_db, config, 5)
    assert len(row["profile_key"]) == 64
    int(row["profile_key"], 16)  # hex
    public = _b64url_decode(row["owner_public_key"])
    assert len(public) == 32
    assert row["owner_private_key_enc"].startswith("gAAAAA")  # a Fernet token

    again = MS.ensure_local_profile(player_db, config, 5)
    assert again["profile_key"] == row["profile_key"]
    assert again["owner_public_key"] == row["owner_public_key"]

    raw = (tmp_path / "player.db").read_bytes()
    seed = MS._owner_key(config, row).private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    assert seed not in raw
    assert base64.urlsafe_b64encode(seed).rstrip(b"=") not in raw
    # and the stored public key really is the pair of the stored seed
    derived = MS._owner_key(config, row).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    assert derived == public


def test_first_publish_signs_create_proof(player_db, music_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    node.answers[("POST", "/local/social/profile")] = (
        True, {"id": "sin-1", "friend_code": "SS-AAAA-BBBB"})
    pid = music_db.create_profile("Pub")
    player_db.create_social_profile(pid, profile_key="k" * 64)
    player_db.update_social_profile(pid, enabled=True, handle="pub", display_name="Pub")
    result = MS.sync_profile(player_db, music_db, config, pid)
    assert result["ok"] is True
    body = node.calls_to("/local/social/profile")[0][2]
    proof = body["owner_proof"]
    row = player_db.get_social_profile(pid)
    message = f"create:{row['profile_key']}:pub:{proof['timestamp']}".encode()
    Ed25519PublicKey.from_public_bytes(_b64url_decode(row["owner_public_key"])).verify(
        _b64url_decode(proof["signature"]), message)  # raises if wrong
    assert row["sin_profile_id"] == "sin-1"
    assert row["friend_code"] == "SS-AAAA-BBBB"
    assert result["profile"]["synced"] is True
    assert "owner_private_key_enc" not in result["profile"]
    # the profile_key is the bearer token that names this profile to
    # the node: it never leaves the server either (the friend_code —
    # public by design — stays)
    assert "profile_key" not in result["profile"]
    assert result["profile"]["friend_code"] == "SS-AAAA-BBBB"


def test_reclaim_on_rotation_refusal_then_retry(player_db, music_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    pid = music_db.create_profile("Mover")
    row = MS.ensure_local_profile(player_db, config, pid)
    old_key = row["profile_key"]
    player_db.update_social_profile(pid, enabled=True, handle="mover",
                                    sin_profile_id="sin-9", last_synced_at=1.0)

    state = {"published": 0}

    def publish(method, path, body):
        state["published"] += 1
        if state["published"] == 1:
            # what SIN actually answers after a portal-key rotation:
            # the profile is invisible under the new publisher, the
            # publish lands in the create branch, and no owner proof
            # rides a re-publish
            return False, {"error": "owner_proof_required"}
        return True, {"id": "sin-9", "friend_code": "SS-CCCC-DDDD"}

    def reclaim(method, path, body):
        # the signature must verify over the exact §3.2 message
        message = (f"reclaim:sin-9:{body['new_profile_key']}:{body['timestamp']}:"
                   f"{body['nonce']}").encode()
        Ed25519PublicKey.from_public_bytes(_b64url_decode(row["owner_public_key"])).verify(
            _b64url_decode(body["signature"]), message)
        return True, {"id": "sin-9"}

    node.answers[("POST", "/local/social/profile")] = publish
    node.answers[("POST", "/local/social/profile/reclaim")] = reclaim

    result = MS.sync_profile(player_db, music_db, config, pid)
    assert result["ok"] is True and result.get("reclaimed") is True
    saved = player_db.get_social_profile(pid)
    assert saved["profile_key"] != old_key  # the new key was kept
    reclaim_body = node.calls_to("/local/social/profile/reclaim")[0][2]
    assert saved["profile_key"] == reclaim_body["new_profile_key"]
    retry_body = node.calls_to("/local/social/profile")[1][2]
    assert retry_body["profile_key"] == saved["profile_key"]
    assert "owner_proof" not in retry_body  # not a first publish any more


def test_no_reclaim_on_a_plain_409(player_db, music_db, config, monkeypatch):
    # a generic 409 (handle_taken is one) must NOT trigger the
    # one-shot reclaim: reclaiming can't fix it and would burn the
    # profile's recovery path
    node = FakeNode(monkeypatch)
    node.answers[("POST", "/local/social/profile")] = (False, {"error": "handle_taken"})
    pid = music_db.create_profile("Taken")
    MS.ensure_local_profile(player_db, config, pid)
    player_db.update_social_profile(pid, enabled=True, handle="taken",
                                    sin_profile_id="sin-7", last_synced_at=1.0)
    result = MS.sync_profile(player_db, music_db, config, pid)
    assert result["ok"] is False
    assert node.calls_to("/local/social/profile/reclaim") == []


def test_no_reclaim_without_sin_id(player_db, music_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    node.answers[("POST", "/local/social/profile")] = (False, {"error": "http_404"})
    pid = music_db.create_profile("New")
    player_db.create_social_profile(pid, profile_key="k" * 64)
    player_db.update_social_profile(pid, enabled=True, handle="new")
    result = MS.sync_profile(player_db, music_db, config, pid)
    assert result["ok"] is False
    assert node.calls_to("/local/social/profile/reclaim") == []
    assert player_db.get_social_profile(pid)["last_error"]


def test_friends_refreshes_accepted_count(player_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    node.answers[("GET", "/local/social/friends")] = (
        True, {"friends": [{"id": "a"}, {"id": "b"}], "incoming": [], "outgoing": []})
    MS.ensure_local_profile(player_db, config, 9)
    # never sent there: nobody can know it, so nobody is asked
    assert MS.friends(player_db, config, 9)["friends"] == [] and node.calls == []
    player_db.update_social_profile(9, sin_profile_id="sin-9")
    answer = MS.friends(player_db, config, 9)
    assert len(answer["friends"]) == 2
    assert player_db.get_social_profile(9)["accepted_friend_count"] == 2


def test_delete_keeps_local_row_when_the_node_delete_fails(player_db, config, monkeypatch):
    # the local row holds the ONLY owner key: deleting it while the
    # SIN profile still exists would orphan that identity forever.
    # a failed remote delete keeps the row and says so
    node = FakeNode(monkeypatch)
    node.answers[("DELETE", "/local/social/profile")] = (False, {"error": "node_unreachable"})
    MS.ensure_local_profile(player_db, config, 4)
    player_db.update_social_profile(4, sin_profile_id="sin-4")
    result = MS.delete_profile(player_db, config, 4)
    assert result["ok"] is False
    assert player_db.get_social_profile(4) is not None


def test_delete_removes_local_row_when_node_says_gone(player_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    node.answers[("DELETE", "/local/social/profile")] = (False, {"error": "not_found"})
    node.answers[("POST", "/local/social/profile/reclaim")] = (False, {"error": "not_found"})
    MS.ensure_local_profile(player_db, config, 4)
    player_db.update_social_profile(4, sin_profile_id="sin-4")
    result = MS.delete_profile(player_db, config, 4)
    assert result["ok"] is True
    assert player_db.get_social_profile(4) is None


def test_delete_purely_local_profile_needs_no_node(player_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    MS.ensure_local_profile(player_db, config, 4)  # never synced: no sin id
    result = MS.delete_profile(player_db, config, 4)
    assert result["ok"] is True
    assert player_db.get_social_profile(4) is None
    assert node.calls_to("/local/social/profile") == []


def test_unconfigured_node_is_a_clean_error(player_db, music_db, config, monkeypatch):
    config.set("metasync.node_url", "")
    pid = music_db.create_profile("Off")
    result = MS.sync_profile(player_db, music_db, config, pid)
    assert result["ok"] is False
    assert "MetaSync" in result["error"]


def test_payload_carries_snapshot_and_no_playlists(player_db, music_db, config):
    pid = music_db.create_profile("Shape")
    row = MS.ensure_local_profile(player_db, config, pid)
    payload = MS.build_payload(player_db, music_db, config, row, snapshot={"period_30d": {}})
    assert payload["stats_snapshot"] == {"period_30d": {}}
    assert payload["playlist_entry_keys"] == []
    assert payload["owner_public_key"] == row["owner_public_key"]
    json.dumps(payload)  # the whole payload must be JSON-shaped


def _out_there(player_db, config, pid, **kw):
    MS.ensure_local_profile(player_db, config, pid)
    return player_db.update_social_profile(pid, enabled=True, handle="ann", display_name="Ann", bio="hello",
                                           sin_profile_id=f"sin-{pid}", last_synced_at=1.0, **kw)


def test_not_found_after_a_new_portal_key_is_not_gone(player_db, config, monkeypatch):
    # metasync says "not found" to a server whose key was changed. believing
    # that would throw away the only key to a page that's still up
    node = FakeNode(monkeypatch)
    row = _out_there(player_db, config, 4)
    # and the node hands "not found" on as a yes
    assert MS.delete_profile(player_db, config, 4)["ok"] is True
    assert [c[0] for c in node.calls] == ["DELETE", "POST", "DELETE"]
    assert node.calls[0][2]["profile_key"] == row["profile_key"] != node.calls[2][2]["profile_key"]
    assert player_db.get_social_profile(4) is None


def test_switched_off_here_is_off_there(player_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    _out_there(player_db, config, 4, visibility="public", show_now_playing=True)
    player_db.update_social_profile(4, enabled=False)
    assert MS.hide_profile(player_db, config, 4)["ok"] is True
    (_, _, sent), = node.calls
    assert sent["visibility"] == "friends_only" and sent["bio"] == ""
    assert not (sent["show_now_playing"] or sent["show_top_plays"] or sent["show_playlists"])
    assert sent["stats_snapshot"] == {} and sent["playlist_entry_keys"] == []
    row = player_db.get_social_profile(4)
    assert row["visibility"] == "public" and row["bio"] == "hello"     # as it was, for next time
    assert MS.hide_profile(player_db, config, 4)["ok"] is True and len(node.calls) == 1   # once is enough


def test_the_daily_pass_finishes_what_metasync_did_not_hear(player_db, music_db, config, monkeypatch):
    from core.social import snapshots
    node = FakeNode(monkeypatch)
    node.answers[("POST", "/local/social/profile")] = (False, {"error": "node_unreachable"})
    pid = music_db.create_profile("Ann")
    _out_there(player_db, config, pid)
    player_db.update_social_profile(pid, enabled=False)
    assert MS.hide_profile(player_db, config, pid)["ok"] is False
    del node.answers[("POST", "/local/social/profile")]
    snapshots.rebuild_all_enabled(player_db, music_db, config)
    assert node.calls[-1][2]["visibility"] == "friends_only"
    before = len(node.calls)
    snapshots.rebuild_all_enabled(player_db, music_db, config)
    assert len(node.calls) == before                                    # hidden: left alone


def test_somebody_not_allowed_any_more_is_taken_off(player_db, music_db, config, monkeypatch):
    from core.social import access, snapshots
    node = FakeNode(monkeypatch)
    pid = music_db.create_profile("Kid")
    _out_there(player_db, config, pid)
    monkeypatch.setattr(access, "allowed", lambda db, p: False)
    snapshots.rebuild_all_enabled(player_db, music_db, config)
    assert node.calls[-1][2]["visibility"] == "friends_only"


def test_a_deleted_profile_takes_its_page_along(player_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    node.answers[("DELETE", "/local/social/profile")] = (False, {"error": "node_unreachable"})
    row = _out_there(player_db, config, 4)
    monkeypatch.setattr(MS.threading, "Thread", lambda target, args, daemon: type("T", (), {
        "start": lambda self: target(*args)})())
    MS.profile_removed(player_db, config, 4)
    player_db.delete_profile_data(4)
    assert player_db.list_social_profiles() == []                       # gone from here
    kept, = player_db.removed_social_profiles()                         # but for its key
    assert kept["owner_private_key_enc"] == row["owner_private_key_enc"]
    del node.answers[("DELETE", "/local/social/profile")]
    node.answers[("POST", "/local/social/profile/reclaim")] = (False, {"error": "not_found"})
    MS.finish_removals(player_db, config)
    assert player_db.removed_social_profiles() == []
    # the next one with that number starts from nothing
    assert player_db.get_social_profile(4) is None


def test_only_what_is_shared_leaves_the_house(player_db, music_db, config, monkeypatch):
    monkeypatch.setattr(MS, "_published_entry_keys", lambda db, pid: ["one"])
    row = _out_there(player_db, config, 1)
    out = MS.build_payload(player_db, music_db, config, row)
    assert out["stats_snapshot"]["period_30d"]["play_count"] == 0 and out["playlist_entry_keys"] == ["one"]
    out = MS.build_payload(player_db, music_db, config, {**row, "show_top_plays": False, "show_playlists": False})
    assert out["stats_snapshot"] == {} and out["playlist_entry_keys"] == []


@pytest.mark.parametrize("handle", ["../catalog/search", "a?as_profile_key=x", "x", "Name With Spaces", ""])
def test_a_handle_is_a_handle_before_it_is_an_address(config, monkeypatch, handle):
    node = FakeNode(monkeypatch)
    assert MS.get_by_handle(config, handle)["ok"] is False
    assert node.calls == []


def test_a_metasync_from_before_social_is_told_apart(player_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    node.answers[("POST", "/local/social/profile")] = (False, {"error": CAT.NO_CATALOG})
    _out_there(player_db, config, 1)
    assert "newer MetaSync" in MS.hide_profile(player_db, config, 1)["error"]


def test_a_friend_is_let_go_by_handle(player_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    _out_there(player_db, config, 4)
    node.answers[("POST", "/local/social/friends/request")] = (True, {"ok": True, "status": "accepted",
                                                                      "friendship_id": "f7"})
    assert MS.unfriend(player_db, config, 4, "bob").get("ok") is not False
    assert node.calls_to("/local/social/friends/remove")[-1][2]["friendship_id"] == "f7"


def test_the_first_save_brings_the_friend_code_home(player_db, music_db, config, monkeypatch):
    node = FakeNode(monkeypatch)
    node.answers[("POST", "/local/social/profile")] = (True, {"id": "sin-1", "friend_code": "SS-AAAA-BBBB"})
    node.answers[("POST", "/local/social/profile/rotate-code")] = (True, {"friend_code": "SS-CCCC-DDDD"})
    MS.ensure_local_profile(player_db, config, 1)
    player_db.update_social_profile(1, enabled=True, handle="ann", display_name="Ann")
    out = MS.sync_profile(player_db, music_db, config, 1)
    assert out["profile"]["friend_code"] == "SS-AAAA-BBBB" and out["profile"]["synced"]
    assert player_db.get_social_profile(1)["sin_profile_id"] == "sin-1"
    assert MS.rotate_code(player_db, config, 1)["friend_code"] == "SS-CCCC-DDDD"


@pytest.mark.parametrize("rest", [
    "stats_snapshot.period_30d.top_artists[8].mbid must be a string of at most 64 chars', 'and more']}",
    "stats_snapshot.period_30d.top_artists[8].mbid must be a string of at most 64 chars",      # cut short
])
def test_a_refusal_says_what_was_wrong(rest):
    said = MS._fail({"error": "invalid_social_profile", "pools": [
        {"pool": "ssync", "ok": False, "code": "invalid_social_profile",
         "error": "pool ssync social profile publish failed: HTTP 400 "
                  "{'error': 'invalid_social_profile', 'details': ['" + rest}]})
    assert said["code"] == "invalid_social_profile"
    assert said["error"] == ("MetaSync didn't accept part of it (stats_snapshot.period_30d.top_artists[8].mbid "
                             "must be a string of at most 64 chars)")


def test_a_refusal_without_details_is_still_words():
    assert MS._fail({"error": "invalid_social_profile"})["error"] == "MetaSync didn't accept part of it"
