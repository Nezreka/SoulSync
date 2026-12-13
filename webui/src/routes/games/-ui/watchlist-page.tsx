/**
 * Games Watchlist (§4): follow series, developers, publishers, scene
 * translations/hacks, and DAT updates so matching missing titles wishlist
 * themselves automatically.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';

import {
  addGamesWatch,
  fetchGamesDashboard,
  fetchGamesWatchlist,
  removeGamesWatch,
  scanGamesWatchlist,
} from '../-games.api';
import styles from './games.module.css';

const KINDS = [
  { value: 'series', label: 'Series' },
  { value: 'developer', label: 'Developer' },
  { value: 'publisher', label: 'Publisher' },
  { value: 'scene', label: 'Scene (hacks / translations)' },
  { value: 'dat_watch', label: 'DAT updates' },
] as const;

export function GamesWatchlistPage() {
  const queryClient = useQueryClient();
  const [kind, setKind] = useState('series');
  const [target, setTarget] = useState('');
  const [system, setSystem] = useState('');

  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const watchlist = useQuery({ queryKey: ['games', 'watchlist'], queryFn: fetchGamesWatchlist });

  const add = useMutation({
    mutationFn: () =>
      addGamesWatch({
        kind,
        target: target.trim(),
        system: system || undefined,
        auto_wishlist: true,
      }),
    onSuccess: () => {
      setTarget('');
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.('Watch added.', 'success');
    },
    onError: () => window.showToast?.('Could not add watch.', 'error'),
  });

  const remove = useMutation({
    mutationFn: (id: number) => removeGamesWatch(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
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

  return (
    <PageFrame>
      <PageHeader
        title="Watchlist"
        subtitle="Follow series, studios, scene translations/hacks, and newly surfaced DAT dumps"
        actions={
          <button
            className={styles.button}
            type="button"
            disabled={scan.isPending || items.length === 0}
            onClick={() => scan.mutate()}
          >
            {scan.isPending ? 'Scanning…' : 'Scan watches now'}
          </button>
        }
      />
      <div className={styles.page}>
        <section className={styles.fieldGroup}>
          <h3 className={styles.fieldGroupTitle}>Add watch</h3>
          <div className={styles.controls}>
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
              placeholder="e.g. Chrono, Square, Final Fantasy"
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
            <button
              className={styles.button}
              type="button"
              disabled={!target.trim() || add.isPending}
              onClick={() => add.mutate()}
            >
              {add.isPending ? 'Adding…' : 'Follow'}
            </button>
          </div>
        </section>

        {watchlist.isPending ? (
          <Skeleton style={{ height: 140, borderRadius: 14 }} />
        ) : items.length === 0 ? (
          <p className={styles.empty}>No watches configured yet.</p>
        ) : (
          <ul className={styles.wishlistList}>
            {items.map((item) => (
              <li key={item.id} className={styles.wishlistRow}>
                <div className={styles.wishlistBody}>
                  <div className={styles.wishlistTitleRow}>
                    <span className={styles.recentGame}>{item.target}</span>
                    <Badge tone="neutral">{item.kind}</Badge>
                    {item.system_code ? (
                      <Badge tone="neutral">{item.system_code.toUpperCase()}</Badge>
                    ) : null}
                    <Badge tone={item.auto_wishlist ? 'success' : 'neutral'}>
                      {item.auto_wishlist ? 'Auto-wishlist' : 'Notify only'}
                    </Badge>
                  </div>
                  <p className={styles.wishlistMeta}>
                    Last matched: {item.last_match_count} catalog title(s)
                  </p>
                </div>
                <button
                  className={styles.buttonPlain}
                  type="button"
                  onClick={() => remove.mutate(item.id)}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </PageFrame>
  );
}
