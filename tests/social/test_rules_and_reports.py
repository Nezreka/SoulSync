"""the rules everybody agrees to once, blocking anybody, and telling the people
who run metasync: nothing goes out before a yes, and nothing more goes into a
report than what somebody picked"""

from __future__ import annotations

import logging

import pytest
from flask import Flask, g

from api import playlist_catalog as api_catalog
from api import social as api_social
from api import social_messages as api_messages
from core.social import metasync_social as MS
from core.social import reports, rules
from tests.social.test_messages import Server, metasync, two  # noqa: F401 - fixtures


@pytest.fixture
def client(two, monkeypatch):  # noqa: F811
    """alice's server, with alice signed in. nobody has agreed to anything"""
    alice, bob = two
    for part in (api_social, api_messages, api_catalog):
        part.configure(get_database=lambda: None, config_manager=alice.config, get_player_database=lambda: alice.db)
    monkeypatch.setattr(api_messages.message_worker, "_worker", None)
    monkeypatch.setattr(api_social, "_actor", lambda raw: (1, None))
    monkeypatch.setattr(api_catalog, "_pid", lambda: 1)
    app = Flask(__name__)
    for part in (api_social, api_messages, api_catalog):
        app.register_blueprint(part.create_blueprint())

    @app.before_request
    def _who():
        g.profile_id = 1

    c = app.test_client()
    c.alice, c.bob, c.metasync = alice, bob, alice.metasync
    c.node = {}         # path -> (ok, answer), before the made-up metasync is asked

    def call(config, method, path, **kw):
        if path in c.node:
            c.metasync.asks.append((method, path, kw.get("json") or kw.get("params") or {}))
            return c.node[path]
        return c.metasync.call(config, method, path, **kw)

    monkeypatch.setattr(MS.CAT, "_call", call)
    return c


def _asked(client, path):
    return [said for _, p, said in client.metasync.asks if p == path]


# ── the rules ────────────────────────────────────────────────────────────

def test_nothing_goes_out_before_the_yes_and_everything_after(client):
    alice = client.alice
    published = len(_asked(client, "/local/social/profile"))
    refused = [
        client.post("/api/social/profile/save", json={"enabled": True, "bio": "hello"}),
        client.post("/api/social/friends/request", json={"target_handle": "carol"}),
        client.post("/api/social/messages/send", json={"handle": "bob", "text": "hi"}),
    ]
    for said in refused:
        assert said.status_code == 409 and said.get_json()["code"] == "rules"
        # a page or an app from before the rules shows this sentence
        assert "update this app" in said.get_json()["message"]
    assert alice.row["bio"] != "hello" and not client.metasync.boxes
    assert len(_asked(client, "/local/social/profile")) == published
    assert not _asked(client, "/local/social/friends/request")

    shown = client.get("/api/social/rules").get_json()
    assert shown["accepted"] is False and len(shown["rules"]) == 4 and shown["terms_url"].startswith("https://")
    assert client.post("/api/social/rules/accept", json={"version": shown["version"]}).status_code == 200
    assert client.get("/api/social/rules").get_json()["accepted"] is True
    client.node["/local/social/friends/request"] = (True, {"ok": True, "result": {"friendship_id": "f1"}})
    for path, body in (("profile/save", {"enabled": True, "bio": "hello"}), ("friends/request", {"target_handle": "carol"}),
                       ("messages/send", {"handle": "bob", "text": "hi"})):
        assert client.post(f"/api/social/{path}", json=body).status_code == 200, path
    assert alice.row["bio"] == "hello" and len(client.metasync.boxes) == 1


def test_switching_off_needs_no_yes(client):
    assert client.post("/api/social/profile/save", json={"enabled": False}).status_code == 200
    assert client.alice.row["enabled"] is False
    # and what's only kept here is nobody's to see
    assert client.post("/api/social/profile/save", json={"bio": "a draft"}).status_code == 200


def test_new_rules_are_asked_about_again(client, monkeypatch):
    rules.accept(client.alice.db, 1)
    assert rules.accepted(client.alice.db, 1) and not rules.accepted(client.alice.db, 2)
    monkeypatch.setattr(rules, "VERSION", rules.VERSION + 1)
    assert not rules.accepted(client.alice.db, 1)
    # a yes to the old ones, from a page that was open the whole time
    assert client.post("/api/social/rules/accept", json={"version": rules.VERSION - 1}).status_code == 409
    assert not rules.accepted(client.alice.db, 1)


def test_a_playlist_goes_into_the_catalog_after_the_yes_only(client, monkeypatch):
    done = []
    monkeypatch.setattr(api_catalog.SL, "playlist_row", lambda db, link: {"id": 5})
    monkeypatch.setattr(api_catalog.CAT, "set_published",
                        lambda db, config, pid, playlist, on: done.append(on) or {"published": on})
    ask = lambda on: client.post("/api/playlist-catalog/publish", json={"playlist_id": 5, "published": on})  # noqa: E731
    first = ask(True)
    assert (first.status_code, first.get_json()["code"]) == (409, "rules") and not done
    assert ask(False).status_code == 200        # out is always allowed
    rules.accept(client.alice.db, 1)
    assert ask(True).status_code == 200 and done == [False, True]


# ── blocking ─────────────────────────────────────────────────────────────

def test_anybody_can_be_blocked_by_name(client):
    client.node["/local/social/friends/block"] = (True, {"ok": True, "result": {"status": "blocked", "friendship_id": "f9"}})
    said = client.post("/api/social/friends/block", json={"target_handle": "@Carol"})
    assert said.status_code == 200 and said.get_json()["status"] == "blocked"
    (asked,) = _asked(client, "/local/social/friends/block")
    assert asked == {"profile_key": client.alice.row["profile_key"], "target_handle": "carol"}
    assert client.post("/api/social/friends/block", json={"target_handle": "alice"}).status_code == 400
    assert client.post("/api/social/friends/block", json={"target_handle": "../x"}).status_code == 404


@pytest.mark.parametrize("missing", ["no_catalog", "not_supported"])
def test_an_older_metasync_blocks_a_friend_and_says_it_cannot_block_a_stranger(client, missing):
    client.node["/local/social/friends/block"] = (False, {"error": missing})
    client.node["/local/social/friends/request"] = (True, {"ok": True, "result": {"status": "accepted", "friendship_id": "f7"}})
    client.node["/local/social/friends/respond"] = (True, {"ok": True, "result": {"status": "blocked"}})
    assert client.post("/api/social/friends/block", json={"target_handle": "bob"}).status_code == 200
    (asked,) = _asked(client, "/local/social/friends/respond")
    assert (asked["friendship_id"], asked["action"]) == ("f7", "block")
    # asking a stranger would send them a friend request
    said = client.post("/api/social/friends/block", json={"target_handle": "carol"})
    assert said.status_code == 502 and "newer MetaSync" in said.get_json()["message"]
    assert len(_asked(client, "/local/social/friends/request")) == 1


# ── reports ──────────────────────────────────────────────────────────────

def _reports(client):
    return _asked(client, "/local/social/reports")


def test_a_person_and_a_playlist(client):
    client.node["/local/social/reports"] = (True, {"ok": True, "result": {"ok": True}})
    key = client.alice.row["profile_key"]
    assert client.post("/api/social/report", json={"target_handle": "carol", "reason": "hate", "note": " the bio \r\n"}).status_code == 200
    assert client.post("/api/playlist-catalog/report", json={"catalog_id": "c1", "reason": "spam"}).status_code == 200
    assert _reports(client) == [
        {"kind": "profile", "handle": "carol", "reason": "hate", "note": "the bio", "profile_key": key},
        {"kind": "playlist", "playlist_id": "c1", "reason": "spam", "profile_key": key}]


def test_somebody_without_a_profile_reports_a_playlist_too(client):
    client.node["/local/social/reports"] = (True, {"ok": True, "result": {"ok": True}})
    client.alice.db.delete_social_profile(1)
    assert client.post("/api/playlist-catalog/report", json={"catalog_id": "c1", "reason": "spam"}).status_code == 200
    assert "profile_key" not in _reports(client)[0]
    assert client.alice.db.get_social_profile(1) is None        # and doesn't get one by it


def _talk(client):
    alice, bob = client.alice, client.bob
    alice.say(bob, "please stop")
    bob.look()
    for text in ("no", "never", "something kind"):
        bob.say(alice, text)
    alice.look()
    return {m["body"]: m["id"] for m in alice.store.page(1, bob.sin)}


def test_only_the_ticked_messages_go_along_word_for_word_from_here(client, caplog):
    client.node["/local/social/reports"] = (True, {"ok": True, "result": {"ok": True}})
    ids = _talk(client)
    caplog.set_level(logging.DEBUG)
    said = client.post("/api/social/messages/report", json={
        "handle": "bob", "reason": "harassment", "ids": [ids["never"], ids["please stop"], ids["never"]],
        "messages": [{"mine": False, "text": "made up", "sent_at": "x"}]})
    assert said.status_code == 200
    (sent,) = _reports(client)
    assert [(m["mine"], m["text"]) for m in sent["messages"]] == [(True, "please stop"), (False, "never")]
    assert (sent["kind"], sent["handle"]) == ("messages", "bob")
    assert "something kind" not in str(sent) and "made up" not in str(sent)
    assert "never" not in caplog.text and "please stop" not in caplog.text


def test_messages_of_somebody_else_or_too_many_stay_here(client):
    ids = _talk(client)
    client.alice.store.receive(1, "other", "sp_carol", "text", "a secret", 1.0, 1.0)
    ask = lambda **k: client.post("/api/social/messages/report", json={"handle": "bob", "reason": "spam", **k})  # noqa: E731
    for bad in ({"ids": ["other"]}, {"ids": [ids["no"], "gone"]}, {"ids": []}, {},
                {"ids": [ids["no"]], "reason": "boring"}, {"ids": [ids["no"]], "note": "x" * 501}):
        said = ask(**bad)
        assert said.status_code == 400 and said.get_json()["message"], bad
    assert client.post("/api/social/messages/report", json={"handle": "carol", "reason": "spam", "ids": ["other"]}).status_code == 404
    # every one of them real, and one too many
    for n in range(reports.MESSAGES_MAX + 1):
        client.alice.store.receive(1, f"r{n}", client.bob.sin, "text", f"no {n}", float(n), float(n))
    real = [f"r{n}" for n in range(reports.MESSAGES_MAX + 1)]
    said = ask(ids=real)
    assert said.status_code == 400 and "Up to 10" in said.get_json()["message"]
    assert not _reports(client)
    client.node["/local/social/reports"] = (True, {"ok": True, "result": {"ok": True}})
    assert ask(ids=real[1:]).status_code == 200 and len(_reports(client)[0]["messages"]) == 10


def test_no_api_key_reports_messages(client, monkeypatch):
    import api.auth
    ids = _talk(client)
    monkeypatch.setattr(api.auth, "matched_api_key", lambda: {"id": 1})
    assert client.post("/api/social/messages/report",
                       json={"handle": "bob", "reason": "spam", "ids": [ids["no"]]}).status_code == 403


@pytest.mark.parametrize("answer, words", [
    ("no_catalog", "newer MetaSync"), ("not_supported", "newer MetaSync"), ("node_unreachable", "didn't answer"),
    ("rate_limited", "a minute"), ("not_found", "wasn't found")])
def test_a_report_that_did_not_arrive_says_so(client, answer, words):
    client.node["/local/social/reports"] = (False, {"error": answer})
    said = client.post("/api/social/report", json={"target_handle": "carol", "reason": "spam"})
    assert said.status_code == 502 and words in said.get_json()["message"]


# ── taken down ───────────────────────────────────────────────────────────

def test_a_profile_taken_down_knocks_like_a_new_one_until_it_may_come_back(client):
    alice, db = client.alice, client.alice.db
    assert alice.row["sin_profile_id"] and alice.row["friend_code"] is not None or alice.row["last_synced_at"]
    client.node["/local/social/profile"] = (False, {"error": "profile_removed"})
    said = alice.sync()
    assert said["code"] == "profile_removed" and "after a report" in said["error"]
    row = db.get_social_profile(1)
    assert (row["sin_profile_id"], row["last_synced_at"], row["friend_code"]) == (None, None, None)
    assert "after a report" in row["last_error"] and row["enabled"]
    # the next day, still down: it asks again and stays put
    alice.sync()
    # allowed again
    del client.node["/local/social/profile"]
    assert alice.sync()["ok"] is True
    assert "owner_proof" in _asked(client, "/local/social/profile")[-1]
    row = db.get_social_profile(1)
    assert row["sin_profile_id"] and row["last_error"] is None


def test_switching_off_what_was_taken_down_is_done(client):
    client.node["/local/social/profile"] = (False, {"error": "profile_removed"})
    assert MS.hide_profile(client.alice.db, client.alice.config, 1) == {"ok": True}
    # and it can be deleted here: there's nothing left there
    assert MS.delete_profile(client.alice.db, client.alice.config, 1) == {"ok": True}
    assert client.alice.db.get_social_profile(1) is None
