import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import { copyWords, type LinkCopy } from '../../-lib/link-copies';
import { linkKind } from '../../-lib/playlist-from-link';
import { AddByLink, FollowedPlaylists } from './followed-playlists';

const denied = vi.hoisted(() => new Set<string>());
vi.mock('@/platform/shell/my-permissions', async (load) => ({
  ...(await load<object>()),
  usePermOn: (id: string) => !denied.has(id),
  usePermNotOff: (id: string) => !denied.has(id),
}));

const navigate = vi.fn();
// player links ride the router; a plain anchor stands in for it here
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigate,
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

const CARD = {
  kind: 'album',
  title: 'Night Album',
  subtitle: 'Some Band',
  by: 'Ada',
  count: 9,
  files: true,
  origin: 'https://them.example',
};
const COPY: LinkCopy = {
  id: 2,
  title: 'Night Album',
  origin: 'https://them.example',
  state: 'running',
  note: null,
  total: 9,
  size: 300 * 1024 * 1024,
  fetched: 3,
  copied: 0,
  owned: 1,
  failed: 0,
  created_at: 1_700_000_000,
  finished_at: null,
};

let follows: unknown[];
let copies: LinkCopy[];
let card: Record<string, unknown> | null;
let preview: Record<string, unknown> | null;
let sent: [string, string, unknown][];
let looks: Record<string, unknown>[];
let plugins: Record<string, unknown>[];

beforeEach(() => {
  follows = [MIRROR, STREAM];
  preview = PREVIEW;
  copies = [];
  card = null;
  denied.clear();
  sent = [];
  looks = [];
  plugins = [];
  navigate.mockReset();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const req = typeof input === 'string' ? null : input;
      const method = init?.method ?? req?.method ?? 'GET';
      const path = new URL(req?.url ?? String(input), 'http://x').pathname;
      const body = init?.body ?? (req && method !== 'GET' ? await req.clone().text() : null);
      if (method !== 'GET') sent.push([method, path, body ? JSON.parse(String(body)) : null]);
      const said = path.endsWith('link-imports/preview')
        ? card
        : path.endsWith('playlist-follows/preview')
          ? preview
          : undefined;
      if (said !== undefined)
        return new Response(
          JSON.stringify(
            said ? { success: true, preview: said } : { success: false, message: 'Nothing there.' },
          ),
          { status: said ? 200 : 404, headers: { 'content-type': 'application/json' } },
        );
      if (path.includes('link-imports'))
        return new Response(
          JSON.stringify(
            method === 'GET' ? { copies, auto: false } : { success: true, copy: COPY, auto: false },
          ),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      if (path.endsWith('/player/plugins'))
        return new Response(JSON.stringify({ plugins }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      const at = path.split('/from-link')[1];
      const payload =
        at !== undefined
          ? at.endsWith('/make')
            ? { playlist_id: 12, name: 'Road trip: A to B' }
            : at
              ? (looks.shift() ?? {})
              : { id: 'k1', kind: 'trip', state: 'working', step: 'Opening the link', error: null }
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
    fireEvent.change(screen.getByLabelText('Link'), { target: { value: URL_IN } });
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
    expect(sent.at(-1)).toEqual(['POST', '/api/playlist-follows', { url: URL_IN, claim: true }]);
  });

  it('a new link is looked up before it can be followed', async () => {
    wrap(<AddByLink onClose={() => {}} />);
    await lookUp();
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.change(screen.getByLabelText('Link'), { target: { value: `${URL_IN}4` } });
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

describe('copying the files behind a link', () => {
  const URL_IN = 'https://them.example/share/tok123';
  const lookUp = () => {
    fireEvent.change(screen.getByLabelText('Link'), { target: { value: URL_IN } });
    fireEvent.click(screen.getByRole('button', { name: 'Look it up' }));
  };

  it('copies an album, which there is nothing to follow about', async () => {
    preview = null;
    card = CARD;
    const onClose = vi.fn();
    wrap(<AddByLink onClose={onClose} />);
    lookUp();
    expect(await screen.findByText('Night Album')).toBeTruthy();
    expect(screen.getByText('Some Band · 9 songs · on them.example')).toBeTruthy();
    expect(screen.getByText(/What you have already is left out/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Copy the files' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(sent.at(-1)).toEqual(['POST', '/api/link-imports', { url: URL_IN }]);
  });

  it('follows a playlist unless copying is picked', async () => {
    card = { ...CARD, kind: 'playlist', title: 'Live Wire' };
    wrap(<AddByLink onClose={() => {}} />);
    lookUp();
    expect(
      (await screen.findByRole<HTMLInputElement>('radio', { name: /Follow it/ })).checked,
    ).toBe(true);
    expect(screen.getByRole('button', { name: 'Follow' })).toBeTruthy();
    fireEvent.click(screen.getByRole('radio', { name: /Copy its files here/ }));
    // that is about following
    expect(screen.queryByRole('checkbox')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Copy the files' }));
    await waitFor(() =>
      expect(sent.at(-1)).toEqual(['POST', '/api/link-imports', { url: URL_IN }]),
    );
  });

  it('says so when the files are not given, or it may not be asked', async () => {
    preview = null;
    card = { ...CARD, files: false };
    const { unmount } = wrap(<AddByLink onClose={() => {}} />);
    lookUp();
    expect(await screen.findByText(/plays on its own page/)).toBeTruthy();
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Copy the files' }).disabled).toBe(
      true,
    );
    unmount();
    denied.add('music.import');
    sent = [];
    wrap(<AddByLink onClose={() => {}} />);
    lookUp();
    expect((await screen.findByRole('alert')).textContent).toContain('Nothing there.');
    expect(sent.map((x) => x[1])).toEqual(['/api/playlist-follows/preview']);
  });

  it('shows how far it is, and stops it', async () => {
    follows = [];
    copies = [COPY];
    wrap(<FollowedPlaylists needle="" onAdd={() => {}} />);
    const bar = await screen.findByRole('progressbar', { name: 'Copying Night Album' });
    expect(bar.getAttribute('aria-valuenow')).toBe('3');
    expect(screen.getByText('3 of 8 songs')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await waitFor(() => expect(sent).toEqual([['POST', '/api/link-imports/2/stop', null]]));
  });

  it.each([
    [{}, false, '8 songs copied, waiting on the Import page. You had 1 already.'],
    [{ owned: 0 }, true, '8 songs copied.'],
    [{ owned: 9, copied: 0 }, true, 'You had all of it already.'],
    [{ owned: 0, copied: 1, failed: 2 }, true, "1 song copied. 2 didn't come through."],
    [
      { owned: 0, copied: 0, state: 'stopped' as const, note: "There isn't enough room." },
      true,
      "Nothing was copied. There isn't enough room.",
    ],
  ])('says how it ended: %o', (more, auto, words) => {
    expect(copyWords({ ...COPY, state: 'done', fetched: 0, copied: 8, ...more }, auto)).toBe(words);
  });
});

describe('a setlist or a drive', () => {
  const DRIVE = 'https://maps.app.goo.gl/AbC123';
  const base = { id: 'k1', kind: 'trip', error: null };
  const FOUND = {
    ...base,
    state: 'ready',
    step: '',
    found: {
      name: 'Road trip: A to B',
      count: 40,
      about: '2 h 10 min from A to B, with artists from 9 places on the way.',
      refreshes: false,
      duration_ms: 7_800_000,
      songs: [{ title: 'Going Home', artist: 'The Locals', why: 'From Midway' }],
    },
  };
  const paste = (url: string) => {
    fireEvent.change(screen.getByLabelText('Link'), { target: { value: url } });
    fireEvent.click(screen.getByRole('button', { name: 'Look it up' }));
  };

  it('says who sees the route before asking, shows the songs, then makes it', async () => {
    looks = [{ ...base, state: 'working', step: 'Picking their songs' }, FOUND];
    const onClose = vi.fn();
    wrap(<AddByLink onClose={onClose} />);
    fireEvent.change(screen.getByLabelText('Link'), { target: { value: DRIVE } });
    expect(screen.getByText(/OpenStreetMap works out the route/)).toBeTruthy();
    expect(sent).toEqual([]);
    paste(DRIVE);
    expect(await screen.findByRole('status')).toBeTruthy();
    expect(await screen.findByText('Going Home', {}, { timeout: 4000 })).toBeTruthy();
    expect(screen.getByText('The Locals · From Midway')).toBeTruthy();
    expect(screen.getByText('and 39 more')).toBeTruthy();
    expect(sent).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Make the playlist' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(sent[1][1]).toBe('/api/player/music/playlists/from-link/k1/make');
    expect(navigate).toHaveBeenCalledWith({ to: '/player/music/playlist/12' });
  });

  it('sends a link to the plugin that reads it', async () => {
    plugins = [{ id: 'demo', name: 'Demo', links: ['example.org'] }];
    looks = [{ ...FOUND, kind: 'plugin', found: { ...FOUND.found, about: null, refreshes: true } }];
    wrap(<AddByLink onClose={() => {}} />);
    expect(await screen.findByText(/Your plugins read example\.org too/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Link'), {
      target: { value: 'https://notexample.org/list' },
    });
    expect(screen.queryByText(/Demo reads this link/)).toBeNull();
    paste('https://music.example.org/list');
    expect(screen.getByText('Demo reads this link. You get a playlist.')).toBeTruthy();
    expect(await screen.findByText(/read again when your playlists refresh/)).toBeTruthy();
    expect(sent.map((x) => x[1])).toEqual(['/api/player/music/playlists/from-link']);
  });

  it('says what went wrong, and lets you try again', async () => {
    looks = [
      { ...base, state: 'failed', step: '', error: "There's no road between those places." },
    ];
    wrap(<AddByLink onClose={() => {}} start={DRIVE} />);
    fireEvent.click(screen.getByRole('button', { name: 'Look it up' }));
    expect((await screen.findByRole('alert', {}, { timeout: 4000 })).textContent).toContain(
      'no road',
    );
    expect(screen.queryByRole('status')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Look it up' }));
    await waitFor(() => expect(sent).toHaveLength(2));
  });

  it.each([
    ['https://www.setlist.fm/setlists/slowdive-5bd6b3a4.html', 'setlist'],
    ['setlist.fm/setlist/a/2026/b-1b2c3d4e.html', 'setlist'],
    ['https://www.google.co.uk/maps/dir/Leeds/York', 'trip'],
    ['https://soundcloud.com/some-dj/sets/night-bus', 'soundcloud'],
    ['https://m.soundcloud.com/some-dj/sets/night-bus/s-AbC1?si=2', 'soundcloud'],
    ['https://on.soundcloud.com/AbC123', 'soundcloud'],
    ['https://on.soundcloud.com/', null],
    ['https://soundcloud.com/some-dj/song-1', null],
    ['https://soundcloud.com/some-dj/sets', null],
    ['https://soundcloud.com.evil.example/a/sets/b', null],
    ['https://www.google.com/maps/place/Leeds', null],
    ['https://google.com.evil.example/maps/dir/A/B', null],
    ['https://them.example/share/tok123', null],
    ['two words', null],
  ])('%s is a %s', (url, kind) => expect(linkKind(url)).toBe(kind));
});
