import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { type RefObject } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { stubCtx } from '@/lib/visualizer/test-ctx';

import type { PlayerState } from '../../../../-engine/engine';
import type { WholeProps } from '../whole';

import { OURS } from '../../../../-skins/color';
import { lookOf } from '../../../../-skins/look';
import { readKept } from '../../../../-skins/pocket/keep';
import { DEFAULT_SKIN, findSkin } from '../../../../-skins/shelf';
import { skins } from '../../../../-skins/store';
import { PocketPlayer } from './pocket-player';

const engine = vi.hoisted(() => ({
  toggle: vi.fn(),
  seek: vi.fn(),
  skip: vi.fn(),
  jump: vi.fn(),
  next: vi.fn(),
  previous: vi.fn(),
  stop: vi.fn(),
  setVolume: vi.fn(),
  setRate: vi.fn(),
  setSleep: vi.fn(),
  toggleShuffle: vi.fn(),
  cycleRepeat: vi.fn(),
  levels: () => null,
  analyser: () => null,
}));
vi.mock('../../use-player', () => ({
  getEngine: () => engine,
  usePlayer: vi.fn(),
  playItems: vi.fn(),
}));
const notify = vi.hoisted(() => vi.fn());
vi.mock('../../../notice', () => ({ notify }));
vi.mock('../../../sections', () => ({
  useSections: () => ({ music: true, podcasts: true, audiobooks: true, visiting: false }),
}));
vi.mock('../../../social/listen-together', () => ({ useTogether: () => null }));
const like = vi.hoisted(() => ({
  song: { title: 'x' },
  isLiked: false,
  busy: false,
  toggle: vi.fn(),
}));
vi.mock('../../../music/song-actions', () => ({
  useLike: () => like,
  useFetchSong: () => ({ offered: false, asked: false, fetch: vi.fn() }),
  startsJourneys: () => true,
}));

const song = (n: number) => ({
  type: 'track' as const,
  id: String(n),
  title: `Song ${n}`,
  subtitle: 'Jon Hopkins',
  parentTitle: 'Immunity',
  href: '/player/music/album/7',
});
const items = [1, 2, 3].map(song);
const state = (over: Partial<PlayerState> = {}): PlayerState =>
  ({
    status: 'playing',
    kind: 'audio',
    item: items[0],
    position: 60,
    duration: 200,
    volume: 1,
    muted: false,
    sleep: null,
    chapters: [],
    queue: { items, index: 0, order: null, shuffle: false, repeat: 'off' },
    trackAnalysis: null,
    transitionPlan: null,
    level: null,
    source: { url: 'x', audio: { format: 'FLAC', lossless: true, bitrate_kbps: 900 } },
    ...over,
  }) as unknown as PlayerState;

const own: RefObject<((e: KeyboardEvent) => boolean) | null> = { current: null };
function show(over: Partial<WholeProps> = {}) {
  const props: WholeProps = {
    state: state(),
    look: lookOf(findSkin('pocket-chalk'), OURS),
    art: null,
    wave: [],
    marks: [],
    quality: null,
    word: null,
    still: false,
    resting: false,
    held: null,
    onHold: vi.fn(),
    keys: own,
    onClose: vi.fn(),
    onSkins: vi.fn(),
    onEq: vi.fn(),
    onStats: vi.fn(),
    ...over,
  };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const ui = (p: WholeProps) => (
    <QueryClientProvider client={client}>
      <PocketPlayer {...p} />
    </QueryClientProvider>
  );
  const { rerender } = render(ui(props));
  return { props, again: (more: Partial<WholeProps>) => rerender(ui({ ...props, ...more })) };
}
const key = (k: string, target?: HTMLElement) => {
  let took: boolean | undefined;
  const e = new KeyboardEvent('keydown', { key: k });
  Object.defineProperty(e, 'target', { value: target ?? document.body });
  act(() => {
    took = own.current?.(e);
  });
  return took;
};
beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  );
  vi.stubGlobal('requestAnimationFrame', () => 1);
  vi.stubGlobal('cancelAnimationFrame', () => undefined);
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve(new Response('{}', { status: 200 }))),
  );
  const { ctx } = stubCtx();
  const image = (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4) });
  Object.assign(ctx, { createImageData: image, putImageData: vi.fn(), clearRect: vi.fn() });
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx as never);
  HTMLElement.prototype.setPointerCapture = vi.fn();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

/** the case is 430 wide in a window like this one, and the wheel 335 across */
const wheelAt = (angle: number, r = 0.7) => ({
  clientX: 200 + Math.cos(angle) * 200 * r,
  clientY: 200 + Math.sin(angle) * 200 * r,
  pointerId: 1,
});
const wheel = () => document.querySelector('[data-key="menu"]')!.parentElement!;
const UP = -Math.PI / 2;
const KEYS = { menu: UP, next: 0, play: -UP, previous: Math.PI };
const press = (which: keyof typeof KEYS | 'pick') => {
  const at = which === 'pick' ? wheelAt(0, 0) : wheelAt(KEYS[which]);
  fireEvent.pointerDown(wheel(), at);
  fireEvent.pointerUp(wheel(), at);
};
/** a thumb goes on by ``steps`` */
const turn = (steps: number) => {
  fireEvent.pointerDown(wheel(), wheelAt(1));
  for (let i = 1; i <= Math.abs(steps) * 2; i++)
    fireEvent.pointerMove(wheel(), wheelAt(1 + (Math.sign(steps) * i * Math.PI) / 23.99));
  fireEvent.pointerUp(wheel(), wheelAt(1));
};
const title = () => document.querySelector('h2')?.textContent;
/** the lines on the glass. a page on its way out has some too */
const options = () =>
  [...document.querySelectorAll('[role="option"]')].filter((o) => !o.closest('[inert]'));
const line = () => options().find((o) => o.getAttribute('aria-selected') === 'true')?.textContent;
const lines = () => options().map((o) => o.textContent);
const down = (title: string) => {
  for (let i = 0; i < 30 && !line()?.startsWith(title); i++) key('ArrowDown');
};

describe('the pocket player', () => {
  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      width: 400,
      height: 400,
    } as DOMRect);
    Object.defineProperty(window, 'innerWidth', { value: 1280, configurable: true });
    Object.defineProperty(window, 'innerHeight', { value: 900, configurable: true });
  });

  it('opens on the song, and its keys play it', () => {
    show();
    expect(title()).toBe('Now Playing');
    expect(screen.getByText('Song 1')).toBeVisible();
    expect(screen.getByText('1 of 3')).toBeVisible();
    press('next');
    press('previous');
    press('play');
    for (const did of ['next', 'previous', 'toggle'] as const)
      expect(engine[did], did).toHaveBeenCalledTimes(1);
  });

  it('its wheel is the volume there, and only as loud as it goes', () => {
    show({ state: state({ volume: 0.5 }) });
    turn(3);
    expect(engine.setVolume).toHaveBeenLastCalledWith(expect.closeTo(0.602, 2));
    expect(screen.getByText('60%')).toBeVisible();
    turn(-30);
    expect(engine.setVolume).toHaveBeenLastCalledWith(0);
    turn(40);
    expect(engine.setVolume).toHaveBeenLastCalledWith(1);
  });

  it('a boosted volume can be turned down, not further up', () => {
    show({ state: state({ volume: 1.5 }) });
    turn(1);
    expect(engine.setVolume).toHaveBeenLastCalledWith(1.5);
    turn(-1);
    expect(engine.setVolume).toHaveBeenLastCalledWith(expect.closeTo(1.466, 3));
  });

  it('the middle key goes on to seeking, the cover, and the song again', () => {
    vi.useFakeTimers();
    show();
    press('pick');
    expect(screen.getByText('Turn to seek')).toBeVisible();
    turn(4);
    expect(screen.getByRole('slider', { name: 'Seek' })).toHaveAttribute('aria-valuenow', '68');
    expect(engine.seek).not.toHaveBeenCalled();
    act(() => void vi.advanceTimersByTime(700));
    expect(engine.seek).toHaveBeenCalledWith(68);
    press('pick');
    expect(screen.queryByText('Song 1')).toBeNull();
    press('pick');
    expect(screen.getByText('Song 1')).toBeVisible();
    // left alone, seeking ends by itself
    press('pick');
    act(() => void vi.advanceTimersByTime(6100));
    expect(screen.queryByText('Turn to seek')).toBeNull();
    vi.useRealTimers();
  });

  it('menu goes to the lists, and the wheel through them', async () => {
    show();
    press('menu');
    expect(title()).toBe('SoulSync');
    expect(line()).toBe('Music');
    turn(4);
    expect(line()).toBe('Extras');
    turn(-1);
    expect(line()).toBe('Up Next');
    press('pick');
    expect(title()).toBe('Up Next');
    expect(lines()).toEqual(['Song 2', 'Song 3']);
    turn(1);
    press('pick');
    expect(engine.jump).toHaveBeenCalledWith(2);
    await act(async () => {});
    expect(title()).toBe('Now Playing');
  });

  it('a song from a list brings the song page, and menu goes back into the list', async () => {
    show();
    press('menu');
    down('Up Next');
    key('Enter');
    await act(async () => {
      key('Enter');
      await Promise.resolve();
    });
    expect(title()).toBe('Now Playing');
    key('Backspace');
    expect(title()).toBe('Up Next');
    press('menu');
    expect(title()).toBe('SoulSync');
  });

  it('menu on the first list and escape on the song put it away', () => {
    const { props } = show();
    expect(key('Escape')).toBe(false);
    press('menu');
    press('menu');
    expect(props.onClose).toHaveBeenCalledTimes(1);
  });

  it('held keys do their other thing, once', () => {
    vi.useFakeTimers();
    show();
    fireEvent.pointerDown(wheel(), wheelAt(KEYS.next));
    act(() => void vi.advanceTimersByTime(1010));
    expect(engine.skip.mock.calls).toEqual([[4], [4], [4]]);
    fireEvent.pointerUp(wheel(), wheelAt(KEYS.next));
    expect(engine.next).not.toHaveBeenCalled();
    act(() => void vi.advanceTimersByTime(1000));
    expect(engine.skip).toHaveBeenCalledTimes(3);
    fireEvent.pointerDown(wheel(), wheelAt(0, 0));
    act(() => void vi.advanceTimersByTime(510));
    fireEvent.pointerUp(wheel(), wheelAt(0, 0));
    expect(title()).toBe('This Song');
    expect(lines()[0]).toContain('Liked');
    fireEvent.pointerDown(wheel(), wheelAt(KEYS.menu));
    act(() => void vi.advanceTimersByTime(510));
    fireEvent.pointerUp(wheel(), wheelAt(KEYS.menu));
    expect(title()).toBe('SoulSync');
    vi.useRealTimers();
  });

  it('on hold nothing turns or presses, and it says why', () => {
    show();
    const hold = screen.getByRole('switch', { name: 'Hold' });
    fireEvent.click(hold);
    expect(hold).toBeChecked();
    expect(screen.getByRole('img', { name: 'Hold is on' })).toBeInTheDocument();
    press('next');
    turn(5);
    expect(key('ArrowUp')).toBe(true);
    fireEvent.wheel(wheel(), { deltaY: 500 });
    expect(engine.next).not.toHaveBeenCalled();
    expect(engine.setVolume).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith('Hold is on. Slide it back at the top.');
    fireEvent.click(hold);
    press('next');
    expect(engine.next).toHaveBeenCalledTimes(1);
  });

  it('a mouse wheel goes down a list, and up is louder', () => {
    show({ state: state({ volume: 0.5 }) });
    fireEvent.wheel(wheel(), { deltaY: -100 });
    expect(engine.setVolume).toHaveBeenLastCalledWith(expect.closeTo(0.568, 3));
    press('menu');
    fireEvent.wheel(wheel(), { deltaY: 100 });
    expect(line()).toBe('Shuffle Songs');
  });

  it('settings say what they are set to, and a pick goes back', () => {
    const { again } = show();
    press('menu');
    down('Settings');
    key('Enter');
    expect(lines().slice(0, 2)).toEqual(['ShuffleOff', 'RepeatOff']);
    key('Enter');
    expect(engine.toggleShuffle).toHaveBeenCalledTimes(1);
    again({ state: state({ queue: { ...state().queue, shuffle: true } }) });
    expect(line()).toBe('ShuffleOn');
    down('Sleep timer');
    key('ArrowRight');
    expect(title()).toBe('Sleep timer');
    down('30');
    key('Enter');
    expect(engine.setSleep).toHaveBeenCalledTimes(1);
    expect(title()).toBe('Settings');
  });

  it('the clicker is remembered, and the usual player is one line away', () => {
    const left = vi.spyOn(skins, 'set').mockReturnValue(undefined as never);
    show();
    press('menu');
    down('Settings');
    key('Enter');
    down('Clicker');
    key('Enter');
    expect(line()).toBe('ClickerOn');
    expect(readKept().clicks).toBe(true);
    down('Usual player');
    key('Enter');
    expect(left).toHaveBeenCalledWith(DEFAULT_SKIN);
  });

  it('a list that gets no answer can be asked again', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(new Response('{}', { status: 500 }))),
    );
    show();
    press('menu');
    key('Enter');
    await act(async () => {});
    expect(title()).toBe('Music');
    down('Recently Added');
    key('Enter');
    expect(screen.getByText('Loading')).toBeVisible();
    expect(await screen.findByRole('option', { name: /Try again/ })).toBeVisible();
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          new Response('{"albums":[{"id":7,"title":"Immunity","artist_name":"Jon Hopkins"}]}', {
            headers: { 'content-type': 'application/json' },
          }),
        ),
      ),
    );
    key('Enter');
    expect(await screen.findByRole('option', { name: /Immunity/ })).toBeVisible();
  });

  it('has the old pictures and a game', () => {
    show();
    press('menu');
    down('Extras');
    key('Enter');
    expect(lines()).toEqual(['Lamps', 'Scope', 'Stars', 'Maze', 'Pipes', 'Covers', 'Bricks']);
    down('Bricks');
    key('Enter');
    expect(title()).toMatch(/^0 +♥/);
    expect(screen.getByText('Press the middle key')).toBeVisible();
    // the arrows move the bat, and not the song
    expect(key('ArrowRight')).toBe(true);
    key('Backspace');
    expect(title()).toBe('Extras');
  });

  it('a book has its chapters and its speed, and nothing about songs', () => {
    const book = { type: 'audiobook' as const, id: 'B1', title: 'Dune', subtitle: 'F. Herbert' };
    show({
      state: state({
        item: book,
        rate: 1,
        queue: { ...state().queue, items: [book] },
        chapters: [
          { start: 0, title: 'One' },
          { start: 50, title: 'Two' },
          { start: 100, title: 'Three' },
        ],
      }),
    });
    expect(screen.getByText('Two')).toBeVisible();
    key('Backspace');
    down('Settings');
    key('Enter');
    expect(lines()[0]).toBe('SpeedNormal');
    expect(lines().join()).not.toMatch(/Shuffle|AutoMix|Equalizer/);
  });

  it('says it when something is wrong with the song', () => {
    show({ word: 'This file could not be read' });
    expect(screen.getByRole('status')).toHaveTextContent('This file could not be read');
  });

  it('the old glass has every page too', () => {
    show({ look: lookOf(findSkin('pocket-2001'), OURS) });
    expect(title()).toBe('Now Playing');
    key('q');
    expect(lines()).toEqual(['Song 2', 'Song 3']);
    key('Backspace');
    expect(title()).toBe('Now Playing');
  });
});
