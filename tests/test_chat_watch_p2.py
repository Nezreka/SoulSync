"""Movie night P2 — the room you actually enter.

Boulder: "when i click the movie night button it only seems to make me search for an
item, never makes me enter the movie night room. like i would enter the jukebox room."
Exactly right, and not a bug: phase 1 shipped the ballot (nominate → vote → start →
ownership probe → grab) and phase 2, the screen itself, was never built. This is that.

Four decisions are load-bearing and each is pinned below, because each one is invisible
until it is wrong:

1. **The screen survives a re-render.** The card redraws on every room event — several
   times a minute in a busy room. A ``<video>`` recreated that often restarts the film
   each time. The stage is keyed on the showing, so only a new showing makes a new one.
2. **Playback is opt-in.** Nothing plays until "Join party" — a real gesture, exactly
   like the jukebox's Tune in. A chat page that starts blasting a film because someone
   else pressed ▶ is a hostile page.
3. **Party XOR jukebox.** Two audio sources competing for the same ears is not a
   feature; joining a showing tunes you out of the jukebox.
4. **Position is derived, never published.** The party clock is a fold over the bus
   (started-at + pause/resume). The local element is corrected TOWARD it — a viewer
   scrubbing their own copy must never move the room.

Watch Together is the React chat page's since the handover (chat.js's watch party
left with its page code): these pins hold the same decisions against the page's
code (the hook, -use-watch.ts; its rules, -chat.watch.ts; the card, -ui/chat-watch.tsx),
and -ui/chat-watch.test.tsx drives them.
"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CSS = (_ROOT / "webui" / "static" / "style.css").read_text(encoding="utf-8")
_CHAT = _ROOT / "webui" / "src" / "routes" / "chat"
_USE_WATCH = (_CHAT / "-use-watch.ts").read_text(encoding="utf-8")
_RULES = (_CHAT / "-chat.watch.ts").read_text(encoding="utf-8")
_UI = (_CHAT / "-ui" / "chat-watch.tsx").read_text(encoding="utf-8")


def _action(name: str) -> str:
    """one action of useWatch's returned object, up to the next one"""
    start = _USE_WATCH.index("\n    " + name + ":")
    nxt = _USE_WATCH.find("\n    ", start + 1)
    while nxt != -1 and _USE_WATCH[nxt + 5] in " }/)":
        nxt = _USE_WATCH.find("\n    ", nxt + 1)
    return _USE_WATCH[start:nxt]


def _fn(src: str, name: str) -> str:
    """one top-level function of a module, up to the next top-level one"""
    start = src.index("function " + name + "(")
    nxt = src.find("\nfunction ", start + 1)
    nxt2 = src.find("\nexport function ", start + 1)
    ends = [n for n in (nxt, nxt2) if n != -1]
    return src[start:min(ends) if ends else len(src)]


def _effect(marker: str) -> str:
    """the effect after a comment in the hook"""
    at = _USE_WATCH.index(marker)
    return _USE_WATCH[at:_USE_WATCH.index("\n  }, [", at)]


# ── 1. the screen survives a re-render ───────────────────────────────────────

def test_the_stage_is_keyed_on_the_showing():
    stage = _fn(_UI, "Stage")
    assert "key={now.key}" in stage, "a new <video> only for a new showing"
    assert "if (!now || w.joined !== now.key) return null;" in stage


def test_a_new_showing_supersedes_the_one_you_joined():
    off = _effect("// a new showing, the end of one, or leaving the room: off the screen")
    assert "st.now.key !== joined" in off and "teardown()" in off


def test_leaving_the_room_takes_the_screen_down():
    """Both exits: the party ending, and navigating to another room."""
    off = _effect("// a new showing, the end of one, or leaving the room: off the screen")
    assert "!inRoom" in off and "!st.now" in off


# ── 2. opt-in ────────────────────────────────────────────────────────────────

def test_nothing_plays_without_a_join_gesture():
    stage = _fn(_UI, "Stage")
    assert "autoPlay" not in stage, "an autoplaying party is a hostile page"
    chip = _fn(_UI, "JoinChip")
    assert "onClick={w.join}" in chip and "▶ Join party" in chip


def test_the_join_button_only_appears_when_this_box_has_the_file():
    chip = _fn(_UI, "JoinChip")
    assert "if (w.owned[now.key] !== true) return null;" in chip, (
        "offering Join for a file you don't have would be a dead button")
    assert "w.denied" in chip, "a music-only profile has no ownership UI at all"


def test_leaving_is_possible_and_does_not_end_the_party_for_others():
    chip = _fn(_UI, "JoinChip")
    assert "onClick={w.leave}" in chip
    assert "the party carries on without you" in chip
    # Leave is local teardown only — it must not send an end carrier
    assert "\n    leave: teardown," in _USE_WATCH
    teardown = _USE_WATCH[_USE_WATCH.index("const teardown = useCallback"):]
    teardown = teardown[:teardown.index("}, []);")]
    assert "send(" not in teardown, (
        "leaving is a local decision — publishing watch.end would stop the film "
        "for everyone else in the room")


# ── 3. one pair of ears ──────────────────────────────────────────────────────

def test_joining_a_party_tunes_you_out_of_the_jukebox():
    join = _USE_WATCH[_USE_WATCH.index("const join = useCallback("):][:300]
    assert "onJoin();" in join
    page = (_CHAT / "-ui" / "chat-page.tsx").read_text(encoding="utf-8")
    assert "onJoin: jb.tuneOut," in page


# ── 4. the clock is the room's, not the viewer's ─────────────────────────────

def test_the_element_is_corrected_toward_the_fold_never_the_reverse():
    steer = _effect("// steer our copy to the room every 5s")
    assert "watchPosition(now, Date.now())" in steer, "position comes from the shared fold"
    assert "send(" not in steer, (
        "the local player must never publish — one viewer scrubbing would drag "
        "the whole room with them")


def test_drift_correction_has_slack():
    """Seeking on every tick would stutter; a second of drift in a film is
    invisible. The threshold is what makes this watchable."""
    fix = _fn(_RULES, "driftFix")
    assert "Math.abs(o.currentTime - want) > 2" in fix


def test_pause_and_resume_follow_the_party_state():
    fix = _fn(_RULES, "driftFix")
    assert "pause: o.paused && !o.videoPaused" in fix
    steer = _effect("// steer our copy to the room every 5s")
    assert "paused: now.paused" in steer and "v.pause()" in steer


def test_the_sync_loop_is_cleared_on_teardown():
    """An interval left running after the party ends would keep poking a
    detached element forever."""
    steer = _effect("// steer our copy to the room every 5s")
    assert "clearInterval(t);" in steer and "clearTimeout(first);" in steer
    assert "if (!joined) return;" in steer


# ── codec honesty reaches the user ───────────────────────────────────────────

def test_the_playability_verdict_is_shown_before_it_bites():
    warn = _fn(_RULES, "stageWarning")
    assert "play.verdict === 'maybe'" in warn and "reasons" in warn


def test_a_browser_refusal_is_reported_not_left_as_a_black_rectangle():
    stage = _fn(_UI, "Stage")
    assert "onError={() =>" in stage and "w.setErr(" in stage
    assert "Your browser refused this file." in _fn(_RULES, "stageWarning")


def test_the_probe_failing_does_not_block_playback():
    """The verdict is an assist. The browser is the final authority, so a failed
    probe must not stop the element from trying."""
    probe = _USE_WATCH[_USE_WATCH.index("const probe = useCallback("):]
    probe = probe[:probe.index("[api],")]
    assert ".catch(() => {" in probe and "// an assist only: the browser has the last word" in probe


# ── the stream URL names a title, never a path ───────────────────────────────

def test_the_stream_url_carries_only_the_title_identity():
    where = _fn(_RULES, "where")
    assert "kd: e.kd, id: e.id" in where and "p.set('s'" in where and "p.set('e'" in where
    assert "path" not in where and "path" not in _fn(_RULES, "streamUrl")


def test_the_stage_is_styled():
    for cls in (".chat-watch-stagehost", ".chat-watch-video", ".chat-watch-stage-warn"):
        assert cls in _CSS, cls


# ── the flow fixes: start, join, and the silent gap ──────────────────────────
# Boulder: "i click ply button and i see a pause and end button and a join party
# button". Right — starting a showing and watching it were two separate gestures,
# which is nonsense for the person who just pressed ▶.

def test_pressing_play_also_joins_the_showing():
    """▶ IS the opt-in gesture. Requiring a second click to watch your own pick
    was the wrong reading of "playback is opt-in"."""
    start = _action("start")
    assert "autoJoin.current = key" in start
    assert "send({ k: 'watch.start'" in start


def test_the_auto_join_waits_for_the_fold_not_a_local_guess():
    """The showing only exists once the reducer says so — joining before that
    would race the bus and mount a screen for a party that never started."""
    settle = _effect("// intents settle against the fold")
    assert "st.now?.key === autoJoin.current" in settle


def test_the_auto_join_does_not_fire_for_a_file_this_box_lacks():
    """Otherwise starting a showing you don't own mounts an empty player
    instead of leaving the Grab path visible."""
    settle = _effect("// intents settle against the fold")
    assert "owned[st.now.key] === true && joined !== st.now.key" in settle


def test_start_now_nominates_and_starts_in_one_gesture():
    """Alone in a room, nominate → vote → start is three gestures of ceremony
    to watch your own film. The ballot is untouched for real parties."""
    nom = _action("nominate")
    assert "if (now) autoStart.current = n.key;" in nom
    assert _UI.count("Start now") >= 2      # films and episodes


def test_the_pending_start_is_confirmed_against_the_fold():
    """We never fire watch.start from a locally-guessed key — the hook waits
    for the nomination to actually appear in the reducer's output first."""
    settle = _effect("// intents settle against the fold")
    assert "st.noms.find((n) => n.key === autoStart.current)" in settle
    assert "autoStart.current = '';" in settle, "the intent must be consumed, not repeated"


def test_the_ownership_probe_gap_is_named():
    """An empty action row while the probe is out is indistinguishable from
    'this is broken' — and that gap is exactly when the user is looking hardest
    for the play button."""
    chip = _fn(_UI, "JoinChip")
    assert "if (!(now.key in w.owned))" in chip
    assert "checking your library" in chip


def test_the_waiting_chip_is_styled():
    assert ".chat-watch-own--wait" in _CSS


# ── the squooshed card ───────────────────────────────────────────────────────
# Boulder: "all squooshed together and overlapping".

def test_the_nomination_controls_are_grouped_so_they_can_wrap():
    """As bare flex siblings they shrank below their own text and collided.
    Grouping them is what lets them drop to a second line instead."""
    assert 'className="chat-watch-row-acts"' in _UI


def test_the_row_is_a_grid_with_the_controls_on_their_own_line():
    assert "grid-template-areas: \"thumb main\" \"acts acts\"" in _CSS


def test_controls_keep_their_intrinsic_width():
    """flex: 0 0 auto is the actual fix for the overlap — without it they
    compress below their content no matter what the container does."""
    assert ".chat-watch-row-acts > * { flex: 0 0 auto; }" in _CSS
    assert ".chat-watch-now-acts > * { flex: 0 0 auto; }" in _CSS


# ── the silent picture ───────────────────────────────────────────────────────
# Boulder played Austin Powers (1997) — h264 + AC3 in his library — and got a
# picture with no sound and no explanation. The verdict was computed correctly
# and then suppressed: only 'maybe' rendered, so 'no', the case that actually
# matters, said nothing.

def test_a_no_verdict_is_shown_not_swallowed():
    warn = _fn(_RULES, "stageWarning")
    assert "play.verdict === 'no'" in warn, (
        "suppressing 'no' hides the one verdict that means it genuinely will "
        "not work — a verdict nobody sees is not a verdict")


def test_a_hard_verdict_reads_differently_from_a_soft_one():
    assert "chat-watch-stage-warn--hard" in _fn(_UI, "Stage")
    assert ".chat-watch-stage-warn--hard" in _CSS


def test_the_verdict_is_probed_before_joining_not_after():
    """Finding out your copy is AC3 after you have joined is finding out too
    late — the Join button itself carries the answer."""
    chip = _fn(_UI, "JoinChip")
    assert "w.ahead[now.key]" in chip
    assert "Join anyway" in chip and "play here" in chip


def test_the_pre_join_probe_cannot_refire_on_every_render():
    """the card redraws on every room event; an unguarded probe would be a
    request storm"""
    early = _effect("// the verdict before the click")
    assert "nowKey in ahead" in early
    probe = _USE_WATCH[_USE_WATCH.index("const probe = useCallback("):][:300]
    assert "setAhead((m) => (key in m ? m : { ...m, [key]: null }));" in probe


# ── volume ───────────────────────────────────────────────────────────────────

def test_the_stage_has_its_own_volume_like_the_jukebox():
    stage = _fn(_UI, "Stage")
    # the label is a catalog key now; its English default is the old text
    assert "chat.watch.volumeAria" in stage and "'Party volume'" in stage
    assert "v.current.volume =" in stage, "the element must honour the stored level on mount"


def test_volume_is_local_and_persisted_and_never_published():
    handler = _action("setVol")
    assert "store.set('chat_watch_vol'" in handler
    assert "send(" not in handler, "one viewer's volume is not the room's"


def test_the_stored_volume_is_restored_at_startup():
    assert "store.get('chat_watch_vol')" in _USE_WATCH


# ── the layout the screenshots showed ────────────────────────────────────────

def test_the_header_cannot_wrap_or_clip():
    """'Movie night' was breaking across two lines and + Nominate was being cut
    off the panel edge."""
    assert ".chat-watch-headrow > b { white-space: nowrap; flex: 0 0 auto; }" in _CSS
    assert ".chat-watch-nombtn { white-space: nowrap; flex: 0 0 auto;" in _CSS


def test_the_showing_controls_are_compact_enough_to_share_a_row():
    """Pause / End / own-chip / Leave each took a whole line at full button
    size in a rail this narrow."""
    assert ".chat-watch-now-acts .chat-arc-btn" in _CSS
    assert "font-size: 11px" in _CSS.split(".chat-watch-now-acts .chat-arc-btn")[1][:200]
