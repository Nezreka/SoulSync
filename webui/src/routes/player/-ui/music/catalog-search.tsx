/**
 * the catalog: playlists other SoulSync servers have published to the MetaSync
 * network. it opens on the newest ones. search by name, band or mood, pick a
 * genre or somebody's own tag, or put the ones closest to your library first.
 * the cards and the window they open are catalog-cards.tsx.
 */

import { useInfiniteQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';

import { CATALOG_PAGE, searchCatalog, type CatalogEntry } from '../../-lib/playlist-catalog';
import { SearchIcon, XIcon } from '../icons';
import { Empty, styles as k } from '../kit';
import { CatalogCards } from './catalog-cards';
import f from './catalog.module.css';

/** one browse filter at a time: a genre, or one of a maker's own tags */
interface CatalogFilter {
  kind: 'genre' | 'tag';
  value: string;
}

type Order = 'newest' | 'fits';

/** one server's Rock is another's rock, and the catalog matches both */
const same = (a: CatalogFilter | null, b: CatalogFilter) =>
  a?.kind === b.kind && a.value.toLowerCase() === b.value.toLowerCase();

const chipsOf = (entry: CatalogEntry): CatalogFilter[] => [
  ...(entry.genres ?? []).map((value) => ({ kind: 'genre' as const, value })),
  ...(entry.user_tags ?? []).map((value) => ({ kind: 'tag' as const, value })),
];

const fit = (x: CatalogEntry) => (x.artists ? (x.artists_here ?? 0) / x.artists : 0);

/** the most common first, so what's on show doesn't reorder the row by chance */
function browseRow(entries: CatalogEntry[], filter: CatalogFilter | null): CatalogFilter[] {
  const seen: { chip: CatalogFilter; n: number }[] = [];
  for (const entry of entries)
    for (const chip of chipsOf(entry)) {
      const known = seen.find((x) => same(x.chip, chip));
      if (known) known.n += 1;
      else seen.push({ chip, n: 1 });
    }
  const row = seen.sort((a, b) => b.n - a.n).slice(0, 24);
  // the active one stays, when the results under it no longer carry it (or there are none)
  if (filter && !row.some((x) => same(filter, x.chip))) return [filter, ...row.map((x) => x.chip)];
  return row.map((x) => x.chip);
}

export function CatalogSearch() {
  const [text, setText] = useState('');
  const [asked, setAsked] = useState('');
  const [filter, setFilter] = useState<CatalogFilter | null>(null);
  const [order, setOrder] = useState<Order>('newest');
  const found = useInfiniteQuery({
    queryKey: ['player', 'playlist-catalog', asked, filter?.kind ?? '', filter?.value ?? ''],
    queryFn: ({ pageParam }) =>
      searchCatalog(
        asked,
        filter?.kind === 'genre' ? filter.value : '',
        filter?.kind === 'tag' ? filter.value : '',
        pageParam,
      ),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => (last.more ? pages.length * CATALOG_PAGE : undefined),
    // a tap on a genre keeps the covers up till the shorter list is here
    placeholderData: (before, query) => (query?.queryKey[2] === asked ? before : undefined),
    staleTime: 60_000,
  });
  const first = found.data?.pages[0];
  const entries = useMemo(() => {
    // the newest move down when something is published between two pages
    const out = new Map<string, CatalogEntry>();
    for (const page of found.data?.pages ?? [])
      for (const x of page.results) if (!out.has(x.key)) out.set(x.key, x);
    return [...out.values()];
  }, [found.data]);
  const shown = useMemo(
    () => (order === 'fits' ? [...entries].sort((a, b) => fit(b) - fit(a)) : entries),
    [entries, order],
  );
  const row = browseRow(entries, filter);
  const pick = (next: CatalogFilter) => setFilter((cur) => (same(cur, next) ? null : next));
  const clear = () => {
    setText('');
    setAsked('');
    setFilter(null);
  };
  const up = !!first?.configured && !first.error;

  return (
    <div className={f.catalog}>
      <div className={f.bar}>
        <form
          className={f.search}
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            setFilter(null);
            setAsked(text.trim());
          }}
        >
          <SearchIcon />
          <input
            type="search"
            enterKeyHint="search"
            value={text}
            placeholder="Search by name, band or mood"
            aria-label="Search the catalog"
            onChange={(e) => {
              setText(e.target.value);
              // emptied is asking for the newest again
              if (!e.target.value) clear();
            }}
          />
          {text ? (
            <button type="button" className={f.clear} aria-label="Clear" onClick={clear} data-nav>
              <XIcon />
            </button>
          ) : null}
          <button type="submit" className={f.go} disabled={!text.trim()} data-nav>
            Search
          </button>
        </form>
        {up && entries.length > 1 ? (
          <div className={f.order} role="group" aria-label="Order">
            {(
              [
                ['newest', 'Newest'],
                ['fits', 'Fits your library'],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                className={f.tag}
                aria-pressed={order === id}
                onClick={() => setOrder(id)}
                data-nav
              >
                {label}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      {found.isLoading ? (
        <div className={f.grid} aria-busy="true">
          {Array.from({ length: 6 }, (_, i) => (
            <div key={i} className={`${k.skeleton} ${f.waiting}`} />
          ))}
        </div>
      ) : found.isError ? (
        <Empty title="Couldn't open the catalog">Try again in a moment.</Empty>
      ) : first && !first.configured ? (
        <Empty title="MetaSync isn't set up yet">
          The catalog comes through MetaSync. An admin can connect it in Settings, under
          Connections, MetaSync.
        </Empty>
      ) : first?.error === 'no_catalog' ? (
        <Empty title="Your MetaSync doesn't have the catalog yet">
          It comes with a newer version of MetaSync. An admin can update it.
        </Empty>
      ) : first?.error ? (
        <Empty title="Couldn't reach the catalog">
          The MetaSync node didn't answer, so nothing could be searched. Try again in a moment.
        </Empty>
      ) : (
        <>
          {row.length ? (
            <div className={`${f.tags} ${f.strip}`}>
              {row.map((chip) => (
                <button
                  key={`${chip.kind}:${chip.value}`}
                  type="button"
                  className={f.tag}
                  aria-pressed={same(filter, chip)}
                  onClick={() => pick(chip)}
                  data-nav
                >
                  {chip.value}
                </button>
              ))}
            </div>
          ) : null}
          {shown.length ? (
            <CatalogCards entries={shown} />
          ) : filter ? (
            <Empty title="Nothing in the catalog matches that">
              {filter.kind === 'genre'
                ? `No playlist here is tagged with the ${filter.value} genre. Pick another genre, or clear the filter.`
                : `No playlist here carries the ${filter.value} tag. Pick another tag, or clear the filter.`}
            </Empty>
          ) : asked ? (
            <Empty title="Nothing in the catalog by that name">Try part of its name.</Empty>
          ) : (
            <Empty title="Nobody has published a playlist yet">
              Be the first: open a playlist of yours, pick Share a link, and switch on the public
              catalog.
            </Empty>
          )}
          {found.hasNextPage ? (
            <button
              type="button"
              className={`${k.btn} ${f.more}`}
              disabled={found.isFetchingNextPage}
              onClick={() => void found.fetchNextPage()}
              data-nav
            >
              {found.isFetchingNextPage ? 'Loading…' : 'Show more'}
            </button>
          ) : null}
        </>
      )}
    </div>
  );
}
