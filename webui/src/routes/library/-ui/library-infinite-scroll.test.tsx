import { createMemoryHistory } from '@tanstack/react-router';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import {
  LIBRARY_V2_QUERY_KEY,
  LIST_WINDOW_PAGES,
  libraryV2AlbumsListQueryOptions,
  libraryV2ArtistsListQueryOptions,
} from '../-library-v2.api';
import {
  flattenUnique,
  LoadMore,
  type ScrollListQuery,
  scrollRoot,
  useKeepRowInPlace,
} from './load-more';

/**
 * #2548: the library lists load the next page as you near the bottom instead
 * of numbered pages. same endpoints, same page size, a bounded window of
 * pages: the far end drops off and comes back when you scroll to it.
 */

function renderRoute(entry: string) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: [entry] });
  const router = createAppRouter({ history, queryClient });
  return {
    router,
    queryClient,
    ...render(<AppRouterProvider router={router} queryClient={queryClient} />),
  };
}

type Observed = {
  callback: IntersectionObserverCallback;
  options?: IntersectionObserverInit;
  targets: Element[];
  on: boolean;
};
/** every IntersectionObserver the page made, so a test can scroll one into view */
let observers: Observed[] = [];
class FakeObserver {
  entry: Observed;
  constructor(callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
    this.entry = { callback, options, targets: [], on: true };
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

/** the sentinel at one end of the list comes into view */
function scrollTo(end: 'next' | 'previous' = 'next') {
  const live = observers.filter(
    (o) => o.on && o.targets.some((t) => t.getAttribute('data-load-more') === end),
  );
  live.forEach((o) =>
    o.callback(
      o.targets.map((target) => ({ isIntersecting: true, target })) as never,
      {} as IntersectionObserver,
    ),
  );
  return live.length;
}

/** the bottom comes into view once the list watches for it: while it still refreshes, a scroll asks for nothing */
const reachTheEnd = () =>
  waitFor(
    () => {
      let watching = 0;
      act(() => {
        watching = scrollTo('next');
      });
      expect(watching).toBeGreaterThan(0);
    },
    { timeout: 10_000 },
  );

let requested: URL[] = [];
let PAGES = 3;
/** page numbers whose request answers with a server error */
let failPages = new Set<number>();
/** page numbers that answer with no rows (a filter the server applies late) */
let emptyPages = new Set<number>();
/** pages whose first row repeats the page before's last (a row that shifted) */
let overlapPages = new Set<number>();

const listRequests = (kind: 'artists' | 'albums') =>
  requested.filter((u) => u.pathname.endsWith(`/library/v2/${kind}`));
const pagesAsked = (kind: 'artists' | 'albums') =>
  listRequests(kind).map((u) => Number(u.searchParams.get('page')));

function pagination(page: number) {
  return {
    page,
    limit: 2,
    total_count: PAGES * 2,
    total_pages: PAGES,
    has_prev: page > 1,
    has_next: page < PAGES,
  };
}

beforeEach(() => {
  observers = [];
  requested = [];
  PAGES = 3;
  failPages = new Set();
  emptyPages = new Set();
  overlapPages = new Set();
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
      const two = emptyPages.has(page) ? [] : [0, 1];
      if (url.pathname.endsWith('/library/v2/enabled')) {
        body = { success: true, enabled: true, can_write: true };
      } else if (url.pathname.endsWith('/library/v2/artists')) {
        if (failPages.has(page)) {
          status = 500;
          body = { success: false, error: 'boom' };
        } else {
          body = {
            success: true,
            artists: two.map((i) =>
              overlapPages.has(page) && i === 0
                ? { id: (page - 1) * 10 + 1, name: `Artist p${page - 1} n1` }
                : { id: page * 10 + i, name: `Artist p${page} n${i}` },
            ),
            pagination: pagination(page),
          };
        }
      } else if (url.pathname.endsWith('/library/v2/albums')) {
        body = {
          success: true,
          albums: two.map((i) => ({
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

/** scroll to the bottom until page n has arrived */
async function scrollThrough(kind: 'Artist' | 'Album', page: number) {
  for (let p = 2; p <= page; p += 1) {
    await waitFor(() => expect(document.querySelector('[data-load-more="next"]')).toBeTruthy(), {
      timeout: 10_000,
    });
    // scroll only while the page is not there yet: one more would ask for the next
    await waitFor(
      () => {
        if (!screen.queryByText(`${kind} p${p} n0`)) {
          act(() => {
            scrollTo('next');
          });
        }
        expect(screen.getByText(`${kind} p${p} n0`)).toBeInTheDocument();
      },
      { timeout: 10_000 },
    );
  }
}

describe('#2548: library lists scroll instead of paging', () => {
  it('artists: no page numbers, the next page joins the list at the bottom', async () => {
    renderRoute('/library');
    await screen.findByText('Artist p1 n0', undefined, { timeout: 10_000 });
    expect(screen.queryByRole('navigation', { name: 'Pages' })).toBeNull();
    expect(screen.getByText('1 to 2 of 6 artists')).toBeInTheDocument();

    await scrollThrough('Artist', 2);
    // added under page one, not swapped in for it
    expect(screen.getByText('Artist p1 n0')).toBeInTheDocument();
    expect(pagesAsked('artists')).toEqual([1, 2]);

    await scrollThrough('Artist', 3);
    // the end: nothing more to ask for, the sentinel goes
    await waitFor(() => expect(document.querySelector('[data-load-more="next"]')).toBeNull(), {
      timeout: 10_000,
    });
    expect(scrollTo('next')).toBe(0);
    expect(listRequests('artists')).toHaveLength(3);
  }, 30_000);

  it('the window: past it the top drops off, scrolling up brings it back', async () => {
    PAGES = LIST_WINDOW_PAGES + 2;
    renderRoute('/library');
    await screen.findByText('Artist p1 n0', undefined, { timeout: 10_000 });
    await scrollThrough('Artist', LIST_WINDOW_PAGES + 1);
    // page 1 left the dom; the list is bounded
    await waitFor(() => expect(screen.queryByText('Artist p1 n0')).toBeNull(), { timeout: 10_000 });
    expect(document.querySelectorAll('[data-artist-id]')).toHaveLength(LIST_WINDOW_PAGES * 2);
    expect(
      screen.getByText(`3 to ${(LIST_WINDOW_PAGES + 1) * 2} of ${PAGES * 2} artists`),
    ).toBeInTheDocument();

    await waitFor(
      () => {
        act(() => {
          scrollTo('previous');
        });
        expect(screen.getByText('Artist p1 n0')).toBeInTheDocument();
      },
      { timeout: 10_000 },
    );
    // and the far end went the other way
    await waitFor(
      () => expect(screen.queryByText(`Artist p${LIST_WINDOW_PAGES + 1} n0`)).toBeNull(),
      { timeout: 10_000 },
    );
  }, 60_000);

  it('a refresh asks again for the window only, never every page scrolled past', async () => {
    PAGES = LIST_WINDOW_PAGES + 4;
    const { queryClient } = renderRoute('/library');
    await screen.findByText('Artist p1 n0', undefined, { timeout: 10_000 });
    await scrollThrough('Artist', LIST_WINDOW_PAGES + 3);
    const before = listRequests('artists').length;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    });
    const again = pagesAsked('artists').slice(before);
    expect(again).toHaveLength(LIST_WINDOW_PAGES);
    expect(again[0]).toBe(4);
  }, 60_000);

  it('a row two pages both carry shows once, and the count says what is shown', async () => {
    overlapPages = new Set([2]);
    renderRoute('/library');
    await screen.findByText('Artist p1 n0', undefined, { timeout: 10_000 });
    await waitFor(
      () => {
        if (!screen.queryByText('Artist p2 n1')) {
          act(() => {
            scrollTo('next');
          });
        }
        expect(screen.getByText('Artist p2 n1')).toBeInTheDocument();
      },
      { timeout: 10_000 },
    );
    expect(screen.getAllByText('Artist p1 n1')).toHaveLength(1);
    expect(document.querySelectorAll('[data-artist-id]')).toHaveLength(3);
    expect(screen.getByText('1 to 3 of 6 artists')).toBeInTheDocument();
  }, 30_000);

  it('artists: a sort or filter starts over from the first page with it', async () => {
    const { router } = renderRoute('/library?monitored=monitored');
    await screen.findByText('Artist p1 n0', undefined, { timeout: 10_000 });
    await scrollThrough('Artist', 2);
    // the next page carries the same filter
    expect(listRequests('artists').at(-1)!.searchParams.get('monitored')).toBe('monitored');

    await act(async () => {
      await router.navigate({ to: '/library', search: (p) => ({ ...p, sort: 'added' }) as never });
    });
    await waitFor(
      () => expect(listRequests('artists').at(-1)!.searchParams.get('sort')).toBe('added'),
      { timeout: 10_000 },
    );
    const fresh = listRequests('artists').at(-1)!;
    expect(fresh.searchParams.get('page')).toBe('1');
    expect(fresh.searchParams.get('monitored')).toBe('monitored');
  }, 30_000);

  it('artists: a later page that fails keeps the list and offers a retry', async () => {
    failPages = new Set([2]);
    renderRoute('/library');
    await screen.findByText('Artist p1 n0', undefined, { timeout: 10_000 });
    await reachTheEnd();
    await screen.findByText("Couldn't load more artists", undefined, { timeout: 10_000 });
    // the list stays: this is not "could not load your library"
    expect(screen.getByText('Artist p1 n0')).toBeInTheDocument();
    expect(screen.queryByText('Could not load your library')).toBeNull();
    failPages = new Set();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText('Artist p2 n0', undefined, { timeout: 10_000 });
  }, 30_000);

  it('a refresh that fails keeps the list on screen too', async () => {
    const { queryClient } = renderRoute('/library');
    await screen.findByText('Artist p1 n0', undefined, { timeout: 10_000 });
    failPages = new Set([1]);
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    });
    expect(screen.getByText('Artist p1 n0')).toBeInTheDocument();
    expect(screen.queryByText('Could not load your library')).toBeNull();
  }, 30_000);

  it('albums: Load more asks for the next page and adds it', async () => {
    renderRoute('/library?section=albums');
    await screen.findByText('Album p1 n0', undefined, { timeout: 10_000 });
    expect(screen.queryByRole('navigation', { name: 'Pages' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    await screen.findByText('Album p2 n1', undefined, { timeout: 10_000 });
    expect(screen.getByText('Album p1 n0')).toBeInTheDocument();
    expect(pagesAsked('albums')).toEqual([1, 2]);
  }, 30_000);

  it('albums: an empty first page with more behind it is not "No albums yet"', async () => {
    emptyPages = new Set([1]);
    renderRoute('/library?section=albums');
    await waitFor(() => expect(pagesAsked('albums')).toContain(1), { timeout: 10_000 });
    await waitFor(() => expect(document.querySelector('[data-load-more="next"]')).toBeTruthy(), {
      timeout: 10_000,
    });
    expect(screen.queryByText('No albums yet')).toBeNull();
    await reachTheEnd();
    await screen.findByText('Album p2 n0', undefined, { timeout: 10_000 });
  }, 30_000);

  it('the lists keep their window half an hour, so a trip back finds its scroll', () => {
    const artists = libraryV2ArtistsListQueryOptions({ q: '', sort: 'name', monitored: 'all' });
    const albums = libraryV2AlbumsListQueryOptions({ q: '', albumSort: 'title', monitored: 'all' });
    for (const o of [artists, albums]) {
      expect(o.maxPages).toBe(LIST_WINDOW_PAGES);
      expect(o.gcTime).toBeGreaterThanOrEqual(30 * 60_000);
    }
  });
});

describe('LoadMore', () => {
  const query = (over: Partial<ScrollListQuery> = {}): ScrollListQuery => ({
    hasNextPage: true,
    hasPreviousPage: false,
    isFetching: false,
    isFetchingNextPage: false,
    isFetchingPreviousPage: false,
    isFetchNextPageError: false,
    isFetchPreviousPageError: false,
    fetchNextPage: vi.fn(),
    fetchPreviousPage: vi.fn(),
    ...over,
  });

  it('watches the bottom only while nothing is in flight', () => {
    const idle = query();
    const { rerender } = render(<LoadMore query={idle} total={6} noun="artists" />);
    act(() => {
      scrollTo('next');
    });
    // never cancels a refresh that is running
    expect(idle.fetchNextPage).toHaveBeenCalledWith({ cancelRefetch: false });

    // a refresh running (not a next page): scrolling asks for nothing
    const refreshing = query({ isFetching: true });
    rerender(<LoadMore query={refreshing} total={6} noun="artists" />);
    act(() => {
      scrollTo('next');
    });
    expect(refreshing.fetchNextPage).not.toHaveBeenCalled();

    // a failed page waits for a click, it never loops on scroll
    const failed = query({ isFetchNextPageError: true });
    rerender(<LoadMore query={failed} total={6} noun="artists" />);
    act(() => {
      scrollTo('next');
    });
    expect(failed.fetchNextPage).not.toHaveBeenCalled();
  });

  it('watches from the scroll box, not the window, so its margin reaches past it', () => {
    const box = document.createElement('div');
    box.style.overflowY = 'auto';
    Object.defineProperty(box, 'scrollHeight', { value: 900, configurable: true });
    Object.defineProperty(box, 'clientHeight', { value: 300, configurable: true });
    document.body.appendChild(box);
    try {
      render(<LoadMore query={query()} total={6} noun="artists" />, { container: box });
      const watcher = observers.filter((o) => o.on).at(-1)!;
      expect(watcher.options?.root).toBe(box);
      expect(watcher.options?.rootMargin).toBe('800px 0px');
    } finally {
      cleanup();
      box.remove();
    }
  });

  it('a box that could scroll but has nothing to scroll is not the root', () => {
    const { container } = render(
      <div style={{ overflowY: 'auto' }}>
        <p data-testid="inner" />
      </div>,
    );
    expect(scrollRoot(container.querySelector('[data-testid="inner"]'))).toBeNull();
  });

  it('a page dropped above the screen leaves the first row where it was', () => {
    // jsdom has no scroll anchoring, like the engines this is for
    const tops: Record<string, number> = { a: -50, b: 0, c: 50 };
    const rect = vi
      .spyOn(Element.prototype, 'getBoundingClientRect')
      .mockImplementation(function (this: Element) {
        const top = tops[this.getAttribute('data-row') ?? ''] ?? 0;
        return { top, bottom: top + 50 } as DOMRect;
      });
    const scrollBy = vi.fn();
    vi.stubGlobal('scrollBy', scrollBy);
    function List({ rows, first }: { rows: string[]; first: number }) {
      const ref = useRef<HTMLDivElement>(null);
      useKeepRowInPlace(ref, '[data-row]', first);
      return (
        <div ref={ref}>
          {rows.map((r) => (
            <p key={r} data-row={r} />
          ))}
        </div>
      );
    }
    try {
      const { rerender } = render(<List rows={['a', 'b', 'c']} first={1} />);
      // page 1 drops: everything under it moves up by its height
      tops.b = -50;
      tops.c = 0;
      rerender(<List rows={['b', 'c']} first={2} />);
      expect(scrollBy).toHaveBeenCalledWith(0, -50);

      // a browser that anchors on its own is left alone
      scrollBy.mockClear();
      vi.stubGlobal('CSS', { supports: () => true });
      tops.c = -50;
      rerender(<List rows={['c']} first={3} />);
      expect(scrollBy).not.toHaveBeenCalled();
    } finally {
      rect.mockRestore();
    }
  });

  it('draws nothing at the end of the list', () => {
    const { container } = render(
      <LoadMore query={query({ hasNextPage: false })} total={6} noun="artists" />,
    );
    expect(container.innerHTML).toBe('');
  });

  it('a row that two pages both carry shows once', () => {
    const pages = [{ rows: [{ id: 1 }, { id: 2 }] }, { rows: [{ id: 2 }, { id: 3 }] }];
    expect(
      flattenUnique(
        pages,
        (p) => p.rows,
        (r) => r.id,
      ).map((r) => r.id),
    ).toEqual([1, 2, 3]);
  });
});
