import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

const state = { kind: null as string | null, status: 'idle' };
let videoOpenFlag = false;

vi.mock('../playback/use-player', () => ({
  getEngine: () => ({ getState: () => state }),
  isVideoOpen: () => videoOpenFlag,
  usePlayer: () => state,
  useVideoOpen: () => [videoOpenFlag, () => {}],
}));

import { preloadScreensaver, ScreensaverHost } from './screensaver';
import { closeScreensaver, openScreensaver } from './store';

// the scene's code loads on demand (overlay.tsx): in before any test, so the
// host renders it at once, as it does once it has loaded in the app
beforeAll(async () => {
  await preloadScreensaver();
});

beforeEach(() => {
  // jsdom has no matchMedia; the overlay asks it about reduced motion
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
  localStorage.clear();
  state.kind = null;
  state.status = 'idle';
  videoOpenFlag = false;
  act(() => closeScreensaver());
});

function openSaver() {
  render(<ScreensaverHost />);
  act(() => {
    expect(openScreensaver()).toBe(true);
  });
  expect(screen.getByRole('dialog')).toBeTruthy();
}

describe('the saver and video', () => {
  it('hands the screen back when a video starts playing while it is up', () => {
    state.kind = 'audio';
    state.status = 'playing';
    const { rerender } = render(<ScreensaverHost />);
    act(() => {
      expect(openScreensaver()).toBe(true);
    });
    expect(screen.getByRole('dialog')).toBeTruthy();
    // the queue rolls into a music video
    state.kind = 'video';
    state.status = 'playing';
    rerender(<ScreensaverHost />);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('hands the screen back when the full video view opens', () => {
    const { rerender } = render(<ScreensaverHost />);
    act(() => {
      expect(openScreensaver()).toBe(true);
    });
    expect(screen.getByRole('dialog')).toBeTruthy();
    videoOpenFlag = true;
    rerender(<ScreensaverHost />);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('stays up while only music plays', () => {
    state.kind = 'audio';
    state.status = 'playing';
    const { rerender } = render(<ScreensaverHost />);
    act(() => {
      expect(openScreensaver()).toBe(true);
    });
    state.status = 'buffering';
    rerender(<ScreensaverHost />);
    expect(screen.getByRole('dialog')).toBeTruthy();
  });
});

describe('waking', () => {
  it('a key away from the strip wakes it at once', () => {
    openSaver();
    fireEvent.keyDown(document.body, { key: 'x' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('keys aimed at the strip drive its controls instead of waking', () => {
    openSaver();
    const close = screen.getByLabelText('Close screensaver');
    close.focus();
    fireEvent.keyDown(close, { key: 'ArrowRight' });
    expect(screen.getByRole('dialog')).toBeTruthy();
    // the idle select takes its arrows too
    const select = screen.getByLabelText('Start the screensaver after');
    select.focus();
    fireEvent.keyDown(select, { key: 'ArrowDown' });
    expect(screen.getByRole('dialog')).toBeTruthy();
    fireEvent.change(select, { target: { value: '10' } });
    expect((select as HTMLSelectElement).value).toBe('10');
  });

  it('escape wakes it even from inside the strip', () => {
    openSaver();
    const close = screen.getByLabelText('Close screensaver');
    close.focus();
    fireEvent.keyDown(close, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('a gamepad press wakes it, unless focus sits in the strip', async () => {
    const pads = [{ buttons: [{ pressed: true }] }];
    Object.defineProperty(navigator, 'getGamepads', {
      value: () => pads,
      configurable: true,
    });
    try {
      openSaver();
      // focus in the strip: presses belong to the strip
      screen.getByLabelText('Close screensaver').focus();
      await new Promise((r) => setTimeout(r, 1600));
      expect(screen.getByRole('dialog')).toBeTruthy();
      // focus back on the scene: the next press wakes
      (document.activeElement as HTMLElement)?.blur();
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull(), { timeout: 3000 });
    } finally {
      delete (navigator as unknown as { getGamepads?: unknown }).getGamepads;
    }
  });
});
