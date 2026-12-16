"""Room send format: envelope or plain (the "sent in bugs, showed up in
general" report).

"All messages" mode sends plain text so vanilla Soulseek clients can read it.
But a channel other than #general, and any thread, only exists inside the
envelope - a vanilla client is never "in" #bugs. Plain mode used to strip the
channel tag on the way out, so a message typed in #bugs landed in #general
with no warning (nanomite Sep 16, Deathwing Sep 17). The channel you are
standing in now wins over the filter.

The chat page is React since the handover and sends from
webui/src/routes/chat: these pins moved there from chat.js (_plainOn,
_tagRoomPayload and their node harness left with its page code). The
behaviour itself is pinned by -chat.logic.test.ts "send format".
"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CHAT = _ROOT / "webui" / "src" / "routes" / "chat"
_LOGIC = (_CHAT / "-chat.logic.ts").read_text(encoding="utf-8", errors="replace")
_USE_CHAT = (_CHAT / "-use-chat.ts").read_text(encoding="utf-8", errors="replace")


class TestWiring:
    def test_plain_mode_is_general_only(self):
        body = _LOGIC.split("export function plainMode(", 1)[1].split("\n}\n", 1)[0]
        assert "opts.ssOnly) return false" in body
        assert "opts.thread || opts.channel !== DEFAULT_CHANNEL" in body

    def test_every_send_path_tags_through_one_helper(self):
        # the composer, file share, GIF, cards and overlays all build the
        # payload here; a hand-built payload is how the wrong-channel bug got
        # in the first time
        assert "export function buildRoomPayload(" in _LOGIC
        assert "api.send(" in _USE_CHAT
        for call in _USE_CHAT.split("api.send(")[1:]:
            assert call.startswith("payload)"), "a room send built its payload by hand"
        assert _USE_CHAT.count("buildRoomPayload({") == 2      # sendWith + sendOverlay

    def test_the_behaviour_is_pinned_by_the_page_tests(self):
        test = (_CHAT / "-chat.logic.test.ts").read_text(encoding="utf-8", errors="replace")
        assert "describe('send format'" in test
