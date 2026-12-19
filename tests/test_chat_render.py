"""Rich chat rendering (richchat P2) — the XSS contract, run for real.

Every decoded !SS1! envelope is remote input; renderRich/renderPlain are the
line between rich chat and stored XSS from a stranger on Soulseek. The
behavioral contract lives in tests/js/chat_render_harness.mjs (node, real
regex engine); this wrapper runs it and pins the wiring.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_CHAT_JS = (_ROOT / "webui" / "static" / "chat.js").read_text(encoding="utf-8", errors="replace")
# the page is React since the handover; renderRich/renderPlain stay in chat.js
# (the React page renders through them), the composer and clicks are React's
_UI = _ROOT / "webui" / "src" / "routes" / "chat" / "-ui"
_COMPOSER = (_UI / "chat-composer.tsx").read_text(encoding="utf-8", errors="replace")
_MESSAGES = (_UI / "chat-messages.tsx").read_text(encoding="utf-8", errors="replace")
_LOGIC = (_UI.parent / "-chat.logic.ts").read_text(encoding="utf-8", errors="replace")
_USE_CHAT = (_UI.parent / "-use-chat.ts").read_text(encoding="utf-8", errors="replace")
_TOOLS = (_UI / "chat-tools.tsx").read_text(encoding="utf-8", errors="replace")


def _node():
    return shutil.which("node") or shutil.which("node.exe")


@pytest.mark.skipif(_node() is None, reason="node not available")
def test_render_harness_passes():
    # relative path + cwd: the WSL-interop node.exe can't open /mnt/... paths
    res = subprocess.run([_node(), "chat_render_harness.mjs"],
                         cwd=str(_ROOT / "tests" / "js"),
                         capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr


class TestWiring:
    def test_rich_flag_selects_the_renderer(self):
        assert "m.rich ? renderRich(m.message) : renderPlain(m.message)" in _CHAT_JS

    def test_escape_first_then_format(self):
        # renderRich must never touch un-escaped text
        assert "esc(_preclean(text))" in _CHAT_JS
        # NUL sentinels can't be reached from user input
        assert "replace(/\\u0000/g, '')" in _CHAT_JS

    def test_toolbar_is_room_only(self):
        # a room you can send in, and not plain text (markdown is the envelope)
        gate = _COMPOSER[:_COMPOSER.index("<FormatToolbar")][-80:]
        assert "p.canSend && p.isRoom && !p.plain" in gate

    def test_emoji_picker_can_actually_close(self):
        # display:grid on the popover would override the [hidden] UA rule —
        # the explicit [hidden] restatement is what lets the toggle work
        css = (_ROOT / "webui" / "static" / "style.css").read_text(
            encoding="utf-8", errors="replace")
        assert ".chat-emoji-pop[hidden] { display: none !important; }" in css

    def test_spoiler_reveals_on_click(self):
        assert "data-chat-spoiler" in _CHAT_JS            # renderRich draws it
        assert "t.classList.add('chat-spoiler--shown')" in _MESSAGES   # the page reveals it

    def test_own_room_echo_renders_rich(self):
        # our own line shows at once as rich unless it went out as plain text
        assert "rich: !plain," in _USE_CHAT

    def test_external_clients_are_tagged_and_filterable(self):
        # a plaintext ROOM message = a non-SoulSync client; tagged + dimmed,
        # and the head toggle can hide them entirely (persisted)
        assert "const ext = opts.isRoom && !m.rich && !self;" in _LOGIC
        assert "chat-ext-tag" in _MESSAGES and "via Soulseek" in _MESSAGES
        assert "store.set('chat_ss_only'" in _USE_CHAT
        assert "from other Soulseek clients" in _MESSAGES

    def test_auto_join_has_an_opt_out(self):
        ws = (_ROOT / "web_server.py").read_text(encoding="utf-8", errors="replace")
        loop = ws.split("def _emit_chat_push_loop")[1].split("\ndef ")[0]
        # without this the loop re-joins an opted-out user every 6s (un-leaveable)
        assert "soulseek.chat_auto_join" in loop

    def test_deep_links_are_path_whitelisted(self):
        # only universal shapes chip: artist source-ids + tmdb video ids;
        # 'library'-source video ids are local rows and must never travel
        assert "video-detail\\/tmdb\\/(?:movie|show)" in _CHAT_JS
        assert "chat-ss-chip" in _CHAT_JS
        assert "video-detail/library" not in _CHAT_JS.replace(
            "NEVER 'library'-source video paths", "")

    def test_embeds_are_click_to_load_and_private(self):
        # nothing fetches until the reader clicks (IP privacy), youtube goes
        # through the nocookie host, and nothing sends a referrer out
        assert "data-chat-embed-img" in _CHAT_JS
        assert "youtube-nocookie.com/embed/" in _CHAT_JS
        # every remote-media emitter carries it: yt iframe, expanded image,
        # gif auto-embed, gif picker previews
        assert _CHAT_JS.count('referrerpolicy="no-referrer"') >= 4


class TestUnreadAffordances:
    """chatbic P1 — multiline composer, jump pill, NEW divider."""

    def test_composer_is_a_real_textarea(self):
        # composer redesign: bare input inside the fused panel
        assert '<textarea' in _COMPOSER
        assert 'className="chat-input chat-input--area chat-input--bare"' in _COMPOSER
        # Enter sends, Shift+Enter newlines — block syntax needs real newlines
        assert "e.key === 'Enter' && !e.shiftKey" in _COMPOSER

    def test_enter_respects_open_code_fences(self):
        # typing ``` then Enter must NEWLINE (Discord rule), not send the
        # fragment — this is why 'code blocks didn't work' live
        assert "if (fences % 2 === 1) return;" in _COMPOSER
        assert "pair: ['```\\n', '\\n```']" in _TOOLS

    def test_pm_self_messages_wear_our_name(self):
        # live-verified: slskd stamps username = the PARTNER on BOTH directions
        assert "if (self && !opts.isRoom) user = opts.selfName || 'you';" in _LOGIC

    def test_jump_pill_and_new_divider(self):
        assert 'className="chat-jump-pill"' in _MESSAGES
        assert 'className="chat-new-sep"' in _MESSAGES
        # the divider position freezes on room open; reading at the bottom
        # advances only the STORED marker
        assert "newMarker: store.get(`chat_seen_${name}`)," in _USE_CHAT
        assert "store.set(`chat_seen_${s.view.room}`, newest);" in _USE_CHAT
