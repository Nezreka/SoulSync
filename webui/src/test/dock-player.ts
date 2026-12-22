import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { vi } from 'vitest';

/**
 * The dock player as it runs: media-player.js and media-player-v2.js, whole,
 * on index.html's own markup, with only the browser's sound and the server
 * replaced. `run` evaluates in the scripts' own scope, so a test reads
 * `npQueue` or calls `playNextInQueue()` the way the page does.
 */
const read = (path: string) => readFileSync(resolve(process.cwd(), path), 'utf8');
const SCRIPTS = `${read('static/media-player.js')}\n${read('static/media-player-v2.js')}`;
const MARKUP = /<body[^>]*>([\s\S]*)<\/body>/
  .exec(read('index.html'))![1]
  .replace(/<script[\s\S]*?<\/script>/g, '');

export interface DockRow {
  title: string;
  id: number;
  path?: string;
}

/** a queue row the way the library hands them over */
export const row = ({ title, id, path }: DockRow) => ({
  title,
  artist: `${title} artist`,
  lib2_track_id: id,
  file_path: path ?? `/music/${title}.flac`,
  is_library: true,
});

export interface Dock {
  // oxlint-disable-next-line typescript/no-explicit-any -- whatever the script's expression is
  run: (code: string) => any;
  fetch: ReturnType<typeof vi.fn>;
  toasts: string[];
  /** the title playing now */
  now: () => string | undefined;
  /** the song playing comes to its end */
  end: () => Promise<void>;
}

export const settle = async (turns = 4) => {
  for (let i = 0; i < turns; i++) await new Promise((r) => setTimeout(r, 0));
};

/**
 * `answer` gives the json for a url, or undefined for the server's plain
 * `{ success: true }`.
 */
export function loadDock(
  answer: (url: string, init?: RequestInit) => unknown = () => undefined,
): Dock {
  document.body.innerHTML = MARKUP;
  const toasts: string[] = [];
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const json = (await answer(String(url), init)) ?? { success: true };
    return { ok: true, status: 200, json: async () => json };
  });
  for (const id of ['audio-player', 'audio-player-xfade']) fakeSound(document.getElementById(id)!);
  // oxlint-disable-next-line typescript/no-implied-eval -- runs the page's own scripts
  const run = new Function(
    'fetch',
    'showToast',
    `
    const console = { log() {}, warn() {}, error() {}, debug() {}, info() {} };
    const escapeHtml = (text) => String(text);
    let currentTrack = null, audioPlayer = null, isPlaying = false;
    const API = { stream: { start: '/api/stream/start', stop: '/api/stream/stop', status: '/api/stream/status' } };
    ${SCRIPTS}
    const initVisualizerForReal = npInitVisualizer;
    npInitVisualizer = () => {}; startSidebarVisualizer = () => {}; stopSidebarVisualizer = () => {};
    initializeMediaPlayer(); initExpandedPlayer();
    return (code) => eval(code);
  `,
  )(fetch, (text: string) => toasts.push(text)) as Dock['run'];
  const audio = document.getElementById('audio-player') as HTMLAudioElement;
  return {
    run,
    fetch,
    toasts,
    now: () => run('currentTrack?.title') as string | undefined,
    end: async () => {
      Object.assign(audio, { paused: true, ended: true });
      audio.dispatchEvent(new Event('ended'));
      await settle();
    },
  };
}

/** a media element that starts at once: jsdom has none */
function fakeSound(el: HTMLElement) {
  const state = {
    paused: true,
    ended: false,
    currentTime: 0,
    duration: 200,
    readyState: 4,
    src: '',
  };
  for (const key of Object.keys(state) as (keyof typeof state)[]) {
    Object.defineProperty(el, key, {
      configurable: true,
      get: () => state[key],
      set: (v) => Object.assign(state, { [key]: v }),
    });
  }
  Object.assign(el, {
    load: () => Object.assign(state, { currentTime: 0, ended: false }),
    pause: () => (state.paused = true),
    play: async () => {
      Object.assign(state, { paused: false, ended: false });
      el.dispatchEvent(new Event('play'));
    },
  });
}
