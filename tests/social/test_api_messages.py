"""api/social_messages.py: what the pages and the apps get, and who gets nothing"""

from __future__ import annotations

import pytest
from flask import Flask, g

from api import social as api_social
from api import social_messages as api
from core.social import messages as M
from tests.social.test_messages import Server, metasync, two  # noqa: F401 - fixtures


@pytest.fixture
def client(two, monkeypatch):  # noqa: F811
    """alice's server, with alice signed in"""
    alice, bob = two
    for part in (api_social, api):
        part.configure(get_database=lambda: None, config_manager=alice.config, get_player_database=lambda: alice.db)
    monkeypatch.setattr(api.message_worker, "_worker", None)
    api_social.rules.accept(alice.db, 1)
    app = Flask(__name__)
    app.register_blueprint(api.create_blueprint())
    app.config["who"] = 1

    @app.before_request
    def _who():
        g.profile_id = app.config["who"]

    c = app.test_client()
    c.alice, c.bob = alice, bob
    return c


def _with(client, handle="bob", **q):
    return client.get(f"/api/social/messages/with/{handle}", query_string=q).get_json()


def test_a_conversation(client):
    alice, bob = client.alice, client.bob
    said = client.post("/api/social/messages/send", json={"handle": "bob", "text": "hi", "id": None}).get_json()
    assert said["message"]["state"] == "sent" and said["message"]["mine"] is True
    bob.look()
    bob.say(alice, "hello you")
    alice.look()
    talk = _with(client)
    assert [(m["mine"], m["text"], m["state"]) for m in talk["messages"]] == [(True, "hi", "delivered"), (False, "hello you", None)]
    assert talk["person"]["can"] == "yes" and talk["state"] == "on" and talk["more"] is False
    assert len(talk["safety_code"].split()) == 12
    assert client.get("/api/social/messages/unread").get_json() == {"on": True, "unread": 1}
    listed = client.get("/api/social/messages").get_json()
    assert listed["unread"] == 1 and listed["conversations"][0]["last"]["text"] == "hello you"
    assert [f["handle"] for f in listed["friends"]] == ["bob"]
    assert client.post("/api/social/messages/read", json={"handle": "bob", "n": talk["messages"][-1]["n"]}).status_code == 200
    assert client.get("/api/social/messages/unread").get_json()["unread"] == 0


def test_no_key_and_no_key_name_ever_leaves(client):
    client.post("/api/social/messages/send", json={"handle": "bob", "text": "hi"})
    client.post("/api/social/messages/settings", json={"new_key": True})
    for path in ("/api/social/messages", "/api/social/messages/with/bob", "/api/social/messages/unread"):
        said = client.get(path).get_data(as_text=True)
        assert "private" not in said and "profile_key" not in said and "gAAAAA" not in said
        assert client.alice.row["profile_key"] not in said


def test_older_ones_come_in_pages(client):
    for i in range(60):
        client.alice.store.receive(1, f"m{i}", client.bob.sin, "text", str(i), 1.0, 1.0)
    client.alice.peer(client.bob)
    last = _with(client)
    assert len(last["messages"]) == 50 and last["more"] is True and last["messages"][-1]["text"] == "59"
    first = _with(client, before=last["messages"][0]["n"])
    assert [m["text"] for m in first["messages"]] == [str(i) for i in range(10)] and first["more"] is False


def test_the_words_when_it_does_not_work(client, metasync):  # noqa: F811
    alice, bob = client.alice, client.bob
    client.post("/api/social/messages/send", json={"handle": "bob", "text": "hi"})
    M.turn(bob.db, bob.config, bob.row, False)
    bob.sync()
    alice.peer(bob)
    assert _with(client)["person"]["why_not"] == "They have not turned on messaging yet."
    metasync.unfriend(alice.sin, bob.sin)
    alice.db.update_social_profile(1)       # nothing changed here
    alice.store.no_friend(1, bob.sin)
    talk = _with(client)
    assert talk["person"]["why_not"] == "You are no longer friends." and len(talk["messages"]) == 1
    refused = client.post("/api/social/messages/send", json={"handle": "bob", "text": "hi"})
    assert refused.status_code == 400 and refused.get_json()["error"] == "You are no longer friends."
    assert client.get("/api/social/messages/with/nobody").status_code == 404
    assert client.get("/api/social/messages/with/..").status_code == 404


def test_without_metasync_there_is_nothing(client):
    client.alice.config.set("metasync.node_url", "")
    assert client.get("/api/social/messages").get_json()["state"] == "no_metasync"
    assert client.get("/api/social/messages/unread").get_json() == {"on": False, "unread": 0}
    refused = client.post("/api/social/messages/send", json={"handle": "bob", "text": "hi"})
    assert refused.status_code == 409 and "MetaSync" in refused.get_json()["error"]


def test_off_and_on_and_reads(client, metasync):  # noqa: F811
    off = client.post("/api/social/messages/settings", json={"on": False}).get_json()
    assert off["state"] == "off" and metasync.profiles[client.alice.sin]["enc_public_key"] is None
    assert client.post("/api/social/messages/send", json={"handle": "bob", "text": "hi"}).status_code == 409
    on = client.post("/api/social/messages/settings", json={"on": True, "read_receipts": False}).get_json()
    assert on["state"] == "on" and on["read_receipts"] is False
    assert client.post("/api/social/messages/settings", json={"on": "yes"}).status_code == 400
    metasync.down = True
    waits = client.post("/api/social/messages/settings", json={"new_key": True}).get_json()
    assert waits["state"] == "waits" and "Reason: " in waits["words"]


def test_a_metasync_too_old_says_so(client, metasync):  # noqa: F811
    metasync.old = True
    assert "newer MetaSync" in client.post("/api/social/messages/settings", json={"on": True}).get_json()["words"]


def test_a_library_that_is_not_there(client, monkeypatch):
    monkeypatch.setattr(M.B, "available", lambda: False)
    assert "pip install" in client.get("/api/social/messages").get_json()["words"]
    assert client.post("/api/social/messages/settings", json={"on": True}).status_code == 409


def test_what_did_not_go_out_goes_again(client, metasync):  # noqa: F811
    metasync.QUEUE = 0
    said = client.post("/api/social/messages/send", json={"handle": "bob", "text": "hi"}).get_json()["message"]
    assert said["state"] == "failed" and "haven't picked up" in said["why_not"]
    metasync.QUEUE = 9
    assert client.post("/api/social/messages/again", json={"id": said["id"]}).get_json()["message"]["state"] == "sent"
    assert client.post("/api/social/messages/again", json={"id": said["id"]}).status_code == 404


def test_clearing_is_only_here(client):
    client.post("/api/social/messages/send", json={"handle": "bob", "text": "hi"})
    client.bob.look()
    assert client.post("/api/social/messages/clear", json={"handle": "bob"}).get_json()["cleared"] == 1
    assert _with(client)["messages"] == [] and len(client.bob.talk(client.alice)) == 1


def test_nobody_reads_somebody_elses(client, monkeypatch):
    client.bob.say(client.alice, "only for alice")
    client.alice.look()
    # an admin is their own profile here too, whatever they name
    client.application.config["who"] = 2
    for path in ("/api/social/messages", "/api/social/messages/unread", "/api/social/messages/with/bob"):
        said = client.get(path, query_string={"profile_id": 1}, headers={"X-Profile-Id": "1"})
        assert "only for alice" not in said.get_data(as_text=True)
    client.application.config["who"] = 1
    monkeypatch.setattr("api.auth.matched_api_key", lambda *a, **k: {"id": "k", "scope": "admin"})
    for path in ("/api/social/messages", "/api/social/messages/unread", "/api/social/messages/with/bob"):
        assert client.get(path).status_code == 403
    assert client.post("/api/social/messages/send", json={"handle": "bob", "text": "hi"}).status_code == 403


@pytest.mark.parametrize("n", [None, "3", True, 0, -1, 1 << 70])
def test_read_up_to_nonsense(client, n):
    client.alice.peer(client.bob)
    assert client.post("/api/social/messages/read", json={"handle": "bob", "n": n}).status_code == 404
