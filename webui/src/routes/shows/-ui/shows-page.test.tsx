import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { byMonth, dateParts } from '../-shows.api';
import { ShowsPage } from './shows-page';

const AREA = { label: 'Portland, Oregon, United States', lat: 45.52, lon: -122.68, radius_km: 80 };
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

let area: typeof AREA | null = AREA;
const puts: unknown[] = [];

beforeEach(() => {
  area = AREA;
  puts.length = 0;
  server.use(
    http.get('*/api/discover/shows', () =>
      HttpResponse.json({
        success: true,
        area,
        configured: true,
        events_in_area: 240,
        shows: area
          ? [
              show('1', '2026-12-10', 'Tool', 'watchlist'),
              show('2', '2026-12-20', 'Deftones', 'library'),
              show('3', '2027-01-05', 'Soen', 'recommended'),
            ]
          : [],
      }),
    ),
    http.get('*/api/discover/shows/places', () =>
      HttpResponse.json({
        success: true,
        places: [
          { label: 'Portland, Maine, United States', lat: 43.65, lon: -70.25, country_code: 'US' },
        ],
      }),
    ),
    http.put('*/api/discover/shows/area', async ({ request }) => {
      const body = await request.json();
      puts.push(body);
      return HttpResponse.json({ success: true, area: body });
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

describe('shows near you', () => {
  it('dates read as written and group by month', () => {
    expect(dateParts('2026-12-10')).toEqual({ day: '10', month: 'Dec', weekday: 'Thu' });
    const months = byMonth([
      show('1', '2026-12-10', 'A', 'library'),
      show('2', '2027-01-02', 'B', 'library'),
    ] as never);
    expect(months.map(([m]) => m)).toEqual(['December 2026', 'January 2027']);
  });

  it('lists the shows by month, each saying why, and filters by reason', async () => {
    wrap();
    expect(await screen.findByRole('region', { name: 'December 2026' })).toBeInTheDocument();
    const tool = document.querySelector('[data-show="1"]')!;
    expect(tool.textContent).toContain('On your watchlist');
    expect(tool.textContent).toContain('3 km');
    expect(screen.getByRole('link', { name: 'Add to calendar' }).getAttribute('href')).toContain(
      '/api/discover/shows.ics',
    );
    fireEvent.click(screen.getByRole('button', { name: /Recommended/ }));
    expect(document.querySelectorAll('[data-show]')).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Add to calendar' }).getAttribute('href')).toContain(
      'reason=recommended',
    );
  });

  it('with no area it asks where you are, and saves what you pick', async () => {
    area = null;
    wrap();
    const input = await screen.findByRole('searchbox', { name: 'City or postal code' });
    fireEvent.change(input, { target: { value: 'Portland' } });
    const opt = await screen.findByRole('option', { name: /Portland, Maine/ }, { timeout: 2000 });
    fireEvent.click(opt);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: '150' } });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Show me' }));
    });
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({
      label: 'Portland, Maine, United States',
      lat: 43.65,
      radius_km: 150,
    });
  });

  it('change lets you forget the area', async () => {
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: 'Change' }));
    const picker = screen.getByRole('region', { name: 'Your area' });
    await act(async () => {
      fireEvent.click(within(picker).getByRole('button', { name: 'Forget my area' }));
    });
    await waitFor(() => expect(puts).toEqual([{ area: null }]));
  });
});
