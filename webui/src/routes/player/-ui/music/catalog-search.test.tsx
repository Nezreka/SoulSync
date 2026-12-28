import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import { CatalogSearch } from './catalog-search';

const ENTRY = {
  entry_key: 'k1',
  publisher_fingerprint: 'fp123',
  name: 'Road Songs',
  description: 'for driving',
  owner_name: 'Them',
  server_name: 'Their SoulSync',
  mode: 'mirror',
  genres: ['Rock', 'Pop'],
  user_tags: ['workout'],
  track_count: 2,
  tracks: [
    { title: 'First', artist: 'Band', album: 'Album', duration_ms: 205_000 },
    { title: 'Second', artist: 'Band', album: 'Album', duration_ms: 65_000 },
  ],
  share_url: 'https://them.example/share/tok123',
  published_at: 1_700_000_000,
  updated_at: 1_700_000_100,
  already_followed: false,
};
const STREAM = {
  ...ENTRY,
  entry_key: 'k2',
  name: 'Live Wire',
  mode: 'stream',
  genres: ['Jazz'],
  user_tags: ['christmas'],
  already_followed: true,
};

let search: { configured: boolean; results: unknown[]; error?: string };
let filtered: unknown[] | null;
let sent: [string, string, unknown][];
let queries: URLSearchParams[];

beforeEach(() => {
  search = { configured: true, results: [ENTRY, STREAM] };
  filtered = null;
  sent = [];
  queries = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const req = typeof input === 'string' ? null : input;
      const method = init?.method ?? req?.method ?? 'GET';
      const url = new URL(req?.url ?? String(input), 'http://x');
      const path = url.pathname;
      const body = init?.body ?? (req && method !== 'GET' ? await req.clone().text() : null);
      if (method !== 'GET') sent.push([method, path, body ? JSON.parse(String(body)) : null]);
      let payload: unknown = { success: true, follow: { id: 9 } };
      if (path.endsWith('/playlist-catalog/search')) {
        queries.push(url.searchParams);
        payload =
          filtered && (url.searchParams.get('genre') || url.searchParams.get('tag'))
            ? { configured: true, results: filtered }
            : search;
      }
      return new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const wrap = (ui: React.ReactNode) =>
  render(<QueryClientProvider client={createTestQueryClient()}>{ui}</QueryClientProvider>);

const ask = async () => {
  fireEvent.change(screen.getByLabelText('Search the catalog'), { target: { value: 'road' } });
  fireEvent.click(screen.getByRole('button', { name: 'Search' }));
};

describe('Catalog search', () => {
  it('shows results with their songs, and follows a mirror entry without claiming it', async () => {
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText('Road Songs')).toBeTruthy();
    expect(screen.getByText(/Them · Their SoulSync · list only · 2 songs/)).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: 'Show songs' })[0]);
    expect(screen.getByText('First')).toBeTruthy();
    expect(screen.getByText('3:25')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Follow' }));
    await waitFor(() =>
      expect(sent).toContainEqual([
        'POST',
        '/api/playlist-follows',
        { url: 'https://them.example/share/tok123', claim: false, from_catalog: true },
      ]),
    );
  });

  it('shows a followed entry as following, not as a button to press again', async () => {
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText('Live Wire')).toBeTruthy();
    expect(screen.getByText('Following')).toBeTruthy();
    // the other one's
    expect(screen.getAllByRole('button', { name: 'Follow' })).toHaveLength(1);
  });

  it('follows a stream entry without claiming it: a catalog follow never claims', async () => {
    search = { configured: true, results: [{ ...STREAM, already_followed: false }] };
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText('Live Wire')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Follow' }));
    await waitFor(() =>
      expect(sent).toContainEqual([
        'POST',
        '/api/playlist-follows',
        { url: 'https://them.example/share/tok123', claim: false, from_catalog: true },
      ]),
    );
  });

  it('says the catalog could not be reached when the node fails, apart from empty results', async () => {
    search = { configured: true, results: [], error: 'node_unreachable' };
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText(/Couldn't reach the catalog/)).toBeTruthy();
    expect(screen.queryByText(/Nothing in the catalog by that name/)).toBeNull();
  });

  it('says an older metasync has no catalog, not that it is down', async () => {
    search = { configured: true, results: [], error: 'no_catalog' };
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText(/Your MetaSync doesn't have the catalog yet/)).toBeTruthy();
    expect(screen.queryByText(/Try again in a moment/)).toBeNull();
  });

  it('shows genre and user tags on a result', async () => {
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText('Road Songs')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: 'Rock' }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole('button', { name: 'workout' }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole('button', { name: 'christmas' }).length).toBeGreaterThan(0);
  });

  it('browses by a genre chip, and tapping it again clears the filter', async () => {
    filtered = [ENTRY];
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText('Road Songs')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: 'Rock' })[0]);
    await waitFor(() => expect(queries.some((q) => q.get('genre') === 'Rock')).toBe(true));
    await waitFor(() => expect(screen.queryByText('Live Wire')).toBeNull());
    // the active chip is still on show in the browse row: tap it to clear
    const active = screen
      .getAllByRole('button', { name: 'Rock' })
      .find((b) => b.getAttribute('aria-pressed') === 'true');
    expect(active).toBeTruthy();
    fireEvent.click(active!);
    // cleared: the unfiltered results are back (served from the first
    // search's cache, so no new query need go out)
    expect(await screen.findByText('Live Wire')).toBeTruthy();
    expect(
      screen
        .getAllByRole('button', { name: 'Rock' })
        .every((b) => b.getAttribute('aria-pressed') !== 'true'),
    ).toBe(true);
  });

  it('browses by a user tag chip through the tag param, not genre', async () => {
    filtered = [ENTRY];
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText('Road Songs')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: 'workout' })[0]);
    await waitFor(() => expect(queries.some((q) => q.get('tag') === 'workout')).toBe(true));
    expect(queries.every((q) => q.get('genre') === null)).toBe(true);
  });

  it('has one chip for a genre two servers spell differently', async () => {
    search = {
      configured: true,
      results: [
        { ...ENTRY, genres: ['Rock'], user_tags: [] },
        { ...STREAM, genres: ['rock'], user_tags: [] },
      ],
    };
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText('Road Songs')).toBeTruthy();
    // the browse row's one, and each result's own
    expect(screen.getAllByRole('button', { name: /^rock$/i })).toHaveLength(3);
    fireEvent.click(screen.getAllByRole('button', { name: /^rock$/i })[0]);
    // the list stays while the shorter one is fetched
    expect(screen.getByText('Road Songs')).toBeTruthy();
    expect(
      screen
        .getAllByRole('button', { name: /^rock$/i })
        .every((b) => b.getAttribute('aria-pressed') === 'true'),
    ).toBe(true);
  });

  it('renders hostile tag strings as plain text', async () => {
    const hostile = '<img src=x onerror=alert(1)>';
    search = {
      configured: true,
      results: [{ ...ENTRY, genres: [hostile], user_tags: [hostile] }],
    };
    const { container } = wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText('Road Songs')).toBeTruthy();
    expect(screen.getAllByText(hostile).length).toBeGreaterThan(0);
    expect(container.querySelector('img')).toBeNull();
  });

  it('points at the metasync settings when no node is configured', async () => {
    search = { configured: false, results: [] };
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText(/MetaSync isn't set up yet/)).toBeTruthy();
    expect(screen.getByText(/Settings, under Connections, MetaSync/)).toBeTruthy();
  });
});
