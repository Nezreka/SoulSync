/**
 * #2548: a scrolled list holds hundreds of artists, so "Select shown" can
 * pick hundreds. from LARGE_SELECTION on, adding to the Watchlist or locking
 * asks first, the way removing always did.
 */
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import type { LibraryV2ArtistSummary } from '../-library-v2.types';

vi.mock('@/platform/shell/bridge', async (original) => ({
  ...(await original<typeof import('@/platform/shell/bridge')>()),
  getShellProfileContext: () => ({ isAdmin: true }),
}));

import {
  ArtistBulkBar,
  dismissBulkRun,
  LARGE_SELECTION,
  type ArtistSelection,
} from './library-bulk';

afterEach(() => {
  dismissBulkRun();
  Reflect.deleteProperty(window, 'showToast');
  Reflect.deleteProperty(window, 'showConfirmDialog');
});

function bar(count: number) {
  const ids = Array.from({ length: count }, (_, i) => i + 1);
  const selection: ArtistSelection = {
    selected: new Set(ids),
    toggle: vi.fn(),
    setMany: vi.fn(),
    clear: vi.fn(),
  };
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <ArtistBulkBar
        selection={selection}
        pageArtists={ids.map((id) => ({ id, name: `A${id}` })) as LibraryV2ArtistSummary[]}
        totalMatching={count}
        filters={{ q: '', sort: 'name', monitored: 'all' } as never}
        canWrite
        canWish
        canWatch
        canSearch
      />
    </QueryClientProvider>,
  );
}

describe('#2548: a big selection asks first', () => {
  it('Lock on a big selection asks, and a no locks nothing', async () => {
    const posted: unknown[] = [];
    server.use(
      http.post('*/api/library/v2/locks', async ({ request }) => {
        posted.push(await request.json());
        return HttpResponse.json({ success: true, updated: LARGE_SELECTION });
      }),
    );
    const confirm = vi.fn(async () => false);
    window.showConfirmDialog = confirm as never;
    bar(LARGE_SELECTION);
    fireEvent.click(screen.getByRole('button', { name: 'Lock' }));
    await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ message: expect.stringContaining(`${LARGE_SELECTION} artists`) }),
    );
    await new Promise((r) => setTimeout(r, 30));
    expect(posted).toEqual([]);
  });

  it('Add to Watchlist on a big selection asks first', async () => {
    const confirm = vi.fn(async () => false);
    window.showConfirmDialog = confirm as never;
    bar(LARGE_SELECTION);
    fireEvent.click(screen.getByRole('button', { name: 'Add to Watchlist' }));
    await waitFor(() =>
      expect(confirm).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Add to Watchlist',
          message: expect.stringContaining(`Add ${LARGE_SELECTION} artists`),
        }),
      ),
    );
  });

  it('a small selection locks straight away', async () => {
    const posted: unknown[] = [];
    server.use(
      http.post('*/api/library/v2/locks', async ({ request }) => {
        posted.push(await request.json());
        return HttpResponse.json({ success: true, updated: 3 });
      }),
    );
    const confirm = vi.fn(async () => true);
    window.showConfirmDialog = confirm as never;
    window.showToast = vi.fn() as never;
    bar(3);
    fireEvent.click(screen.getByRole('button', { name: 'Lock' }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(confirm).not.toHaveBeenCalled();
  });
});
