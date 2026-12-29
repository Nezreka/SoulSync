/**
 * the desktop app around this page (desktop/ in the repo): its window runs
 * SoulSync's own pages and lends them ``window.soulsyncDesktop``. in a browser
 * there is none, and in an older app a call it doesn't know answers undefined.
 */

/** ``current`` when it's the one on this computer */
export const HERE = 'here';

export interface DesktopServer {
  id: string;
  name: string;
  home: string;
  away: string;
}

export interface DesktopState {
  version: string;
  platform: string;
  /** the server that's open: an id of ``servers``, or ``HERE`` */
  current: string | null;
  servers: DesktopServer[];
  /** a whole soulsync on this computer */
  here: {
    possible: boolean;
    size: number;
    on: boolean;
    share: boolean;
    address: string | null;
    data: string;
  };
  closeToTray: boolean;
  openAtLogin: boolean;
  discord: { on: boolean; there: boolean };
  update: {
    state: 'none' | 'looking' | 'there' | 'fetching' | 'ready' | 'failed';
    version: string;
    /** how much of it is here: 0 to 1 */
    share: number;
    words: string;
  };
}

/** what's on in the main window */
export interface DesktopSong {
  title: string;
  artist: string;
  album: string;
  art: string;
  playing: boolean;
  /** seconds, as they were at ``at`` (ms) */
  position: number;
  duration: number;
  rate: number;
  at: number;
  /** the media session actions that do something right now */
  can: string[];
}

export interface DesktopNext {
  title: string;
  artist: string;
  art: string;
  /** its place in the queue */
  index: number;
}

export interface DesktopQueue {
  /** whose queue: the player's or the manager's */
  side: 'player' | 'manager';
  next: DesktopNext[];
  theme: string;
  /** the accent colours of the page */
  colours: Record<string, string>;
}

/** something to play, from the mini player to the main window */
export type DesktopAsk =
  | { song: unknown; after?: boolean }
  | { album: number; after?: boolean }
  | { artist: number; after?: boolean }
  | { jump: number; side: DesktopQueue['side'] };

type Off = () => void;

export interface Desktop {
  platform: string;
  call(name: string, value?: unknown): Promise<unknown>;
  onSong(hear: (song: DesktopSong | null) => void): Off;
  onState(hear: (state: DesktopState) => void): Off;
  onAsk?(hear: (ask: DesktopAsk) => void): Off;
  onQueue?(hear: (queue: DesktopQueue | null) => void): Off;
}

export const desktop = (): Desktop | null =>
  (globalThis as { soulsyncDesktop?: Desktop }).soulsyncDesktop ?? null;
