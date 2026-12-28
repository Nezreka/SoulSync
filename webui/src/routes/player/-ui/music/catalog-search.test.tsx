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
  already_followed: true,
};

let search: { configured: boolean; results: unknown[]; error?: string };
let sent: [string, string, unknown][];

beforeEach(() => {
  search = { configured: true, results: [ENTRY, STREAM] };
  sent = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const req = typeof input === 'string' ? null : input;
      const method = init?.method ?? req?.method ?? 'GET';
      const path = new URL(req?.url ?? String(input), 'http://x').pathname;
      const body = init?.body ?? (req && method !== 'GET' ? await req.clone().text() : null);
      if (method !== 'GET') sent.push([method, path, body ? JSON.parse(String(body)) : null]);
      const payload = path.endsWith('/playlist-catalog/search')
        ? search
        : { success: true, follow: { id: 9 } };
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

  it('points at the metasync settings when no node is configured', async () => {
    search = { configured: false, results: [] };
    wrap(<CatalogSearch />);
    await ask();
    expect(await screen.findByText(/MetaSync isn't set up yet/)).toBeTruthy();
    expect(screen.getByText(/Settings, under Connections, MetaSync/)).toBeTruthy();
  });
});
