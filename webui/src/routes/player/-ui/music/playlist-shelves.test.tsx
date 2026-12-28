/**
 * the playlists page shows every shelf the server makes, in its order, under
 * its name. it used to know a fixed few, so a new one (the sound mixes) never
 * came up.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const card = (key: string, name: string) => ({
  key,
  name,
  blurb: '',
  section: 'x',
  owned: true,
  track_count: 3,
  cover_tiles: [],
  updated_at: null,
});
const list = (id: number, name: string, more = {}) => ({
  id,
  name,
  track_count: 2,
  updated_at: null,
  source: 'spotify',
  cover_tiles: [],
  ...more,
});

vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (url: string) => ({
      status: 200,
      ok: true,
      json: async () => {
        if (url === 'player/discover-playlists')
          return {
            sections: [
              { id: 'made', label: 'Made for you', playlists: [card('daily-1', 'Daily Mix 1')] },
              {
                id: 'sounds',
                label: 'Sounds of your library',
                playlists: [card('sound-a', 'Warm')],
              },
              { id: 'empty', label: 'Empty', playlists: [] },
              {
                id: 'people',
                label: 'People here',
                playlists: [card('person-2', 'What Sam plays')],
              },
              {
                id: 'listenbrainz',
                label: 'ListenBrainz',
                playlists: [card('lb-1', 'Weekly Jams')],
              },
            ],
          };
        if (url.startsWith('player/playlists'))
          return { yours: [list(1, 'Road trip')], mirrored: [list(2, 'Top 50')] };
        return {};
      },
    }),
  },
  readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
}));
const search: { kind?: string } = {};
vi.mock('@tanstack/react-router', () => ({
  createFileRoute: () => (opts: Record<string, unknown>) => ({
    options: opts,
    useSearch: () => search,
  }),
  useNavigate: () => () => undefined,
  Link: ({ children }: { children: React.ReactNode }) => <a href="/x">{children}</a>,
}));
vi.mock('../sections', () => ({ useSections: () => ({ music: true, visiting: false }) }));

type Page = {
  options: {
    component: () => React.ReactNode;
    validateSearch: (raw: Record<string, unknown>) => { kind?: string };
  };
};
const route = async () =>
  ((await import('../../music/playlists')) as unknown as { Route: Page }).Route.options;

async function open() {
  const { component: PlaylistsPage } = await route();
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <PlaylistsPage />
    </QueryClientProvider>,
  );
  await screen.findByRole('tab', { name: 'People here' });
}
const tabs = () =>
  within(screen.getByRole('tablist'))
    .getAllByRole('tab')
    .map((t) => t.textContent);

beforeEach(() => {
  delete search.kind;
});

describe('the shelves on the playlists page', () => {
  it('are the ones the server sends, the empty ones left out', async () => {
    await open();
    expect(tabs()).toEqual([
      'All',
      'Yours',
      'Made for you',
      'Sounds of your library',
      'People here',
      'Mirrored',
      'Shared',
      'Catalog',
      'ListenBrainz',
    ]);
    for (const name of ['Daily Mix 1', 'Warm', 'What Sam plays', 'Weekly Jams'])
      expect(screen.getByText(name)).toBeInTheDocument();
  });

  it('open on their own', async () => {
    search.kind = 'people';
    await open();
    expect(screen.getByRole('tab', { name: 'People here' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(screen.getByText('What Sam plays')).toBeInTheDocument();
    expect(screen.queryByText('Daily Mix 1')).toBeNull();
  });

  it('take a shelf from the address, not junk', async () => {
    const { validateSearch } = await route();
    expect(validateSearch({ kind: 'sounds' })).toEqual({ kind: 'sounds' });
    for (const kind of ['all', '../x', 7, '', 'A']) expect(validateSearch({ kind })).toEqual({});
  });
});
