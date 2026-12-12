/**
 * Two library asks from discord: an artist card says only what you still
 * want (a song you un-hearted is not a gap, GoshDarnedHero coming from
 * Lidarr), and an album can drop the songs left from earlier matches beside
 * its release (Storm's compilation with two of every track number).
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import type { LibraryV2ArtistSummary } from '../-library-v2.types';

import { CollectionMeter, ShowMissingContext } from './library-collection';
import { StrayTracksModal } from './stray-tracks-modal';

const artist = (over: Partial<LibraryV2ArtistSummary>) =>
  ({
    id: 1,
    name: 'A',
    track_count: 5,
    tracks_present: 3,
    tracks_missing: 2,
    ...over,
  }) as LibraryV2ArtistSummary;

describe('the artist card', () => {
  it('shows the songs you still want, and they open the list', () => {
    const show = vi.fn();
    render(
      <ShowMissingContext.Provider value={show}>
        <CollectionMeter artist={artist({ tracks_wanted_missing: 2 })} variant="card" />
      </ShowMissingContext.Provider>,
    );
    expect(screen.queryByText(/3 \/ 5 tracks/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '2 wanted' }));
    expect(show).toHaveBeenCalledOnce();
  });

  it('is quiet when there is nothing you want, gaps or not', () => {
    render(<CollectionMeter artist={artist({ tracks_wanted_missing: 0 })} variant="card" />);
    expect(screen.getByText('✓ Nothing wanted')).toBeInTheDocument();
    expect(screen.queryByText(/missing/)).toBeNull();
  });

  it('the list rows keep the full count', () => {
    render(<CollectionMeter artist={artist({ tracks_wanted_missing: 0 })} variant="row" />);
    expect(screen.getByText('3/5')).toBeInTheDocument();
  });
});

describe('Clean up the tracklist', () => {
  it('lists the leftovers, all ticked, and removes the ticked ones', async () => {
    const posted: unknown[] = [];
    server.use(
      http.get('*/api/library/v2/albums/7/stray-tracks', () =>
        HttpResponse.json({
          success: true,
          tracks: [
            { id: 11, title: 'The Magic Flute', track_number: 1, disc_number: 1 },
            { id: 12, title: 'Suite No. 3', track_number: 2, disc_number: 1 },
          ],
        }),
      ),
      http.post('*/api/library/v2/albums/7/stray-tracks', async ({ request }) => {
        posted.push(await request.json());
        return HttpResponse.json({ success: true, removed: 1, tracks: [] });
      }),
    );
    window.showToast = vi.fn() as never;
    const removed = vi.fn();
    const closed = vi.fn();
    render(
      <StrayTracksModal albumId={7} albumTitle="The 100" onClose={closed} onRemoved={removed} />,
    );
    fireEvent.click(await screen.findByLabelText(/Suite No\. 3/)); // keep this one
    fireEvent.click(screen.getByRole('button', { name: 'Remove 1 song' }));
    await waitFor(() => expect(posted).toEqual([{ track_ids: [11] }]));
    await waitFor(() => expect(removed).toHaveBeenCalledOnce());
    expect(closed).toHaveBeenCalledOnce();
  });

  it('says so when there is nothing to clean up', async () => {
    server.use(
      http.get('*/api/library/v2/albums/8/stray-tracks', () =>
        HttpResponse.json({ success: true, tracks: [] }),
      ),
    );
    render(<StrayTracksModal albumId={8} albumTitle="X" onClose={vi.fn()} onRemoved={vi.fn()} />);
    expect(await screen.findByText(/Nothing to clean up/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Remove/ })).toBeNull();
  });
});
