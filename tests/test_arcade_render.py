"""The Arcade surface (arcade P3) — escaping + honesty, run for real.

Two things can go wrong on this surface and neither raises an exception.

A Soulseek username is remote input from a stranger, and it lands in a game
card, the player line, the sidebar row and several title="" attributes — the
same XSS contract as the message renderer applies. And because the board is a
fold rather than server state, what it draws has to match what the fold says:
a "your move" badge on the wrong player, or a Join button on a game you are
already sitting in, has people making moves the room silently rejects.

The Arcade is the React chat page's since the handover (chat.js's arcade
renderers and tests/js/arcade_render_harness.mjs left with its page code);
React renders remote names as text, never html, and its own tests drive the
boards (webui/src/routes/chat/-ui/chat-arcade.test.tsx). These pins hold the
wiring that keeps the Arcade honest, now against the page's code.
"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CHAT_JS = (_ROOT / "webui" / "static" / "chat.js").read_text(encoding="utf-8", errors="replace")
_INDEX = (_ROOT / "webui" / "index.html").read_text(encoding="utf-8", errors="replace")
_CHAT = _ROOT / "webui" / "src" / "routes" / "chat"
_HOOK = (_CHAT / "-use-arcade.ts").read_text(encoding="utf-8", errors="replace")
_RULES = (_CHAT / "-chat.arcade.ts").read_text(encoding="utf-8", errors="replace")
_UI = (_CHAT / "-ui" / "chat-arcade.tsx").read_text(encoding="utf-8", errors="replace")
_PAGE = (_CHAT / "-ui" / "chat-page.tsx").read_text(encoding="utf-8", errors="replace")
_LOGIC = (_CHAT / "-chat.logic.ts").read_text(encoding="utf-8", errors="replace")



class TestWiring:
    def test_engine_and_fold_load_before_chat(self):
        # chat.js reads both off window at call time, but loading them after
        # it would leave the first render with no Arcade at all.
        # Match the script tags specifically — "chat.js" also appears in a
        # comment further up the file.
        def tag(name):
            marker = f"filename='{name}'"
            assert marker in _INDEX, name
            return _INDEX.index(marker)

        assert tag("chess-engine.js") < tag("chat.js")
        assert tag("chat-games.js") < tag("chat.js")
        # The fold depends on the engine.
        assert tag("chess-engine.js") < tag("chat-games.js")

    def test_arcade_is_a_view_not_a_channel(self):
        # The channel list must stay message-only: every channel tag has to
        # resolve somewhere a message is readable ("nothing is ever
        # invisible"), and a channel rendering a chessboard would break that.
        chans = _LOGIC[_LOGIC.index("export const CHAT_CHANNELS"):]
        chans = chans[:chans.index("];")]
        assert "arcade" not in chans
        assert "const arcOn = !!arc.view" in _PAGE

    def test_switching_to_a_channel_leaves_the_arcade(self):
        assert "// a channel leaves the arcade\n                                    arc.close();" in _PAGE

    def test_the_arcade_takes_the_message_column(self):
        # the board replaces the message list while it is open, it never
        # stacks under it
        assert "{arcOn ? (\n            <ArcadeView" in _PAGE

    def test_composer_is_hidden_in_the_arcade(self):
        # the composer only renders outside the arcade, so a stray send can't
        # post into the channel the user isn't looking at
        after = _PAGE[_PAGE.index("{arcOn ? (\n            <ArcadeView"):]
        assert after.index("<ChatComposer") > after.index(") : (")



    def test_moves_are_never_applied_optimistically(self):
        # Our own carrier comes back through the room like everyone else's.
        # An optimistic board could disagree with the fold with no way to
        # tell which was right.
        assert "nothing is applied optimistically" in _HOOK

    def test_illegal_moves_never_reach_the_bus(self):
        # The fold owns "what does this move produces", for every variant. The
        # preview MUST carry the actor's seat: battleship's apply() refuses to
        # judge a move without knowing who made it.
        assert "const next = cg.previewMove(g, uci, seatOf(g, selfName));\n      if (!next) return false;" in _HOOK
        # Votes are cast for the ROOM's seat, and that is the actor they preview as.
        assert "cg.previewMove(g, uci, g.roomSeat || undefined)" in _HOOK

    def test_move_carries_ply_and_checkpoint(self):
        # Without `n` a duplicate delivery double-applies; without `f` a
        # client that missed the opening can never join the game.
        assert "{ k: 'gm.move', g: gid, v: g.variant, n: g.ply, m: uci, f: next.fen }" in _HOOK

    def test_the_room_seat_has_no_owner(self):
        # Nobody can emit gm.move for the room, so the fold commits its move
        # once enough distinct people vote for the same one.
        games_js = (_ROOT / "webui" / "static" / "chat-games.js").read_text(encoding="utf-8")
        assert "if (game.roomSeat) return;        // that seat belongs to everyone" in games_js
        assert "if (tally[vuci] < game.voteK) return;" in games_js
        # The opponent is playing against the room and gets no ballot.
        assert "if (_seatOf(game, user)) return;               // the opponent does not vote" in games_js

    def test_sync_is_stingy(self):
        # Every carrier is visible noise to vanilla Soulseek clients, so the
        # heartbeat only fires after a long quiet spell, once per game per
        # cooldown, for our own games, and never when the ball is with us.
        assert "SYNC_QUIET_MS" in _RULES and "SYNC_EVERY_MS" in _RULES
        assert "!!seatOf(g, self) &&\n        !isMyMove(cg, g, self) &&" in _RULES

    def test_any_client_may_answer_a_sync(self):
        # Deliberately widened: every SoulSync client in the room folds every
        # game, so restricting answers to the two players threw away the whole
        # room's memory. Safe because answers are corroborated, not trusted.
        assert "void send({ k: 'gm.state', g: g.id, n: g.ply, f: g.fen })" in _HOOK
        games_js = (_ROOT / "webui" / "static" / "chat-games.js").read_text(encoding="utf-8")
        assert "} else if (!quorum && !_seatOf(game, user)) {" in games_js

    def test_recovery_is_corroborated_not_trusted(self):
        # "Furthest along wins" would reward lying outright: a bad client
        # claims ply 999 and takes over every time. Answers are grouped by
        # POSITION and need independent backing.
        games_js = (_ROOT / "webui" / "static" / "chat-games.js").read_text(encoding="utf-8")
        assert "var STATE_QUORUM = 2;" in games_js
        assert "game.answers[stFen]" in games_js
        assert "var backers = Object.keys(slot.by).length;" in games_js

    def test_recovery_never_moves_backwards(self):
        # A stale majority must not delete real moves.
        games_js = (_ROOT / "webui" / "static" / "chat-games.js").read_text(encoding="utf-8")
        assert "return;                       // we are level or ahead: we answer, not adopt" in games_js
        assert "if (tn < game.ply) return;    // even then, never rewind" in games_js

    def test_answers_are_staggered(self):
        # Every client in the room can answer, so without a spread sixteen
        # people shout the same position at once; and nobody answers a
        # position the room already backs.
        assert "ANSWER_SPREAD_MS" in _RULES
        assert "}, answerDelay(selfName));" in _HOOK
        assert "< cg.STATE_QUORUM" in _RULES

    def test_automatic_sync_never_settles_a_disagreement(self):
        # Otherwise whoever re-broadcast last would simply win. A frozen game
        # moves only when a human sends gm.sync with r:1.
        games_js = (_ROOT / "webui" / "static" / "chat-games.js").read_text(encoding="utf-8")
        assert "var accepted = game.syncReq && game.syncReq.reset &&" in games_js
        assert "if (!quorum && !accepted) return;" in games_js
        assert "if (accept) f.r = 1;" in _HOOK

    def test_acknowledgement_costs_nothing(self):
        # Derived from carriers we already send -- no ack round trip.
        assert "export function ackLine(" in _RULES
        games_js = (_ROOT / "webui" / "static" / "chat-games.js").read_text(encoding="utf-8")
        assert "game.ack[user] = Math.max(game.ack[user] || 0" in games_js

    def test_connect4_moves_are_throttled(self):
        # Every move is a real room message; the floor keys on the EXACT
        # action (game + move), not on time alone, so battleship's
        # auto-answer and the player's own shot both go.
        assert "if (key === lastMove.current.key && Date.now() - lastMove.current.at < 600) return false;" in _HOOK

    def test_the_fold_is_keyed_on_the_log_itself(self):
        # Keying on length alone served a stale fold whenever a different log
        # happened to be the same size.
        fold = _HOOK[_HOOK.index("const st: ArcState = useMemo(() => {"):]
        assert "cg.reduceGames([...events]" in fold[:600]
        assert "}, [cg, cp, events]);" in fold[:900]

    def test_click_to_move_exists_alongside_drag(self):
        # Drag alone would make the board unusable on a phone.
        assert "draggable={draggable}" in _UI
        assert "onDragStart=" in _UI and "onClick=" in _UI

    def test_ratings_order_is_not_client_local(self):
        # Elo is order-dependent, so the fold order must not come from
        # anything that differs between clients. Finish times arrive from
        # each user's own slskd, so they are compared at whole-second
        # resolution with the game id as a total tiebreak.
        games_js = (_ROOT / "webui" / "static" / "chat-games.js").read_text(encoding="utf-8")
        assert "Math.floor(a.lastAt / 1000)" in games_js
        assert "a.id < b.id ? -1" in games_js

    def test_adopted_games_are_not_rated(self):
        games_js = (_ROOT / "webui" / "static" / "chat-games.js").read_text(encoding="utf-8")
        assert "!g.partial" in games_js

    # (the click-routing order pin for chat.js's delegated lobby handler left
    # with the handover: the React arcade gives each action its own button
    # with its own handler, pinned in webui/src/routes/chat/-ui/chat-arcade.test.tsx)

    def test_a_card_is_not_a_button(self):
        # <button> inside <button> is invalid HTML and the parser rearranges it.
        assert '<div key={g.id} className={`chat-arc-card' in _UI

    def test_promotion_is_asked_not_assumed(self):
        # Under-promotion is occasionally the only winning move.
        assert "arc.setView((x) => (x ? { ...x, promo: { from, to } } : x));" in _UI
