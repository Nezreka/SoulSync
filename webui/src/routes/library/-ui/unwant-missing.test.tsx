import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { AlbumOverflowMenu, LibraryV2CanWriteContext } from './library-v2-page';

const album = { id: 12, title: 'Ctrl' } as React.ComponentProps<typeof AlbumOverflowMenu>['album'];

function renderMenu() {
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <LibraryV2CanWriteContext.Provider value>
        <AlbumOverflowMenu album={album} />
      </LibraryV2CanWriteContext.Provider>
    </QueryClientProvider>,
  );
}

let toast: ReturnType<typeof vi.fn>;
let confirm: ReturnType<typeof vi.fn>;
beforeEach(() => {
  toast = vi.fn();
  confirm = vi.fn(async () => true);
  window.showToast = toast as typeof window.showToast;
  window.showConfirmDialog = confirm as unknown as typeof window.showConfirmDialog;
});
afterEach(() => {
  delete (window as { showToast?: unknown }).showToast;
  delete (window as { showConfirmDialog?: unknown }).showConfirmDialog;
});

describe('Stop wanting the missing songs (#2594)', () => {
  it('asks first, then takes the album’s missing songs off the Wishlist', async () => {
    let calls = 0;
    server.use(
      http.post('/api/library/v2/albums/12/unwant-missing', () => {
        calls += 1;
        return HttpResponse.json({ success: true, unwanted: 2 });
      }),
    );
    renderMenu();
    fireEvent.click(screen.getByTitle('More actions'));
    fireEvent.click(screen.getByRole('button', { name: 'Stop wanting the missing songs…' }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith('2 songs no longer wanted.', 'success'));
    expect(calls).toBe(1);
    expect(String(confirm.mock.calls[0][0].message)).toContain(
      "Your files and the artist's Watchlist don't change",
    );
  });

  it('does nothing when the confirm is cancelled', async () => {
    confirm.mockResolvedValueOnce(false);
    let calls = 0;
    server.use(
      http.post('/api/library/v2/albums/12/unwant-missing', () => {
        calls += 1;
        return HttpResponse.json({ success: true, unwanted: 0 });
      }),
    );
    renderMenu();
    fireEvent.click(screen.getByTitle('More actions'));
    fireEvent.click(screen.getByRole('button', { name: 'Stop wanting the missing songs…' }));
    await waitFor(() => expect(confirm).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 50));
    expect(calls).toBe(0);
  });
});
