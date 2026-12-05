import { QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { shellRouteManifest } from '@/platform/shell/route-manifest';
import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import type { InboxItem } from '../../discover/-discover.inbox';

import routeTreeSource from '../../../routeTree.gen.ts?raw';
import { DISCOVER_LAYOUT, DEFAULT_SECTION_ZONE } from '../../discover/-discover.layout';
import discoverPageSource from '../../discover/-ui/discover-page.tsx?raw';
import inboxSource from '../../discover/-ui/discovery-inbox.tsx?raw';
import posterSource from '../../discover/-ui/poster-row.tsx?raw';
import { ConcertsShelf, inboxConcerts, shelfConcerts } from './concerts-shelf';

const AREA = { label: 'Medford, Oregon, United States', lat: 42.33, lon: -122.88, radius_km: 80 };
const show = (id: string, date: string, name: string, reason: string) => ({
  id,
  date,
  datetime: date,
  title: `${name} live`,
  venue: 'Holly Theatre',
  city: 'Medford',
  km: 6.4,
  url: `https://tm/${id}`,
  image: null,
  artist_name: name,
  reason,
  artists: [{ name, reason }],
});
const inboxConcert = (id: number, date: string, artist: string): InboxItem => ({
  id,
  kind: 'concert',
  title: 'Rogers Arena · Vancouver',
  artist_name: artist,
  item_date: date,
  state: 'unread',
  payload: { url: `https://tm/inbox-${id}`, venue: 'Rogers Arena', city: 'Vancouver' } as never,
});

let payload: Record<string, unknown>;
beforeEach(() => {
  payload = {
    success: true,
    area: AREA,
    configured: true,
    fetched_at: 1,
    shows: [
      show('a', '2027-02-26', 'Pat Barrett', 'recommended'),
      show('b', '2027-03-25', 'Grace Potter', 'library'),
      show('c', '2027-06-16', 'Cody Jinks', 'library'),
    ],
  };
  server.use(http.get('*/api/discover/shows', () => HttpResponse.json(payload)));
});
afterEach(cleanup);

const mount = (items: InboxItem[] = []) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <ConcertsShelf inboxItems={items} inboxLoaded />
    </QueryClientProvider>,
  );

const cards = () =>
  [...document.querySelectorAll('[data-concert]')].map((e) => e.getAttribute('data-concert'));

describe("discover's upcoming concerts", () => {
  it('with an area it shows the same shows as the page, your artists first', async () => {
    mount([inboxConcert(1, '2099-01-01', 'Tool')]);
    expect(await screen.findAllByText('Grace Potter')).not.toHaveLength(0);
    expect(cards()).toEqual(['b', 'c', 'a']);
    expect(screen.getByText('Within 80 km of Medford')).toBeInTheDocument();
    const see = screen.getByRole('link', { name: 'See all' });
    expect(see.getAttribute('href')).toBe('/shows');
    // the whole card is the ticket link
    expect(document.querySelector('[data-concert="b"]')!.getAttribute('href')).toBe('https://tm/b');
  });

  it('without an area it keeps the inbox concerts it showed before and asks for one', async () => {
    payload = { ...payload, area: null, shows: [] };
    mount([inboxConcert(1, '2099-02-01', 'Tool'), inboxConcert(2, '2099-01-01', 'Soen')]);
    expect(await screen.findAllByText('Soen')).not.toHaveLength(0);
    expect(cards()).toEqual(['inbox-2', 'inbox-1']);
    expect(screen.getByRole('link', { name: 'Set your area' }).getAttribute('href')).toBe('/shows');
  });

  it('every empty case says why', async () => {
    payload = { ...payload, configured: false, area: null, shows: [] };
    mount();
    expect(
      await screen.findByText(/Concerts need a Ticketmaster key: add one in Settings/),
    ).toBeInTheDocument();
    cleanup();
    payload = { ...payload, configured: true, area: AREA, shows: [], refreshing: true };
    mount();
    expect(await screen.findByText('Looking for concerts near Medford…')).toBeInTheDocument();
    cleanup();
    payload = { ...payload, refreshing: false, events_in_area: 3 };
    mount();
    expect(
      await screen.findByText('None of your artists play within 80 km of Medford yet'),
    ).toBeInTheDocument();
  });

  it('past inbox concerts and other kinds stay out', () => {
    const items = [
      inboxConcert(1, '2000-01-01', 'Old'),
      inboxConcert(2, '2099-01-01', 'New'),
      { ...inboxConcert(3, '2099-01-01', 'Rel'), kind: 'new_release' },
    ];
    expect(inboxConcerts(items).map((c) => c.artist)).toEqual(['New']);
    expect(shelfConcerts(undefined, items).fromArea).toBe(false);
  });
});

describe('one concerts feature', () => {
  it('Discover draws the shelf for its layout id, in New & Missing', () => {
    expect(DISCOVER_LAYOUT).toContainEqual({ kind: 'single', id: 'upcoming-concerts' });
    expect(DEFAULT_SECTION_ZONE['upcoming-concerts']).toBe('new-missing');
    expect(discoverPageSource).toMatch(/case 'upcoming-concerts':\s*return \(\s*<ConcertsShelf/);
    expect(discoverPageSource).toMatch(/if \(id === 'upcoming-concerts'\) return true;/);
  });

  it('/shows is still a page, the see-all view, so old links work', () => {
    expect(shellRouteManifest).toContainEqual({ pageId: 'shows', path: '/shows', kind: 'react' });
    expect(routeTreeSource).toContain("path: '/shows'");
  });

  it('the poster count opens the concerts page; the inbox no longer has its own link', () => {
    expect(posterSource).toMatch(/className="dsc-poster-more" href=\{appURL\('\/shows'\)\}/);
    expect(inboxSource).not.toContain('Shows near you');
  });
});
