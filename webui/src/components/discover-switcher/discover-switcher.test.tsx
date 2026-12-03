import { createMemoryHistory } from '@tanstack/react-router';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import { DiscoverSwitcher, forgetLastThumb } from './discover-switcher';

/**
 * Boulder couldn't find /charts or /news: no sidebar item, no way in but a
 * shelf's "see all". Discover now carries a row up top, Discover · Charts ·
 * News, on all three pages, each a real link to its own url.
 */

const CSS = readFileSync(
  resolve(process.cwd(), 'src/components/discover-switcher/discover-switcher.module.css'),
  'utf8',
);

type Win = Omit<Window, 'SoulSyncFeatures'> & {
  SoulSyncFeatures?: unknown;
  isPageAllowed?: (p: string) => boolean;
};

function features(hiddenPages: string[]) {
  (window as unknown as Win).SoulSyncFeatures = {
    isOn: () => true,
    get: () => ({ loaded: true, off: [], hiddenPages, payload: null }),
  };
}

const pills = () =>
  Array.from(document.querySelectorAll<HTMLAnchorElement>('[data-discover-switcher] a'));

beforeEach(() => forgetLastThumb());
afterEach(() => {
  cleanup();
  delete (window as unknown as Win).SoulSyncFeatures;
  delete (window as unknown as Win).isPageAllowed;
});

describe('the discover switcher', () => {
  it('links discover, charts and news, the open one marked', () => {
    render(<DiscoverSwitcher current="charts" />);
    expect(pills().map((a) => [a.textContent, a.getAttribute('href')])).toEqual([
      ['Discover', '/discover'],
      ['Charts', '/charts'],
      ['News', '/news'],
    ]);
    const nav = screen.getByRole('navigation', { name: 'Discover pages' });
    expect(nav).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Charts' }).getAttribute('aria-current')).toBe('page');
    expect(screen.getByRole('link', { name: 'News' }).getAttribute('aria-current')).toBeNull();
  });

  it('drops the pill of a page this profile hid (#1909)', () => {
    features(['news']);
    render(<DiscoverSwitcher current="discover" />);
    expect(pills().map((a) => a.textContent)).toEqual(['Discover', 'Charts']);
  });

  it('keeps the open page even when it is hidden, so something stays lit', () => {
    features(['charts']);
    render(<DiscoverSwitcher current="charts" />);
    expect(pills().map((a) => a.textContent)).toEqual(['Discover', 'Charts', 'News']);
  });

  it('drops a page the profile cannot open', () => {
    (window as unknown as Win).isPageAllowed = (p) => p !== 'news';
    render(<DiscoverSwitcher current="discover" />);
    expect(pills().map((a) => a.textContent)).toEqual(['Discover', 'Charts']);
  });

  it('draws nothing when only the open page is left', () => {
    features(['charts', 'news']);
    render(<DiscoverSwitcher current="discover" />);
    expect(pills()).toEqual([]);
  });

  it('follows a change to what is hidden without a reload', () => {
    features([]);
    render(<DiscoverSwitcher current="discover" />);
    expect(pills()).toHaveLength(3);
    features(['charts']);
    act(() => {
      window.dispatchEvent(new CustomEvent('ss:features-changed'));
    });
    expect(pills().map((a) => a.textContent)).toEqual(['Discover', 'News']);
  });

  it('arrow keys move between the pills, wrapping at the ends', () => {
    render(<DiscoverSwitcher current="discover" />);
    const [discover, charts, news] = pills();
    discover!.focus();
    fireEvent.keyDown(discover!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(charts);
    fireEvent.keyDown(charts!, { key: 'End' });
    expect(document.activeElement).toBe(news);
    fireEvent.keyDown(news!, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(discover);
    fireEvent.keyDown(discover!, { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(news);
  });

  it('slides the thumb from where the last page left it', async () => {
    const raf = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      cb(0);
      return 1;
    });
    try {
      const first = render(<DiscoverSwitcher current="discover" />);
      // jsdom has no layout, so every pill measures 0 wide at 0: the thumb
      // exists and animates once measured
      const thumb = () => document.querySelector<HTMLElement>('[data-discover-switcher] span');
      expect(thumb()).not.toBeNull();
      expect(thumb()!.hasAttribute('data-animate')).toBe(true);
      first.unmount();
      // the next page starts with a thumb already drawn, nothing self-lit
      render(<DiscoverSwitcher current="news" />);
      expect(thumb()).not.toBeNull();
      expect(document.querySelector('[data-lit]')).toBeNull();
    } finally {
      raf.mockRestore();
    }
  });

  it('has a visible keyboard focus ring, honours reduced motion and fits a phone', () => {
    expect(CSS).toMatch(/\.pill:focus-visible\s*{[^}]*outline:/);
    expect(CSS).toMatch(/prefers-reduced-motion: reduce\)[\s\S]*transition: none/);
    // phones: the pills share the width instead of scrolling sideways
    expect(CSS).toMatch(/max-width: 768px\)[\s\S]*\.pill\s*{[^}]*flex: 1 1 0;[^}]*min-width: 0;/);
    // the fixed menu button sits top left on phones: level with it, clear of it
    expect(CSS).toMatch(
      /max-width: 768px\)[\s\S]*\.bar\s*{[^}]*margin: -54px 0 20px;[^}]*padding-left: 64px;/,
    );
  });
});

describe('every page in the row draws the row', () => {
  // each route draws the row above its page, so it sits in the same spot on
  // all three. go through the real router: a deep link lands with the right
  // pill lit, and the back button walks the history like any page.
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    // the pages fetch. answer in the shapes they read, a bare success
    // crashed the charts page once it started reading regions.find
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = input instanceof Request ? input.url : String(input);
        const body = url.includes('/api/discover/charts/regions')
          ? { success: true, region: 'us', regions: [{ code: 'us', name: 'United States' }] }
          : url.includes('/api/discover/charts')
            ? { success: true, region: 'us', country: 'United States', kind: 'songs', rows: [] }
            : url.includes('/api/discover/news')
              ? { success: true, mode: 'for-you', stories: [], groups: [], failing: [] }
              : { success: true };
        return new Response(JSON.stringify(body), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.SoulSyncWebShellBridge;
  });

  const lit = () =>
    document
      .querySelector('[data-discover-switcher] a[aria-current="page"]')
      ?.getAttribute('data-page-id');

  it('deep links to /charts and /news light their pill, back goes home', async () => {
    const queryClient = createTestQueryClient();
    const history = createMemoryHistory({ initialEntries: ['/charts'] });
    const router = createAppRouter({ history, queryClient });
    render(<AppRouterProvider router={router} queryClient={queryClient} />);
    await waitFor(() => expect(lit()).toBe('charts'));
    expect(window.SoulSyncWebShellBridge?.setActivePageChrome).toHaveBeenCalledWith('charts');

    await act(() => router.navigate({ to: '/news' }));
    await waitFor(() => expect(lit()).toBe('news'));

    act(() => router.history.back());
    await waitFor(() => expect(lit()).toBe('charts'));
  });
});
