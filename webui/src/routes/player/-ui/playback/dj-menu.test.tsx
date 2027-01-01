/** the DJ's button, its menu, and the mark on its songs */

import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { useSyncExternalStore } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { FakeMedia } from '@/test/fake-media';
import { HttpResponse, http, server } from '@/test/msw';

import type { EngineDeps } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';

import { PlayerEngine } from '../../-engine/engine';

const h = vi.hoisted(() => ({ engine: null as unknown, visiting: false }));
vi.mock('./use-player', () => ({ getEngine: () => h.engine, usePlayer: () => ({ item: null }) }));
vi.mock('@/platform/share-visit', async (real) => ({
  ...(await real<object>()),
  visiting: () => h.visiting,
}));

const track = (id: string, more: Partial<PlayItem> = {}): PlayItem => ({
  type: 'track',
  id,
  title: `song ${id}`,
  subtitle: 'The Reds',
  ...more,
});
const MODES = [
  { id: 'twin', name: 'Sound-alikes', about: 'The one that sounds most like it.', holds: false },
  { id: 'artist', name: 'Same artist', about: "Stays with who's playing.", holds: true },
];
let engine: PlayerEngine;
let asked: URL[];

async function show(items: PlayItem[]) {
  engine = new PlayerEngine({
    createMedia: (kind: 'audio' | 'video') => new FakeMedia(kind) as unknown as HTMLMediaElement,
    playable: async (item: PlayItem) => ({ url: `/s/${item.id}`, duration: 100 }),
    progress: async () => null,
    tracks: async () => ({ audio: [], subtitles: [] }),
    subtitle: async () => '',
    transcodeStart: async () => ({ start: 0, seek: 0 }),
    save: () => {},
    store: { get: () => null, set: () => {} },
    now: () => 0,
    mediaSession: null,
    setInterval: () => 0,
    clearInterval: () => {},
  } as unknown as EngineDeps);
  h.engine = engine;
  // a page has one DJ: each test is another page
  vi.resetModules();
  const { DjMenu } = await import('./dj-menu');
  const { QueueList } = await import('./queue-list');
  function Shown() {
    const state = useSyncExternalStore(engine.subscribe, engine.getState);
    return (
      <>
        <DjMenu state={state} />
        <QueueList state={state} />
      </>
    );
  }
  engine.playItems(items);
  await act(async () => void render(<Shown />));
}

beforeEach(() => {
  asked = [];
  h.visiting = false;
  server.use(
    http.get('*/api/player/music/dj', () =>
      HttpResponse.json({ success: true, modes: MODES, queue_max: 8 }),
    ),
    http.get('*/api/player/music/dj/:mode', ({ request, params }) => {
      asked.push(new URL(request.url));
      return HttpResponse.json({
        success: true,
        mode: params.mode,
        planned: 1,
        picks: [
          {
            at: 0,
            mode: params.mode,
            track: {
              track_id: 70 + asked.length,
              title: `Found ${asked.length}`,
              artist: 'The Blues',
              album_id: 5,
              album: 'Sky',
              duration_ms: 180000,
            },
          },
        ],
        reason: null,
        message: null,
      });
    }),
  );
});
afterEach(() => vi.restoreAllMocks());

const open = async () => {
  fireEvent.click(screen.getByRole('button', { name: /^DJ/ }));
  await screen.findByRole('menuitemradio', { name: /Sound-alikes/ });
};
const pick = async (name: RegExp) => {
  await act(async () => void fireEvent.click(screen.getByRole('menuitemradio', { name })));
};

it('offers what the server can do, and says what it does', async () => {
  await show([track('1'), track('2')]);
  await open();
  const menu = screen.getByRole('menu');
  expect(
    within(menu)
      .getAllByRole('menuitemradio')
      .map((x) => x.textContent),
  ).toEqual([
    'OffOnly what you queue.✓',
    'Sound-alikesThe one that sounds most like it.',
    "Same artistStays with who's playing.",
  ]);
  expect(menu).toHaveTextContent('Your own queue stays.');
  expect(within(menu).queryByRole('menuitem', { name: /Pick other songs/ })).toBeNull();
});

it('a way picked: its songs stand in the queue with the way they came', async () => {
  await show([track('1'), track('2')]);
  await open();
  await pick(/Sound-alikes/);
  const row = await screen.findByText('Found 1');
  await screen.findByText('Found 2');
  expect(row.closest('li')).toHaveTextContent('Sound-alikes · The Blues');
  expect(asked[0].searchParams.get('queue')).toBe('1,2');
  expect(asked[0].searchParams.get('last')).toBe('1');
  // the menu stays open and says how it goes, and the button is lit
  expect(screen.getByRole('menu')).toHaveTextContent('2 of its songs are coming up');
  const button = screen.getByRole('button', { name: 'DJ: Sound-alikes' });
  expect(button).toHaveAttribute('data-active', 'true');
  expect(screen.getByRole('menuitemradio', { name: /Sound-alikes/ })).toBeChecked();

  await act(
    async () => void fireEvent.click(screen.getByRole('menuitem', { name: /other songs/ })),
  );
  await screen.findByText('Found 4');
  expect(asked.at(-1)?.searchParams.get('exclude')).toContain('71');
  expect(screen.queryByText('Found 1')).toBeNull();

  await pick(/^Off/);
  expect(screen.queryByText(/^Found/)).toBeNull();
  expect(screen.getByRole('button', { name: 'DJ' })).not.toHaveAttribute('data-active');
});

it('a menu that would begin left of the screen moves in', async () => {
  await show([track('1'), track('2')]);
  const at = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect');
  at.mockReturnValue({ left: -120, width: 300 } as DOMRect);
  await open();
  expect(screen.getByRole('menu').style.right).toBe('-130px');
  at.mockReturnValue({ left: 200, width: 300 } as DOMRect);
  await pick(/Sound-alikes/);
  expect(screen.getByRole('menu').style.right).toBe('');
});

it('an older server says so', async () => {
  server.use(
    http.get('*/api/player/music/dj', () => HttpResponse.json({ error: 'no' }, { status: 404 })),
  );
  await show([track('1'), track('2')]);
  fireEvent.click(screen.getByRole('button', { name: 'DJ' }));
  expect(await screen.findByText(/doesn't know the DJ yet/)).toBeInTheDocument();
});

it.each([
  ['a book', { item: { type: 'audiobook' as const, id: '1', title: 'A book' } }],
  ['a visit', { visiting: true }],
])(
  'no button for %s',
  async (_what, { item, visiting }: { item?: PlayItem; visiting?: boolean }) => {
    h.visiting = !!visiting;
    await show([item ?? track('1'), track('2')]);
    expect(screen.queryByRole('button', { name: /^DJ/ })).toBeNull();
  },
);
