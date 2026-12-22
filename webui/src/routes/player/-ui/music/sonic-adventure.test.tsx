/**
 * a song's radio and a sonic adventure: from the song playing the radio
 * keeps it playing and replaces what came after it; from any other song the
 * song plays first with its radio behind it. a journey to a song the
 * analysis hasn't reached says so instead of playing, and one with a path
 * plays from where you started.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { setPlace } from '@/platform/place';

import type { PlayItem } from '../../-engine/types';

const api = vi.hoisted(() => ({
  radio: { kind: 'sonic', tracks: [] as unknown[] } as Record<string, unknown>,
  adventure: { kind: 'adventure', reason: null, tracks: [] as unknown[] } as Record<
    string,
    unknown
  >,
  playing: null as { type: string; id: string } | null,
  played: [] as PlayItem[][],
  replaced: [] as PlayItem[][],
  notes: [] as string[],
  asked: [] as Record<string, unknown>[],
  radios: [] as string[],
  saved: [] as unknown[],
}));

vi.mock('@/app/api-client', () => {
  const ok = (v: unknown) => ({ json: async () => v });
  return {
    apiClient: {
      post: (url: string, opts: { json: unknown }) => {
        api.saved.push([url, opts.json]);
        return ok({ id: 3 });
      },
      get: (url: string, opts?: { searchParams?: Record<string, unknown> }) => {
        if (url.startsWith('player/music/radio/')) {
          api.radios.push(url);
          return ok(api.radio);
        }
        if (url === 'player/music/adventure') {
          api.asked.push(opts?.searchParams ?? {});
          return ok(api.adventure);
        }
        if (url === 'library/v2/songs')
          return ok({
            songs: [{ id: 42, title: 'Angel', artist_name: 'Massive Attack', album_id: 9 }],
          });
        return ok({});
      },
    },
  };
});

vi.mock('../playback/use-player', () => ({
  getEngine: () => ({
    getState: () => ({ item: api.playing }),
    replaceUpcoming: (items: PlayItem[]) => api.replaced.push(items),
  }),
  playItems: (items: PlayItem[]) => api.played.push(items),
}));

vi.mock('../notice', () => ({ notify: (text: string) => api.notes.push(text) }));

const row = (id: number) => ({ track_id: id, title: `song ${id}`, artist: 'A', album_id: 9 });
const seed: PlayItem = { type: 'track', id: '5', title: 'Teardrop' };

beforeEach(() => {
  api.radio = { kind: 'sonic', tracks: [row(5), row(6), row(7)] };
  api.adventure = { kind: 'adventure', reason: null, tracks: [row(5), row(8), row(42)] };
  api.playing = null;
  api.played = [];
  api.replaced = [];
  api.notes = [];
  api.asked = [];
  api.radios = [];
  api.saved = [];
});

describe('song radio', () => {
  it('from the song playing, keeps it and replaces what came after', async () => {
    api.playing = { type: 'track', id: '5' };
    const { startRadio } = await import('./sonic-adventure');
    await startRadio(seed);
    expect(api.played).toEqual([]);
    expect(api.replaced[0].map((x) => x.id)).toEqual(['6', '7']);
    expect(api.notes).toEqual(['Sonic radio from Teardrop']);
  });

  it('from another song, plays it first with its radio behind', async () => {
    api.playing = { type: 'track', id: '99' };
    const { startRadio } = await import('./sonic-adventure');
    await startRadio(seed);
    expect(api.replaced).toEqual([]);
    expect(api.played[0].map((x) => x.id)).toEqual(['5', '6', '7']);
  });

  it('with no songs, says so and leaves the queue alone', async () => {
    api.radio = { kind: 'none', tracks: [] };
    const { startRadio } = await import('./sonic-adventure');
    await startRadio(seed);
    expect(api.played).toEqual([]);
    expect(api.replaced).toEqual([]);
    expect(api.notes).toEqual(['No radio from Teardrop yet']);
  });
});

describe('radio from an album, an artist or a playlist', () => {
  it('opens with the song the server picked, even while one of its songs plays', async () => {
    api.playing = { type: 'track', id: '5' };
    api.radio = { kind: 'sonic', seed: row(5), tracks: [row(6), row(7)] };
    const { startSetRadio } = await import('./sonic-adventure');
    await startSetRadio({ kind: 'album', id: '9' }, 'Mezzanine');
    expect(api.radios).toEqual(['player/music/radio/album/9']);
    expect(api.played[0].map((x) => x.id)).toEqual(['5', '6', '7']);
    // marked, so it goes on by itself
    expect(api.played[0].map((x) => x.radio)).toEqual([true, true, true]);
    expect(api.notes).toEqual(['Radio from Mezzanine']);
  });

  it('with nothing to go on with, says so and leaves the queue alone', async () => {
    api.radio = { kind: 'none', seed: null, tracks: [] };
    const { startSetRadio } = await import('./sonic-adventure');
    await startSetRadio({ kind: 'playlist', id: '3' }, 'Mix');
    expect(api.played).toEqual([]);
    expect(api.notes).toEqual(['No radio from Mix yet']);
  });

  it('a page’s button waits for the answer', async () => {
    api.radio = { kind: 'sonic', seed: row(5), tracks: [row(6)] };
    const { RadioButton } = await import('./sonic-adventure');
    render(<RadioButton from={{ kind: 'artist', id: '12' }} title="Portishead" />);
    const button = screen.getByRole('button', { name: 'Start radio' });
    fireEvent.click(button);
    expect(button).toBeDisabled();
    await waitFor(() => expect(button).toBeEnabled());
    expect(api.radios).toEqual(['player/music/radio/artist/12']);
    expect(api.notes).toEqual(['Radio from Portishead']);
  });

  it('is in the menu of an artist’s and an album’s card, and not at a friend’s', async () => {
    const { ContextMenuHost, closeContextMenu, inferContextTargetFromCard, openContextMenu } =
      await import('../context-menu');
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ContextMenuHost />
      </QueryClientProvider>,
    );
    const start = (title: string, href: string) => {
      act(() =>
        openContextMenu(inferContextTargetFromCard({ clientX: 1, clientY: 1 }, { title, href })),
      );
      return screen.queryByRole('menuitem', { name: 'Start radio' });
    };
    fireEvent.click(start('Portishead', '/player/music/artist/12')!);
    fireEvent.click(start('Dummy', '/player/music/album/13')!);
    await waitFor(() => expect(api.radios).toHaveLength(2));
    expect(api.radios).toEqual(['player/music/radio/artist/12', 'player/music/radio/album/13']);
    expect(start('Trip hop', '/player/music/genre/trip-hop')).toBeNull();
    setPlace({ id: 2, name: 'Friend' });
    expect(start('Dummy', '/player/music/album/13')).toBeNull();
    expect(screen.getByRole('menu')).toBeInTheDocument();
    act(() => closeContextMenu());
    setPlace(null);
  });

  it('a song has a radio and an adventure at home, neither at a friend’s', async () => {
    const { ContextMenuHost, closeContextMenu, openContextMenu } = await import('../context-menu');
    const { SongActions } = await import('./song-actions');
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const show = () => {
      const view = render(
        <QueryClientProvider client={client}>
          <ContextMenuHost />
          <SongActions item={seed} journeys />
        </QueryClientProvider>,
      );
      act(() =>
        openContextMenu({ kind: 'track', id: '5', title: 'Teardrop', owned: true, x: 1, y: 1 }),
      );
      const names = [...screen.getAllByRole('menuitem'), ...screen.getAllByRole('button')]
        .map((el) => el.getAttribute('aria-label') ?? el.textContent ?? '')
        .filter((name) => /radio|adventure/i.test(name));
      act(() => closeContextMenu());
      view.unmount();
      return names;
    };
    expect(show()).toEqual([
      'Start radio',
      'Sonic adventure',
      'Start radio from this song',
      'Sonic adventure from this song',
    ]);
    setPlace({ id: 2, name: 'Friend' });
    expect(show()).toEqual([]);
    setPlace(null);
  });
});

describe('sonic adventure', () => {
  async function pickAngel() {
    const { AdventureHost, openAdventure } = await import('./sonic-adventure');
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <AdventureHost />
      </QueryClientProvider>,
    );
    act(() => openAdventure(seed));
    fireEvent.change(screen.getByLabelText('Find the song to end on'), {
      target: { value: 'angel' },
    });
    fireEvent.click(await screen.findByText('Angel'));
  }

  it('shows the way there, then plays it from where you started', async () => {
    await pickAngel();
    const way = await screen.findByRole('list', { name: 'The way there' });
    expect([...way.querySelectorAll('li')].map((x) => x.textContent)).toEqual([
      'Teardrop',
      'song 8A',
      'song 42A',
    ]);
    expect(api.played).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    await waitFor(() => expect(api.played.length).toBe(1));
    expect(api.played[0].map((x) => x.id)).toEqual(['5', '8', '42']);
    expect(api.played[0][0]).toBe(seed);
    expect(api.notes).toEqual(['Sonic adventure to Angel: 3 songs']);
    expect(screen.queryByLabelText('Find the song to end on')).toBeNull();
  });

  it('another way steers round the songs of the ones before', async () => {
    await pickAngel();
    api.adventure = { kind: 'adventure', tracks: [row(5), row(11), row(42)] };
    fireEvent.click(await screen.findByRole('button', { name: 'Another way' }));
    expect(await screen.findByText('song 11')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Another way' }));
    await waitFor(() => expect(api.asked).toHaveLength(3));
    expect(api.asked.map((x) => x.avoid)).toEqual([undefined, '8', '8,11']);
  });

  it('a longer way starts afresh and stays chosen', async () => {
    await pickAngel();
    expect(await screen.findByRole('button', { name: '12 songs' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    fireEvent.click(screen.getByRole('button', { name: '20 songs' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '20 songs' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );
    expect(api.asked[1]).toEqual({ from: '5', to: '42', steps: 20 });
  });

  it('keeps it as a playlist of exactly those songs', async () => {
    await pickAngel();
    fireEvent.click(await screen.findByRole('button', { name: 'Save as playlist' }));
    await waitFor(() => expect(api.notes).toEqual(['Saved as Teardrop to Angel']));
    const [url, body] = api.saved[0] as [string, { name: string; tracks: { title: string }[] }];
    expect(url).toBe('user-playlists');
    expect(body.name).toBe('Teardrop to Angel');
    expect(
      body.tracks.map((x) => [x.title, (x as { lib2_track_id?: number }).lib2_track_id]),
    ).toEqual([
      ['Teardrop', 5],
      ['song 8', 8],
      ['song 42', 42],
    ]);
    expect(api.played).toEqual([]);
  });

  it("says the analysis hasn't reached a song instead of playing", async () => {
    api.adventure = { kind: 'none', reason: 'not_analysed', tracks: [] };
    await pickAngel();
    expect(await screen.findByRole('status')).toHaveTextContent(/analysis hasn't reached/);
    expect(api.played).toEqual([]);
  });
});
