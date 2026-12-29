/** several songs of any list at once: ticked, then played, queued or put on a playlist */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { PlayItem } from '../../-engine/types';

import { TrackList, type TrackRow } from './track-list';

const h = vi.hoisted(() => ({
  playItems: vi.fn(),
  playNext: vi.fn(),
  append: vi.fn(),
  add: vi.fn(),
  notify: vi.fn(),
  place: null as unknown,
  playing: null as unknown,
}));
vi.mock('../playback/use-player', () => ({
  getEngine: () => ({ playNext: h.playNext, append: h.append }),
  playItems: h.playItems,
  usePlayer: () => ({ item: h.playing, status: 'playing' }),
}));
vi.mock('./add-to-playlist', () => ({ openAddToPlaylist: h.add }));
vi.mock('../notice', () => ({ notify: h.notify }));
vi.mock('@/platform/place', async (load) => ({
  ...(await load<object>()),
  currentPlace: () => h.place,
}));
vi.mock('@/app/api-client', () => ({
  refusalText: async (_e: unknown, fallback: string) => fallback,
  readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
  apiClient: { get: () => ({ json: async () => ({ yours: [], mirrored: [] }) }) },
}));

const song = (n: number): TrackRow => ({
  key: `k${n}`,
  title: `Song ${n}`,
  trackId: n,
  artist: 'Band',
  song: { title: `Song ${n}`, artist: 'Band', lib2_track_id: n },
});
const online = { type: 'track', id: 'o:4', title: 'Song 4', subtitle: 'Band' } as PlayItem;
const ROWS: TrackRow[] = [
  song(1),
  song(2),
  song(3),
  { key: 'k4', title: 'Song 4', trackId: null, artist: 'Band', missing: online },
  { key: 'k5', title: 'Song 5', trackId: null, artist: 'Band' },
];

const onPlay = vi.fn();
const show = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TrackList rows={ROWS} onPlay={onPlay} />
    </QueryClientProvider>,
  );
const tick = (n: number, more = {}) =>
  fireEvent.click(screen.getByRole('checkbox', { name: `Select Song ${n}` }), more);
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const ids = (items: PlayItem[]) => items.map((x) => x.id);

describe('picking several songs of a list', () => {
  afterEach(() => {
    vi.clearAllMocks();
    h.place = null;
    h.playing = null;
  });

  it('has no bar until a song is ticked, and none after Done', () => {
    show();
    expect(screen.queryByRole('toolbar')).toBeNull();
    tick(2);
    expect(screen.getByRole('toolbar')).toHaveTextContent('1 selected');
    press('Done');
    expect(screen.queryByRole('toolbar')).toBeNull();
  });

  it('plays the ticked ones in the order of the list', () => {
    show();
    tick(3);
    tick(1);
    press('Play');
    expect(ids(h.playItems.mock.calls[0][0])).toEqual(['1', '3']);
    expect(screen.queryByRole('toolbar')).toBeNull();
  });

  it('shift takes everything between, a song you don’t have plays from where it is, and one that can’t play is left out', () => {
    h.playing = { type: 'track', id: '9' };
    show();
    tick(2);
    tick(5, { shiftKey: true });
    expect(screen.getByRole('toolbar')).toHaveTextContent('4 selected');
    press('Play next');
    expect(ids(h.playNext.mock.calls[0][0])).toEqual(['2', '3', 'o:4']);
    expect(h.notify).toHaveBeenCalledWith('3 songs up next');
  });

  it('while ticking, a click on a row ticks it instead of playing it', () => {
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Play Song 1' }), { ctrlKey: true });
    fireEvent.click(screen.getByRole('button', { name: 'Select Song 3' }));
    expect(onPlay).not.toHaveBeenCalled();
    press('Add to queue');
    expect(ids(h.append.mock.calls[0][0])).toEqual(['1', '3']);
  });

  it('puts them on a playlist', () => {
    show();
    tick(1);
    tick(4);
    press('Add to playlist');
    expect(h.add.mock.calls[0][0]).toMatchObject([
      { title: 'Song 1', artist: 'Band', lib2_track_id: 1 },
      { title: 'Song 4', artist: 'Band' },
    ]);
  });

  it('a friend’s songs join no playlist of yours', () => {
    h.place = { friend: 1 };
    show();
    tick(1);
    expect(screen.queryByRole('button', { name: 'Add to playlist' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Add to queue' })).toBeEnabled();
  });
});
