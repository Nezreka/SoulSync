/**
 * Shared state for Download Clients, Indexers, and Library Downloads (#2415).
 *
 * One reactive store keeps Clients ("Used by" badges), Indexers (global allowlist
 * + library usage + conflict alerts), and Library Downloads (complete effective
 * config per library) in lockstep without duplicating state or needing reloads.
 */

import { useSyncExternalStore } from 'react';
import { createStore } from 'zustand/vanilla';

import { t as i18nT } from '@/i18n';

import { fetchJson } from '../sources-model';

export type ClientKind = 'torrent' | 'usenet';

export interface Client {
  id: string;
  name: string;
  custom_name?: string;
  type: string;
  url?: string;
  username?: string;
  has_password?: boolean;
  has_api_key?: boolean;
  category?: string;
  save_path?: string;
  completed_path?: string;
  start_torrents?: boolean;
  is_default?: boolean;
}

export interface VideoLibraryOptions {
  sources?: string[];
  indexer_ids?: number[];
  torrent_category?: string;
  usenet_category?: string;
  auto_search?: boolean;
  upgrades?: boolean;
  chapter_thumbs?: boolean;
  markers?: boolean;
  markers_recaps?: boolean;
  markers_write?: boolean;
  rules?: { genres?: string[]; keywords?: string[] };
  quality_profile_id?: number;
}

export interface EffectiveRouting {
  library_key?: string;
  torrent_client_id?: string;
  usenet_client_id?: string;
  torrent_category?: string;
  usenet_category?: string;
  torrent_save_path?: string;
  completed_path?: string;
  prowlarr_indexer_ids?: number[] | null;
  download_source_priority?: string[] | null;
}

export interface LibraryRouting {
  key: string;
  id?: number;
  name: string;
  kind?: string;
  media_type?: string;
  builtin?: string | null;
  enabled?: boolean;
  usable?: boolean;
  is_default?: boolean;
  path?: string;
  options?: VideoLibraryOptions;
  overrides: Record<string, unknown>;
  effective?: EffectiveRouting;
}

export interface ProwlarrIndexer {
  id: number;
  name: string;
  protocol?: string;
  privacy?: string;
  enable?: boolean;
  /** Prowlarr's priority, 1 to 50 (#2858) */
  priority?: number;
  resting_until?: number | null;
  /** which indexer manager lists it (#2860) */
  source?: 'prowlarr' | 'jackett';
}

export interface RoutingState {
  clients: Record<ClientKind, Client[]>;
  libraries: LibraryRouting[];
  prowlarrGlobalIndexerIds: number[];
  indexers: ProwlarrIndexer[] | null;
  indexersStatus: 'idle' | 'loading' | 'loaded' | 'error';
  indexersError: string;
  loaded: boolean;
  loading: boolean;
  error: string;
}

export const TYPES: Record<ClientKind, { value: string; label: string }[]> = {
  torrent: [
    { value: 'qbittorrent', label: 'qBittorrent' },
    { value: 'transmission', label: 'Transmission' },
    { value: 'deluge', label: 'Deluge' },
    { value: 'aria2', label: 'aria2' },
  ],
  usenet: [
    { value: 'sabnzbd', label: 'SABnzbd' },
    { value: 'nzbget', label: 'NZBGet' },
  ],
};

export const typeLabel = (type: string) =>
  [...TYPES.torrent, ...TYPES.usenet].find((t) => t.value === type)?.label || type;

/** an id for a new client: its name as a slug, unique among the ids there are */
export function newClientId(name: string, taken: string[]): string {
  const base =
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 32) || 'client';
  let id = base === 'default' ? 'default-2' : base;
  for (let n = 2; taken.includes(id); n += 1) id = `${base}-${n}`;
  return id;
}

/** parse comma-separated numeric indexer IDs cleanly */
export function parseIndexerIds(raw: unknown): number[] {
  if (Array.isArray(raw)) {
    return [
      ...new Set(
        raw
          .map((n) => (typeof n === 'number' ? n : parseInt(String(n), 10)))
          .filter((n) => Number.isFinite(n) && n > 0),
      ),
    ];
  }
  if (typeof raw !== 'string') return [];
  const out: number[] = [];
  for (const part of raw.split(',')) {
    const n = parseInt(part.trim(), 10);
    if (Number.isFinite(n) && n > 0 && !out.includes(n)) out.push(n);
  }
  return out;
}

export function formatIndexerIds(ids: number[]): string {
  return [...new Set(ids.filter((n) => Number.isFinite(n) && n > 0))].join(',');
}

/** a library's kind: movies and TV libraries are all video */
export function mediaBucket(lib: LibraryRouting): 'music' | 'audiobooks' | 'video' {
  if (lib.key === 'music' || lib.media_type === 'music') return 'music';
  if (lib.key === 'audiobooks' || lib.media_type === 'audiobooks') return 'audiobooks';
  return 'video';
}

/** the libraries of the sides this server runs (#2973) */
export function librariesOn(all: LibraryRouting[], off: string[]): LibraryRouting[] {
  return off.length ? all.filter((lib) => !off.includes(mediaBucket(lib))) : all;
}

/** the libraries shown to the user: Music, Audiobooks and each video library.
 *  Kind-wide Movies / TV Shows entries only show when they hold legacy overrides. */
export function shownLibraries(all: LibraryRouting[]): LibraryRouting[] {
  const named: Record<string, string> = {
    get movies() {
      return i18nT('settings.downloads.routing.moviesFallback', {
        defaultValue: 'Every movie library (fallback)',
      });
    },
    get tv() {
      return i18nT('settings.downloads.routing.tvFallback', {
        defaultValue: 'Every TV library (fallback)',
      });
    },
  };
  return all
    .filter((lib) => !(lib.key in named) || Object.keys(lib.overrides || {}).length > 0)
    .map((lib) => (lib.key in named ? { ...lib, name: named[lib.key] } : lib));
}

/** which libraries effectively route to a given client instance */
export function librariesUsingClient(
  kind: ClientKind,
  clientId: string,
  libraries: LibraryRouting[],
): LibraryRouting[] {
  const field = `${kind}_client_id`;
  return shownLibraries(libraries).filter((lib) => {
    const assigned =
      text(lib.overrides?.[field]) ||
      text(lib.effective?.[field as keyof EffectiveRouting]) ||
      'default';
    return (assigned || 'default') === clientId;
  });
}

/** permitted indexer IDs explicitly chosen on a library (empty = inherits global) */
export function libraryIndexerIds(lib: LibraryRouting): number[] {
  if (lib.key.startsWith('video_library:') && Array.isArray(lib.options?.indexer_ids)) {
    return parseIndexerIds(lib.options.indexer_ids);
  }
  return parseIndexerIds(lib.overrides?.prowlarr_indexer_ids);
}

/** which libraries explicitly target a specific Prowlarr indexer ID */
export function librariesUsingIndexer(
  indexerId: number,
  libraries: LibraryRouting[],
): LibraryRouting[] {
  return shownLibraries(libraries).filter((lib) => libraryIndexerIds(lib).includes(indexerId));
}

export interface IndexerConflict {
  libraryKey: string;
  libraryName: string;
  blockedIds: number[];
  blockedNames: string[];
}

/** detect libraries whose selected indexers are blocked by the global Prowlarr allowlist */
export function findIndexerConflicts(
  libraries: LibraryRouting[],
  globalIds: number[],
  indexers: ProwlarrIndexer[] | null,
): IndexerConflict[] {
  if (!globalIds.length) return [];
  const allowed = new Set(globalIds);
  const nameOf = (id: number) =>
    indexers?.find((idx) => idx.id === id)?.name ||
    i18nT('settings.downloads.routing.indexerNumber', {
      defaultValue: 'Indexer #{{id}}',
      id,
    });
  const conflicts: IndexerConflict[] = [];
  for (const lib of shownLibraries(libraries)) {
    const picked = libraryIndexerIds(lib);
    if (!picked.length) continue;
    const blocked = picked.filter((id) => !allowed.has(id));
    if (blocked.length) {
      conflicts.push({
        libraryKey: lib.key,
        libraryName: lib.name,
        blockedIds: blocked,
        blockedNames: blocked.map(nameOf),
      });
    }
  }
  return conflicts;
}

const text = (v: unknown) => (typeof v === 'string' ? v : '');

/** one-line summary of a library's routing overrides */
export function routeSummary(lib: LibraryRouting, clients: Record<ClientKind, Client[]>): string {
  const o = lib.overrides || {};
  const name = (kind: ClientKind, id: string) => clients[kind].find((c) => c.id === id)?.name || id;
  const parts: string[] = [];
  const t = text(o.torrent_client_id);
  const u = text(o.usenet_client_id);
  if (t && t !== 'default')
    parts.push(
      i18nT('settings.downloads.routing.summaryTorrents', {
        defaultValue: 'torrents to {{name}}',
        name: name('torrent', t),
      }),
    );
  if (u && u !== 'default')
    parts.push(
      i18nT('settings.downloads.routing.summaryUsenet', {
        defaultValue: 'usenet to {{name}}',
        name: name('usenet', u),
      }),
    );
  const tCat = text(lib.options?.torrent_category) || text(o.torrent_category);
  const uCat = text(lib.options?.usenet_category) || text(o.usenet_category);
  const cats = [tCat, uCat].filter(Boolean);
  if (cats.length)
    parts.push(
      i18nT('settings.downloads.routing.summaryCategory', {
        defaultValue: 'category {{cats}}',
        cats: [...new Set(cats)].join(' / '),
      }),
    );
  if (text(o.torrent_save_path))
    parts.push(
      i18nT('settings.downloads.routing.summarySavesTo', {
        defaultValue: 'saves to {{path}}',
        path: text(o.torrent_save_path),
      }),
    );
  if (!parts.length)
    return i18nT('settings.downloads.routing.summaryDefault', {
      defaultValue: 'The default clients',
    });
  const line = parts.join(', ');
  return line.charAt(0).toUpperCase() + line.slice(1);
}

/** create a standalone routing store (one global instance + isolated instances for tests) */
export function createDownloadRoutingStore() {
  const store = createStore<RoutingState>(() => ({
    clients: { torrent: [], usenet: [] },
    libraries: [],
    prowlarrGlobalIndexerIds: [],
    indexers: null,
    indexersStatus: 'idle',
    indexersError: '',
    loaded: false,
    loading: false,
    error: '',
  }));

  let routingInflight: Promise<void> | null = null;
  let indexersInflight: Promise<void> | null = null;

  async function loadRouting(): Promise<void> {
    if (routingInflight) return routingInflight;
    store.setState({ loading: true });
    routingInflight = (async () => {
      try {
        const data = await fetchJson('/api/download-clients/routing');
        if (!data || !data.success) {
          store.setState({
            loading: false,
            error:
              text(data?.error) ||
              i18nT('settings.downloads.routing.loadClientsFailed', {
                defaultValue: 'Couldn’t read the download clients.',
              }),
          });
          return;
        }
        const libs = (data.libraries as LibraryRouting[]) || [];
        store.setState({
          clients: {
            torrent: (data.torrent as Client[]) || [],
            usenet: (data.usenet as Client[]) || [],
          },
          libraries: libs,
          prowlarrGlobalIndexerIds: parseIndexerIds(data.prowlarr_global_indexer_ids),
          loaded: true,
          loading: false,
          error: '',
        });
      } catch {
        store.setState({
          loading: false,
          error: i18nT('settings.downloads.routing.reachFailed', {
            defaultValue: 'Couldn’t reach SoulSync.',
          }),
        });
      } finally {
        routingInflight = null;
      }
    })();
    return routingInflight;
  }

  async function loadIndexers(): Promise<ProwlarrIndexer[] | null> {
    if (indexersInflight) {
      await indexersInflight;
      return store.getState().indexers;
    }
    store.setState({ indexersStatus: 'loading', indexersError: '' });
    indexersInflight = (async () => {
      try {
        const data = await fetchJson('/api/prowlarr/indexers');
        if (!data || !data.success) {
          store.setState({
            indexersStatus: 'error',
            indexersError:
              text(data?.error) ||
              i18nT('settings.downloads.routing.prowlarrNotConfigured', {
                defaultValue: 'Prowlarr is not configured yet.',
              }),
          });
          return;
        }
        const rows = Array.isArray(data.indexers)
          ? (data.indexers as Array<Record<string, unknown>>)
              .map((idx) => ({
                id: Number(idx.id),
                name:
                  text(idx.name) ||
                  i18nT('settings.downloads.routing.indexerDefaultName', {
                    defaultValue: 'Indexer {{id}}',
                    id: Number(idx.id) || '',
                  }),
                protocol: text(idx.protocol),
                privacy: text(idx.privacy),
                enable: idx.enable !== false,
                resting_until: typeof idx.resting_until === 'number' ? idx.resting_until : null,
              }))
              .filter((idx) => Number.isFinite(idx.id) && idx.id > 0)
          : [];
        store.setState({
          indexers: rows,
          indexersStatus: 'loaded',
          indexersError: '',
        });
      } catch (err) {
        store.setState({
          indexersStatus: 'error',
          indexersError:
            err instanceof Error
              ? i18nT('settings.downloads.routing.prowlarrUnreachableWith', {
                  defaultValue: 'Couldn’t reach Prowlarr: {{message}}',
                  message: err.message,
                })
              : i18nT('settings.downloads.routing.prowlarrUnreachable', {
                  defaultValue: 'Couldn’t reach Prowlarr.',
                }),
        });
      } finally {
        indexersInflight = null;
      }
    })();
    await indexersInflight;
    return store.getState().indexers;
  }

  return {
    getState: store.getState,
    subscribe: (listener: (state: RoutingState) => void) => store.subscribe(listener),
    loadRouting,
    loadIndexers,
    reset() {
      routingInflight = null;
      indexersInflight = null;
      store.setState({
        clients: { torrent: [], usenet: [] },
        libraries: [],
        prowlarrGlobalIndexerIds: [],
        indexers: null,
        indexersStatus: 'idle',
        indexersError: '',
        loaded: false,
        loading: false,
        error: '',
      });
    },
  };
}

export type DownloadRoutingStore = ReturnType<typeof createDownloadRoutingStore>;

export const downloadRoutingStore = createDownloadRoutingStore();

export function useDownloadRouting(store: DownloadRoutingStore = downloadRoutingStore) {
  return useSyncExternalStore(store.subscribe, store.getState, store.getState);
}

// Keep in sync whenever video libraries are edited from Library > Folders > Video
if (typeof window !== 'undefined') {
  window.addEventListener('ss:video-libraries-changed', () => {
    void downloadRoutingStore.loadRouting();
  });
}
