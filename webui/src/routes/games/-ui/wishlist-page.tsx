/**
 * Games Wishlist (/games/wishlist).
 *
 * Parity with Music & Video Wishlist:
 *   - PageHeader with Search all monitored + Add games CTA
 *   - Interactive KPI stat strip (Wanted, Downloading, Not Found, Fulfilled, Monitored)
 *   - Command bar: status filter pills with counts, live text search, system filter,
 *     and List / Poster Grid switcher
 *   - Rich cards/rows with boxart, console logo, status & upgrade badges, region order,
 *     Search now, Monitored/Paused toggle, and Remove
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useMemo, useState } from 'react';

import { Button } from '@/components/form/form';
import { PageFrame, PageHeader } from '@/components/page-header';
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
import { ConsoleLogo } from './console-logos';
import styles from './games-lists.module.css';

type StatusFilter = 'all' | 'wanted' | 'downloading' | 'not_found' | 'fulfilled' | 'paused';
type LayoutMode = 'list' | 'grid';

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

function WishlistItemActions({ item }: { item: GamesWishlistItem }) {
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

  return (
    <>
      <Button
        variant="secondary"
        disabled={searchOne.isPending || item.active_download}
        onClick={() => searchOne.mutate()}
      >
        {searchOne.isPending ? 'Searching…' : item.active_download ? 'Downloading' : 'Search now'}
      </Button>
      <Button
        variant="ghost"
        disabled={toggleMonitored.isPending}
        onClick={() => toggleMonitored.mutate()}
      >
        {item.monitored ? 'Monitored' : 'Paused'}
      </Button>
      <Button variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate()}>
        Remove
      </Button>
    </>
  );
}

function WishlistRow({ item }: { item: GamesWishlistItem }) {
  const owned = ownedState(item);
  const upgrade = upgradeLabel(item.upgrade_reason);

  return (
    <li className={styles.row}>
      <Link
        className={styles.thumb}
        to="/games/$system/$titleId"
        params={{ system: item.system, titleId: String(item.game_id) }}
      >
        {item.boxart_url ? (
          <img src={appURL(item.boxart_url)} alt="" loading="lazy" />
        ) : (
          <ConsoleLogo code={item.system} size={28} />
        )}
      </Link>
      <div className={styles.rowMain}>
        <div className={styles.rowTitleLine}>
          <Link
            className={styles.rowTitle}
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
        <p className={styles.rowMeta}>
          {item.system_name || item.system.toUpperCase()}
          {item.region ? ` · ${item.region}` : ''}
          {item.effective_regions.length
            ? ` · Region order: ${item.effective_regions.join(' → ')}`
            : ''}
        </p>
        {item.last_result ? <p className={styles.rowNote}>{item.last_result}</p> : null}
      </div>
      <div className={styles.rowActions}>
        <WishlistItemActions item={item} />
      </div>
    </li>
  );
}

function WishlistPosterCard({ item }: { item: GamesWishlistItem }) {
  const upgrade = upgradeLabel(item.upgrade_reason);

  return (
    <div className={styles.posterCard}>
      <Link
        className={styles.posterArt}
        to="/games/$system/$titleId"
        params={{ system: item.system, titleId: String(item.game_id) }}
      >
        {item.boxart_url ? (
          <img src={appURL(item.boxart_url)} alt="" loading="lazy" />
        ) : (
          <div className={styles.posterPh}>
            <ConsoleLogo code={item.system} size={42} />
            <span style={{ fontSize: 13 }}>{initialsFor(item.game_name)}</span>
          </div>
        )}
        <div className={styles.posterTop}>
          <Badge tone={statusTone(item.status)}>{statusLabel(item.status)}</Badge>
          <Badge tone="neutral">{item.system.toUpperCase()}</Badge>
        </div>
      </Link>
      <Link
        className={styles.posterTitle}
        to="/games/$system/$titleId"
        params={{ system: item.system, titleId: String(item.game_id) }}
      >
        {item.game_name}
      </Link>
      <span className={styles.posterMeta}>
        {[item.region, upgrade].filter(Boolean).join(' · ') || item.system_name}
      </span>
      <div className={styles.posterActions}>
        <WishlistItemActions item={item} />
      </div>
    </div>
  );
}

export function GamesWishlistPage() {
  const queryClient = useQueryClient();
  const [system, setSystem] = useState('');
  const [status, setStatus] = useState<StatusFilter>('all');
  const [queryText, setQueryText] = useState('');
  const [layout, setLayout] = useState<LayoutMode>('list');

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

  const filteredItems = useMemo(() => {
    const q = queryText.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (it) =>
        it.game_name.toLowerCase().includes(q) ||
        it.system.toLowerCase().includes(q) ||
        (it.system_name || '').toLowerCase().includes(q),
    );
  }, [items, queryText]);

  const statusTabs: Array<{ value: StatusFilter; label: string; count?: number }> = [
    { value: 'all', label: 'All', count: counts?.total },
    { value: 'wanted', label: 'Wanted', count: counts?.wanted },
    { value: 'downloading', label: 'Downloading', count: counts?.downloading },
    { value: 'not_found', label: 'Not found', count: counts?.not_found },
    { value: 'fulfilled', label: 'Fulfilled', count: counts?.fulfilled },
    { value: 'paused', label: 'Paused', count: counts?.paused },
  ];

  return (
    <PageFrame id="games-wishlist-page">
      <PageHeader
        title="Wishlist"
        subtitle={
          counts
            ? `${counts.monitored} monitored · ${counts.wanted} wanted · ${counts.downloading} downloading · every grab is DAT hash-verified`
            : 'Monitored titles waiting for DAT-verified ROM grabs and lossless CHD upgrades'
        }
        actions={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Link to="/games/search" style={{ textDecoration: 'none' }}>
              <Button variant="secondary">+ Add games</Button>
            </Link>
            <Button
              variant="primary"
              disabled={searchAll.isPending || !counts?.monitored}
              onClick={() => searchAll.mutate()}
            >
              {searchAll.isPending ? 'Searching…' : 'Search all missing'}
            </Button>
          </div>
        }
      />

      <div className={styles.page}>
        {counts ? (
          <div className={styles.statsGrid}>
            <button
              type="button"
              className={`${styles.statTile}${status === 'wanted' ? ` ${styles.statTileActive}` : ''}`}
              onClick={() => setStatus(status === 'wanted' ? 'all' : 'wanted')}
            >
              <span className={styles.statNum}>{counts.wanted}</span>
              <span className={styles.statLabel}>Wanted</span>
            </button>
            <button
              type="button"
              className={`${styles.statTile}${status === 'downloading' ? ` ${styles.statTileActive}` : ''}`}
              onClick={() => setStatus(status === 'downloading' ? 'all' : 'downloading')}
            >
              <span className={styles.statNum}>{counts.downloading}</span>
              <span className={styles.statLabel}>Downloading</span>
            </button>
            <button
              type="button"
              className={`${styles.statTile}${status === 'not_found' ? ` ${styles.statTileActive}` : ''}`}
              onClick={() => setStatus(status === 'not_found' ? 'all' : 'not_found')}
            >
              <span className={styles.statNum}>{counts.not_found}</span>
              <span className={styles.statLabel}>Not found</span>
            </button>
            <button
              type="button"
              className={`${styles.statTile}${status === 'fulfilled' ? ` ${styles.statTileActive}` : ''}`}
              onClick={() => setStatus(status === 'fulfilled' ? 'all' : 'fulfilled')}
            >
              <span className={styles.statNum}>{counts.fulfilled}</span>
              <span className={styles.statLabel}>Fulfilled</span>
            </button>
          </div>
        ) : null}

        <div className={styles.commandBar}>
          <div className={styles.pills} role="group" aria-label="Filter wishlist by status">
            {statusTabs.map((tab) => (
              <button
                key={tab.value}
                type="button"
                className={styles.pill}
                aria-pressed={status === tab.value}
                onClick={() => setStatus(tab.value)}
              >
                {tab.label}
                {typeof tab.count === 'number' ? (
                  <span className={styles.pillCount}>{tab.count}</span>
                ) : null}
              </button>
            ))}
          </div>

          <div className={styles.controls}>
            <input
              type="search"
              className={styles.searchInput}
              value={queryText}
              onChange={(e) => setQueryText(e.target.value)}
              placeholder="Filter wishlist…"
              aria-label="Filter wishlist"
            />
            <select
              className={styles.select}
              value={system}
              onChange={(e) => setSystem(e.target.value)}
              aria-label="System"
            >
              <option value="">All systems</option>
              {(dashboard.data?.systems ?? []).map((entry) => (
                <option key={entry.code} value={entry.code}>
                  {entry.name}
                </option>
              ))}
            </select>
            <div className={styles.viewSwitch} role="group" aria-label="Wishlist layout">
              <button
                type="button"
                className={styles.viewBtn}
                aria-pressed={layout === 'list'}
                onClick={() => setLayout('list')}
              >
                List
              </button>
              <button
                type="button"
                className={styles.viewBtn}
                aria-pressed={layout === 'grid'}
                onClick={() => setLayout('grid')}
              >
                Posters
              </button>
            </div>
          </div>
        </div>

        {wishlist.isPending ? (
          <Skeleton style={{ height: 180, borderRadius: 14 }} />
        ) : filteredItems.length === 0 ? (
          <div className={styles.empty}>
            <h2 className={styles.emptyTitle}>
              {items.length === 0 ? 'Your Games Wishlist is empty' : 'No matching wishlist items'}
            </h2>
            <p className={styles.emptySub}>
              {items.length === 0
                ? 'Browse or search for games and add missing titles here — SoulSync will hunt for DAT-verified copies across Prowlarr and Soulseek.'
                : 'Clear your search filter or switch status tabs to see the rest of your wishlist.'}
            </p>
            {items.length === 0 ? (
              <div style={{ marginTop: 8 }}>
                <Link to="/games/search" style={{ textDecoration: 'none' }}>
                  <Button variant="primary">Browse &amp; Search Games</Button>
                </Link>
              </div>
            ) : null}
          </div>
        ) : layout === 'grid' ? (
          <div className={styles.posterGrid}>
            {filteredItems.map((item) => (
              <WishlistPosterCard key={item.id} item={item} />
            ))}
          </div>
        ) : (
          <ul className={styles.list}>
            {filteredItems.map((item) => (
              <WishlistRow key={item.id} item={item} />
            ))}
          </ul>
        )}
      </div>
    </PageFrame>
  );
}
