import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import type { ParsedWishlistTrack, WishlistArtistGroup } from '../../wishlist/-wishlist.types';

import { WishlistList } from '../../wishlist/-ui/wishlist-list';
import { UseFileHost, openWishlistUseFile } from './use-file-host';

// a wishlist row can take a file you already have, the same dialog the
// album page's missing rows use. admins only.

const row: ParsedWishlistTrack = {
  track: 'Punkrocker',
  artist: 'Teddybears',
  album: 'The Crabjoys',
  image: '',
  type: 'album',
  id: 'sp-punk',
  retry: 0,
  failing: false,
  lastTried: '',
  failReason: '',
  upgrade: false,
  currentQuality: '',
  imageFallback: '',
};

const groups: WishlistArtistGroup[] = [
  {
    name: 'Teddybears',
    albums: [{ name: 'The Crabjoys', image: '', imageFallback: '', tracks: [row] }],
    singles: [],
    total: 1,
    failingCount: 0,
  },
];

function inQuery(node: React.ReactNode) {
  return <QueryClientProvider client={createTestQueryClient()}>{node}</QueryClientProvider>;
}

function renderHost() {
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <UseFileHost />
    </QueryClientProvider>,
  );
}

describe('use a file I have from the wishlist', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    window.showToast = vi.fn();
    server.use(
      http.get('/api/library/v2/songs', () => HttpResponse.json({ success: true, songs: [] })),
    );
  });
  afterEach(() => {
    window.SoulSyncWebShellBridge = undefined;
  });

  it('finds the library track behind a row without one and opens the dialog', async () => {
    let asked: unknown = null;
    server.use(
      http.post('/api/library/v2/use-file/wishlist-target', async ({ request }) => {
        asked = await request.json();
        return HttpResponse.json({ success: true, track_id: 90 });
      }),
    );
    renderHost();
    await act(() => openWishlistUseFile(row));
    const dialog = await screen.findByRole('dialog', { name: 'Use a file I have' });
    expect(dialog).toHaveTextContent('On your wishlist');
    expect(dialog).toHaveTextContent('Teddybears · The Crabjoys');
    expect(asked).toEqual({ wishlist_track_id: 'sp-punk' });
  });

  it('is a button on a missing row for an admin, not on an upgrade or for a member', () => {
    const upgrade = { ...row, id: 'up', track: 'Better', upgrade: true };
    const both: WishlistArtistGroup[] = [
      { ...groups[0], albums: [{ ...groups[0].albums[0], tracks: [row, upgrade] }], total: 2 },
    ];
    const { unmount } = render(
      inQuery(
        <WishlistList
          groups={both}
          artistImages={new Map()}
          onRemoveAlbum={() => {}}
          onRemoveTrack={() => {}}
          filterActive
        />,
      ),
    );
    expect(screen.getByRole('button', { name: 'Use a file I have for Punkrocker' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Use a file I have for Better' })).toBeNull();
    unmount();
    window.SoulSyncWebShellBridge = createShellBridge({
      getCurrentProfileContext: vi.fn(() => ({ profileId: 2, isAdmin: false })),
    });
    render(
      inQuery(
        <WishlistList
          groups={groups}
          artistImages={new Map()}
          onRemoveAlbum={() => {}}
          onRemoveTrack={() => {}}
          filterActive
        />,
      ),
    );
    expect(screen.queryByRole('button', { name: /Use a file I have/ })).toBeNull();
  });

  it('opens straight away for a row that names its library track', async () => {
    const target = vi.fn();
    server.use(http.post('/api/library/v2/use-file/wishlist-target', target));
    render(
      inQuery(
        <>
          <UseFileHost />
          <WishlistList
            groups={[
              {
                ...groups[0],
                albums: [{ ...groups[0].albums[0], tracks: [{ ...row, lib2TrackId: 90 }] }],
              },
            ]}
            artistImages={new Map()}
            onRemoveAlbum={() => {}}
            onRemoveTrack={() => {}}
            filterActive
          />
        </>,
      ),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Use a file I have for Punkrocker' }));
    expect(await screen.findByRole('dialog', { name: 'Use a file I have' })).toBeInTheDocument();
    expect(target).not.toHaveBeenCalled();
  });
});
