/**
 * The video side's downloads config (/api/video/downloads/config), the one
 * object video-settings.js loadDownloads filled the page from and
 * saveDownloads posted back whole: the Library tab's video folders (the
 * Folders card's Video panel) and the seeding, usenet and retry blocks in the
 * Sources tab's torrent and usenet panels. Each of them edits it here and the
 * whole of it goes back, as before (SETTINGS_PORT.md, video pass V2a).
 *
 * It loads once a page, the first time the video settings page or the Library
 * tab is shown, as loadSharedLibrary did; a failed load can be retried.
 */

import { useSyncExternalStore } from 'react';

import { postSettings, toast } from './video-save';
import { onVideoSave, videoShown } from './video-shown';

export const DOWNLOADS_URL = '/api/video/downloads/config';

export type DownloadsConfig = Record<string, unknown>;
export type LoadState = 'idle' | 'loading' | 'loaded' | 'failed';

interface State {
  config: DownloadsConfig | null;
  status: LoadState;
  /** goes up with each load: fields typed in show the loaded value again */
  loads: number;
}

const asText = (v: unknown) => (typeof v === 'string' ? v : typeof v === 'number' ? String(v) : '');
const num = (v: unknown) => (typeof v === 'number' ? v : parseFloat(asText(v)));

/** settings.js saveDownloads' body, from the config as it is now. The chain
 *  (download_mode, hybrid_order) is not sent: the download chain owns it */
export function downloadsBody(c: DownloadsConfig) {
  const str = (k: string) => asText(c[k]);
  const body: Record<string, unknown> = {
    download_path: str('download_path'),
    movies_path: str('movies_path'),
    tv_path: str('tv_path'),
    anime_path: str('anime_path'),
    movies_additional_paths: c.movies_additional_paths,
    tv_additional_paths: c.tv_additional_paths,
    youtube_path: str('youtube_path'),
    movies_4k_enabled: !!c.movies_4k_enabled,
    movies_4k_path: str('movies_4k_path'),
    tv_4k_enabled: !!c.tv_4k_enabled,
    tv_4k_path: str('tv_4k_path'),
    anime_4k_enabled: !!c.anime_4k_enabled,
    anime_4k_path: str('anime_4k_path'),
    seed_ratio_goal: num(c.seed_ratio_goal) || 0,
    seed_time_goal_hours: parseInt(asText(c.seed_time_goal_hours), 10) || 0,
    seed_remove_data: c.seed_remove_data !== false,
    seed_mode: str('seed_mode') || 'soulsync',
    seed_overrides: c.seed_overrides || {},
    usenet_remove_completed: str('usenet_remove_completed') || 'off',
    redownload_failed: c.redownload_failed !== false,
    block_unsafe_files: c.block_unsafe_files !== false,
    slow_min_kbps: parseInt(asText(c.slow_min_kbps), 10) || 0,
    slow_max_eta_hours: parseInt(asText(c.slow_max_eta_hours), 10) || 0,
    alt_title_countries: c.alt_title_countries,
  };
  // the extra folders: their list arrived with the load, else they are left alone
  for (const k of ['movies_additional_paths', 'tv_additional_paths', 'alt_title_countries'])
    if (!Array.isArray(body[k])) delete body[k];
  return body;
}

function createVideoDownloads() {
  let state: State = { config: null, status: 'idle', loads: 0 };
  let loading: Promise<boolean> | null = null;
  /** the config as the server last took it */
  let saved: DownloadsConfig | null = null;
  const listeners = new Set<() => void>();
  const set = (next: Partial<State>) => {
    state = { ...state, ...next };
    for (const listener of listeners) listener();
  };

  async function load(): Promise<boolean> {
    if (state.status === 'loaded') return true;
    if (loading) return loading;
    set({ status: 'loading' });
    loading = (async () => {
      try {
        const r = await fetch(DOWNLOADS_URL, { headers: { Accept: 'application/json' } });
        const d = r.ok ? ((await r.json()) as DownloadsConfig | null) : null;
        if (!d) {
          set({ status: 'failed' });
          return false;
        }
        const config = { ...d };
        for (const k of ['movies_additional_paths', 'tv_additional_paths'])
          if (!Array.isArray(config[k])) config[k] = [];
        saved = { ...config };
        set({ config, status: 'loaded', loads: state.loads + 1 });
        return true;
      } catch {
        set({ status: 'failed' });
        return false;
      } finally {
        loading = null;
      }
    })();
    return loading;
  }

  /** one save at a time, each posting the config as it is when its turn
   *  comes: a failed one puts the last saved config back before the next */
  let queue: Promise<unknown> = Promise.resolve();

  /** post the whole config; null when the server took it, else why not. a
   *  refused save puts back what the server last took (and the fields show
   *  it again), so nothing unsaved rides along with the next save (#2847) */
  function post(): Promise<string | null> {
    const run = async () => {
      if (!state.config) return null;
      const sent = { ...state.config };
      const error = await postSettings(DOWNLOADS_URL, downloadsBody(sent));
      if (error === null) saved = sent;
      else if (saved) set({ config: { ...saved }, loads: state.loads + 1 });
      return error;
    };
    const next = queue.then(run, run);
    queue = next;
    return next;
  }

  /** save, and say so when it didn't: true when it saved */
  async function save(): Promise<boolean> {
    const error = await post();
    if (error !== null) toast(`Couldn't save the video settings: ${error}`, 'error');
    return error === null;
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
    post,
    /** some keys changed, without saving (a field still being typed in) */
    edit: (values: DownloadsConfig) => {
      if (state.config) set({ config: { ...state.config, ...values } });
    },
    /** some keys the server took on their own (a card that posts just its
     *  key): a later refused save puts these back, not what came before */
    accepted: (values: DownloadsConfig) => {
      if (saved) saved = { ...saved, ...values };
    },
    /** some keys changed, and the whole config saved */
    change: (values: DownloadsConfig) => {
      if (!state.config) return Promise.resolve(false);
      set({ config: { ...state.config, ...values } });
      return save();
    },
    /** for tests */
    reset: () => {
      state = { config: null, status: 'idle', loads: 0 };
      saved = null;
      loading = null;
      queue = Promise.resolve();
    },
  };
}

export const videoDownloads = createVideoDownloads();
export type VideoDownloads = typeof videoDownloads;

export function useVideoDownloads(model: VideoDownloads = videoDownloads) {
  return useSyncExternalStore(model.subscribe, model.get);
}

// loads the first time the video settings page or the Library tab is shown
// (loadSharedLibrary's two triggers), and the video side's save button saves
// it too, as it did
if (typeof document !== 'undefined') {
  let seen = videoShown.get();
  videoShown.subscribe(() => {
    if (videoShown.get() === seen) return;
    seen = videoShown.get();
    void videoDownloads.load();
  });
  document.addEventListener('soulsync:library-settings-shown', () => void videoDownloads.load());
  onVideoSave(() => videoDownloads.save());
}
