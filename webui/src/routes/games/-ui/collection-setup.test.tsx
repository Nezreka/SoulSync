import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import type {
  GamesCollection,
  GamesIndexSystemRow,
  GamesJob,
  GamesPlatformFolder,
} from '../-games.api';

const api = vi.hoisted(() => ({
  fetchGamesCollections: vi.fn(),
  createGamesCollection: vi.fn(),
  updateGamesCollection: vi.fn(),
  deleteGamesCollection: vi.fn(),
  detectGamesCollection: vi.fn(),
  indexGamesCollection: vi.fn(),
  fetchGamesJob: vi.fn(),
  fetchGamesJobs: vi.fn(),
  gamesJobAction: vi.fn(),
  fetchGamesCatalogReadiness: vi.fn(),
  startGamesDatSync: vi.fn(),
}));
vi.mock('../-games.api', () => api);
const navigate = vi.hoisted(() => vi.fn());
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => navigate }));

import { CollectionSetup } from './collection-setup';

function folder(over: Partial<GamesPlatformFolder>): GamesPlatformFolder {
  return {
    folder: 'snes',
    path: '/roms/snes',
    system: 'snes',
    options: ['snes'],
    state: 'mapped',
    chosen: false,
    files: 120,
    bytes: 4096,
    meta_files: 2,
    content: 'games',
    errors: [],
    change: null,
    ...over,
  };
}

const FOLDERS = [
  folder({}),
  folder({
    folder: 'dreamcast',
    path: '/roms/dreamcast',
    system: 'dc',
    options: ['dc'],
    files: 304,
  }),
  folder({
    folder: 'megadrive',
    system: 'genesis',
    options: ['genesis'],
    files: 0,
    bytes: 0,
    content: 'metadata',
  }),
  folder({ folder: 'mystuff', system: null, options: [], state: 'unknown', files: 3 }),
];

function collection(over: Partial<GamesCollection> = {}): GamesCollection {
  return {
    id: 7,
    root: '/batocera',
    name: 'batocera',
    folder_map: {},
    folders: FOLDERS,
    systems: ['dc', 'genesis', 'snes'],
    detected_at: Date.now() / 1000 - 60,
    available: true,
    active_job: null,
    last_job: null,
    ...over,
  };
}

function row(over: Partial<GamesIndexSystemRow>): GamesIndexSystemRow {
  return {
    folder: 'snes',
    system: 'snes',
    state: 'done',
    error: null,
    files_total: 120,
    files_done: 120,
    bytes_total: 4096,
    bytes_done: 4096,
    verified: 100,
    new: 90,
    already: 10,
    updated: 0,
    unverified: 15,
    failed: 5,
    playlists: 0,
    rechecked: 0,
    games: 98,
    disc_sets: 0,
    reused: false,
    reasons: { hack: 15, failed: 5 },
    samples: [{ file: 'Hack [h1].sfc', status: 'hack', reason: 'filename carries a hack marker' }],
    ...over,
  };
}

function job(over: Partial<GamesJob> = {}): GamesJob {
  return {
    job_id: 'job1',
    kind: 'index',
    title: 'Index batocera',
    collection_id: 7,
    state: 'running',
    phase: 'Indexing dreamcast as DC (2 of 19)',
    started_at: 1,
    finished_at: null,
    updated_at: 1,
    elapsed_s: 705,
    error: null,
    params: {},
    can_pause: true,
    can_resume: false,
    can_cancel: true,
    progress: {
      files_total: 424,
      files_done: 124,
      bytes_total: 10_000,
      bytes_done: 4_200,
      counted: true,
      current: { folder: 'dreamcast', system: 'dc', file: 'Sonic Adventure.chd', index: 2, of: 19 },
      systems: [
        row({}),
        row({
          folder: 'dreamcast',
          system: 'dc',
          state: 'running',
          files_total: 304,
          files_done: 4,
        }),
      ],
      eta_s: null,
    },
    summary: {
      files: 124,
      verified: 100,
      new: 90,
      already: 10,
      unverified: 15,
      failed: 5,
      games: 98,
    },
    ...over,
  };
}

function renderSetup() {
  const queryClient = createTestQueryClient();
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <CollectionSetup defaultRoot="/batocera" />
    </QueryClientProvider>,
  );
  return { queryClient, ...utils };
}

describe('connect a collection where it sits (#2766 #2768 #2770 #2772 #2773 #2774 #2775)', () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) fn.mockReset();
    navigate.mockReset();
    api.fetchGamesJobs.mockResolvedValue({ jobs: [] });
    Object.assign(window, { showConfirmDialog: vi.fn().mockResolvedValue(true) });
  });

  it('finds a running job again on page entry, with its progress and controls, starting nothing', async () => {
    const running = job();
    api.fetchGamesCollections.mockResolvedValue({
      collections: [collection({ active_job: running })],
    });
    api.fetchGamesJob.mockResolvedValue(running);
    const paused = job({ state: 'paused', can_pause: false, can_resume: true });
    api.gamesJobAction.mockResolvedValue(paused);
    renderSetup();
    expect(
      await screen.findByText(/DC \(dreamcast\) · console 2 of 19 · file 5 of 304/),
    ).toBeTruthy();
    expect(await screen.findByText('Sonic Adventure.chd')).toBeTruthy();
    expect(screen.getByText(/11m 45s/)).toBeTruthy();
    expect(
      screen.getByRole('progressbar', { name: 'Whole collection' }).getAttribute('aria-valuenow'),
    ).toBe('42');
    expect(api.indexGamesCollection).not.toHaveBeenCalled();
    api.fetchGamesJob.mockResolvedValue(paused);
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(api.gamesJobAction).toHaveBeenCalledWith('job1', 'pause'));
    expect(await screen.findByRole('button', { name: 'Resume' })).toBeTruthy();
  });

  it('walks folder, consoles, catalogs and index, keeping each choice with the collection', async () => {
    api.fetchGamesCollections.mockResolvedValue({ collections: [] });
    const fresh = collection({ folders: [], detected_at: null });
    api.createGamesCollection.mockResolvedValue(fresh);
    api.detectGamesCollection.mockResolvedValue({
      collection: collection(),
      available: true,
      access: { exists: true, readable: true, writable: false, read_only: true },
      error: null,
      folders: FOLDERS,
    });
    renderSetup();
    fireEvent.click(await screen.findByRole('button', { name: 'Connect a collection' }));
    fireEvent.click(screen.getByRole('button', { name: 'Check folder' }));
    await waitFor(() => expect(api.createGamesCollection).toHaveBeenCalledWith('/batocera'));
    // the server lists it from now on
    api.fetchGamesCollections.mockResolvedValue({ collections: [collection()] });
    expect(await screen.findByText(/read-only mount: that’s fine/)).toBeTruthy();

    // #2771: the metadata-only folder waits behind "Show empty folders"
    const table = screen.getByRole('table', { name: 'Console folders' });
    expect(within(table).queryByText('megadrive')).toBeNull();
    fireEvent.click(screen.getByLabelText(/Show empty folders \(1 hidden\)/));
    expect(within(table).getByText('megadrive')).toBeTruthy();
    expect(within(table).getByText(/no games, 2 gamelist/)).toBeTruthy();
    // #2770: search, then the totals: folders apart from consoles
    fireEvent.change(screen.getByLabelText('Search folders or consoles'), {
      target: { value: 'dream' },
    });
    expect(within(table).queryByText('snes')).toBeNull();
    expect(screen.getByText(/folders selected/).textContent).toMatch(
      /3 folders selected · 3 consoles/,
    );

    // a choice is saved to the collection as it's made
    api.updateGamesCollection.mockResolvedValue(
      collection({
        folder_map: { dreamcast: '' },
        folders: FOLDERS.map((f) =>
          f.folder === 'dreamcast' ? { ...f, system: null, state: 'skipped', chosen: true } : f,
        ),
      }),
    );
    fireEvent.change(screen.getByLabelText('Console for dreamcast'), { target: { value: '' } });
    await waitFor(() =>
      expect(api.updateGamesCollection).toHaveBeenCalledWith(7, { folder_map: { dreamcast: '' } }),
    );
    // filtering never loses it
    fireEvent.change(screen.getByLabelText('Search folders or consoles'), {
      target: { value: '' },
    });
    expect((screen.getByLabelText('Console for dreamcast') as HTMLSelectElement).value).toBe('');

    // #2772: catalogs checked once per console, missing ones fetched, ready ones can go ahead
    api.fetchGamesCatalogReadiness.mockResolvedValue({
      systems: [
        { system: 'genesis', name: 'Sega Genesis', state: 'missing', titles: 0, synced_at: null },
        { system: 'snes', name: 'Super Nintendo', state: 'ready', titles: 3742, synced_at: 1 },
      ],
    });
    fireEvent.click(screen.getByRole('button', { name: /Continue with 2 consoles/ }));
    expect(await screen.findByText(/3,742 titles/)).toBeTruthy();
    expect(screen.getByText(/they are not artwork or descriptions/)).toBeTruthy();
    api.startGamesDatSync.mockResolvedValue({
      ...job({ kind: 'dat_sync', job_id: 'sync1', title: 'Sync 1 catalog' }),
      systems: [
        { system: 'genesis', status: 'failed', games: null, titles: null, error: 'server down' },
      ],
    });
    api.fetchGamesJob.mockResolvedValue({
      ...job({ kind: 'dat_sync', job_id: 'sync1', state: 'done' }),
      systems: [
        { system: 'genesis', status: 'failed', games: null, titles: null, error: 'server down' },
      ],
    });
    fireEvent.click(screen.getByRole('button', { name: 'Fetch 1 catalog' }));
    await waitFor(() => expect(api.startGamesDatSync).toHaveBeenCalledWith(['genesis'], false));
    expect(await screen.findByText(/failed: server down/)).toBeTruthy();
    expect(await screen.findByRole('button', { name: 'Retry 1 failed' })).toBeTruthy();

    api.indexGamesCollection.mockResolvedValue(job());
    api.fetchGamesJob.mockResolvedValue(job());
    fireEvent.click(screen.getByRole('button', { name: 'Continue with 1 ready console' }));
    // only the folders whose console is ready
    await waitFor(() => expect(api.indexGamesCollection).toHaveBeenCalledWith(7, ['snes']));
    expect(await screen.findByText(/console 2 of 19/)).toBeTruthy();
  });

  it('keeps a durable report after the job, with reasons and a retry for consoles that failed', async () => {
    const done = job({
      state: 'done',
      can_pause: false,
      can_cancel: false,
      progress: { systems: [], counted: true },
      report: {
        root: '/batocera/roms',
        systems: [
          row({}),
          row({
            folder: 'dreamcast',
            system: 'dc',
            state: 'failed',
            error: 'catalog: server down',
            files_done: 0,
            games: null,
            unverified: 0,
            failed: 0,
            reasons: {},
            samples: [],
          }),
        ],
        skipped_folders: [{ folder: 'switch', reason: 'console not supported' }],
        summary: {
          systems: 2,
          systems_done: 1,
          systems_failed: 1,
          files: 120,
          verified: 100,
          new: 90,
          already: 10,
          updated: 0,
          unverified: 15,
          failed: 5,
          playlists: 2,
          games: 98,
          disc_sets: 3,
          skipped_folders: 0,
          unsupported_folders: 1,
          forgotten: 0,
        },
      },
    });
    api.fetchGamesCollections.mockResolvedValue({ collections: [collection({ last_job: done })] });
    api.fetchGamesJob.mockResolvedValue(done);
    api.indexGamesCollection.mockImplementation(() => {
      const again = job({ job_id: 'job2' });
      api.fetchGamesJob.mockResolvedValue(again);
      return Promise.resolve(again);
    });
    renderSetup();
    // the saved collection: no detection needed to come back to it
    expect(await screen.findByText(/3 folders selected · 3 consoles/)).toBeTruthy();
    expect(
      screen.getByText(/124 files · 98 games · 90 new · 10 already in your library/),
    ).toBeTruthy();
    expect(api.detectGamesCollection).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Open' }));
    expect(await screen.findByText('Distinct games')).toBeTruthy();
    expect(screen.getByText('Multi-disc sets')).toBeTruthy();
    expect(
      screen.getByText(/Why 20 file\(s\) weren’t added: Hack 15, Couldn’t be read 5/),
    ).toBeTruthy();
    expect(screen.getByText(/1 folder\(s\) left out \(1 not supported\)/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Retry 1 console that didn’t finish/ }));
    await waitFor(() => expect(api.indexGamesCollection).toHaveBeenCalledWith(7, ['dreamcast']));
    // and it's shown running, not the old report again
    expect(await screen.findByText('Sonic Adventure.chd')).toBeTruthy();
  });

  it('a check that comes back late stays out of the collection you opened meanwhile', async () => {
    const other = collection({ id: 8, name: 'other', root: '/other' });
    api.fetchGamesCollections.mockResolvedValue({ collections: [collection(), other] });
    let answer: (v: unknown) => void = () => {};
    api.detectGamesCollection.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    renderSetup();
    fireEvent.click((await screen.findAllByRole('button', { name: 'Detect changes' }))[0]);
    await waitFor(() => expect(api.detectGamesCollection).toHaveBeenCalledWith(7));
    fireEvent.click(screen.getByRole('button', { name: 'All collections' }));
    expect(await screen.findAllByRole('button', { name: 'Detect changes' })).toHaveLength(2);
    await act(async () => {
      answer({
        collection: collection(),
        available: true,
        access: { exists: true, readable: true, writable: true, read_only: false },
        error: null,
        folders: FOLDERS,
      });
    });
    expect(screen.getAllByRole('button', { name: 'Detect changes' })).toHaveLength(2);
  });

  it('detect changes flags new and gone folders; forget asks first', async () => {
    api.fetchGamesCollections.mockResolvedValue({ collections: [collection()] });
    api.detectGamesCollection.mockResolvedValue({
      collection: collection(),
      available: true,
      access: { exists: true, readable: true, writable: true, read_only: false },
      error: null,
      folders: [
        ...FOLDERS,
        folder({ folder: 'gba', system: 'gba', options: ['gba'], change: 'new' }),
        folder({
          folder: 'psx',
          system: 'psx',
          options: ['psx'],
          change: 'missing',
          content: 'missing',
          files: 0,
        }),
      ],
    });
    renderSetup();
    fireEvent.click(await screen.findByRole('button', { name: 'Detect changes' }));
    await waitFor(() => expect(api.detectGamesCollection).toHaveBeenCalledWith(7));
    // opens on what changed
    expect(await screen.findByText('New')).toBeTruthy();
    expect(screen.getByText('Gone')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Changed/ }).getAttribute('aria-pressed')).toBe(
      'true',
    );
    expect(screen.queryByText('snes')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'All collections' }));
    api.deleteGamesCollection.mockResolvedValue({ deleted: true });
    await act(async () => {
      fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    });
    expect(window.showConfirmDialog).toHaveBeenCalled();
    await waitFor(() => expect(api.deleteGamesCollection).toHaveBeenCalledWith(7));
  });
});
