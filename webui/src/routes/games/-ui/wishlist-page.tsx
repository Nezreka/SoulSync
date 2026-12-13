/**
 * The games wishlist: missing games, partial multi-disc sets, and upgrades
 * (verified dump over loose, CHD over ISO). Supports monitored/unmonitored,
 * region preference visibility, single-item search, and search-all.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';

import { PageFrame, PageHeader, PagePills } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import type { GamesWishlistItem } from '../-games.types';

import {
  fetchGamesDashboard,
  fetchGamesWishlist,
  removeGamesWishlistItem,
  searchAllGamesWishlist,
  searchGamesWishlistItem,
  updateGamesWishlistItem,
} from '../-games.api';
import { initialsFor, ownedLabel, ownedState } from '../-games.format';
import styles from './games.module.css';

type StatusFilter = 'all' | 'wanted' | 'downloading' | 'not_found' | 'fulfilled' | 'paused';

function statusTone(status: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (status === 'fulfilled') return 'success';
  if (status === 'downloading' || status === 'searching') return 'warning';
  if (status === 'not_found') return 'danger';
  return 'neutral';
}

function statusLabel(status: string): string {
  switch (status) {
    case 'wanted':
      return 'Wanted';
    case 'searching':
      return 'Searching';
    case 'downloading':
      return 'Downloading';
    case 'fulfilled':
      return 'Fulfilled';
    case 'not_found':
      return 'Not found';
    case 'paused':
      return 'Unmonitored';
    default:
      return status;
  }
}

function upgradeLabel(reason: string | null): string | null {
  if (reason === 'iso_to_chd') return 'Upgrade: ISO → CHD';
  if (reason === 'loose_to_verified') return 'Upgrade: Loose → Verified';
  return null;
}

function WishlistRow({ item }: { item: GamesWishlistItem }) {
  const queryClient = useQueryClient();

  const searchOne = useMutation({
    mutationFn: () => searchGamesWishlistItem(item.id),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.outcome === 'grabbed'
          ? `Queued download for ${item.game_name}.`
          : res.outcome === 'fulfilled'
            ? `${item.game_name} is already owned.`
            : res.reason || `No verified copy found for ${item.game_name}.`,
        res.outcome === 'grabbed' || res.outcome === 'fulfilled' ? 'success' : 'info',
      );
    },
    onError: () => {
      window.showToast?.(`Could not search for ${item.game_name}.`, 'error');
    },
  });

  const toggleMonitored = useMutation({
    mutationFn: () => updateGamesWishlistItem(item.id, { monitored: !item.monitored }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
    },
    onError: () => {
      window.showToast?.('Could not update monitoring.', 'error');
    },
  });

  const remove = useMutation({
    mutationFn: () => removeGamesWishlistItem(item.id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(`Removed ${item.game_name} from wishlist.`, 'success');
    },
    onError: () => {
      window.showToast?.('Could not remove wishlist entry.', 'error');
    },
  });

  const owned = ownedState(item);
  const upgrade = upgradeLabel(item.upgrade_reason);

  return (
    <li className={styles.wishlistRow}>
      <div className={styles.wishlistThumb}>
        {item.boxart_url ? (
          <img src={appURL(item.boxart_url)} alt="" loading="lazy" />
        ) : (
          <div className={styles.cardPlaceholder}>{initialsFor(item.game_name)}</div>
        )}
      </div>
      <div className={styles.wishlistBody}>
        <div className={styles.wishlistTitleRow}>
          <Link
            className={styles.recentGame}
            to="/games/$system/$titleId"
            params={{ system: item.system, titleId: String(item.game_id) }}
          >
            {item.game_name}
          </Link>
          <Badge tone={statusTone(item.status)}>{statusLabel(item.status)}</Badge>
          {owned !== 'missing' ? (
            <Badge tone={owned === 'owned' ? 'success' : 'warning'}>{ownedLabel(item)}</Badge>
          ) : null}
          {upgrade ? <Badge tone="warning">{upgrade}</Badge> : null}
        </div>
        <p className={styles.wishlistMeta}>
          {item.system.toUpperCase()}
          {item.region ? ` · ${item.region}` : ''}
          {item.effective_regions.length
            ? ` · Region order: ${item.effective_regions.join(' → ')}`
            : ''}
        </p>
        {item.last_result ? <p className={styles.wishlistResult}>{item.last_result}</p> : null}
      </div>
      <div className={styles.wishlistActions}>
        <button
          className={styles.buttonPlain}
          type="button"
          disabled={searchOne.isPending || item.active_download}
          onClick={() => searchOne.mutate()}
        >
          {searchOne.isPending ? 'Searching…' : item.active_download ? 'Downloading' : 'Search now'}
        </button>
        <button
          className={styles.buttonPlain}
          type="button"
          disabled={toggleMonitored.isPending}
          onClick={() => toggleMonitored.mutate()}
        >
          {item.monitored ? 'Monitored' : 'Paused'}
        </button>
        <button
          className={styles.buttonPlain}
          type="button"
          disabled={remove.isPending}
          onClick={() => remove.mutate()}
        >
          Remove
        </button>
      </div>
    </li>
  );
}

export function GamesWishlistPage() {
  const queryClient = useQueryClient();
  const [system, setSystem] = useState('');
  const [status, setStatus] = useState<StatusFilter>('all');

  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const wishlist = useQuery({
    queryKey: ['games', 'wishlist', { system, status }],
    queryFn: () =>
      fetchGamesWishlist({
        system: system || undefined,
        status: status === 'all' ? undefined : status,
      }),
  });

  const searchAll = useMutation({
    mutationFn: () => searchAllGamesWishlist(system || undefined),
    onSuccess: (summary) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Searched ${summary.checked} wishlisted game(s): ${summary.grabbed} grabbed, ${summary.not_found} not found.`,
        summary.grabbed > 0 ? 'success' : 'info',
      );
    },
    onError: () => {
      window.showToast?.('Wishlist search could not run.', 'error');
    },
  });

  const items = wishlist.data?.items ?? [];
  const counts = wishlist.data?.counts;

  return (
    <PageFrame>
      <PageHeader
        title="Wishlist"
        subtitle={
          counts
            ? `${counts.wanted + counts.not_found} wanted · ${counts.downloading} downloading · ${counts.fulfilled} fulfilled`
            : undefined
        }
        actions={
          <div className={styles.actionRow}>
            <Link className={styles.buttonPlain} to="/active-downloads" search={{ media: 'games' }}>
              Downloads
            </Link>
            <button
              className={styles.button}
              type="button"
              disabled={searchAll.isPending || !items.length}
              onClick={() => searchAll.mutate()}
            >
              {searchAll.isPending ? 'Searching…' : 'Search all missing'}
            </button>
          </div>
        }
      />
      <div className={styles.page}>
        <div className={styles.controls}>
          <select
            className={styles.select}
            value={system}
            onChange={(event) => setSystem(event.target.value)}
            aria-label="Wishlist system"
          >
            <option value="">All systems</option>
            {(dashboard.data?.systems ?? []).map((entry) => (
              <option key={entry.code} value={entry.code}>
                {entry.name}
              </option>
            ))}
          </select>
          <PagePills<StatusFilter>
            ariaLabel="Wishlist status"
            kind="filters"
            value={status}
            onChange={setStatus}
            pills={[
              { id: 'all', label: 'All' },
              { id: 'wanted', label: 'Wanted' },
              { id: 'downloading', label: 'Downloading' },
              { id: 'not_found', label: 'Not found' },
              { id: 'fulfilled', label: 'Fulfilled' },
              { id: 'paused', label: 'Unmonitored' },
            ]}
          />
        </div>

        {wishlist.isPending ? (
          <Skeleton style={{ height: 180, borderRadius: 14 }} />
        ) : items.length === 0 ? (
          <p className={styles.empty}>
            No games on the wishlist match these filters.{' '}
            <Link to="/games/library">Browse the catalog</Link> to wishlist missing titles.
          </p>
        ) : (
          <ul className={styles.wishlistList}>
            {items.map((item) => (
              <WishlistRow key={item.id} item={item} />
            ))}
          </ul>
        )}
      </div>
    </PageFrame>
  );
}
