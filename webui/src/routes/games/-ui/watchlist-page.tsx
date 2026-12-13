/**
 * Games Watchlist (/games/watchlist).
 *
 * Parity with Music & Video Watchlist:
 *   - PageHeader with Scan watches now CTA + live watched counts
 *   - Clean Add Watch creator deck with quick-follow suggestions (series & studios)
 *   - Filter pills by Watch Kind (All, Series, Developer, Publisher, Scene, DAT)
 *   - Rich watch cards with console logo badges, auto-wishlist status, match counts,
 *     and direct Search jump
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useMemo, useState } from 'react';

import { Button } from '@/components/form/form';
import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';

import {
  addGamesWatch,
  fetchGamesDashboard,
  fetchGamesWatchlist,
  removeGamesWatch,
  scanGamesWatchlist,
} from '../-games.api';
import { ConsoleLogo } from './console-logos';
import styles from './games-lists.module.css';

const KINDS = [
  { value: 'series', label: 'Series', icon: '🎮' },
  { value: 'developer', label: 'Developer', icon: '🛠️' },
  { value: 'publisher', label: 'Publisher', icon: '🏢' },
  { value: 'scene', label: 'Scene (hacks / translations)', icon: '🌐' },
  { value: 'dat_watch', label: 'DAT updates', icon: '📦' },
] as const;

const QUICK_WATCHES: Array<{ kind: string; target: string }> = [
  { kind: 'series', target: 'Chrono' },
  { kind: 'series', target: 'Final Fantasy' },
  { kind: 'series', target: 'Zelda' },
  { kind: 'series', target: 'Metroid' },
  { kind: 'series', target: 'Castlevania' },
  { kind: 'developer', target: 'Square' },
  { kind: 'developer', target: 'Capcom' },
  { kind: 'developer', target: 'Konami' },
];

function kindMeta(kind: string): { label: string; icon: string } {
  const hit = KINDS.find((k) => k.value === kind);
  return hit ? { label: hit.label, icon: hit.icon } : { label: kind, icon: '👁️' };
}

export function GamesWatchlistPage() {
  const queryClient = useQueryClient();
  const [kind, setKind] = useState('series');
  const [target, setTarget] = useState('');
  const [system, setSystem] = useState('');
  const [kindFilter, setKindFilter] = useState('all');
  const [filterText, setFilterText] = useState('');

  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const watchlist = useQuery({ queryKey: ['games', 'watchlist'], queryFn: fetchGamesWatchlist });

  const add = useMutation({
    mutationFn: (override?: { kind: string; target: string }) =>
      addGamesWatch({
        kind: override?.kind ?? kind,
        target: (override?.target ?? target).trim(),
        system: system || undefined,
        auto_wishlist: true,
      }),
    onSuccess: () => {
      setTarget('');
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.('Watch added — matching titles will auto-wishlist.', 'success');
    },
    onError: () => window.showToast?.('Could not add watch.', 'error'),
  });

  const remove = useMutation({
    mutationFn: (id: number) => removeGamesWatch(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.('Watch removed.', 'info');
    },
  });

  const scan = useMutation({
    mutationFn: () => scanGamesWatchlist(),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Scanned ${res.watches_checked} watch(es): ${res.matches_found} match(es), ${res.wishlisted_new} wishlisted.`,
        res.wishlisted_new > 0 ? 'success' : 'info',
      );
    },
  });

  const items = watchlist.data?.items ?? [];

  const filteredItems = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    return items.filter((item) => {
      if (kindFilter !== 'all' && item.kind !== kindFilter) return false;
      if (q && !item.target.toLowerCase().includes(q) && !item.kind.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [items, kindFilter, filterText]);

  const totalMatches = items.reduce((acc, it) => acc + (it.last_match_count || 0), 0);

  return (
    <PageFrame id="games-watchlist-page">
      <PageHeader
        title="Watchlist"
        subtitle={
          items.length > 0
            ? `${items.length} active watch${items.length === 1 ? '' : 'es'} · ${totalMatches} catalog match${totalMatches === 1 ? '' : 'es'} tracked`
            : 'Follow franchises, developers, publishers, fan translations, and DAT catalog updates'
        }
        actions={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Link to="/games/wishlist" style={{ textDecoration: 'none' }}>
              <Button variant="secondary">Open Wishlist</Button>
            </Link>
            <Button
              variant="primary"
              disabled={scan.isPending || items.length === 0}
              onClick={() => scan.mutate()}
            >
              {scan.isPending ? 'Scanning…' : 'Scan watches now'}
            </Button>
          </div>
        }
      />

      <div className={styles.page}>
        <section className={styles.addDeck}>
          <form
            className={styles.addDeckRow}
            onSubmit={(e) => {
              e.preventDefault();
              if (!target.trim()) return;
              add.mutate(undefined);
            }}
          >
            <select
              className={styles.select}
              value={kind}
              onChange={(event) => setKind(event.target.value)}
              aria-label="Watch kind"
            >
              {KINDS.map((k) => (
                <option key={k.value} value={k.value}>
                  {k.label}
                </option>
              ))}
            </select>
            <input
              className={styles.searchInput}
              type="text"
              value={target}
              onChange={(event) => setTarget(event.target.value)}
              placeholder="e.g. Chrono, Square, Final Fantasy, Metroid…"
              aria-label="Watch target"
            />
            <select
              className={styles.select}
              value={system}
              onChange={(event) => setSystem(event.target.value)}
              aria-label="Watch system"
            >
              <option value="">All systems</option>
              {(dashboard.data?.systems ?? []).map((entry) => (
                <option key={entry.code} value={entry.code}>
                  {entry.name}
                </option>
              ))}
            </select>
            <Button type="submit" variant="primary" disabled={!target.trim() || add.isPending}>
              {add.isPending ? 'Adding…' : '+ Watchlist'}
            </Button>
          </form>

          <div className={styles.quickChips}>
            <span>Quick watchlist:</span>
            {QUICK_WATCHES.map((q) => (
              <button
                key={`${q.kind}-${q.target}`}
                type="button"
                className={styles.quickChip}
                disabled={add.isPending}
                onClick={() => add.mutate(q)}
              >
                + {q.target}
              </button>
            ))}
          </div>
        </section>

        {items.length > 0 ? (
          <div className={styles.commandBar}>
            <div className={styles.pills} role="group" aria-label="Filter watches by kind">
              <button
                type="button"
                className={styles.pill}
                aria-pressed={kindFilter === 'all'}
                onClick={() => setKindFilter('all')}
              >
                All <span className={styles.pillCount}>{items.length}</span>
              </button>
              {KINDS.map((k) => {
                const count = items.filter((it) => it.kind === k.value).length;
                if (count === 0) return null;
                return (
                  <button
                    key={k.value}
                    type="button"
                    className={styles.pill}
                    aria-pressed={kindFilter === k.value}
                    onClick={() => setKindFilter(k.value)}
                  >
                    {k.label} <span className={styles.pillCount}>{count}</span>
                  </button>
                );
              })}
            </div>
            <input
              type="search"
              className={styles.searchInput}
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
              placeholder="Filter watches…"
              aria-label="Filter watches"
            />
          </div>
        ) : null}

        {watchlist.isPending ? (
          <Skeleton style={{ height: 150, borderRadius: 14 }} />
        ) : filteredItems.length === 0 ? (
          <div className={styles.empty}>
            <h2 className={styles.emptyTitle}>
              {items.length === 0 ? 'No watches configured yet' : 'No matching watches'}
            </h2>
            <p className={styles.emptySub}>
              {items.length === 0
                ? 'Follow a classic series, developer, or publisher above — whenever a DAT matches, missing games automatically join your Games Wishlist.'
                : 'Clear your filter above to see all watched entries.'}
            </p>
          </div>
        ) : (
          <ul className={styles.watchGrid}>
            {filteredItems.map((item) => {
              const meta = kindMeta(item.kind);
              return (
                <li key={item.id} className={styles.watchCard}>
                  <span className={styles.watchIcon} aria-hidden="true">
                    {item.system_code ? (
                      <ConsoleLogo code={item.system_code} size={28} />
                    ) : (
                      meta.icon
                    )}
                  </span>
                  <div className={styles.rowMain}>
                    <div className={styles.rowTitleLine}>
                      {item.kind === 'developer' || item.kind === 'publisher' ? (
                        <Link
                          to="/games/company/$name"
                          params={{ name: item.target }}
                          className={styles.rowTitle}
                          style={{ textDecoration: 'none' }}
                        >
                          {item.target} →
                        </Link>
                      ) : (
                        <span className={styles.rowTitle}>{item.target}</span>
                      )}
                      <Badge tone="neutral">{item.kind}</Badge>
                      {item.system_code ? (
                        <Badge tone="neutral">{item.system_code.toUpperCase()}</Badge>
                      ) : null}
                      <Badge tone={item.auto_wishlist ? 'success' : 'neutral'}>
                        {item.auto_wishlist ? 'Auto-wishlist' : 'Notify only'}
                      </Badge>
                    </div>
                    <p className={styles.rowMeta}>
                      Last matched: {item.last_match_count} catalog title(s)
                    </p>
                  </div>
                  <Button variant="ghost" onClick={() => remove.mutate(item.id)}>
                    Remove
                  </Button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </PageFrame>
  );
}
