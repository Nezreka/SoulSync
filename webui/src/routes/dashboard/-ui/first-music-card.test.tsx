import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { DONE_KEY } from '@/features/help/tours/engine';
import { takeAddPlaylist } from '@/features/onboarding/handoff';
import { HttpResponse, http, server } from '@/test/msw';

import { FirstMusicCard } from './first-music-card';

let answer: { show: boolean; wait: boolean };
let asked: number;
let hidden: number;
const YES = { show: true, wait: false };
const NO = { show: false, wait: false };

beforeEach(() => {
  answer = YES;
  asked = 0;
  hidden = 0;
  localStorage.clear();
  sessionStorage.clear();
  server.use(
    http.get('*/api/onboarding/first-music', () => {
      asked += 1;
      return HttpResponse.json(answer);
    }),
    http.post('*/api/onboarding/first-music', () => {
      hidden += 1;
      return HttpResponse.json(NO);
    }),
  );
  window.navigateToPage = vi.fn() as never;
  window.showToast = vi.fn();
  window.SoulSyncTours = {
    start: vi.fn(() => true),
    list: () => [],
    running: () => false,
    end: vi.fn(),
  };
});

afterEach(() => {
  cleanup();
  delete window.navigateToPage;
  delete window.showToast;
  delete window.SoulSyncTours;
  delete (window as { SoulSyncPerms?: unknown }).SoulSyncPerms;
  delete (window as { SoulSyncWebShellBridge?: unknown }).SoulSyncWebShellBridge;
});

const title = () => screen.queryByRole('heading', { name: 'Get your first music' });
const buttons = () => screen.getAllByRole('button').map((b) => b.textContent || b.ariaLabel);
const numbers = () =>
  act(() => {
    window.dispatchEvent(new CustomEvent('ss:dashboard-db-stats', { detail: { tracks: 1 } }));
  });
/** a profile that isn't an admin, with what it may do */
function member(effective: Record<string, unknown>, pages?: string[]) {
  const perms = { profileId: 4, isAdmin: false, source: 'role', effective };
  (window as { SoulSyncPerms?: unknown }).SoulSyncPerms = { get: () => perms };
  if (pages) {
    (window as { SoulSyncWebShellBridge?: unknown }).SoulSyncWebShellBridge = {
      isPageAllowed: (id: string) => pages.includes(id),
    };
  }
}

describe('the first day', () => {
  it('shows four ways, and each one goes where it says', async () => {
    render(<FirstMusicCard />);
    await screen.findByRole('heading', { name: 'Get your first music' });
    expect(buttons()).toEqual([
      'Show me how, 1 minute',
      'Hide this',
      'Search',
      'Paste a link',
      'Open Import',
      'Pick artists',
    ]);
    for (const [name, page] of [
      ['Search', 'search'],
      ['Open Import', 'import'],
      ['Pick artists', 'watchlist'],
    ]) {
      fireEvent.click(screen.getByRole('button', { name }));
      expect(window.navigateToPage).toHaveBeenLastCalledWith(page);
    }
    expect(takeAddPlaylist()).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Paste a link' }));
    expect(window.navigateToPage).toHaveBeenLastCalledWith('sync');
    // the Playlists page opens its Add playlist window, once
    expect(takeAddPlaylist()).toBe(true);
    expect(takeAddPlaylist()).toBe(false);
  });

  it('is nothing on a library with music, and when the server cannot say', async () => {
    answer = NO;
    const { container, unmount } = render(<FirstMusicCard />);
    await waitFor(() => expect(asked).toBe(1));
    expect(container.innerHTML).toBe('');
    // nobody asks again over a library that has music
    await numbers();
    expect(asked).toBe(1);
    unmount();
    server.use(
      http.get('*/api/onboarding/first-music', () => HttpResponse.json({}, { status: 500 })),
    );
    const broken = render(<FirstMusicCard />);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30));
    });
    expect(broken.container.innerHTML).toBe('');
  });

  it('leaves with the first song', async () => {
    render(<FirstMusicCard />);
    await screen.findByRole('heading', { name: 'Get your first music' });
    answer = NO;
    // the card listens a moment after it's drawn: a busy machine was quicker
    await waitFor(async () => {
      await numbers();
      expect(title()).toBeNull();
    });
  });

  it('comes after a scan that found nothing', async () => {
    answer = { show: false, wait: true };
    render(<FirstMusicCard />);
    await waitFor(() => expect(asked).toBe(1));
    expect(title()).toBeNull();
    answer = YES;
    await numbers();
    expect(await screen.findByRole('heading', { name: 'Get your first music' })).toBeTruthy();
  });

  it('can be hidden, and comes back when that failed', async () => {
    render(<FirstMusicCard />);
    fireEvent.click(await screen.findByRole('button', { name: 'Hide this' }));
    expect(title()).toBeNull();
    await waitFor(() => expect(hidden).toBe(1));
    cleanup();
    server.use(
      http.post('*/api/onboarding/first-music', () => HttpResponse.json({}, { status: 500 })),
    );
    render(<FirstMusicCard />);
    fireEvent.click(await screen.findByRole('button', { name: 'Hide this' }));
    expect(await screen.findByRole('heading', { name: 'Get your first music' })).toBeTruthy();
    expect(window.showToast).toHaveBeenCalled();
  });

  it('offers the tour until it was taken', async () => {
    const { unmount } = render(<FirstMusicCard />);
    fireEvent.click(await screen.findByRole('button', { name: 'Show me how, 1 minute' }));
    expect(window.SoulSyncTours?.start).toHaveBeenCalledWith('first-download');
    unmount();
    localStorage.setItem(DONE_KEY, JSON.stringify(['first-download']));
    render(<FirstMusicCard />);
    await screen.findByRole('heading', { name: 'Get your first music' });
    expect(screen.queryByRole('button', { name: 'Show me how, 1 minute' })).toBeNull();
  });
});

describe('a profile only sees what it may use', () => {
  it('asks first: no tour about downloading, and the words say ask', async () => {
    member({ 'music.get': 'ask', 'music.import': false, 'music.playlist_sync': false });
    render(<FirstMusicCard />);
    await screen.findByRole('heading', { name: 'Get your first music' });
    expect(buttons()).toEqual(['Hide this', 'Search', 'Pick artists']);
    expect(screen.getByText(/Ask for what you would like/)).toBeTruthy();
  });

  it('pages it may not open are no way in', async () => {
    member({ 'music.get': 'download' }, ['watchlist']);
    render(<FirstMusicCard />);
    await screen.findByRole('heading', { name: 'Get your first music' });
    expect(buttons()).toEqual(['Hide this', 'Pick artists']);
  });

  it('no way in at all is no card', async () => {
    member({ 'music.get': 'none' }, []);
    const { container } = render(<FirstMusicCard />);
    await waitFor(() => expect(asked).toBe(1));
    expect(container.innerHTML).toBe('');
  });
});
