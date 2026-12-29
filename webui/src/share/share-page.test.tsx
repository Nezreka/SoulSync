/**
 * the share page: Play uses the link up once, this tab keeps it through a
 * refresh, and the player never asks for anything the link doesn't cover.
 */

import { QueryClientProvider } from '@tanstack/react-query';
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as visit from '@/platform/share-visit';
import { getEngine } from '@/routes/player/-ui/playback/use-player';
import { createTestQueryClient } from '@/test/query-client';

import { SharePage } from './share-page';

const CARD = {
  success: true,
  kind: 'season',
  title: 'Shared Show · Season 1',
  subtitle: '2 episodes',
  overview: 'About it',
  count: 2,
  art: '/api/video/poster/show/3?share_pic=pics',
  wide: null,
  by: 'Ada',
};
const ITEMS = [1, 2].map((n) => ({
  type: 'episode',
  id: String(n),
  title: `Part ${n}`,
  subtitle: `S1 E${n}`,
  duration: 1200,
  artwork: null,
  backdrop: null,
}));
const VISIT = {
  ...CARD,
  key: 'the-key',
  pictures: 'pics',
  watch_until: Date.now() / 1000 + 86_400,
  items: ITEMS,
};
const PLAYABLE = {
  success: true,
  mode: 'direct',
  url: '/api/player/token-stream/episode/1?ct=signed',
  duration: 1200,
};

/** everything asked for: [method, path, the key it carried] */
let asked: [string, string, string | null][];
let answers: Record<string, [number, unknown]>;
/** calls the page refused to make itself */
let stopped: string[];

beforeEach(() => {
  asked = [];
  stopped = [];
  sessionStorage.clear();
  localStorage.clear();
  answers = {
    'GET /api/shared/tok': [200, CARD],
    'POST /api/shared/tok/open': [200, VISIT],
    'GET /api/shared/visit': [200, { ...VISIT, key: undefined }],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const req = new Request(new URL(typeof input === 'string' ? input : input.url, 'http://x'), {
        method: init?.method ?? (typeof input === 'string' ? 'GET' : input.method),
        headers: init?.headers ?? (typeof input === 'string' ? undefined : input.headers),
      });
      const path = new URL(req.url).pathname;
      asked.push([req.method, path, req.headers.get('X-Share-Key')]);
      const [status, body] = answers[`${req.method} ${path}`] ?? [
        200,
        path.includes('/playable/') ? PLAYABLE : { success: true },
      ];
      return new Response(JSON.stringify(body), {
        status,
        headers: { 'content-type': 'application/json' },
      });
    }),
  );
  const real = visit.shareHeaders;
  vi.spyOn(visit, 'shareHeaders').mockImplementation((url) => {
    try {
      return real(url);
    } catch (e) {
      stopped.push(url);
      throw e;
    }
  });
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockReturnValue();
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockReturnValue();
  visit.startShareVisit({ key: '', pictures: '' });
});

afterEach(() => {
  getEngine().stop?.();
  visit.startShareVisit(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function open() {
  const router = createRouter({
    routeTree: createRootRoute({ component: () => <SharePage token="tok" /> }),
    history: createMemoryHistory(),
  });
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  );
}

const paths = () => asked.map(([m, p]) => `${m} ${p}`);

describe('the share page', () => {
  it('shows what it is without using it up', async () => {
    open();
    expect(await screen.findByRole('heading', { name: CARD.title })).toBeTruthy();
    expect(screen.getByText('Ada shared this with you')).toBeTruthy();
    expect(paths()).toEqual(['GET /api/shared/tok']);
  });

  it('opens once on Play, plays in order and keeps its key in this tab only', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Play' }));
    const list = await screen.findByRole('list', { name: "What's in this link" });
    expect(within(list).getAllByRole('button')).toHaveLength(2);
    await waitFor(() =>
      expect(asked).toContainEqual(['GET', '/api/player/playable/episode/1', 'the-key']),
    );
    expect(
      getEngine()
        .getState()
        .queue.items.map((i) => i.id),
    ).toEqual(['1', '2']);
    expect(paths().filter((p) => p.endsWith('/open'))).toHaveLength(1);
    expect(JSON.stringify({ ...sessionStorage })).toContain('the-key');
    expect(JSON.stringify({ ...localStorage })).not.toContain('the-key');
  });

  it('asks for nothing the link does not cover, and no call is stopped halfway', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Play' }));
    await waitFor(() => expect(paths().some((p) => p.includes('/playable/'))).toBe(true));
    await new Promise((r) => setTimeout(r, 400));
    expect(stopped).toEqual([]);
    for (const [method, path, key] of asked) {
      expect(path).toMatch(
        /^\/api\/(shared\/|player\/(playable|tracks|subtitle|lyrics\/track)\/|player\/speedtest$)/,
      );
      if (!path.startsWith('/api/shared/tok')) expect(key).toBe('the-key');
      if (!path.endsWith('/open')) expect(method).toBe('GET');
    }
  });

  it('has downloads when the link gives its files, and says when one is refused', async () => {
    const song = { ...ITEMS[0], type: 'track', id: '7', title: 'First' };
    answers['POST /api/shared/tok/open'] = [
      200,
      { ...VISIT, items: [song, ITEMS[1]], files: true },
    ];
    answers['GET /api/shared/files'] = [
      200,
      {
        success: true,
        busy: false,
        all: { url: '/api/shared/get/all', name: 'Album.zip', size: 3 * 1024 * 1024 },
        songs: [{ id: 7, name: 'First.flac', size: 1024 * 1024, url: '/api/shared/get/7' }],
      },
    ];
    answers['HEAD /api/shared/get/7'] = [503, null];
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Play' }));
    expect(await screen.findByRole('button', { name: /Download all · 3/ })).toBeTruthy();
    expect(asked).toContainEqual(['GET', '/api/shared/files', 'the-key']);
    // one button for the song, none for what has no file
    expect(screen.queryByRole('button', { name: 'Download Part 2' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Download First' }));
    expect((await screen.findByRole('alert')).textContent).toContain('Too many downloads');
    // the address is its own key: nothing else goes with it
    expect(asked).toContainEqual(['HEAD', '/api/shared/get/7', null]);
  });

  it('asks for no files when the link gives none', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Play' }));
    await waitFor(() => expect(paths().some((p) => p.includes('/playable/'))).toBe(true));
    expect(screen.queryByRole('button', { name: /Download/ })).toBeNull();
    expect(paths()).not.toContain('GET /api/shared/files');
  });

  it('has none of the buttons that need an account', async () => {
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Play' }));
    await waitFor(() => expect(paths().some((p) => p.includes('/playable/'))).toBe(true));
    for (const name of [/report/i, /react/i, /rate/i, /send/i, /keep this moment/i, /play on/i])
      expect(screen.queryAllByRole('button', { name })).toEqual([]);
    expect(document.querySelectorAll('a[href]')).toHaveLength(0);
  });

  it('comes back after a refresh without opening it again', async () => {
    const first = open();
    fireEvent.click(await screen.findByRole('button', { name: 'Play' }));
    await screen.findByRole('list');
    first.unmount();
    asked = [];
    open();
    expect(await screen.findByRole('list')).toBeTruthy();
    expect(asked[0]).toEqual(['GET', '/api/shared/visit', 'the-key']);
    expect(paths().some((p) => p.endsWith('/open'))).toBe(false);
  });

  it('says so when it was used or has ended, with nothing to press', async () => {
    answers['GET /api/shared/tok'] = [
      410,
      { success: false, error: 'used', message: 'This link was already opened.' },
    ];
    open();
    expect(await screen.findByText('This link was already opened.')).toBeTruthy();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('forgets a visit that is over', async () => {
    sessionStorage.setItem('soulsync.share.tok', 'old');
    answers['GET /api/shared/visit'] = [
      410,
      { success: false, error: 'over', message: 'This link has ended.' },
    ];
    open();
    expect(await screen.findByText('This link has ended.')).toBeTruthy();
    expect(sessionStorage.getItem('soulsync.share.tok')).toBeNull();
  });

  it('keeps the Play button when the server could not be reached', async () => {
    open();
    const play = await screen.findByRole('button', { name: 'Play' });
    answers['POST /api/shared/tok/open'] = [
      500,
      { success: false, error: 'failed', message: 'Something went wrong. Try again.' },
    ];
    fireEvent.click(play);
    expect(await screen.findByText('Something went wrong. Try again.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Play' })).toBeEnabled();
  });
});

describe('a playlist link', () => {
  const PCARD = {
    success: true,
    kind: 'playlist',
    mode: 'mirror',
    title: 'Admin Mix',
    subtitle: '2 songs',
    overview: '',
    count: 2,
    art: null,
    wide: null,
    by: 'Ada',
    tracks: [
      { title: 'First', artist: 'Share Band', album: 'Share Album', duration_ms: 200_000 },
      { title: 'Second', artist: 'Share Band', album: 'Share Album', duration_ms: 190_000 },
    ],
  };
  const SONGS = [1, 2].map((n) => ({
    type: 'track',
    id: String(n),
    title: `Song ${n}`,
    subtitle: 'Share Band',
    duration: 200,
    artwork: null,
    backdrop: null,
  }));

  it('a mirror link shows the songs and has no Play', async () => {
    answers['GET /api/shared/tok'] = [200, PCARD];
    open();
    const list = await screen.findByRole('list', { name: 'The songs in this playlist' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(2);
    expect(screen.getByText(/shared as a list/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Play' })).toBeNull();
    expect(paths()).toEqual(['GET /api/shared/tok']);
  });

  it('a stream link plays and says the link stays live', async () => {
    answers['GET /api/shared/tok'] = [200, { ...PCARD, mode: 'stream' }];
    answers['POST /api/shared/tok/open'] = [
      200,
      {
        ...PCARD,
        mode: 'stream',
        key: 'the-key',
        pictures: 'pics',
        watch_until: VISIT.watch_until,
        items: SONGS,
      },
    ];
    open();
    expect(await screen.findByText(/This link stays live/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    expect(await screen.findByRole('list', { name: "What's in this link" })).toBeTruthy();
    expect(screen.getByText(/The link stays live/)).toBeTruthy();
  });

  it('an over visit goes back to the door, because the link stands', async () => {
    sessionStorage.setItem('soulsync.share.tok', 'old');
    answers['GET /api/shared/visit'] = [
      410,
      { success: false, error: 'over', message: 'This link has ended.' },
    ];
    answers['GET /api/shared/tok'] = [200, { ...PCARD, mode: 'stream' }];
    open();
    expect(await screen.findByRole('button', { name: 'Play' })).toBeTruthy();
    expect(screen.queryByText('This link has ended.')).toBeNull();
  });
});

describe('a visit', () => {
  it('refuses every call that is not the link’s', () => {
    vi.restoreAllMocks();
    visit.startShareVisit({ key: 'k', pictures: 'p' });
    for (const bad of [
      '/api/settings',
      '/api/player/progress/movie/1',
      '/api/player/continue',
      '/api/share-links',
      '/api/player/playablex/1',
      '/x/api/../settings',
    ])
      expect(() => visit.shareHeaders(bad), bad).toThrow();
    expect(visit.shareHeaders('/base/api/player/tracks/movie/1')).toEqual({ 'X-Share-Key': 'k' });
    expect(visit.sharePicture('/a?b=1')).toBe('/a?b=1&share_pic=p');
  });

  it('changes nothing in SoulSync itself', () => {
    vi.restoreAllMocks();
    visit.startShareVisit(null);
    expect(visit.shareHeaders('/api/settings')).toEqual({});
    expect(visit.sharePicture('/a')).toBe('/a');
    expect(visit.visiting()).toBe(false);
  });
});
