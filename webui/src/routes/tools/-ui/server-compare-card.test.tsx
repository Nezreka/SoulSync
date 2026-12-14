import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ServerCompareCard } from './server-compare-card';

// #2722 #2723: the counts side by side, an unknown count said not zeroed,
// the unlinked tracks, what each one is on the server, and linking
const OVERVIEW = {
  success: true,
  server: 'plex',
  latest: {
    at: '2026-12-14T15:00:00',
    server: 'plex',
    kind: 'manual',
    soulsync: {
      measured_at: '2026-12-14T15:00:00',
      artists: 2514,
      albums: 20597,
      tracks: 123574,
      tracks_with_file: 123000,
      tracks_linked: 110446,
      tracks_unlinked: 12554,
    },
    server_side: {
      measured_at: '2026-12-14T15:00:01',
      artists: 2764,
      tracks: 136730,
      unavailable: ['albums'],
    },
  },
  history: [
    {
      at: '2026-12-14T15:00:00',
      server: 'plex',
      kind: 'manual',
      soulsync: { tracks: 123574 },
      server_side: { tracks: 136730 },
    },
    {
      at: '2026-12-04T10:00:00',
      server: 'plex',
      kind: 'deep_after',
      soulsync: { tracks: 120000, tracks_linked: 100 },
      server_side: null,
    },
  ],
  notes: ['Artists: SoulSync counts an artist once by name.'],
  census: { finished_at: '2026-12-14T15:05:00', tracks: 136730 },
  job: { running: false },
};

const UNLINKED = {
  success: true,
  total: 2,
  items: [
    {
      track_id: 1,
      title: 'Teardrop',
      artist: 'Massive Attack',
      album: 'Mezzanine',
      path: '/m/MA/01.flac',
      size: 1,
      file_state: 'active',
    },
    {
      track_id: 2,
      title: 'Hyperballad',
      artist: 'Björk',
      album: 'Post',
      path: '/m/B/h.flac',
      size: 2,
      file_state: 'active',
    },
  ],
};

const PROPOSALS = {
  success: true,
  counts: { confident: 1, ambiguous: 1, none: 0 },
  proposals: [
    {
      ...UNLINKED.items[0],
      status: 'confident',
      reason: 'the same file',
      candidates: [
        {
          server_id: 's1',
          title: 'Teardrop',
          artist: 'Massive Attack',
          album: 'Mezzanine',
          path: '/data/MA/01.flac',
          size: 1,
        },
      ],
    },
    {
      ...UNLINKED.items[1],
      status: 'ambiguous',
      reason: 'the same artist and title',
      candidates: [
        {
          server_id: 's4',
          title: 'Hyperballad',
          artist: 'Björk',
          album: 'Post',
          path: '/data/B/1.flac',
          size: 3,
        },
        {
          server_id: 's5',
          title: 'Hyperballad',
          artist: 'Björk',
          album: 'Post',
          path: '/data/B/2.flac',
          size: 4,
        },
      ],
    },
  ],
};

let posts: Array<{ url: string; body: unknown }> = [];

beforeEach(() => {
  posts = [];
  window.showConfirmDialog = vi.fn().mockResolvedValue(true) as never;
  window.showToast = vi.fn() as never;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const u = String(url);
      if (init?.method === 'POST')
        posts.push({ url: u, body: init.body ? JSON.parse(String(init.body)) : null });
      const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
      if (u === '/api/library/reconcile') return reply(OVERVIEW);
      if (u.startsWith('/api/library/reconcile/unlinked')) return reply(UNLINKED);
      if (u.startsWith('/api/library/reconcile/propose')) return reply(PROPOSALS);
      if (u.startsWith('/api/library/reconcile/link'))
        return reply({
          success: true,
          linked: 1,
          skipped: 0,
          unresolved: 0,
          failed: 0,
          errors: [],
        });
      return reply({ success: true });
    }),
  );
});

afterEach(() => vi.unstubAllGlobals());

describe('Server Comparison', () => {
  it('puts both sides side by side and says what the server could not give', async () => {
    render(<ServerCompareCard />);
    const table = await screen.findByRole('table', { name: 'Counts side by side' });
    const rows = within(table).getAllByRole('row');
    const tracks = rows.find((r) => r.textContent?.startsWith('Tracks'))!;
    expect(tracks).toHaveTextContent((136730).toLocaleString());
    expect(tracks).toHaveTextContent((123574).toLocaleString());
    expect(tracks).toHaveTextContent(`+${(13156).toLocaleString()}`);
    const albums = rows.find((r) => r.textContent?.startsWith('Albums'))!;
    expect(albums).toHaveTextContent('Not available'); // never 0
    expect(albums).toHaveTextContent('—'); // no difference against an unknown
    expect(screen.getByText('Earlier comparisons')).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Earlier comparisons' })).toHaveTextContent(
      'After a deep scan',
    );
  });

  it('finds what unlinked tracks are and links only the same ones', async () => {
    render(<ServerCompareCard />);
    await screen.findByText(/Massive Attack – Teardrop/);
    fireEvent.click(screen.getByRole('button', { name: /Find Matches on This Page/ }));
    await screen.findByText('Same track');
    expect(screen.getByText('Could be one of these')).toBeInTheDocument();
    const link = screen.getByRole('button', { name: 'Link 1 Same Track' });
    fireEvent.click(link);
    await waitFor(() => expect(posts.some((p) => p.url.endsWith('/link'))).toBe(true));
    const sent = posts.find((p) => p.url.endsWith('/link'))!.body as { pairs: unknown[] };
    expect(sent.pairs).toEqual([{ track_id: 1, server_id: 's1' }]); // the ambiguous one is left
    expect(window.showConfirmDialog).toHaveBeenCalled();
  });
});
