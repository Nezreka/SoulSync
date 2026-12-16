"""Chat notification logic — unread channel badges.

The unread fold is the line between "you have new messages" and "a reload
relights every badge". The chat page is React since the handover, and the
fold is its own (chat.js's copy, with tests/js/chat_notify_harness.mjs, left
with chat.js's page code); its behaviour is pinned by
webui/src/routes/chat/-chat.store.test.ts ("read markers only move forward")
and -chat.logic.test.ts. These pins hold the wiring, against the page's code.
chat.js keeps the nav badge, which is app-wide.
"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CHAT_JS = (_ROOT / "webui" / "static" / "chat.js").read_text(encoding="utf-8", errors="replace")
_USE_CHAT = (_ROOT / "webui" / "src" / "routes" / "chat" / "-use-chat.ts").read_text(
    encoding="utf-8", errors="replace")


class TestUnreadWiring:
    def test_markers_are_per_room(self):
        assert "store.get(`chat_chan_seen_${room}`)" in _USE_CHAT
        assert "`chat_chan_seen_${s.view.room}`," in _USE_CHAT

    def test_markers_persist_and_trust_nothing_from_storage(self):
        load = _USE_CHAT[_USE_CHAT.index("function loadChanSeen("):]
        load = load[:load.index("\n}\n")]
        assert "typeof v === 'string'" in load            # slug -> timestamp strings only
        assert "k.slice(0, 48)" in load and "v.slice(0, 40)" in load

    def test_push_arrivals_reach_the_page(self):
        # socket arrivals light the channel badges at once (the bug was that
        # only polls did): core.js re-sends the push as ss:chat-room-message
        # and the page merges it; chat.js only counts it for the nav badge
        # (and toasts a mention) unless that room's own view is on screen: a
        # DM or another room still counts. behavior: src/test/
        # chat-offpage-bus.test.ts "stay quiet only while that room itself is
        # on screen" and "in a DM, or for another room, the mention still says so"
        body = _CHAT_JS.split("function onRoomMessages")[1][:3000]
        assert "var reading = roomOnScreen(room);" in body
        assert "if (reading) {" in body and "unread.room +=" in body
        assert ("return chatShowing() && state.pageUp && state.viewing && !!room"
                " && room === state.room;") in _CHAT_JS
        assert "window.addEventListener('ss:chat-room-message'" in _USE_CHAT

    def test_active_channel_upkeep_advances_the_marker(self):
        # reading at the bottom advances the seen marker, so messages already
        # read don't become unread on a channel switch
        mark = _USE_CHAT[_USE_CHAT.index("const markRead = useCallback("):]
        mark = mark[:mark.index("}, []);")]
        assert "(s.chanSeen[s.channel] ?? '') < ch" in mark     # only forward
        setb = _USE_CHAT[_USE_CHAT.index("const setAtBottom = useCallback("):][:200]
        assert "if (v) markRead();" in setb

    def test_the_nav_badge_is_app_wide(self):
        assert "'chat-nav-badge', 'video-chat-nav-badge'" in _CHAT_JS
