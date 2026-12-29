/**
 * the manager's mini player (static/media-player.js) and the player app's are
 * on one page: /player lies over the manager. only one of them is heard, and
 * the one that started last has the controls, whichever side you're on.
 *
 * without this a show in /player started over the music from the manager, and
 * nothing in /player could stop it.
 */

import { useSyncExternalStore } from 'react';

import type { PlayerEngine } from '@/routes/player/-engine/engine';

type Side = 'manager' | 'player';
type Engine = Pick<PlayerEngine, 'subscribe' | 'getState' | 'asRoom' | 'pause' | 'claimKeys'>;

/** plays, or is about to */
const STARTED = new Set(['loading', 'playing', 'buffering']);
/** the channel queue-sync.ts has for "one tab plays at a time" */
const CHANNEL = 'soulsync-player';

let last: Side | null = null;
let engine: Engine | null = null;
const listeners = new Set<() => void>();
const tell = () => listeners.forEach((l) => l());

const setLast = (side: Side) => {
  if (last === side) return;
  last = side;
  tell();
};

/** the same outside of react: now, and whenever it changes */
export function onSides(hear: (side: Side | null) => void): () => void {
  const say = () => hear(last);
  listeners.add(say);
  if (last) say();
  return () => void listeners.delete(say);
}

/** who started last: null until something plays */
export const useLastSide = (): Side | null =>
  useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => last,
    () => null,
  );

const engineStarted = () => !!engine && STARTED.has(engine.getState().status);
/** music or a film is on, in the manager or in /player */
export const somethingPlays = (): boolean =>
  engineStarted() ||
  Array.from(document.querySelectorAll<HTMLMediaElement>('audio, video')).some(
    (el) => !el.paused && !el.ended,
  );
const playerOpen = () => document.body.dataset.playerOpen !== undefined;
const libraryOpen = () => document.body.classList.contains('np-modal-open');

/** a song the manager was still fetching when a show began. stopping it before
 *  it's really on makes the mini player try again */
function tooLate(el: HTMLAudioElement) {
  const { muted } = el;
  el.muted = true;
  el.addEventListener(
    'playing',
    () =>
      window.setTimeout(() => {
        window.pauseLibraryPlayback?.();
        el.muted = muted;
      }),
    { once: true },
  );
}

/** the player app's engine, once there is one */
export function joinPage(e: Engine) {
  engine = e;
  // making it took the media keys, and the manager's music may be on
  if (last === 'manager') window.claimLibraryKeys?.();
  let was = false;
  e.subscribe(() => {
    const now = engineStarted();
    if (now && !was) {
      window.pauseLibraryPlayback?.();
      if (last === 'manager') e.claimKeys();
      setLast('player');
    }
    was = now;
  });
}

/** from the page's start. the returned function takes it off again (tests) */
export function installOneAtATime(): () => void {
  const tab = `library-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  const Channel = globalThis.BroadcastChannel;
  const tabs = Channel ? new Channel(CHANNEL) : null;
  const onPlay = (event: Event) => {
    const el = event.target;
    if (!(el instanceof HTMLAudioElement) || el.id !== 'audio-player') return;
    if (engineStarted() && playerOpen() && !libraryOpen()) {
      tooLate(el);
      return;
    }
    if (engineStarted()) engine?.asRoom(() => engine?.pause());
    if (last === 'player') window.claimLibraryKeys?.();
    setLast('manager');
    tabs?.postMessage({ type: 'playing', tab });
  };
  // play doesn't bubble
  document.addEventListener('play', onPlay, true);
  if (tabs)
    tabs.onmessage = (e: MessageEvent) => {
      const msg = e.data as { type?: string; tab?: string } | null;
      if (msg?.type === 'playing' && msg.tab !== tab) window.pauseLibraryPlayback?.();
    };
  return () => {
    document.removeEventListener('play', onPlay, true);
    tabs?.close();
    last = null;
    engine = null;
    tell();
  };
}
