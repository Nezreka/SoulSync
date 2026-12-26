/** the size songs are sent in: only the sizes the server makes, kept in this browser */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

const made = vi.hoisted(() => ({ sizes: [320, 256, 128] as number[] | undefined }));
vi.mock('@/app/api-client', () => ({
  refusalText: async (_e: unknown, fallback: string) => fallback,
  apiClient: { get: () => ({ json: async () => ({ settings: {}, song_kbps: made.sizes }) }) },
}));
vi.mock('../playback/use-player', () => ({ getEngine: () => ({}), usePlayer: () => ({}) }));

const { SongSizeRows } = await import('./you');
const { getSongKbps, setSongKbps } = await import('../../-engine/song-size');

const mount = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <SongSizeRows />
    </QueryClientProvider>,
  );

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setSongKbps(0);
  setSongKbps(0, true);
  made.sizes = [320, 256, 128];
});

it('offers the original and what the server makes', async () => {
  mount();
  const picks = await screen.findAllByRole('radio');
  expect(picks.map((b) => b.textContent)).toEqual(['Original', '320 kbps', '256 kbps', '128 kbps']);
  expect(picks[0].getAttribute('aria-checked')).toBe('true');
  fireEvent.click(picks[2]);
  await waitFor(() => expect(getSongKbps()).toBe(256));
  expect(screen.getByText(/An hour is about 120 MB/)).toBeTruthy();
});

it('mobile data has its own, where the browser can tell', async () => {
  vi.stubGlobal('navigator', { userAgent: 'x', connection: { type: 'wifi' } });
  mount();
  await screen.findByRole('radiogroup', { name: 'Music quality on Wi-Fi' });
  const mobile = screen.getByRole('radiogroup', { name: 'Music quality on mobile data' });
  fireEvent.click(mobile.querySelectorAll('button')[3]);
  await waitFor(() => expect(getSongKbps(true)).toBe(128));
  expect(getSongKbps()).toBe(0);
});

it('says nothing on a server that makes none', async () => {
  made.sizes = [];
  const { container } = mount();
  await new Promise((r) => setTimeout(r, 30));
  expect(container.textContent).toBe('');
});
