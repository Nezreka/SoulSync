import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { delay, HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { byMonth, dateParts, showsState, widerRadius, yoursFirst } from '../-shows.api';
import { ShowsPage } from './shows-page';

const AREA = { label: 'Portland, Oregon, United States', lat: 45.52, lon: -122.68, radius_km: 80 };
const MEDFORD = {
  label: 'Medford, Oregon, United States',
  lat: 42.3265,
  lon: -122.8756,
  country_code: 'US',
};
const show = (id: string, date: string, name: string, reason: string, over = {}) => ({
  id,
  date,
  datetime: date,
  title: `${name} live`,
  venue: 'Crystal Ballroom',
  city: 'Portland',
  km: 3.2,
  url: `https://tm/${id}`,
  image: null,
  artist_name: name,
  reason,
  artists: [{ name, reason }],
  ...over,
});

const LIST = [
  show('3', '2026-12-05', 'Soen', 'recommended'),
  show('1', '2026-12-10', 'Tool', 'watchlist'),
  show('2', '2026-12-20', 'Deftones', 'library'),
];

let payload: Record<string, unknown>;
let getDelay: number | 'infinite' = 0;
const puts: Record<string, unknown>[] = [];
const refreshes: number[] = [];
const lookups: string[] = [];

beforeEach(() => {
  payload = {
    success: true,
    area: AREA,
    configured: true,
    events_in_area: 240,
    fetched_at: 1,
    shows: LIST,
  };
  getDelay = 0;
  puts.length = 0;
  refreshes.length = 0;
  lookups.length = 0;
  server.use(
    http.get('*/api/discover/shows', async () => {
      if (getDelay) await delay(getDelay);
      return HttpResponse.json(payload);
    }),
    http.get('*/api/discover/shows/places', ({ request }) => {
      const q = new URL(request.url).searchParams.get('q') ?? '';
      lookups.push(q);
      return HttpResponse.json({
        success: true,
        places: q === 'nowhere' ? [] : [MEDFORD],
      });
    }),
    http.put('*/api/discover/shows/area', async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      puts.push(body);
      return HttpResponse.json({
        success: true,
        area: 'area' in body ? null : body,
        configured: payload.configured,
        refreshing: payload.configured,
      });
    }),
    http.post('*/api/discover/shows/refresh', () => {
      refreshes.push(1);
      return HttpResponse.json({ success: true, started: true });
    }),
  );
});
afterEach(cleanup);

const wrap = () =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <ShowsPage />
    </QueryClientProvider>,
  );

describe('the helpers', () => {
  it('dates read as written and group by month', () => {
    expect(dateParts('2026-12-10')).toEqual({ day: '10', month: 'Dec', weekday: 'Thu' });
    const months = byMonth([
      show('1', '2026-12-10', 'A', 'library'),
      show('2', '2027-01-02', 'B', 'library'),
    ] as never);
    expect(months.map(([m]) => m)).toEqual(['December 2026', 'January 2027']);
  });

  it('your artists come first, each side by date', () => {
    expect(yoursFirst(LIST as never).map((s) => s.id)).toEqual(['1', '2', '3']);
  });

  it('a wider radius is the next step out, none past the edge', () => {
    expect(widerRadius(80)).toBe(150);
    expect(widerRadius(400)).toBeNull();
  });

  it('every payload maps to a state the page can show', () => {
    const base = { success: true, area: AREA, configured: true, shows: [] };
    expect(showsState(undefined)).toBe('loading');
    expect(showsState({ ...base, area: null })).toBe('no-area');
    expect(showsState({ ...base, configured: false })).toBe('no-key');
    expect(showsState({ ...base, refreshing: true })).toBe('searching');
    expect(showsState({ ...base, fetched_at: null })).toBe('searching');
    expect(showsState({ ...base, fetched_at: 1, error: 'Ticketmaster returned 500' })).toBe(
      'failed',
    );
    expect(showsState({ ...base, fetched_at: 1, events_in_area: 3 })).toBe('none');
    expect(showsState({ ...base, shows: LIST as never })).toBe('list');
  });
});

describe('upcoming concerts', () => {
  it('lists your artists first, each saying why, and filters by reason', async () => {
    wrap();
    const yours = await screen.findByRole('region', { name: 'Your artists' });
    expect(
      [...yours.querySelectorAll('[data-show]')].map((e) => e.getAttribute('data-show')),
    ).toEqual(['1', '2']);
    expect(screen.getByRole('region', { name: 'More you might like' }).textContent).toContain(
      'Soen',
    );
    const tool = document.querySelector('[data-show="1"]')!;
    expect(tool.hasAttribute('data-yours')).toBe(true);
    expect(tool.textContent).toContain('On your watchlist');
    expect(tool.textContent).toContain('3 km away');
    expect(
      within(tool as HTMLElement)
        .getByRole('link', { name: 'Add Tool to your calendar' })
        .getAttribute('href'),
    ).toContain('/api/discover/shows.ics?id=1');
    expect(
      screen.getByRole('link', { name: 'Add all to calendar' }).getAttribute('href'),
    ).toContain('/api/discover/shows.ics');
    fireEvent.click(screen.getByRole('button', { name: /Recommended/ }));
    expect(document.querySelectorAll('[data-show]')).toHaveLength(1);
    expect(
      screen.getByRole('link', { name: 'Add all to calendar' }).getAttribute('href'),
    ).toContain('reason=recommended');
  });

  it('a zip and Enter ends on a visible search, even while the next read is slow', async () => {
    // boulder typed 97504 and "nothing happened": the area saved, but the
    // page kept the picker up until a 3-5 s read answered
    payload = { ...payload, area: null, shows: [] };
    wrap();
    const input = await screen.findByRole('searchbox', { name: 'City or postal code' });
    fireEvent.change(input, { target: { value: '97504' } });
    expect(await screen.findByText('Looking up “97504”…')).toBeInTheDocument();
    // enter before the lookup answers still counts
    fireEvent.keyDown(input, { key: 'Enter' });
    getDelay = 'infinite';
    await waitFor(() => expect(puts).toHaveLength(1), { timeout: 2000 });
    expect(lookups).toEqual(['97504']);
    expect(puts[0]).toMatchObject({ label: MEDFORD.label, lat: MEDFORD.lat, radius_km: 80 });
    expect(
      await screen.findByText('Looking for concerts within 80 km of Medford…'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('searchbox')).toBeNull();
    expect(screen.getByRole('group', { name: 'Your area' }).textContent).toContain(MEDFORD.label);
  });

  it('a picked place saves at once with the radius you chose', async () => {
    payload = { ...payload, area: null, shows: [] };
    wrap();
    const input = await screen.findByRole('searchbox', { name: 'City or postal code' });
    fireEvent.change(screen.getByRole('combobox', { name: 'How far you’ll go' }), {
      target: { value: '150' },
    });
    fireEvent.change(input, { target: { value: 'Medford' } });
    const opt = await screen.findByRole('option', { name: /Medford, Oregon/ }, { timeout: 2000 });
    await act(async () => {
      fireEvent.click(opt);
    });
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ label: MEDFORD.label, radius_km: 150 });
  });

  it('says when nothing matches the place typed', async () => {
    payload = { ...payload, area: null, shows: [] };
    wrap();
    fireEvent.change(await screen.findByRole('searchbox'), { target: { value: 'nowhere' } });
    expect(
      await screen.findByText(/No place called “nowhere”/, undefined, { timeout: 2000 }),
    ).toBeInTheDocument();
  });

  it('with no Ticketmaster key it says where the key goes', async () => {
    payload = { ...payload, configured: false, shows: [] };
    wrap();
    expect(await screen.findByRole('heading', { name: 'Add a Ticketmaster key' })).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Open Settings' }).getAttribute('href')).toContain(
      '/settings?tab=connections&view=services&open=concerts',
    );
  });

  it('a failed search says so and tries again', async () => {
    payload = {
      ...payload,
      shows: [],
      events_in_area: 0,
      error: 'Ticketmaster rejected the API key',
    };
    wrap();
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Ticketmaster rejected the API key');
    payload = { ...payload, refreshing: true, error: null };
    await act(async () => {
      fireEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
    });
    await waitFor(() => expect(refreshes).toHaveLength(1));
    expect(await screen.findByText(/Looking for concerts within 80 km/)).toBeInTheDocument();
  });

  it('nothing from your artists offers a bigger radius', async () => {
    payload = { ...payload, shows: [], events_in_area: 3 };
    wrap();
    expect(
      await screen.findByRole('heading', { name: 'Nothing from your artists within 80 km' }),
    ).toBeTruthy();
    expect(screen.getByText(/Ticketmaster lists 3 other concerts there/)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Look within 150 km' }));
    });
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ lat: AREA.lat, radius_km: 150 });
  });

  it('the radius changes right from the area bar', async () => {
    wrap();
    const bar = await screen.findByRole('group', { name: 'Your area' });
    await act(async () => {
      fireEvent.change(within(bar).getByRole('combobox'), { target: { value: '250' } });
    });
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ label: AREA.label, radius_km: 250 });
  });

  it('change lets you forget the area', async () => {
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: /Change/ }));
    const picker = screen.getByRole('region', { name: 'Pick your area' });
    await act(async () => {
      fireEvent.click(within(picker).getByRole('button', { name: 'Forget my area' }));
    });
    await waitFor(() => expect(puts).toEqual([{ area: null }]));
  });

  it('goes back to Discover', async () => {
    wrap();
    expect((await screen.findByRole('link', { name: 'Discover' })).getAttribute('href')).toMatch(
      /\/discover$/,
    );
  });
});
