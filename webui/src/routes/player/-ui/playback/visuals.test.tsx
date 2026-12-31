import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { milkdrop } from '@/lib/milkdrop';

import { setVisual, stepMilkdrop, VisualsMenu } from './visuals';

vi.mock('@/lib/milkdrop', async (orig) => {
  const real = await orig<typeof import('@/lib/milkdrop')>();
  let state = {
    status: 'on',
    name: 'Geiss - Desert Rose 2',
    favourite: false,
    every: 30,
    onlyFavourites: false,
    favourites: 0,
  };
  const listeners = new Set<() => void>();
  return {
    ...real,
    milkdrop: {
      next: vi.fn(),
      previous: vi.fn(),
      toggleFavourite: vi.fn(),
      setEvery: vi.fn(),
      setOnlyFavourites: vi.fn(),
      getState: () => state,
      subscribe: (l: () => void) => (listeners.add(l), () => listeners.delete(l)),
      set(change: object) {
        state = { ...state, ...change };
        for (const l of listeners) l();
      },
    },
  };
});
const set = (change: object) =>
  act(() => (milkdrop as unknown as { set(c: object): void }).set(change));

beforeEach(() => {
  act(() => setVisual('milkdrop'));
  set({ status: 'on', favourite: false, favourites: 0, onlyFavourites: false, every: 30 });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
const open = () => {
  render(<VisualsMenu />);
  fireEvent.click(screen.getByRole('button', { name: 'Visuals' }));
};

describe('milkdrop in the visuals menu', () => {
  it('has its own rows only while it is showing', () => {
    open();
    expect(screen.getByText('Geiss - Desert Rose 2')).toBeTruthy();
    fireEvent.click(screen.getByText('Next preset'));
    fireEvent.click(screen.getByText('Previous preset'));
    fireEvent.click(screen.getByText('Add to favourites'));
    expect(milkdrop.next).toHaveBeenCalledTimes(1);
    expect(milkdrop.previous).toHaveBeenCalledTimes(1);
    expect(milkdrop.toggleFavourite).toHaveBeenCalledTimes(1);
    act(() => setVisual('aurora'));
    expect(screen.queryByText('Next preset')).toBeNull();
  });

  it('goes round the paces, and keeps to favourites once there are some', () => {
    open();
    expect(screen.queryByText(/Only favourites/)).toBeNull();
    fireEvent.click(screen.getByText('Every 30 seconds'));
    expect(milkdrop.setEvery).toHaveBeenCalledWith(60);
    set({ every: 'song', favourites: 2 });
    fireEvent.click(screen.getByText('With each song'));
    expect(milkdrop.setEvery).toHaveBeenLastCalledWith(0);
    fireEvent.click(screen.getByText('Only favourites (2)'));
    expect(milkdrop.setOnlyFavourites).toHaveBeenCalledWith(true);
  });

  it('says when it cannot run', () => {
    set({ status: 'failed' });
    open();
    expect(screen.getByText("MilkDrop doesn't run here")).toBeTruthy();
    expect(screen.queryByText('Next preset')).toBeNull();
  });

  it('h steps through the presets, and does nothing for another visual', () => {
    stepMilkdrop(false);
    stepMilkdrop(true);
    expect(milkdrop.next).toHaveBeenCalledTimes(1);
    expect(milkdrop.previous).toHaveBeenCalledTimes(1);
    act(() => setVisual('aurora'));
    stepMilkdrop(false);
    expect(milkdrop.next).toHaveBeenCalledTimes(1);
  });

  it('offers the ring only while a song goes on endlessly', () => {
    const { rerender } = render(<VisualsMenu />);
    fireEvent.click(screen.getByRole('button', { name: 'Visuals' }));
    expect(screen.queryByText('Endless ring: On')).toBeNull();
    rerender(<VisualsMenu ring />);
    fireEvent.click(screen.getByText('Endless ring: On'));
    expect(screen.getByText('Endless ring: Off')).toBeTruthy();
    fireEvent.click(screen.getByText('Endless ring: Off'));
  });
});
