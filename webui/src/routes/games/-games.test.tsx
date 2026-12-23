import { createMemoryHistory } from '@tanstack/react-router';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { GamesConnectionsView, gamesSettingsStore } from '@/features/settings/tabs/games-settings';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import type { GamesDashboard, GamesDetail, GamesSetup } from './-games.types';

import * as gamesApi from './-games.api';

function renderGamesRoute(initialEntries = ['/games']) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries });
  const router = createAppRouter({ history, queryClient });

  return {
    history,
    ...render(<AppRouterProvider router={router} queryClient={queryClient} />),
  };
}

const readySetup: GamesSetup = {
  ready: true,
  missing: [],
  configured: { igdb: true, screenscraper: true },
  credentials: {
    igdb_client_id: true,
    igdb_client_secret: true,
    screenscraper_user: true,
    screenscraper_password: true,
    screenscraper_dev_id: false,
    screenscraper_dev_password: false,
  },
  folders: { library_folder: '/roms', bios_folder: null, dat_folder: null },
  dat: {
    available: true,
    systems: [{ code: 'snes', name: 'Super Nintendo', games: 3, roms: 4 }],
  },
};

const unreadySetup: GamesSetup = {
  ...readySetup,
  ready: false,
  missing: ['IGDB client secret', 'ScreenScraper username'],
  configured: { igdb: false, screenscraper: false },
  credentials: { ...readySetup.credentials, igdb_client_secret: false, screenscraper_user: false },
  folders: { library_folder: null, bios_folder: null, dat_folder: null },
};

const dashboard: GamesDashboard = {
  systems: [
    {
      code: 'snes',
      name: 'Super Nintendo',
      dat_source: 'no-intro',
      games: 3,
      roms: 4,
      owned_games: 1,
      partial_games: 1,
      completeness: 1 / 3,
    },
  ],
  totals: { games: 3, owned_games: 1, partial_games: 1, roms: 4, completeness: 1 / 3 },
  recently_imported: [
    {
      id: 1,
      rom_id: 1,
      size: 4194304,
      imported_at: '2026-12-12T10:00:00Z',
      rom_name: 'Chrono Trigger (USA).sfc',
      game_id: 1,
      game_name: 'Chrono Trigger',
      system: 'snes',
    },
  ],
};

/** what this profile may do is asked of the page around the app */
function asAdmin() {
  vi.stubGlobal('getCurrentProfileContext', () => ({ profileId: 1, isAdmin: true }));
}

function mockReadyApis() {
  vi.spyOn(gamesApi, 'fetchGamesSetup').mockResolvedValue(readySetup);
  vi.spyOn(gamesApi, 'fetchGamesDashboard').mockResolvedValue(dashboard);
}

describe('games routes', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('shows the finish-setup screen with the missing pieces named', async () => {
    vi.spyOn(gamesApi, 'fetchGamesSetup').mockResolvedValue(unreadySetup);

    renderGamesRoute();

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Finish setting up Games' })).toBeInTheDocument();
    });
    expect(screen.getByText('IGDB credentials')).toBeInTheDocument();
    expect(screen.getByText('ScreenScraper account')).toBeInTheDocument();
    // DATs are always available — the checklist says so
    expect(screen.getByText(/Included with SoulSync/)).toBeInTheDocument();
    // Points straight into SoulSync's shared /settings page (no duplicate settings form)
    const link = screen.getByRole('link', { name: 'Open Games Settings' });
    expect(link.getAttribute('href')).toContain('/settings');
    expect(link.getAttribute('href')).toContain('media=games');
  });

  it('renders the dashboard with per-system completeness and recent imports', async () => {
    mockReadyApis();

    renderGamesRoute();

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Games' })).toBeInTheDocument();
      expect(screen.getByText('33%')).toBeInTheDocument();
    });
    // the system row, and the console chip on the recent import
    expect(screen.getAllByText('Super Nintendo')).toHaveLength(2);
    expect(screen.getByText(/1 of 3 games owned/)).toBeInTheDocument();
    expect(screen.getByText(/1 partial/)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText('Chrono Trigger')).toBeInTheDocument();
    });
  });

  it('the board leads with your systems, folds the empty ones, and groups recent imports', async () => {
    vi.spyOn(gamesApi, 'fetchGamesSetup').mockResolvedValue(readySetup);
    vi.spyOn(gamesApi, 'fetchGamesDashboard').mockResolvedValue({
      ...dashboard,
      systems: [
        ...dashboard.systems,
        ...['nes', 'n64', 'gba'].map((code) => ({
          code,
          name: `Empty ${code}`,
          dat_source: 'no-intro',
          games: 10,
          roms: 10,
          owned_games: 0,
          partial_games: 0,
          completeness: 0,
        })),
      ],
      recently_imported: [
        {
          ...dashboard.recently_imported[0],
          game_name: 'Resident Evil 4',
          system: 'gc',
          discs: 2,
          versions: 1,
          boxart_url: null,
        },
        {
          ...dashboard.recently_imported[0],
          id: 2,
          game_id: 2,
          game_name: 'Legend of Zelda, The',
          system: 'nes',
          discs: 1,
          versions: 4,
          boxart_url: '/api/games/art/abc',
        },
      ],
      continue_playing: [
        {
          game_id: 3,
          game_name: 'Sims 2, The (USA)',
          system: 'ps2',
          last_played_at: '2026-12-16',
          has_instant_resume: false,
          has_sram: true,
          boxart_url: null,
        },
      ],
    });

    const { container } = renderGamesRoute();

    await waitFor(() => {
      expect(screen.getByText(/1 of 3 games owned/)).toBeInTheDocument();
    });
    // the systems with nothing yet wait behind one line
    expect(screen.queryByText('Empty n64')).not.toBeInTheDocument();
    const toggle = screen.getByRole('button', { name: /3 more systems with nothing yet/ });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(screen.getByText('Empty n64')).toBeInTheDocument();
    expect(screen.getByText('1 of 4 in your collection')).toBeInTheDocument();

    // one card per game, its discs and versions on the art
    expect(screen.getByText('2 discs')).toBeInTheDocument();
    expect(screen.getByText('+3 versions')).toBeInTheDocument();
    // no art: the console's logo, never a lone letter
    const sims = screen.getByText('Sims 2, The (USA)').closest('.vcw-card')!;
    expect(sims.querySelector('[data-art="console"]')).not.toBeNull();
    const zelda = screen.getByText('Legend of Zelda, The').closest('.vcw-card')!;
    expect(zelda.querySelector('[data-art="image"] img')?.getAttribute('src')).toContain(
      '/api/games/art/abc',
    );
    expect(container.querySelector('.vcw-art-fallback')).toBeNull();
  });

  it('a child route under unfinished setup shows the setup screen, not the page', async () => {
    vi.spyOn(gamesApi, 'fetchGamesSetup').mockResolvedValue(unreadySetup);

    renderGamesRoute(['/games/library/2']);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Finish setting up Games' })).toBeInTheDocument();
    });
  });

  it('the import page defaults to matching across installed systems', async () => {
    mockReadyApis();
    const importSpy = vi.spyOn(gamesApi, 'importGamesFolder').mockResolvedValue({
      system: 'snes',
      library_folder: '/roms',
      imported: [],
      already_present: [],
      skipped: [],
      failed: [],
      counts: { imported: 0, already_present: 0, skipped: 0, failed: 0 },
    });

    vi.spyOn(gamesApi, 'fetchGamesJobs').mockResolvedValue({ jobs: [] });
    window.localStorage.removeItem('games.import.mode');

    renderGamesRoute(['/games/import']);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Import' })).toBeInTheDocument();
    });
    // #2768: the two ways in come first; organizing new games is one of them
    expect(screen.queryByLabelText('System')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Organize new games into my library/ }));
    const select = screen.getByLabelText('System') as HTMLSelectElement;
    expect(Array.from(select.options).map((option) => option.textContent)).toContain(
      'Auto-detect system',
    );
    expect(select.value).toBe('auto');

    fireEvent.change(screen.getByPlaceholderText('/path/to/roms'), {
      target: { value: '/roms-loose' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Import' }));
    await waitFor(() => {
      expect(importSpy).toHaveBeenCalledWith('/roms-loose', 'auto');
    });
  });

  it('shows the detected console and only imports a suggested copy after approval', async () => {
    mockReadyApis();
    vi.spyOn(gamesApi, 'fetchGamesJobs').mockResolvedValue({ jobs: [] });
    vi.spyOn(gamesApi, 'fetchGamesUnverifiedFiles').mockResolvedValue({ items: [], count: 0 });
    vi.spyOn(gamesApi, 'scanGamesImportFolder').mockResolvedValue({
      system: 'auto',
      library_folder_configured: true,
      counts: {
        total: 1,
        verified: 0,
        already_owned: 0,
        unknown: 1,
        hack: 0,
        translation: 0,
        trained: 0,
        bad_dump: 0,
      },
      items: [
        {
          status: 'unknown',
          raw_status: 'unknown',
          game_id: 19,
          game_name: 'Fable',
          filename: 'Fable.iso',
          entry: 'Fable.iso',
          relative_path: 'incoming/Fable.iso',
          sha1: 'a'.repeat(40),
          crc32: null,
          size: 123,
          reason: 'Likely match.',
          header_stripped: false,
          system: 'xbox',
          compatible_systems: ['xbox'],
          rom_name: null,
          region: null,
          revision: null,
        },
      ],
    });
    const accept = vi.spyOn(gamesApi, 'importReviewedGame').mockResolvedValue({
      name: 'Fable',
      moved: false,
      unchecked: true,
    });
    window.localStorage.setItem('games.import.mode', 'organize');
    renderGamesRoute(['/games/import']);
    fireEvent.change(await screen.findByPlaceholderText('/path/to/roms'), {
      target: { value: '/incoming' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Preview scan' }));
    expect(await screen.findByText('Fable')).toBeInTheDocument();
    expect(screen.getByText('Microsoft Xbox')).toBeInTheDocument();
    expect(accept).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Change match' }));
    expect(screen.getByLabelText('Match console')).toHaveValue('xbox');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.click(screen.getByRole('button', { name: 'Import as unverified' }));
    await waitFor(() =>
      expect(accept).toHaveBeenCalledWith('/incoming', 'auto', {
        relative_path: 'incoming/Fable.iso',
        sha1: 'a'.repeat(40),
        game_id: 19,
      }),
    );
    window.localStorage.removeItem('games.import.mode');
  });

  it('saves a credential exactly as typed — whitespace and all', async () => {
    gamesSettingsStore.reset();
    const saveSpy = vi.spyOn(gamesSettingsStore, 'save').mockResolvedValue(true);
    vi.spyOn(gamesSettingsStore, 'load').mockImplementation(async () => {
      return;
    });
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(readySetup), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    render(<GamesConnectionsView open />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Save Games connections' })).toBeInTheDocument();
    });
    // L4: a password's surrounding whitespace can be significant; the
    // form must not trim it away on save.
    fireEvent.change(screen.getByLabelText('Client secret'), {
      target: { value: '  padded secret  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save Games connections' }));
    await waitFor(() => {
      expect(saveSpy).toHaveBeenCalledWith(
        expect.objectContaining({ igdb_client_secret: '  padded secret  ' }),
      );
    });
  });

  it('offers a clear action for a stored credential, and the save sends ""', async () => {
    gamesSettingsStore.reset();
    const saveSpy = vi.spyOn(gamesSettingsStore, 'save').mockResolvedValue(true);
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/games/setup')) {
        return Promise.resolve(
          new Response(JSON.stringify(readySetup), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ cores: [], systems: [] }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    });

    render(<GamesConnectionsView open />);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Clear saved Client secret' })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Clear saved Client secret' }));
    expect(screen.getByText('Will be cleared on save')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save Games connections' }));
    await waitFor(() => {
      expect(saveSpy).toHaveBeenCalledWith(expect.objectContaining({ igdb_client_secret: '' }));
    });
  });

  it('renders the library with owned, partial and missing badges', async () => {
    mockReadyApis();
    vi.spyOn(gamesApi, 'fetchGamesLibrary').mockResolvedValue({
      items: [
        {
          id: 1,
          system_id: 1,
          system: 'snes',
          name: 'Chrono Trigger',
          region: 'USA',
          revision: null,
          rom_count: 1,
          roms_owned: 1,
          roms_total: 1,
          owned: true,
          enrichment_state: 'enriched',
          boxart_url: null,
        },
        {
          id: 2,
          system_id: 1,
          system: 'snes',
          name: 'Tales of Phantasia',
          region: 'Japan',
          revision: null,
          rom_count: 2,
          roms_owned: 1,
          roms_total: 2,
          owned: false,
          enrichment_state: 'pending',
          boxart_url: null,
        },
        {
          id: 3,
          system_id: 1,
          system: 'snes',
          name: 'Star Fox 2',
          region: 'USA',
          revision: null,
          rom_count: 1,
          roms_owned: 0,
          roms_total: 1,
          owned: false,
          enrichment_state: 'pending',
          boxart_url: null,
        },
      ],
      total: 3,
      page: 1,
      per_page: 48,
      pages: 1,
    });

    renderGamesRoute(['/games/library']);

    await waitFor(() => {
      expect(screen.getByText('Chrono Trigger')).toBeInTheDocument();
    });
    // 'Owned'/'Missing' also label the filter pills — the badges double them
    expect(screen.getAllByText('Owned').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('1 of 2 roms')).toBeInTheDocument();
    expect(screen.getAllByText('Missing').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByPlaceholderText('Search the catalog…')).toBeInTheDocument();
  });

  it('renders the detail page with per-rom status and a re-enrich action', async () => {
    mockReadyApis();
    const detail: GamesDetail = {
      id: 2,
      system_id: 1,
      system: 'snes',
      name: 'Tales of Phantasia',
      region: 'Japan',
      revision: null,
      rom_count: 2,
      roms_owned: 1,
      roms_total: 2,
      owned: false,
      enrichment_state: 'enriched',
      boxart_url: null,
      metadata: {
        igdb_id: 762,
        name: 'Tales of Phantasia',
        slug: 'tales-of-phantasia',
        summary: 'A role-playing game.',
        genres: '["Role-playing (RPG)"]',
        release_date: '1995-12-15',
        developer: 'Wolf Team',
        publisher: 'Namco',
        rating: 82,
        max_players_offline: 1,
        max_players_online: null,
        coop: 0,
        splitscreen: 0,
        cover_url: null,
        enrichment_state: 'enriched',
        enrichment_error: null,
        enriched_at: '2026-12-12T10:00:00Z',
      },
      art: [],
      roms: [
        {
          id: 1,
          game_id: 2,
          name: 'Tales of Phantasia (Japan) (Disc 1).sfc',
          size: 100,
          crc32: null,
          md5: null,
          sha1: null,
          owned: true,
          owned_file: {
            id: 1,
            rom_id: 1,
            filename: 'Tales of Phantasia (Japan) (Disc 1).sfc',
            size: 100,
            sha1: null,
            imported_at: '2026-12-12T10:00:00Z',
          },
        },
        {
          id: 2,
          game_id: 2,
          name: 'Tales of Phantasia (Japan) (Disc 2).sfc',
          size: 100,
          crc32: null,
          md5: null,
          sha1: null,
          owned: false,
          owned_file: null,
        },
      ],
    };
    vi.spyOn(gamesApi, 'fetchGameDetail').mockResolvedValue(detail);

    renderGamesRoute(['/games/library/2']);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Tales of Phantasia' })).toBeInTheDocument();
    });
    expect(screen.getByText('1 of 2 roms')).toBeInTheDocument();
    expect(screen.getByText('Wolf Team')).toBeInTheDocument();
    expect(screen.getByText('Role-playing (RPG)')).toBeInTheDocument();
    expect(screen.getByText('1 player')).toBeInTheDocument();
    // the rom's name AND its filed-as filename (the payload carries the
    // filename, never the absolute path)
    expect(screen.getAllByText('Tales of Phantasia (Japan) (Disc 1).sfc')).toHaveLength(2);
    expect(screen.getByText('Owned')).toBeInTheDocument();
    expect(screen.getByText('Missing')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Re-enrich' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add to wishlist' })).toBeInTheDocument();
  });

  it('renders the wishlist page with status, upgrades, search now, and search all', async () => {
    mockReadyApis();
    vi.spyOn(gamesApi, 'fetchGamesWishlist').mockResolvedValue({
      items: [
        {
          id: 5,
          game_id: 2,
          game_name: 'Chrono Trigger (USA)',
          system: 'snes',
          system_name: 'Super Nintendo',
          region: 'USA',
          revision: null,
          region_preference: 'USA,World',
          effective_regions: ['USA', 'World'],
          monitored: true,
          upgrade_policy: 'verified_and_chd',
          upgrade_reason: 'loose_to_verified',
          status: 'wanted',
          owned: false,
          roms_owned: 0,
          roms_total: 1,
          unverified_count: 1,
          active_download: false,
          last_searched_at: null,
          last_result: null,
          added_at: '2026-12-12T10:00:00Z',
          updated_at: '2026-12-12T10:00:00Z',
          boxart_url: null,
        },
      ],
      counts: {
        total: 1,
        monitored: 1,
        wanted: 1,
        searching: 0,
        downloading: 0,
        fulfilled: 0,
        not_found: 0,
        paused: 0,
      },
    });
    const searchSpy = vi.spyOn(gamesApi, 'searchGamesWishlistItem').mockResolvedValue({
      outcome: 'grabbed',
      download: null,
      item: null,
    });
    const searchAllSpy = vi.spyOn(gamesApi, 'searchAllGamesWishlist').mockResolvedValue({
      started: true,
    });

    renderGamesRoute(['/games/wishlist']);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Wishlist' })).toBeInTheDocument();
    });
    expect(await screen.findByText('Chrono Trigger (USA)')).toBeInTheDocument();
    expect(screen.getByText('Upgrade: Loose → Verified')).toBeInTheDocument();
    expect(screen.getByText(/Region order: USA → World/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Search now' }));
    await waitFor(() => {
      expect(searchSpy).toHaveBeenCalledWith(5);
    });

    fireEvent.click(screen.getByRole('button', { name: 'Search all missing' }));
    await waitFor(() => {
      expect(searchAllSpy).toHaveBeenCalledWith(undefined);
    });
  });

  it('a wishlist that could not be read says so, not that it is empty', async () => {
    mockReadyApis();
    vi.spyOn(gamesApi, 'fetchGamesWishlist').mockRejectedValue(new Error('The database is busy.'));
    renderGamesRoute(['/games/wishlist']);
    expect(await screen.findByText('The database is busy.')).toBeInTheDocument();
    expect(screen.queryByText('Your Games Wishlist is empty')).not.toBeInTheDocument();
  });

  it('adds a missing game to the wishlist from the detail page', async () => {
    mockReadyApis();
    asAdmin();
    const detail: GamesDetail = {
      id: 3,
      system_id: 1,
      system: 'snes',
      name: 'EarthBound (USA)',
      region: 'USA',
      revision: null,
      rom_count: 1,
      roms_owned: 0,
      roms_total: 1,
      owned: false,
      wishlisted: false,
      wishlist_id: null,
      enrichment_state: 'pending',
      boxart_url: null,
      metadata: null,
      art: [],
      roms: [
        {
          id: 9,
          game_id: 3,
          name: 'EarthBound (USA).sfc',
          size: 3145728,
          crc32: null,
          md5: null,
          sha1: null,
          owned: false,
          owned_file: null,
        },
      ],
    };
    vi.spyOn(gamesApi, 'fetchGameDetail').mockResolvedValue(detail);
    const addSpy = vi.spyOn(gamesApi, 'addGameToWishlist').mockResolvedValue({
      item: {
        id: 7,
        game_id: 3,
        game_name: 'EarthBound (USA)',
        system: 'snes',
        system_name: 'Super Nintendo',
        region: 'USA',
        revision: null,
        region_preference: null,
        effective_regions: ['USA'],
        monitored: true,
        upgrade_policy: 'verified_and_chd',
        upgrade_reason: null,
        status: 'wanted',
        owned: false,
        roms_owned: 0,
        roms_total: 1,
        unverified_count: 0,
        active_download: false,
        last_searched_at: null,
        last_result: null,
        added_at: '2026-12-12T10:00:00Z',
        updated_at: '2026-12-12T10:00:00Z',
        boxart_url: null,
      },
    });

    renderGamesRoute(['/games/library/3']);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Add to wishlist' })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add to wishlist' }));
    await waitFor(() => {
      expect(addSpy).toHaveBeenCalledWith({ game_id: 3, search_now: false });
    });
  });

  it('renders the watchlist page with watches and scan action', async () => {
    mockReadyApis();
    vi.spyOn(gamesApi, 'fetchGamesWatchlist').mockResolvedValue({
      items: [
        {
          id: 1,
          kind: 'series',
          target: 'Chrono',
          system_code: 'snes',
          game_id: null,
          region_preference: 'USA',
          auto_wishlist: true,
          last_matched_at: null,
          last_match_count: 2,
          config: null,
          has_custom_config: false,
          created_at: '2026-12-12T10:00:00Z',
        },
      ],
    });
    renderGamesRoute(['/games/watchlist']);
    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: 'Watchlist' })).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
    expect(await screen.findByText('Chrono')).toBeInTheDocument();
  });

  it('renders the tools page with library audit, LRPS2 spike, and client capability matrix', async () => {
    mockReadyApis();
    vi.spyOn(gamesApi, 'fetchGamesAudit').mockResolvedValue({
      systems: [
        {
          code: 'snes',
          name: 'Super Nintendo',
          total_games: 3,
          owned_games: 1,
          partial_games: 0,
          missing_games: 2,
        },
      ],
    });
    const check = vi.spyOn(gamesApi, 'gamesFileCheck').mockResolvedValue({
      status: 'done',
      done: 1,
      total: 1,
      result: {
        healthy: false,
        hash_drift: [{ game_id: 1, game_name: 'Chrono', system: 'snes', rom_name: 'Chrono.sfc' }],
        hash_drift_count: 1,
        missing_on_disk: [],
        missing_on_disk_count: 0,
        unreadable: [],
        unreadable_count: 0,
      },
    });
    vi.spyOn(gamesApi, 'fetchGamesDuplicates').mockResolvedValue({
      groups: [],
      duplicate_count: 0,
    });
    vi.spyOn(gamesApi, 'fetchGames1G1R').mockResolvedValue({
      system: 'snes',
      total_input: 3,
      kept_count: 2,
      collapsed_count: 1,
      kept: [],
      collapsed: [],
    });
    vi.spyOn(gamesApi, 'fetchGamesLrps2Spike').mockResolvedValue({
      viable: false,
      host_capable: false,
      single_host_only: true,
      checks: [{ id: 'arch', label: 'x86-64', passed: true, detail: 'x86_64' }],
      verdict: 'PS2 deferred on this host',
    });
    vi.spyOn(gamesApi, 'fetchGamesClients').mockResolvedValue({
      clients: [
        {
          client_kind: 'desktop',
          label: 'Desktop Player (Web)',
          play: true,
          watch: true,
          manage: true,
          play_transport: 'webrtc',
          watch_transport: 'll-hls',
          input_methods: ['gamepad_api'],
          haptics: 'vibrationActuator',
          tv_game_mode_hint: false,
          exclusion_reason: null,
        },
        {
          client_kind: 'roku',
          label: 'Roku',
          play: false,
          watch: true,
          manage: true,
          play_transport: null,
          watch_transport: 'hls',
          input_methods: [],
          haptics: null,
          tv_game_mode_hint: false,
          exclusion_reason: 'Watch and manage only',
        },
      ],
    });

    asAdmin();
    renderGamesRoute(['/games/tools']);
    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: 'Tools' })).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
    expect(await screen.findByText('What each device can do')).toBeInTheDocument();
    expect(screen.getByText('Roku')).toBeInTheDocument();
    // what went bad is named, not only counted
    expect(await screen.findByText('Chrono.sfc')).toBeInTheDocument();
    check.mockResolvedValue({ status: 'running', done: 40, total: 900 });
    fireEvent.click(screen.getByRole('button', { name: 'Check files' }));
    expect(await screen.findByText('40 of 900 games')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await waitFor(() => expect(check).toHaveBeenLastCalledWith('delete'));
  });

  it('renders the desktop play page with telemetry HUD and IGDB-gated co-op', async () => {
    mockReadyApis();
    vi.spyOn(gamesApi, 'fetchProfileNames').mockResolvedValue(new Map([[1, 'Kids']]));
    vi.spyOn(gamesApi, 'fetchGameSession').mockResolvedValue({
      session: {
        id: 'sess-1',
        game_id: 1,
        game_name: 'Chrono Trigger (USA)',
        system_code: 'snes',
        system_name: 'Super Nintendo',
        core_id: 'bsnes',
        core_version_hash: 'abc',
        host_profile_id: 1,
        host_client_kind: 'desktop',
        state: 'playing',
        handoff_state: 'HOST_DRIVING',
        handoff_epoch: 1,
        driver_profile_id: 1,
        preflight_profile_id: null,
        active_disc_index: 0,
        disc_count: 1,
        run_ahead_active: 2,
        cpu_cost_pct: 24,
        gpu_encode_pct: 8,
        bitrate_kbps: 18000,
        slots: {
          '1': { profile_id: 1, client_kind: 'desktop', local: true, connected_at: '' },
          '2': { profile_id: 1, client_kind: 'android_tv', local: false, connected_at: '' },
        },
        viewers: [],
        viewer_count: 0,
        telemetry: { rtt_ms: 6, decode_ms: 4, jitter_ms: 0.5, packet_loss_pct: 0 },
        max_players: 2,
        coop_available: true,
        encode: null,
        hls_url: '/api/games/sessions/sess-1/hls/index.m3u8',
        insurance_checkpoints: [],
        boxart_url: null,
        started_at: '2026-12-12T10:00:00Z',
      },
      quick_actions: [{ id: 'ask_help', label: 'Ask for help' }],
    });
    vi.spyOn(gamesApi, 'fetchGameChat').mockResolvedValue({
      messages: [],
      quick_actions: [{ id: 'ask_help', label: 'Ask for help' }],
    });

    renderGamesRoute(['/games/play/sess-1']);
    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: 'Chrono Trigger (USA)' })).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
    expect(document.querySelector('[data-games-telemetry-hud]')).toBeNull(); // until asked for
    fireEvent.click(screen.getByRole('button', { name: 'Stats' }));
    expect(document.querySelector('[data-games-telemetry-hud]')).not.toBeNull();
    expect(screen.getByText('Up to 2P co-op')).toBeInTheDocument();
    // two kids on one profile are two players, and nothing's in the server's words
    expect(await screen.findByText('P1: Kids')).toBeInTheDocument();
    expect(screen.getByText('P2: Kids 2')).toBeInTheDocument();
    expect(screen.getByText('You have the controller')).toBeInTheDocument();
  });

  it.each([
    ["someone else's game", 7, 'button', 'Request control'],
    // it can't be asked for: it moves to this screen
    ["your own profile's game on another screen", 1, 'link', 'Play it here'],
  ])('renders the spectator watch page with handoff and co-op: %s', async (_, me, role, name) => {
    mockReadyApis();
    const watchSession = {
      id: 'sess-1',
      game_id: 1,
      game_name: 'Chrono Trigger (USA)',
      system_code: 'snes',
      system_name: 'Super Nintendo',
      core_id: 'bsnes',
      core_version_hash: 'abc',
      host_profile_id: 1,
      host_client_kind: 'desktop',
      state: 'playing',
      handoff_state: 'HOST_DRIVING',
      handoff_epoch: 1,
      driver_profile_id: 1,
      preflight_profile_id: null,
      active_disc_index: 0,
      disc_count: 1,
      run_ahead_active: 2,
      cpu_cost_pct: 24,
      gpu_encode_pct: 8,
      bitrate_kbps: 18000,
      slots: { '1': { profile_id: 1, client_kind: 'desktop', local: true, connected_at: '' } },
      viewers: [],
      viewer_count: 1,
      telemetry: { rtt_ms: 6, decode_ms: 4, jitter_ms: 0.5, packet_loss_pct: 0 },
      max_players: 2,
      coop_available: true,
      encode: null,
      hls_url: '/api/games/sessions/sess-1/hls/index.m3u8',
      insurance_checkpoints: [],
      boxart_url: null,
      started_at: '2026-12-12T10:00:00Z',
    };
    vi.spyOn(gamesApi, 'joinGameWatch').mockResolvedValue({
      session: watchSession,
      hls_url: '/api/games/sessions/sess-1/hls/index.m3u8',
      can_request_control: true,
      can_join_coop: true,
    });
    vi.spyOn(gamesApi, 'fetchWatchedSession').mockResolvedValue({
      current_profile_id: me,
      session: watchSession,
      quick_actions: [{ id: 'ask_help', label: 'Ask for help' }],
    });
    vi.spyOn(gamesApi, 'fetchGameChat').mockResolvedValue({
      messages: [],
      quick_actions: [{ id: 'ask_help', label: 'Ask for help' }],
    });

    renderGamesRoute(['/games/watch/sess-1']);
    await waitFor(
      () => {
        expect(
          screen.getByRole('heading', { name: 'Watching: Chrono Trigger (USA)' }),
        ).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
    expect(screen.getByRole(role, { name })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Join Co-op' })).toBeInTheDocument();
    expect(screen.queryAllByText(/^(Request control|Play it here)$/)).toHaveLength(1);
  });

  it('renders pure console logo links on Search and opens the dedicated Console Hub page', async () => {
    mockReadyApis();
    vi.spyOn(gamesApi, 'fetchGameConsoleHub').mockResolvedValue({
      console: {
        code: 'snes',
        spec_code: 'snes',
        name: 'Super Nintendo Entertainment System',
        short_name: 'Super Nintendo',
        manufacturer: 'Nintendo',
        release_year: 1990,
        generation: '4th Gen · 16-bit',
        media_type: 'Cartridge',
        tagline: 'Mode 7 and 16-bit RPG mastery.',
        dat_source: 'no-intro',
        allows_set_extraction: true,
        extensions: ['.sfc', '.smc'],
      },
      stats: {
        catalog_games: 3,
        owned_games: 1,
        partial_games: 0,
        roms: 4,
        completeness: 0.3333,
        wishlisted_count: 1,
        dat_loaded: true,
      },
      owned_items: [],
      catalog_items: [],
      games: [
        {
          igdb_id: 1001,
          name: 'Chrono Trigger',
          slug: 'chrono-trigger',
          summary: 'Time-traveling RPG classic.',
          genres: ['Role-playing (RPG)'],
          release_date: '1995-03-11',
          developer: 'Square',
          publisher: 'Square',
          rating: 97,
          age_rating: 'E',
          max_players_offline: 1,
          max_players_online: null,
          coop: false,
          splitscreen: false,
          cover_url: null,
          systems: [{ code: 'snes', label: 'SNES' }],
          catalog_game_id: 1,
          catalog_system: 'snes',
          owned: false,
          roms_owned: 0,
          roms_total: 1,
          wishlisted: false,
          wishlist_id: null,
        },
      ],
      genres: [{ name: 'Role-playing (RPG)', count: 1 }],
      igdb_configured: true,
      igdb_error: null,
      cores: [
        {
          core_id: 'bsnes',
          display_name: 'bsnes (Accurate SNES)',
          systems: ['snes'],
          tier: 'tier1',
          license: 'GPL-3.0',
          osi_approved: true,
          arch_floor: 'any',
          arch_supported: true,
          supports_run_ahead: true,
          default_run_ahead_frames: 2,
          notes: '',
          status: 'missing',
          version_hash: null,
          serialization_verified: false,
          installed_at: null,
        },
      ],
      bios: {
        system: 'snes',
        system_name: 'Super Nintendo Entertainment System',
        subfolder: null,
        status: 'not_required',
        ready: true,
        files: [],
      },
    });

    const { unmount } = renderGamesRoute(['/games/search']);
    await waitFor(() => {
      expect(screen.getByRole('link', { name: 'Super Nintendo' })).toBeInTheDocument();
    });
    expect(screen.getByRole('link', { name: 'Super Nintendo' }).getAttribute('href')).toBe(
      '/games/snes',
    );
    // every console is on the grid: the PS3 and both Xboxes too, each with its own logo
    for (const [label, code] of [
      ['PlayStation 3', 'ps3'],
      ['Xbox', 'xbox'],
      ['Xbox 360', 'xbox360'],
      ['PSP', 'psp'],
    ]) {
      const tile = screen.getByRole('link', { name: label });
      expect(tile.getAttribute('href')).toBe(`/games/${code}`);
      expect(tile.querySelector('img')?.getAttribute('src')).toContain(`/consoles/${code}.svg`);
    }
    unmount();

    renderGamesRoute(['/games/snes']);
    await waitFor(() => {
      expect(screen.getByText('Mode 7 and 16-bit RPG mastery.')).toBeInTheDocument();
    });
    expect(screen.getByText('Chrono Trigger')).toBeInTheDocument();
    expect(screen.getByText('bsnes (Accurate SNES)')).toBeInTheDocument();
    expect(screen.getByText('33%')).toBeInTheDocument();
  });

  it('renders flagship Game Title page with ratings gauge, media theater, series rail, and distinct Wishlist vs Follow actions', async () => {
    mockReadyApis();
    vi.spyOn(gamesApi, 'fetchGameTitleDetail').mockResolvedValue({
      source: 'igdb',
      title_id: 'igdb-1001',
      catalog_game_id: null,
      igdb_id: 1001,
      system: 'snes',
      system_label: 'SNES',
      name: 'Chrono Trigger',
      alternative_names: ['クロノ・トリガー'],
      region: null,
      revision: null,
      owned: false,
      roms_owned: 0,
      roms_total: 0,
      wishlisted: false,
      wishlist_id: null,
      wishlist_status: null,
      upgrade_reason: null,
      enrichment_state: 'igdb_live',
      boxart_url: 'https://images.igdb.com/cover.jpg',
      cover_url: 'https://images.igdb.com/cover.jpg',
      backdrop_url: 'https://images.igdb.com/backdrop.jpg',
      artworks: ['https://images.igdb.com/art1.jpg'],
      summary: 'A legendary time-traveling RPG across eras.',
      storyline: 'Crono meets Marle at the Millennial Fair.',
      genres: ['Role-playing (RPG)'],
      themes: ['Fantasy', 'Science fiction'],
      game_modes: ['Single player'],
      perspectives: ['Bird view / Isometric'],
      keywords: ['time travel', 'turn-based'],
      engines: [],
      franchises: ['Chrono'],
      collection_name: 'Chrono',
      collection_games: [
        {
          igdb_id: 1001,
          name: 'Chrono Trigger',
          system: 'snes',
          system_label: 'SNES',
          cover_url: null,
          release_date: '1995-03-11',
          rating: 97,
        },
        {
          igdb_id: 1002,
          name: 'Chrono Cross',
          system: 'psx',
          system_label: 'PS1',
          cover_url: null,
          release_date: '1999-11-18',
          rating: 89,
        },
      ],
      regional_releases: [
        { region: 'Japan', date: 'Mar 11, 1995', platform: 'SNES' },
        { region: 'North America', date: 'Aug 11, 1995', platform: 'SNES' },
      ],
      websites: [{ label: 'Wikipedia', url: 'https://en.wikipedia.org/wiki/Chrono_Trigger' }],
      release_date: '1995-03-11',
      developer: 'Square',
      publisher: 'Square',
      rating: 96,
      user_rating_count: 1400,
      critic_rating: 95,
      critic_rating_count: 24,
      total_rating: 96,
      rating_count: 1424,
      age_rating: 'E',
      max_players_offline: 1,
      max_players_online: null,
      coop: false,
      splitscreen: false,
      systems: [
        { code: 'snes', label: 'SNES' },
        { code: 'nds', label: 'DS' },
      ],
      screenshots: [
        {
          url: 'https://images.igdb.com/shot1.jpg',
          thumb_url: 'https://images.igdb.com/shot1.jpg',
        },
      ],
      videos: [{ name: 'Launch Trailer', youtube_id: 'abc123' }],
      similar_games: [],
      art: [],
      roms: [],
      metadata: null,
      cores: [
        {
          core_id: 'bsnes',
          display_name: 'bsnes (Accurate SNES)',
          systems: ['snes'],
          tier: 'tier1',
          license: 'GPL-3.0',
          osi_approved: true,
          arch_floor: 'any',
          arch_supported: true,
          supports_run_ahead: true,
          default_run_ahead_frames: 2,
          notes: '',
          status: 'installed',
          version_hash: 'deadbeef',
          serialization_verified: true,
          installed_at: '2026-12-12T00:00:00Z',
        },
      ],
      bios: {
        system: 'snes',
        system_name: 'Super Nintendo',
        subfolder: null,
        status: 'not_required',
        ready: true,
        files: [],
      },
      play_override: null,
      dat_source: 'no-intro',
      allows_set_extraction: true,
      extensions: ['.sfc', '.smc'],
    });

    renderGamesRoute(['/games/snes/igdb-1001']);
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Chrono Trigger' })).toBeInTheDocument();
    });
    expect(screen.getByText('クロノ・トリガー')).toBeInTheDocument();
    expect(screen.getByText('Media & Trailers')).toBeInTheDocument();
    expect(screen.getByText('Chrono Cross')).toBeInTheDocument();
    expect(screen.getByText('Play Readiness')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '+ Wishlist' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Watchlist Chrono' })).toBeInTheDocument();
  });
});
