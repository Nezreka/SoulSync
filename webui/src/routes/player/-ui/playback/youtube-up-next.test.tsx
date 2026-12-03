/**
 * youtube plays on like an episode does: one video played on its own asks
 * the server for its channel's next ones (core/player/youtube.up_next) and
 * they queue after it. a queue someone picked plays as picked, and a card
 * click plays that one video, never the rest of its row (a row of latest
 * uploads mixes channels).
 */

import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlayItem } from '../../-engine/types';
import type { YtVideo } from '../../-player.types';

const calls: string[] = [];
let reply: unknown = {};

vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (url: string) => {
      calls.push(url);
      return { json: async () => reply };
    },
  },
  readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
}));

const engine = {
  queue: [] as PlayItem[],
  playItems: vi.fn((items: PlayItem[], start = 0) => {
    engine.queue = [...items];
    engine.current = items[start] ?? null;
  }),
  append: vi.fn((items: PlayItem[]) => {
    engine.queue = [...engine.queue, ...items];
  }),
  current: null as PlayItem | null,
  getState: () => ({ item: engine.current, queue: { items: engine.queue, index: 0 } }),
  subscribe: () => () => {},
  saveNow: () => {},
  toggleShuffle: vi.fn(),
};

vi.mock('../../-engine/engine', () => ({
  PlayerEngine: function PlayerEngine() {
    return engine;
  },
}));
vi.mock('../../-engine/browser', () => ({ browserDeps: () => ({}) }));
vi.mock('../../-engine/queue-sync', () => ({ installQueueSync: () => {} }));

import { upNextFor } from '../../-lib/video-playlists';
import { playItems } from './use-player';
import { openVideoFrom, useYoutubePlay } from './youtube';

const yt = (id: string, channel = 'UCa', downloaded = true): YtVideo => ({
  id,
  title: id.toUpperCase(),
  channel_id: channel,
  channel_title: 'Chan A',
  thumbnail: `https://i.ytimg.com/vi/${id}/mqdefault.jpg`,
  duration_seconds: 600,
  published_at: '2026-02-01',
  views: 1,
  downloaded,
});

const item = (id: string): PlayItem => ({ type: 'youtube', id, title: id, parentId: 'UCa' });

const flush = () => act(async () => new Promise((r) => setTimeout(r, 0)));

beforeEach(() => {
  calls.length = 0;
  engine.queue = [];
  engine.current = null;
  engine.playItems.mockClear();
  engine.append.mockClear();
  reply = {
    success: true,
    reason: 'next_video',
    label: 'Chan A',
    items: [
      {
        item_type: 'youtube',
        item_id: 'a3',
        title: 'A3',
        subtitle: 'Chan A',
        artwork: 'https://i.ytimg.com/vi/a3/mqdefault.jpg',
        duration_s: 750,
        parent_id: 'UCa',
        parent_title: 'Chan A',
      },
    ],
  };
});

describe('upNextFor', () => {
  it('follows one episode, movie or youtube video played on its own', () => {
    expect(upNextFor([item('a2')])).toEqual({ type: 'youtube', id: 'a2' });
    expect(upNextFor([{ type: 'episode', id: '9', title: 'x' }])).toEqual({
      type: 'episode',
      id: '9',
    });
  });

  it('leaves a picked queue, the guide and music alone', () => {
    expect(upNextFor([item('a2'), item('a3')])).toBeNull();
    expect(upNextFor([item('a2')], true)).toBeNull();
    expect(upNextFor([{ type: 'track', id: '1', title: 'x' }])).toBeNull();
  });
});

describe('playItems', () => {
  it("queues the channel's next video after a youtube video", async () => {
    playItems([item('a2')]);
    await flush();
    expect(calls).toEqual(['player/up-next/youtube/a2']);
    expect(engine.append).toHaveBeenCalledTimes(1);
    const [next] = engine.append.mock.calls[0][0];
    expect(next).toMatchObject({
      type: 'youtube',
      id: 'a3',
      title: 'A3',
      subtitle: 'Chan A',
      duration: 750,
      parentId: 'UCa',
      parentTitle: 'Chan A',
      href: '/player/youtube/UCa?video=a3',
    });
    // the card's art goes through the video side's image proxy like the channel page's
    expect(next.backdrop).toContain('/api/video/img?u=');
  });

  it('a queue someone picked wins: nothing is asked or added', async () => {
    playItems([item('a2'), item('b1')]);
    await flush();
    expect(calls).toEqual([]);
    expect(engine.append).not.toHaveBeenCalled();
  });
});

describe('a youtube card click', () => {
  it('plays that video alone and lets the channel decide what follows', async () => {
    const row = [yt('a2'), yt('b9', 'UCb'), yt('a1')];
    const { result } = renderHook(() => useYoutubePlay());
    act(() => openVideoFrom(result.current[0], row)({ key: 'yt:a2' } as never));
    await flush();
    expect(engine.playItems).toHaveBeenCalledTimes(1);
    expect(engine.playItems.mock.calls[0][0].map((i: PlayItem) => i.id)).toEqual(['a2']);
    expect(calls).toEqual(['player/up-next/youtube/a2']);
    expect(engine.queue.map((i) => i.id)).toEqual(['a2', 'a3']);
  });
});
