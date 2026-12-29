/** The music release calendar: your artists' releases around today, each
 *  saying where it stands, and what you can do about one. */

import type { ReactNode } from 'react';

import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import type { ReleasesPayload } from '../-releases.api';

import { withAcq } from '../-releases.api';
import { ReleasesPage } from './releases-page';

const RELEASES: ReleasesPayload['releases'] = [
  {
    id: 1,
    title: 'Views',
    type: 'album',
    date: '2026-11-25',
    image_url: '/c/1.jpg',
    artist_id: 7,
    artist_name: 'Drake',
    on_watchlist: true,
    state: 'owned',
  },
  {
    id: 2,
    title: 'Ringer LP',
    type: 'album',
    date: '2026-12-11',
    image_url: null,
    artist_id: 8,
    artist_name: 'Four Tet',
    on_watchlist: false,
    state: 'upcoming',
  },
  {
    id: 3,
    title: 'Moma',
    type: 'single',
    date: '2026-11-13',
    image_url: null,
    artist_id: 8,
    artist_name: 'Four Tet',
    on_watchlist: false,
    state: 'missing',
  },
  {
    id: 'mb-22222222-2222-2222-2222-222222222222',
    title: 'Brand New',
    type: 'ep',
    date: '2026-12-30',
    image_url: null,
    artist_id: 7,
    artist_name: 'Drake',
    on_watchlist: true,
    state: 'upcoming',
    musicbrainz_release_group_id: '22222222-2222-2222-2222-222222222222',
  },
];

function payload(over: Partial<ReleasesPayload> = {}): ReleasesPayload {
  return {
    success: true,
    today: '2026-12-01',
    start: '2026-11-30',
    end: '2027-01-10',
    days: 42,
    scope: 'all',
    total: RELEASES.length,
    counts: {},
    releases: RELEASES,
    sweep: { swept_at: '2026-12-01T09:00:00+00:00', running: false, last_error: null },
    ...over,
  };
}

let urls: URL[] = [];
let posts: { url: string; body: unknown }[] = [];

function stub(data: ReleasesPayload = payload()) {
  urls = [];
  posts = [];
  server.use(
    http.get('/api/library/v2/release-calendar', ({ request }) => {
      urls.push(new URL(request.url));
      return HttpResponse.json(data);
    }),
    http.post('/api/library/v2/release-calendar/refresh', ({ request }) => {
      posts.push({ url: new URL(request.url).pathname, body: null });
      return HttpResponse.json({ success: true, started: true });
    }),
    http.post('/api/library/v2/release-calendar/want', async ({ request }) => {
      posts.push({ url: 'want', body: await request.json() });
      return HttpResponse.json({ success: true, album_id: 9 });
    }),
    http.post('/api/library/v2/albums/:id/monitor', async ({ request, params }) => {
      posts.push({ url: `monitor:${String(params.id)}`, body: await request.json() });
      return HttpResponse.json({ success: true });
    }),
  );
}

function mount(
  search = { date: '2026-12-01' } as { view?: 'week' | 'agenda' | 'month'; date?: string },
) {
  const onSearch = vi.fn();
  render(
    (
      <QueryClientProvider client={createTestQueryClient()}>
        <ReleasesPage profileId={1} search={search} onSearch={onSearch} />
      </QueryClientProvider>
    ) as ReactNode,
  );
  return { onSearch };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(2026, 11, 1, 12, 0));
  window.showToast = vi.fn();
  try {
    localStorage.clear();
  } catch {
    /* jsdom */
  }
  stub();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('the release calendar', () => {
  it('maps upcoming to the calendar’s unaired state', () => {
    expect(withAcq(RELEASES[1]).acq).toBe('unaired');
    expect(withAcq(RELEASES[0]).acq).toBe('owned');
  });

  it('opens on the month, asks for its window, and says where each release stands', async () => {
    mount();
    await waitFor(() => expect(screen.getByText(/💿 Four Tet: Ringer LP/)).toBeInTheDocument());
    const asked = urls[0].searchParams;
    expect([asked.get('start'), asked.get('days'), asked.get('scope')]).toEqual([
      '2026-11-29',
      '42',
      'all',
    ]);
    // the chips count each state
    const chips = screen.getByRole('group', { name: 'Filter by state' });
    expect(within(chips).getByRole('button', { name: /Upcoming 2/ })).toBeInTheDocument();
    expect(within(chips).getByRole('button', { name: /Owned 1/ })).toBeInTheDocument();
    expect(screen.getByText(/Checked MusicBrainz/)).toBeInTheDocument();
  });

  it('a week shows release tiles that open the release', async () => {
    mount({ view: 'week', date: '2026-12-11' });
    await waitFor(() => expect(document.querySelector('[data-release="2"]')).not.toBeNull());
    const tile = document.querySelector('[data-release="2"]') as HTMLElement;
    expect(tile.textContent).toContain('Ringer LP');
    expect(tile.textContent).toContain('Four Tet · Album');
    fireEvent.click(tile);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Ringer LP')).toBeInTheDocument();
    expect(within(dialog).getByRole('link', { name: 'Open Four Tet' })).toHaveAttribute(
      'href',
      '/library?artist=8',
    );
    expect(within(dialog).getByRole('link', { name: 'Open the release' })).toHaveAttribute(
      'href',
      '/library?album=2',
    );
  });

  it('a release not out yet can be got when it is out', async () => {
    mount({ view: 'agenda', date: '2026-12-11' });
    await waitFor(() => expect(document.querySelector('[data-release="2"]')).not.toBeNull());
    fireEvent.click(document.querySelector('[data-release="2"]') as HTMLElement);
    const dialog = await screen.findByRole('dialog');
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Get it when it’s out' }));
    });
    await waitFor(() =>
      expect(posts).toContainEqual({ url: 'monitor:2', body: { monitored: true } }),
    );
    expect(window.showToast).toHaveBeenCalledWith(
      expect.stringMatching(/when it's out/),
      'success',
    );
  });

  it('one only MusicBrainz knows links to it, and wanting it files it first', async () => {
    mount({ view: 'agenda', date: '2026-12-30' });
    const sel = '[data-release="mb-22222222-2222-2222-2222-222222222222"]';
    await waitFor(() => expect(document.querySelector(sel)).not.toBeNull());
    fireEvent.click(document.querySelector(sel) as HTMLElement);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('link', { name: 'On MusicBrainz' })).toHaveAttribute(
      'href',
      'https://musicbrainz.org/release-group/22222222-2222-2222-2222-222222222222',
    );
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: /Want it|Get it/ }));
    });
    await waitFor(() =>
      expect(posts).toContainEqual({
        url: 'want',
        body: { release_group_mbid: '22222222-2222-2222-2222-222222222222' },
      }),
    );
  });

  it('the watchlist scope asks for it, and check now asks MusicBrainz', async () => {
    mount();
    await waitFor(() => expect(urls.length).toBeGreaterThan(0));
    fireEvent.click(screen.getByRole('button', { name: 'Watchlist' }));
    await waitFor(() =>
      expect(urls.some((u) => u.searchParams.get('scope') === 'watchlist')).toBe(true),
    );
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Check now' }));
    });
    expect(posts.some((p) => p.url === '/api/library/v2/release-calendar/refresh')).toBe(true);
  });

  it('says when it is checking, and when there is nothing', async () => {
    stub(
      payload({
        releases: [],
        total: 0,
        sweep: { swept_at: null, running: true, last_error: null },
      }),
    );
    mount();
    await waitFor(() =>
      expect(screen.getByText('Checking MusicBrainz for new releases…')).toBeInTheDocument(),
    );
    expect(
      screen.getByText(/MusicBrainz is being asked about your artists now/),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Checking…' })).toBeDisabled();
  });
});
