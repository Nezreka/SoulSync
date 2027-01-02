/** even sound and clear voices in Settings, You, Picture: kept in this browser */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

const engine = vi.hoisted(() => ({
  sound: { even: 'off', voices: false },
  set: [] as Record<string, unknown>[],
  settled: 0,
}));
vi.mock('../playback/use-player', () => ({
  getEngine: () => ({
    setFilmSound: (p: Record<string, unknown>) => engine.set.push(p),
    settleEven: () => engine.settled++,
  }),
  usePlayer: () => ({ filmSound: engine.sound }),
}));

const { FilmSoundCard } = await import('./you');

afterEach(() => {
  cleanup();
  engine.set = [];
  engine.sound = { even: 'off', voices: false };
});

it('offers off, on and night, and a switch for voices', () => {
  render(<FilmSoundCard />);
  expect(screen.getByRole('radio', { name: 'Off' })).toHaveAttribute('aria-checked', 'true');
  fireEvent.click(screen.getByRole('radio', { name: 'Night' }));
  fireEvent.click(screen.getByRole('switch', { name: 'Clear voices' }));
  expect(engine.set).toEqual([{ even: 'night' }, { voices: true }]);
  expect(engine.settled).toBe(1); // it shows what this computer's speakers get
});

it('shows what this browser kept', () => {
  engine.sound = { even: 'night', voices: true };
  render(<FilmSoundCard />);
  expect(screen.getByRole('radio', { name: 'Night' })).toHaveAttribute('aria-checked', 'true');
  expect(screen.getByRole('switch', { name: 'Clear voices' })).toHaveAttribute(
    'aria-checked',
    'true',
  );
});
