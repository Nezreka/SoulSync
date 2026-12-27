import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import { AddByLink, SharedFollows } from './shared-follows';

// player links ride the router; a plain anchor stands in for it here
vi.mock('@tanstack/react-router', () => ({
  Link: ({
    to,
    children,
    ...rest
  }: {
    to: string;
    children: React.ReactNode;
  } & React.AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={to} {...rest}>
      {children}
    </a>
  ),
}));

const MIRROR = {
  id: 3,
  name: 'Road Songs',
  mode: 'mirror',
  origin: 'https://them.example',
  origin_fingerprint: 'abc123def456',
  claimed: false,
  playlist_id: 9,
  state: 'ok',
  track_count: 4,
  last_synced_at: 1_700_000_000,
  created_at: 1_700_000_000,
};
const STREAM = {
  ...MIRROR,
  id: 4,
  name: 'Live Wire',
  mode: 'stream',
  playlist_id: null,
  claimed: true,
  state: 'unreachable',
  track_count: 2,
};
const PREVIEW = {
  name: 'Live Wire',
  mode: 'stream',
  count: 2,
  source: null,
  origin: 'https://them.example',
  origin_fingerprint: 'abc123def456',
};

let follows: unknown[];
let sent: [string, string, unknown][];

beforeEach(() => {
  follows = [MIRROR, STREAM];
  sent = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const req = typeof input === 'string' ? null : input;
      const method = init?.method ?? req?.method ?? 'GET';
      const path = new URL(req?.url ?? String(input), 'http://x').pathname;
      const body = init?.body ?? (req && method !== 'GET' ? await req.clone().text() : null);
      if (method !== 'GET') sent.push([method, path, body ? JSON.parse(String(body)) : null]);
      const payload = path.endsWith('/preview')
        ? { preview: PREVIEW }
        : method === 'GET'
          ? { follows }
          : { success: true, follow: STREAM };
      return new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const wrap = (ui: React.ReactNode) =>
  render(<QueryClientProvider client={createTestQueryClient()}>{ui}</QueryClientProvider>);

describe('Shared follows', () => {
  it('lists mirror and stream follows with where their songs live', async () => {
    wrap(<SharedFollows needle="" onAdd={() => {}} />);
    expect(await screen.findByText('Road Songs')).toBeTruthy();
    expect(screen.getByText(/A copy lives here · 4 songs · from them\.example/)).toBeTruthy();
    expect(screen.getByText(/Plays from them\.example · 2 songs/)).toBeTruthy();
    expect(screen.getByText(/this server holds its claim/)).toBeTruthy();
    expect(screen.getByText(/can't reach that server right now/)).toBeTruthy();
    const open = screen.getByRole('link', { name: 'Open' });
    expect(open.getAttribute('href')).toContain('/player/music/playlist/9');
  });

  it('says there are none, with the way to add one', async () => {
    follows = [];
    let added = false;
    wrap(
      <SharedFollows
        needle=""
        onAdd={() => {
          added = true;
        }}
      />,
    );
    expect(await screen.findByText('No follows yet')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Add by link' }));
    expect(added).toBe(true);
  });
});

describe('Add by link', () => {
  it('previews what a link is, then follows it claiming a stream link', async () => {
    let closed = false;
    wrap(
      <AddByLink
        onClose={() => {
          closed = true;
        }}
      />,
    );
    fireEvent.change(screen.getByLabelText('Playlist link'), {
      target: { value: 'https://them.example/share/tok123' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Look it up' }));
    expect(await screen.findByText('Live Wire')).toBeTruthy();
    expect(screen.getByText(/Songs will play from their server · 2 songs/)).toBeTruthy();
    expect(screen.getByText(/server abc123def456/)).toBeTruthy();
    const claim = screen.getByRole('checkbox') as HTMLInputElement;
    expect(claim.checked).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Follow it' }));
    await waitFor(() => expect(closed).toBe(true));
    expect(sent).toEqual([
      ['POST', '/api/playlist-follows/preview', { url: 'https://them.example/share/tok123' }],
      ['POST', '/api/playlist-follows', { url: 'https://them.example/share/tok123', claim: true }],
    ]);
  });
});
