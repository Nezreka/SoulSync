/**
 * youtube gets the watched tools a show has: a video's menu marks it
 * watched or not, a channel page marks every video (after asking) and can
 * show just what's left, and a channel card says how many are left.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { YtChannel, YtVideo } from '../-player.types';

import { ytChannelCard, ytVideoCard } from '../-lib/rails';
import { channelMarkWords, ytCardWatched } from './youtube-watched';

const calls: { method: string; url: string; body?: unknown }[] = [];
let search: { show?: string } = {};

const video = (id: string, patch: Partial<YtVideo> = {}): YtVideo => ({
  id,
  title: `Video ${id}`,
  channel_id: 'UC1',
  channel_title: 'Chan',
  thumbnail: `https://i.ytimg.com/vi/${id}/mqdefault.jpg`,
  duration_seconds: 600,
  published_at: '2026-11-01',
  views: null,
  downloaded: true,
  ...patch,
});

const CHANNEL = {
  channel: { id: 'UC1', title: 'Chan', followed: true, downloaded_count: 3 },
  videos: [video('a', { watched: true }), video('b'), video('c', { position_seconds: 60 })],
};

vi.mock('@/app/api-client', () => {
  const run = (method: string) => (url: string, opts?: { json?: unknown }) => {
    calls.push({ method, url, body: opts?.json });
    const body = url.startsWith('player/youtube/channel/') ? CHANNEL : { count: 3 };
    return { json: async () => body };
  };
  return {
    refusalText: async (_e: unknown, fallback: string) => fallback,
    readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
    apiClient: { get: run('GET'), post: run('POST'), put: run('PUT'), delete: run('DELETE') },
  };
});
vi.mock('@tanstack/react-router', () => ({
  createFileRoute: () => (opts: Record<string, unknown>) => ({
    options: opts,
    useParams: () => ({ channelId: 'UC1' }),
    useSearch: () => search,
  }),
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));
vi.mock('./sections', () => ({
  useSections: () => ({ video: true, movies: true, tv: true }),
}));

async function mountChannel() {
  const { Route } = await import('../youtube/$channelId');
  const Page = (Route as unknown as { options: { component: () => React.ReactNode } }).options
    .component;
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Page />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  calls.length = 0;
  search = {};
});

describe('youtube watched', () => {
  it("a video card's menu goes by its own check", () => {
    expect(ytCardWatched(ytVideoCard(video('a', { watched: true })))).toEqual({
      id: 'a',
      watched: true,
    });
    expect(ytCardWatched(ytVideoCard(video('b')))).toEqual({ id: 'b', watched: false });
    // home's row cards are youtube: keys, the check is the watched one there
    expect(ytCardWatched({ key: 'youtube:z', title: 'z', shape: 'wide', have: 'Watched' })).toEqual(
      { id: 'z', watched: true },
    );
    // a continue card has mark as finished already, a channel card isn't a video
    expect(
      ytCardWatched({
        key: 'youtube:z',
        title: 'z',
        shape: 'wide',
        source: { itemType: 'youtube', itemId: 'z' },
      }),
    ).toBeNull();
    expect(ytCardWatched({ key: 'ytc:UC1', title: 'c', shape: 'square' })).toBeNull();
  });

  it('a channel card says how many are left, and checks once none are', () => {
    const c = (patch: Partial<YtChannel>): YtChannel => ({
      id: 'UC1',
      title: 'Chan',
      followed: true,
      downloaded_count: 2,
      video_count: 40,
      ...patch,
    });
    const some = ytChannelCard(c({ unwatched_count: 12 }));
    expect(some.badge).toBe('12');
    expect(some.subtitle).toContain('12 unwatched');
    expect(some.have).toBeUndefined();
    const none = ytChannelCard(c({ unwatched_count: 0 }));
    expect(none.badge).toBeUndefined();
    expect(none.have).toBe('All watched');
    // an older server sends no count: the card looks like before
    expect(ytChannelCard(c({})).badge).toBeUndefined();
    expect(ytChannelCard(c({})).have).toBeUndefined();
    expect(ytChannelCard(c({ unwatched_count: 1500 })).badge).toBe('999+');
  });

  it('marking the channel flips once everything is watched', () => {
    expect(channelMarkWords(3, 10).label).toBe('Mark all watched');
    expect(channelMarkWords(0, 10).label).toBe('Mark all unwatched');
    expect(channelMarkWords(0, 0).allWatched).toBe(false);
  });

  it('the channel page marks every video only after it asks', async () => {
    await mountChannel();
    const button = await screen.findByRole('button', { name: 'Mark all watched' });
    expect(screen.getByText('2 unwatched')).toBeTruthy();
    fireEvent.click(button);
    expect(calls.some((c) => c.url === 'player/watched')).toBe(false);
    const dialog = screen.getByRole('dialog', { name: 'Mark the channel watched?' });
    fireEvent.click(dialog.querySelector('footer button:last-child') as HTMLElement);
    await waitFor(() => expect(calls.some((c) => c.url === 'player/watched')).toBe(true));
    const sent = calls.find((c) => c.url === 'player/watched')!;
    expect(sent.method).toBe('POST');
    expect(sent.body).toMatchObject({
      item_type: 'youtube_channel',
      item_id: 'UC1',
      watched: true,
    });
  });

  it("a video's menu on the channel page marks it unwatched", async () => {
    const { ContextMenuHost } = await import('./context-menu');
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ContextMenuHost />
      </QueryClientProvider>,
    );
    await mountChannel();
    await screen.findByRole('button', { name: 'Mark all watched' });
    // the "all videos" grid: the watched one first
    const card = screen.getAllByRole('button', { name: 'Video a' }).at(-1)!;
    fireEvent.contextMenu(card);
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Mark unwatched' }));
    await waitFor(() => expect(calls.some((c) => c.url === 'player/watched')).toBe(true));
    expect(calls.find((c) => c.url === 'player/watched')!.body).toMatchObject({
      item_type: 'youtube',
      item_ids: ['a'],
      watched: false,
    });
  });

  it("the channel's unwatched tab leaves out what's watched", async () => {
    search = { show: 'unwatched' };
    await mountChannel();
    const tab = await screen.findByRole('tab', { name: 'Unwatched 2' });
    expect(tab.getAttribute('aria-selected')).toBe('true');
    expect(screen.queryAllByText('Video a').length).toBe(0);
    expect(screen.getAllByText('Video b').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Video c').length).toBeGreaterThan(0);
  });
});
