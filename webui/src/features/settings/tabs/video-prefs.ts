/**
 * The video side's detail page preferences (SETTINGS_PORT.md, video pass
 * V2c): autoplay in the billboard and the where-to-watch region, two keys of
 * the enrichment config (/api/video/enrichment/config) the rest of which the
 * Connections tab's video cards still own. video-settings.js read them with
 * the API keys each time the video settings page was shown, and posted the
 * two of them alone; this posts the changed one.
 *
 * The page never read them on the music side, so a change made there posted
 * the defaults over what was saved: they load the first time the Library tab
 * is shown now too.
 */

import { useSyncExternalStore } from 'react';

import { t as i18nT } from '@/i18n';

import { postSettings, unsavedChanges } from './video-save';
import { onVideoSave, videoShown } from './video-shown';

export const CONFIG_URL = '/api/video/enrichment/config';

interface State {
  autoplay: boolean;
  region: string;
  /** which title the library shows (#2367): '', 'original' or a country.
   *  null until read, so a save never posts a default over it */
  libraryTitle: string | null;
}

const toast = (message: string, type: string) =>
  (window as Window & { showToast?: (m: string, t: string) => void }).showToast?.(message, type);

function createVideoPrefs() {
  // the markup's own: unticked, the first region
  let state: State = { autoplay: false, region: 'US', libraryTitle: null };
  const listeners = new Set<() => void>();
  const set = (next: Partial<State>) => {
    state = { ...state, ...next };
    for (const listener of listeners) listener();
  };

  /** the prefs as the server last took them */
  let saved: State | null = null;
  /** changed and not saved yet: all a save sends. the others are the page's
   *  own defaults until they are read (#3173) */
  const unsaved = unsavedChanges<State>();

  async function load() {
    try {
      const r = await fetch(CONFIG_URL, { headers: { Accept: 'application/json' } });
      const d = r.ok
        ? ((await r.json()) as {
            billboard_autoplay?: unknown;
            watch_region?: unknown;
            library_title?: unknown;
          } | null)
        : null;
      if (!d) return;
      const next: Partial<State> = {};
      if (d.billboard_autoplay != null) next.autoplay = !!d.billboard_autoplay;
      if (typeof d.watch_region === 'string' && d.watch_region) next.region = d.watch_region;
      if (typeof d.library_title === 'string') next.libraryTitle = d.library_title;
      saved = { ...state, ...next };
      set({ ...next, ...unsaved.of(state) });
    } catch {
      // ignore
    }
  }

  /** post what changed; a refused save puts back what the server last took and
   *  says why, and only a save that landed says "saved" (#2847) */
  async function save(silent = false): Promise<boolean> {
    const sent = unsaved.of(state);
    if (!Object.keys(sent).length) return true;
    const error = await postSettings(CONFIG_URL, {
      ...('autoplay' in sent ? { billboard_autoplay: sent.autoplay } : {}),
      ...('region' in sent ? { watch_region: sent.region } : {}),
      ...(sent.libraryTitle != null ? { library_title: sent.libraryTitle } : {}),
    });
    if (error === null) {
      unsaved.landed(sent, state);
      if (saved) saved = { ...saved, ...sent };
      if (!silent)
        toast(
          i18nT('settings.common.videoPrefs.saved', { defaultValue: 'Preferences saved' }),
          'success',
        );
      return true;
    }
    if (saved) {
      unsaved.clear();
      set({ ...saved });
    }
    toast(
      i18nT('settings.common.videoPrefs.saveFailed', {
        defaultValue: "Couldn't save your preferences: {{error}}",
        error,
      }),
      'error',
    );
    return false;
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
    change: (next: Partial<State>) => {
      for (const key of Object.keys(next) as (keyof State)[]) unsaved.add(key);
      set(next);
      return save();
    },
    /** for tests */
    reset: () => {
      state = { autoplay: false, region: 'US', libraryTitle: null };
      saved = null;
      unsaved.clear();
    },
  };
}

export const videoPrefs = createVideoPrefs();

export function useVideoPrefs() {
  return useSyncExternalStore(videoPrefs.subscribe, videoPrefs.get);
}

if (typeof document !== 'undefined') {
  // each time the video settings page is shown, as loadKeys did
  let seen = videoShown.get();
  videoShown.subscribe(() => {
    if (videoShown.get() === seen) return;
    seen = videoShown.get();
    void videoPrefs.load();
  });
  let library = false;
  document.addEventListener('soulsync:library-settings-shown', () => {
    if (library) return;
    library = true;
    void videoPrefs.load();
  });
  // the video side's save button posts them too, quietly
  onVideoSave(() => videoPrefs.save(true));
}
