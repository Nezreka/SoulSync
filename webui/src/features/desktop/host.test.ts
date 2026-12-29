import { QueryClient } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { DesktopAsk } from '@/platform/desktop';

const h = vi.hoisted(() => ({
  state: { item: null as unknown, queue: { items: [] as unknown[], index: -1 } },
  jump: vi.fn(),
  playNext: vi.fn(),
  playItems: vi.fn(),
  heard: [] as (() => void)[],
  sides: null as ((side: 'player' | 'manager' | null) => void) | null,
}));
vi.mock('@/routes/player/-ui/playback/use-player', () => ({
  getEngine: () => ({
    getState: () => h.state,
    jump: h.jump,
    playNext: h.playNext,
    subscribe: (l: () => void) => (h.heard.push(l), () => undefined),
  }),
  playItems: h.playItems,
}));
vi.mock('@/routes/player/-ui/playback/album-queue', () => ({
  fetchAlbumQueue: async (_c: unknown, id: number) => ({
    items: id === 404 ? [] : [{ type: 'track', id: '1', title: `from album ${id}` }],
  }),
}));
vi.mock('../playback/one-at-a-time', () => ({
  onSides: (hear: typeof h.sides) => ((h.sides = hear), () => undefined),
}));

import { installDesktop, queueNow, take } from './host';

const client = new QueryClient();
const item = (id: string) => ({
  type: 'track',
  id,
  title: `song ${id}`,
  subtitle: 'someone',
  artwork: `/art/${id}`,
});

beforeEach(() => {
  h.state = { item: null, queue: { items: [], index: -1 } };
  h.heard = [];
  vi.clearAllMocks();
  window.showToast = vi.fn();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('what the mini player asks for', () => {
  it('plays a found song, and puts one behind this one', async () => {
    const song = { id: 5, title: 'Harbour', artist_name: 'The Lanterns', album_id: 2 };
    await take({ song }, client);
    expect(h.playItems).toHaveBeenCalledWith([expect.objectContaining({ id: '5' })]);
    h.state.item = item('9');
    await take({ album: 3, after: true }, client);
    expect(h.playNext).toHaveBeenCalledWith([expect.objectContaining({ title: 'from album 3' })]);
  });

  it('has nothing to put it behind: it plays', async () => {
    await take({ album: 3, after: true }, client);
    expect(h.playItems).toHaveBeenCalled();
  });

  it('says so when an album has no song here', async () => {
    await take({ album: 404 }, client);
    expect(h.playItems).not.toHaveBeenCalled();
    expect(window.showToast).toHaveBeenCalled();
  });

  it('jumps in the queue that plays', async () => {
    window.npQueueJump = vi.fn();
    await take({ jump: 3, side: 'manager' }, client);
    await take({ jump: 4, side: 'player' }, client);
    expect(window.npQueueJump).toHaveBeenCalledWith(3);
    expect(h.jump).toHaveBeenCalledWith(4);
  });
});

describe('what it gets to know', () => {
  it('the songs after this one, with addresses that work from anywhere', () => {
    h.state.queue = { items: [item('1'), item('2'), item('3')], index: 0 };
    expect(queueNow('player').next).toEqual([
      { title: 'song 2', artist: 'someone', art: `${location.origin}/art/2`, index: 1 },
      { title: 'song 3', artist: 'someone', art: `${location.origin}/art/3`, index: 2 },
    ]);
    window.npQueueNext = () => [{ title: 'dock', artist: 'a', art: '', index: 7 }];
    expect(queueNow('manager').next).toEqual([{ title: 'dock', artist: 'a', art: '', index: 7 }]);
    expect(queueNow(null).next).toEqual([]);
  });

  it('is told once per change, not every second of a song', () => {
    vi.useFakeTimers();
    const call = vi.fn();
    let ask: ((ask: DesktopAsk) => void) | null = null;
    vi.stubGlobal('soulsyncDesktop', {
      call,
      onAsk: (hear: typeof ask) => ((ask = hear), () => undefined),
    });
    const off = installDesktop(client);
    expect(ask).not.toBeNull();
    vi.advanceTimersByTime(500);
    expect(call).toHaveBeenCalledTimes(1);
    h.state.queue = { items: [item('1'), item('2')], index: 0 };
    h.sides?.('player');
    vi.advanceTimersByTime(500);
    expect(call).toHaveBeenCalledTimes(2);
    for (let i = 0; i < 20; i++) {
      h.heard.forEach((l) => l());
      vi.advanceTimersByTime(500);
    }
    expect(call).toHaveBeenCalledTimes(2);
    off();
  });

  it('does nothing in a browser', () => {
    expect(installDesktop(client)).toBeTypeOf('function');
    expect(h.heard).toHaveLength(0);
  });
});
