import type { ReactNode } from 'react';

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import type { LibrarySearch, LibrarySong } from '../-library-v2.songs';

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<typeof import('@tanstack/react-router')>()),
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children?: ReactNode }) => <a href="#x">{children}</a>,
}));

import { LibrarySongList } from './library-songs';

const song = (n: number): LibrarySong =>
  ({
    id: n,
    track_id: n,
    file_ids: [n * 10],
    title: `Song ${n}`,
    artist_name: 'Someone',
    artist_id: 1,
    album_id: n,
    album_title: 'LP',
    album_thumb_url: null,
    year: 2021,
    track_number: n,
    disc_number: 1,
    duration: 157000,
    bitrate: 900,
    format: 'FLAC',
    file_path: `/m/${n}.flac`,
    play_count: 0,
    copies: 1,
  }) as LibrarySong;

const SEARCH = { q: '', letter: 'all', dupes: false, quality: '' } as unknown as LibrarySearch;

/**
 * #2548: the songs list keeps a window of pages, so rows above the screen
 * come and go. a shift range must still run from the song you ticked, not
 * from whatever now sits at its old position.
 */
describe('#2548: shift ranges in a moving window', () => {
  it('runs from the song ticked even after the rows above it drop off', () => {
    server.use(
      http.get('*/api/library/v2/ui-preferences', () => HttpResponse.json({ success: true })),
    );
    const client = createTestQueryClient();
    const list = (songs: LibrarySong[]) => (
      <QueryClientProvider client={client}>
        <LibrarySongList songs={songs} isAdmin onChanged={() => {}} search={SEARCH} />
      </QueryClientProvider>
    );
    const all = Array.from({ length: 21 }, (_, i) => song(i + 1));
    const { rerender } = render(list(all));
    fireEvent.click(screen.getByLabelText('Select Song 5'));
    expect(screen.getByText('1 selected')).toBeTruthy();
    // the window drops its top page: every row moves up by 3
    rerender(list(all.slice(3)));
    fireEvent.click(screen.getByLabelText('Select Song 10'), { shiftKey: true });
    // songs 5 to 10, not 8 to 10 plus 5
    expect(screen.getByText('6 selected')).toBeTruthy();
  });
});
/**
 * follow-up to #2788: a search lists wishlisted and enriched tracks with no
 * file. a shift range or "Select shown" must never take one: the bulk delete
 * that follows acts on whatever is selected.
 */
describe('unowned search hits stay out of a selection', () => {
  it('skips them in a shift range and in Select shown', () => {
    server.use(
      http.get('*/api/library/v2/ui-preferences', () => HttpResponse.json({ success: true })),
    );
    const client = createTestQueryClient();
    const unowned = (n: number) =>
      ({ ...song(n), file_path: '', file_ids: [], format: '', copies: 0 }) as LibrarySong;
    const songs = [song(1), unowned(2), unowned(3), song(4)];
    render(
      <QueryClientProvider client={client}>
        <LibrarySongList songs={songs} isAdmin onChanged={() => {}} search={SEARCH} />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByLabelText('Select Song 1'));
    fireEvent.click(screen.getByLabelText('Select Song 4'), { shiftKey: true });
    expect(screen.getByText('2 selected')).toBeTruthy();
    fireEvent.click(screen.getByText('Deselect shown'));
    fireEvent.click(screen.getByLabelText('Select Song 1'));
    fireEvent.click(screen.getByText('Select shown'));
    expect(screen.getByText('2 selected')).toBeTruthy();
  });
});
