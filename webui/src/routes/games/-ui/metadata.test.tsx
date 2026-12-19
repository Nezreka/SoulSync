import type { ReactNode } from 'react';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  fetchMetaOverview: vi.fn(),
  discoverGamelists: vi.fn(),
  startMetaPreview: vi.fn(),
  fetchMetaJob: vi.fn(),
  fetchMetaRows: vi.fn(),
  cancelMetaJob: vi.fn(),
  applyMetaPreview: vi.fn(),
  startFillGaps: vi.fn(),
  saveMetaPriority: vi.fn(),
  fetchGameFields: vi.fn(),
  saveGameField: vi.fn(),
  lockGameFields: vi.fn(),
  saveRommConfig: vi.fn(),
  testRomm: vi.fn(),
  fetchRommPlatforms: vi.fn(),
  verifyMedia: vi.fn(),
  saveMediaRemaps: vi.fn(),
}));
vi.mock('./metadata.api', async (orig) => ({
  ...(await orig<typeof import('./metadata.api')>()),
  ...api,
}));
vi.mock('../-games.api', () => ({
  fetchGamesDashboard: vi.fn().mockResolvedValue({ systems: [{ code: 'snes', name: 'SNES' }] }),
}));

import { MetadataFieldsPanel } from './metadata-fields-panel';
import { GamesMetadataPage } from './metadata-page';

function wrap(children: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const OVERVIEW = {
  deferred: null,
  jobs: [],
  gaps: { owned: 120, needs_online: 30, complete: 90 },
  priority: ['gamelist', 'romm', 'online'],
  media: {
    total: 5,
    by_status: { ok: 4, offline: 1 },
    by_kind: {},
    roots: [{ id: 'roms', path: '/mnt/roms', reachable: false }],
  },
  remaps: [],
  romm: {
    url: '',
    username: '',
    has_password: false,
    has_token: false,
    library_path: '',
    resources_path: '',
    platform_map: {},
  },
};

const SUMMARY = {
  source: 'gamelist',
  entries: 6,
  counts: {
    matched: 2,
    duplicate: 1,
    ambiguous: 0,
    not_in_library: 1,
    missing_path: 1,
    inaccessible: 1,
    unsupported_system: 0,
  },
  systems: [{ folder: 'snes', system: 'snes', entries: 6, error: null }],
  fields: { summary: { fill: 2 } },
  media: { boxart: { add: 1, unresolved: 1 } },
  media_status: { ok: 5, missing: 1 },
  unresolved_media: 1,
  conflicts: 1,
  needs_online: 1,
  complete: 1,
};

const ROW = {
  key: 'snes:alpha.sfc',
  folder: 'snes',
  system: 'snes',
  path: 'Alpha.sfc',
  title: 'Alpha',
  status: 'matched',
  how: 'path',
  game_id: 7,
  game_name: 'Alpha Quest (USA)',
  duplicate_of: null,
  candidates: [],
  fields: {
    name: { action: 'keep_locked', incoming: 'Alpha', current: 'My Alpha', current_source: 'user' },
    summary: { action: 'fill', incoming: 'd', current: null, current_source: null },
  },
  media: {
    boxart: { action: 'add', status: 'ok' },
    video: { action: 'unresolved', status: 'missing' },
  },
  needs_online: ['genres'],
};

describe('bringing in existing metadata (#2776-#2781)', () => {
  it('previews a gamelist collection, shows the counts and imports with an explicit override', async () => {
    api.fetchMetaOverview.mockResolvedValue(OVERVIEW);
    api.saveMediaRemaps.mockResolvedValue(OVERVIEW.media);
    api.startMetaPreview.mockResolvedValue({ job_id: 'p1', status: 'running' });
    api.fetchMetaJob.mockImplementation((id: string) =>
      Promise.resolve(
        id === 'p1'
          ? {
              job_id: 'p1',
              kind: 'preview',
              status: 'done',
              phase: 'Done',
              processed: 6,
              total: 6,
              elapsed_s: 1,
              error: null,
              result: SUMMARY,
            }
          : {
              job_id: 'a1',
              kind: 'apply',
              status: 'done',
              phase: 'Done',
              processed: 2,
              total: 2,
              elapsed_s: 1,
              error: null,
              result: {
                mode: 'import_only',
                games: 2,
                fields_written: 3,
                media_added: 1,
                overridden: 1,
                errors: [],
              },
            },
      ),
    );
    api.fetchMetaRows.mockResolvedValue({ total: 1, offset: 0, limit: 50, rows: [ROW] });
    api.applyMetaPreview.mockResolvedValue({ job_id: 'a1', status: 'running' });

    render(wrap(<GamesMetadataPage />));
    expect(await screen.findByText(/30/)).toBeTruthy();
    expect(screen.getByText('offline')).toBeTruthy();

    fireEvent.change(screen.getByPlaceholderText('/mnt/batocera'), {
      target: { value: '/mnt/bato' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await waitFor(() =>
      expect(api.startMetaPreview).toHaveBeenCalledWith(
        expect.objectContaining({ source: 'gamelist', layout: 'batocera', root: '/mnt/bato' }),
      ),
    );
    expect(await screen.findByText('Matched to your games')).toBeTruthy();
    expect(await screen.findByText('Alpha Quest (USA)')).toBeTruthy();
    expect(screen.getByText(/Video \(missing\)/)).toBeTruthy();

    // the locked title is kept unless ticked
    const conflict = screen.getByText(/keep “My Alpha”/).closest('label') as HTMLElement;
    fireEvent.click(conflict.querySelector('[role="checkbox"]') as HTMLElement);
    fireEvent.click(screen.getByRole('button', { name: /Import only/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Start' }));
    await waitFor(() =>
      expect(api.applyMetaPreview).toHaveBeenCalledWith(
        'p1',
        expect.objectContaining({
          mode: 'import_only',
          overrides: ['7:name'],
          media_mode: 'reference',
          replace: true,
        }),
      ),
    );
    expect(await screen.findByText(/2 games updated/)).toBeTruthy();
  });

  it('tests a RomM connection without echoing the password back', async () => {
    api.fetchMetaOverview.mockResolvedValue(OVERVIEW);
    api.testRomm.mockResolvedValue({ ok: false, error: 'RomM refused the credentials' });
    render(wrap(<GamesMetadataPage />));
    fireEvent.click(await screen.findByRole('button', { name: /RomM/ }));
    fireEvent.change(screen.getByPlaceholderText('http://romm.lan:8080'), {
      target: { value: 'http://romm' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Test connection' }));
    expect(await screen.findByText('RomM refused the credentials')).toBeTruthy();
    expect(api.testRomm).toHaveBeenCalledWith(expect.objectContaining({ url: 'http://romm' }));
  });
});

describe('the metadata page when the server says no', () => {
  it('says the overview failed instead of showing nothing', async () => {
    api.fetchMetaOverview.mockRejectedValue(new Error('games database could not be opened'));
    render(wrap(<GamesMetadataPage />));
    expect(await screen.findByText(/games database could not be opened/)).toBeTruthy();
  });

  it('stops following a job the server lost in a restart', async () => {
    api.fetchMetaOverview.mockResolvedValue(OVERVIEW);
    api.saveMediaRemaps.mockResolvedValue(OVERVIEW.media);
    api.startMetaPreview.mockResolvedValue({ job_id: 'gone', status: 'running' });
    api.fetchMetaJob.mockResolvedValue({
      job_id: 'gone',
      kind: 'preview',
      source: '',
      status: 'lost',
      phase: 'Lost',
      processed: 0,
      total: null,
      elapsed_s: 0,
      error: 'SoulSync restarted and this job is gone. Run it again.',
      result: null,
    });
    render(wrap(<GamesMetadataPage />));
    fireEvent.change(await screen.findByPlaceholderText('/mnt/batocera'), {
      target: { value: '/mnt/bato' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText(/this job is gone/)).toBeTruthy();
    const calls = api.fetchMetaJob.mock.calls.length;
    await new Promise((r) => setTimeout(r, 1500));
    expect(api.fetchMetaJob.mock.calls.length).toBe(calls);
    expect(screen.getByRole('button', { name: 'Preview' })).not.toHaveProperty('disabled', true);
  });
});

describe('a game’s fields and locks (#2780)', () => {
  it('shows each source and locks a field', async () => {
    const fields = {
      game_id: 7,
      fields: [
        { field: 'name', kind: 'field', value: 'Alpha', source: 'gamelist', locked: false },
        { field: 'genres', kind: 'field', value: '["Platform"]', source: 'igdb', locked: true },
        {
          field: 'art:boxart',
          kind: 'art',
          value: '/api/games/media/abc',
          source: 'gamelist',
          locked: false,
          status: 'ok',
          in_place: true,
        },
      ],
    };
    api.fetchGameFields.mockResolvedValue(fields);
    api.saveGameField.mockResolvedValue(fields);
    render(wrap(<MetadataFieldsPanel gameId={7} />));
    expect(await screen.findByText('Platform')).toBeTruthy();
    expect(screen.getAllByText('Gamelist').length).toBe(2);
    expect(screen.getByText('in place')).toBeTruthy();
    fireEvent.click(screen.getByRole('switch', { name: 'Lock Title' }));
    await waitFor(() =>
      expect(api.saveGameField).toHaveBeenCalledWith(7, { field: 'name', lock: true }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Edit Title' }));
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Mine' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(api.saveGameField).toHaveBeenCalledWith(7, { field: 'name', value: 'Mine' }),
    );
  });
});
