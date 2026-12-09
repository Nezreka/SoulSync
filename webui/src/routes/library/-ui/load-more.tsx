/**
 * #2548: the library's lists load the next page as you near the bottom,
 * no page numbers. a sentinel under the list asks for it; the button is
 * there for keyboards, screen readers and a browser with no observer.
 */
import { useEffect, useRef } from 'react';

export interface LoadMoreQuery {
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  isFetchNextPageError?: boolean;
  fetchNextPage: () => unknown;
}

/** how far below the screen the next page starts loading */
export const LOAD_MORE_MARGIN = '800px 0px';

export function LoadMore({
  query,
  loaded,
  total,
  noun,
  capped = false,
  className,
  buttonClassName,
}: {
  query: LoadMoreQuery;
  loaded: number;
  total: number;
  noun: string;
  /** the server stopped counting: "1,000+" */
  capped?: boolean;
  className?: string;
  buttonClassName?: string;
}) {
  const sentinel = useRef<HTMLDivElement>(null);
  const { hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage } = query;
  // a failed page waits for a click, not a retry loop on every scroll
  const armed = hasNextPage && !isFetchingNextPage && !isFetchNextPageError;

  useEffect(() => {
    const el = sentinel.current;
    if (!el || !armed || typeof IntersectionObserver === 'undefined') return undefined;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) void fetchNextPage();
      },
      { rootMargin: LOAD_MORE_MARGIN },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [armed, fetchNextPage]);

  if (!hasNextPage) return null;
  return (
    <div ref={sentinel} className={className} data-load-more="">
      <span aria-live="polite">
        {isFetchingNextPage
          ? 'Loading more…'
          : isFetchNextPageError
            ? `Couldn't load more ${noun}`
            : `${loaded.toLocaleString()} of ${total.toLocaleString()}${capped ? '+' : ''} ${noun}`}
      </span>
      {isFetchingNextPage ? null : (
        <button type="button" className={buttonClassName} onClick={() => void fetchNextPage()}>
          {isFetchNextPageError ? 'Try again' : 'Load more'}
        </button>
      )}
    </div>
  );
}
