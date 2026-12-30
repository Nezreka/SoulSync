"""Chat P2 — the Chat page wiring across both sidebars (pin tests).

One chat page serves the whole app. Since the handover it is the React page
(webui/src/routes/chat), whose root carries #chat-page: the music nav opens
/chat, the video nav hands /video-chat to /chat?media=video. chat.js keeps
only its app-wide parts. These pins hold the seams together (nav entries,
deep links, page registration, the hand-off, and the remote-username
attribute escaping); the page's own wiring is pinned by its vitest suites.
"""

from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_HTML = (_ROOT / "webui" / "index.html").read_text(encoding="utf-8", errors="replace")
_CHAT_JS = (_ROOT / "webui" / "static" / "chat.js").read_text(encoding="utf-8", errors="replace")
_INIT_JS = (_ROOT / "webui" / "static" / "init.js").read_text(encoding="utf-8", errors="replace")
_VSIDE_JS = (_ROOT / "webui" / "static" / "video" / "video-side.js").read_text(
    encoding="utf-8", errors="replace")
_VSIDE_CSS = (_ROOT / "webui" / "static" / "video" / "video-side.css").read_text(
    encoding="utf-8", errors="replace")
_REACT_CHAT = _ROOT / "webui" / "src" / "routes" / "chat"
_PAGE_TSX = (_REACT_CHAT / "-ui" / "chat-page.tsx").read_text(encoding="utf-8", errors="replace")


def _react(name):
    return (_REACT_CHAT / name).read_text(encoding="utf-8", errors="replace")


class TestNavAndPage:
    def test_nav_entries_in_both_system_sections(self):
        assert 'data-page="chat" href="/chat"' in _HTML
        assert 'data-video-page="video-chat" href="/video-chat"' in _HTML
        assert 'id="chat-nav-badge"' in _HTML          # unread badge slots (P3)
        assert 'id="video-chat-nav-badge"' in _HTML

    def test_the_page_is_react_and_chat_js_still_loads(self):
        # chat.js's #chat-page section left with the handover; the React root
        # carries the id (style.css scopes its chat layout to it), ONE of it
        assert 'id="chat-page"' not in _HTML
        assert "data-chat-messages" not in _HTML
        assert '<div id="chat-page"' in _PAGE_TSX
        # chat.js stays for its app-wide parts
        assert "filename='chat.js'" in _HTML


class TestRouting:
    def test_music_deeplink_and_loader(self):
        deeplink_pages = _INIT_JS.split("_DEEPLINK_VALID_PAGES", 1)[1].split("]);", 1)[0]
        assert "'chat'" in deeplink_pages
        # React owns the page: loadPageData has nothing to open for it, and
        # chat.js has no open() to call any more
        assert "case 'chat':" not in _INIT_JS
        assert "ChatPage.open()" not in _INIT_JS

    def test_video_side_hands_chat_to_the_react_page(self):
        # not a css-revealed shared music page any more: /video-chat goes to
        # /chat?media=video, the shell staying on the video side
        assert "'video-chat': 'chat'" not in _VSIDE_JS
        assert "{ id: 'video-chat', label: 'Chat', shared: true }" in _VSIDE_JS
        assert "if (pageId === 'video-chat') { gotoUnifiedChat(mode); return; }" in _VSIDE_JS
        assert "wsr.navigateToPage('chat', { query: { media: 'video' }" in _VSIDE_JS
        assert "if (path === '/chat') return media === 'video' ? 'video-chat' : null;" in _VSIDE_JS
        assert re.search(r"HANDED_OFF = \{[^}]*'video-chat': 1", _VSIDE_JS)            # HANDED_OFF: no url re-assert
        # CSS reveal: the React host shows on the video side, the video host hides
        assert 'body[data-side="video"][data-video-page="video-chat"] #webui-react-root' in _VSIDE_CSS
        assert ('body[data-side="video"][data-video-page="video-chat"] #video-page-host'
                in _VSIDE_CSS)
        assert '[data-video-page="video-chat"] #chat-page' not in _VSIDE_CSS
        # and the shell asks video-chat's permission for that view
        assert "chat: { media: ['video'], videoPage: 'video-chat' }" in _INIT_JS

    def test_react_manifest_owns_chat(self):
        ts = (_ROOT / "webui" / "src" / "platform" / "shell" / "route-manifest.ts").read_text(
            encoding="utf-8", errors="replace")
        assert "{ pageId: 'chat', path: '/chat', kind: 'react' }" in ts


class TestChatModule:
    def test_the_showing_check_works_on_both_sides(self):
        # the mention toast and the room badge go quiet while the page is on
        # screen: computed layout, the one signal true on both sides
        showing = _CHAT_JS.split("function chatShowing")[1].split("\n    }")[0]
        assert "page.offsetParent !== null && !document.hidden" in showing
        assert "classList.contains('active')" not in showing

    def test_remote_usernames_are_attribute_escaped(self):
        # Soulseek usernames are remote input. esc() is a pure string escaper
        # covering BOTH contexts (quotes included) and attr aliases it, for
        # the cards chat.js still draws; the React page sets attributes
        # through JSX, which escapes them itself.
        assert "var attr = esc" in _CHAT_JS
        assert ".replace(/\"/g, '&quot;')" in _CHAT_JS

    def test_chat_js_draws_and_polls_nothing(self):
        # the React page polls and renders; chat.js binding or polling the
        # React root would double every request and write into its DOM. its
        # page code is gone, not just unreachable
        for gone in ("function bind()", "function startPolling", "function refresh()",
                     "function renderMessages", "function openRoom", "soulsync:video-page-shown",
                     "function q(sel)", "function pageVisible"):
            assert gone not in _CHAT_JS, gone

    def test_read_only_composer_when_sending_gated(self):
        assert "'Read-only, chat sending is admin-only on this server'" in _PAGE_TSX
        composer = _react("-ui/chat-composer.tsx")
        assert "disabled={!p.canSend}" in composer


class TestPush:
    """P3 — socket push: badges + PM toasts without the page open."""

    def test_server_loop_is_idle_gated_and_baselines(self):
        ws = (_ROOT / "web_server.py").read_text(encoding="utf-8", errors="replace")
        loop = ws.split("def _emit_chat_push_loop")[1].split("\ndef ")[0]
        assert "_has_connected_clients()" in loop        # zero slskd calls when idle
        assert "IS_SHUTTING_DOWN" in loop
        assert "baseline, never replay history" in loop  # boot must not spam badges
        assert "prev >= 0 and unread > prev" in loop     # toast only on a RISING count
        assert "socketio.start_background_task(_emit_chat_push_loop)" in ws

    def test_core_routes_events_into_the_chat_module(self):
        core = (_ROOT / "webui" / "static" / "core.js").read_text(encoding="utf-8", errors="replace")
        assert "socket.on('chat:room_message'" in core
        assert "socket.on('chat:unread'" in core
        assert "ChatPage.onRoomMessages" in core and "ChatPage.onUnread" in core

    def test_badges_update_on_both_sidebars(self):
        assert "'chat-nav-badge', 'video-chat-nav-badge'" in _CHAT_JS
        # opening the room clears its share of the badge
        assert "unread.room = 0; updateBadges();" in _CHAT_JS
        # a rising PM count toasts (journals into the bell); reads stay silent
        assert "d.grew && typeof showToast === 'function'" in _CHAT_JS


class TestMessageUserHooks:
    """P4 — message-this-user from download/search surfaces."""

    def test_delegated_capture_handler(self):
        assert "data-chat-msg-user" in _CHAT_JS
        assert "}, true);" in _CHAT_JS          # capture phase beats card handlers
        assert "messageUser" in _CHAT_JS

    def test_download_surfaces_render_the_hook(self):
        """Every surface listing a Soulseek peer offers "message this user".

        The basic-search album and track cards used to live in downloads.js;
        they are React now (webui/src/routes/search/-ui/basic-results.tsx), so
        the guard follows them there rather than shrinking to whatever is left.
        """
        dl = (_ROOT / "webui" / "static" / "downloads.js").read_text(
            encoding="utf-8", errors="replace")
        # The download-candidates window left the vanilla side too (#2751):
        # a failed row's search is the one Interactive Search now.
        assert dl.count("data-chat-msg-user=") == 0
        search = (_ROOT / "webui" / "src" / "routes" / "library" / "-ui"
                  / "interactive-search.tsx").read_text(encoding="utf-8", errors="replace")
        assert "data-chat-msg-user={soulseekPeer(r)}" in search
        # only SOULSEEK peers are messageable: an indexer (usenet/torrent) row
        # or another source's "username" isn't a person
        peer = search[search.index("function soulseekPeer"):]
        peer = peer[:peer.index("\n}\n")]
        assert "if (effMeta(r).indexer) return '';" in peer
        assert "source === 'soulseek'" in peer and ": '';" in peer

        # ...and the two that moved. React escapes attribute values itself, so
        # there is no manual quote-stripping to assert here — the thing that
        # matters is that both card types still render the hook.
        results = (_ROOT / "webui" / "src" / "routes" / "search" / "-ui"
                   / "basic-results.tsx").read_text(encoding="utf-8", errors="replace")
        assert "data-chat-msg-user={username}" in results
        # the uploader lives in the shared facts line, and both the album row
        # and the track row render that line
        assert results.count("<Uploader username=") == 1
        assert results.count("<Facts result=") == 2


class TestChatModalStandard:
    """Boulder's design feedback (Jul 24): chat modals must follow the app's
    modal standard — accent-var chrome + modal-button actions, no hardcoded
    Spotify green — and browse failures must be honest + retryable."""

    def test_modal_actions_use_the_standard_buttons(self):
        # the chat modals' action rows ride modal-button, not chat-*-btn (the
        # React page's: browse download, rooms close, settings save)
        for name in ("chat-browse.tsx", "chat-rooms.tsx", "chat-settings.tsx"):
            src = (_REACT_CHAT / "-ui" / name).read_text(encoding="utf-8", errors="replace")
            assert 'className="modal-button modal-button--' in src, name

    def test_modal_css_is_accent_var_not_green(self):
        css = (_ROOT / "webui" / "static" / "style.css").read_text(
            encoding="utf-8", errors="replace")
        block = css[css.index(".chat-settings-overlay {"):css.index(".chat-input--area")]
        assert "#1db954" not in block                  # the green is gone
        assert "var(--accent-rgb)" in block            # themeable accent chrome
        # the standard card, as the theme token for #1a1a1a (26,26,26 in dark)
        assert "linear-gradient(135deg, rgb(var(--n26-rgb)" in block

    def test_browse_failure_offers_retry(self):
        browse = _react("-ui/chat-browse.tsx")
        assert "chat-browse-retry-row" in browse and "Try again" in browse
        py = (_ROOT / "api" / "chat.py").read_text(encoding="utf-8", errors="replace")
        assert "Trying again often works" in py
        assert "offline or not sharing" not in py      # the victim-blaming line

    def test_jukebox_controls_live_in_the_page_header(self):
        # Boulder: the jukebox bar (brand + listeners + add-a-song) rides
        # tools-page-header, not the panel; the panel below is queue-only
        header = _PAGE_TSX[_PAGE_TSX.index('className="tools-page-header chat-page-head"'):
                           _PAGE_TSX.index('className="chat-shell"')]
        assert "<JukeboxBar" in header
        rail = _PAGE_TSX[_PAGE_TSX.index('className="chat-rail"'):]
        rail = rail[:rail.index('className="chat-users"')]
        assert "<JukeboxPanel" in rail                 # queue/player card in the right rail
        assert "<JukeboxBar" not in rail               # ...without a second add-song form


class TestBusSurfacePlacement:
    """Boulder's layout round 2: jukebox queue/player = right-rail card,
    pins = head-button popover (zero standing height), poll stays inline."""

    def test_pins_are_a_popover_not_a_bar(self):
        css = (_ROOT / "webui" / "static" / "style.css").read_text(
            encoding="utf-8", errors="replace")
        bar = css[css.index(".chat-pinbar {"):css.index(".chat-pins-title")]
        assert "position: absolute" in bar
    def test_poll_card_stays_inline_in_the_main_column(self):
        main = _PAGE_TSX[_PAGE_TSX.index('<main className="chat-main">'):
                         _PAGE_TSX.index('className="chat-rail"')]
        assert "<PollCard" in main
        assert "<JukeboxPanel" not in main             # the panel left the main column


class TestTypingIndicators:
    """typ events on the bus — deliberately frugal (every carrier is a
    visible noise line for vanilla clients): composition start + at most
    one refresh per 20s, 25s TTL, cleared instantly when the typer's
    message lands, and archive replay on room open never ghost-types. The
    React page's since the handover (-chat.store.test.ts "typing")."""

    def test_wiring(self):
        hook, store = _react("-use-chat.ts"), _react("-chat.store.ts")
        assert "void api.protocol(s.view.room, { k: 'typ' })" in hook
        assert "export const TYPING_SEND_GAP_MS = 20_000;" in hook      # the frugality throttle
        assert "Date.now() - lastTypingSent.current < TYPING_SEND_GAP_MS" in hook
        assert "export const TYPING_TTL_MS = 25_000;" in store
        assert "typing: clearTypersWhoSpoke(s.typing, merged.added)" in store  # message beats indicator
        assert "Date.now() > typingArmedAt.current" in hook            # archive replay guard
        assert "if (!a.user || a.user === selfOf(s)) return s;" in store  # never ourselves
        # the page shows it under the composer
        assert "typing={isRoom ? typingLine(" in _PAGE_TSX
        css = (_ROOT / "webui" / "static" / "style.css").read_text(encoding="utf-8", errors="replace")
        assert ".chat-typing" in css


class TestSlashCommands:
    """/play /skip /tune /topic /poll /pin /gif /shrug — power-user glue
    over existing features. Autocomplete shares the mention pop; unknown
    /words fall through as plain messages (never eaten). The React page's
    since the handover (-ui/chat-slash.test.tsx drives them)."""

    def test_wiring(self):
        slash = _react("-chat.slash.ts")
        for cmd in ("/play", "/skip", "/tune", "/topic", "/poll", "/pin", "/gif", "/shrug"):
            assert "c: '" + cmd + "'" in slash, cmd
            assert "chat.slash." + cmd[1:] in slash, cmd
        # unknown commands are sent as text, not swallowed
        run = _PAGE_TSX[_PAGE_TSX.index("const runSlash = "):]
        assert "if (!slashNames.has(cmd)) return false;" in run[:200]
        composer = _react("-ui/chat-composer.tsx")
        # submit() intercepts before posting
        submit = composer[composer.index("const submit = () => {"):][:600]
        assert "parseSlash(value)" in submit and "p.onSlash!(sl.cmd, sl.arg)" in submit
        # commands never emit typing noise
        hook = _react("-use-chat.ts")
        assert "value.startsWith('/')) return;" in hook


class TestReactionLiveUpdate:
    """Reactions used to require a full page reload to appear (Boulder):
    the merge only ADDED new messages, so a reaction on a message already in
    view never updated. The React page reconciles reactions on merge and
    shows our own at once, pending until the server echoes it
    (-chat.logic.test.ts, -chat.store.test.ts "reaction echo")."""

    def test_merge_reconciles_reactions_on_existing_messages(self):
        logic = _react("-chat.logic.ts")
        assert "const next: ChatMessage = { ...existing, reactions: m.reactions ?? [] };" in logic
        assert "!sameReactions(existing.reactions, next.reactions)" in logic

    def test_send_reaction_is_optimistic_with_pending_guard(self):
        hook = _react("-use-chat.ts")
        react = hook[hook.index("const react = useCallback("):][:700]
        assert "dispatch({ type: 'reactPending', key });" in react    # instant local chip
        # a failed send rolls the optimistic mark back
        assert "dispatch({ type: 'reactFailed', key });" in react

    def test_pending_reactions_clear_on_server_confirm(self):
        store = _react("-chat.store.ts")
        assert "confirmedReactions(msgs, new Set(s.pendingReactions), selfOf(s))" in store
        assert "s.pendingReactions.filter((k) => !done.has(k))" in store


class TestPollHiccupTolerance:
    """#1194 (wishx): "chat is unavailable more often than it's available".

    One slow slskd answer made the page WIPE a working room with the full
    error screen until the next good poll. A failed poll over rendered
    content keeps the room and shows a quiet reconnecting note; the full
    problem screen needs a cold load or three consecutive misses. The React
    page's since the handover (-chat.store.test.ts "hiccup -> reconnecting
    -> problem")."""

    def test_failed_polls_route_through_the_streak_not_straight_to_the_wipe(self):
        store = _react("-chat.store.ts")
        assert "export const FAIL_STREAK_LIMIT = 3;" in store
        assert "failStreak: s.failStreak + 1," in store
        assert "return !s.loaded || s.failStreak >= FAIL_STREAK_LIMIT;" in store

    def test_the_gate_is_per_view(self):
        """the "painted something" flag is per view: both switches reset it,
        so a DM that fails right after opening says what is wrong instead of
        sitting behind the room's leftovers"""
        store = _react("-chat.store.ts")
        for case in ("case 'openRoom':", "case 'openPm':"):
            body = store[store.index(case):][:600]
            assert "loaded: false," in body and "failStreak: 0," in body, case

    def test_the_note_never_touches_the_rendered_messages(self):
        assert "{reconnecting(state) ? (" in _PAGE_TSX
        store = _react("-chat.store.ts")
        assert "return !!s.problem && s.loaded && s.failStreak < FAIL_STREAK_LIMIT;" in store
