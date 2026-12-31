/**
 * space in now playing. it pauses, also right after clicking next: the clicked
 * button keeps the focus and space used to press it again. a button someone
 * tabbed to is still pressed with it.
 */

import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const engine = vi.hoisted(() => ({
  toggle: vi.fn(),
  next: vi.fn(),
  previous: vi.fn(),
  skip: vi.fn(),
  getState: () => ({ volume: 1, muted: false }),
}));
const state = {
  kind: 'audio',
  status: 'playing',
  item: { type: 'track', id: '1', title: 'Nightcall' },
  chapters: [],
  position: 0,
  duration: 200,
  queue: { items: [], index: 0, repeat: 'off', shuffle: false },
};
const view = vi.hoisted(() => ({ setOpen: vi.fn() }));
vi.mock('./use-player', () => ({
  getEngine: () => engine,
  usePlayer: () => state,
  useVideoOpen: () => [true, view.setOpen],
}));
vi.mock('../trailer', () => ({ inPlayer: (node: React.ReactNode) => node }));
vi.mock('./visuals', () => ({
  Visuals: () => null,
  VisualsMenu: () => null,
  cycleVisual: () => undefined,
  useVisual: () => 'none',
}));
vi.mock('./eq-panel', () => ({ EqPanel: () => <p>ten bands</p> }));
vi.mock('./seek-bar', () => ({ SeekBar: () => null }));
vi.mock('./lyrics-panel', () => ({ LyricsPanel: () => null }));
vi.mock('./play-on-menu', () => ({ PlayOnMenu: () => null }));
vi.mock('./tuner', () => ({ ChannelButtons: () => null }));
vi.mock('./marks', () => ({ MarkButton: () => null, useMarks: () => [] }));
vi.mock('./controls', () => ({
  SleepMenu: () => null,
  SpeedMenu: () => null,
  VolumeControl: () => null,
}));
vi.mock('../music/song-actions', () => ({ SongActions: () => null }));

import { MusicView } from './music-view';

const next = () => screen.getByRole('button', { name: 'Next' });

/** what a browser does on a mouse click: the focus moves, then the click */
function mouseClick(el: HTMLElement) {
  el.focus();
  fireEvent.click(el, { detail: 1 });
}

afterEach(() => vi.clearAllMocks());

describe('shortcuts in now playing', () => {
  it.each([{ ctrlKey: true }, { metaKey: true }, { altKey: true }])(
    'leaves %o combinations to the browser',
    (held) => {
      render(<MusicView />);
      for (const key of ['n', 'p', 'm', 'k', 'ArrowLeft']) {
        // true: nobody took it
        expect(fireEvent.keyDown(document.body, { key, ...held })).toBe(true);
      }
      expect(engine.next).not.toHaveBeenCalled();
      expect(engine.previous).not.toHaveBeenCalled();
      expect(engine.toggle).not.toHaveBeenCalled();
      expect(fireEvent.keyDown(document.body, { key: 'n' })).toBe(false);
      expect(engine.next).toHaveBeenCalledTimes(1);
    },
  );
});

describe('the arrows in now playing', () => {
  it('skip, except on what is moved with them', () => {
    render(<MusicView />);
    fireEvent.keyDown(document.body, { key: 'ArrowLeft' });
    expect(engine.skip).toHaveBeenCalledWith(-10);
    const dial = document.createElement('div');
    dial.dataset.ownArrows = 'sideways';
    document.body.append(dial);
    const heard = vi.fn();
    dial.addEventListener('keydown', heard);
    fireEvent.keyDown(dial, { key: 'ArrowLeft' });
    expect(heard).toHaveBeenCalledTimes(1);
    expect(engine.skip).toHaveBeenCalledTimes(1);
    dial.remove();
  });
});

describe('escape in now playing', () => {
  it('closes what lies over it first, then the player', () => {
    render(<MusicView />);
    fireEvent.click(screen.getByRole('button', { name: /equalizer|^eq$/i }));
    expect(screen.getByText('ten bands')).toBeTruthy();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(screen.queryByText('ten bands')).toBeNull();
    expect(view.setOpen).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(view.setOpen).toHaveBeenCalledWith(false);
  });
});

describe('space in now playing', () => {
  it('pauses after a click on next, instead of skipping again', () => {
    render(<MusicView />);
    mouseClick(next());
    expect(engine.next).toHaveBeenCalledTimes(1);
    // false: the button doesn't get it
    expect(fireEvent.keyDown(next(), { key: ' ' })).toBe(false);
    expect(engine.toggle).toHaveBeenCalledTimes(1);
    expect(engine.next).toHaveBeenCalledTimes(1);
  });

  it('presses a button someone tabbed to', () => {
    render(<MusicView />);
    next().focus();
    expect(fireEvent.keyDown(next(), { key: ' ' })).toBe(true);
    expect(engine.toggle).not.toHaveBeenCalled();
  });

  it('and one they clicked once, left, and tabbed back to', () => {
    render(<MusicView />);
    mouseClick(next());
    screen.getByRole('button', { name: 'Previous' }).focus();
    next().focus();
    expect(fireEvent.keyDown(next(), { key: ' ' })).toBe(true);
    expect(engine.toggle).not.toHaveBeenCalled();
  });

  it('pressing with the keyboard is not a click', () => {
    render(<MusicView />);
    next().focus();
    // enter or space on a focused button arrives as a click with detail 0
    fireEvent.click(next(), { detail: 0 });
    expect(fireEvent.keyDown(next(), { key: ' ' })).toBe(true);
    expect(engine.toggle).not.toHaveBeenCalled();
  });
});
