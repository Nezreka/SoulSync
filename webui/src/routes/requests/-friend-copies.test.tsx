import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import {
  copyCount,
  FriendCopies,
  type FriendCopiesData,
  groupCopies,
  type InCopy,
  type OutCopy,
} from './-ui/friend-copies';

const out = (id: string, more: Partial<OutCopy> = {}): OutCopy => ({
  id,
  kind: 'movie',
  title: 'The Wild Robot',
  subtitle: '2024',
  quality: '1080p',
  size: 4 * 1073741824,
  state: 'asked',
  sent: 0,
  sending: false,
  kbps: null,
  friend: { id: 3, name: "Alex's place" },
  art: null,
  ...more,
});
const inn = (ref: string, more: Partial<InCopy> = {}): InCopy => ({
  ref,
  friend_id: 3,
  friend_name: "Alex's place",
  kind: 'track',
  title: 'Mogwai Fear Satan',
  subtitle: 'Mogwai · Young Team',
  size: 1e8,
  state: 'asked',
  note: '',
  got: 0,
  kbps: null,
  ...more,
});
const ep = (id: string, n: number, more: Partial<OutCopy> = {}) =>
  out(id, { kind: 'episode', title: 'Severance', subtitle: `S01E0${n}`, ...more });

const data = (more: {
  out?: Partial<FriendCopiesData['out']>;
  in?: Partial<FriendCopiesData['in']>;
}): FriendCopiesData => ({
  out: { asked: [], going: [], past: [], ...more.out },
  in: { waiting: [], going: [], past: [], ...more.in },
});

let posts: [string, unknown][];
beforeEach(() => {
  posts = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') posts.push([String(url), JSON.parse(init.body as string)]);
      return new Response(JSON.stringify({ success: true }), { status: 200 });
    }),
  );
  Object.assign(window, { showToast: vi.fn() });
});
afterEach(() => vi.unstubAllGlobals());

const draw = (tab: Parameters<typeof FriendCopies>[0]['tab'], d: FriendCopiesData) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <FriendCopies tab={tab} data={d} />
    </QueryClientProvider>,
  );

describe('friends’ copies on the Requests page', () => {
  it('answers a whole show at once', async () => {
    draw('waiting', data({ out: { asked: [ep('a', 1), ep('b', 2), out('m')] } }));
    expect(screen.getByText('2 episodes · 8.0 GB')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: "Send Alex's place Severance" }));
    await waitFor(() =>
      expect(posts).toEqual([['/api/friend-copies/decide', { ids: ['a', 'b'], allow: true }]]),
    );
    fireEvent.click(
      screen.getByRole('button', { name: "Decline The Wild Robot for Alex's place" }),
    );
    await waitFor(() => expect(posts[1][1]).toEqual({ ids: ['m'], allow: false }));
  });

  it('shows how far a copy is, and stops it', async () => {
    const going = ep('b', 2, { state: 'allowed', sending: true, sent: 1073741824, kbps: 5400 });
    draw('on-the-way', data({ out: { going: [ep('a', 1, { state: 'allowed' }), going] } }));
    expect(screen.getByText('Sending 25% at 5.4 Mbps')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Stop sending Severance' }));
    await waitFor(() =>
      expect(posts.map(([url]) => url)).toEqual([
        '/api/friend-copies/a/stop',
        '/api/friend-copies/b/stop',
      ]),
    );
  });

  it('shows what we asked for, and lets it go', async () => {
    draw('waiting', data({ in: { waiting: [inn('f1'), inn('f2', { title: 'Tracy' })] } }));
    expect(screen.getByText('Young Team')).toBeInTheDocument();
    expect(screen.getByText("Waiting for Alex's place")).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel the copy of Young Team' }));
    await waitFor(() => expect(posts).toHaveLength(2));
  });

  it('puts every copy in one tab, and counts lines, not files', () => {
    const d = data({
      out: { asked: [ep('a', 1), ep('b', 2)], past: [out('x', { state: 'refused' })] },
      in: { past: [inn('f1', { state: 'done' }), inn('f2', { state: 'failed' })] },
    });
    expect(
      (['waiting', 'on-the-way', 'available', 'declined', 'all', 'pick'] as const).map((t) =>
        copyCount(t, d),
      ),
    ).toEqual([1, 0, 1, 2, 4, 0]);
    expect(copyCount('all', undefined)).toBe(0);
  });

  it('keeps two friends apart', () => {
    expect(
      groupCopies([ep('a', 1), ep('b', 2, { friend: { id: 4, name: 'Sam' } })]).map(
        (g) => g.rows.length,
      ),
    ).toEqual([1, 1]);
  });
});
