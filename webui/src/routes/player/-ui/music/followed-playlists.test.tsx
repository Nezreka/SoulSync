import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import { AddByLink, FollowedPlaylists } from './followed-playlists';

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
  following: null,
  allowed: true,
};

let follows: unknown[];
let preview: Record<string, unknown>;
let sent: [string, string, unknown][];

beforeEach(() => {
  follows = [MIRROR, STREAM];
  preview = PREVIEW;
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
        ? { preview }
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

describe('the Shared tab', () => {
  it('opens a copy as the playlist it became, and the other one on its own page', async () => {
    wrap(<FollowedPlaylists needle="" onAdd={() => {}} />);
    const copy = await screen.findByRole('link', { name: /Road Songs/ });
    expect(copy.getAttribute('href')).toContain('/player/music/playlist/9');
    expect(copy.textContent).toContain('them.example · 4 songs');
    const plays = screen.getByRole('link', { name: /Live Wire/ });
    expect(plays.getAttribute('href')).toContain('/player/music/shared/4');
    expect(plays.textContent).toContain("Can't reach that server right now");
    expect(copy.textContent).not.toContain("Can't");
  });

  it('finds one by its name or its server', async () => {
    const { rerender } = wrap(<FollowedPlaylists needle="live" onAdd={() => {}} />);
    expect(await screen.findByText('Live Wire')).toBeTruthy();
    expect(screen.queryByText('Road Songs')).toBeNull();
    rerender(
      <QueryClientProvider client={createTestQueryClient()}>
        <FollowedPlaylists needle="nothing" onAdd={() => {}} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('Nothing by that name')).toBeTruthy();
  });

  it('says what it is for when there are none', async () => {
    follows = [];
    const onAdd = vi.fn();
    wrap(<FollowedPlaylists needle="" onAdd={onAdd} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add by link' }));
    expect(onAdd).toHaveBeenCalledOnce();
  });
});

describe('Add by link', () => {
  const URL_IN = 'https://them.example/share/tok123';
  const lookUp = async () => {
    fireEvent.change(screen.getByLabelText('Playlist link'), { target: { value: URL_IN } });
    fireEvent.click(screen.getByRole('button', { name: 'Look it up' }));
    await screen.findByText('Live Wire');
  };

  it('says what the link is first, and takes it for this server only when asked to', async () => {
    const onClose = vi.fn();
    wrap(<AddByLink onClose={onClose} />);
    await lookUp();
    expect(screen.getByText(/2 songs · on them\.example/)).toBeTruthy();
    expect(screen.getByText(/Nothing is copied/)).toBeTruthy();
    const claim = screen.getByRole<HTMLInputElement>('checkbox');
    expect(claim.checked).toBe(false);
    fireEvent.click(claim);
    fireEvent.click(screen.getByRole('button', { name: 'Follow' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(sent).toEqual([
      ['POST', '/api/playlist-follows/preview', { url: URL_IN }],
      ['POST', '/api/playlist-follows', { url: URL_IN, claim: true }],
    ]);
  });

  it('a new link is looked up before it can be followed', async () => {
    wrap(<AddByLink onClose={() => {}} />);
    await lookUp();
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.change(screen.getByLabelText('Playlist link'), { target: { value: `${URL_IN}4` } });
    expect(screen.queryByText('Live Wire')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Look it up' }));
    await screen.findByText('Live Wire');
    expect(screen.getByRole<HTMLInputElement>('checkbox').checked).toBe(false);
  });

  it.each([
    [{ following: 4 }, 'You follow this one already.'],
    [{ allowed: false }, /your profile only plays what is in this library/],
  ])('nothing to follow: %o', async (more, words) => {
    preview = { ...PREVIEW, ...more };
    wrap(<AddByLink onClose={() => {}} />);
    await lookUp();
    expect(screen.getByText(words)).toBeTruthy();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Follow' }).disabled).toBe(true);
  });
});
