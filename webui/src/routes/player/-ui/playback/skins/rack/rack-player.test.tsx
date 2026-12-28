import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { type RefObject } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { stubCtx } from '@/lib/visualizer/test-ctx';

import type { PlayerState } from '../../../../-engine/engine';
import type { WholeProps } from '../whole';

import { EQ_PRESETS, getActiveEqProfile, resetEqForTests } from '../../../../-engine/eq';
import { OURS } from '../../../../-skins/color';
import { lookOf } from '../../../../-skins/look';
import { findSkin } from '../../../../-skins/shelf';
import { RackPlayer } from './rack-player';

const engine = vi.hoisted(() => ({
  toggle: vi.fn(),
  seek: vi.fn(),
  skip: vi.fn(),
  jump: vi.fn(),
  next: vi.fn(),
  previous: vi.fn(),
  stop: vi.fn(),
  setVolume: vi.fn(),
  setMuted: vi.fn(),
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
vi.mock('../../../notice', () => ({ notify: vi.fn() }));
vi.mock('../../queue-list', () => ({
  QueueList: () => <p>the queue</p>,
  QueueActions: () => null,
}));
vi.mock('../../lyrics-panel', () => ({ LyricsPanel: () => <p>all the words</p> }));
vi.mock('../../../social/listen-together', () => ({
  useTogether: () => null,
  ListenTogetherButton: () => null,
}));
const like = vi.hoisted(() => ({
  song: { title: 'x' } as object | null,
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
    item: items[1],
    position: 65,
    duration: 200,
    volume: 0.6,
    muted: false,
    rate: 1,
    sleep: null,
    chapters: [],
    queue: { items, index: 1, order: null, shuffle: false, repeat: 'off' },
    trackAnalysis: null,
    transitionPlan: null,
    level: null,
    ...over,
  }) as unknown as PlayerState;

const own: RefObject<((e: KeyboardEvent) => boolean) | null> = { current: null };
function show(over: Partial<WholeProps> = {}) {
  const props: WholeProps = {
    state: state(),
    look: lookOf(findSkin('silver-stack'), OURS),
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
      <RackPlayer {...p} />
    </QueryClientProvider>
  );
  const { rerender } = render(ui(props));
  return { props, again: (more: Partial<WholeProps>) => rerender(ui({ ...props, ...more })) };
}
const key = (k: string) => {
  let took: boolean | undefined;
  act(() => {
    took = own.current?.(new KeyboardEvent('keydown', { key: k }));
  });
  return took;
};
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }));
const slider = (name: string) => screen.getByRole('slider', { name });
let words = '{}';
beforeEach(() => {
  localStorage.clear();
  resetEqForTests();
  words = '{}';
  Object.assign(like, { song: { title: 'x' }, isLiked: false, busy: false });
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
    vi.fn((url: Request | string) =>
      Promise.resolve(
        new Response(/lyrics/.test(typeof url === 'string' ? url : url.url) ? words : '{}', {
          status: 200,
          headers: { 'content-type': 'application/json' },
        }),
      ),
    ),
  );
  const { ctx } = stubCtx();
  Object.assign(ctx, { getTransform: () => ({ a: 1 }) });
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx as never);
  HTMLElement.prototype.setPointerCapture = vi.fn();
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1200);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(800);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    left: 0,
    top: 0,
    width: 200,
    height: 200,
  } as DOMRect);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('the disc deck', () => {
  it('plays, and every key does what it says', () => {
    const { again } = show();
    press('Pause');
    press('Next');
    press('Previous');
    press('Shuffle');
    press('Repeat off');
    expect(engine.toggle).toHaveBeenCalledTimes(1);
    expect(engine.next).toHaveBeenCalledTimes(1);
    expect(engine.previous).toHaveBeenCalledTimes(1);
    expect(engine.toggleShuffle).toHaveBeenCalledTimes(1);
    expect(engine.cycleRepeat).toHaveBeenCalledTimes(1);
    again({ state: state({ status: 'paused' }) });
    expect(screen.getByRole('button', { name: 'Play' })).toBeTruthy();
  });

  it('shows the song, its number, and the time both ways', () => {
    show();
    expect(screen.getByText('Song 2')).toBeTruthy();
    expect(screen.getByText('Jon Hopkins - Immunity', { collapseWhitespace: true })).toBeTruthy();
    expect(screen.getByRole('img', { name: 'Track 2 of 3' })).toBeTruthy();
    press('Time played 1:05');
    expect(screen.getByRole('button', { name: 'Time left 2:15' })).toBeTruthy();
  });

  it('says more with DISP: the line being sung, what the file is', async () => {
    words = JSON.stringify({ success: true, synced: '[00:10.00]the first\n[01:04.00]the second' });
    show({ quality: { label: 'FLAC 24/96', tone: 'hires', replayGain: null, path: 'Direct' } });
    await screen.findByRole('button', { name: 'Lyrics' });
    press('Display');
    expect(screen.getByText('the second')).toBeTruthy();
    press('Display');
    expect(screen.getByText('FLAC 24/96 Immunity', { collapseWhitespace: true })).toBeTruthy();
    press('Display');
    press('Display');
    expect(screen.getByText('Jon Hopkins - Immunity', { collapseWhitespace: true })).toBeTruthy();
  });

  it('says what went wrong before anything else', () => {
    show({ word: 'It did not load' });
    expect(screen.getByText('It did not load')).toBeTruthy();
  });

  it('is dragged to a place in the song', () => {
    const { props, again } = show();
    fireEvent.pointerDown(slider('Seek'), { clientX: 50, pointerId: 1, button: 0 });
    expect(props.onHold).toHaveBeenLastCalledWith(50);
    again({ held: 50 });
    fireEvent.pointerMove(slider('Seek'), { clientX: 100, pointerId: 1 });
    expect(props.onHold).toHaveBeenLastCalledWith(100);
    fireEvent.pointerUp(slider('Seek'), { clientX: 150, pointerId: 1 });
    expect(engine.seek).toHaveBeenCalledWith(150);
    expect(props.onHold).toHaveBeenLastCalledWith(null);
  });

  it('likes the song on the glass, and only one that can be liked', () => {
    const { again } = show();
    press('Like it');
    expect(like.toggle).toHaveBeenCalledTimes(1);
    like.song = null;
    again({});
    expect(screen.queryByRole('button', { name: 'Like it' })).toBeNull();
  });

  it('skips and speeds up a book', () => {
    const book = { ...items[1], type: 'audiobook' as const };
    show({ state: state({ item: book as never, rate: 1 }) });
    press('Back 10 seconds');
    press('Forward 10 seconds');
    press('Speed 1x');
    expect(engine.skip.mock.calls).toEqual([[-10], [10]]);
    expect(engine.setRate.mock.calls[0][0]).toBeGreaterThan(1);
    expect(screen.queryByRole('button', { name: 'Shuffle' })).toBeNull();
  });
});

describe('the equalizer', () => {
  it('moves a band with the arrows, and turns itself on for it', () => {
    show();
    const band = slider('64 Hz');
    fireEvent.keyDown(band, { key: 'ArrowUp' });
    fireEvent.keyDown(band, { key: 'ArrowUp' });
    expect(getActiveEqProfile().gains[1]).toBe(1);
    expect(getActiveEqProfile().enabled).toBe(true);
    expect(band.getAttribute('aria-valuetext')).toBe('+1 dB');
    fireEvent.doubleClick(band);
    expect(getActiveEqProfile().gains[1]).toBe(0);
  });

  it('goes to where a slider is put, and catches at the middle', () => {
    show();
    const band = slider('1k Hz');
    fireEvent.pointerDown(band, { clientY: 0, pointerId: 1, button: 0 });
    expect(getActiveEqProfile().gains[5]).toBe(12);
    fireEvent.pointerDown(band, { clientY: 104, pointerId: 1, button: 0 });
    expect(getActiveEqProfile().gains[5]).toBe(0);
  });

  it('goes through the presets and says which', () => {
    show();
    const eq = screen.getByRole('region', { name: 'Equalizer' });
    expect(within(eq).getByRole('status').textContent).toBe('Off');
    press('Next sound');
    const first = within(eq).getByRole('status').textContent;
    press('Next sound');
    const names = EQ_PRESETS.map((p) => p.label);
    expect(names).toContain(first);
    expect(names).toContain(within(eq).getByRole('status').textContent);
    expect(within(eq).getByRole('status').textContent).not.toBe(first);
    press('Sound before');
    expect(within(eq).getByRole('status').textContent).toBe(first);
    press('Equalizer');
    expect(within(eq).getByRole('status').textContent).toBe('Off');
  });

  it('opens the whole of it', () => {
    const { props } = show();
    press('Everything about the sound');
    expect(props.onEq).toHaveBeenCalledTimes(1);
  });
});

describe('the amplifier', () => {
  it('turns the volume, over a hundred too, and a silent one is heard again', () => {
    const { again } = show();
    const volume = slider('Volume');
    expect(volume.getAttribute('aria-valuetext')).toBe('60%');
    fireEvent.keyDown(volume, { key: 'End' });
    expect(engine.setVolume).toHaveBeenLastCalledWith(1.5);
    again({ state: state({ muted: true }) });
    expect(volume.getAttribute('aria-valuetext')).toBe('0%');
    fireEvent.keyDown(volume, { key: 'ArrowUp' });
    expect(engine.setMuted).toHaveBeenCalledWith(false);
  });

  it('has the effects as knobs', () => {
    show();
    fireEvent.keyDown(slider('Bass'), { key: 'End' });
    fireEvent.keyDown(slider('Balance'), { key: 'ArrowLeft' });
    expect(getActiveEqProfile().effects.bass).toBe(100);
    expect(getActiveEqProfile().effects.balance).toBeLessThan(0);
    expect(slider('Balance').getAttribute('aria-valuetext')).toMatch(/^L /);
  });

  it('puts itself away and shows the skins', () => {
    const { props } = show();
    press('Back to the bar (keeps playing)');
    press('Skins');
    expect(props.onClose).toHaveBeenCalledTimes(1);
    expect(props.onSkins).toHaveBeenCalledTimes(1);
  });
});

describe('the tray', () => {
  it('has what comes next, and goes away with the same key', () => {
    show();
    expect(key('q')).toBe(true);
    expect(screen.getByRole('dialog', { name: 'Up next' }).textContent).toContain('the queue');
    expect(key('q')).toBe(true);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('has the words when there are any', async () => {
    words = JSON.stringify({ success: true, synced: '[00:10.00]the first' });
    show();
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Lyrics' })).toBeTruthy());
    key('l');
    expect(screen.getByRole('dialog', { name: 'Lyrics' }).textContent).toContain('all the words');
  });

  it('stays shut for words nobody has', () => {
    show();
    expect(key('l')).toBe(true);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('has the menu, a page into another, and back out with escape', () => {
    show();
    press('Menu');
    const menu = screen.getByRole('dialog', { name: 'Menu' });
    fireEvent.click(within(menu).getByRole('button', { name: /^Sleep timer/ }));
    expect(screen.getByRole('dialog', { name: 'Sleep timer' })).toBeTruthy();
    expect(key('Escape')).toBe(true);
    expect(screen.getByRole('dialog', { name: 'Menu' })).toBeTruthy();
    expect(key('Escape')).toBe(true);
    expect(screen.queryByRole('dialog')).toBeNull();
    // nothing left of ours to close
    expect(key('Escape')).toBe(false);
  });

  it('stays for a switch, and shuts for what it did', () => {
    const { props } = show();
    press('Menu');
    const line = (name: RegExp) =>
      fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name }));
    line(/^Shuffle/);
    expect(engine.toggleShuffle).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeTruthy();
    line(/^Stats for nerds/);
    expect(props.onStats).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('has the sleep timer behind its lamp', () => {
    show();
    press('Sleep timer');
    expect(screen.getByRole('dialog', { name: 'Sleep timer' })).toBeTruthy();
    press('Back');
    expect(screen.getByRole('dialog', { name: 'Menu' })).toBeTruthy();
  });

  it('puts what is under it out of reach', () => {
    show();
    key('q');
    expect(slider('Volume').closest('[inert]')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Pause' }).closest('[inert]')).toBeNull();
  });
});
