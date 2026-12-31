/** the player's search finds the games this profile owns */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const empty = (k: string) => ({ queryKey: ['t', k], queryFn: async () => null });
vi.mock('../-player.api', () => ({
  albumsQuery: () => empty('albums'),
  artistsQuery: () => empty('artists'),
  booksQuery: () => empty('books'),
  guideChannelsQuery: () => empty('guide'),
  playerGamesCatalogQuery: () => ({
    queryKey: ['t', 'games'],
    queryFn: async () => ({
      games: [
        {
          id: 11028,
          name: 'Super Mario 64 (USA)',
          system: 'n64',
          system_name: 'Nintendo 64',
          genres: ['Platform'],
          year: 1996,
          developer: 'Nintendo',
          publisher: 'Nintendo',
          boxart_path: null,
          cover_url: null,
        },
      ],
    }),
  }),
  playerSettingsQuery: () => empty('settings'),
  playlistsQuery: () => empty('playlists'),
  podcastSubsQuery: () => empty('pods'),
  songsQuery: () => empty('songs'),
  studioCollectionsQuery: () => empty('collections'),
  tmdbSearchQuery: () => empty('tmdb'),
  videoCatalogQuery: () => empty('cat'),
  youtubeHomeQuery: () => empty('yt'),
}));
vi.mock('../-lib/live', async (orig) => ({
  ...(await orig<typeof import('../-lib/live')>()),
  fetchLiveChannels: async () => [],
}));
vi.mock('../-lib/video-playlists', async (orig) => ({
  ...(await orig<typeof import('../-lib/video-playlists')>()),
  fetchVideoPlaylists: async () => [],
}));
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  useRouterState: () => '/player',
  Link: ({ to, children, ...rest }: { to: string; children: React.ReactNode }) => (
    <a href={to} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock('./sections', async (orig) => ({
  ...(await orig<typeof import('./sections')>()),
  useSections: () => ({
    music: true,
    movies: true,
    tv: false,
    video: true,
    podcasts: false,
    audiobooks: false,
    games: true,
    isAdmin: false,
  }),
}));
vi.mock('./playback/use-player', () => ({ playItems: vi.fn() }));

async function mount() {
  const { Search } = await import('./search');
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Search />
    </QueryClientProvider>,
  );
  return screen.getByRole('combobox');
}

import { waitFor } from '@testing-library/react';

describe('the player search', () => {
  it('finds games', async () => {
    const box = await mount();
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: 'mario' } });
    await waitFor(() => expect(screen.getByText('Super Mario 64 (USA)')).toBeTruthy(), {
      timeout: 3000,
    });
  });
});
