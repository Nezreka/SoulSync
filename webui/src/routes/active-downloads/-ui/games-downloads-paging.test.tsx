import { createMemoryHistory } from '@tanstack/react-router';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

// 120 verified rows and 30 active ones on the server: the page must never
// ask for (or render) them all, and every count is the server's
const ACTIVE = 30;
const DONE = 120;

function row(id: number, status: string) {
  return {
    id,
    wishlist_id: null,
    game_id: id,
    game_name: `Game ${id}`,
    system: 'snes',
    system_name: 'Super Nintendo',
    source: 'torrent',
    release_title: `Game ${id} SNES`,
    indexer_name: null,
    size_bytes: 65536,
    is_set_pack: false,
    is_upgrade: false,
    upgrade_reason: null,
    status,
    progress: status === 'completed' ? 100 : 10,
    speed_bps: 0,
    eta_seconds: null,
    error: null,
    verification_status: status === 'completed' ? 'passed' : 'pending',
    verification_detail: null,
    filed_filename: null,
    seeding_status: 'none',
    created_at: '2026-12-12T10:00:00Z',
    completed_at: status === 'completed' ? '2026-12-12T10:01:00Z' : null,
    updated_at: '2026-12-12T10:01:00Z',
  };
}

const asked: URLSearchParams[] = [];

function stub() {
  asked.length = 0;
  server.use(
    http.get('/api/games/downloads', ({ request }) => {
      const q = new URL(request.url).searchParams;
      asked.push(q);
      const status = q.get('status');
      const all = [
        ...Array.from({ length: ACTIVE }, (_, i) => row(i + 1, 'downloading')),
        ...Array.from({ length: DONE }, (_, i) => row(ACTIVE + i + 1, 'completed')),
      ];
      const pool =
        status === 'active'
          ? all.filter((r) => r.status === 'downloading')
          : status
            ? all.filter((r) => r.status === status)
            : all;
      const limit = Number(q.get('limit') ?? 200);
      const offset = Number(q.get('offset') ?? 0);
      return HttpResponse.json({
        downloads: pool.slice(offset, offset + limit),
        jobs: [],
        counts: {
          total: ACTIVE + DONE,
          active: ACTIVE,
          queued: 0,
          downloading: ACTIVE,
          extracting: 0,
          verifying: 0,
          completed: DONE,
          failed: 0,
          hash_failed: 0,
          set_extractions: 0,
          verifications_passed: 0,
          verifications_failed: 0,
        },
        totals: { downloads: pool.length, jobs: {} },
        guard: {
          paused: false,
          reason: null,
          paused_at: null,
          limit: 10,
          window_min: 60,
          recent_grabs: 0,
        },
        wishes: [],
      });
    }),
    http.get('/api/games/downloads/blocklist', () => HttpResponse.json({ releases: [] })),
  );
}

function renderGames() {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: ['/active-downloads?media=games'] });
  const router = createAppRouter({ history, queryClient });
  render(<AppRouterProvider router={router} queryClient={queryClient} />);
}

const rows = () => document.querySelectorAll('[data-gdl-root] .dlc-list > *').length;

beforeEach(() => {
  window.SoulSyncWebShellBridge = createShellBridge();
  stub();
});

afterEach(() => {
  cleanup();
});

describe('games downloads paging', () => {
  it('pages history on the server with real totals, and folds the active list', async () => {
    renderGames();
    await screen.findByText('1–50 of 150 downloads');
    expect(rows()).toBe(50);
    expect(asked.at(-1)?.get('limit')).toBe('50');
    // chip counts are the server's, not the 50 rows on screen
    expect(document.querySelector('[data-filter="completed"] b')?.textContent).toBe('120');
    expect(document.querySelector('[data-filter="all"] b')?.textContent).toBe('150');

    // fireEvent, not act(): act waits out the 3s live refetch over and over
    fireEvent.click(screen.getByText('Older'));
    await screen.findByText('51–100 of 150 downloads');
    await waitFor(() => expect(document.querySelector('[data-gdl-row="51"]')).not.toBeNull());
    expect(asked.at(-1)?.get('offset')).toBe('50');
    expect(document.querySelector('[data-gdl-row="1"]')).toBeNull();

    // Verified asks the server for completed rows, from page one
    fireEvent.click(document.querySelector('[data-filter="completed"]') as HTMLButtonElement);
    await screen.findByText('1–50 of 120 downloads');
    expect(asked.at(-1)?.get('status')).toBe('completed');
    expect(asked.at(-1)?.get('offset')).toBeNull();

    // Active: the first 25, then everything on "Show all"
    fireEvent.click(document.querySelector('[data-filter="active"]') as HTMLButtonElement);
    await waitFor(() => expect(asked.at(-1)?.get('status')).toBe('active'));
    await waitFor(() => expect(rows()).toBe(25));
    expect(document.querySelector('[data-gdl-pager]')).toBeNull();
    fireEvent.click(screen.getByText('Show all 30 active'));
    await waitFor(() => expect(rows()).toBe(30));
    expect(asked.at(-1)?.get('limit')).toBe('500');
  }, 30_000);
});
