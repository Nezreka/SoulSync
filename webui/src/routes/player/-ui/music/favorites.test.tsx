/** favorites, what's coming, and an album's editions, against a pretend server */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ComingRelease, FavoriteAlbum, FavoriteArtist } from './favorites-api';

const server = vi.hoisted(() => ({
  albums: [] as unknown[],
  artists: [] as unknown[],
  ids: { album: [] as number[], artist: [] as number[] },
  mode: 'download' as 'none' | 'ask' | 'download',
  place: null as object | null,
  sent: [] as [string, string, unknown][],
  fail: false,
  songs: [{ title: 'One', artist: 'B', track_number: 1, disc_number: 1, duration_ms: 1 }],
}));
vi.mock('@/app/api-client', () => {
  const answer = (value: unknown) => ({ json: async () => value });
  const write = (verb: string) => (url: string, options: { json: unknown }) => {
    server.sent.push([verb, url, options.json]);
    return server.fail
      ? { json: () => Promise.reject(new Error('no')) }
      : answer({ success: true });
  };
  return {
    apiClient: {
      get: (url: string) =>
        answer(
          url.endsWith('/ids')
            ? server.ids
            : url.includes('/catalogue/')
              ? { album: { ...(server.albums[0] as object), tracks: server.songs } }
              : { albums: server.albums, artists: server.artists },
        ),
      put: write('PUT'),
      post: write('POST'),
    },
    readJson: (r: { json: () => Promise<unknown> }) => r.json(),
  };
});
vi.mock('@/platform/place', () => ({ currentPlace: () => server.place }));
vi.mock('@/platform/shell/my-permissions', async (orig) => ({
  ...(await orig<typeof import('@/platform/shell/my-permissions')>()),
  usePermMode: () => server.mode,
}));
const said = vi.hoisted(() => vi.fn());
vi.mock('../notice', () => ({ notify: said }));
vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<typeof import('@tanstack/react-router')>()),
  Link: ({ children, to, ...rest }: { children: React.ReactNode; to: string }) => (
    <a href={to} {...rest}>
      {children}
    </a>
  ),
}));

import { ComingSoon } from './coming';
import { EditionPicker } from './edition-picker';
import { FavoriteButton, MusicFavorites } from './favorites';

const show = (what: React.ReactNode) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {what}
    </QueryClientProvider>,
  );
const album = (more: Partial<FavoriteAlbum>): FavoriteAlbum => ({
  id: 1,
  title: 'Here',
  artist: 'Band',
  artist_id: 9,
  year: 2019,
  release_date: '2019-01-01',
  type: 'album',
  here: true,
  image_url: null,
  remote_image_url: null,
  starred_at: 'x',
  ...more,
});
const artist: FavoriteArtist = {
  id: 9,
  name: 'Band',
  albums: 2,
  here: true,
  image_url: null,
  remote_image_url: null,
  starred_at: 'x',
};
const inDays = (n: number) => {
  const d = new Date();
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

beforeEach(() => {
  Object.assign(server, {
    albums: [],
    artists: [],
    ids: { album: [], artist: [] },
    mode: 'download',
    place: null,
    sent: [],
    fail: false,
  });
  said.mockClear();
});

describe('the button', () => {
  it('marks and unmarks', async () => {
    show(<FavoriteButton kind="album" id={4} title="Blue" />);
    const button = await screen.findByRole('button', { name: 'Blue is a favorite' });
    expect(button.getAttribute('aria-pressed')).toBe('false');
    server.ids.album = [4];
    fireEvent.click(button);
    await waitFor(() => expect(button.getAttribute('aria-pressed')).toBe('true'));
    fireEvent.click(button);
    await waitFor(() => expect(server.sent).toHaveLength(2));
    expect(server.sent.map((x) => x[2])).toEqual([
      { kind: 'album', id: 4, on: true },
      { kind: 'album', id: 4, on: false },
    ]);
  });

  it('says so when it could not be saved', async () => {
    server.fail = true;
    show(<FavoriteButton kind="artist" id={9} title="Band" />);
    fireEvent.click(await screen.findByRole('button'));
    await waitFor(() => expect(said).toHaveBeenCalledWith(expect.any(String), 'error'));
  });

  it("isn't there in a friend's library", () => {
    server.place = { id: 'x' };
    show(<FavoriteButton kind="album" id={4} title="Blue" />);
    expect(screen.queryByRole('button')).toBeNull();
  });
});

describe('the tab', () => {
  it('says how to begin', async () => {
    show(<MusicFavorites />);
    expect(await screen.findByText('No favorites yet')).toBeTruthy();
  });

  it('has a way to get what is not here, and only that', async () => {
    server.albums = [album({}), album({ id: 2, title: 'Away', here: false })];
    server.artists = [artist];
    show(<MusicFavorites />);
    fireEvent.click(await screen.findByRole('button', { name: 'Get Away' }));
    expect(await screen.findByText('On your wishlist')).toBeTruthy();
    expect(server.sent).toEqual([['POST', 'library/v2/albums/2/monitor', { monitored: true }]]);
    expect(screen.queryByRole('button', { name: 'Get Here' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Not in your library' }));
    expect(screen.queryByText('Here')).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Artists' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'In your library' }));
    expect(screen.queryByText('Away')).toBeNull();
  });

  it('asks for every song of one the library never heard of', async () => {
    server.albums = [album({ id: null, catalogue_id: 5, title: 'Else', here: false })];
    server.mode = 'ask';
    show(<MusicFavorites />);
    fireEvent.click(await screen.findByRole('button', { name: 'Request Else' }));
    expect(await screen.findByText('Requested')).toBeTruthy();
    expect(server.sent[0].slice(0, 2)).toEqual(['POST', 'player/music/request-track']);
    expect(server.sent[0][2]).toMatchObject({
      title: 'One',
      artist: 'B',
      album: 'Else',
      year: 2019,
    });
  });

  it('offers nothing to who may not get music', async () => {
    server.albums = [album({ here: false })];
    server.mode = 'none';
    show(<MusicFavorites />);
    await screen.findAllByText('Here');
    expect(screen.queryByRole('button', { name: /Get|Request/ })).toBeNull();
  });
});

describe('coming soon', () => {
  const release = (more: Partial<ComingRelease>): ComingRelease => ({
    id: 7,
    title: 'Next',
    type: 'ep',
    date: inDays(14),
    image_url: null,
    artist_id: 9,
    artist_name: 'Band',
    state: 'upcoming',
    ...more,
  });

  it('counts down and gets it on the day', async () => {
    show(
      <ComingSoon releases={[release({}), release({ id: 8, title: 'Old', date: inDays(-1) })]} />,
    );
    const row = screen.getByRole('listitem');
    expect(within(row).getByText('Out in 14 days')).toBeTruthy();
    expect(row.textContent).toContain('EP ·');
    fireEvent.click(within(row).getByRole('button', { name: 'Get it when it’s out: Next' }));
    await waitFor(() =>
      expect(server.sent).toEqual([['POST', 'library/v2/albums/7/monitor', { monitored: true }]]),
    );
  });

  it('files one only musicbrainz has', async () => {
    show(
      <ComingSoon
        releases={[release({ id: 'mb-x', musicbrainz_release_group_id: 'x', date: inDays(1) })]}
      />,
    );
    expect(screen.getByText('Out tomorrow')).toBeTruthy();
    fireEvent.click(screen.getByRole('button'));
    await waitFor(() =>
      expect(server.sent).toEqual([
        ['POST', 'library/v2/release-calendar/want', { release_group_mbid: 'x' }],
      ]),
    );
  });

  it('can be called off, and is not there when nothing is coming', () => {
    const { unmount } = show(<ComingSoon releases={[release({ state: 'wanted' })]} />);
    expect(screen.getByRole('button', { name: 'Don’t get it: Next' })).toBeTruthy();
    unmount();
    show(<ComingSoon releases={[]} />);
    expect(screen.queryByText('Coming soon')).toBeNull();
  });
});

describe('the editions', () => {
  const edition = (id: number, label: string, more = {}) => ({
    id,
    title: `Blue (${label})`,
    label,
    year: 1971,
    songs: 10,
    here: true,
    ...more,
  });

  it('links to the others and marks this one', () => {
    show(
      <EditionPicker
        albumId={1}
        editions={[edition(1, 'Standard'), edition(2, 'Deluxe', { here: false, note: '2021' })]}
      />,
    );
    const links = screen.getAllByRole('link');
    expect(links.map((l) => l.getAttribute('aria-current'))).toEqual(['page', null]);
    expect(links[1].getAttribute('href')).toBe('/player/music/album/2');
    expect(links[1].getAttribute('title')).toContain('not in your library');
    expect(links[1].textContent).toBe('Deluxe2021');
  });

  it("isn't there for an album with one edition", () => {
    show(<EditionPicker albumId={1} editions={[]} />);
    expect(screen.queryByRole('navigation')).toBeNull();
  });
});
