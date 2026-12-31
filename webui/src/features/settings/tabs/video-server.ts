/**
 * The video side's server (SETTINGS_PORT.md, video pass V3b): which server it
 * reads (/api/video/server), its own Plex and Jellyfin credentials
 * (/api/video/server-config, pre-filled from Music but stored apart), the
 * Jellyfin user, and which libraries the scan reads (/api/video/libraries).
 * video-settings.js loaded all of it each time the video settings page was
 * shown; so does this.
 */

import { useSyncExternalStore } from 'react';

import { t as i18nT } from '@/i18n';

import { postSettings, sendSettings, unsavedChanges } from './video-save';
import { onVideoSave, videoShown } from './video-shown';

/** soulsync: Standalone, its own folder scan is the library (no media server) */
export type Server = 'plex' | 'jellyfin' | 'soulsync';
/** the two that have a connection to fill in and test */
export type MediaServer = Exclude<Server, 'soulsync'>;
export const SERVER_URL = '/api/video/server';
export const CONN_URL = '/api/video/server-config';
export const LIBS_URL = '/api/video/libraries';
export const LINKS_URL = '/api/video/server/links';

export interface Conn {
  'plex-url': string;
  'plex-token': string;
  'jellyfin-url': string;
  'jellyfin-key': string;
}
export type ConnField = keyof Conn;

interface Library {
  title: string;
  /** how many titles the server says it holds, when it says cheaply */
  count?: number | null;
}

/** one library being read after it was switched on (core/video/library_scan.py) */
export interface LibScan {
  kind: 'movie' | 'show';
  library: string;
  state: 'queued' | 'running' | 'done' | 'error';
  found?: number;
  error?: string | null;
}
export const SCANS_URL = '/api/video/libraries/scan';
export const scanKey = (kind: 'movie' | 'show', title: string) => `${kind}|${title}`;

/** libWords: a library row's size, or how its read is going, in words */
export function libWords(
  kind: 'movie' | 'show',
  lib: { title: string; count?: number | null },
  scan?: LibScan,
): string {
  const n = (v: number) => v.toLocaleString('en-US');
  const noAnswer = () =>
    i18nT('settings.common.videoServer.noAnswer', { defaultValue: 'no answer' });
  if (scan?.state === 'queued')
    return i18nT('settings.common.videoServer.libWaiting', {
      defaultValue: 'Waiting to read {{title}}…',
      title: lib.title,
    });
  if (scan?.state === 'running') {
    const reading = i18nT('settings.common.videoServer.libReading', {
      defaultValue: 'Reading {{title}}…',
      title: lib.title,
    });
    if (!scan.found) return reading;
    return (
      reading +
      ' ' +
      i18nT('settings.common.videoServer.libFound', {
        count: scan.found,
        formatted: n(scan.found),
        defaultValue: '{{formatted}} found',
      })
    );
  }
  if (scan?.state === 'done') {
    const found = scan.found ?? 0;
    return kind === 'movie'
      ? i18nT('settings.common.videoServer.libAddedMovies', {
          count: found,
          formatted: n(found),
          defaultValue_one: 'Added · {{formatted}} movie',
          defaultValue_other: 'Added · {{formatted}} movies',
        })
      : i18nT('settings.common.videoServer.libAddedShows', {
          count: found,
          formatted: n(found),
          defaultValue_one: 'Added · {{formatted}} show',
          defaultValue_other: 'Added · {{formatted}} shows',
        });
  }
  if (scan?.state === 'error') {
    const error = scan.error || noAnswer();
    return i18nT('settings.common.videoServer.libReadError', {
      defaultValue: "Couldn't read it: {{error}}",
      error,
    });
  }
  if (lib.count != null)
    return kind === 'movie'
      ? i18nT('settings.common.videoServer.libMovies', {
          count: lib.count,
          formatted: n(lib.count),
          defaultValue_one: '{{formatted}} movie',
          defaultValue_other: '{{formatted}} movies',
        })
      : i18nT('settings.common.videoServer.libShows', {
          count: lib.count,
          formatted: n(lib.count),
          defaultValue_one: '{{formatted}} show',
          defaultValue_other: '{{formatted}} shows',
        });
  return '';
}
export interface Libraries {
  movies: Library[];
  tv: Library[];
  /** the picks */
  movie: string;
  show: string;
  /** the other movie libraries ticked Scan */
  moviesMore: string[];
  /** the other TV libraries ticked Scan, and those ticked Anime */
  tvMore: string[];
  anime: string[];
  /** home video libraries (plex "other videos", jellyfin "home videos") and those ticked Scan */
  home: (Library & { count?: number | null })[];
  homeMore: string[];
}

/** plex and jellyfin as one library (core/video/server_links.py) */
export interface Links {
  enabled: boolean;
  /** the connected server that isn't the video server; null with only one */
  other: MediaServer | null;
  movies: number;
  movies_total: number;
  shows: number;
  shows_total: number;
  last?: { state?: string; error?: string; unmatched_count?: number };
}

/** linksWords: how much of the library the other server has too, in words */
export function linksWords(l: Links): string {
  const other = l.other === 'plex' ? 'Plex' : 'Jellyfin';
  if (l.last?.state === 'running')
    return i18nT('settings.common.videoServer.linksReading', {
      defaultValue: 'Reading {{server}}…',
      server: other,
    });
  if (l.last?.state === 'error') {
    const error =
      l.last.error || i18nT('settings.common.videoServer.noAnswer', { defaultValue: 'no answer' });
    return i18nT('settings.common.videoServer.linksReadError', {
      defaultValue: "Couldn't read {{server}}: {{error}}",
      server: other,
      error,
    });
  }
  if (!l.enabled)
    return i18nT('settings.common.videoServer.linksOff', {
      defaultValue: 'Off. {{server}} is connected too.',
      server: other,
    });
  if (!l.movies && !l.shows)
    return i18nT('settings.common.videoServer.linksNothing', {
      defaultValue: 'Nothing linked yet. Link now reads {{server}}.',
      server: other,
    });
  const n = (v: number) => v.toLocaleString('en-US');
  return i18nT('settings.common.videoServer.linksCount', {
    defaultValue:
      '{{movies}} of {{moviesTotal}} movies and {{shows}} of {{showsTotal}} shows are on {{server}} too.',
    movies: n(l.movies),
    moviesTotal: n(l.movies_total),
    shows: n(l.shows),
    showsTotal: n(l.shows_total),
    server: other,
  });
}

/** titles that stayed filed under the server that was the video server before:
 *  they don't show now. `linked`: the switch took along what is on both */
export interface Left {
  server: Server;
  now: Server;
  movies: number;
  shows: number;
  linked: boolean;
}

/** what a switch left behind, and how to take it along */
export function leftWords(l: Left) {
  const n = (v: number) => v.toLocaleString('en-US');
  const words = {
    movies: n(l.movies),
    shows: n(l.shows),
    server: NAME[l.server],
    now: NAME[l.now],
  };
  if (l.linked)
    return i18nT('settings.common.videoServer.leftNotThere', {
      defaultValue:
        "{{movies}} movies and {{shows}} shows of {{server}} aren't on {{now}}, so they don't show now. They are kept: pick {{server}} again to see them.",
      ...words,
    });
  if (l.server === 'soulsync' || l.now === 'soulsync')
    return i18nT('settings.common.videoServer.leftKept', {
      defaultValue:
        "{{movies}} movies and {{shows}} shows are filed under {{server}} and don't show now. They are kept: pick {{server}} again to see them.",
      ...words,
    });
  return i18nT('settings.common.videoServer.leftBehind', {
    defaultValue:
      "{{movies}} movies and {{shows}} shows are filed under {{server}} and don't show now. To take them along with everything set on them, pick {{server}} again, switch on Keep {{now}} in step, and pick {{now}} once it has been read.",
    ...words,
  });
}

export interface User {
  id: string;
  name: string;
  admin?: boolean;
}

interface State {
  /** null until the server is known: no panel shows */
  active: Server | null;
  conn: Conn;
  notes: Record<MediaServer, string>;
  /** null: the picker is hidden */
  users: { list: User[]; selected: string } | null;
  /** null until the libraries load: the pickers say Loading... */
  libs: Libraries | null;
  status: string;
  /** null: one server (or none) connected, so there is nothing to link */
  links: Links | null;
  /** what the last Test of each server said, in words */
  said: Partial<Record<Server, { tone: 'ok' | 'bad'; text: string }>>;
  /** libraries being read after they were switched on, by scanKey */
  scans: Record<string, LibScan>;
  /** what the last switch of the video server left behind */
  left: Left | null;
  /** the stored connection couldn't be read: the fields are empty for that
   *  reason, not because nothing is stored */
  unread: boolean;
}

const NAME: Record<Server, string> = {
  plex: 'Plex',
  jellyfin: 'Jellyfin',
  get soulsync() {
    return i18nT('settings.common.videoServer.serverStandalone', { defaultValue: 'Standalone' });
  },
};

/** the server says the connection in use is whole and it is music's */
const usingMusic = (c: Record<string, unknown>) => {
  const use = c.in_use as { ready?: boolean; source?: string } | undefined;
  return Boolean(use?.ready && use.source === 'music');
};

/** connNote: what is still missing, or where the connection came from */
export function connNote(
  server: MediaServer,
  hasUrl: boolean,
  hasSecret: boolean,
  inherited: boolean,
  /** the connection video really uses is whole (its own, or music's) */
  usingMusic = false,
) {
  const secret =
    server === 'plex'
      ? i18nT('settings.common.videoServer.secretToken', { defaultValue: 'token' })
      : i18nT('settings.common.videoServer.secretApiKey', { defaultValue: 'API key' });
  // a half-filled video connection is ignored: video keeps using music's
  if ((!hasUrl || !hasSecret) && (hasUrl || hasSecret) && usingMusic)
    return i18nT('settings.common.videoServer.connNoteUsingMusic', {
      defaultValue:
        'Using your music {{server}} connection until this one has both a server URL and a {{secret}}.',
      server: NAME[server],
      secret,
    });
  if (!hasUrl && !hasSecret)
    return i18nT('settings.common.videoServer.connNoteNotConnected', {
      defaultValue: 'Not connected: add a server URL and {{secret}}.',
      secret,
    });
  if (!hasSecret)
    return i18nT('settings.common.videoServer.connNoteAddSecret', {
      defaultValue: 'Add the {{secret}} to finish this connection.',
      secret,
    });
  if (!hasUrl)
    return i18nT('settings.common.videoServer.connNoteAddUrl', {
      defaultValue: 'Add the server URL to finish this connection.',
    });
  if (inherited)
    return i18nT('settings.common.videoServer.connNoteInherited', {
      defaultValue:
        'Inherited from your music {{server}} connection. Change it to use a different server for video.',
      server: NAME[server],
    });
  return i18nT('settings.common.videoServer.connNoteCustom', {
    defaultValue: 'Custom video connection.',
  });
}

/** the other TV libraries (the main pick is always scanned) */
export const otherTv = (libs: Libraries) => libs.tv.filter((l) => l.title && l.title !== libs.show);
/** a home video library isn't offered as a movie one, unless it already is one */
export const otherMovies = (libs: Libraries) =>
  libs.movies.filter(
    (l) =>
      l.title &&
      l.title !== libs.movie &&
      (!(libs.home ?? []).some((h) => h.title === l.title) || libs.moviesMore.includes(l.title)),
  );

const toast = (message: string, type: string) =>
  (window as Window & { showToast?: (m: string, t: string) => void }).showToast?.(message, type);
const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
  body: JSON.stringify(body),
});
const asText = (v: unknown) => (typeof v === 'string' ? v : '');

/** the changed fields as the server takes them, null for none. a field left
 *  out keeps what is stored, a blank one clears it */
function connBody(c: Partial<Conn>) {
  const plex = {
    ...('plex-url' in c ? { base_url: c['plex-url'] } : {}),
    ...('plex-token' in c ? { token: c['plex-token'] } : {}),
  };
  const jellyfin = {
    ...('jellyfin-url' in c ? { base_url: c['jellyfin-url'] } : {}),
    ...('jellyfin-key' in c ? { api_key: c['jellyfin-key'] } : {}),
  };
  const body = {
    ...(Object.keys(plex).length ? { plex } : {}),
    ...(Object.keys(jellyfin).length ? { jellyfin } : {}),
  };
  return Object.keys(body).length ? body : null;
}

function createVideoServer() {
  let state: State = {
    active: null,
    conn: { 'plex-url': '', 'plex-token': '', 'jellyfin-url': '', 'jellyfin-key': '' },
    notes: { plex: '', jellyfin: '' },
    users: null,
    libs: null,
    status: '',
    links: null,
    said: {},
    scans: {},
    left: null,
    unread: false,
  };
  const listeners = new Set<() => void>();
  const set = (next: Partial<State>) => {
    state = { ...state, ...next };
    for (const listener of listeners) listener();
  };
  /** connection fields typed in and not saved yet: all a save sends, and what
   *  a load leaves alone (#3173) */
  const unsaved = unsavedChanges<Conn>();
  /** the stored connection has been read */
  let connRead = false;
  /** a library pick the server hasn't taken yet */
  let libsUnsaved = false;

  /** loadServer: the pick, else the configured one, else Plex */
  async function loadServer() {
    try {
      const r = await fetch(SERVER_URL, { headers: { Accept: 'application/json' } });
      const d = ((r.ok ? await r.json() : null) || {}) as {
        server?: Server;
        plex?: unknown;
        jellyfin?: unknown;
      };
      const active: Server = d.server || (d.jellyfin && !d.plex ? 'jellyfin' : 'plex');
      set({ active });
      if (active === 'jellyfin') void loadUsers();
    } catch {
      set({ active: 'plex' });
    }
  }

  async function loadConn() {
    try {
      const r = await fetch(CONN_URL, { headers: { Accept: 'application/json' } });
      const d = r.ok
        ? ((await r.json()) as {
            plex?: Record<string, unknown>;
            jellyfin?: Record<string, unknown>;
          } | null)
        : null;
      if (!d) return connNotRead();
      const p = d.plex || {};
      const j = d.jellyfin || {};
      const fresh: Conn = {
        'plex-url': asText(p.base_url),
        'plex-token': p.has_token ? asText(p.token) : '',
        'jellyfin-url': asText(j.base_url),
        'jellyfin-key': j.has_key ? asText(j.api_key) : '',
      };
      connRead = true;
      // never a field typed in and not saved yet: a save fires on change, so
      // this can land while the next field is being filled in
      set({
        conn: { ...fresh, ...unsaved.of(state.conn) },
        unread: false,
        notes: {
          plex: connNote('plex', !!p.base_url, !!p.has_token, !!p.inherited, usingMusic(p)),
          jellyfin: connNote('jellyfin', !!j.base_url, !!j.has_key, !!j.inherited, usingMusic(j)),
        },
      });
      // as the second server its user is picked here too (as the video server
      // it was asked for with the pick)
      if (state.active === 'plex' && ((j.base_url && j.has_key) || usingMusic(j))) void loadUsers();
    } catch {
      connNotRead();
    }
  }

  /** the fields are empty because they couldn't be read, not because nothing
   *  is stored: say so, until they have been read once */
  function connNotRead() {
    if (connRead) return;
    const note = i18nT('settings.common.videoServer.connNotRead', {
      defaultValue:
        "Couldn't read the saved connection. What is saved stays as it is, only a field you change is saved.",
    });
    set({ unread: true, notes: { plex: note, jellyfin: note } });
  }

  async function saveConn(silent = false) {
    const sent = unsaved.of(state.conn);
    const body = connBody(sent);
    const error = body ? await postSettings(CONN_URL, body) : null;
    // a refused save says why, even a quiet one (#2847)
    if (error !== null) {
      toast(
        i18nT('settings.common.videoServer.toastSaveConnFailed', {
          defaultValue: "Couldn't save the connection: {{error}}",
          error,
        }),
        'error',
      );
      return false;
    }
    unsaved.landed(sent, state.conn);
    if (body && !silent)
      toast(
        i18nT('settings.common.videoServer.toastConnSaved', { defaultValue: 'Connection saved' }),
        'success',
      );
    // the notes once the save has landed, and whether there are two to link now
    await loadConn();
    if (body) void loadLinks();
    return true;
  }

  async function loadUsers() {
    try {
      const r = await fetch('/api/video/jellyfin/users', {
        headers: { Accept: 'application/json' },
      });
      const d = r.ok
        ? ((await r.json()) as { success?: boolean; users?: User[]; selected?: string } | null)
        : null;
      if (!d || !d.success || !d.users || !d.users.length) {
        set({ users: null });
        return;
      }
      set({ users: { list: d.users, selected: d.selected || '' } });
    } catch {
      set({ users: null });
    }
  }

  async function loadLibs() {
    set({
      status: i18nT('settings.common.videoServer.statusLoading', { defaultValue: 'Loading…' }),
    });
    try {
      const r = await fetch(LIBS_URL, { headers: { Accept: 'application/json' } });
      const d = r.ok
        ? ((await r.json()) as {
            error?: string;
            movies?: Library[];
            tv?: Library[];
            home?: (Library & { count?: number | null })[];
            scans?: Record<string, LibScan>;
            selected?: {
              home_more?: string[];
              movies?: string;
              movies_more?: string[];
              tv?: string;
              tv_more?: string[];
              anime?: string[];
            };
          } | null)
        : null;
      if (!d || d.error) {
        set({
          status: i18nT('settings.common.videoServer.statusLoadLibsFailed', {
            defaultValue: 'Could not load libraries',
          }),
        });
        return;
      }
      const sel = d.selected || {};
      const libs: Libraries = {
        movies: d.movies || [],
        tv: d.tv || [],
        movie: sel.movies || '',
        show: sel.tv || '',
        moviesMore: sel.movies_more || [],
        tvMore: sel.tv_more || [],
        anime: sel.anime || [],
        home: d.home || [],
        homeMore: sel.home_more || [],
      };
      // a pick the server no longer lists shows None, as the page's select did
      if (!libs.movies.some((l) => l.title === libs.movie)) libs.movie = '';
      if (!libs.tv.some((l) => l.title === libs.show)) libs.show = '';
      let status = '';
      if (!libs.movies.length && !libs.tv.length)
        status = i18nT('settings.common.videoServer.statusNoLibs', {
          defaultValue:
            'No movie or TV libraries found. Check the server connection and that the user above can see them.',
        });
      else if (!sel.movies && !sel.tv)
        status = i18nT('settings.common.videoServer.statusPick', {
          defaultValue: 'Pick a library or the scan has nothing to read.',
        });
      libsUnsaved = false;
      set({ libs, status });
      takeScans(d.scans);
    } catch {
      set({
        status: i18nT('settings.common.videoServer.statusLoadLibsFailed', {
          defaultValue: 'Could not load libraries',
        }),
      });
    }
  }

  let scansTimer: ReturnType<typeof setTimeout> | undefined;
  /** the reads of newly switched on libraries; asked again while one runs */
  function takeScans(scans: Record<string, LibScan> | undefined) {
    if (!scans) return;
    set({ scans });
    clearTimeout(scansTimer);
    if (Object.values(scans).some((x) => x.state === 'queued' || x.state === 'running'))
      scansTimer = setTimeout(() => void loadScans(), 1500);
  }
  async function loadScans() {
    try {
      const r = await fetch(SCANS_URL, { headers: { Accept: 'application/json' } });
      const d = r.ok ? ((await r.json()) as { scans?: Record<string, LibScan> } | null) : null;
      takeScans(d?.scans);
    } catch {
      // the next save or open asks again
    }
  }

  let linksTimer: ReturnType<typeof setTimeout> | undefined;
  /** the link state; while a pass runs, asked again until it is done */
  async function loadLinks() {
    try {
      const r = await fetch(LINKS_URL, { headers: { Accept: 'application/json' } });
      const d = r.ok ? ((await r.json()) as (Links & { success?: boolean }) | null) : null;
      set({ links: d && d.success && d.other ? d : null });
      clearTimeout(linksTimer);
      if (d?.last?.state === 'running') linksTimer = setTimeout(() => void loadLinks(), 3000);
    } catch {
      set({ links: null });
    }
  }

  async function postLinks(body: { enabled?: boolean; run?: boolean }) {
    try {
      const r = await fetch(LINKS_URL, json(body));
      const d = (await r.json()) as Links & {
        success?: boolean;
        error?: string;
        started?: boolean;
      };
      if (!d.success) {
        toast(
          d.error ||
            i18nT('settings.common.videoServer.statusChangeLinkingFailed', {
              defaultValue: 'Could not change linking',
            }),
          'error',
        );
        return;
      }
      set({ links: d.other ? d : null });
      if (d.started) {
        toast(
          i18nT('settings.common.videoServer.toastLinkReading', {
            defaultValue: 'Reading {{server}} to link it',
            server: d.other === 'plex' ? 'Plex' : 'Jellyfin',
          }),
          'info',
        );
        clearTimeout(linksTimer);
        linksTimer = setTimeout(() => void loadLinks(), 2000);
      }
    } catch {
      toast(
        i18nT('settings.common.videoServer.statusChangeLinkingFailed', {
          defaultValue: 'Could not change linking',
        }),
        'error',
      );
    }
  }

  async function saveLibs(silent = false) {
    const l = state.libs;
    if (!l) return;
    const shown = otherTv(l).map((x) => x.title);
    // the ticks in the order the list shows them, as the page read them
    const tvMore = shown.filter((t) => l.tvMore.includes(t));
    const moviesMore = otherMovies(l)
      .map((x) => x.title)
      .filter((t) => l.moviesMore.includes(t));
    // the main TV pick is always scanned; its Anime switch is on its own row
    const anime = [
      ...shown.filter((t) => l.anime.includes(t)),
      ...(l.show && l.anime.includes(l.show) ? [l.show] : []),
    ];
    set({
      libs: { ...l, moviesMore, tvMore, anime },
      status: i18nT('settings.common.videoServer.statusSaving', { defaultValue: 'Saving…' }),
    });
    {
      const { error, data: d } = await sendSettings<{ scans?: Record<string, LibScan> }>(LIBS_URL, {
        movies: l.movie,
        movies_more: moviesMore,
        tv: l.show,
        tv_more: tvMore,
        anime,
        // only a server that has home video libraries sends the list
        ...((l.home ?? []).length
          ? { home_more: (l.homeMore ?? []).filter((t) => l.home.some((h) => h.title === t)) }
          : {}),
      });
      if (error !== null) {
        // a refused save says why, even a quiet one (#2847)
        set({
          status: i18nT('settings.common.videoServer.statusSaveFailed', {
            defaultValue: 'Save failed',
          }),
        });
        toast(
          i18nT('settings.common.videoServer.toastSaveLibsFailed', {
            defaultValue: "Couldn't save the libraries: {{error}}",
            error,
          }),
          'error',
        );
        return false;
      }
      libsUnsaved = false;
      set({ status: i18nT('settings.common.videoServer.statusSaved', { defaultValue: 'Saved' }) });
      takeScans(d?.scans);
      if (!silent)
        toast(
          i18nT('settings.common.videoServer.toastLibsSaved', {
            defaultValue: 'Library selection saved',
          }),
          'success',
        );
      return true;
    }
  }

  return {
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    get: () => state,
    /** just the server pick, when nothing has read it yet (the folders tab) */
    ensureServer: () => {
      if (!state.active) void loadServer();
    },
    /** everything, as each showing of the video settings page did */
    load: () => {
      void loadServer();
      void loadConn();
      void loadLibs();
      void loadLinks();
    },
    /** linking the two servers: on or off, and Link now */
    setLinks: (enabled: boolean) => postLinks({ enabled }),
    linkNow: () => postLinks({ run: true }),
    saveConn,
    /** the Save button's: a pick is saved when it is made, so this sends the
     *  libraries only when that failed */
    saveLibs: (silent = false) => (libsUnsaved ? saveLibs(silent) : Promise.resolve(true)),
    type: (field: ConnField, value: string) => {
      // emptied before the stored value was ever shown: nothing was cleared
      if (!connRead && !value) unsaved.drop(field);
      else unsaved.add(field);
      set({ conn: { ...state.conn, [field]: value } });
    },
    /** pickServer: show its fields now, and make it the video server */
    pick: async (server: Server) => {
      const was = state.active;
      set({ active: server, left: null });
      if (server === 'jellyfin') void loadUsers();
      const { error, data } = await sendSettings<{
        moved?: unknown;
        left?: { server: Server; movies: number; shows: number };
      }>(SERVER_URL, { server });
      if (error !== null) {
        // the pick goes back: the server still uses the one it had (#2847)
        set({ active: was });
        toast(
          i18nT('settings.common.videoServer.toastChangeServerFailed', {
            defaultValue: "Couldn't change the video server: {{error}}",
            error,
          }),
          'error',
        );
        return;
      }
      if (data?.left) set({ left: { ...data.left, now: server, linked: Boolean(data.moved) } });
      void loadLibs();
      void loadLinks();
      toast(
        server === 'soulsync'
          ? i18nT('settings.common.videoServer.toastStandalone', {
              defaultValue: 'Video library set to Standalone: SoulSync scans your folders',
            })
          : i18nT('settings.common.videoServer.toastServerSet', {
              defaultValue: 'Video server set to {{server}}',
              server: NAME[server],
            }),
        'success',
      );
    },
    /** testConn: save quietly, then ask the server */
    test: async (server: MediaServer) => {
      const name = NAME[server];
      toast(
        i18nT('settings.common.videoServer.toastTesting', {
          defaultValue: 'Testing {{name}} connection…',
          name,
        }),
        'info',
      );
      try {
        await saveConn(true);
        const r = await fetch(`${CONN_URL}/test`, json({ server }));
        const res = (await r.json()) as { success?: boolean; message?: string; error?: string };
        const said = (tone: 'ok' | 'bad', text: string) =>
          set({ said: { ...state.said, [server]: { tone, text } } });
        if (res && res.success) {
          said(
            'ok',
            res.message ||
              i18nT('settings.common.videoServer.saidConnected', { defaultValue: 'Connected' }),
          );
          toast(
            res.message ||
              i18nT('settings.common.videoServer.toastConnOk', {
                defaultValue: '{{name}} connection successful',
                name,
              }),
            'success',
          );
          // its user and libraries, and whether there are two to link now
          if (server === 'jellyfin') void loadUsers();
          if (server === state.active) void loadLibs();
          void loadLinks();
        } else {
          said(
            'bad',
            (res && res.error) ||
              i18nT('settings.common.videoServer.saidFailed', {
                defaultValue: 'Connection failed',
              }),
          );
          const why =
            (res && res.error) ||
            i18nT('settings.common.videoServer.unknown', { defaultValue: 'unknown' });
          toast(
            i18nT('settings.common.videoServer.toastConnFailed', {
              defaultValue: '{{name}} connection failed: {{error}}',
              name,
              error: why,
            }),
            'error',
          );
        }
      } catch {
        set({
          said: {
            ...state.said,
            [server]: {
              tone: 'bad',
              text: i18nT('settings.common.videoServer.saidUnreachable', {
                defaultValue: 'Could not reach SoulSync',
              }),
            },
          },
        });
        toast(
          i18nT('settings.common.videoServer.toastTestFailed', {
            defaultValue: 'Failed to test {{name}} connection',
            name,
          }),
          'error',
        );
      }
    },
    /** selectJellyfinUser: its libraries next */
    pickUser: async (id: string) => {
      const was = state.users?.selected;
      if (state.users) set({ users: { ...state.users, selected: id } });
      const error = await postSettings('/api/video/jellyfin/user', { user: id });
      if (error !== null) {
        if (state.users && was != null) set({ users: { ...state.users, selected: was } });
        toast(
          i18nT('settings.common.videoServer.toastChangeUserFailed', {
            defaultValue: "Couldn't change the Jellyfin user: {{error}}",
            error,
          }),
          'error',
        );
        return;
      }
      void loadLibs();
      if (id)
        toast(
          i18nT('settings.common.videoServer.toastUserUpdated', {
            defaultValue: 'Jellyfin user updated',
          }),
          'success',
        );
    },
    /** a library picked or ticked: saved at once */
    setLibs: (next: Partial<Libraries>) => {
      if (!state.libs) return Promise.resolve();
      libsUnsaved = true;
      set({ libs: { ...state.libs, ...next } });
      return saveLibs();
    },
    /** for tests */
    reset: () => {
      unsaved.clear();
      connRead = false;
      libsUnsaved = false;
      state = {
        active: null,
        conn: { 'plex-url': '', 'plex-token': '', 'jellyfin-url': '', 'jellyfin-key': '' },
        notes: { plex: '', jellyfin: '' },
        users: null,
        libs: null,
        status: '',
        links: null,
        said: {},
        scans: {},
        left: null,
        unread: false,
      };
    },
  };
}

export const videoServer = createVideoServer();
export type VideoServer = typeof videoServer;

export function useVideoServer() {
  return useSyncExternalStore(videoServer.subscribe, videoServer.get);
}

if (typeof document !== 'undefined') {
  let seen = videoShown.get();
  videoShown.subscribe(() => {
    if (videoShown.get() === seen) return;
    seen = videoShown.get();
    videoServer.load();
  });
  // the video side's save button saves both, quietly
  onVideoSave(() => Promise.all([videoServer.saveConn(true), videoServer.saveLibs(true)]));
}
