import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import { managerStage } from '../manager-stage';
import { StageContext } from '../stage';
import { CatalogSearch } from './catalog-search';

const gone: string[] = [];
vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<object>()),
  useNavigate:
    () =>
    ({ to }: { to: string }) =>
      gone.push(to),
  Link: ({ to, children }: Record<string, never>) => <a href={to}>{children}</a>,
}));
const said: { text: string; action?: { label: string; run: () => void } | null }[] = [];
vi.mock('../notice', () => ({
  notify: (text: string, _kind?: string, action?: { label: string; run: () => void }) =>
    said.push({ text, action }),
  notifyError: (text: string) => () => said.push({ text }),
}));

const song = (title: string, duration_ms = 205_000) => ({
  title,
  artist: 'Band',
  album: 'Album',
  duration_ms,
});
const ENTRY = {
  key: 'road',
  entry_key: 'k1',
  publisher_fingerprint: 'fp123',
  name: 'Road Songs',
  description: 'for driving',
  owner_name: 'Them',
  server_name: 'Their SoulSync',
  mode: 'mirror',
  genres: ['Rock', 'Pop'],
  user_tags: ['workout'],
  track_count: 3,
  tracks: [song('First'), song('Second', 65_000)],
  cover: '/api/playlist-covers/road',
  artists: 8,
  artists_here: 2,
  share_url: 'https://them.example/share/tok123',
  published_at: 1_700_000_000,
  updated_at: 1_700_000_100,
  already_followed: false,
  follow: null,
  from_here: false,
  playlist_id: null,
};
const STREAM = {
  ...ENTRY,
  key: 'wire',
  entry_key: 'k2',
  name: 'Live Wire',
  mode: 'stream',
  genres: ['Jazz'],
  user_tags: ['christmas'],
  artists: 4,
  artists_here: 4,
  share_url: 'https://them.example/share/tok456',
};

type Search = { configured: boolean; results: unknown[]; error?: string; more?: boolean };
let search: Search;
let filtered: unknown[] | null;
let next: unknown[];
let whole: Record<string, unknown> | null;
let sent: [string, string, unknown][];
let queries: URLSearchParams[];

beforeEach(() => {
  search = { configured: true, results: [ENTRY, STREAM] };
  filtered = null;
  next = [];
  whole = {
    entry: { ...ENTRY, tracks: [...ENTRY.tracks, song('Third')] },
    have: [true, false, true],
  };
  sent = [];
  queries = [];
  said.length = 0;
  gone.length = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const req = typeof input === 'string' ? null : input;
      const method = init?.method ?? req?.method ?? 'GET';
      const url = new URL(req?.url ?? String(input), 'http://x');
      const path = url.pathname;
      const body = init?.body ?? (req && method !== 'GET' ? await req.clone().text() : null);
      if (method !== 'GET') sent.push([method, path, body ? JSON.parse(String(body)) : null]);
      let status = 200;
      let payload: unknown = {
        success: true,
        follow: { id: 9, mode: 'mirror', playlist_id: 44 },
        playlist: { id: 71, name: 'Road Songs', track_count: 3 },
      };
      if (path.endsWith('/playlist-catalog/search')) {
        queries.push(url.searchParams);
        payload = url.searchParams.get('offset')
          ? { configured: true, results: next }
          : filtered && (url.searchParams.get('genre') || url.searchParams.get('tag'))
            ? { configured: true, results: filtered }
            : search;
      } else if (path.includes('/playlist-catalog/entries/')) {
        status = whole ? 200 : 404;
        payload = whole ?? { success: false, error: 'not_found' };
      }
      return new Response(JSON.stringify(payload), {
        status,
        headers: { 'content-type': 'application/json' },
      });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const wrap = (ui: React.ReactNode) =>
  render(<QueryClientProvider client={createTestQueryClient()}>{ui}</QueryClientProvider>);

const card = (name: string) => screen.findByRole('button', { name: new RegExp(`${name}.*songs`) });
const open = async (name = 'Road Songs') => {
  fireEvent.click(await card(name));
  return within(await screen.findByRole('dialog', { name }));
};

describe('the catalog', () => {
  it('opens on the newest ones, with their covers, before anything is searched', async () => {
    const { container } = wrap(<CatalogSearch />);
    expect((await card('Road Songs')).textContent).toContain('Them · 3 songs');
    expect(queries).toHaveLength(1);
    expect(queries[0].get('q')).toBe('');
    expect(container.querySelector('img')?.getAttribute('src')).toBe('/api/playlist-covers/road');
  });

  it('searches when it is asked to, and an emptied box is the newest again', async () => {
    wrap(<CatalogSearch />);
    await card('Road Songs');
    const box = screen.getByLabelText('Search the catalog');
    fireEvent.change(box, { target: { value: 'road' } });
    // the network counts searches: not one per letter
    expect(queries).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() => expect(queries.at(-1)?.get('q')).toBe('road'));
    fireEvent.change(box, { target: { value: '' } });
    expect(await card('Road Songs')).toBeTruthy();
    expect(queries).toHaveLength(2);
  });

  it('says how many of its artists are here, and can put those first', async () => {
    wrap(<CatalogSearch />);
    expect((await card('Road Songs')).textContent).toContain('2 of 8 artists here');
    expect((await card('Live Wire')).textContent).toContain('All 4 artists here');
    const names = () =>
      screen.getAllByRole('button', { name: /songs/ }).map((b) => b.textContent!.slice(0, 9));
    expect(names()).toEqual(['Road Song', 'Live Wire']);
    fireEvent.click(screen.getByRole('button', { name: 'Fits your library' }));
    expect(names()[0]).toContain('Live');
  });

  it('gets the next page when there is one, and nothing twice', async () => {
    search.more = true;
    next = [STREAM, { ...ENTRY, key: 'third', name: 'Third List' }];
    wrap(<CatalogSearch />);
    await card('Road Songs');
    fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
    expect(await card('Third List')).toBeTruthy();
    expect(queries.at(-1)?.get('offset')).toBe('48');
    expect(screen.getAllByRole('button', { name: /Live Wire/ })).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull();
  });

  it('browses by a genre chip, and tapping it again clears the filter', async () => {
    filtered = [ENTRY];
    wrap(<CatalogSearch />);
    await card('Live Wire');
    fireEvent.click(screen.getByRole('button', { name: 'Rock' }));
    await waitFor(() => expect(queries.some((q) => q.get('genre') === 'Rock')).toBe(true));
    await waitFor(() => expect(screen.queryByText('Live Wire')).toBeNull());
    const chip = screen.getByRole('button', { name: 'Rock' });
    expect(chip.getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(chip);
    expect(await card('Live Wire')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Rock' }).getAttribute('aria-pressed')).toBe('false');
  });

  it('browses by a maker’s own tag through the tag param, not genre', async () => {
    filtered = [ENTRY];
    wrap(<CatalogSearch />);
    await card('Road Songs');
    fireEvent.click(screen.getByRole('button', { name: 'workout' }));
    await waitFor(() => expect(queries.some((q) => q.get('tag') === 'workout')).toBe(true));
    expect(queries.every((q) => q.get('genre') === null)).toBe(true);
  });

  it('has one chip for a genre two servers spell differently', async () => {
    search.results = [
      { ...ENTRY, genres: ['Rock'], user_tags: [] },
      { ...STREAM, genres: ['rock'], user_tags: [] },
    ];
    wrap(<CatalogSearch />);
    await card('Road Songs');
    expect(screen.getAllByRole('button', { name: /^rock$/i })).toHaveLength(1);
  });

  it('renders what another server wrote as plain text', async () => {
    const hostile = '<img src=x onerror=alert(1)>';
    const bad = {
      ...ENTRY,
      cover: null,
      genres: [hostile],
      user_tags: [hostile],
      description: hostile,
    };
    search.results = [bad];
    whole = { entry: bad, have: null };
    wrap(<CatalogSearch />);
    const at = await open();
    expect(at.getAllByText(hostile).length).toBeGreaterThan(1);
    expect(document.querySelector('img')).toBeNull();
  });

  it('says what is missing: metasync, a newer one, an answer, or anybody’s playlist', async () => {
    const say = async (what: Search, words: RegExp) => {
      search = what;
      const { unmount } = wrap(<CatalogSearch />);
      expect(await screen.findByText(words)).toBeTruthy();
      unmount();
    };
    await say({ configured: false, results: [] }, /Settings, under Connections, MetaSync/);
    await say({ configured: true, results: [], error: 'no_catalog' }, /newer version of MetaSync/);
    await say({ configured: true, results: [], error: 'node_unreachable' }, /didn't answer/);
    await say({ configured: true, results: [] }, /Be the first/);
  });
});

describe('one of them', () => {
  it('shows every song, ticks the ones that are here, and mirrors without claiming', async () => {
    wrap(<CatalogSearch />);
    const at = await open();
    expect(await at.findByText('Third')).toBeTruthy();
    expect(at.getByText('You have 2 of 3')).toBeTruthy();
    expect(at.getAllByLabelText('In your library')).toHaveLength(2);
    expect(at.getByText('1:05')).toBeTruthy();
    fireEvent.click(at.getByRole('button', { name: 'Mirror it' }));
    await waitFor(() => expect(said).toHaveLength(1));
    expect(sent).toEqual([
      [
        'POST',
        '/api/playlist-follows',
        { url: 'https://them.example/share/tok123', claim: false, from_catalog: true },
      ],
    ]);
    said[0].action?.run();
    expect(gone).toEqual(['/player/music/playlist/44']);
  });

  it('copies it as a playlist of your own', async () => {
    wrap(<CatalogSearch />);
    const at = await open();
    fireEvent.click(at.getByRole('button', { name: 'Copy it' }));
    await waitFor(() => expect(said).toHaveLength(1));
    expect(sent).toEqual([
      [
        'POST',
        '/api/playlist-follows/copy',
        { url: 'https://them.example/share/tok123', from_catalog: true },
      ],
    ]);
    said[0].action?.run();
    expect(gone).toEqual(['/player/music/playlist/71']);
  });

  it('one that plays from their server is followed, never called a mirror', async () => {
    whole = { entry: STREAM, have: null };
    wrap(<CatalogSearch />);
    const at = await open('Live Wire');
    expect(at.getByRole('button', { name: 'Follow' })).toBeTruthy();
    expect(at.queryByRole('button', { name: 'Mirror it' })).toBeNull();
  });

  it('one you have opens instead, and your own is not offered to you', async () => {
    const had = {
      ...ENTRY,
      already_followed: true,
      follow: { id: 5, mode: 'mirror', playlist_id: 12 },
    };
    const own = { ...STREAM, from_here: true, playlist_id: 33 };
    search.results = [had, own];
    whole = { entry: had, have: null };
    wrap(<CatalogSearch />);
    expect((await card('Road Songs')).textContent).toContain('Mirrored');
    let at = await open();
    expect(at.getByRole('link', { name: 'Open' }).getAttribute('href')).toBe(
      '/player/music/playlist/12',
    );
    expect(at.queryByRole('button', { name: 'Mirror it' })).toBeNull();
    fireEvent.click(at.getByRole('button', { name: 'Close' }));
    whole = { entry: own, have: null };
    at = await open('Live Wire');
    expect(at.getByRole('link', { name: 'Open' }).getAttribute('href')).toBe(
      '/player/music/playlist/33',
    );
    expect(at.queryByRole('button', { name: 'Copy it' })).toBeNull();
    expect(at.queryByRole('button', { name: 'Follow' })).toBeNull();
  });

  it('still shows the first songs when the server has forgotten the rest', async () => {
    whole = null;
    wrap(<CatalogSearch />);
    const at = await open();
    expect(at.getByText('First')).toBeTruthy();
    expect(await at.findByText(/1 song more. Search again to see them/)).toBeTruthy();
  });

  it('on the manager, Open is the manager’s own page', async () => {
    const had = {
      ...ENTRY,
      already_followed: true,
      follow: { id: 5, mode: 'mirror', playlist_id: 12 },
    };
    search.results = [had];
    whole = { entry: had, have: null };
    wrap(
      <StageContext.Provider value={managerStage()}>
        <CatalogSearch />
      </StageContext.Provider>,
    );
    const at = await open();
    expect(at.getByRole('link', { name: 'Open' }).getAttribute('href')).toBe('/sync?playlist=12');
  });
});
