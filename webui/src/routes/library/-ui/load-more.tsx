/**
 * #2548: the library's lists load the next page as you near the bottom,
 * no page numbers. a sentinel under the list asks for it; the button is
 * there for keyboards, screen readers and a browser with no observer.
 *
 * the list keeps a window of pages (maxPages on the query): scrolling on
 * drops the top page, and a sentinel above the list brings it back when you
 * scroll up. so the dom stays bounded and a refresh asks for a handful of
 * pages, never every one you scrolled past.
 */
import { useEffect, useRef } from 'react';

/** how far past the screen the next page starts loading */
export const LOAD_MORE_MARGIN = '800px 0px';

export interface ScrollListQuery {
  hasNextPage: boolean;
  hasPreviousPage: boolean;
  isFetching: boolean;
  isFetchingNextPage: boolean;
  isFetchingPreviousPage: boolean;
  isFetchNextPageError?: boolean;
  isFetchPreviousPageError?: boolean;
  fetchNextPage: (options?: { cancelRefetch?: boolean }) => unknown;
  fetchPreviousPage: (options?: { cancelRefetch?: boolean }) => unknown;
}

/** the list's items, page after page, each id once (a page that shifted
 *  under a new add or delete can repeat the last one's edge) */
export function flattenUnique<P, T>(
  pages: readonly P[] | undefined,
  pick: (page: P) => readonly T[] | undefined,
  idOf: (item: T) => string | number,
): T[] {
  const seen = new Set<string | number>();
  const out: T[] = [];
  for (const page of pages ?? []) {
    for (const item of pick(page) ?? []) {
      const id = idOf(item);
      if (seen.has(id)) continue;
      seen.add(id);
      out.push(item);
    }
  }
  return out;
}

/** the nearest ancestor that scrolls: the observer's root, so the margin
 *  reaches past the scroll box's edge, not the window's */
export function scrollRoot(el: Element | null): Element | null {
  let node = el?.parentElement ?? null;
  while (node) {
    const overflow = getComputedStyle(node).overflowY;
    if (overflow === 'auto' || overflow === 'scroll') return node;
    node = node.parentElement;
  }
  return null;
}

export function LoadMore({
  query,
  direction = 'next',
  first,
  last,
  total,
  noun,
  capped = false,
  className,
  buttonClassName,
}: {
  query: ScrollListQuery;
  direction?: 'next' | 'previous';
  /** where the shown window starts and ends in the whole list, from 1 */
  first?: number;
  last?: number;
  total: number;
  noun: string;
  /** the server stopped counting: "1,000+" */
  capped?: boolean;
  className?: string;
  buttonClassName?: string;
}) {
  const sentinel = useRef<HTMLDivElement>(null);
  const next = direction === 'next';
  const has = next ? query.hasNextPage : query.hasPreviousPage;
  const loading = next ? query.isFetchingNextPage : query.isFetchingPreviousPage;
  const failed = next ? query.isFetchNextPageError : query.isFetchPreviousPageError;
  const fetchMore = next ? query.fetchNextPage : query.fetchPreviousPage;
  // never while anything is in flight: a page asked for during a refresh
  // would cancel the refresh. a failed page waits for a click
  const armed = has && !query.isFetching && !failed;

  useEffect(() => {
    const el = sentinel.current;
    if (!el || !armed || typeof IntersectionObserver === 'undefined') return undefined;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) void fetchMore({ cancelRefetch: false });
      },
      { root: scrollRoot(el), rootMargin: LOAD_MORE_MARGIN },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [armed, fetchMore]);

  if (!has) return null;
  const count = `${total.toLocaleString()}${capped ? '+' : ''}`;
  const where =
    first !== undefined && last !== undefined && last >= first
      ? `${first.toLocaleString()} to ${last.toLocaleString()} of ${count} ${noun}`
      : `${count} ${noun}`;
  return (
    <div ref={sentinel} className={className} data-load-more={direction}>
      <span aria-live="polite">
        {loading
          ? next
            ? 'Loading more…'
            : 'Loading earlier…'
          : failed
            ? `Couldn't load more ${noun}`
            : where}
      </span>
      {loading ? null : (
        <button
          type="button"
          className={buttonClassName}
          disabled={query.isFetching && !failed}
          onClick={() => void fetchMore({ cancelRefetch: false })}
        >
          {failed ? 'Try again' : next ? 'Load more' : 'Load earlier'}
        </button>
      )}
    </div>
  );
}

/** where a window of pages sits in the whole list, from 1 */
export function windowRange(
  firstPage: number | undefined,
  pageSize: number,
  shown: number,
): { first: number; last: number } {
  const start = ((firstPage ?? 1) - 1) * pageSize + 1;
  return { first: start, last: start + shown - 1 };
}
