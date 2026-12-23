/**
 * Consolidated Downloads settings (#2415): Clients, Indexers, Library Downloads,
 * and Policies (including Audiobook seeding & retention).
 */

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { nav } from '../../nav';
import {
  createSettingsStore,
  type SettingsPayload,
  type SettingsStore,
} from '../../settings-store';
import { createSourcesModel, type SourcesModel } from '../sources-model';
import { videoDownloads } from '../video-downloads';
import { ClientsView } from './clients-view';
import {
  createDownloadRoutingStore,
  findIndexerConflicts,
  librariesUsingClient,
  type DownloadRoutingStore,
} from './download-routing-store';
import { DownloadsPage } from './downloads-page';
import { IndexersView } from './indexers-view';
import { LibraryDownloadsView } from './library-downloads-view';
import { PoliciesView } from './policies-view';

const MOCK_ROUTING = {
  success: true,
  torrent: [
    {
      id: 'default',
      name: 'Main qBittorrent',
      custom_name: 'Main qBittorrent',
      type: 'qbittorrent',
      url: 'http://qbit:8080',
      category: 'soulsync',
      is_default: true,
    },
    {
      id: 'deluge-4k',
      name: '4K Deluge',
      type: 'deluge',
      url: 'http://deluge:8112',
      category: 'movies-4k',
      is_default: false,
    },
  ],
  usenet: [
    {
      id: 'default',
      name: 'Main SABnzbd',
      custom_name: 'Main SABnzbd',
      type: 'sabnzbd',
      url: 'http://sab:8080',
      category: 'soulsync',
      is_default: true,
    },
  ],
  libraries: [
    {
      key: 'music',
      name: 'Music',
      media_type: 'music',
      overrides: {},
      effective: {
        torrent_client_id: 'default',
        usenet_client_id: 'default',
        torrent_category: 'soulsync',
        usenet_category: 'soulsync',
      },
    },
    {
      key: 'audiobooks',
      name: 'Audiobooks',
      media_type: 'audiobooks',
      overrides: { prowlarr_indexer_ids: [3] },
      effective: {
        torrent_client_id: 'default',
        usenet_client_id: 'default',
        torrent_category: 'audiobooks',
        usenet_category: 'audiobooks',
        prowlarr_indexer_ids: [3],
      },
    },
    {
      key: 'video_library:1',
      id: 1,
      name: 'Movies',
      kind: 'movie',
      media_type: 'video',
      builtin: 'main',
      enabled: true,
      usable: true,
      path: '/media/movies',
      options: {
        sources: [],
        indexer_ids: [],
        torrent_category: '',
        usenet_category: '',
        auto_search: true,
        upgrades: true,
      },
      overrides: {},
      effective: {
        torrent_client_id: 'default',
        usenet_client_id: 'default',
        torrent_category: 'soulsync',
        usenet_category: 'soulsync',
      },
    },
    {
      key: 'video_library:2',
      id: 2,
      name: 'Movies 4K',
      kind: 'movie',
      media_type: 'video',
      builtin: '4k',
      enabled: true,
      usable: true,
      path: '/media/movies-4k',
      options: {
        sources: ['torrent', 'usenet'],
        indexer_ids: [5],
        torrent_category: 'movies-4k',
        usenet_category: 'movies-4k',
        auto_search: true,
        upgrades: false,
      },
      overrides: { torrent_client_id: 'deluge-4k', torrent_save_path: '/downloads/4k' },
      effective: {
        torrent_client_id: 'deluge-4k',
        usenet_client_id: 'default',
        torrent_category: 'movies-4k',
        usenet_category: 'movies-4k',
        torrent_save_path: '/downloads/4k',
        prowlarr_indexer_ids: [5],
      },
    },
  ],
  prowlarr_global_indexer_ids: [],
};

const MOCK_INDEXERS = {
  success: true,
  indexers: [
    { id: 3, name: 'MyAnonamouse', protocol: 'torrent', privacy: 'private', enable: true },
    { id: 5, name: 'PTP', protocol: 'torrent', privacy: 'private', enable: true },
    { id: 7, name: 'NZBgeek', protocol: 'usenet', privacy: 'private', enable: true },
  ],
};

let store: SettingsStore;
let model: SourcesModel;
let routingStore: DownloadRoutingStore;
let posted: SettingsPayload[];
let calls: Array<{ url: string; method: string; body: unknown }>;

beforeEach(() => {
  nav.reset();
  videoDownloads.reset();
  posted = [];
  calls = [];
  store = createSettingsStore({
    post: (body) => {
      posted.push(structuredClone(body));
      return Promise.resolve({ success: true });
    },
    delay: 0,
  });
  act(() =>
    store.hydrate({
      prowlarr: { url: 'http://prowlarr:9696', indexer_ids: '' },
      torrent_client: {
        name: 'Main qBittorrent',
        type: 'qbittorrent',
        url: 'http://qbit:8080',
        category: 'soulsync',
      },
      usenet_client: {
        name: 'Main SABnzbd',
        type: 'sabnzbd',
        url: 'http://sab:8080',
        category: 'soulsync',
      },
      audiobooks: {
        marketplace: 'us',
        torrent_category: 'audiobooks',
        usenet_category: 'audiobooks',
        prowlarr_categories: [3030],
        seed_ratio_goal: 0,
        seed_time_goal_hours: 0,
        seed_remove_data: true,
        seed_mode: 'soulsync',
        usenet_remove_completed: 'off',
        download_source: { mode: 'hybrid', hybrid_order: ['torrent', 'usenet', 'soulseek'] },
      },
      download_source: { mode: 'hybrid', hybrid_order: ['soulseek', 'torrent'] },
    }),
  );
  model = createSourcesModel({ store, autoTestDelay: 60_000 });
  model.load(store.getState().settings);
  routingStore = createDownloadRoutingStore();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body = typeof init?.body === 'string' ? JSON.parse(init.body) : null;
      calls.push({ url, method, body });
      if (url === '/api/download-clients/routing') {
        return { ok: true, json: async () => MOCK_ROUTING } as Response;
      }
      if (url === '/api/prowlarr/indexers') {
        return { ok: true, json: async () => MOCK_INDEXERS } as Response;
      }
      if (url === '/api/video/downloads/config') {
        return {
          ok: true,
          json: async () => ({
            download_mode: 'hybrid',
            hybrid_order: ['usenet', 'torrent'],
            seed_ratio_goal: 2,
            seed_time_goal_hours: 168,
            seed_mode: 'client',
            usenet_remove_completed: 'history',
            redownload_failed: true,
          }),
        } as Response;
      }
      return { ok: true, json: async () => ({ success: true }) } as Response;
    }),
  );
});

afterEach(() => {
  delete window.SOULSYNC_SIDES_OFF;
  vi.unstubAllGlobals();
  document.body.classList.remove('src-modal-open');
});

describe('ClientsView (#2415)', () => {
  it('displays default and additional clients with descriptive names and library usage', async () => {
    const onOpenDefault = vi.fn();
    render(<ClientsView onOpenDefault={onOpenDefault} routingStore={routingStore} active />);
    await waitFor(() => expect(document.querySelectorAll('[data-client]')).toHaveLength(3));

    const defRow = document.querySelector('[data-client="torrent:default"]') as HTMLElement;
    expect(defRow.textContent).toContain('Main qBittorrent');
    expect(defRow.textContent).toContain('Default');
    expect(defRow.textContent).toContain('Used by: Music, Audiobooks, Movies');

    const extraRow = document.querySelector('[data-client="torrent:deluge-4k"]') as HTMLElement;
    expect(extraRow.textContent).toContain('4K Deluge');
    expect(extraRow.textContent).toContain('Used by: Movies 4K');

    fireEvent.click(within(defRow).getByRole('button', { name: 'Edit' }));
    expect(onOpenDefault).toHaveBeenCalledWith('torrent');
  });

  it('names no library of a side that is off, but the way out still counts it (#2973)', async () => {
    window.SOULSYNC_SIDES_OFF = ['video'];
    const asked = vi.fn(() => Promise.resolve(false));
    window.showConfirmDialog = asked;
    render(<ClientsView routingStore={routingStore} active />);
    await waitFor(() => expect(document.querySelectorAll('[data-client]')).toHaveLength(3));
    const row = (id: string) => document.querySelector(`[data-client="${id}"]`) as HTMLElement;
    expect(row('torrent:default').textContent).toContain('Used by: Music, Audiobooks');
    expect(row('torrent:default').textContent).not.toContain('Movies');
    expect(row('torrent:deluge-4k').textContent).toContain('Not assigned to any library');
    // removing it changes that library's client, side off or not: it's said
    fireEvent.click(within(row('torrent:deluge-4k')).getByRole('button', { name: /Remove/ }));
    await waitFor(() => expect(asked).toHaveBeenCalled());
    expect(JSON.stringify(asked.mock.calls[0])).toContain('Movies 4K');
    Reflect.deleteProperty(window, 'showConfirmDialog');
  });

  it('computes libraries using each client accurately', () => {
    const used = librariesUsingClient('torrent', 'deluge-4k', MOCK_ROUTING.libraries);
    expect(used.map((l) => l.name)).toEqual(['Movies 4K']);
  });
});

describe('IndexersView (#2415)', () => {
  it('selects indexers by name and flags conflicts with library selections', async () => {
    await routingStore.loadRouting();
    await routingStore.loadIndexers();
    render(<IndexersView store={store} model={model} routingStore={routingStore} active />);

    await waitFor(() => expect(screen.getByText('MyAnonamouse')).toBeInTheDocument());
    // Unticking MyAnonamouse restricts globally to the remaining enabled indexers (5, 7)
    const mamBox = screen.getByLabelText('Allow MyAnonamouse globally');
    fireEvent.click(mamBox);
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(posted.at(-1)?.prowlarr?.indexer_ids).toBe('5,7');

    // Pure conflict helper detects that Audiobooks selects MyAnonamouse (#3), excluded by [5, 7]
    const conflicts = findIndexerConflicts(MOCK_ROUTING.libraries, [5, 7], MOCK_INDEXERS.indexers);
    expect(conflicts).toHaveLength(1);
    expect(conflicts[0].libraryName).toBe('Audiobooks');
    expect(conflicts[0].blockedNames).toEqual(['MyAnonamouse']);
  });
});

describe('LibraryDownloadsView (#2415)', () => {
  it('shows complete effective config for all libraries and saves unified video library overrides', async () => {
    render(<LibraryDownloadsView store={store} model={model} routingStore={routingStore} active />);
    await waitFor(() => expect(screen.getByText('Movies 4K')).toBeInTheDocument());

    const card4k = document.getElementById('libdl-card-video_library-2') as HTMLElement;
    expect(card4k.textContent).toContain('4K Deluge');
    expect(card4k.textContent).toContain('PTP');
    expect(card4k.textContent).toContain('/downloads/4k');
    expect(card4k.textContent).toContain('Torrent → Usenet');

    fireEvent.click(within(card4k).getByRole('button', { name: 'Configure Movies 4K' }));
    const sheet = document.getElementById('download-routing-sheet') as HTMLElement;
    expect(sheet.hidden).toBe(false);

    fireEvent.change(document.getElementById('dlr-tcat')!, { target: { value: 'uhd-movies' } });
    fireEvent.click(within(sheet).getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      const putRouting = calls.find(
        (c) => c.method === 'PUT' && c.url === '/api/download-clients/routing/video_library%3A2',
      );
      const putVideo = calls.find(
        (c) => c.method === 'PUT' && c.url === '/api/video/libraries/folders/2',
      );
      expect(putRouting?.body).toMatchObject({ torrent_category: 'uhd-movies' });
      expect(putVideo?.body).toMatchObject({ torrent_category: 'uhd-movies' });
    });
  });
});

describe('Library Downloads and Sources with sides off (#2973)', () => {
  it('one side off: its cards and its place in the switch go', async () => {
    window.SOULSYNC_SIDES_OFF = ['video'];
    render(<LibraryDownloadsView store={store} model={model} routingStore={routingStore} active />);
    await waitFor(() => expect(document.getElementById('libdl-card-music')).not.toBeNull());
    expect(document.querySelector('[id^="libdl-card-video_library"]')).toBeNull();
    const kinds = [...document.querySelectorAll('#stg-libdl-filter button')];
    expect(kinds.map((o) => o.textContent)).toEqual([
      'All libraries',
      'Music',
      'Audiobooks',
      'Games',
    ]);
  });

  it('music only: one library, and Sources has one order', async () => {
    window.SOULSYNC_SIDES_OFF = ['video', 'audiobooks', 'podcasts', 'games'];
    act(() => nav.fromAddress({ tab: 'downloads', view: 'sources' }));
    render(<DownloadsPage store={store} model={model} opened={1} active />);
    expect(document.getElementById('dlchain-tabs')).toBeNull();
    const sources = document.getElementById('stg-view-downloads-sources')!;
    expect(sources.textContent).not.toContain('Audiobooks #');
    expect(sources.textContent).not.toContain('Each has its own order');
    cleanup();
    render(<LibraryDownloadsView store={store} model={model} routingStore={routingStore} active />);
    await waitFor(() => expect(document.getElementById('libdl-card-music')).not.toBeNull());
    expect(document.querySelectorAll('[id^="libdl-card-"]')).toHaveLength(1);
    expect(document.body.textContent).toContain('1 library shown');
    expect(document.getElementById('stg-libdl-filter')).toBeNull();
    expect(document.querySelector<HTMLElement>('[data-audiobook-options]')!.hidden).toBe(true);
  });
});

describe('PoliciesView (#2415)', () => {
  it('exposes Shared, Music, Video, and Audiobook policies and saves audiobook seeding', async () => {
    const onScopeChange = vi.fn();
    render(<PoliciesView store={store} scope="audiobooks" onScopeChange={onScopeChange} />);

    const ratio = document.getElementById('audiobook-seed-ratio') as HTMLInputElement;
    const hours = document.getElementById('audiobook-seed-hours') as HTMLInputElement;
    const mode = document.getElementById('audiobook-seed-mode') as HTMLSelectElement;
    const clean = document.getElementById('audiobook-usenet-remove-completed') as HTMLSelectElement;

    expect(ratio.value).toBe('0');
    fireEvent.change(ratio, { target: { value: '2.5' } });
    fireEvent.change(hours, { target: { value: '72' } });
    fireEvent.change(mode, { target: { value: 'client' } });
    fireEvent.change(clean, { target: { value: 'history' } });

    await waitFor(() => expect(store.hasPending()).toBe(false));
    const merged: Record<string, unknown> = {};
    for (const p of posted) Object.assign(merged, p.audiobooks || {});
    expect(merged).toMatchObject({
      seed_ratio_goal: 2.5,
      seed_time_goal_hours: 72,
      seed_mode: 'client',
      usenet_remove_completed: 'history',
    });
  });

  it('with music only, its rules and the shared ones are all there is (#2973)', () => {
    window.SOULSYNC_SIDES_OFF = ['video', 'audiobooks', 'podcasts', 'games'];
    render(<PoliciesView store={store} scope="shared" onScopeChange={vi.fn()} />);
    const scopes = [...document.querySelectorAll('#stg-behaviour-kind [role="tab"]')];
    expect(scopes.map((o) => o.textContent)).toEqual(['Shared', 'Music']);
    const shared = document.getElementById('stg-behaviour-shared')!;
    expect(within(shared).getAllByRole('button', { name: 'Edit' })).toHaveLength(1);
  });

  it('routes open=prowlarr straight to the Indexers pill on DownloadsPage', async () => {
    act(() => nav.fromAddress({ tab: 'downloads', view: 'sources', open: 'prowlarr' }));
    render(<DownloadsPage store={store} model={model} opened={1} active />);
    await waitFor(() => expect(nav.get().view).toBe('indexers'));
    expect(document.getElementById('stg-view-downloads-indexers')!.hidden).toBe(false);
  });
});
