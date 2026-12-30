/**
 * The video side's enrichment keys and switches (/api/video/enrichment/config),
 * the API Configuration cards on the Connections tab (SETTINGS_PORT.md, video
 * pass V3a). Read each time the video settings page is shown; a key saves when
 * its field is left, a switch at once, and only what changed is posted: all of
 * them, posted before they were read, cleared every stored key (#3173).
 * Autoplay and the region share the endpoint and are video-prefs.ts.
 */

import { useSyncExternalStore } from 'react';

import { t as i18nT } from '@/i18n';

import { testResults } from './connections-servers';
import { postSettings, unsavedChanges } from './video-save';
import { onVideoSave, videoShown } from './video-shown';

export const CONFIG_URL = '/api/video/enrichment/config';

/** the key fields: the card, the config key */
export const KEY_FIELDS = [
  'tmdb',
  'tvdb',
  'omdb',
  'fanart',
  'opensubtitles',
  'subdl',
  'subsource',
  'trakt',
  'mdblist',
] as const;
/** the keyless switches, ticked in the markup until the config says */
export const SWITCHES = [
  'tvmaze',
  'anilist',
  'wikidata',
  'ryd',
  'sponsorblock',
  'dearrow',
] as const;

export type KeyField = (typeof KEY_FIELDS)[number];
export type Switch = (typeof SWITCHES)[number];

export interface Keys {
  keys: Record<KeyField, string>;
  on: Record<Switch, boolean>;
}

const blank = (): Keys => ({
  keys: Object.fromEntries(KEY_FIELDS.map((k) => [k, ''])) as Record<KeyField, string>,
  on: Object.fromEntries(SWITCHES.map((k) => [k, true])) as Record<Switch, boolean>,
});

/** what a save posts: the changed keys and switches, null for none */
export function keysBody(s: { keys: Partial<Keys['keys']>; on: Partial<Keys['on']> }) {
  const body = {
    ...Object.fromEntries(
      KEY_FIELDS.filter((k) => k in s.keys).map((k) => [`${k}_api_key`, s.keys[k]]),
    ),
    ...Object.fromEntries(SWITCHES.filter((k) => k in s.on).map((k) => [`${k}_enabled`, s.on[k]])),
  };
  return Object.keys(body).length ? body : null;
}

const toast = (message: string, type: string) =>
  (window as Window & { showToast?: (m: string, t: string) => void }).showToast?.(message, type);

function createVideoKeys() {
  let state = blank();
  const listeners = new Set<() => void>();
  const set = (next: Keys) => {
    state = next;
    for (const listener of listeners) listener();
  };

  /** typed or flipped and not saved yet: all a save sends, and what a load
   *  leaves alone. the rest would be nine blank keys until the load has
   *  answered (#3173) */
  const newKeys = unsavedChanges<Keys['keys']>();
  const newOn = unsavedChanges<Keys['on']>();
  let read = false;

  async function load() {
    try {
      const r = await fetch(CONFIG_URL, { headers: { Accept: 'application/json' } });
      const d = r.ok ? ((await r.json()) as Record<string, unknown> | null) : null;
      if (!d) return;
      // a key the config does not name keeps what the field held
      const keys = { ...state.keys };
      for (const k of KEY_FIELDS) {
        const v = d[`${k}_api_key`];
        if (v != null) keys[k] = typeof v === 'string' ? v : typeof v === 'number' ? String(v) : '';
      }
      const on = { ...state.on };
      for (const k of SWITCHES) {
        const v = d[`${k}_enabled`];
        if (v != null) on[k] = !!v;
      }
      read = true;
      set({
        keys: { ...keys, ...newKeys.of(state.keys) },
        on: { ...on, ...newOn.of(state.on) },
      });
    } catch {
      // ignore
    }
  }

  /** a refused save says why, even from the Save button (#2847) */
  async function save(silent = false): Promise<boolean> {
    const sent = { keys: newKeys.of(state.keys), on: newOn.of(state.on) };
    const body = keysBody(sent);
    if (!body) return true;
    const error = await postSettings(CONFIG_URL, body);
    if (error !== null) {
      toast(
        i18nT('settings.common.videoKeys.apiKeysSaveFailed', {
          defaultValue: "Couldn't save the API keys: {{error}}",
          error,
        }),
        'error',
      );
      return false;
    }
    newKeys.landed(sent.keys, state.keys);
    newOn.landed(sent.on, state.on);
    if (!silent)
      toast(
        i18nT('settings.common.videoKeys.apiKeysSaved', { defaultValue: 'API keys saved' }),
        'success',
      );
    return true;
  }

  return {
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    get: () => state,
    load,
    save,
    /** a key typed, not saved until the field is left */
    type: (k: KeyField, value: string) => {
      // emptied before the stored key was ever shown: nothing was cleared
      if (!read && !value) newKeys.drop(k);
      else newKeys.add(k);
      set({ ...state, keys: { ...state.keys, [k]: value } });
    },
    /** a switch flipped: saved at once */
    flip: (k: Switch, value: boolean) => {
      newOn.add(k);
      set({ ...state, on: { ...state.on, [k]: value } });
      return save();
    },
    /** for tests */
    reset: () => {
      newKeys.clear();
      newOn.clear();
      read = false;
      state = blank();
    },
  };
}

export const videoKeys = createVideoKeys();
export type VideoKeys = typeof videoKeys;

export function useVideoKeys() {
  return useSyncExternalStore(videoKeys.subscribe, videoKeys.get);
}

// ── Test: save the keys, then each service's test endpoint ──

export const TEST_NAMES: Record<string, string> = {
  tmdb: 'TMDB',
  tvdb: 'TVDB',
  omdb: 'OMDb',
  fanart: 'fanart.tv',
  opensubtitles: 'OpenSubtitles',
  subdl: 'SubDL',
  subsource: 'SubSource',
  trakt: 'Trakt',
  mdblist: 'MDBList',
  tvmaze: 'TVmaze',
  anilist: 'AniList',
  wikidata: 'Wikidata',
  ryd: 'Return YouTube Dislike',
  sponsorblock: 'SponsorBlock',
  dearrow: 'DeArrow',
};

interface Result {
  success?: boolean;
  message?: string;
  error?: string;
}

async function testOne(svc: string): Promise<Result> {
  try {
    const r = await fetch(`/api/video/enrichment/${svc}/test`, {
      method: 'POST',
      headers: { Accept: 'application/json' },
    });
    return (await r.json()) as Result;
  } catch {
    return {
      success: false,
      error: i18nT('settings.common.videoKeys.requestFailed', { defaultValue: 'request failed' }),
    };
  }
}

/** video-settings.js testConnection. a keyless card holds several services
 *  behind one button ("tvmaze,anilist,wikidata"): only the ones switched on
 *  are tested, a service you turned off isn't broken */
const TEST_CARD: Record<string, string> = {
  'tvmaze,anilist,wikidata': 'nokey',
  'ryd,sponsorblock,dearrow': 'ytextras',
};

export async function testVideoServices(spec: string, model: VideoKeys = videoKeys) {
  let svcs = String(spec || '')
    .split(',')
    .filter(Boolean);
  if (svcs.length > 1) {
    const on = model.get().on as Record<string, boolean>;
    svcs = svcs.filter((s) => on[s] !== false);
    if (!svcs.length) {
      toast(
        i18nT('settings.common.videoKeys.nothingToTest', {
          defaultValue: 'Nothing to test, all of these are switched off',
        }),
        'info',
      );
      return;
    }
  }
  const names = svcs.map((s) => TEST_NAMES[s] || s.toUpperCase());
  const unknown = () => i18nT('settings.common.videoKeys.unknown', { defaultValue: 'unknown' });
  toast(
    i18nT('settings.common.videoKeys.testing', {
      defaultValue: 'Testing {{names}}…',
      names: names.join(', '),
    }),
    'info',
  );
  await model.save(true);
  const results = await Promise.all(svcs.map(testOne));
  // what the Connections tiles and sheet show: by card (the keyless cards
  // test their switches together)
  const card = TEST_CARD[spec] || svcs[0];
  const failed = results.filter((res) => !(res && res.success)).length;
  testResults.set(card, {
    tone: failed ? 'bad' : 'ok',
    text: failed
      ? results.length === 1
        ? (results[0] && results[0].error) ||
          i18nT('settings.common.videoKeys.connFailed', { defaultValue: 'Connection failed' })
        : i18nT('settings.common.videoKeys.countFailed', {
            defaultValue: '{{failed}} of {{total}} failed',
            failed,
            total: results.length,
          })
      : (results.length === 1 && results[0]?.message) ||
        i18nT('settings.common.videoKeys.connected', { defaultValue: 'Connected' }),
  });
  if (results.length === 1) {
    const res = results[0];
    if (res && res.success)
      toast(
        res.message ||
          i18nT('settings.common.videoKeys.connOk', {
            defaultValue: '{{name}} connection successful',
            name: names[0],
          }),
        'success',
      );
    else
      toast(
        i18nT('settings.common.videoKeys.connFailWith', {
          defaultValue: '{{name}} connection failed: {{error}}',
          name: names[0],
          error: (res && res.error) || unknown(),
        }),
        'error',
      );
    return;
  }
  const bad: string[] = [];
  results.forEach((res, i) => {
    if (!(res && res.success))
      bad.push(
        i18nT('settings.common.videoKeys.badEntry', {
          defaultValue: '{{name}}: {{error}}',
          name: names[i],
          error: (res && res.error) || unknown(),
        }),
      );
  });
  if (!bad.length)
    toast(
      i18nT('settings.common.videoKeys.allReachable', {
        defaultValue: '{{names}} all reachable',
        names: names.join(', '),
      }),
      'success',
    );
  else
    toast(
      i18nT('settings.common.videoKeys.failedList', {
        defaultValue: 'Failed: {{list}}',
        list: bad.join(' · '),
      }),
      'error',
    );
}

if (typeof document !== 'undefined') {
  // each time the video settings page is shown, as loadKeys did
  let seen = videoShown.get();
  videoShown.subscribe(() => {
    if (videoShown.get() === seen) return;
    seen = videoShown.get();
    void videoKeys.load();
  });
  // the video side's save button posts them too, quietly
  onVideoSave(() => videoKeys.save(true));
}
