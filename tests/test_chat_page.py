"""Chat P2 — the Chat page wiring across both sidebars (pin tests).

One chat page serves the whole app. Since the handover it is the React page
(webui/src/routes/chat), whose root carries #chat-page: the music nav opens
/chat, the video nav hands /video-chat to /chat?media=video. chat.js keeps
only its app-wide parts. These pins hold the seams together (nav entries,
deep links, page registration, the hand-off, and the remote-username
attribute escaping); the page's own wiring is pinned by its vitest suites.
"""

from __future__ import annotations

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
        assert "'video-chat': 1 }" in _VSIDE_JS            # HANDED_OFF: no url re-assert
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
        # Soulseek usernames are remote input. esc() is now a pure string
        # escaper covering BOTH contexts (quotes included) and attr aliases it
        # — attribute interpolations stay safe whichever name they use.
        assert "var attr = esc" in _CHAT_JS
        assert ".replace(/\"/g, '&quot;')" in _CHAT_JS
        assert "data-chat-user=\"' + attr(" in _CHAT_JS
        assert "data-chat-open-pm=\"' + attr(" in _CHAT_JS

    def test_chat_js_draws_and_polls_nothing(self):
        # the React page polls and renders; chat.js binding or polling the
        # React root would double every request and write into its DOM
        assert "function bind()" not in _CHAT_JS
        assert "function startPolling" not in _CHAT_JS
        assert "soulsync:video-page-shown" not in _CHAT_JS
        assert "function q(sel) { return null; }" in _CHAT_JS
        assert "function pageVisible() { return false; }" in _CHAT_JS

    def test_read_only_composer_when_sending_gated(self):
        assert "Read-only" in _CHAT_JS
        assert "input.disabled = !state.canSend" in _CHAT_JS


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
        # Only the download-candidates row remains on the vanilla side.
        assert dl.count("data-chat-msg-user=") == 1
        # candidates: only SOULSEEK peers are messageable (torrent rows aren't users)
        assert "/soulseek/i.test(String(c.source))" in dl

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
        assert "data-chat-browse-retry" in _CHAT_JS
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
    message lands, and archive replay on room open never ghost-types."""

    def test_wiring(self):
        js = (_ROOT / "webui" / "static" / "chat.js").read_text(encoding="utf-8", errors="replace")
        assert "_maybeSendTyping" in js and "sendProtocol('typ', {})" in js
        assert "< 20000) return;" in js                        # the frugality throttle
        assert "_TYP_TTL = 25000" in js
        assert "_clearTypingFor(res.body.messages)" in js      # message beats indicator
        assert "typingArmedAt" in js                           # archive replay guard
        assert "!== state.selfName" in js.split("p.k === 'typ'", 1)[1][:200]
        # the React page shows it under the composer
        assert "typing={isRoom ? typingLine(" in _PAGE_TSX
        css = (_ROOT / "webui" / "static" / "style.css").read_text(encoding="utf-8", errors="replace")
        assert ".chat-typing" in css


class TestSlashCommands:
    """/play /skip /tune /topic /poll /pin /gif /shrug — power-user glue
    over existing features. Autocomplete shares the mention pop; unknown
    /words fall through as plain messages (never eaten)."""

    def test_wiring(self):
        js = (_ROOT / "webui" / "static" / "chat.js").read_text(encoding="utf-8", errors="replace")
        assert "SLASH_COMMANDS" in js and "_runSlash" in js
        for cmd in ("'play'", "'skip'", "'tune'", "'topic'", "'poll'", "'pin'", "'gif'", "'shrug'"):
            assert "cmd === " + cmd in js, cmd
        # unknown commands are sent as text, not swallowed
        run = js[js.index("function _runSlash"):js.index("function pickMention")]
        assert run.rstrip().endswith("// unknown /word → plain message\n    }") or "return false;" in run[-200:]
        # Tab completes the first hit; commands never emit typing noise
        assert "data-chat-slash-pick" in js
        assert "=== '/') return;" in js.split("function _maybeSendTyping", 1)[1][:600]
        # send() intercepts before posting
        send_fn = js[js.index("function send()"):js.index("function send()") + 3000]
        assert "_runSlash(text)" in send_fn


class TestReactionLiveUpdate:
    """Reactions used to require a full page reload to appear (Boulder):
    mergeMessages only ADDED new messages, so a reaction on a message already
    in view never updated; renderMessages also skips a repaint when only
    reactions change (its fingerprint is newest-timestamp+count). Fixed with
    reconcile-on-merge + forced repaint + optimistic self-reaction."""

    def test_merge_reconciles_reactions_on_existing_messages(self):
        merge = _CHAT_JS[_CHAT_JS.index("function mergeMessages"):
                         _CHAT_JS.index("function _addReactor")]
        # existing messages get their reactions reconciled, not just skipped
        assert "existing.reactions = m.reactions" in merge
        assert "_reapplyPendingReactions(existing)" in merge
        # a reaction-only change still forces renderMessages to repaint
        assert "if (reactionsChanged) state.lastStamp = null;" in merge

    def test_send_reaction_is_optimistic_with_pending_guard(self):
        send = _CHAT_JS[_CHAT_JS.index("function sendReaction"):
                        _CHAT_JS.index("function sendReaction") + 1600]
        assert "_addReactor(msg, emoji, state.selfName)" in send   # instant local chip
        assert "state.pendingReactions[_msgKey(msg) + '|' + emoji] = 1" in send
        assert "renderMessages(state.msgs)" in send                # repaint now
        # a failed send rolls the optimistic mark back
        assert "delete state.pendingReactions[_msgKey(msg) + '|' + emoji]" in send

    def test_pending_reactions_clear_on_server_confirm(self):
        fn = _CHAT_JS[_CHAT_JS.index("function _reapplyPendingReactions"):
                      _CHAT_JS.index("function _reapplyPendingReactions") + 900]
        assert "delete state.pendingReactions[pk]" in fn   # confirmed → stop forcing
        assert "_addReactor(m, emoji, me)" in fn           # meanwhile keep it visible


class TestPollHiccupTolerance:
    """#1194 (wishx): "chat is unavailable more often than it's available".

    One slow slskd answer against the 5s hydrate timeout made the page WIPE a
    working room with the full error screen until the next good poll — on a
    busy install the 4s loop flapped between chat and the error page all day.
    A failed poll over rendered content now keeps the room and shows a quiet
    reconnecting pill; the full problem screen needs a cold load or three
    consecutive misses.
    """

    def test_failed_polls_route_through_the_streak_not_straight_to_the_wipe(self):
        # both pollers (room + dm) tolerate hiccups
        assert _CHAT_JS.count("pollProblem(") >= 2
        assert "pollRecovered()" in _CHAT_JS
        assert "failStreak" in _CHAT_JS
        # the full wipe is gated on no-content-yet or a real streak
        assert "state.failStreak >= 3" in _CHAT_JS

    def test_the_gate_is_per_view_not_the_room_message_store(self):
        """state.msgs is the ROOM store and openPm does NOT clear it, so
        reading it from the DM view answers with the room's leftovers: a DM
        that fails right after you open it would sit on "Loading..." behind a
        pill instead of saying what is wrong. The gate is a per-view flag,
        reset on every switch and set only where that view paints."""
        assert "renderedOk" in _CHAT_JS
        # read each call's FULL argument span, not just the line the call name
        # is on: these are multi-line calls, and a line-scoped assertion passed
        # happily against a deliberately regressed gate (caught by negative-
        # checking this very test).
        parts = _CHAT_JS.split("pollProblem(")
        # parts[0] precedes the first occurrence; a segment whose PRECEDING
        # text ends in "function " is the definition, not a call site.
        calls = [seg for head, seg in zip(parts[:-1], parts[1:])
                 if not head.endswith("function ")]
        assert len(calls) >= 2
        for call in calls:
            depth, args = 1, []
            for ch in call:
                if ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    if depth == 0:
                        break
                args.append(ch)
            args = ''.join(args)
            assert "state.msgs" not in args, args
            assert "renderedOk" in args, args
        # cleared on BOTH view switches
        open_room = _CHAT_JS.split("function openRoom", 1)[1].split("function ", 1)[0]
        open_pm = _CHAT_JS.split("function openPm", 1)[1].split("function ", 1)[0]
        assert "renderedOk = false" in open_room
        assert "renderedOk = false" in open_pm

    def test_the_pill_never_touches_the_rendered_messages(self):
        # the pill inserts BEFORE the messages host; innerHTML of the room is
        # only rewritten by renderProblem (cold load / real outage)
        assert "insertBefore(pill, head)" in _CHAT_JS
        assert "chat-reconnect-pill" in _CHAT_JS
        css = (_ROOT / "webui" / "static" / "style.css").read_text(encoding="utf-8", errors="replace")
        assert ".chat-reconnect-pill" in css

    def test_recovery_clears_both_streak_and_pill(self):
        recovered = _CHAT_JS.split("function pollRecovered", 1)[1].split("}", 1)[0]
        assert "failStreak = 0" in recovered
        body = _CHAT_JS.split("function pollRecovered", 1)[1][:200]
        assert "_reconnectPill(false)" in body
