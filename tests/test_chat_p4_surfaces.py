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
_COMPOSER = (_UI / "chat-composer.tsx").read_text(encoding="utf-8")
_JBX = (_UI.parent / "-use-jukebox.ts").read_text(encoding="utf-8")
# the YouTube player is the app's, so it outlives the page
_PLAYER = (_UI.parent / "-chat.jukebox-player.ts").read_text(encoding="utf-8")


def test_reducers_exist_and_are_exported():
    for name in ("reducePins", "reducePoll", "reduceTopic", "reduceTuned"):
        assert name in _PROTO
        assert (name + ": " + name) in _PROTO       # exported on window.ChatProtocol


def test_pin_wiring():
    # pin action on room messages + the board renders from the bus (the
    # React page's since the handover)
    assert "cp.reducePins(state.protocol)" in _PAGE
    assert "k: 'pin.add'" in _PAGE and "k: 'pin.del'" in _PAGE
    assert "chat.page.pinnedMessages" in _PAGE and "'Pinned messages'" in _PAGE
    assert ".chat-pinbar" in _CSS

def test_poll_wiring():
    assert "cp.reducePoll(state.protocol)" in _PAGE
    assert "k: 'poll.start'" in _POLL
    assert "k: 'poll.vote'" in _PAGE and "k: 'poll.end'" in _PAGE
    # only the starter (or a moderator) sees End poll; the reducer enforces it too
    assert "poll.by === self || isMod" in _POLL
    assert "chat.composer.poll" in _COMPOSER and "'Start a room poll'" in _COMPOSER
    assert ".chat-poll-bar" in _CSS

def test_topic_wiring():
    assert "cp.reduceTopic(state.protocol)" in _PAGE
    assert "k: 'topic.set'" in _PAGE
    # the open topic input is its own draft state, so the 4s poll can't clobber it
    assert "const [topicDraft, setTopicDraft] = useState<string | null>(null);" in _PAGE

def test_tuned_presence_wiring():
    assert "cp?.reduceTuned?.([...state.protocol])" in _PAGE
    assert "k: 'jbx.tune', on: 1" in _PLAYER and "k: 'jbx.tune', on: 0" in _PLAYER
    assert "chat-user-tuned" in _PAGE and ".chat-user-tuned" in _CSS

def test_bus_surfaces_paint_together():
    """One bus log -> every reduced surface (a fresh event may touch any of
    them; painting piecemeal is how surfaces drift stale). The page folds each
    surface from the same state.protocol, so one arrival repaints them all."""
    for fold in ("cp.reducePins(state.protocol)", "cp.reduceTopic(state.protocol)",
                 "cp.reducePoll(state.protocol)", "cp?.reduceTuned?.([...state.protocol])"):
        assert fold in _PAGE, fold

def test_polls_are_room_only():
    """Bus events mean nothing in a PM — the poll button must hide there."""
    gate = _COMPOSER[:_COMPOSER.index("chat.composer.poll")][-300:]
    assert "p.isRoom" in gate

def test_p4_review_catches_pinned():
    """P4 adversarial review — the catches that still apply on the React page:
    (1) the room switch tunes out to the OLD room (the jbx.tune off event goes
    where we were listening, or we'd show as listening there forever); (2)
    the tuned map folds once per change, never once per member. (chat.js's
    third, a protocol event rebuilding the head mid-search, has no React
    twin: the head is drawn from state, not rebuilt over the input.)"""
    # behavior: -ui/chat-jukebox.test.tsx "the player outlives the page..."
    # (a page in another room sends the tune-off to SoulSync, the old room)
    tune_out = _PLAYER[_PLAYER.index("export function stopPlayer(): void {"):]
    tune_out = tune_out[:tune_out.index("\n}\n")]
    assert "const s = session;" in tune_out
    assert "void s.deps.protocol(s.room, { k: 'jbx.tune', on: 0 })" in tune_out
    assert "if (session && session.room !== room) stopPlayer();" in _PLAYER
    assert _PAGE.count("reduceTuned") == 1
    row = _PAGE[_PAGE.index("const userRow = "):]
    assert "reduceTuned" not in row[:row.index("\n  );\n")]

def test_poll_dismissal_survives_refresh():
    """a dismissed closed poll stays dismissed across a refresh, under the
    same key chat.js used (its node harness left with its page code; the page
    pins it in -ui/chat-poll.test.tsx)"""
    assert "return `chat_poll_dismissed:${JSON.stringify([self, room])}`;" in _POLL
    test = (_UI / "chat-poll.test.tsx").read_text(encoding="utf-8")
    assert "dismissing it sticks" in test

