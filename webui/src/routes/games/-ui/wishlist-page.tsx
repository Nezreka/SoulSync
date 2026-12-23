/**
 * Games Wishlist (/games/wishlist).
 *
 * Flagship parity with SoulSync's Music & Video Nebula Wishlist:
 *   - Hero header with inline interactive KPI stats, + Add games, Tools menu
 *     (Export CSV/JSON, Clean up fulfilled, Clear wishlist), and Search all missing CTA
 *   - Amber triage alert banner whenever titles are stuck / not found
 *   - Sticky command bar: Not-found chip, status filter pills with counts, live search,
 *     console filter, sort selector, and Posters / List view switcher
 *   - Status-grouped Nebula zones (Downloading, Needs attention, Upgrades, Waiting,
 *     Paused, Fulfilled) with per-zone bulk actions
 *   - Slide-over Inspector Side Sheet on click: blurred boxart backdrop, stuck callout,
 *     Search now, Choose release (shared GameGetModal), Pause/Resume, Remove, and
 *     live inline Region Preference & Upgrade Policy editors
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useEffect, useMemo, useState } from 'react';

import { Button } from '@/components/form/form';
import { PageFrame } from '@/components/page-header';
import { Badge, Notice, Skeleton } from '@/components/primitives';
import { usePermMode } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';
import { ActionMenu } from '@/routes/artist-detail/-ui/action-menu';

import type { GamesWishlistItem } from '../-games.types';

import {
  cleanupGamesWishlist,
  clearGamesWishlist,
  fetchGamesDashboard,
  fetchGamesWishlist,
  removeGamesWishlistItem,
  searchAllGamesWishlist,
  searchGamesWishlistItem,
  updateGamesWishlistItem,
} from '../-games.api';
import { initialsFor, ownedLabel, ownedState } from '../-games.format';
import { askFirst } from './ask-first';
import { ConsoleLogo } from './console-logos';
import { CoverImg } from './cover-img';
import { GameGetModal, type GameGetTarget } from './game-get-modal';
import styles from './games-lists.module.css';

type StatusFilter = 'all' | 'wanted' | 'downloading' | 'not_found' | 'fulfilled' | 'paused';
type LayoutMode = 'grid' | 'list';
type SortMode = 'added' | 'title' | 'system' | 'status';

type ZoneKind = 'downloading' | 'not_found' | 'upgrade' | 'wanted' | 'paused' | 'fulfilled';

const REGION_OPTIONS: Array<{ value: string; label: string }> = [
  { value: '', label: 'Use Games default order' },
  { value: 'USA, World, Europe, Japan', label: 'USA → World → Europe → Japan' },
  { value: 'Europe, World, USA, Japan', label: 'Europe → World → USA → Japan' },
  { value: 'Japan, World, USA, Europe', label: 'Japan → World → USA → Europe' },
  { value: 'USA', label: 'USA only' },
  { value: 'Europe', label: 'Europe only' },
  { value: 'Japan', label: 'Japan only' },
];

const UPGRADE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'verified_and_chd', label: 'Verified DAT dump + CHD (Recommended)' },
  { value: 'verified_only', label: 'Verified DAT dump only' },
  { value: 'none', label: 'Do not upgrade existing copies' },
];

function resolveArt(url: string | null | undefined): string | null {
  if (!url) return null;
  if (/^https?:\/\//i.test(url)) return url;
  return appURL(url);
}

function titleRouteId(item: GamesWishlistItem): string {
  if (item.roms_total === 0 && item.igdb_id) {
    return `igdb-${item.igdb_id}`;
  }
  return String(item.game_id);
}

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
      return 'Paused';
    default:
      return status;
  }
}

function upgradeLabel(reason: string | null): string | null {
  if (reason === 'iso_to_chd') return 'Upgrade: ISO → CHD';
  if (reason === 'loose_to_verified') return 'Upgrade: Loose → Verified';
  return null;
}

function zoneForItem(item: GamesWishlistItem): ZoneKind {
  if (item.status === 'downloading' || item.status === 'searching' || item.active_download) {
    return 'downloading';
  }
  if (item.status === 'not_found') return 'not_found';
  if (item.status === 'fulfilled') return 'fulfilled';
  if (item.status === 'paused' || !item.monitored) return 'paused';
  if (item.upgrade_reason) return 'upgrade';
  return 'wanted';
}

const ZONE_META: Record<ZoneKind, { title: string; sub: string; tone?: 'warn' | 'live' | 'ok' }> = {
  downloading: {
    title: 'Downloading now',
    sub: 'Active grabs waiting for DAT hash verification',
    tone: 'live',
  },
  not_found: {
    title: 'Needs attention',
    sub: 'No verified match yet — inspect or pick a release manually',
    tone: 'warn',
  },
  upgrade: {
    title: 'Upgrades queued',
    sub: 'Watching for verified DAT dumps or lossless CHD',
  },
  wanted: {
    title: 'Waiting to grab',
    sub: 'Monitored by the Auto-Process Games Wishlist automation',
  },
  paused: {
    title: 'Paused',
    sub: 'Unmonitored — skipped during automatic searches',
  },
  fulfilled: {
    title: 'Fulfilled',
    sub: 'Verified and filed in your library',
    tone: 'ok',
  },
};

const ZONE_ORDER: ZoneKind[] = [
  'downloading',
  'not_found',
  'upgrade',
  'wanted',
  'paused',
  'fulfilled',
];

function downloadBlob(filename: string, mime: string, text: string) {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function toGetTarget(item: GamesWishlistItem, startDownload = true): GameGetTarget {
  return {
    title: item.game_name,
    system: item.system,
    systemLabel: item.system_name,
    titleId: titleRouteId(item),
    catalogGameId: item.game_id,
    igdbId: item.igdb_id ?? null,
    coverUrl: item.boxart_url,
    releaseYear: item.release_date ? item.release_date.slice(0, 4) : null,
    developer: item.developer ?? null,
    rating: item.rating ?? null,
    owned: item.owned,
    romsOwned: item.roms_owned,
    romsTotal: item.roms_total,
    wishlisted: true,
    wishlistId: item.id,
    startDownload,
  };
}

function WishlistInspectorSheet({
  item,
  onClose,
  onSearchOne,
  searching,
  onPickRelease,
  onToggleMonitored,
  onUpdatePlan,
  onRemove,
}: {
  item: GamesWishlistItem;
  onClose: () => void;
  onSearchOne: (item: GamesWishlistItem) => void;
  searching: boolean;
  /** absent for someone who has to ask for games: the server picks theirs */
  onPickRelease?: (item: GamesWishlistItem) => void;
  onToggleMonitored: (item: GamesWishlistItem) => void;
  onUpdatePlan: (
    item: GamesWishlistItem,
    patch: { region_preference?: string; upgrade_policy?: string },
  ) => void;
  onRemove: (item: GamesWishlistItem) => void;
}) {
  const art = resolveArt(item.boxart_url);
  const owned = ownedState(item);
  const upgrade = upgradeLabel(item.upgrade_reason);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <>
      <div className={styles.sheetScrim} aria-hidden="true" onClick={onClose} />
      <aside className={styles.sheet} aria-label={`${item.game_name} on the wishlist`}>
        {art ? (
          <div className={styles.sheetBackdrop} aria-hidden="true">
            <img src={art} alt="" />
          </div>
        ) : null}

        <button
          type="button"
          className={styles.sheetClose}
          aria-label="Close wishlist inspector"
          title="Close"
          onClick={onClose}
        >
          ✕
        </button>

        <div className={styles.sheetHead}>
          <div className={styles.sheetCover}>
            <CoverImg src={art} alt="" fallback={<ConsoleLogo code={item.system} size={34} />} />
          </div>
          <div className={styles.sheetHeadText}>
            <h2 className={styles.sheetTitle}>
              <Link
                className={styles.sheetTitleLink}
                to="/games/$system/$titleId"
                params={{ system: item.system, titleId: titleRouteId(item) }}
              >
                {item.game_name}
              </Link>
            </h2>
            <div className={styles.sheetBadges}>
              <Badge tone={statusTone(item.status)}>{statusLabel(item.status)}</Badge>
              <Badge tone="neutral">{item.system_name || item.system.toUpperCase()}</Badge>
              {owned !== 'missing' ? (
                <Badge tone={owned === 'owned' ? 'success' : 'warning'}>{ownedLabel(item)}</Badge>
              ) : null}
              {upgrade ? <Badge tone="warning">{upgrade}</Badge> : null}
            </div>
            {item.developer || item.release_date ? (
              <div className={styles.sheetMetaLine}>
                {[item.developer, item.release_date?.slice(0, 4)].filter(Boolean).join(' · ')}
              </div>
            ) : null}
          </div>
        </div>

        {item.status === 'not_found' ? (
          <div className={styles.sheetCallout} role="note">
            <span className={styles.sheetCalloutIcon} aria-hidden="true">
              !
            </span>
            <div>
              <div className={styles.sheetCalloutTitle}>No verified dump grabbed yet</div>
              <p className={styles.sheetCalloutText}>
                {item.last_result ||
                  'Last search found no matching release across Prowlarr and Soulseek. Try Choose release to inspect indexers manually or widen region order below.'}
              </p>
            </div>
          </div>
        ) : null}

        <div className={styles.sheetActions}>
          <Button
            variant="primary"
            disabled={searching || item.active_download}
            onClick={() => onSearchOne(item)}
          >
            {searching ? 'Searching…' : item.active_download ? 'Downloading' : 'Search now'}
          </Button>
          {onPickRelease ? (
            <Button variant="secondary" onClick={() => onPickRelease(item)}>
              Choose release
            </Button>
          ) : null}
          <Link
            to="/games/$system/$titleId"
            params={{ system: item.system, titleId: titleRouteId(item) }}
            style={{ textDecoration: 'none' }}
          >
            <Button variant="ghost">Open page</Button>
          </Link>
        </div>

        <div className={styles.sheetSection}>
          <h3 className={styles.sheetSectionTitle}>Acquisition rules</h3>
          <label className={styles.sheetField}>
            Region preference
            <select
              className={styles.sheetSelect}
              value={item.region_preference ?? ''}
              onChange={(e) => onUpdatePlan(item, { region_preference: e.target.value })}
            >
              {REGION_OPTIONS.map((opt) => (
                <option key={opt.value || 'default'} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <label className={styles.sheetField}>
            Upgrade policy
            <select
              className={styles.sheetSelect}
              value={item.upgrade_policy || 'verified_and_chd'}
              onChange={(e) => onUpdatePlan(item, { upgrade_policy: e.target.value })}
            >
              {UPGRADE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', paddingTop: 4 }}>
            <Button size="sm" variant="secondary" onClick={() => onToggleMonitored(item)}>
              {item.monitored ? 'Pause monitoring' : 'Resume monitoring'}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => onRemove(item)}>
              Remove from wishlist
            </Button>
          </div>
        </div>

        <div className={styles.sheetSection}>
          <h3 className={styles.sheetSectionTitle}>Details</h3>
          <dl className={styles.sheetKv}>
            <dt>Console</dt>
            <dd>{item.system_name || item.system.toUpperCase()}</dd>
            <dt>Region order</dt>
            <dd>
              {item.effective_regions.length ? item.effective_regions.join(' → ') : 'Default'}
            </dd>
            <dt>Added</dt>
            <dd>{item.added_at ? new Date(item.added_at).toLocaleDateString() : '—'}</dd>
            <dt>Last searched</dt>
            <dd>
              {item.last_searched_at ? new Date(item.last_searched_at).toLocaleString() : 'Never'}
            </dd>
            {item.last_result ? (
              <>
                <dt>Last result</dt>
                <dd>{item.last_result}</dd>
              </>
            ) : null}
          </dl>
        </div>
      </aside>
    </>
  );
}

export function GamesWishlistPage() {
  const picksReleases = usePermMode('games') === 'download';
  const queryClient = useQueryClient();
  const [system, setSystem] = useState('');
  const [status, setStatus] = useState<StatusFilter>('all');
  const [queryText, setQueryText] = useState('');
  const [sort, setSort] = useState<SortMode>('added');
  const [layout, setLayout] = useState<LayoutMode>('grid');
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [searchingId, setSearchingId] = useState<number | null>(null);
  const [getTarget, setGetTarget] = useState<GameGetTarget | null>(null);
  const [sweeping, setSweeping] = useState(false);

  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const wishlist = useQuery({
    queryKey: ['games', 'wishlist', { system, status }],
    queryFn: () =>
      fetchGamesWishlist({
        system: system || undefined,
        status: status === 'all' ? undefined : status,
      }),
    // searches and downloads go on without this page: show how they end
    refetchInterval: (query) =>
      sweeping || query.state.data?.items.some((i) => i.active_download) ? 10_000 : 60_000,
  });

  const searchOne = useMutation({
    mutationFn: (item: GamesWishlistItem) => {
      setSearchingId(item.id);
      return searchGamesWishlistItem(item.id);
    },
    onSuccess: (res, item) => {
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
    onError: (_err, item) => {
      window.showToast?.(`Could not search for ${item.game_name}.`, 'error');
    },
    onSettled: () => setSearchingId(null),
  });

  const searchAll = useMutation({
    mutationFn: () => searchAllGamesWishlist(system || undefined),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      if (res.paused) {
        window.showToast?.(res.paused, 'info');
        return;
      }
      setSweeping(true);
      window.setTimeout(() => setSweeping(false), 5 * 60_000);
      window.showToast?.(
        res.busy
          ? 'A search of your wishlist is already running.'
          : 'Searching for every missing game. What it finds shows up here.',
        'info',
      );
    },
    onError: (err) =>
      window.showToast?.(
        err instanceof Error ? err.message : 'Wishlist search could not run.',
        'error',
      ),
  });

  const updateItem = useMutation({
    mutationFn: ({
      id,
      patch,
    }: {
      id: number;
      patch: { monitored?: boolean; region_preference?: string; upgrade_policy?: string };
    }) => updateGamesWishlistItem(id, patch),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('Wishlist preferences saved.', 'success');
    },
    onError: () => window.showToast?.('Could not update wishlist item.', 'error'),
  });

  const removeItem = useMutation({
    mutationFn: (item: GamesWishlistItem) => removeGamesWishlistItem(item.id),
    onSuccess: (_res, item) => {
      if (selectedId === item.id) setSelectedId(null);
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(`Removed ${item.game_name} from wishlist.`, 'info');
    },
    onError: () => window.showToast?.('Could not remove wishlist entry.', 'error'),
  });

  const cleanup = useMutation({
    mutationFn: () => cleanupGamesWishlist({ system: system || undefined }),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Cleaned up ${res.removed_owned + res.removed_stale} wishlist entr${res.removed_owned + res.removed_stale === 1 ? 'y' : 'ies'}.`,
        'success',
      );
    },
    onError: () => window.showToast?.('Could not clean up wishlist.', 'error'),
  });

  const clearAll = useMutation({
    mutationFn: () => clearGamesWishlist(system || undefined),
    onSuccess: (res) => {
      setSelectedId(null);
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Cleared ${res.removed} wishlist entr${res.removed === 1 ? 'y' : 'ies'}.`,
        'info',
      );
    },
    onError: () => window.showToast?.('Could not clear wishlist.', 'error'),
  });

  const items = useMemo(() => wishlist.data?.items ?? [], [wishlist.data?.items]);
  const counts = wishlist.data?.counts;

  const systemOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of dashboard.data?.systems ?? []) {
      map.set(s.code, s.name);
    }
    for (const it of items) {
      if (!map.has(it.system)) map.set(it.system, it.system_name || it.system.toUpperCase());
    }
    return Array.from(map.entries()).sort((a, b) => a[1].localeCompare(b[1]));
  }, [dashboard.data?.systems, items]);

  const filteredItems = useMemo(() => {
    const q = queryText.trim().toLowerCase();
    const list = q
      ? items.filter(
          (it) =>
            it.game_name.toLowerCase().includes(q) ||
            it.system.toLowerCase().includes(q) ||
            (it.system_name || '').toLowerCase().includes(q) ||
            (it.developer || '').toLowerCase().includes(q),
        )
      : [...items];

    list.sort((a, b) => {
      if (sort === 'title') return a.game_name.localeCompare(b.game_name);
      if (sort === 'system') {
        const cmp = (a.system_name || a.system).localeCompare(b.system_name || b.system);
        return cmp !== 0 ? cmp : a.game_name.localeCompare(b.game_name);
      }
      if (sort === 'status') {
        return ZONE_ORDER.indexOf(zoneForItem(a)) - ZONE_ORDER.indexOf(zoneForItem(b));
      }
      return (b.added_at || '').localeCompare(a.added_at || '');
    });
    return list;
  }, [items, queryText, sort]);

  const zones = useMemo(() => {
    const grouped = new Map<ZoneKind, GamesWishlistItem[]>();
    for (const it of filteredItems) {
      const z = zoneForItem(it);
      const arr = grouped.get(z) ?? [];
      arr.push(it);
      grouped.set(z, arr);
    }
    return ZONE_ORDER.filter((z) => (grouped.get(z)?.length ?? 0) > 0).map((z) => ({
      kind: z,
      meta: ZONE_META[z],
      items: grouped.get(z) ?? [],
    }));
  }, [filteredItems]);

  const selectedItem = useMemo(
    () => items.find((it) => it.id === selectedId) ?? null,
    [items, selectedId],
  );

  const exportWishlist = (format: 'json' | 'csv') => {
    if (format === 'json') {
      downloadBlob(
        'soulsync-games-wishlist.json',
        'application/json',
        JSON.stringify(filteredItems, null, 2),
      );
      return;
    }
    const header = ['Title', 'System', 'Status', 'Region Order', 'Upgrade Policy', 'Added'];
    const rows = filteredItems.map((it) => [
      `"${it.game_name.replace(/"/g, '""')}"`,
      `"${(it.system_name || it.system).replace(/"/g, '""')}"`,
      it.status,
      `"${it.effective_regions.join(' > ')}"`,
      it.upgrade_policy,
      it.added_at || '',
    ]);
    downloadBlob(
      'soulsync-games-wishlist.csv',
      'text/csv;charset=utf-8',
      [header.join(','), ...rows.map((r) => r.join(','))].join('\n'),
    );
  };

  const statusTabs: Array<{ value: StatusFilter; label: string; count?: number }> = [
    { value: 'all', label: 'All', count: counts?.total },
    { value: 'wanted', label: 'Wanted', count: counts?.wanted },
    { value: 'downloading', label: 'Downloading', count: counts?.downloading },
    { value: 'not_found', label: 'Not found', count: counts?.not_found },
    { value: 'fulfilled', label: 'Fulfilled', count: counts?.fulfilled },
    { value: 'paused', label: 'Paused', count: counts?.paused },
  ];

  const stuckCount = counts?.not_found ?? 0;

  return (
    <PageFrame id="games-wishlist-page">
      <div className={styles.page}>
        <header className={styles.top}>
          <div className={styles.topText}>
            <h1 className={styles.title}>Wishlist</h1>
            {counts && counts.total > 0 ? (
              <div className={styles.heroStats}>
                <button
                  type="button"
                  className={`${styles.heroStat}${status === 'wanted' ? ` ${styles.heroStatActive}` : ''}`}
                  onClick={() => setStatus(status === 'wanted' ? 'all' : 'wanted')}
                >
                  <span className={styles.heroStatValue}>{counts.wanted}</span>
                  <span className={styles.heroStatLabel}>Wanted</span>
                </button>
                <button
                  type="button"
                  className={`${styles.heroStat}${status === 'downloading' ? ` ${styles.heroStatActive}` : ''}`}
                  onClick={() => setStatus(status === 'downloading' ? 'all' : 'downloading')}
                >
                  <span className={styles.heroStatValue}>{counts.downloading}</span>
                  <span className={styles.heroStatLabel}>Downloading</span>
                </button>
                {counts.not_found > 0 ? (
                  <button
                    type="button"
                    className={`${styles.heroStat}${status === 'not_found' ? ` ${styles.heroStatActive}` : ''}`}
                    onClick={() => setStatus(status === 'not_found' ? 'all' : 'not_found')}
                  >
                    <span className={`${styles.heroStatValue} ${styles.heroStatWarn}`}>
                      {counts.not_found}
                    </span>
                    <span className={styles.heroStatLabel}>Not found</span>
                  </button>
                ) : null}
                <button
                  type="button"
                  className={`${styles.heroStat}${status === 'fulfilled' ? ` ${styles.heroStatActive}` : ''}`}
                  onClick={() => setStatus(status === 'fulfilled' ? 'all' : 'fulfilled')}
                >
                  <span className={`${styles.heroStatValue} ${styles.heroStatOk}`}>
                    {counts.fulfilled}
                  </span>
                  <span className={styles.heroStatLabel}>Fulfilled</span>
                </button>
                <span className={styles.heroStat} style={{ cursor: 'default' }}>
                  <span className={styles.heroStatValue}>{counts.monitored}</span>
                  <span className={styles.heroStatLabel}>Monitored</span>
                </span>
              </div>
            ) : (
              <p className={styles.subtitle}>
                Everything you&apos;re hunting down. Every grab is DAT hash-verified before filing.
              </p>
            )}
          </div>

          <div className={styles.topActions}>
            <Link to="/games/search" className={styles.ghostBtn}>
              + Add games
            </Link>
            {items.length > 0 ? (
              <ActionMenu
                align="right"
                items={[
                  {
                    key: 'export-csv',
                    label: 'Export CSV…',
                    onSelect: () => exportWishlist('csv'),
                  },
                  {
                    key: 'export-json',
                    label: 'Export JSON…',
                    onSelect: () => exportWishlist('json'),
                  },
                  {
                    key: 'cleanup',
                    label: 'Clean up fulfilled',
                    onSelect: () => cleanup.mutate(),
                  },
                  {
                    key: 'clear',
                    label: 'Clear wishlist',
                    danger: true,
                    onSelect: () =>
                      void askFirst({
                        title: 'Clear your wishlist?',
                        message: system
                          ? `Remove all ${system.toUpperCase()} games from your wishlist?`
                          : 'Remove every game from your wishlist?',
                        confirmText: 'Clear it',
                        destructive: true,
                      }).then((sure) => sure && clearAll.mutate()),
                  },
                ]}
                trigger={(props) => (
                  <button
                    type="button"
                    className={styles.moreBtn}
                    title="Export, clean up, clear wishlist"
                    aria-label="More wishlist actions"
                    {...props}
                    ref={props.ref as (el: HTMLButtonElement | null) => void}
                  >
                    ⋯
                  </button>
                )}
              />
            ) : null}
            <button
              type="button"
              className={styles.ctaBtn}
              disabled={searchAll.isPending || !counts?.monitored}
              onClick={() => searchAll.mutate()}
            >
              {searchAll.isPending ? 'Searching…' : 'Search all missing'}
            </button>
          </div>
        </header>

        {stuckCount > 0 && status !== 'not_found' ? (
          <div className={styles.triageBanner} role="alert">
            <span className={styles.triageIcon} aria-hidden="true">
              ⚠
            </span>
            <span className={styles.triageText}>
              <strong>
                {stuckCount} {stuckCount === 1 ? 'game was' : 'games were'} not found yet.
              </strong>{' '}
              Click any card to inspect the last search, adjust its region preference, or pick a
              release yourself.
            </span>
            <div className={styles.triageActions}>
              <Button size="sm" variant="secondary" onClick={() => setStatus('not_found')}>
                Review
              </Button>
            </div>
          </div>
        ) : null}

        <div className={styles.cmdBar}>
          {stuckCount > 0 ? (
            <button
              type="button"
              className={styles.warnChip}
              aria-pressed={status === 'not_found'}
              onClick={() => setStatus(status === 'not_found' ? 'all' : 'not_found')}
            >
              <span aria-hidden="true">⚠</span> Not found <span>{stuckCount}</span>
            </button>
          ) : null}

          <div className={styles.sectionPills} role="group" aria-label="Filter wishlist by status">
            {statusTabs.map((tab) => (
              <button
                key={tab.value}
                type="button"
                className={`${styles.sectionPill}${status === tab.value ? ` ${styles.sectionPillOn}` : ''}`}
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

          <span className={styles.cmdGrow} />

          <label className={styles.searchWrap}>
            <svg
              className={styles.searchIcon}
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <circle cx="11" cy="11" r="7" />
              <path d="M20 20l-3.6-3.6" />
            </svg>
            <input
              type="search"
              className={styles.searchInput}
              value={queryText}
              onChange={(e) => setQueryText(e.target.value)}
              placeholder="Filter wishlist…"
              aria-label="Filter wishlist"
            />
          </label>

          <select
            className={styles.select}
            value={system}
            onChange={(e) => setSystem(e.target.value)}
            aria-label="System"
          >
            <option value="">All systems</option>
            {systemOptions.map(([code, name]) => (
              <option key={code} value={code}>
                {name}
              </option>
            ))}
          </select>

          <select
            className={styles.select}
            value={sort}
            onChange={(e) => setSort(e.target.value as SortMode)}
            aria-label="Sort wishlist"
          >
            <option value="added">Recently added</option>
            <option value="title">Title A–Z</option>
            <option value="system">Console</option>
            <option value="status">Status</option>
          </select>

          <div className={styles.viewSwitch} role="group" aria-label="Wishlist layout">
            <button
              type="button"
              className={styles.viewBtn}
              aria-pressed={layout === 'grid'}
              onClick={() => setLayout('grid')}
            >
              Posters
            </button>
            <button
              type="button"
              className={styles.viewBtn}
              aria-pressed={layout === 'list'}
              onClick={() => setLayout('list')}
            >
              List
            </button>
          </div>
        </div>

        {wishlist.isPending ? (
          <Skeleton style={{ height: 220, borderRadius: 16 }} />
        ) : wishlist.isError && !wishlist.data ? (
          <Notice tone="danger">
            {wishlist.error instanceof Error
              ? wishlist.error.message
              : 'The wishlist could not be read.'}
          </Notice>
        ) : filteredItems.length === 0 ? (
          <div className={styles.empty}>
            <h2 className={styles.emptyTitle}>
              {items.length === 0 ? 'Your Games Wishlist is empty' : 'No matching wishlist items'}
            </h2>
            <p className={styles.emptySub}>
              {items.length === 0
                ? 'Search for games or browse consoles and click Get — wishlisted titles queue up here for DAT-verified grabs across Prowlarr and Soulseek without cluttering your Library.'
                : 'Clear your search filter or switch status tabs to see the rest of your wishlist.'}
            </p>
            {items.length === 0 ? (
              <div style={{ marginTop: 6 }}>
                <Link to="/games/search" style={{ textDecoration: 'none' }}>
                  <Button variant="primary">Browse &amp; Search Games</Button>
                </Link>
              </div>
            ) : null}
          </div>
        ) : (
          <div className={`${styles.stage}${selectedItem ? ` ${styles.stageWithSheet}` : ''}`}>
            <div className={styles.zones}>
              {zones.map((zone) => (
                <section key={zone.kind} className={styles.zone} aria-label={zone.meta.title}>
                  <div className={styles.zoneHead}>
                    <h2
                      className={`${styles.zoneTitle}${
                        zone.meta.tone === 'warn'
                          ? ` ${styles.zoneTitleWarn}`
                          : zone.meta.tone === 'live'
                            ? ` ${styles.zoneTitleLive}`
                            : zone.meta.tone === 'ok'
                              ? ` ${styles.zoneTitleOk}`
                              : ''
                      }`}
                    >
                      {zone.meta.title} ({zone.items.length})
                    </h2>
                    <span className={styles.zoneSub}>{zone.meta.sub}</span>
                    <span className={styles.zoneRule} aria-hidden="true" />
                    {zone.kind === 'not_found' ? (
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={searchAll.isPending}
                        onClick={() => searchAll.mutate()}
                      >
                        Retry all
                      </Button>
                    ) : zone.kind === 'fulfilled' ? (
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={cleanup.isPending}
                        onClick={() => cleanup.mutate()}
                      >
                        Clean up
                      </Button>
                    ) : null}
                  </div>

                  {layout === 'grid' ? (
                    <div className={styles.posterGrid}>
                      {zone.items.map((item) => {
                        const art = resolveArt(item.boxart_url);
                        const upgrade = upgradeLabel(item.upgrade_reason);
                        const isStuck = item.status === 'not_found';
                        const isSelected = selectedId === item.id;
                        return (
                          <article
                            key={item.id}
                            className={`${styles.posterCard}${
                              isStuck ? ` ${styles.posterCardStuck}` : ''
                            }${isSelected ? ` ${styles.posterCardSelected}` : ''}`}
                          >
                            <button
                              type="button"
                              className={styles.posterHit}
                              aria-expanded={isSelected}
                              onClick={() => setSelectedId(isSelected ? null : item.id)}
                            >
                              <div className={styles.posterArt}>
                                <CoverImg
                                  src={art}
                                  alt=""
                                  loading="lazy"
                                  fallback={
                                    <div className={styles.posterPh}>
                                      <ConsoleLogo code={item.system} size={40} />
                                      <span>{initialsFor(item.game_name)}</span>
                                    </div>
                                  }
                                />
                                <div className={styles.posterTop}>
                                  <span className={styles.posterConsolePill}>
                                    <ConsoleLogo code={item.system} size={14} />
                                    {item.system.toUpperCase()}
                                  </span>
                                  <span className={styles.posterStatus}>
                                    <Badge tone={statusTone(item.status)}>
                                      {statusLabel(item.status)}
                                    </Badge>
                                  </span>
                                </div>
                              </div>

                              <span className={styles.posterTitle}>{item.game_name}</span>

                              <span
                                className={`${styles.posterMeta}${isStuck ? ` ${styles.posterMetaWarn}` : ''}`}
                              >
                                {upgrade ||
                                  [item.system_name || item.system.toUpperCase(), item.region]
                                    .filter(Boolean)
                                    .join(' · ')}
                              </span>

                              {item.effective_regions.length ? (
                                <span className={styles.posterRegion}>
                                  Region order: {item.effective_regions.join(' → ')}
                                </span>
                              ) : null}
                            </button>

                            <div className={styles.posterActions}>
                              <button
                                type="button"
                                className={styles.posterQuickBtn}
                                disabled={
                                  (searchOne.isPending && searchingId === item.id) ||
                                  item.active_download
                                }
                                onClick={() => searchOne.mutate(item)}
                              >
                                {searchOne.isPending && searchingId === item.id
                                  ? 'Searching…'
                                  : item.active_download
                                    ? 'Downloading'
                                    : 'Search now'}
                              </button>
                              {picksReleases ? (
                                <button
                                  type="button"
                                  className={styles.posterQuickBtn}
                                  title="Pick a release across Prowlarr and Soulseek"
                                  onClick={() => setGetTarget(toGetTarget(item, true))}
                                >
                                  Release
                                </button>
                              ) : null}
                            </div>
                          </article>
                        );
                      })}
                    </div>
                  ) : (
                    <ul className={styles.list}>
                      {zone.items.map((item) => {
                        const art = resolveArt(item.boxart_url);
                        const owned = ownedState(item);
                        const upgrade = upgradeLabel(item.upgrade_reason);
                        const isSelected = selectedId === item.id;
                        return (
                          <li
                            key={item.id}
                            className={`${styles.row}${isSelected ? ` ${styles.rowSelected}` : ''}`}
                            onClick={() => setSelectedId(isSelected ? null : item.id)}
                          >
                            <div className={styles.thumb}>
                              <CoverImg
                                src={art}
                                alt=""
                                loading="lazy"
                                fallback={<ConsoleLogo code={item.system} size={26} />}
                              />
                            </div>
                            <div className={styles.rowMain}>
                              <div className={styles.rowTitleLine}>
                                <Link
                                  className={styles.rowTitle}
                                  to="/games/$system/$titleId"
                                  params={{ system: item.system, titleId: titleRouteId(item) }}
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  {item.game_name}
                                </Link>
                                <Badge tone={statusTone(item.status)}>
                                  {statusLabel(item.status)}
                                </Badge>
                                {owned !== 'missing' ? (
                                  <Badge tone={owned === 'owned' ? 'success' : 'warning'}>
                                    {ownedLabel(item)}
                                  </Badge>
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
                              {item.last_result ? (
                                <p className={styles.rowNote}>{item.last_result}</p>
                              ) : null}
                            </div>
                            <div className={styles.rowActions} onClick={(e) => e.stopPropagation()}>
                              <Button
                                size="sm"
                                variant="secondary"
                                disabled={
                                  (searchOne.isPending && searchingId === item.id) ||
                                  item.active_download
                                }
                                onClick={() => searchOne.mutate(item)}
                              >
                                {searchOne.isPending && searchingId === item.id
                                  ? 'Searching…'
                                  : item.active_download
                                    ? 'Downloading'
                                    : 'Search now'}
                              </Button>
                              {picksReleases ? (
                                <Button
                                  size="sm"
                                  variant="secondary"
                                  onClick={() => setGetTarget(toGetTarget(item, true))}
                                >
                                  Choose release
                                </Button>
                              ) : null}
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={() =>
                                  updateItem.mutate({
                                    id: item.id,
                                    patch: { monitored: !item.monitored },
                                  })
                                }
                              >
                                {item.monitored ? 'Monitored' : 'Paused'}
                              </Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={() => removeItem.mutate(item)}
                              >
                                Remove
                              </Button>
                            </div>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </section>
              ))}
            </div>

            {selectedItem ? (
              <WishlistInspectorSheet
                item={selectedItem}
                onClose={() => setSelectedId(null)}
                onSearchOne={(it) => searchOne.mutate(it)}
                searching={searchOne.isPending && searchingId === selectedItem.id}
                onPickRelease={
                  picksReleases ? (it) => setGetTarget(toGetTarget(it, true)) : undefined
                }
                onToggleMonitored={(it) =>
                  updateItem.mutate({ id: it.id, patch: { monitored: !it.monitored } })
                }
                onUpdatePlan={(it, patch) => updateItem.mutate({ id: it.id, patch })}
                onRemove={(it) => removeItem.mutate(it)}
              />
            ) : null}
          </div>
        )}
      </div>

      <GameGetModal target={getTarget} onClose={() => setGetTarget(null)} />
    </PageFrame>
  );
}
