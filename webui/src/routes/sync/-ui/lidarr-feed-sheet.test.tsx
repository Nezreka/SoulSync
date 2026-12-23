import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LidarrFeedSheet } from './lidarr-feed-sheet';

const ON = {
  success: true,
  on: true,
  path: '/api/playlist-feed/abc.json',
  songs: 'missing',
  read_at: null,
  artists: 1,
  waiting: 0,
  unknown: [] as string[],
};
let answers: Record<string, unknown>[] = [];
let asked: { method: string; body: unknown }[] = [];

beforeEach(() => {
  asked = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      expect(url).toBe('/api/mirrored-playlists/9/lidarr-feed');
      asked.push({
        method: init?.method ?? 'GET',
        body: init?.body ? JSON.parse(String(init.body)) : null,
      });
      const answer = answers.length > 1 ? answers.shift() : answers[0];
      return new Response(JSON.stringify(answer), {
        status: answer?.success === false ? 500 : 200,
      });
    }),
  );
  window.showConfirmDialog = vi.fn(async () => true);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  delete window.showConfirmDialog;
});

const open = () => render(<LidarrFeedSheet playlistId={9} name="Road trip" onClose={vi.fn()} />);

describe('the lidarr list of a playlist', () => {
  it('has no link until one is made', async () => {
    answers = [{ success: true, on: false }, ON];
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Make a link' }));
    const link = await screen.findByLabelText<HTMLInputElement>('Link for Lidarr');
    expect(link.value).toBe(`${window.location.origin}/api/playlist-feed/abc.json`);
    expect(asked.map((a) => a.method)).toEqual(['GET', 'POST']);
    expect(screen.getByRole('status').textContent).toBe(
      '1 artist on it nowNobody has read it yet.',
    );
  });

  it('copies on a plain http address too, and says when it could not', async () => {
    answers = [ON];
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    const exec = vi.fn(() => true);
    document.execCommand = exec;
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Copy' }));
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeTruthy();
    expect(exec).toHaveBeenCalledWith('copy');
    exec.mockReturnValue(false);
    fireEvent.click(screen.getByRole('button', { name: 'Copied' }));
    expect(await screen.findByText(/blocked copying/)).toBeTruthy();
  });

  it('changes which songs count, swaps the link and turns it off', async () => {
    answers = [ON];
    open();
    fireEvent.change(await screen.findByLabelText('Whose artists'), { target: { value: 'all' } });
    await vi.waitFor(() =>
      expect(asked.at(-1)).toEqual({ method: 'POST', body: { songs: 'all' } }),
    );
    const ready = (name: string) =>
      vi.waitFor(() => {
        const button = screen.getByRole<HTMLButtonElement>('button', { name });
        expect(button.disabled).toBe(false);
        return button;
      });
    fireEvent.click(await ready('New link'));
    await vi.waitFor(() =>
      expect(asked.at(-1)).toEqual({ method: 'POST', body: { new_link: true } }),
    );
    answers = [{ success: true, on: false }];
    fireEvent.click(await ready('Turn off'));
    expect(await screen.findByRole('button', { name: 'Make a link' })).toBeTruthy();
    expect(asked.at(-1)?.method).toBe('DELETE');
  });

  it('keeps the link when you change your mind', async () => {
    answers = [ON];
    window.showConfirmDialog = vi.fn(async () => false);
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Turn off' }));
    fireEvent.click(screen.getByRole('button', { name: 'New link' }));
    await act(async () => {});
    expect(asked).toHaveLength(1);
  });

  it('fills in while artists are being looked up, then stops asking', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    answers = [
      { ...ON, waiting: 3 },
      { ...ON, artists: 3, unknown: ['Nirvana'] },
    ];
    open();
    expect(await screen.findByText(/Looking up 3 more/)).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    expect(screen.getByText('3 artists on it now')).toBeTruthy();
    expect(screen.getByText(/several people by that name: Nirvana\./)).toBeTruthy();
    const before = asked.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000);
    });
    expect(asked).toHaveLength(before);
  });

  it('says when it could not be worked out', async () => {
    answers = [{ success: false, error: 'Could not work out this list' }];
    open();
    expect((await screen.findByRole('alert')).textContent).toBe('Could not work out this list');
  });
});
