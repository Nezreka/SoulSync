import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { type RefObject } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { stubCtx } from '@/lib/visualizer/test-ctx';

import type { PlayerState } from '../../../../-engine/engine';
import type { WholeProps } from '../whole';

import { OURS } from '../../../../-skins/color';
import { forgetDesk, readDesk } from '../../../../-skins/desktop/desk';
import { ICONS, oldIcon } from '../../../../-skins/desktop/icons';
import { dotSize, oldLook } from '../../../../-skins/desktop/look';
import { Motor } from '../../../../-skins/desktop/motor';
import { lookOf } from '../../../../-skins/look';
import { findSkin, SHELF } from '../../../../-skins/shelf';
import { skins } from '../../../../-skins/store';
import { DesktopPlayer, shapeOf } from './desktop-player';

const engine = vi.hoisted(() => ({
  toggle: vi.fn(),
  seek: vi.fn(),
  jump: vi.fn(),
  next: vi.fn(),
  previous: vi.fn(),
  stop: vi.fn(),
  setVolume: vi.fn(),
  setMuted: vi.fn(),
  setSleep: vi.fn(),
  toggleShuffle: vi.fn(),
  cycleRepeat: vi.fn(),
  refreshTransitionPlan: vi.fn(),
  levels: () => null,
  analyser: () => null,
}));
vi.mock('../../use-player', () => ({
  getEngine: () => engine,
  usePlayer: vi.fn(),
  playItems: vi.fn(),
}));
const dj = vi.hoisted(() => ({
  state: { mode: null, modes: null, busy: false, ahead: 0, line: null } as Record<string, unknown>,
  offer: vi.fn(),
  choose: vi.fn(),
}));
vi.mock('../../use-dj', () => ({ getDj: () => dj, useDj: () => dj.state }));
vi.mock('../../../kit', () => ({
  PlayerLink: ({ children, onClick }: { children: React.ReactNode; onClick: () => void }) => (
    <a href="#album" onClick={onClick}>
      {children}
    </a>
  ),
}));
vi.mock('../../queue-list', () => ({
  QueueActions: () => null,
  QueueList: () => <div>the usual queue</div>,
}));
vi.mock('../../../social/listen-together', () => ({
  ListenTogetherButton: () => null,
  useTogether: () => null,
}));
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
    look: lookOf(findSkin('desktop-95'), OURS),
    art: null,
    wave: [],
    marks: [{ id: 1, at: 100, label: 'the drop', who: 'You', mine: true }],
    quality: { label: 'FLAC 16/44.1 · Direct', tone: 'lossless', replayGain: null, path: 'Direct' },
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
      <DesktopPlayer {...p} />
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
const open = (menu: string) => fireEvent.click(screen.getByRole('menuitem', { name: menu }));

beforeEach(() => {
  localStorage.clear();
  forgetDesk();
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

describe('the 1995 desktop', () => {
  it('has the keys, and they play the song', () => {
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    fireEvent.click(screen.getByRole('button', { name: 'Previous' }));
    fireEvent.click(screen.getByRole('button', { name: 'Shuffle' }));
    fireEvent.click(screen.getByRole('button', { name: 'Repeat off' }));
    for (const did of ['toggle', 'next', 'previous', 'toggleShuffle', 'cycleRepeat'] as const)
      expect(engine[did], did).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('status')).toHaveTextContent('Track 1 of 3');
  });

  it("in a listening room the order isn't yours to change", () => {
    show({ state: state({ room: true }) });
    expect(screen.getByRole('button', { name: 'Shuffle' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Repeat off' })).toBeDisabled();
    open('Sound');
    expect(screen.queryByRole('menuitem', { name: /AutoMix/ })).toBeNull();
    expect(screen.queryByRole('menuitem', { name: /Play on/ })).toBeNull();
  });

  it('seeks where the blocks are let go, and says the time on the way', () => {
    const { props } = show();
    const wave = screen.getByRole('slider', { name: 'Seek' });
    vi.spyOn(wave, 'getBoundingClientRect').mockReturnValue({ left: 0, width: 400 } as DOMRect);
    fireEvent.pointerMove(wave, { clientX: 200 });
    expect(wave).toHaveTextContent('1:40 the drop');
    fireEvent.pointerDown(wave, { clientX: 100, button: 0, pointerId: 1 });
    fireEvent.pointerMove(wave, { clientX: 300, pointerId: 1 });
    expect(props.onHold).toHaveBeenLastCalledWith(150);
    expect(wave).toHaveTextContent('2:30');
    expect(engine.seek).not.toHaveBeenCalled();
    fireEvent.pointerUp(wave, { clientX: 300, button: 0, pointerId: 1 });
    expect(engine.seek).toHaveBeenCalledWith(150);
    expect(props.onHold).toHaveBeenLastCalledWith(null);
  });

  it('turns the volume, past its own loudness too, with the arrows when the rail has the focus', () => {
    show({ state: state({ volume: 1.48 }) });
    const rail = screen.getByRole('slider', { name: 'Volume' });
    expect(rail).toHaveAttribute('aria-valuetext', '148%');
    expect(key('ArrowRight', rail)).toBe(true);
    expect(engine.setVolume).toHaveBeenLastCalledWith(1.5);
    // anywhere else they're for the song
    expect(key('ArrowRight')).toBe(false);
  });

  it('goes through its menus with the arrow keys', () => {
    show();
    open('Song');
    const menu = screen.getByRole('menu', { name: 'Song' });
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(document.activeElement).toHaveTextContent('Liked');
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowRight' });
    const sound = screen.getByRole('menu', { name: 'Sound' });
    const sleep = within(sound).getByRole('menuitem', { name: /Sleep timer/ });
    sleep.focus();
    fireEvent.keyDown(sleep, { key: 'ArrowRight' });
    expect(document.activeElement).toHaveTextContent('5 minutes');
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
    fireEvent.click(document.activeElement!);
    expect(engine.setSleep).toHaveBeenCalledWith(15);
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('has the DJ among the sounds, with the ways your server knows', () => {
    show();
    expect(dj.offer).toHaveBeenCalled();
    open('Sound');
    // it hasn't said yet
    expect(screen.getByRole('menuitem', { name: /^DJ/ })).toBeDisabled();
    cleanup();
    dj.state = {
      ...dj.state,
      modes: [{ id: 'twin', name: 'Sound-alikes', about: 'The nearest one.', holds: false }],
    };
    show();
    open('Sound');
    const line = screen.getByRole('menuitem', { name: /^DJ/ });
    expect(line).toHaveTextContent('Off');
    fireEvent.click(line);
    fireEvent.click(screen.getByText('Sound-alikes'));
    expect(dj.choose).toHaveBeenCalledWith(expect.objectContaining({ id: 'twin' }));
  });

  it('shuts one menu at a time, and all of them at a click beside', () => {
    show();
    open('Sound');
    fireEvent.click(screen.getByRole('menuitem', { name: /Sleep timer/ }));
    expect(screen.getAllByRole('menu')).toHaveLength(2);
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.getAllByRole('menu')).toHaveLength(1);
    fireEvent.pointerDown(screen.getByRole('button', { name: 'Pause' }));
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it("drops down what's next, and plays what you pick", () => {
    show();
    fireEvent.click(screen.getByRole('button', { name: /what’s next/ }));
    fireEvent.click(screen.getByRole('button', { name: /^Song 3/ }));
    expect(engine.jump).toHaveBeenCalledWith(2);
    expect(screen.queryByRole('button', { name: /^Song 3/ })).toBeNull();
  });

  it('keeps the page and the picture you left it on', () => {
    show();
    fireEvent.click(screen.getByRole('tab', { name: 'Monitor' }));
    fireEvent.click(screen.getByRole('radio', { name: 'Pipes' }));
    cleanup();
    forgetDesk();
    show();
    expect(screen.getByRole('tab', { name: 'Monitor' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('radio', { name: 'Pipes' })).toBeChecked();
    expect(readDesk('{"tab":"disk","show":9,"colours":"3"}')).toEqual(readDesk('nonsense'));
    expect(readDesk('null').saver).toBe(true);
  });

  it('takes its own keys and leaves the rest to the player', () => {
    show();
    expect(key('l')).toBe(true);
    expect(screen.getByRole('tab', { name: 'Lyrics' })).toHaveAttribute('aria-selected', 'true');
    expect(key('q')).toBe(true);
    expect(screen.getByRole('dialog', { name: 'Queue' })).toHaveTextContent('the usual queue');
    expect(key('Escape')).toBe(true);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(key('Escape')).toBe(false);
    expect(key('n')).toBe(false);
  });

  it('asks before it leaves 1995', () => {
    const set = vi.spyOn(skins, 'set').mockImplementation(() => undefined);
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Leave this skin' }));
    const box = screen.getByRole('dialog', { name: 'SoulSync' });
    expect(within(box).getByRole('button', { name: 'No' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(set).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Leave this skin' }));
    fireEvent.click(screen.getByRole('button', { name: 'Yes' }));
    expect(set).toHaveBeenCalledTimes(1);
  });

  it('is a screen saver when nobody is there, unless you said no', () => {
    const { again } = show();
    const canvases = () => document.querySelectorAll('canvas').length;
    const before = canvases();
    again({ resting: true });
    expect(canvases()).toBe(before + 1);
    again({ resting: false });
    open('View');
    fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Screen saver' }));
    fireEvent.pointerDown(document.body);
    again({ resting: true });
    expect(canvases()).toBe(before);
  });

  it('says what went wrong where it says what plays', () => {
    show({ word: 'The file is gone' });
    expect(screen.getByRole('status')).toHaveTextContent('The file is gone');
  });
});

describe('its size', () => {
  it('a dot is whole dots of the screen, and the window fits', () => {
    for (const [w, h, sharp] of [
      [1920, 940, 1],
      [1366, 650, 1],
      [1024, 600, 1],
      [2560, 1300, 1],
      [3840, 2000, 1],
      [1920, 950, 2],
      [1536, 730, 1.25],
      [390, 750, 3],
      [844, 390, 3],
      [360, 640, 2.625],
      [820, 1100, 2],
    ]) {
      const d = dotSize(w, h, sharp);
      const real = d * sharp;
      expect(real, `${w} x ${h} at ${sharp}`).toBeCloseTo(Math.round(real), 6);
      const s = shapeOf(w / d, h / d, false);
      expect(s.w).toBeLessThanOrEqual(w / d);
      expect(s.h).toBeLessThanOrEqual(h / d);
      expect(s.w, `${w} x ${h} at ${sharp}`).toBeGreaterThan(s.tall ? 320 : 600);
      expect(s.h, `${w} x ${h} at ${sharp}`).toBeGreaterThan(280);
      // on a phone the letters are never smaller than they'd be on a computer
      expect(d).toBeGreaterThanOrEqual(Math.floor(sharp) / sharp);
    }
  });

  it('every little picture is a whole one', () => {
    for (const name of ICONS) {
      const icon = oldIcon(name);
      expect(icon.w * icon.h, name).toBeGreaterThan(20);
      expect(icon.paths.length, name).toBeGreaterThan(0);
      for (const r of icon.runs) expect(r.x + r.n, name).toBeLessThanOrEqual(icon.w);
      expect(
        icon.paths.every((p) => /^#[0-9a-f]{6}$/.test(p.fill)),
        name,
      ).toBe(true);
    }
  });

  it('words can be read on every one of these windows', () => {
    const all = SHELF.filter((x) => x.stage === 'desktop');
    expect(all).toHaveLength(5);
    for (const one of all) {
      const o = oldLook(lookOf(one, OURS));
      for (const c of Object.values(o)) expect(c, one.id).toHaveLength(4);
      expect(o.ink, one.id).not.toEqual(o.face);
    }
  });
});

describe('the motor', () => {
  const run = (m: Motor, frames: number) => {
    const jobs: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (f: FrameRequestCallback) => jobs.push(f));
    const paint = vi.fn();
    const stop = m.add(paint);
    let at = 0;
    let ran = 0;
    while (jobs.length && ran < frames) {
      at += 1000 / 60;
      ran += 1;
      jobs.shift()!(at);
    }
    return { paint, ran, stop, waits: () => jobs.length };
  };

  it('draws every other picture while it plays, and none once it has come to rest', () => {
    const m = new Motor(engine);
    m.playing = true;
    const first = run(m, 120);
    expect(first.paint.mock.calls.length).toBeGreaterThan(50);
    expect(first.paint.mock.calls.length).toBeLessThan(70);
    first.stop();
    m.playing = false;
    const rest = run(m, 2000);
    expect(rest.ran).toBeLessThan(700);
    expect(rest.waits()).toBe(0);
    expect(m.clock.pace).toBe(0);
  });

  it('is one picture when less motion was asked for', () => {
    const m = new Motor(engine);
    m.playing = true;
    m.still = true;
    const { paint, waits } = run(m, 100);
    expect(paint).toHaveBeenCalledTimes(1);
    expect(waits()).toBe(0);
  });
});
