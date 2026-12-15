"""Chat next-level P4 — polls, pins, room topic, tuned-in presence.

Zero new server surface: all four features are pure folds over the P1
protocol bus (reducePins / reducePoll / reduceTopic / reduceTuned in
chat-protocol.js — determinism covered in tests/static/test_chat_protocol.mjs).
These tests pin the frontend wiring contracts so a refactor can't quietly
detach a surface from the bus.
"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_JS = (_ROOT / "webui" / "static" / "chat.js").read_text(encoding="utf-8")
_PROTO = (_ROOT / "webui" / "static" / "chat-protocol.js").read_text(encoding="utf-8")
_HTML = (_ROOT / "webui" / "index.html").read_text(encoding="utf-8")
_CSS = (_ROOT / "webui" / "static" / "style.css").read_text(encoding="utf-8")
# the page is React since the handover: what it sends and shows is pinned here,
# chat.js keeps the folds' renderers
_UI = _ROOT / "webui" / "src" / "routes" / "chat" / "-ui"
_PAGE = (_UI / "chat-page.tsx").read_text(encoding="utf-8")
_POLL = (_UI / "chat-poll.tsx").read_text(encoding="utf-8")


def test_reducers_exist_and_are_exported():
    for name in ("reducePins", "reducePoll", "reduceTopic", "reduceTuned"):
        assert name in _PROTO
        assert (name + ": " + name) in _PROTO       # exported on window.ChatProtocol


def test_pin_wiring():
    # pin action on room messages + the board renders from the bus
    assert "data-chat-pin-user" in _JS and "data-chat-pin-ts" in _JS
    assert "reducePins(_roomEvents())" in _JS
    assert "data-chat-pins-toggle" in _JS
    assert "pin.del" in _JS
    assert 'title="Pinned messages"' in _PAGE
    assert ".chat-pinbar" in _CSS


def test_poll_wiring():
    assert "reducePoll(_roomEvents())" in _JS
    assert "k: 'poll.start'" in _POLL
    assert "k: 'poll.vote'" in _PAGE and "k: 'poll.end'" in _PAGE
    # only the starter (or a moderator) sees End poll; the reducer enforces it too
    assert "poll.by === self || isMod" in _POLL
    assert 'title="Start a room poll"' in (_UI / "chat-composer.tsx").read_text(encoding="utf-8")
    assert ".chat-poll-bar" in _CSS


def test_topic_wiring():
    assert "reduceTopic(_roomEvents())" in _JS
    assert "k: 'topic.set'" in _PAGE
    # the open topic input is its own draft state, so the 4s poll can't clobber it
    assert "const [topicDraft, setTopicDraft] = useState<string | null>(null);" in _PAGE


def test_tuned_presence_wiring():
    assert "reduceTuned(_roomEvents())" in _JS
    assert "'jbx.tune'" in _JS
    assert "chat-user-tuned" in _JS and ".chat-user-tuned" in _CSS


def test_bus_surfaces_paint_together():
    """One ingest → every reduced surface repaints (a fresh event may touch
    any of them; painting piecemeal is how surfaces drift stale)."""
    assert "renderBusUI()" in _JS
    ingest = _JS[_JS.index("function _ingestProtocol"):_JS.index("function sendProtocol")]
    assert "renderBusUI()" in ingest
    bus_ui = _JS[_JS.index("function renderBusUI"):_JS.index("function renderPinbar")]
    for call in ("renderJukebox()", "renderPinbar()", "renderPoll()", "renderHead()"):
        assert call in bus_ui


def test_polls_are_room_only():
    """Bus events mean nothing in a PM — the poll button must hide there."""
    composer = _JS[_JS.index("function renderComposer"):_JS.index("var _FMT")]
    assert "data-chat-poll-btn" in composer


def test_p4_review_catches_pinned():
    """P4 adversarial review — three catches must stay fixed:
    (1) a socket protocol event during history-search must not rebuild the
    head (it would clobber the search input mid-typing); (2) the room switch
    tunes out BEFORE state.room flips so the jbx.tune off event reaches the
    OLD room — otherwise you show as listening there forever; (3) the tuned
    map reduces once per user-list render, not once per user."""
    js = (_ROOT / "webui" / "static" / "chat.js").read_text(encoding="utf-8")
    bus_ui = js[js.index("function renderBusUI"):js.index("function renderPinbar")]
    assert "if (!state.searchMode) renderHead();" in bus_ui
    open_room = js[js.index("function openRoom"):js.index("function loadRooms")]
    assert open_room.index("_jbxTuneOut()") < open_room.index("state.room = nextRoom")
    users_list = js[js.index("function renderUsersList"):js.index("function renderSide")]
    # Assert the INTENT, not the exact call: the room's events are folded ONCE
    # per render (they're now hoisted and shared with the now-playing reducer),
    # never per user.
    assert users_list.count("reduceTuned(") == 1
    assert users_list.count("_roomEvents()") == 1
    user_btn = js[js.index("function _userBtn"):js.index("function renderUsers(")]
    assert "reduceTuned" not in user_btn


def test_poll_dismissal_survives_refresh():
    import shutil
    import subprocess

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    result = subprocess.run(
        [node, "chat_poll_dismiss_harness.mjs"], cwd=_ROOT / "tests" / "js",
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
