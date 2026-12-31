"""Soulseek chat P1 — slskd client wrappers + the /api/chat blueprint.

Hermetic: the SoulseekClient's _make_request is faked (no network, no slskd),
and the blueprint runs on a bare Flask app with injected fakes — never the
real web_server, config, or orchestrator.
"""

from __future__ import annotations

import asyncio

import pytest
from flask import Flask, g

import api.chat as chat_api
from core.soulseek_client import SoulseekClient


# ── client wrappers ──────────────────────────────────────────────────────────

class _RecordingClient(SoulseekClient):
    """Real class, faked transport: records every _make_request call."""

    def __init__(self, responses=None):
        # Skip SoulseekClient.__init__ entirely (it reads real config).
        self.base_url = "http://slskd"
        self.api_key = "k"
        self.calls = []
        self._responses = responses or {}

    async def _make_request(self, method, endpoint, **kwargs):
        self.calls.append((method, endpoint, kwargs))
        return self._responses.get((method, endpoint), {})


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class TestClientWrappers:
    def test_room_endpoints_and_quoting(self):
        c = _RecordingClient({("GET", "rooms/joined"): ["soulsync", "other"]})
        assert _run(c.get_joined_rooms()) == ["soulsync", "other"]
        _run(c.join_room("soulsync"))
        _run(c.get_room_messages("room with spaces"))
        _run(c.send_room_message("soulsync", "hi all"))
        _run(c.leave_room("a/b"))
        methods = [(m, e) for m, e, _ in c.calls]
        assert ("POST", "rooms/joined") in methods
        # names URL-quoted — spaces and slashes can't break the path
        assert ("GET", "rooms/joined/room%20with%20spaces/messages") in methods
        assert ("DELETE", "rooms/joined/a%2Fb") in methods
        # slskd wants a JSON-encoded STRING body for join + send
        join_kwargs = [k for m, e, k in c.calls if (m, e) == ("POST", "rooms/joined")][0]
        assert join_kwargs == {"json": "soulsync"}
        send_kwargs = [k for m, e, k in c.calls
                       if e == "rooms/joined/soulsync/messages"][0]
        assert send_kwargs == {"json": "hi all"}

    def test_conversation_endpoints(self):
        c = _RecordingClient({("GET", "conversations"): [{"username": "u"}]})
        assert _run(c.get_conversations()) == [{"username": "u"}]
        _run(c.send_private_message("some user", "yo"))
        _run(c.acknowledge_conversation("some user"))
        methods = [(m, e) for m, e, _ in c.calls]
        assert ("POST", "conversations/some%20user") in methods
        assert ("PUT", "conversations/some%20user") in methods

    def test_unreachable_slskd_degrades_to_empty(self):
        c = _RecordingClient()

        async def _none(method, endpoint, **kw):
            return None
        c._make_request = _none
        assert _run(c.get_joined_rooms()) == []
        assert _run(c.get_room_messages("r")) == []
        assert _run(c.get_conversations()) == []
        assert _run(c.join_room("r")) is False


# ── blueprint ────────────────────────────────────────────────────────────────

class _FakeChatClient:
    """Sync stand-in — paired with run_async=identity in configure()."""

    base_url = "http://slskd"

    def __init__(self):
        self.joined = []
        self.sent_room = []
        self.sent_pm = []
        self.acked = []
        self.conversation_shape = {"messages": [{"username": "u", "message": "hi"}]}

    def get_joined_rooms(self):
        return list(self.joined)

    def join_room(self, room):
        self.joined.append(room)
        return True

    def get_room_messages(self, room):
        return [{"username": "u", "message": "hello", "roomName": room}]

    def get_room_users(self, room):
        return [{"username": "u"}]

    def send_room_message(self, room, message):
        self.sent_room.append((room, message))
        return True

    def get_conversations(self):
        return [{"username": "pal", "hasUnAcknowledgedMessages": True}]

    def get_conversation(self, username):
        return self.conversation_shape

    def send_private_message(self, username, message):
        self.sent_pm.append((username, message))
        return True

    def acknowledge_conversation(self, username):
        self.acked.append(username)
        return True

    def leave_room(self, room):
        self.left = getattr(self, "left", [])
        self.left.append(room)
        if room in self.joined:
            self.joined.remove(room)
        return True

    def get_available_rooms(self):
        self.available_calls = getattr(self, "available_calls", 0) + 1
        return [{"name": "indie", "userCount": 300},
                {"name": "SoulSync", "userCount": 42},
                {"name": "secret", "userCount": 9, "isPrivate": True}]


@pytest.fixture()
def chat_app():
    client = _FakeChatClient()
    state = {"client": client, "admin": True, "config": {}}
    chat_api.configure(
        client_getter=lambda: state["client"],
        run_async=lambda v, timeout=None: v,
        config_get=lambda key, default=None: state["config"].get(key, default),
        config_set=lambda key, value: state["config"].__setitem__(key, value),
    )
    chat_api._AVAILABLE.update(rooms=None, at=0.0)   # module cache: isolate tests
    app = Flask(__name__)

    @app.before_request
    def _fake_profile():
        g.is_admin = state["admin"]
    app.register_blueprint(chat_api.create_blueprint())
    yield app.test_client(), state
    chat_api.configure(client_getter=lambda: None, run_async=lambda v, timeout=None: v,
                       config_get=lambda k, d=None: d)


class TestBlueprint:
    def test_status(self, chat_app):
        http, state = chat_app
        res = http.get("/api/chat/status").get_json()
        assert res["configured"] is True and res["room"] == "SoulSync"
        assert res["can_send"] is True and res["is_admin"] is True
        assert "username" in res    # our slskd name for @mention highlighting

    def test_room_hydrate_auto_joins_once(self, chat_app):
        http, state = chat_app
        res = http.get("/api/chat/room").get_json()
        assert state["client"].joined == ["SoulSync"]      # was absent → joined
        assert res["room"] == "SoulSync"
        assert res["messages"][0]["message"] == "hello"
        assert res["users"] == [{"username": "u"}]
        # second hydrate: already joined → no second join call
        http.get("/api/chat/room")
        assert state["client"].joined == ["SoulSync"]

    def test_room_respects_configured_name(self, chat_app):
        http, state = chat_app
        state["config"]["soulseek.chat_room"] = "my room"
        res = http.get("/api/chat/room").get_json()
        assert res["room"] == "my room" and state["client"].joined == ["my room"]

    def test_send_requires_admin_unless_opted_in(self, chat_app):
        http, state = chat_app
        state["admin"] = False
        r = http.post("/api/chat/room/message", json={"message": "hi"})
        assert r.status_code == 403
        assert state["client"].sent_room == []
        # the admin can opt members in — room sends ride the !SS1! envelope
        # (rich-format wire; see test_chat_codec for the codec contract)
        state["config"]["soulseek.chat_member_send"] = True
        r = http.post("/api/chat/room/message", json={"message": "hi"})
        assert r.status_code == 200
        from core.chat_codec import decode
        room, wire = state["client"].sent_room[0]
        assert room == "SoulSync" and decode(wire)["t"] == "hi"

    def test_empty_and_oversize_messages(self, chat_app):
        http, state = chat_app
        assert http.post("/api/chat/room/message", json={"message": "  "}).status_code == 400
        http.post("/api/chat/room/message", json={"message": "x" * 5000})
        from core.chat_codec import decode
        assert len(decode(state["client"].sent_room[0][1])["t"]) == 1000   # capped, not rejected

    def test_conversation_read_acks_and_tolerates_both_shapes(self, chat_app):
        http, state = chat_app
        res = http.get("/api/chat/conversations/pal").get_json()
        assert res["messages"][0]["message"] == "hi"
        assert state["client"].acked == ["pal"]               # read = acknowledged
        state["client"].conversation_shape = [{"username": "pal", "message": "raw list"}]
        res = http.get("/api/chat/conversations/pal").get_json()
        assert res["messages"][0]["message"] == "raw list"

    def test_pm_send(self, chat_app):
        http, state = chat_app
        r = http.post("/api/chat/conversations/some pal", json={"message": "yo"})
        assert r.status_code == 200
        assert state["client"].sent_pm == [("some pal", "yo")]

    def test_unconfigured_slskd_is_503_not_crash(self, chat_app):
        http, state = chat_app
        state["client"] = None
        for path in ("/api/chat/room", "/api/chat/conversations"):
            assert http.get(path).status_code == 503
        assert http.get("/api/chat/status").get_json()["configured"] is False


class TestGifProxy:
    """chatux P4 — /api/chat/gifs (GIPHY; Tenor's API died June 2026)."""

    def test_no_key_is_a_helpful_503(self, chat_app):
        http, state = chat_app
        r = http.get("/api/chat/gifs?q=cat")
        assert r.status_code == 503 and "giphy" in r.get_json()["error"].lower()

    def test_search_maps_tenor_shape(self, chat_app, monkeypatch):
        http, state = chat_app
        state["config"]["soulseek.chat_giphy_key"] = "k"
        seen = {}

        def fake_fetch(url, params):
            seen.update(params)
            assert "api.giphy.com" in url
            return {"data": [
                {"images": {"original": {"url": "https://media2.giphy.com/full.gif"},
                            "fixed_width_small": {"url": "https://media2.giphy.com/tiny.gif"}}},
                {"images": {}},                              # no gif → dropped
            ]}
        monkeypatch.setattr(chat_api, "_gif_fetch", fake_fetch)
        res = http.get("/api/chat/gifs?q=excited dance").get_json()
        assert res["gifs"] == [{"url": "https://media2.giphy.com/full.gif",
                                "preview": "https://media2.giphy.com/tiny.gif"}]
        assert seen["q"] == "excited dance" and seen["api_key"] == "k"

    def test_empty_query_400_and_upstream_failure_502(self, chat_app, monkeypatch):
        http, state = chat_app
        state["config"]["soulseek.chat_giphy_key"] = "k"
        assert http.get("/api/chat/gifs?q=").status_code == 400

        def boom(url, params):
            raise RuntimeError("tenor down")
        monkeypatch.setattr(chat_api, "_gif_fetch", boom)
        assert http.get("/api/chat/gifs?q=x").status_code == 502


class TestChatSettings:
    """The cog modal backend — admin-only, key never echoed."""

    def _wire_set(self, state):
        chat_api.configure(
            client_getter=lambda: state["client"],
            run_async=lambda v, timeout=None: v,
            config_get=lambda key, default=None: state["config"].get(key, default),
            config_set=lambda key, value: state["config"].__setitem__(key, value),
        )

    def test_get_never_echoes_the_key(self, chat_app):
        http, state = chat_app
        state["config"]["soulseek.chat_giphy_key"] = "SECRET"
        res = http.get("/api/chat/settings").get_json()
        assert res["giphy_key_set"] is True
        assert "SECRET" not in str(res)
        assert res["room"] == "SoulSync" and res["auto_join"] is True

    def test_non_admin_locked_out(self, chat_app):
        http, state = chat_app
        state["admin"] = False
        assert http.get("/api/chat/settings").status_code == 403
        assert http.post("/api/chat/settings", json={"room": "x"}).status_code == 403

    def test_save_updates_and_blank_key_keeps_current(self, chat_app):
        http, state = chat_app
        self._wire_set(state)
        state["config"]["soulseek.chat_giphy_key"] = "KEEP"
        res = http.post("/api/chat/settings", json={
            "room": "MyRoom", "member_send": True, "auto_join": False,
            "auto_prove": False}).get_json()
        assert res["room"] == "MyRoom" and res["member_send"] is True
        assert res["auto_join"] is False and res["auto_prove"] is False
        # key untouched (field absent from the payload = admin didn't type one)
        assert state["config"]["soulseek.chat_giphy_key"] == "KEEP"
        # explicit empty clears it
        http.post("/api/chat/settings", json={"giphy_key": ""})
        assert state["config"]["soulseek.chat_giphy_key"] == ""

    def test_room_rename_leaves_the_old_room(self, chat_app):
        http, state = chat_app
        self._wire_set(state)
        left = []
        state["client"].leave_room = lambda room: left.append(room) or True
        http.post("/api/chat/settings", json={"room": "NewRoom"})
        assert left == ["SoulSync"]     # walked out of the old room, not stuck in both

    def test_status_exposes_is_admin_for_the_cog(self, chat_app):
        http, state = chat_app
        assert http.get("/api/chat/status").get_json()["is_admin"] is True
        state["admin"] = False
        assert http.get("/api/chat/status").get_json()["is_admin"] is False

    def test_auto_join_off_leaves_the_room_immediately(self, chat_app):
        http, state = chat_app
        self._wire_set(state)
        left = []
        state["client"].leave_room = lambda room: left.append(room) or True
        # true -> false: walk out now, not at slskd's next restart
        http.post("/api/chat/settings", json={"auto_join": False})
        assert left == ["SoulSync"]
        # false -> false: nothing to leave again
        http.post("/api/chat/settings", json={"auto_join": False})
        assert left == ["SoulSync"]
        # re-enabling doesn't leave anything
        http.post("/api/chat/settings", json={"auto_join": True})
        assert left == ["SoulSync"]

    def test_push_loop_rebaselines_on_room_change(self):
        from pathlib import Path
        ws = (Path(__file__).resolve().parent.parent / "web_server.py").read_text(
            encoding="utf-8", errors="replace")
        loop = ws.split("def _emit_chat_push_loop")[1].split("\ndef ")[0]
        # a renamed room must never replay its history as 'new' badge spam
        assert "room != _chat_push_state['room']" in loop
        assert "_chat_push_state['room_key'] = None" in loop


class TestRepliesAndMentions:
    """chatbic P3 — reply refs through the envelope, username in status."""

    def test_send_carries_a_validated_reply(self, chat_app):
        http, state = chat_app
        from core.chat_codec import decode
        http.post("/api/chat/room/message",
                  json={"message": "agreed!", "reply": {"u": "alice", "x": "original words"}})
        payload = decode(state["client"].sent_room[0][1])
        assert payload["t"] == "agreed!"
        assert payload["r"] == {"u": "alice", "x": "original words"}
        # hostile/malformed reply shapes are dropped, message still sends
        http.post("/api/chat/room/message",
                  json={"message": "hi", "reply": {"x": "no user"}})
        assert "r" not in decode(state["client"].sent_room[1][1])
        http.post("/api/chat/room/message",
                  json={"message": "hi", "reply": ["not", "a", "dict"]})
        assert "r" not in decode(state["client"].sent_room[2][1])

    def test_room_read_surfaces_the_reply(self, chat_app):
        http, state = chat_app
        from core.chat_codec import encode
        wire = encode("yes", {"r": {"u": "bob", "x": "should we?"}})
        state["client"].get_room_messages = lambda room: [
            {"username": "a", "message": wire, "timestamp": "1"}]
        msgs = http.get("/api/chat/room").get_json()["messages"]
        assert msgs[0]["reply"] == {"u": "bob", "x": "should we?"}

    def test_reply_caps_hostile_lengths(self):
        from core.chat_codec import reply_of
        r = reply_of({"r": {"u": "u" * 500, "x": "x" * 5000}})
        assert len(r["u"]) == 64 and len(r["x"]) == 140
        assert reply_of({"r": {"u": ""}}) is None
        assert reply_of({}) is None

    def test_status_includes_our_username(self, chat_app):
        http, state = chat_app
        import api.chat as mod
        mod._SELF.update(name="", at=0.0)
        state["client"].get_soulseek_username = lambda: "BoulderBadgeDad"
        assert http.get("/api/chat/status").get_json()["username"] == "BoulderBadgeDad"

    def test_status_says_which_face_and_flair_are_ours(self, chat_app):
        """a browser that never opened the settings showed initials for us and
        sent our lines without a face"""
        http, state = chat_app
        res = http.get("/api/chat/status").get_json()
        assert (res["avatar"], res["badge"]) == (0, "")
        state["config"].update({"soulseek.chat_avatar": 7, "soulseek.chat_badge": "vinyl"})
        state["admin"] = False
        res = http.get("/api/chat/status").get_json()
        assert (res["avatar"], res["badge"]) == (7, "vinyl")

    def test_status_username_is_empty_when_slskd_wont_say(self, chat_app):
        """An unresolvable name must read as unknown — never as a match, or the
        reserved avatar would unlock for whoever asks first."""
        http, state = chat_app
        import api.chat as mod
        mod._SELF.update(name="", at=0.0)
        state["client"].get_soulseek_username = lambda: None
        assert http.get("/api/chat/status").get_json()["username"] == ""
        assert mod._avatar_allowed(100, "") is False


class TestReactions:
    """chatbic P4 — envelope reactions + the user card endpoint."""

    def test_react_sends_an_empty_text_envelope(self, chat_app):
        http, state = chat_app
        from core.chat_codec import decode, react_key
        r = http.post("/api/chat/room/react",
                      json={"target_user": "alice", "target_text": "great song", "e": "🔥"})
        assert r.status_code == 200
        payload = decode(state["client"].sent_room[0][1])
        assert payload["t"] == "" and payload["re"]["e"] == "🔥"
        assert payload["re"]["k"] == react_key("alice", "great song")

    def test_hostile_reactions_rejected(self, chat_app):
        http, state = chat_app
        for e in ("<script>", "x" * 50, "", "a&b"):
            assert http.post("/api/chat/room/react",
                             json={"target_user": "a", "target_text": "t", "e": e}).status_code == 400
        assert http.post("/api/chat/room/react",
                         json={"target_text": "t", "e": "🔥"}).status_code == 400   # no target user
        assert state["client"].sent_room == []

    def test_room_read_aggregates_and_hides_carriers(self, chat_app):
        http, state = chat_app
        from core.chat_codec import encode, react_key
        target = {"username": "alice", "timestamp": "2026-07-19 10:00:00",
                  "message": encode("great song")}
        k = react_key("alice", "great song")
        state["client"].get_room_messages = lambda room: [
            target,
            {"username": "bob", "timestamp": "2026-07-19 10:01:00",
             "message": encode("", {"re": {"k": k, "e": "🔥"}})},
            {"username": "carol", "timestamp": "2026-07-19 10:02:00",
             "message": encode("", {"re": {"k": k, "e": "🔥"}})},
        ]
        msgs = http.get("/api/chat/room").get_json()["messages"]
        assert len(msgs) == 1                                # carriers never render
        assert msgs[0]["reactions"] == [{"e": "🔥", "n": 2, "users": ["bob", "carol"]}]

    def test_user_card_endpoint_is_best_effort(self, chat_app):
        http, state = chat_app
        state["client"].get_user_status = lambda u: {"isOnline": True}
        state["client"].get_user_info = lambda u: {"uploadSlots": 3, "picture": b"blob",
                                                   "nested": {"x": 1}, "description": "hi"}
        res = http.get("/api/chat/user/some pal").get_json()
        assert res["status"] == {"isOnline": True}
        assert res["info"] == {"uploadSlots": 3, "description": "hi"}   # primitives only


# ── auto-join OFF must mean OUT (popwaffle9000) ──────────────────────────────
# The room poll used to _ensure_joined unconditionally, so the page's 4s poll
# re-joined within seconds of the settings cog walking you out — "uncheck
# auto-join to leave" didn't work while the chat page was open.


def test_room_poll_respects_auto_join_off(chat_app):
    http, state = chat_app
    state["config"]["soulseek.chat_auto_join"] = False
    res = http.get("/api/chat/room")
    body = res.get_json()
    assert res.status_code == 200
    assert body["joined"] is False
    assert body["messages"] == [] and body["users"] == []
    assert state["client"].joined == []          # the poll did NOT join the room


def test_room_poll_joins_again_after_opt_in(chat_app):
    http, state = chat_app
    state["config"]["soulseek.chat_auto_join"] = False
    http.get("/api/chat/room")
    assert state["client"].joined == []
    state["config"]["soulseek.chat_auto_join"] = True     # the Join gate flips this
    body = http.get("/api/chat/room").get_json()
    assert body.get("joined", True) is True
    assert state["client"].joined == ["SoulSync"]


def test_join_gate_wired_in_frontend():
    # the chat page is React since the handover (chat.js's renderJoinGate left
    # with its page code); behaviour pinned by -ui/chat-page.test.tsx "shows the
    # join gate when auto-join is off" and -chat.store.test.ts
    from pathlib import Path
    chat = Path("webui/src/routes/chat")
    store = (chat / "-chat.store.ts").read_text(encoding="utf-8")
    page = (chat / "-ui" / "chat-page.tsx").read_text(encoding="utf-8")
    assert "if (a.body.joined === false) {" in store
    assert "state.joined === false ? (" in page
    assert ".saveSettings({ auto_join: true })" in page   # the gate's Join button opts back in
    # the composer can't send while out of the room, and comes back once joined
    assert "canSend={state.canSend && !state.search && state.joined !== false}" in page


# ── multi-room (chat best-in-class P1) ───────────────────────────────────────

class TestRooms:
    def test_rooms_rail_home_plus_extras(self, chat_app):
        http, state = chat_app
        res = http.get("/api/chat/rooms").get_json()
        assert res["home"] == "SoulSync"
        assert res["rooms"] == [{"name": "SoulSync", "home": True}]
        state["config"]["soulseek.chat_rooms"] = ["indie", "SoulSync", "indie"]
        res = http.get("/api/chat/rooms").get_json()
        # home dedup + duplicate dedup
        assert res["rooms"] == [{"name": "SoulSync", "home": True},
                                {"name": "indie", "home": False}]
        assert res["can_manage"] is True

    def test_available_rooms_cached_and_sorted(self, chat_app):
        http, state = chat_app
        res = http.get("/api/chat/rooms/available").get_json()
        names = [r["name"] for r in res["rooms"]]
        assert names[0] == "indie"                      # sorted by users desc
        assert "SoulSync" in res["joined"]
        http.get("/api/chat/rooms/available")
        assert state["client"].available_calls == 1     # second hit = cache

    def test_join_persists_config_and_joins_slskd(self, chat_app):
        http, state = chat_app
        res = http.post("/api/chat/rooms/join", json={"room": "indie"})
        assert res.status_code == 200
        assert state["config"]["soulseek.chat_rooms"] == ["indie"]
        assert "indie" in state["client"].joined

    def test_join_leave_admin_only(self, chat_app):
        http, state = chat_app
        state["admin"] = False
        assert http.post("/api/chat/rooms/join", json={"room": "indie"}).status_code == 403
        assert http.post("/api/chat/rooms/leave", json={"room": "indie"}).status_code == 403

    def test_leave_removes_config_and_slskd(self, chat_app):
        http, state = chat_app
        state["config"]["soulseek.chat_rooms"] = ["indie", "vinyl"]
        res = http.post("/api/chat/rooms/leave", json={"room": "indie"})
        assert res.status_code == 200
        assert state["config"]["soulseek.chat_rooms"] == ["vinyl"]
        assert state["client"].left == ["indie"]

    def test_leave_home_room_is_redirected_to_autojoin(self, chat_app):
        http, state = chat_app
        assert http.post("/api/chat/rooms/leave", json={"room": "SoulSync"}).status_code == 400

    def test_leave_unknown_room_404(self, chat_app):
        http, state = chat_app
        assert http.post("/api/chat/rooms/leave", json={"room": "nope"}).status_code == 404

    def test_room_endpoint_serves_joined_extra_room(self, chat_app):
        http, state = chat_app
        state["config"]["soulseek.chat_rooms"] = ["indie"]
        res = http.get("/api/chat/room?room=indie").get_json()
        assert res["room"] == "indie"
        assert res["messages"][0]["roomName"] == "indie"
        assert "indie" in state["client"].joined         # hydrate re-joins on demand

    def test_room_endpoint_refuses_unlisted_room(self, chat_app):
        http, state = chat_app
        assert http.get("/api/chat/room?room=randomroom").status_code == 404

    def test_autojoin_off_gates_home_room_only(self, chat_app):
        http, state = chat_app
        state["config"]["soulseek.chat_auto_join"] = False
        state["config"]["soulseek.chat_rooms"] = ["indie"]
        home = http.get("/api/chat/room").get_json()
        assert home["joined"] is False                   # home: the leave fix holds
        extra = http.get("/api/chat/room?room=indie").get_json()
        assert extra["joined"] is True                   # extras: explicit joins

    def test_send_routes_to_named_room(self, chat_app):
        http, state = chat_app
        state["config"]["soulseek.chat_rooms"] = ["indie"]
        res = http.post("/api/chat/room/message", json={"message": "hi", "room": "indie"})
        assert res.status_code == 200
        assert state["client"].sent_room[-1][0] == "indie"
        assert http.post("/api/chat/room/message",
                         json={"message": "hi", "room": "nope"}).status_code == 404


# ── browse & grab (chat best-in-class P3) ────────────────────────────────────

class _BrowsingClient(_FakeChatClient):
    def __init__(self):
        super().__init__()
        self.downloads = []

    def browse_user_shares(self, username):
        if username == "ghost":
            return None
        return [{"name": "Music\\Meshuggah\\Chaosphere", "file_count": 8}]

    def browse_user_directory(self, username, directory):
        return [{"filename": directory + "\\01 - Concatenation.flac", "size": 31457280},
                {"filename": directory + "\\cover.jpg", "size": 900000},
                {"junk": True}]

    def download(self, username, filename, file_size=0):
        if "cover" in filename:
            return None                       # peer refused one file
        self.downloads.append((username, filename, file_size))
        return "transfer-id"


@pytest.fixture()
def browse_app(chat_app):
    http, state = chat_app
    state["client"] = _BrowsingClient()
    return http, state


class TestBrowseAndGrab:
    def test_shares_lists_directories(self, browse_app):
        http, state = browse_app
        res = http.get("/api/chat/user/pal/shares").get_json()
        assert res["directories"] == [{"name": "Music\\Meshuggah\\Chaosphere",
                                       "file_count": 8}]

    def test_offline_peer_is_a_clean_error(self, browse_app):
        http, state = browse_app
        r = http.get("/api/chat/user/ghost/shares")
        assert r.status_code == 502
        assert "offline" in r.get_json()["error"]

    def test_directory_files_normalized(self, browse_app):
        http, state = browse_app
        res = http.get("/api/chat/user/pal/shares/files?dir=Music").get_json()
        assert len(res["files"]) == 2                       # junk row dropped
        assert res["files"][0]["size"] == 31457280
        assert http.get("/api/chat/user/pal/shares/files").status_code == 400

    def test_download_queues_and_reports_failures(self, browse_app):
        http, state = browse_app
        res = http.post("/api/chat/user/pal/download", json={"files": [
            {"filename": "a\\01.flac", "size": 5},
            {"filename": "a\\cover.jpg", "size": 1},
        ]})
        body = res.get_json()
        assert res.status_code == 200
        assert body["queued"] == 1 and body["failed"] == 1
        assert state["client"].downloads == [("pal", "a\\01.flac", 5)]

    def test_download_respects_profile_permission(self):
        # a fresh app whose profile hook mirrors web_server: non-admin with
        # can_download=False must be refused; admin always allowed
        client = _BrowsingClient()
        perms = {"admin": False, "can_download": False}
        chat_api.configure(
            client_getter=lambda: client, run_async=lambda v, timeout=None: v,
            config_get=lambda k, d=None: d)
        app = Flask(__name__)

        @app.before_request
        def _profile():
            g.is_admin = perms["admin"]
            g.can_download = perms["can_download"]
        app.register_blueprint(chat_api.create_blueprint())
        http = app.test_client()
        body = {"files": [{"filename": "a\\01.flac", "size": 5}]}
        assert http.post("/api/chat/user/pal/download", json=body).status_code == 403
        perms["can_download"] = True
        assert http.post("/api/chat/user/pal/download", json=body).status_code == 200
        perms.update(admin=True, can_download=False)   # admin overrides
        assert http.post("/api/chat/user/pal/download", json=body).status_code == 200

    def test_download_requires_files(self, browse_app):
        http, state = browse_app
        assert http.post("/api/chat/user/pal/download", json={}).status_code == 400


@pytest.mark.parametrize("connection", [
    {"isConnected": False, "isLoggedIn": False, "state": "Disconnecting"},
    {"isConnected": True, "isLoggedIn": False},
    None,
])
def test_chat_connection_requires_network_login(connection):
    client = _RecordingClient({("GET", "server/state"): connection})
    state = _run(client.get_chat_connection_state())
    assert state["connected"] is False
    assert "slskd" in state["error"]


@pytest.mark.parametrize("endpoint", ["server", "server/state"])
def test_chat_connection_accepts_logged_in_server(endpoint):
    client = _RecordingClient({("GET", endpoint): {"isConnected": True, "isLoggedIn": True}})
    assert _run(client.get_chat_connection_state()) == {"connected": True}


@pytest.mark.parametrize("endpoint", ["server", "server/state"])
def test_chat_connection_reports_disconnected_per_endpoint(endpoint):
    client = _RecordingClient({("GET", endpoint): {"isConnected": False, "isLoggedIn": False}})
    state = _run(client.get_chat_connection_state())
    assert state["connected"] is False
    assert state["code"] == "slskd_disconnected"


def test_chat_connection_falls_back_to_application_state():
    # slskd 0.26.2 made /server admin-only; a non-admin key reads the same
    # block from /application
    client = _RecordingClient({("GET", "application"): {
        "server": {"isConnected": True, "isLoggedIn": True}}})
    assert _run(client.get_chat_connection_state()) == {"connected": True}


def test_chat_connection_application_state_reports_disconnected():
    client = _RecordingClient({("GET", "application"): {
        "server": {"isConnected": True, "isLoggedIn": False}}})
    state = _run(client.get_chat_connection_state())
    assert state["code"] == "slskd_disconnected"


@pytest.mark.parametrize("path,payload", [
    ("/api/chat/room/message", {"message": "draft"}),
    ("/api/chat/conversations/peer", {"message": "draft"}),
    ("/api/chat/room/protocol", {"p": {"k": "hello"}}),
    ("/api/chat/room/react", {"message": "draft"}),
])
def test_disconnected_chat_never_submits_messages_or_carriers(chat_app, path, payload):
    http, state = chat_app
    client = state["client"]
    client.get_chat_connection_state = lambda: {"connected": False, "code": "slskd_disconnected", "error": "Reconnect in slskd"}
    response = http.post(path, json=payload)
    assert response.status_code == 503
    assert response.get_json()["code"] == "slskd_disconnected"
    assert not client.sent_room and not client.sent_pm and not client.joined
    assert http.get("/api/chat/status").get_json()["can_send"] is False


def test_chat_recovers_on_next_poll_after_slskd_reconnects(chat_app):
    http, state = chat_app
    client = state["client"]
    client.get_chat_connection_state = lambda: {"connected": False, "error": "Reconnect in slskd"}
    assert http.get("/api/chat/room").status_code == 503
    assert not client.joined
    client.get_chat_connection_state = lambda: {"connected": True}
    response = http.get("/api/chat/room")
    assert response.status_code == 200
    assert response.get_json()["can_send"] is True
    assert not client.sent_room and not client.sent_pm  # never auto-resend drafts


def test_link_preview_requires_url(chat_app):
    http, _ = chat_app
    assert http.get("/api/chat/link-preview").status_code == 400
    assert http.get("/api/chat/link-preview?url=").status_code == 400


def test_link_preview_blocks_unsafe_urls(chat_app):
    http, _ = chat_app
    # SSRF guard: localhost / private IPs fail safe
    assert http.get("/api/chat/link-preview?url=http://localhost:8008").status_code == 404
    assert http.get("/api/chat/link-preview?url=http://127.0.0.1:5000").status_code == 404
    assert http.get("/api/chat/link-preview?url=http://192.168.1.1").status_code == 404


def test_link_preview_returns_metadata(chat_app, monkeypatch):
    http, _ = chat_app
    fake_data = {
        "ok": True,
        "url": "https://example.com/song",
        "title": "Song Title",
        "description": "Song description",
        "image": "https://example.com/cover.jpg",
        "site_name": "Example",
        "domain": "example.com",
        "theme_color": "#1db954",
    }
    monkeypatch.setattr(chat_api, "_fetch_link_preview", lambda url: fake_data)
    res = http.get("/api/chat/link-preview?url=https://example.com/song")
    assert res.status_code == 200
    assert res.get_json() == fake_data


# ── link preview hardening ───────────────────────────────────────────────────
# previews fire on their own for every link on screen, so whatever a stranger
# posts in a soulseek room decides what every watching soulsync server fetches.

class _FakeResp:
    def __init__(self, status=200, headers=None, body="<html><head><title>t</title></head></html>"):
        self.status_code = status
        self.headers = {"content-type": "text/html; charset=utf-8",
                        **{k.lower(): v for k, v in (headers or {}).items()}}
        self.is_redirect = status in (301, 302, 303, 307, 308)
        self._body = body

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size=8192, decode_unicode=True):
        yield self._body

    def close(self):
        pass


class _CaseInsensitive(dict):
    def get(self, k, d=None):
        return super().get(k.lower(), d)


@pytest.fixture()
def preview_net(monkeypatch):
    """fake dns + fake http. every fetched url is recorded."""
    import requests
    chat_api._LINK_PREVIEW_CACHE.clear()
    dns = {"public.example": ["93.184.216.34"], "evil.example": ["93.184.216.35"],
           "sneaky.example": ["192.168.1.1"], "127.0.0.1.nip.io": ["127.0.0.1"]}
    pages = {}
    fetched = []

    def resolve(host, port):
        if host in dns:
            return dns[host]
        return [host]     # ip literals resolve to themselves

    def get(url, **kw):
        assert kw.get("allow_redirects") is False, "redirects must be walked by hand"
        fetched.append(url)
        r = pages.get(url) or _FakeResp()
        r.headers = _CaseInsensitive(r.headers)
        return r

    monkeypatch.setattr(chat_api, "_resolve_host", resolve)
    monkeypatch.setattr(requests, "get", get)
    yield pages, fetched
    chat_api._LINK_PREVIEW_CACHE.clear()


def test_link_preview_does_not_follow_a_redirect_into_the_lan(preview_net):
    pages, fetched = preview_net
    pages["https://evil.example/r"] = _FakeResp(302, {"Location": "http://192.168.1.1/admin"})
    assert chat_api._fetch_link_preview("https://evil.example/r") is None
    assert fetched == ["https://evil.example/r"]


def test_link_preview_still_follows_a_public_redirect(preview_net):
    pages, fetched = preview_net
    pages["https://evil.example/r"] = _FakeResp(301, {"Location": "https://public.example/page"})
    data = chat_api._fetch_link_preview("https://evil.example/r")
    assert data and data["title"] == "t"
    assert fetched == ["https://evil.example/r", "https://public.example/page"]


@pytest.mark.parametrize("url", [
    "http://sneaky.example/",        # public-looking name, lan address
    "http://127.0.0.1.nip.io/",      # wildcard dns to loopback
    "http://[::ffff:127.0.0.1]/",    # ipv4-mapped loopback
    "http://100.64.0.1/",            # carrier-grade nat, not public
])
def test_link_preview_checks_what_the_name_resolves_to(preview_net, url):
    _, fetched = preview_net
    assert chat_api._fetch_link_preview(url) is None
    assert fetched == []


def test_decimal_ip_form_is_caught_by_the_real_resolver():
    """"http://2130706433/" is 127.0.0.1. getaddrinfo parses it locally, no dns."""
    assert chat_api._is_safe_preview_url("http://2130706433/") is False


@pytest.mark.parametrize("color,kept", [
    ("#1db954", "#1db954"),
    ("#fff", "#fff"),
    ("red;position:fixed;inset:0", ""),
    ("#000;background:url(x)", ""),
])
def test_theme_color_cannot_inject_css(preview_net, color, kept):
    pages, _ = preview_net
    pages["https://public.example/c"] = _FakeResp(
        body=f'<html><head><title>t</title><meta name="theme-color" content="{color}"></head></html>')
    assert chat_api._fetch_link_preview("https://public.example/c")["theme_color"] == kept


@pytest.mark.parametrize("headers,frameable", [
    ({}, True),
    ({"X-Frame-Options": "DENY"}, False),
    ({"X-Frame-Options": "SAMEORIGIN"}, False),
    ({"Content-Security-Policy": "default-src 'self'; frame-ancestors 'self'"}, False),
    ({"Content-Security-Policy": "frame-ancestors *"}, True),
    ({"Content-Security-Policy": "default-src 'self'"}, True),
])
def test_preview_says_whether_the_page_can_be_framed(preview_net, headers, frameable):
    pages, _ = preview_net
    pages["https://public.example/f"] = _FakeResp(headers=headers)
    assert chat_api._fetch_link_preview("https://public.example/f")["frameable"] is frameable


# ── S20 (nov 17 review): private messages and notes are the shared account's ──

class _NoteDb:
    def __init__(self):
        self.notes = {}

    def set_chat_user_note(self, username, note):
        self.notes[username] = note
        return True

    def get_chat_user_note(self, username):
        return self.notes.get(username, "")

    def get_user_download_stats(self, username):
        return {}


class TestSharedAccountPrivacy:
    def _member(self, chat_app, send=False):
        http, state = chat_app
        state["admin"] = False
        state["config"]["soulseek.chat_member_send"] = send
        db = _NoteDb()
        chat_api.configure(client_getter=lambda: state["client"],
                           run_async=lambda v, timeout=None: v,
                           config_get=lambda k, d=None: state["config"].get(k, d),
                           db_getter=lambda: db)
        return http, state, db

    def test_a_member_does_not_read_the_admins_messages(self, chat_app):
        http, _state, _db = self._member(chat_app)
        assert http.get("/api/chat/conversations").get_json()["conversations"] == []
        assert http.get("/api/chat/conversations/alice").status_code == 403

    def test_a_member_does_not_read_or_write_the_shared_notes(self, chat_app):
        http, _state, db = self._member(chat_app)
        db.notes["alice"] = "admin's note"
        assert http.post("/api/chat/user/alice/note", json={"note": "x"}).status_code == 403
        card = http.get("/api/chat/user/alice").get_json()
        assert "note" not in card and card["note_editable"] is False
        assert db.notes["alice"] == "admin's note"

    def test_a_member_the_admin_lets_send_may_use_the_account(self, chat_app):
        http, _state, db = self._member(chat_app, send=True)
        assert http.get("/api/chat/conversations/alice").status_code == 200
        assert http.post("/api/chat/user/alice/note", json={"note": "ok"}).status_code == 200
        assert db.notes["alice"] == "ok"

    def test_the_admin_reads_the_messages(self, chat_app):
        http, _state = chat_app
        assert http.get("/api/chat/conversations/alice").status_code == 200
