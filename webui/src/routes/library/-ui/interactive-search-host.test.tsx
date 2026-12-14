import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { openWishlistInspector } from '@/features/downloads/inspector-modal';
import { HttpResponse, http, server } from '@/test/msw';

import {
  LibrarySearchHost,
  openDownloadTaskSearch,
  openWishlistSearch,
  openWrongSongSearch,
} from './interactive-search-host';

vi.mock('@/features/downloads/inspector-modal', () => ({
  openWishlistInspector: vi.fn(),
}));
vi.mock('./interactive-search', () => ({
  InteractiveSearchModal: ({
    entity,
    downloadTaskId,
    wishlistTrackId,
  }: {
    entity?: { trackId?: number };
    downloadTaskId?: string;
    wishlistTrackId?: string;
  }) => (
    <div>
      {downloadTaskId
        ? `library search for task ${downloadTaskId}`
        : wishlistTrackId
          ? `library search for wishlist ${wishlistTrackId}`
          : `library search for track ${entity?.trackId}`}
    </div>
  ),
}));

afterEach(() => {
  cleanup();
  vi.mocked(openWishlistInspector).mockClear();
});

const wish = { id: 'sp1', track: 'Kernkraft 400', artist: 'Topic', album: 'Kernkraft 400' };

function canGrab(value: boolean) {
  server.use(
    http.get('*/api/library/v2/enabled', () =>
      HttpResponse.json({ success: true, can_grab: value }),
    ),
  );
}

describe('Interactive Search outside the library', () => {
  it('opens the library search for a wish linked to a library track', async () => {
    canGrab(true);
    render(<LibrarySearchHost />);
    await act(() => openWishlistSearch({ ...wish, lib2TrackId: 1726 }));
    await waitFor(() =>
      expect(screen.getByText('library search for track 1726')).toBeInTheDocument(),
    );
    expect(openWishlistInspector).not.toHaveBeenCalled();
  });

  it('gives a profile that may not grab from it the inspector instead', async () => {
    // a household member in the shared library: the library grab answers 403,
    // the inspector only needs download permission (3.6.1)
    canGrab(false);
    render(<LibrarySearchHost />);
    await act(() => openWishlistSearch({ ...wish, lib2TrackId: 1726 }));
    expect(openWishlistInspector).toHaveBeenCalled();
  });

  it('falls back to the candidate inspector for a wish without one', async () => {
    render(<LibrarySearchHost />);
    await act(() => openWishlistSearch(wish));
    expect(openWishlistInspector).toHaveBeenCalledWith({
      id: 'sp1',
      name: 'Kernkraft 400',
      artist: 'Topic',
      album: 'Kernkraft 400',
    });
  });

  it('a failed download opens the library interactive search in task mode to retry in its batch', async () => {
    render(<LibrarySearchHost />);
    const track = { name: 'Lost Forever', artist: 'Sergio' };
    await act(() => openDownloadTaskSearch('t1', track));
    expect(screen.getByText('library search for task t1')).toBeInTheDocument();
    expect(openWishlistInspector).not.toHaveBeenCalled();
  });

  it('wrong song from downloads review opens the library interactive search in wishlist mode', () => {
    render(<LibrarySearchHost />);
    act(() => openWrongSongSearch({ id: 'sp-1', name: 'Dead or Alive', artist: 'Lil Yee' }));
    expect(screen.getByText('library search for wishlist sp-1')).toBeInTheDocument();
    expect(openWishlistInspector).not.toHaveBeenCalled();
  });
});
