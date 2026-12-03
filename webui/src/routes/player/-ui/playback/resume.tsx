/**
 * resume or start over, inside the player: the "Resumed at 42:10 · Start
 * over" chip for a few seconds after it picks up where you left off, the
 * sheet a profile that asks every time gets, and the start over button.
 * the rules (15 s, 30 s, the two minute hold) are in -engine/resume.ts.
 */

import { useEffect, useRef } from 'react';

import type { PlayerState } from '../../-engine/engine';

import { CHIP_MS, resumeClock } from '../../-engine/resume';
import { LONG_FORM } from '../../-engine/types';
import { PlayIcon } from '../icons';
import { Sheet } from '../sheet';
import { StartOverIcon } from './icons';
import s from './playback.module.css';
import { getEngine, usePlayer } from './use-player';

/** back to the top, with focus handed to play/pause first so it never drops onto the page */
function startOverFrom(el: HTMLElement | null) {
  const host = el?.closest('[data-resume-host]');
  if (host?.contains(document.activeElement))
    host.querySelector<HTMLElement>(`.${s.playBtn}`)?.focus({ preventScroll: true });
  getEngine().startOver();
}

/**
 * shows when the engine resumed from the saved place (never under 30 s, see
 * showsChip). it never takes focus; a remote reaches it like any button. if
 * it's focused when its time is up, it waits for focus to leave first.
 */
export function ResumeChip({ state, place }: { state: PlayerState; place: 'video' | 'bar' }) {
  const resumed = state.resumed;
  const box = useRef<HTMLDivElement>(null);
  const expired = useRef(false);
  const since = resumed?.since;
  useEffect(() => {
    if (since === undefined) return;
    expired.current = false;
    const t = window.setTimeout(() => {
      if (box.current?.contains(document.activeElement)) expired.current = true;
      else getEngine().dismissResumed();
    }, CHIP_MS);
    return () => window.clearTimeout(t);
  }, [since]);
  const item = state.item;
  if (!resumed || !item || `${item.type}:${item.id}` !== resumed.key || state.live) return null;
  return (
    <div
      ref={box}
      className={s.resumeChip}
      data-place={place}
      role="status"
      onBlur={(e) => {
        if (expired.current && !box.current?.contains(e.relatedTarget as Node | null))
          getEngine().dismissResumed();
      }}
    >
      <span>Resumed at {resumeClock(resumed.at)}</span>
      <button
        type="button"
        className={s.skipUndo}
        onClick={() => startOverFrom(box.current)}
        data-nav
      >
        Start over
      </button>
    </div>
  );
}

/** the player's own start over: long things only (a song has previous for that) */
export function StartOverButton({ state }: { state: PlayerState }) {
  const item = state.item;
  if (!item || !LONG_FORM.has(item.type) || state.live || state.status === 'error') return null;
  return (
    <button
      type="button"
      className={s.ctl}
      aria-label="Start over"
      title="Start over"
      onClick={(e) => startOverFrom(e.currentTarget)}
      data-nav
    >
      <StartOverIcon />
    </button>
  );
}

/**
 * the profile asks every time: Resume (focused, so OK on a remote resumes)
 * or Start over. closing it (escape, back, the X) plays nothing.
 */
export function ResumeAsk() {
  const state = usePlayer();
  const ask = state.resumeAsk;
  const item = state.item;
  if (!ask || !item || `${item.type}:${item.id}` !== ask.key) return null;
  const engine = getEngine();
  return (
    <Sheet
      title={item.title}
      subtitle={
        ask.auto
          ? "You're partway through. It resumes on its own in a moment"
          : "You're partway through"
      }
      onClose={() => engine.stop()}
    >
      <div className={s.askChoices}>
        <button
          type="button"
          className={s.askChoice}
          data-primary="true"
          onClick={() => engine.answerResume('resume')}
          data-nav
        >
          <PlayIcon />
          Resume {resumeClock(ask.at)}
        </button>
        <button
          type="button"
          className={s.askChoice}
          onClick={() => engine.answerResume('start')}
          data-nav
        >
          <StartOverIcon />
          Start over
        </button>
      </div>
    </Sheet>
  );
}
