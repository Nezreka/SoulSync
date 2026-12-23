/**
 * The games library: the whole DAT catalog as an art grid. Missing is
 * a first-class state here — a title you don't own yet still shows,
 * dimmed, with its Missing badge; a partial set (some discs filed)
 * shows its progress instead. The search box queries the catalog
 * search endpoint; the filters narrow the paged library.
 */

import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useEffect, useState } from 'react';

import { PageFrame, PageHeader, PagePills } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import type { GamesLibraryItem } from '../-games.types';

import { fetchGamesDashboard, fetchGamesLibrary, searchGamesCatalog } from '../-games.api';
import { initialsFor, ownedLabel, ownedState } from '../-games.format';
import styles from './games.module.css';

type OwnedFilter = 'all' | 'owned' | 'missing';

function resolveArt(raw: string | null | undefined): string | null {
  if (!raw) return null;
  if (raw.startsWith('http://') || raw.startsWith('https://')) return raw;
  return appURL(raw);
}

function yearOf(dateStr: string | null | undefined): string | null {
  if (!dateStr) return null;
  const m = /^(\d{4})/.exec(dateStr);
  return m ? m[1] : null;
}

function GameCard({ item }: { item: GamesLibraryItem }) {
  const [imgFailed, setImgFailed] = useState(false);
  const state = ownedState(item);
  const art = resolveArt(item.boxart_url || item.cover_url);
  const year = yearOf(item.release_date);
  const metaParts = [
    item.system.toUpperCase(),
    year,
    item.developer || item.region || null,
    item.rating != null ? `★ ${Math.round(item.rating)}` : null,
    item.wishlisted ? 'Wishlisted' : null,
  ].filter(Boolean);

  return (
    <Link
      className={styles.card}
      to="/games/$system/$titleId"
      params={{ system: item.system, titleId: String(item.id) }}
    >
      <div className={`${styles.cardArt} ${state === 'missing' ? styles.cardArtMissing : ''}`}>
        {art && !imgFailed ? (
          <img src={art} alt="" loading="lazy" onError={() => setImgFailed(true)} />
        ) : (
          <div className={styles.cardPlaceholder}>{initialsFor(item.name)}</div>
        )}
        <span className={styles.cardBadge}>
          <Badge tone={state === 'owned' ? 'success' : state === 'partial' ? 'warning' : 'neutral'}>
            {ownedLabel(item)}
          </Badge>
        </span>
      </div>
      <span className={styles.cardName}>{item.name}</span>
      <span className={styles.cardMeta}>{metaParts.join(' · ')}</span>
    </Link>
  );
}

export function GamesLibraryPage() {
  const [q, setQ] = useState('');
  const [system, setSystem] = useState('');
  const [owned, setOwned] = useState<OwnedFilter>('owned');
  const [page, setPage] = useState(1);

  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const searching = q.trim().length > 0;
  const library = useQuery({
    queryKey: ['games', 'library', { system, owned, page }],
    queryFn: () => fetchGamesLibrary({ system: system || undefined, owned, page, perPage: 48 }),
  });
  const [term, setTerm] = useState(q.trim());
  useEffect(() => {
    const timer = window.setTimeout(() => setTerm(q.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [q]);
  const search = useQuery({
    queryKey: ['games', 'search', 'catalog', term, system],
    queryFn: () => searchGamesCatalog(term, system || undefined),
    enabled: searching && term.length > 0,
  });

  const items = searching ? (search.data?.results ?? []) : (library.data?.items ?? []);
  const pending = searching ? search.isPending || term !== q.trim() : library.isPending;
  const failed = searching ? search.error : library.error;

  return (
    <PageFrame>
      <PageHeader
        title="Library"
        subtitle={
          searching
            ? `${items.length} catalog match${items.length === 1 ? '' : 'es'}`
            : library.data
              ? owned === 'owned'
                ? `${library.data.total.toLocaleString()} owned ${library.data.total === 1 ? 'game' : 'games'} in your library`
                : owned === 'missing'
                  ? `${library.data.total.toLocaleString()} missing ${library.data.total === 1 ? 'game' : 'games'} in the DAT catalog`
                  : `${library.data.total.toLocaleString()} games in the catalog`
              : undefined
        }
      />
      <div className={styles.page}>
        <div className={styles.controls}>
          <input
            className={styles.searchInput}
            type="search"
            value={q}
            onChange={(event) => {
              setQ(event.target.value);
              setPage(1);
            }}
            placeholder="Search the catalog…"
            aria-label="Search the catalog"
          />
          <select
            className={styles.select}
            value={system}
            onChange={(event) => {
              setSystem(event.target.value);
              setPage(1);
            }}
            aria-label="System"
          >
            <option value="">All systems</option>
            {(dashboard.data?.systems ?? []).map((entry) => (
              <option key={entry.code} value={entry.code}>
                {entry.name}
              </option>
            ))}
          </select>
          <PagePills<OwnedFilter>
            ariaLabel="Ownership"
            kind="filters"
            value={owned}
            onChange={(value) => {
              setOwned(value);
              setPage(1);
            }}
            pills={[
              { id: 'owned', label: 'Owned' },
              { id: 'all', label: 'All' },
              { id: 'missing', label: 'Missing' },
            ]}
          />
        </div>

        {pending ? (
          <div className={styles.grid}>
            {Array.from({ length: 12 }, (_, i) => (
              <Skeleton key={i} style={{ height: 230, borderRadius: 10 }} />
            ))}
          </div>
        ) : failed && items.length === 0 ? (
          <p className={styles.empty} role="alert">
            {failed instanceof Error ? failed.message : 'The library could not be read.'}
          </p>
        ) : items.length === 0 ? (
          <p className={styles.empty}>
            {searching
              ? 'No catalog games match that search.'
              : owned === 'owned'
                ? 'No owned games imported yet. Import verified ROMs on the Import page or check your Wishlist for queued downloads.'
                : 'No games match these filters.'}
          </p>
        ) : (
          <div className={styles.grid}>
            {items.map((item) => (
              <GameCard key={item.id} item={item} />
            ))}
          </div>
        )}

        {!searching && library.data && library.data.pages > 1 ? (
          <div className={styles.pager}>
            <button
              className={styles.buttonPlain}
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((value) => value - 1)}
            >
              Previous
            </button>
            <span>
              Page {library.data.page} of {library.data.pages}
            </span>
            <button
              className={styles.buttonPlain}
              type="button"
              disabled={page >= library.data.pages}
              onClick={() => setPage((value) => value + 1)}
            >
              Next
            </button>
          </div>
        ) : null}
      </div>
    </PageFrame>
  );
}
