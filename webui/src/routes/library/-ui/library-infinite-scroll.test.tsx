import { createMemoryHistory } from '@tanstack/react-router';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import { LoadMore } from './load-more';

/**
 * #2548: the library lists load the next page as you near the bottom instead
 * of numbered pages. same endpoints, same page size, one page at a time.
 */

function renderRoute(entry: string) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: [entry] });
  const router = createAppRouter({ history, queryClient });
  return { router, ...render(<AppRouterProvider router={router} queryClient={queryClient} />) };
}

/** every IntersectionObserver the page made, so a test can scroll one into view */
let observers: { callback: IntersectionObserverCallback; targets: Element[]; on: boolean }[] = [];
class FakeObserver {
  entry: { callback: IntersectionObserverCallback; targets: Element[]; on: boolean };
  constructor(callback: IntersectionObserverCallback) {
    this.entry = { callback, targets: [], on: true };
    observers.push(this.entry);
  }
  observe(el: Element) {
    this.entry.targets.push(el);
  }
  disconnect() {
    this.entry.on = false;
  }
  unobserve() {}
  takeRecords() {
    return [];
  }
}

/** the sentinel under the list comes into view */
function scrollToEnd() {
  const live = observers.filter((o) => o.on && o.targets.length);
  live.forEach((o) =>
    o.callback(
      o.targets.map((target) => ({ isIntersecting: true, target })) as never,
      {} as IntersectionObserver,
    ),
  );
  return live.length;
}

let requested: URL[] = [];
const PAGES = 3;
/** page numbers whose request answers with a server error */
let failPages = new Set<number>();

const listRequests = (kind: 'artists' | 'albums') =>
  requested.filter((u) => u.pathname.endsWith(`/library/v2/${kind}`));

function pagination(page: number) {
  return {
    page,
    limit: 75,
    total_count: PAGES * 2,
    total_pages: PAGES,
    has_prev: page > 1,
    has_next: page < PAGES,
  };
}

beforeEach(() => {
  observers = [];
  requested = [];
  failPages = new Set();
  window.SoulSyncWebShellBridge = createShellBridge();
  window.showLibraryDownloadsSection = vi.fn();
  vi.stubGlobal('IntersectionObserver', FakeObserver);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const raw = input instanceof Request ? input.url : String(input);
      const url = new URL(raw, 'http://x');
      requested.push(url);
      const page = Number(url.searchParams.get('page') ?? 1);
      let body: unknown = { success: true };
      let status = 200;
      if (url.pathname.endsWith('/library/v2/enabled')) {
        body = { success: true, enabled: true, can_write: true };
      } else if (url.pathname.endsWith('/library/v2/artists')) {
        if (failPages.has(page)) {
          status = 500;
          body = { success: false, error: 'boom' };
        } else {
          body = {
            success: true,
            artists: [0, 1].map((i) => ({ id: page * 10 + i, name: `Artist p${page} n${i}` })),
            pagination: pagination(page),
          };
        }
      } else if (url.pathname.endsWith('/library/v2/albums')) {
        body = {
          success: true,
          albums: [0, 1].map((i) => ({
            id: page * 10 + i,
            title: `Album p${page} n${i}`,
            album_type: 'album',
            year: 2000,
            image_url: null,
            added_at: null,
            monitored: false,
            artist_id: 1,
            artist_name: 'Someone',
            track_count: 1,
            tracks_present: 1,
            tracks_missing: 0,
          })),
          pagination: pagination(page),
        };
      }
      return new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      });
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.SoulSyncWebShellBridge;
  delete window.showLibraryDownloadsSection;
});

describe('#2548: library lists scroll instead of paging', () => {
  it('artists: no page numbers, the next page joins the list at the bottom', async () => {
    renderRoute('/library');
    await screen.findByText('Artist p1 n0', undefined, { timeout: 10_000 });
    expect(screen.queryByRole('navigation', { name: 'Pages' })).toBeNull();
    expect(screen.getByText('2 of 6 artists')).toBeInTheDocument();

    act(() => {
      expect(scrollToEnd()).toBeGreaterThan(0);
    });
    await screen.findByText('Artist p2 n1');
    // added under page one, not swapped in for it
    expect(screen.getByText('Artist p1 n0')).toBeInTheDocument();
    expect(listRequests('artists').map((u) => u.searchParams.get('page'))).toEqual(['1', '2']);

    act(() => {
      scrollToEnd();
    });
    await screen.findByText('Artist p3 n0');
    // the end: nothing more to ask for, the sentinel goes
    await waitFor(() => expect(document.querySelector('[data-load-more]')).toBeNull());
    act(() => {
      scrollToEnd();
    });
    expect(listRequests('artists')).toHaveLength(3);
  }, 30_000);

  it('artists: a sort or filter starts over from the first page with it', async () => {
    const { router } = renderRoute('/library?monitored=monitored');
    await screen.findByText('Artist p1 n0', undefined, { timeout: 10_000 });
    act(() => {
      scrollToEnd();
    });
    await screen.findByText('Artist p2 n0');
    const page2 = listRequests('artists').at(-1)!;
    // the next page carries the same filter
    expect(page2.searchParams.get('monitored')).toBe('monitored');

    await act(async () => {
      await router.navigate({ to: '/library', search: (p) => ({ ...p, sort: 'added' }) as never });
    });
    await waitFor(() =>
      expect(listRequests('artists').at(-1)!.searchParams.get('sort')).toBe('added'),
    );
    const fresh = listRequests('artists').at(-1)!;
    expect(fresh.searchParams.get('page')).toBe('1');
    expect(fresh.searchParams.get('monitored')).toBe('monitored');
  }, 30_000);

  it('artists: a later page that fails keeps the list and offers a retry', async () => {
    failPages = new Set([2]);
    renderRoute('/library');
    await screen.findByText('Artist p1 n0', undefined, { timeout: 10_000 });
    act(() => {
      scrollToEnd();
    });
    await screen.findByText("Couldn't load more artists", undefined, { timeout: 10_000 });
    // the list stays: this is not "could not load your library"
    expect(screen.getByText('Artist p1 n0')).toBeInTheDocument();
    expect(screen.queryByText('Could not load your library')).toBeNull();
    failPages = new Set();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText('Artist p2 n0');
  }, 30_000);

  it('albums: Load more asks for the next page and adds it', async () => {
    renderRoute('/library?section=albums');
    await screen.findByText('Album p1 n0', undefined, { timeout: 10_000 });
    expect(screen.queryByRole('navigation', { name: 'Pages' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    await screen.findByText('Album p2 n1');
    expect(screen.getByText('Album p1 n0')).toBeInTheDocument();
    expect(listRequests('albums').map((u) => u.searchParams.get('page'))).toEqual(['1', '2']);
  }, 30_000);
});

describe('LoadMore', () => {
  const query = (over: Partial<Parameters<typeof LoadMore>[0]['query']> = {}) => ({
    hasNextPage: true,
    isFetchingNextPage: false,
    isFetchNextPageError: false,
    fetchNextPage: vi.fn(),
    ...over,
  });

  it('watches the bottom only while a page can be asked for', () => {
    const idle = query();
    const { rerender } = render(<LoadMore query={idle} loaded={2} total={6} noun="artists" />);
    act(() => {
      scrollToEnd();
    });
    expect(idle.fetchNextPage).toHaveBeenCalledTimes(1);

    // one already on its way: scrolling asks for nothing more
    const busy = query({ isFetchingNextPage: true });
    rerender(<LoadMore query={busy} loaded={2} total={6} noun="artists" />);
    act(() => {
      scrollToEnd();
    });
    expect(busy.fetchNextPage).not.toHaveBeenCalled();
    expect(screen.getByText('Loading more…')).toBeInTheDocument();

    // a failed page waits for a click, it never loops on scroll
    const failed = query({ isFetchNextPageError: true });
    rerender(<LoadMore query={failed} loaded={2} total={6} noun="artists" />);
    act(() => {
      scrollToEnd();
    });
    expect(failed.fetchNextPage).not.toHaveBeenCalled();
  });

  it('draws nothing at the end of the list', () => {
    const { container } = render(
      <LoadMore query={query({ hasNextPage: false })} loaded={6} total={6} noun="artists" />,
    );
    expect(container.innerHTML).toBe('');
  });
});
