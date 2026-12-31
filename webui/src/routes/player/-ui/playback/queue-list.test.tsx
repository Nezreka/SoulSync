/** what's next as rows: moved, taken out and brought back, on the real engine */

import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { useSyncExternalStore } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FakeMedia } from '@/test/fake-media';

import type { EngineDeps } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';

import { PlayerEngine } from '../../-engine/engine';
import { NoticeHost } from '../notice';
import { QueueActions, QueueList } from './queue-list';

const h = vi.hoisted(() => ({ engine: null as unknown }));
const add = vi.hoisted(() => vi.fn());
vi.mock('../music/add-to-playlist', () => ({ openAddToPlaylist: add }));
vi.mock('./use-player', () => ({ getEngine: () => h.engine, usePlayer: () => ({ item: null }) }));

const track = (id: string, more: Partial<PlayItem> = {}): PlayItem => ({
  type: 'track',
  id,
  title: `song ${id}`,
  ...more,
});
let engine: PlayerEngine;

function Shown() {
  const state = useSyncExternalStore(
    (l) => engine.subscribe(l),
    () => engine.getState(),
  );
  return (
    <>
      <QueueActions state={state} />
      <QueueList state={state} />
      <NoticeHost />
    </>
  );
}

async function show(items: PlayItem[], flowOrder?: EngineDeps['flowOrder']) {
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
    flowOrder,
  } as unknown as EngineDeps);
  h.engine = engine;
  engine.playItems(items);
  render(<Shown />);
  await act(async () => {});
}

const order = () =>
  engine
    .getState()
    .queue.items.map((x) => x.id)
    .join('');
const grip = (id: string) => screen.getByRole('button', { name: `Move song ${id}` });
const undo = () => fireEvent.click(screen.getByRole('button', { name: 'Undo' }));

describe('the queue as rows', () => {
  beforeEach(() => {
    // each row is 50 high, from 100 down
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
      function (this: HTMLElement) {
        const at = this.dataset.index;
        const top = at ? 100 + (Number(at) - 1) * 50 : 0;
        return { top, height: at ? 50 : 2000, bottom: top + (at ? 50 : 2000) } as DOMRect;
      },
    );
  });
  afterEach(() => vi.restoreAllMocks());

  const drag = (id: string, y: number) => {
    fireEvent.pointerDown(grip(id), { button: 0, clientY: 0, pointerId: 1 });
    fireEvent.pointerMove(grip(id), { clientY: y, pointerId: 1 });
    fireEvent.pointerUp(grip(id), { clientY: y, pointerId: 1 });
    fireEvent.click(grip(id));
  };

  it('drags a row down and up, never before what plays', async () => {
    await show(['1', '2', '3', '4', '5'].map((x) => track(x)));
    drag('2', 220); // the upper half of the third row is 200 to 225
    expect(order()).toBe('13245');
    drag('5', 0);
    expect(order()).toBe('15324');
    drag('5', 1900);
    expect(order()).toBe('13245');
    // and the click a drag ends with doesn't pick the row up
    expect(grip('5')).toHaveAttribute('aria-pressed', 'false');
  });

  it('drops the row that was picked up when the song changed meanwhile', async () => {
    await show(['1', '2', '3', '4', '5'].map((x) => track(x)));
    fireEvent.pointerDown(grip('4'), { button: 0, pointerId: 1 });
    act(() => engine.next());
    fireEvent.pointerMove(grip('4'), { clientY: 230, pointerId: 1 }); // before the 4th row
    fireEvent.pointerMove(grip('4'), { clientY: 160, pointerId: 1 }); // before "3"
    fireEvent.pointerUp(grip('4'), { pointerId: 1 });
    expect(order()).toBe('12435');
    expect(engine.getState().item?.id).toBe('2');
  });

  it('moves a row with the arrow keys once it’s picked up, and keeps the focus on it', async () => {
    await show(['1', '2', '3', '4'].map((x) => track(x)));
    const page = vi.fn();
    window.addEventListener('keydown', page);
    fireEvent.keyDown(grip('2'), { key: 'ArrowDown' });
    expect(order()).toBe('1234'); // not picked up yet: the arrows are the page's
    expect(page).toHaveBeenCalledTimes(1);
    fireEvent.click(grip('2'));
    expect(grip('2')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.keyDown(grip('2'), { key: 'ArrowDown' });
    fireEvent.keyDown(grip('2'), { key: 'ArrowDown' });
    fireEvent.keyDown(grip('2'), { key: 'ArrowDown' });
    expect(order()).toBe('1342');
    expect(grip('2')).toHaveFocus();
    fireEvent.keyDown(grip('2'), { key: 'ArrowUp' });
    expect(order()).toBe('1324');
    fireEvent.keyDown(grip('2'), { key: 'Escape' });
    expect(grip('2')).toHaveAttribute('aria-pressed', 'false');
    expect(page).toHaveBeenCalledTimes(1);
    window.removeEventListener('keydown', page);
  });

  it('takes a row out, and undo puts it back in its place', async () => {
    await show(['1', '2', '3', '4'].map((x) => track(x)));
    fireEvent.click(screen.getByRole('button', { name: 'Remove song 3' }));
    expect(order()).toBe('124');
    act(() => engine.append([track('9')]));
    undo();
    expect(order()).toBe('12349');
  });

  it('clears what’s next, and undo brings it back with what was added since', async () => {
    await show(['1', '2', '3'].map((x) => track(x)));
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    expect(order()).toBe('1');
    act(() => engine.append([track('9')]));
    undo();
    expect(order()).toBe('1239');
  });

  it('goes on a playlist whole, without what plays by itself afterwards', async () => {
    await show([track('1'), track('2'), track('3'), track('4', { similar: true })]);
    act(() => engine.jump(1));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(add.mock.calls[0][0].map((x: { title: string }) => x.title)).toEqual([
      'song 1',
      'song 2',
      'song 3',
    ]);
  });

  it('flows, and undo is the order it had', async () => {
    await show(
      ['1', '2', '3', '4'].map((x) => track(x)),
      async () => ['1', '4', '2', '3'],
    );
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Flow order' })));
    expect(order()).toBe('1423');
    undo();
    expect(order()).toBe('1234');
  });

  it('a song queued twice is two rows, and the one moved is the one that moves', async () => {
    const twice = track('2');
    await show([track('1'), twice, track('3'), twice, track('5')]);
    const [, second] = screen.getAllByRole('button', { name: 'Move song 2' });
    fireEvent.click(second);
    fireEvent.keyDown(second, { key: 'ArrowDown' });
    expect(order()).toBe('12352');
  });

  it('draws a long queue a part at a time', async () => {
    await show(Array.from({ length: 451 }, (_, i) => track(`n${i}`)));
    const rows = () => within(screen.getByRole('list')).getAllByRole('button', { name: /^Move/ });
    expect(rows()).toHaveLength(200);
    fireEvent.click(screen.getByRole('button', { name: '250 more' }));
    expect(rows()).toHaveLength(400);
  });
});
