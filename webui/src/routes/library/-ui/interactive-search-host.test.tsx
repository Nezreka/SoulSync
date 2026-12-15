import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import {
  canSearchDownloadTask,
  LibrarySearchHost,
  openDownloadTaskSearch,
  openRequestPickSearch,
  openWishlistSearch,
  openWrongSongSearch,
} from './interactive-search-host';

vi.mock('./interactive-search', () => ({
  InteractiveSearchModal: ({
    entity,
    downloadTaskId,
    wishlistTrackId,
    requestPick,
    onPicked,
    initialQuery,
  }: {
    entity?: { trackId?: number };
    downloadTaskId?: string;
    wishlistTrackId?: string;
    requestPick?: { profileId: number; trackId: string };
    onPicked?: () => void;
    initialQuery: string;
  }) => (
    <div>
      <span>
        {downloadTaskId
          ? `library search for task ${downloadTaskId}`
          : wishlistTrackId
            ? `library search for wishlist ${wishlistTrackId}`
            : requestPick
              ? `library search for request ${requestPick.profileId}/${requestPick.trackId}`
              : `library search for track ${entity?.trackId}`}
      </span>
      <span>{`label ${initialQuery}`}</span>
      {onPicked ? (
        <button type="button" onClick={onPicked}>
          picked
        </button>
      ) : null}
    </div>
  ),
}));

afterEach(() => {
  cleanup();
});

const wish = { id: 'sp1', track: 'Kernkraft 400', artist: 'Topic', album: 'Kernkraft 400' };

function canGrab(value: boolean) {
  server.use(
    http.get('*/api/library/v2/enabled', () =>
      HttpResponse.json({ success: true, can_grab: value }),
    ),
  );
}

/** #2751: every song search opens the same Interactive Search window; only
 *  what a grab does (the context each opener passes) differs. */
describe('Interactive Search outside the library', () => {
  it('opens the library search for a wish linked to a library track', async () => {
    canGrab(true);
    render(<LibrarySearchHost />);
    await act(() => openWishlistSearch({ ...wish, lib2TrackId: 1726 }));
    await waitFor(() =>
      expect(screen.getByText('library search for track 1726')).toBeInTheDocument(),
    );
  });

  it('gives a profile that may not grab from the library the same window, for the wish', async () => {
    // a household member in the shared library: the library grab answers 403,
    // the wishlist pick only needs download permission (3.6.1)
    canGrab(false);
    render(<LibrarySearchHost />);
    await act(() => openWishlistSearch({ ...wish, lib2TrackId: 1726 }));
    expect(screen.getByText('library search for wishlist sp1')).toBeInTheDocument();
  });

  it('a wish without a library track opens the same window in wishlist mode', async () => {
    render(<LibrarySearchHost />);
    await act(() => openWishlistSearch(wish));
    expect(screen.getByText('library search for wishlist sp1')).toBeInTheDocument();
    expect(screen.getByText('label Topic Kernkraft 400')).toBeInTheDocument();
  });

  it('a failed download opens the library interactive search in task mode to retry in its batch', async () => {
    render(<LibrarySearchHost />);
    const track = { name: 'Lost Forever', artist: 'Sergio' };
    await act(() => openDownloadTaskSearch('t1', track));
    expect(screen.getByText('library search for task t1')).toBeInTheDocument();
  });

  it('wrong song from downloads review opens the library interactive search in wishlist mode', () => {
    render(<LibrarySearchHost />);
    act(() => openWrongSongSearch({ id: 'sp-1', name: 'Dead or Alive', artist: 'Lil Yee' }));
    expect(screen.getByText('library search for wishlist sp-1')).toBeInTheDocument();
  });

  it('a held request opens the same window for the requester, and says when a pick started', () => {
    const onPicked = vi.fn();
    render(<LibrarySearchHost />);
    act(() =>
      openRequestPickSearch({
        profileId: 3,
        trackId: '9',
        name: 'River',
        artist: 'Joni Mitchell',
        onPicked,
      }),
    );
    expect(screen.getByText('library search for request 3/9')).toBeInTheDocument();
    act(() => screen.getByText('picked').click());
    expect(onPicked).toHaveBeenCalledTimes(1);
  });

  it("offers a failed download's search to admins only", () => {
    const shell = (profile: { profileId: number; isAdmin: boolean }) => {
      window.SoulSyncWebShellBridge = {
        getCurrentProfileContext: () => profile,
      } as unknown as typeof window.SoulSyncWebShellBridge;
    };
    shell({ profileId: 4, isAdmin: false });
    expect(canSearchDownloadTask()).toBe(false);
    shell({ profileId: 2, isAdmin: true });
    expect(canSearchDownloadTask()).toBe(true);
    shell({ profileId: 1, isAdmin: false });
    expect(canSearchDownloadTask()).toBe(true);
    delete window.SoulSyncWebShellBridge;
    expect(canSearchDownloadTask()).toBe(true);
  });
});
