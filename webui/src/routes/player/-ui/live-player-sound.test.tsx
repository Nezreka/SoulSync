/** the sound buttons of a live channel say what's on, and keep it */

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { http, server } from '@/test/msw';

const shape = vi.hoisted(() => vi.fn(() => true));
vi.mock('../-engine/browser', async (real) => ({ ...(await real<object>()), shape }));

const { LivePlayerModal } = await import('./live-player');
const { getEngine } = await import('./playback/use-player');

// the channel never answers: only the buttons are looked at
beforeEach(() => server.use(http.all('*', () => new Promise<never>(() => undefined))));
afterEach(() => {
  cleanup();
  getEngine().setFilmSound({ even: 'off', voices: false });
});

it('is on by itself, goes night, off, on with a press, and voices are on or off', () => {
  const channel = { id: '7', display_name: 'Channel Seven' } as never;
  render(<LivePlayerModal channel={channel} onClose={() => undefined} />);
  const even = screen.getByRole('button', { name: 'Even sound: On' });
  for (const now of ['Night', 'Off', 'On']) {
    fireEvent.click(even);
    expect(even).toHaveTextContent(`Even sound: ${now}`);
  }
  const voices = screen.getByRole('button', { name: 'Clear voices: Off' });
  fireEvent.click(voices);
  expect(voices).toHaveTextContent('Clear voices: On');
  expect(getEngine().getState().filmSound).toEqual({ even: 'on', voices: true });
});
