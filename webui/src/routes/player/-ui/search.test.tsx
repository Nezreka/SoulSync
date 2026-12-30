/**
 * the player's search before and around results: focusing it offers the
 * profile's own sections (and recent searches), Cancel leaves it, and a
 * search with nothing found says so.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const empty = (k: string) => ({ queryKey: ['t', k], queryFn: async () => null });
vi.mock('../-player.api', () => ({
  albumsQuery: () => empty('albums'),
  artistsQuery: () => empty('artists'),
  booksQuery: () => empty('books'),
  guideChannelsQuery: () => empty('guide'),
  playerGamesCatalogQuery: () => empty('games'),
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
    games: false,
    isAdmin: false,
  }),
}));
vi.mock('./playback/use-player', () => ({ playItems: vi.fn() }));
const pressed = vi.fn();
vi.mock('./plugins/action-sheet', () => ({ pressPlugin: (...a: unknown[]) => pressed(...a) }));
let plugins: { id: string; search: boolean }[] = [];
const found = vi.fn();
vi.mock('../-lib/plugins', async (orig) => ({
  ...(await orig<typeof import('../-lib/plugins')>()),
  useMyPlugins: () => plugins,
  pluginSearchQuery: (words: string) => ({
    queryKey: ['t', 'plugins', words],
    queryFn: () => found(words),
  }),
}));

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

describe('the player search', () => {
  it("focusing it offers this profile's own sections, nothing it can't open", async () => {
    const box = await mount();
    fireEvent.focus(box);
    expect(screen.getByRole('link', { name: /Movies/ })).toBeTruthy();
    expect(screen.getByRole('link', { name: /Music/ })).toBeTruthy();
    expect(screen.queryByRole('link', { name: /Podcasts/ })).toBeNull();
    expect(screen.queryByRole('link', { name: /Audiobooks/ })).toBeNull();
    expect(screen.getByRole('search').getAttribute('data-open')).toBe('true');
  });

  it('Cancel clears it and leaves', async () => {
    const box = (await mount()) as HTMLInputElement;
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: 'heat' } });
    // hidden on a desktop (css), shown on a phone's search screen
    fireEvent.click(screen.getByText('Cancel'));
    expect(box.value).toBe('');
    expect(screen.getByRole('search').getAttribute('data-open')).toBeNull();
  });

  it('shows what a plugin found, in its own order and under its own name', async () => {
    plugins = [{ id: 'owl', search: true }];
    const about = { title: '', subtitle: '', image: '' };
    found.mockResolvedValue({
      sections: [
        {
          ...about,
          title: 'Shows',
          plugin: 'owl',
          plugin_name: 'Night Owl',
          items: [
            { ...about, kind: 'page', page: 'x', title: 'Zebra' },
            { ...about, kind: 'text', title: 'Only words' },
            { ...about, kind: 'action', title: 'Heat', action: 'go', form: [], about: 4 },
          ],
        },
      ],
    });
    const box = await mount();
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: 'heat' } });
    expect(await screen.findByText('Shows · Night Owl')).toBeTruthy();
    const rows = screen.getAllByRole('option').map((x) => x.textContent);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toContain('Zebra');
    fireEvent.click(screen.getAllByRole('option')[1]);
    expect(pressed.mock.calls[0][0]).toBe('owl');
    expect(pressed.mock.calls[0][2]).toEqual({ about: 4 });
    // the click did something here, it opened nothing
    expect(pressed).toHaveBeenCalledTimes(1);
  });

  it('opens what a plugin found where it belongs', async () => {
    plugins = [{ id: 'owl', search: true }];
    const about = { title: '', subtitle: '', image: '' };
    const song = { title: 'Far Off', artist: 'June Reed', album: '', duration_ms: null };
    found.mockResolvedValue({
      sections: [
        {
          ...about,
          title: 'Finds',
          plugin: 'owl',
          plugin_name: 'Night Owl',
          items: [
            { ...about, kind: 'movie', id: 7, here: true, title: 'Heat' },
            { ...about, kind: 'episode', id: 9, show_id: 4, show: 'Loft', title: 'Pilot' },
            { ...about, kind: 'album', id: 3, title: 'Night Bus' },
            { ...about, kind: 'link', url: 'https://example.com/p/1', title: 'A playlist' },
            // nothing of it can play here
            {
              ...about,
              kind: 'set',
              title: 'Nothing',
              songs: [{ ...about, kind: 'song', id: null, song }],
            },
          ],
        },
      ],
    });
    const box = await mount();
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: 'heat' } });
    await screen.findByText('Finds · Night Owl');
    const rows = screen.getAllByRole('option');
    expect(rows.map((x) => x.getAttribute('href')?.replace(/^.*\/player/, '/player'))).toEqual([
      '/player/movies/7',
      '/player/tv/4/episode/9',
      '/player/music/album/3',
      '/player/music',
    ]);
  });

  it('asks no plugin when none searches', async () => {
    plugins = [{ id: 'owl', search: false }];
    found.mockClear();
    const box = await mount();
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: 'heat' } });
    await new Promise((r) => setTimeout(r, 700));
    expect(found).not.toHaveBeenCalled();
  });
});
