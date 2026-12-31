/**
 * songs that aren't in the library, on the pages they were asked for (#2994):
 * an album plays all of its songs in order, an artist lists the releases
 * nobody has here, and both only when this profile plays those.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const file = { format: 'flac' };
const server = vi.hoisted(() => ({ missing: true, listing: 'ready', artist: {} as object }));
const album = {
  id: 9,
  title: 'Blue',
  image_url: null,
  primary_artist: { id: 7, name: 'Joni' },
  tracklist_sync: { status: 'ready' },
  tracks: [
    { id: 2, title: 'All I Want', track_number: 1, file },
    { id: 3, title: 'Carey', track_number: 2, is_missing: true },
    { id: null, title: 'My Old Man', track_number: 3 },
  ],
};
const posted = vi.hoisted(() => vi.fn());
vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (url: string) => ({
      json: async () => {
        if (url.startsWith('library/v2/albums/9')) return { album };
        if (url === 'library/v2/artists/7')
          return { artist: { ...server.artist, listing: { status: server.listing } } };
        if (url === 'library/v2/artists/7/play-queue') return { files: [] };
        if (url === 'player/settings')
          return { success: true, settings: { play_missing_songs: server.missing } };
        return { featured_on: [], similar_albums: [], tracks: [] };
      },
    }),
    post: (url: string, options: unknown) => {
      posted(url, options);
      return { json: async () => ({ success: true }) };
    },
  },
}));
vi.mock('@/platform/shell/my-permissions', async (orig) => ({
  ...(await orig<typeof import('@/platform/shell/my-permissions')>()),
  permOn: () => true,
  usePermOn: () => true,
}));
vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<typeof import('@tanstack/react-router')>()),
  createFileRoute: () => (opts: Record<string, unknown>) => ({
    options: opts,
    useParams: () => ({ artistId: '7', albumId: '9' }),
    useSearch: () => ({}),
  }),
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));
vi.mock('../sections', () => ({ useSections: () => ({ music: true }) }));
// their numbers come from a server this test doesn't have
vi.mock('../ratings/title-rating', () => ({ HeroRating: () => null }));
vi.mock('../ratings/rate-sheet', () => ({ RateButton: () => null }));
vi.mock('../ratings/reviews-section', () => ({ ServerReviews: () => null }));
vi.mock('../comments', () => ({ Comments: () => null }));
const player = vi.hoisted(() => ({ playItems: vi.fn() }));
vi.mock('../playback/use-player', async (orig) => ({
  ...(await orig<typeof import('../playback/use-player')>()),
  playItems: player.playItems,
}));

async function open(page: 'album' | 'artist') {
  const { Route } =
    page === 'album'
      ? await import('../../music/album.$albumId')
      : await import('../../music/artist.$artistId');
  const Page = (Route as unknown as { options: { component: () => React.ReactNode } }).options
    .component;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Page />
    </QueryClientProvider>,
  );
  await screen.findByRole('heading', { level: 1 });
}
const played = () =>
  (player.playItems.mock.calls[0][0] as { title: string; missing?: boolean }[]).map(
    (x) => x.title + (x.missing ? ' (online)' : ''),
  );
const whole = ['All I Want', 'Carey (online)', 'My Old Man (online)'];

beforeEach(() => {
  vi.clearAllMocks();
  server.missing = true;
  server.listing = 'ready';
  server.artist = { id: 7, name: 'Joni', image_url: null };
});

describe("an album's page", () => {
  it('plays the whole album, in order', async () => {
    await open('album');
    await screen.findAllByText('Not in your library');
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    expect(played()).toEqual(whole);
  });

  it('starts at the song that was pressed, and still offers to get it', async () => {
    await open('album');
    fireEvent.click(await screen.findByRole('button', { name: 'Play My Old Man' }));
    expect(played()).toEqual(whole);
    expect(player.playItems.mock.calls[0][1]).toBe(2);
    expect(posted).not.toHaveBeenCalled();
    expect(screen.getAllByRole('button', { name: 'Request' })).toHaveLength(2);
  });

  it('a profile that only plays its library: those songs are asked for, never played', async () => {
    server.missing = false;
    await open('album');
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    expect(played()).toEqual(['All I Want']);
    expect(screen.queryByRole('button', { name: 'Play Carey' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Request Carey' })).toBeTruthy();
  });
});

describe("an artist's page", () => {
  const release = (id: number, title: string, origin: string, year: number) => ({
    id,
    title,
    origin,
    year,
    image_url: null,
    tracks_present: origin === 'library' ? 3 : 0,
  });

  it('lists the releases nobody has here after the ones you do', async () => {
    server.artist = {
      ...server.artist,
      albums: [release(9, 'Blue', 'discography', 1971), release(4, 'Hejira', 'library', 1976)],
    };
    await open('artist');
    const albums = screen.getByRole('region', { name: 'Albums' });
    expect(albums.textContent).toMatch(/Hejira.*Blue/);
    expect(within(albums).getAllByLabelText('Not in your library')).toHaveLength(1);
    expect(screen.getByText('1 album')).toBeTruthy();
  });

  it('plays their newest release when nothing of theirs is here', async () => {
    server.artist = { ...server.artist, albums: [release(9, 'Blue', 'discography', 1971)] };
    await open('artist');
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    await waitFor(() => expect(player.playItems).toHaveBeenCalledOnce());
    expect(played()).toEqual(whole);
  });

  it('says it is still looking, not that there is nothing', async () => {
    server.listing = 'pending';
    await open('artist');
    expect(screen.getByRole('status').textContent).toMatch(/Looking up everything Joni/);
    expect(screen.queryByText('Nothing by this artist on disk yet')).toBeNull();
  });
});
