import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { DesktopQueue, DesktopSong } from '@/platform/desktop';

import { MiniPlayer, placeNow } from './mini-player';

const SONG: DesktopSong = {
  title: 'Harbour',
  artist: 'The Lanterns',
  album: 'Low Tide',
  art: 'http://box/art.jpg',
  playing: true,
  position: 60,
  duration: 200,
  rate: 1,
  at: Date.now(),
  can: ['play', 'pause', 'nexttrack', 'seekto'],
};
const QUEUE: DesktopQueue = {
  side: 'manager',
  theme: 'light',
  colours: { '--accent-rgb': '1, 2, 3' },
  next: [{ title: 'Breakwater', artist: 'The Lanterns', art: '', index: 4 }],
};

let call: ReturnType<typeof vi.fn>;
let song: (now: DesktopSong | null) => void;
let queue: (now: DesktopQueue | null) => void;

beforeEach(() => {
  call = vi.fn(async (name: string) => (name === 'song' ? SONG : undefined));
  vi.stubGlobal('soulsyncDesktop', {
    platform: 'win32',
    call,
    onSong: (hear: typeof song) => ((song = hear), () => undefined),
    onQueue: (hear: typeof queue) => ((queue = hear), () => undefined),
    onState: () => () => undefined,
  });
});
afterEach(() => vi.unstubAllGlobals());

const answers = (body: unknown, status = 200) =>
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify(body), { status })),
  );

describe('the mini player beside the clock', () => {
  it('shows what is on and hands its buttons to the main window', async () => {
    render(<MiniPlayer />);
    expect(await screen.findByText('Harbour')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    fireEvent.change(screen.getByRole('slider', { name: 'Position' }), { target: { value: '90' } });
    expect(call).toHaveBeenCalledWith('press', { action: 'toggle', seek: undefined });
    expect(call).toHaveBeenCalledWith('press', { action: 'nexttrack', seek: undefined });
    expect(call).toHaveBeenCalledWith('press', { action: 'seekto', seek: 90 });
    // the page behind it can't go back from its first song
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();
  });

  it('counts on by itself, and stops with the song', () => {
    expect(placeNow({ ...SONG, at: 1000 }, 11_000)).toBe(70);
    expect(placeNow({ ...SONG, at: 1000, playing: false }, 11_000)).toBe(60);
    expect(placeNow({ ...SONG, at: 1000, rate: 2 }, 900_000)).toBe(200);
  });

  it('wears the main window and plays what comes next', async () => {
    render(<MiniPlayer />);
    await screen.findByText('Harbour');
    act(() => queue(QUEUE));
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(document.documentElement.style.getPropertyValue('--accent-rgb')).toBe('1, 2, 3');
    fireEvent.click(screen.getByRole('button', { name: 'Play Breakwater now' }));
    expect(call).toHaveBeenCalledWith('play', { jump: 4, side: 'manager' });
  });

  it('finds songs, albums and artists, and plays them in the main window', async () => {
    const row = { id: 7, title: 'Harbour lights', artist_name: 'The Lanterns', album_id: 3 };
    answers({
      songs: [row],
      albums: [{ id: 3, title: 'Low Tide', artist_name: 'The Lanterns' }],
      artists: [{ id: 9, name: 'Harbourmen' }],
    });
    render(<MiniPlayer />);
    const field = screen.getByRole('searchbox', { name: 'Search your music' });
    fireEvent.change(field, { target: { value: 'harbour' } });
    const found = await screen.findAllByRole('button', { name: /^Play .*,/ });
    // an artist called like that comes first
    expect(found.map((x) => x.getAttribute('aria-label'))).toEqual([
      'Play Harbourmen, Artist',
      'Play Harbour lights, The Lanterns',
      'Play Low Tide, Album · The Lanterns',
    ]);
    fireEvent.click(screen.getByRole('button', { name: 'Play Low Tide next' }));
    expect(call).toHaveBeenCalledWith('play', { album: 3, after: true });
    fireEvent.click(found[1]);
    expect(call).toHaveBeenCalledWith('play', { song: row });
    expect(field).toHaveValue('');
  });

  it('says so when nobody is signed in', async () => {
    answers({ error: 'signed_out' }, 401);
    render(<MiniPlayer />);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'x' } });
    expect(await screen.findByText('Sign in to SoulSync first.')).toBeInTheDocument();
  });

  it('closes on Escape, but empties the search first', async () => {
    answers({});
    render(<MiniPlayer />);
    const field = screen.getByRole('searchbox');
    fireEvent.change(field, { target: { value: 'x' } });
    fireEvent.keyDown(field, { key: 'Escape' });
    expect(field).toHaveValue('');
    expect(call).not.toHaveBeenCalledWith('mini', { close: true });
    fireEvent.keyDown(field, { key: 'Escape' });
    expect(call).toHaveBeenCalledWith('mini', { close: true });
    act(() => song(null));
    await waitFor(() => expect(screen.getByText("Nothing's playing")).toBeInTheDocument());
  });
});
