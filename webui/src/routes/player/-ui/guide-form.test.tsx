/**
 * make a channel: start from a starter, pick shows, films and YouTube
 * channels by searching, say how often each airs, see the server's preview,
 * save. a channel made before picks keeps airing the way it did when changed.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { SavedChannel } from '../-lib/channels';
import type { VideoCatalog } from '../-player.types';

const calls: { method: string; url: string; body?: unknown }[] = [];

vi.mock('@/app/api-client', () => {
  const run = (method: string) => (url: string, opts?: { json?: unknown }) => {
    calls.push({ method, url, body: opts?.json });
    return {
      json: async () => {
        if (url === 'player/guide/channels/preview')
          return {
            count: 42,
            hours: 31,
            blurb: '1 show, 1 YouTube channel',
            art: [],
            base_s: '1797148800',
            programs: [
              [0, 1800, 'episode', '9001', 1, 'Bluey', 'S1 E1', null, 0, null],
              [1800, 2400, 'youtube', 'v1', null, 'Sesame clip', 'Sesame Street', null, 0, null],
            ],
          };
        return { channel: { id: 'c1', scope: 'mine', spec: opts?.json } };
      },
    };
  };
  return {
    apiClient: { get: run('GET'), post: run('POST'), put: run('PUT'), delete: run('DELETE') },
    readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
  };
});

import { ChannelForm, pickables, searchPickables } from './guide-form';

const CATALOG = {
  movies: [
    {
      id: 7,
      title: 'Blue Velvet',
      year: 1986,
      studio: 'De Laurentiis',
      has_poster: false,
      genres: ['Drama'],
    },
    { id: 8, title: 'Close Encounters', year: 1977, studio: null, has_poster: false, genres: [] },
  ],
  shows: [
    {
      id: 1,
      title: 'Bluey',
      year: 2018,
      network: 'ABC Kids',
      episode_count: 150,
      has_poster: false,
      episodes: [],
      genres: ['Animation'],
    },
    {
      id: 2,
      title: 'Seinfeld',
      year: 1989,
      network: 'NBC',
      episode_count: 180,
      has_poster: false,
      episodes: [],
      genres: ['Comedy'],
    },
  ],
  youtube: [
    {
      id: 'v1',
      youtube_id: 'v1',
      title: 'a',
      thumbnail_url: null,
      channel_id: 'UCs',
      channel_title: 'Sesame Street',
    },
    {
      id: 'v2',
      youtube_id: 'v2',
      title: 'b',
      thumbnail_url: null,
      channel_id: 'UCs',
      channel_title: 'Sesame Street',
    },
  ],
} as unknown as VideoCatalog;

function mount(editing: SavedChannel | null = null) {
  const onSaved = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ChannelForm
        catalog={CATALOG}
        editing={editing}
        canServer={false}
        onSaved={onSaved}
        onCancel={() => {}}
      />
    </QueryClientProvider>,
  );
  return onSaved;
}

afterEach(() => {
  calls.length = 0;
});

describe('finding something to pick', () => {
  it('finds shows, films and youtube channels, starts-with first, skipping what is on', () => {
    const all = pickables(CATALOG);
    expect(all.find((p) => p.type === 'youtube')).toMatchObject({ id: 'UCs', detail: '2 videos' });
    expect(searchPickables(all, 'blu', []).map((p) => p.title)).toEqual(['Bluey', 'Blue Velvet']);
    expect(searchPickables(all, 'se', []).map((p) => p.title)).toEqual([
      'Seinfeld',
      'Sesame Street',
      'Close Encounters',
    ]);
    expect(searchPickables(all, 'street', []).map((p) => p.type)).toEqual(['youtube']);
    expect(searchPickables(all, 'blu', [{ type: 'show', id: 1 }]).map((p) => p.title)).toEqual([
      'Blue Velvet',
    ]);
  });
});

describe('make a channel', () => {
  it('picks a show and a youtube channel, previews it and saves it', async () => {
    const onSaved = mount();
    fireEvent.click(screen.getByRole('button', { name: /Pick my own/ }));
    const search = screen.getByLabelText('Add a show, film or YouTube channel');
    fireEvent.change(search, { target: { value: 'blu' } });
    fireEvent.click(screen.getByRole('option', { name: /Bluey/ }));
    fireEvent.change(search, { target: { value: 'sesame' } });
    fireEvent.keyDown(search, { key: 'Enter' });
    fireEvent.click(
      within(screen.getByRole('group', { name: 'How often Bluey airs' })).getByText('More'),
    );

    await waitFor(() => expect(screen.getByText('Sesame clip')).toBeTruthy());
    expect(screen.getByText(/42 to air/)).toBeTruthy();
    const asked = calls.filter((c) => c.url === 'player/guide/channels/preview').at(-1);
    expect((asked!.body as { spec: { picks: unknown } }).spec.picks).toEqual([
      { type: 'show', id: 1, weight: 3 },
      { type: 'youtube', id: 'UCs', weight: 2 },
    ]);

    fireEvent.click(screen.getByRole('button', { name: 'Make it' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const saved = calls.find((c) => c.method === 'POST' && c.url === 'player/guide/channels');
    const body = saved?.body as { scope: string; spec: Record<string, unknown> };
    expect(body.scope).toBe('mine');
    expect(body.spec).toMatchObject({
      name: 'Bluey',
      kinds: [],
      picks: [
        { type: 'show', id: 1, weight: 3 },
        { type: 'youtube', id: 'UCs', weight: 2 },
      ],
      air: { rotate: true, blocks: 1, daypart: false },
    });
    expect(body.spec.exclude).toBeUndefined();
  });

  it('wont make an empty channel', () => {
    mount();
    fireEvent.click(screen.getByRole('button', { name: /Pick my own/ }));
    expect((screen.getByRole('button', { name: 'Make it' }) as HTMLButtonElement).disabled).toBe(
      true,
    );
    expect(screen.getByText('Add something to put on it')).toBeTruthy();
  });

  it('a starter fills in the rules and how it airs', () => {
    mount();
    fireEvent.click(screen.getByRole('button', { name: /Saturday morning cartoons/ }));
    expect((screen.getByLabelText('Name') as HTMLInputElement).value).toBe('Saturday morning');
    const backToBack = screen.getByRole('group', { name: 'Episodes back to back' });
    expect(within(backToBack).getByText('2').getAttribute('aria-pressed')).toBe('true');
    expect(
      within(screen.getByRole('group', { name: 'Kids' }))
        .getByRole('button')
        .getAttribute('aria-pressed'),
    ).toBe('true');
  });
});

describe('changing a channel', () => {
  it('one made before picks keeps airing as it did, and can be saved as a copy', async () => {
    const onSaved = mount({
      id: 'old1',
      scope: 'server',
      spec: { name: 'Comedy', kinds: ['tv'], genres: ['Comedy'] },
    } as unknown as SavedChannel);
    expect(
      within(screen.getByRole('group', { name: 'Films' }))
        .getByText('Evenings only')
        .getAttribute('aria-pressed'),
    ).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Save a copy' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const saved = calls.find((c) => c.method === 'POST' && c.url === 'player/guide/channels');
    const body = saved?.body as { scope: string; spec: Record<string, unknown> };
    expect(body.scope).toBe('server');
    expect(body.spec).toMatchObject({
      name: 'Comedy (copy)',
      kinds: ['tv'],
      air: { daypart: true, rotate: true },
    });
    expect(calls.some((c) => c.method === 'PUT')).toBe(false);
  });
});
