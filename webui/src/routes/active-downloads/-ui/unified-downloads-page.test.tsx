import { createMemoryHistory } from '@tanstack/react-router';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

function renderRoute(path = '/active-downloads') {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: [path] });
  const router = createAppRouter({ history, queryClient });
  render(<AppRouterProvider router={router} queryClient={queryClient} />);
  return router;
}

function stub() {
  server.use(
    // music view
    http.get('/api/downloads/all', () =>
      HttpResponse.json({ success: true, downloads: [], batches: [] }),
    ),
    http.get('/api/downloads/batch-history', () =>
      HttpResponse.json({ success: true, history: [] }),
    ),
    http.get('/api/verification/config', () =>
      HttpResponse.json({ success: true, acoustid_enabled: true, require_verified: false }),
    ),
    http.get('/api/review-queue/summary', () =>
      HttpResponse.json({ success: true, quarantine: 0, unverified: 0, total: 0 }),
    ),
    // video view
    http.get('/api/video/downloads/active', () => HttpResponse.json({ downloads: [] })),
    http.get('/api/video/downloads/recycle', () => HttpResponse.json({ items: [] })),
    http.get('/api/video/downloads/history', () =>
      HttpResponse.json({
        success: true,
        items: [],
        counts: { total: 0, movie: 0, show: 0, youtube: 0 },
        pagination: { total_pages: 1 },
      }),
    ),
    // games view
    http.get('/api/games/downloads', () =>
      HttpResponse.json({
        downloads: [],
        jobs: [],
        counts: {
          total: 0,
          active: 0,
          queued: 0,
          downloading: 0,
          extracting: 0,
          verifying: 0,
          completed: 0,
          failed: 0,
          hash_failed: 0,
          set_extractions: 0,
          verifications_passed: 0,
          verifications_failed: 0,
        },
      }),
    ),
  );
}

beforeEach(() => {
  window.SoulSyncWebShellBridge = createShellBridge();
  stub();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const switcher = () => screen.getByRole('tablist', { name: 'Downloads media' });
const musicTab = () => screen.getByRole('tab', { name: 'Music' });
const videoTab = () => screen.getByRole('tab', { name: 'Video' });
const gamesTab = () => screen.getByRole('tab', { name: 'Games' });

describe('the video downloads library filter (#2029)', () => {
  const row = (id: number, title: string, lib: string | null) => ({
    id,
    kind: 'movie',
    title,
    status: 'downloading',
    progress: 10,
    video_library_name: lib,
  });

  it('filters by library once two libraries show up', async () => {
    server.use(
      http.get('/api/video/downloads/active', () =>
        HttpResponse.json({
          downloads: [row(1, 'Heat', 'Movies'), row(2, 'Heat 4K', 'Movies 4K'), row(3, 'Up', null)],
        }),
      ),
    );
    renderRoute('/active-downloads?media=video');
    const sel = (await screen.findByRole('combobox', {
      name: "Show one library's downloads",
    })) as HTMLSelectElement;
    expect([...sel.options].map((o) => o.textContent)).toEqual(['All', 'Movies', 'Movies 4K']);
    const titles = () => [...document.querySelectorAll('.dlc-title')].map((t) => t.textContent);
    await waitFor(() => expect(titles()).toContain('Heat'));
    act(() => {
      sel.value = 'Movies 4K';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    });
    await waitFor(() => expect(titles()).toEqual(['Heat 4K']));
  });

  it('has no filter with one library', async () => {
    server.use(
      http.get('/api/video/downloads/active', () =>
        HttpResponse.json({ downloads: [row(1, 'Heat', 'Movies')] }),
      ),
    );
    renderRoute('/active-downloads?media=video');
    await waitFor(() => expect(document.querySelectorAll('.dlc-title')).toHaveLength(1));
    expect(screen.queryByRole('combobox', { name: "Show one library's downloads" })).toBeNull();
  });
});

describe('the unified downloads page', () => {
  it('shows the Music | Video switcher with Music active by default', async () => {
    renderRoute('/active-downloads');
    // the router's beforeLoad is async — wait for the first paint
    await screen.findByRole('tab', { name: 'Music' });
    expect(switcher()).toBeInTheDocument();
    expect(musicTab()).toHaveAttribute('aria-selected', 'true');
    expect(videoTab()).toHaveAttribute('aria-selected', 'false');
    // the music page underneath still renders its own tabs
    await screen.findByRole('tab', { name: /Downloads/ });
  });

  it('lands on the video view for ?media=video', async () => {
    renderRoute('/active-downloads?media=video');
    await screen.findByRole('tab', { name: 'Video' });
    expect(videoTab()).toHaveAttribute('aria-selected', 'true');
    // the video view's header: history button + its own filter pills
    await screen.findByRole('button', { name: /History/ });
    expect(document.querySelector('[data-vdl-root]')).not.toBeNull();
    expect(screen.getByRole('button', { name: 'Completed' })).toBeInTheDocument();
  });

  it('falls back to music for a bogus ?media=', async () => {
    renderRoute('/active-downloads?media=bogus');
    await screen.findByRole('tab', { name: 'Music' });
    expect(musicTab()).toHaveAttribute('aria-selected', 'true');
    await screen.findByRole('tab', { name: /Downloads/ });
  });

  it('switching to Video navigates to ?media=video and shows the video view', async () => {
    const router = renderRoute('/active-downloads');
    await screen.findByRole('tab', { name: /Downloads/ });
    await act(async () => {
      videoTab().click();
    });
    await waitFor(() => {
      expect(router.state.location.search).toMatchObject({ media: 'video' });
    });
    expect(videoTab()).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(document.querySelector('[data-vdl-root]')).not.toBeNull());
  });

  it('switching back to Music drops the param and shows the music view', async () => {
    renderRoute('/active-downloads?media=video');
    await waitFor(() => expect(document.querySelector('[data-vdl-root]')).not.toBeNull());
    await act(async () => {
      musicTab().click();
    });
    expect(musicTab()).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(document.querySelector('[data-vdl-root]')).toBeNull());
    await screen.findByRole('tab', { name: /Downloads/ });
  });

  it('lands on the games view for ?media=games with set extraction and hash verification tabs', async () => {
    server.use(
      http.get('/api/games/downloads', () =>
        HttpResponse.json({
          downloads: [
            {
              id: 10,
              wishlist_id: 1,
              game_id: 1,
              game_name: 'Alpha Quest (USA)',
              system: 'snes',
              system_name: 'Super Nintendo',
              source: 'soulseek',
              release_title: 'Alpha Quest (USA).sfc',
              indexer_name: null,
              size_bytes: 65536,
              is_set_pack: false,
              is_upgrade: false,
              upgrade_reason: null,
              status: 'completed',
              progress: 100,
              speed_bps: 0,
              eta_seconds: null,
              error: null,
              verification_status: 'passed',
              verification_detail: 'DAT hash verified (1 ROM(s) filed)',
              filed_filename: 'Alpha Quest (USA).sfc',
              seeding_status: 'none',
              created_at: '2026-12-12T10:00:00Z',
              completed_at: '2026-12-12T10:01:00Z',
              updated_at: '2026-12-12T10:01:00Z',
            },
          ],
          jobs: [
            {
              id: 1,
              download_id: 10,
              game_id: 1,
              game_name: 'Alpha Quest (USA)',
              system: 'snes',
              job_type: 'set_extraction',
              source: 'torrent',
              title: 'No-Intro SNES Complete Set',
              status: 'completed',
              detail: 'Extracted 1 wanted ROM(s)',
              stats: { inspected: 120, wanted_extracted: 1, unwanted_skipped: 119 },
              created_at: '2026-12-12T10:00:00Z',
              updated_at: '2026-12-12T10:00:00Z',
            },
            {
              id: 2,
              download_id: 10,
              game_id: 1,
              game_name: 'Alpha Quest (USA)',
              system: 'snes',
              job_type: 'hash_verification',
              source: 'soulseek',
              title: 'Alpha Quest (USA).sfc',
              status: 'passed',
              detail: 'hash verified against the DAT',
              stats: { sha1: 'abc123' },
              created_at: '2026-12-12T10:01:00Z',
              updated_at: '2026-12-12T10:01:00Z',
            },
            {
              id: 3,
              download_id: 11,
              game_id: 2,
              game_name: 'Beta Saga (Europe)',
              system: 'snes',
              job_type: 'hash_verification',
              source: 'torrent',
              title: 'Beta Saga [b1].sfc',
              status: 'failed',
              detail: 'bad_dump: filename carries a bad-dump marker',
              stats: { classification: 'bad_dump' },
              created_at: '2026-12-12T10:02:00Z',
              updated_at: '2026-12-12T10:02:00Z',
            },
          ],
          counts: {
            total: 1,
            active: 0,
            queued: 0,
            downloading: 0,
            extracting: 0,
            verifying: 0,
            completed: 1,
            failed: 0,
            hash_failed: 0,
            set_extractions: 1,
            verifications_passed: 1,
            verifications_failed: 1,
          },
        }),
      ),
    );
    renderRoute('/active-downloads?media=games');
    await screen.findByRole('tab', { name: 'Games' });
    expect(gamesTab()).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(document.querySelector('[data-gdl-root]')).not.toBeNull());
    expect(await screen.findByText('Alpha Quest (USA)')).toBeInTheDocument();
    // Switch to Set Extractions job tab
    await act(async () => {
      screen.getByRole('tab', { name: /Set Extractions/ }).click();
    });
    expect(await screen.findByText('No-Intro SNES Complete Set')).toBeInTheDocument();
    // Switch to Hash Verification job tab (passed / failed)
    await act(async () => {
      screen.getByRole('tab', { name: /Hash Verification/ }).click();
    });
    expect(await screen.findByText('Beta Saga [b1].sfc')).toBeInTheDocument();
    expect(document.querySelector('[data-gdl-job="2"] [data-slot="badge"]')?.textContent).toBe(
      'Passed',
    );
    expect(document.querySelector('[data-gdl-job="3"] [data-slot="badge"]')?.textContent).toBe(
      'Failed',
    );
  });
});
