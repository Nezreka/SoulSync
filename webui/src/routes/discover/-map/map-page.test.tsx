import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { ADULT, clearPerms, stubPerms } from '@/test/perms';

import type { MapView } from './scene';

import { ASK_AGAIN_MS } from './map-api';
import { MapPage } from './map-page';
import { forgetPictures } from './map-pictures';
import { LIBRARY, MISSING } from './scene.fixture';

/** everything that was drawn, by name of the call */
let drawn: [string, unknown[]][] = [];
const paper = new Proxy(
  {},
  {
    get: (_, name: string) =>
      name === 'measureText'
        ? (text: string) => ({ width: text.length * 50 })
        : (...args: unknown[]) => void drawn.push([name, args]),
    set: () => true,
  },
);
const texts = () => drawn.filter(([name]) => name === 'fillText').map(([, args]) => args[0]);

const calls: { path: string; body?: unknown }[] = [];
const CARD = {
  name: 'Iron Bell',
  id: 12,
  ids: { spotify: 'bell' },
  tags: ['Thrash Metal'],
  genre: 'Metal',
  known: 10,
  songs: 31,
  watched: false,
  pic: '/bell.jpg',
  watch: { source: 'spotify', id: 'bell' },
};
const LIKE = {
  key: 'iron crown',
  name: 'Iron Crown',
  id: null,
  ids: { deezer: '9' },
  tags: [],
  genre: 'Metal',
  known: 3,
  watched: false,
  pic: null,
};

beforeEach(() => {
  drawn = [];
  calls.length = 0;
  forgetPictures();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(paper as never);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
    new DOMRect(0, 0, 1000, 700),
  );
  // nothing glides: a picked artist is where the test expects them
  vi.stubGlobal('matchMedia', () => ({
    matches: true,
    addEventListener() {},
    removeEventListener() {},
  }));
  server.use(
    http.get('*/api/graph/map', () => HttpResponse.json(LIBRARY)),
    http.get('*/api/graph/map/new', () => HttpResponse.json(MISSING)),
    http.get('*/api/graph/map/watched', () => HttpResponse.json({ ids: [21] })),
    http.get('*/api/graph/map/pictures', ({ request }) => {
      calls.push({ path: 'pictures' });
      const asked = new URL(request.url).searchParams;
      return HttpResponse.json({
        ids: Object.fromEntries(asked.getAll('id').map((id) => [id, `/${id}.jpg`])),
        names: {},
      });
    }),
    http.get('*/api/graph/map/artist', () => HttpResponse.json(CARD)),
    http.get('*/api/graph/map/like', () => HttpResponse.json({ artists: [LIKE] })),
    http.post('*/api/watchlist/:what', async ({ request, params }) => {
      calls.push({ path: String(params.what), body: await request.json() });
      return HttpResponse.json({ success: true });
    }),
  );
});

afterEach(() => {
  cleanup();
  clearPerms();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  delete window.startArtistRadioById;
});

function open(view: MapView = 'near', name?: string) {
  const props = { onClose: vi.fn(), onOpenInfo: vi.fn(), onToast: vi.fn() };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MapPage
        view={view}
        name={name}
        detailPath={(id, source) => `/artist-detail/${source}/${id}`}
        {...props}
      />
    </QueryClientProvider>,
  );
  return props;
}

const panel = async () => within(await screen.findByRole('complementary'));
/** opens the card of one artist through the list */
async function openCard(name: string) {
  const side = await panel();
  fireEvent.click(side.getByRole('tab', { name: 'Top artists' }));
  fireEvent.click(side.getByRole('button', { name: new RegExp(name) }));
  await screen.findByRole('heading', { level: 2, name });
  return side;
}

describe('the map of your library', () => {
  it('says how many, names the groups and draws them', async () => {
    open('near');
    const side = await panel();
    expect(side.getByText('7')).toBeInTheDocument();
    const metal = side.getByRole('button', { name: /Metal/ });
    expect(metal).toHaveTextContent('Iron Anvil, Iron Bell');
    // nobody is in a group called "null"
    expect(side.getByRole('button', { name: /On their own/ })).toBeInTheDocument();
    await waitFor(() => expect(texts()).toEqual(expect.arrayContaining(['Metal', 'Jazz'])));
    await openCard('Iron Bell');
    await waitFor(() =>
      expect(texts()).toEqual(expect.arrayContaining(['Iron Bell', 'Iron Anvil'])),
    );
  });

  it('shows how far it is while it is being drawn, then the map', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let done = 0.4;
    server.use(
      http.get('*/api/graph/map', () =>
        HttpResponse.json(done < 1 ? { state: 'building', done } : LIBRARY),
      ),
    );
    open('genre');
    await waitFor(() =>
      expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '40'),
    );
    done = 1;
    await act(() => vi.advanceTimersByTimeAsync(ASK_AGAIN_MS + 100));
    expect((await panel()).getByRole('heading', { name: 'Taste Map' })).toBeInTheDocument();
    vi.useRealTimers();
  });

  it('says what is wrong, and tries again', async () => {
    let broken = true;
    server.use(
      http.get('*/api/graph/map', () =>
        HttpResponse.json(broken ? { state: 'failed', error: 'x' } : LIBRARY),
      ),
    );
    open('near');
    const again = await screen.findByRole('button', { name: 'Try again' });
    broken = false;
    fireEvent.click(again);
    expect(await screen.findByRole('complementary')).toBeInTheDocument();
  });

  it('tells an empty library what to do', async () => {
    server.use(http.get('*/api/graph/map', () => HttpResponse.json({ state: 'empty' })));
    open('near');
    expect(await screen.findByText(/Add some music to your library/)).toBeInTheDocument();
  });

  it('switches between the views and leaves', async () => {
    const { onClose } = open('near');
    await panel();
    fireEvent.click(screen.getByRole('button', { name: 'Discovery Web' }));
    expect(await screen.findByText('Best matches')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Back to Discover' }));
    expect(onClose).toHaveBeenCalledOnce();
  });
});

describe('one artist', () => {
  it('has their songs, tags and who is close to them', async () => {
    open('near');
    const side = await openCard('Iron Bell');
    expect(await side.findByText('31 songs in your library')).toBeInTheDocument();
    expect(side.getByText('Thrash Metal')).toBeInTheDocument();
    const close = side.getByRole('heading', { name: 'Closest on this map' }).nextElementSibling!;
    expect(
      within(close as HTMLElement)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual([expect.stringContaining('Iron Anvil'), expect.stringContaining('Crown of Iron')]);
    expect(
      await side.findByRole('button', { name: 'Add Iron Crown to your watchlist' }),
    ).toBeInTheDocument();
    expect(side.getByRole('link', { name: 'Open artist page' })).toHaveAttribute(
      'href',
      '/artist-detail/library/12',
    );
  });

  it('is watched with the id the watchlist knows, and taken off the same way', async () => {
    const { onToast } = open('near');
    const side = await openCard('Iron Bell');
    const star = side.getByRole('button', { name: '☆ Watchlist' });
    await waitFor(() => expect(star).toBeEnabled());
    fireEvent.click(star);
    await waitFor(() =>
      expect(calls).toContainEqual({
        path: 'add',
        body: { artist_id: 'bell', artist_name: 'Iron Bell', source: 'spotify' },
      }),
    );
    await waitFor(() =>
      expect(onToast).toHaveBeenCalledWith('Added Iron Bell to watchlist', 'success'),
    );
    server.use(
      http.get('*/api/graph/map/artist', () => HttpResponse.json({ ...CARD, watched: true })),
    );
    fireEvent.click(star);
    fireEvent.click(await side.findByRole('button', { name: '★ On watchlist' }));
    await waitFor(() =>
      expect(calls).toContainEqual({
        path: 'remove',
        body: { artist_id: 'bell', source: 'spotify' },
      }),
    );
  });

  it('plays their radio, opens their details and hands over who they sound like', async () => {
    window.startArtistRadioById = vi.fn();
    const { onOpenInfo } = open('near');
    const side = await openCard('Iron Bell');
    fireEvent.click(side.getByRole('button', { name: 'Play radio' }));
    expect(window.startArtistRadioById).toHaveBeenCalledWith(12, 'Iron Bell');
    await side.findByText('31 songs in your library');
    fireEvent.click(side.getByRole('button', { name: 'Details' }));
    expect(onOpenInfo).toHaveBeenCalledWith(
      expect.objectContaining({
        artist_name: 'Iron Bell',
        active_source: 'spotify',
        active_source_id: 'bell',
        _related: [
          expect.objectContaining({ name: 'Iron Anvil' }),
          expect.objectContaining({ name: 'Crown of Iron' }),
        ],
      }),
    );
  });

  it('shows no watchlist buttons to a profile without one (#2209)', async () => {
    stubPerms({ ...ADULT, 'music.watchlist': false });
    open('near');
    const side = await openCard('Iron Bell');
    await side.findByRole('button', { name: /Iron Crown/ });
    expect(side.queryByRole('button', { name: /watchlist/i })).toBeNull();
    fireEvent.contextMenu(document.querySelector('canvas')!, at(12));
    const menu = await screen.findByRole('menu');
    expect(within(menu).queryByRole('menuitem', { name: /watchlist/i })).toBeNull();
    expect(within(menu).getByRole('menuitem', { name: 'Explore from here' })).toBeInTheDocument();
  });
});

/** where the camera has put the picked artist: the middle of the canvas */
const at = (_id: number) => ({ clientX: 500, clientY: 328 });

describe('from one to another', () => {
  it('shows who lies between them', async () => {
    open('near');
    const side = await openCard('Iron Bell');
    fireEvent.click(side.getByRole('button', { name: 'Connect to…' }));
    expect(screen.getByText(/Pick another artist to see how Iron Bell/)).toBeInTheDocument();
    const find = screen.getByRole('combobox', { name: 'Find an artist' });
    fireEvent.focus(find);
    fireEvent.change(find, { target: { value: 'brass' } });
    fireEvent.keyDown(find, { key: 'Enter' });
    expect(await side.findByText('3 hops apart')).toBeInTheDocument();
    expect(side.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      expect.stringContaining('Iron Bell'),
      expect.stringContaining('Crown of Iron'),
      expect.stringContaining('Blue Alto'),
      expect.stringContaining('Blue Brass'),
    ]);
  });

  it('says when nobody does, and escape gives up', async () => {
    open('near');
    const side = await openCard('Iron Bell');
    fireEvent.click(side.getByRole('button', { name: 'Connect to…' }));
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByText(/Pick another artist/)).toBeNull();
    fireEvent.click(side.getByRole('button', { name: 'Connect to…' }));
    const find = screen.getByRole('combobox', { name: 'Find an artist' });
    fireEvent.focus(find);
    fireEvent.change(find, { target: { value: 'alone' } });
    fireEvent.keyDown(find, { key: 'Enter' });
    expect(
      await side.findByText('Nobody on this map connects Iron Bell and Alone.'),
    ).toBeInTheDocument();
  });
});

describe('the canvas', () => {
  it('picks whoever is clicked, and nobody after a drag', async () => {
    open('near');
    await openCard('Iron Bell');
    fireEvent.keyDown(window, { key: 'Escape' });
    const side = await panel();
    expect(side.getByRole('heading', { level: 2, name: 'Communities' })).toBeInTheDocument();
    const canvas = document.querySelector('canvas')!;
    const here = { ...at(12), pointerId: 1, pointerType: 'mouse' };
    fireEvent.pointerDown(canvas, here);
    fireEvent.pointerMove(canvas, { ...here, clientX: here.clientX + 40 });
    fireEvent.pointerMove(canvas, here);
    fireEvent.pointerUp(canvas, here);
    expect(side.getByRole('heading', { level: 2, name: 'Communities' })).toBeInTheDocument();
    fireEvent.pointerDown(canvas, here);
    fireEvent.pointerUp(canvas, here);
    expect(await side.findByRole('heading', { level: 2, name: 'Iron Bell' })).toBeInTheDocument();
  });

  it('asks once for the pictures of who is seen close up', async () => {
    open('near');
    await openCard('Iron Bell');
    await waitFor(() =>
      expect(calls.filter((c) => c.path === 'pictures').length).toBeGreaterThan(0),
    );
    const before = calls.length;
    fireEvent.keyDown(window, { key: '+' });
    fireEvent.keyDown(window, { key: '-' });
    await new Promise((r) => setTimeout(r, 400));
    expect(calls.length).toBe(before);
  });
});

describe('who is missing', () => {
  it('says because of whom, and lets you hear them', async () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
    const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockReturnValue();
    let asked = '';
    server.use(
      http.get('*/api/graph/map/artist', () =>
        HttpResponse.json({ ...CARD, name: 'Blue Horn', id: null, ids: { deezer: '5' }, songs: 0 }),
      ),
      http.get('*/api/graph/map/preview', ({ request }) => {
        asked = new URL(request.url).search;
        return HttpResponse.json({ success: true, preview_url: 'https://p/x.mp3' });
      }),
    );
    open('new');
    const side = await panel();
    fireEvent.click(side.getByRole('tab', { name: 'Best matches' }));
    fireEvent.click(side.getByRole('button', { name: /Blue Horn/ }));
    expect(await side.findByText('Because you have Blue Alto, Blue Brass')).toBeInTheDocument();
    expect(side.getByText('Not in your library')).toBeInTheDocument();
    fireEvent.click(side.getByRole('button', { name: 'Hear a preview' }));
    fireEvent.click(await side.findByRole('button', { name: 'Stop' }));
    expect(asked).toBe('?deezer=5');
    expect(play).toHaveBeenCalledOnce();
    expect(pause).toHaveBeenCalled();
  });
});

describe('the explorer', () => {
  const scene = {
    state: 'ready',
    kind: 'explore',
    name: 'Night Harbour',
    genres: ['House'],
    artists: [
      {
        key: 'night harbour',
        name: 'Night Harbour',
        x: 0,
        y: 0,
        size: 2,
        group: 0,
        genre: 0,
        role: 'center',
        id: null,
        watched: false,
        known: 5,
        pic: null,
        ids: {},
        tags: [],
      },
      {
        key: 'paper lions',
        name: 'Paper Lions',
        x: 6,
        y: 0,
        size: 1,
        group: 0,
        genre: 0,
        role: 'ring1',
        id: 4,
        watched: false,
        known: 9,
        pic: null,
        ids: {},
        tags: [],
      },
    ],
    islands: [{ x: 0, y: 0, r: 0, hue: 0, n: 2, genre: 'House', top: [0] }],
    loose: -1,
    links: { a: [0], b: [1], w: [5] },
  };

  it('asks for somebody real first, and never takes the letters typed', async () => {
    const asked: (string | null)[] = [];
    server.use(
      http.get('*/api/discover/build-playlist/search-artists', () =>
        HttpResponse.json({ success: true, artists: [{ name: 'Night Harbour' }] }),
      ),
      http.get('*/api/graph/explore', ({ request }) => {
        asked.push(new URL(request.url).searchParams.get('name'));
        return HttpResponse.json(scene);
      }),
    );
    open('explore');
    const find = await screen.findByRole('combobox', { name: 'Search artists…' });
    fireEvent.focus(find);
    fireEvent.change(find, { target: { value: 'night h' } });
    fireEvent.keyDown(find, { key: 'Enter' });
    expect(asked).toEqual([]);
    await screen.findByRole('option', { name: /Night Harbour/ });
    fireEvent.keyDown(find, { key: 'Enter' });
    // it opens on them
    expect(
      await screen.findByRole('heading', { level: 2, name: 'Night Harbour' }),
    ).toBeInTheDocument();
    expect(asked).toEqual(['Night Harbour']);
  });

  it('says so when nobody knows the name', async () => {
    server.use(
      http.get('*/api/graph/explore', () => HttpResponse.json({ state: 'unknown', name: 'Zzz' })),
    );
    open('explore', 'Zzz');
    expect(
      await screen.findByRole('heading', { name: 'Nobody here knows “Zzz”' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Search artists…' })).toBeInTheDocument();
  });
});

describe('the keys', () => {
  it('are left alone while somebody types or a window lies over the map', async () => {
    const { onClose } = open('near');
    await panel();
    const find = screen.getByRole('combobox', { name: 'Find an artist' });
    fireEvent.keyDown(find, { key: '?' });
    expect(screen.queryByRole('dialog')).toBeNull();
    const over = document.createElement('div');
    over.className = 'modal-overlay';
    over.getClientRects = () => [new DOMRect(0, 0, 9, 9)] as never;
    document.body.append(over);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    over.getClientRects = () => [] as never;
    fireEvent.keyDown(window, { key: '?' });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
    over.remove();
  });
});
