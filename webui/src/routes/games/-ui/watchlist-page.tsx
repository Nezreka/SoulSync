/**
 * Games Watchlist (/games/watchlist).
 *
 * Flagship parity with SoulSync's Music Watchlist:
 *   - Clean header with Tools dropdown (Watchlist defaults, Open Wishlist, Automations),
 *     + Add watch sheet trigger, and loud Scan now pill CTA
 *   - Section pills by Watch Kind (All, Developers, Publishers, Series, Scene, DAT)
 *   - Watchlist Status Deck summarizing global scan rules, IGDB discovery & override state
 *   - Roster toolbar: live search, attention chips (Custom rules, Never scanned, Has matches),
 *     Sort dropdown, and Select multi-select mode with floating bottom batch bar
 *   - Rich Watch Roster cards with studio links, effective rule summary, Scan, ⚙ Rules, and ⋯ menu
 *   - Add Watch Sheet with live IGDB developer/publisher search + quick-watchlist chips
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useState } from 'react';

import { Button } from '@/components/form/form';
import { PageFrame } from '@/components/page-header';
import { Badge, Notice, Skeleton } from '@/components/primitives';
import { ActionMenu } from '@/routes/artist-detail/-ui/action-menu';

import type { GamesCompanySearchHit, GamesWatchItem } from '../-games.types';

import {
  addGamesWatch,
  fetchGamesDashboard,
  fetchGamesWatchlist,
  removeGamesWatch,
  scanGamesWatchlist,
  scanSingleGamesWatch,
  searchGamesCatalog,
} from '../-games.api';
import { ConsoleLogo } from './console-logos';
import styles from './games-lists.module.css';
import {
  DEFAULT_GAMES_WATCH_GLOBAL,
  GamesWatchlistSettingsModal,
  summarizeWatchRule,
} from './watchlist-settings-modal';

const KINDS = [
  { value: 'developer', label: 'Developers', singular: 'Developer', icon: '🛠️' },
  { value: 'publisher', label: 'Publishers', singular: 'Publisher', icon: '🏢' },
  { value: 'series', label: 'Series', singular: 'Series', icon: '🎮' },
  { value: 'scene', label: 'Scene', singular: 'Scene (hacks / translations)', icon: '🌐' },
  { value: 'dat_watch', label: 'DAT updates', singular: 'DAT updates', icon: '📦' },
] as const;

const QUICK_WATCHES: Array<{ kind: string; target: string }> = [
  { kind: 'developer', target: 'Rockstar North' },
  { kind: 'developer', target: 'Square' },
  { kind: 'developer', target: 'Capcom' },
  { kind: 'developer', target: 'Konami' },
  { kind: 'publisher', target: 'Take-Two Interactive' },
  { kind: 'series', target: 'Chrono' },
  { kind: 'series', target: 'Final Fantasy' },
  { kind: 'series', target: 'Metroid' },
];

type AttentionFilter = 'all' | 'custom' | 'never' | 'matched';
type WatchSort = 'name-asc' | 'name-desc' | 'matches-desc' | 'scan-newest' | 'added-newest';

function kindMeta(kind: string): { label: string; singular: string; icon: string } {
  const hit = KINDS.find((k) => k.value === kind);
  return hit
    ? { label: hit.label, singular: hit.singular, icon: hit.icon }
    : { label: kind, singular: kind, icon: '👁️' };
}

function formatScanTime(iso: string | null | undefined): string {
  if (!iso) return 'Never scanned';
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return 'Scanned';
  const diffMin = Math.floor((Date.now() - ts) / 60_000);
  if (diffMin < 1) return 'Scanned just now';
  if (diffMin < 60) return `Scanned ${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `Scanned ${diffHr}h ago`;
  const diffDay = Math.floor(diffHr / 24);
  return `Scanned ${diffDay}d ago`;
}

function toolLabel(name: string, desc: string) {
  return (
    <span className={styles.toolItem}>
      <span className={styles.toolName}>{name}</span>
      <span className={styles.toolDesc}>{desc}</span>
    </span>
  );
}

function AddWatchModal({
  systems,
  adding,
  onAdd,
  onClose,
}: {
  systems: Array<{ code: string; name: string }>;
  adding: boolean;
  onAdd: (payload: { kind: string; target: string; system?: string }) => void;
  onClose: () => void;
}) {
  const [kind, setKind] = useState('developer');
  const [target, setTarget] = useState('');
  const [system, setSystem] = useState('');
  const [debounced, setDebounced] = useState('');

  useEffect(() => {
    const t = setTimeout(() => setDebounced(target.trim()), 260);
    return () => clearTimeout(t);
  }, [target]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  const studioSearch = useQuery({
    queryKey: ['games', 'watchlist-studio-search', debounced],
    queryFn: () => searchGamesCatalog(debounced, undefined, { includeIgdb: true }),
    enabled: (kind === 'developer' || kind === 'publisher') && debounced.length >= 2,
    staleTime: 30_000,
  });

  const companies: GamesCompanySearchHit[] = studioSearch.data?.companies ?? [];

  return (
    <div
      className={styles.modalBackdrop}
      role="dialog"
      aria-modal="true"
      aria-label="Add to Games Watchlist"
      onClick={onClose}
    >
      <div className={styles.modalDialog} onClick={(e) => e.stopPropagation()}>
        <div className={styles.modalHead}>
          <div>
            <h2 className={styles.modalTitle}>Add to Watchlist</h2>
            <p className={styles.modalSub}>
              Search IGDB developers &amp; publishers or add a game series, scene patch watch, or
              DAT watch.
            </p>
          </div>
          <Button size="sm" variant="ghost" aria-label="Close" onClick={onClose}>
            ✕
          </Button>
        </div>

        <div className={styles.modalBody}>
          <form
            style={{ display: 'flex', flexDirection: 'column', gap: 10 }}
            onSubmit={(e) => {
              e.preventDefault();
              if (!target.trim()) return;
              onAdd({ kind, target: target.trim(), system: system || undefined });
            }}
          >
            <div className={styles.modalFormGrid}>
              <select
                className={styles.modalInput}
                value={kind}
                onChange={(e) => setKind(e.target.value)}
                aria-label="Watch kind"
              >
                {KINDS.map((k) => (
                  <option key={k.value} value={k.value}>
                    {k.singular}
                  </option>
                ))}
              </select>
              <input
                className={styles.modalInput}
                type="text"
                autoFocus
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                placeholder="Search studio (e.g. Rockstar North, Square) or enter series…"
                aria-label="Watch target"
              />
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <select
                className={styles.select}
                value={system}
                onChange={(e) => setSystem(e.target.value)}
                aria-label="Watch system"
                style={{ flex: '1 1 200px' }}
              >
                <option value="">All consoles (use Watchlist defaults)</option>
                {systems.map((entry) => (
                  <option key={entry.code} value={entry.code}>
                    {entry.name}
                  </option>
                ))}
              </select>
              <Button type="submit" variant="primary" disabled={!target.trim() || adding}>
                {adding ? 'Adding…' : '+ Add watch'}
              </Button>
            </div>
          </form>

          {(kind === 'developer' || kind === 'publisher') && debounced.length >= 2 ? (
            <div className={styles.studioHitList}>
              {studioSearch.isFetching ? (
                <span className={styles.subtitle}>Searching IGDB studios…</span>
              ) : companies.length > 0 ? (
                companies.slice(0, 6).map((c) => (
                  <div key={`${c.igdb_id ?? c.name}`} className={styles.studioHit}>
                    {c.logo_url ? (
                      <span className={styles.studioLogoPlate}>
                        <img src={c.logo_url} alt="" />
                      </span>
                    ) : (
                      <span className={styles.watchIcon} style={{ width: 40, height: 36 }}>
                        🏢
                      </span>
                    )}
                    <div className={styles.studioHitText}>
                      <span className={styles.studioHitName}>{c.name}</span>
                      <span className={styles.studioHitMeta}>
                        {[
                          c.parent_name ? `Part of ${c.parent_name}` : null,
                          c.founded_year ? `Est. ${c.founded_year}` : null,
                          typeof c.game_count === 'number' && c.game_count > 0
                            ? `${c.game_count} catalog title${c.game_count === 1 ? '' : 's'}`
                            : null,
                        ]
                          .filter(Boolean)
                          .join(' · ') || 'IGDB Studio'}
                      </span>
                    </div>
                    <div className={styles.studioHitActions}>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={adding}
                        onClick={() =>
                          onAdd({
                            kind: 'developer',
                            target: c.name,
                            system: system || undefined,
                          })
                        }
                      >
                        + Dev
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={adding}
                        onClick={() =>
                          onAdd({
                            kind: 'publisher',
                            target: c.name,
                            system: system || undefined,
                          })
                        }
                      >
                        + Pub
                      </Button>
                    </div>
                  </div>
                ))
              ) : null}
            </div>
          ) : null}

          <div className={styles.quickChips}>
            <span>Quick watchlist:</span>
            {QUICK_WATCHES.map((q) => (
              <button
                key={`${q.kind}-${q.target}`}
                type="button"
                className={styles.quickChip}
                disabled={adding}
                onClick={() =>
                  onAdd({ kind: q.kind, target: q.target, system: system || undefined })
                }
              >
                + {q.target}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

export function GamesWatchlistPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [kindFilter, setKindFilter] = useState('all');
  const [attentionFilter, setAttentionFilter] = useState<AttentionFilter>('all');
  const [sort, setSort] = useState<WatchSort>('name-asc');
  const [filterText, setFilterText] = useState('');
  const [pickMode, setPickMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<ReadonlySet<number>>(() => new Set());
  const [addOpen, setAddOpen] = useState(false);
  const [globalSettingsOpen, setGlobalSettingsOpen] = useState(false);
  const [editingWatch, setEditingWatch] = useState<GamesWatchItem | null>(null);
  const [scanningId, setScanningId] = useState<number | null>(null);
  const [batchBusy, setBatchBusy] = useState(false);

  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const watchlist = useQuery({ queryKey: ['games', 'watchlist'], queryFn: fetchGamesWatchlist });

  const add = useMutation({
    mutationFn: (payload: { kind: string; target: string; system?: string }) =>
      addGamesWatch({
        kind: payload.kind,
        target: payload.target.trim(),
        system: payload.system || undefined,
        auto_wishlist: true,
      }),
    onSuccess: (_res, vars) => {
      setAddOpen(false);
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.(
        `Added ${vars.target} to Watchlist — matching titles will auto-wishlist.`,
        'success',
      );
    },
    onError: () => window.showToast?.('Could not add watch.', 'error'),
  });

  const remove = useMutation({
    mutationFn: (id: number) => removeGamesWatch(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.('Watch removed.', 'info');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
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
    onError: () => window.showToast?.('Could not run watchlist scan.', 'error'),
  });

  const scanOne = useMutation({
    mutationFn: (watchId: number) => {
      setScanningId(watchId);
      return scanSingleGamesWatch(watchId);
    },
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Found ${res.matches_found} match(es), wishlisted ${res.wishlisted_new} new title(s).`,
        res.wishlisted_new > 0 ? 'success' : 'info',
      );
    },
    onError: () => window.showToast?.('Could not scan watch.', 'error'),
    onSettled: () => setScanningId(null),
  });

  const items = useMemo(() => watchlist.data?.items ?? [], [watchlist.data?.items]);
  const globalConfig = watchlist.data?.global_config ?? DEFAULT_GAMES_WATCH_GLOBAL;

  const customCount = useMemo(() => items.filter((it) => it.has_custom_config).length, [items]);
  const neverScannedCount = useMemo(
    () => items.filter((it) => !it.last_matched_at).length,
    [items],
  );
  const matchedCount = useMemo(
    () => items.filter((it) => (it.last_match_count || 0) > 0).length,
    [items],
  );
  const totalMatches = useMemo(
    () => items.reduce((acc, it) => acc + (it.last_match_count || 0), 0),
    [items],
  );

  const visibleItems = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    const list = items.filter((item) => {
      if (kindFilter !== 'all' && item.kind !== kindFilter) return false;
      if (attentionFilter === 'custom' && !item.has_custom_config) return false;
      if (attentionFilter === 'never' && item.last_matched_at) return false;
      if (attentionFilter === 'matched' && !(item.last_match_count > 0)) return false;
      if (
        q &&
        !item.target.toLowerCase().includes(q) &&
        !item.kind.toLowerCase().includes(q) &&
        !(item.system_code || '').toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });

    list.sort((a, b) => {
      if (sort === 'name-desc') return b.target.localeCompare(a.target);
      if (sort === 'matches-desc') {
        const diff = (b.last_match_count || 0) - (a.last_match_count || 0);
        return diff !== 0 ? diff : a.target.localeCompare(b.target);
      }
      if (sort === 'scan-newest') {
        return (b.last_matched_at || '').localeCompare(a.last_matched_at || '');
      }
      if (sort === 'added-newest') {
        return (b.created_at || '').localeCompare(a.created_at || '');
      }
      return a.target.localeCompare(b.target);
    });
    return list;
  }, [items, kindFilter, attentionFilter, filterText, sort]);

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const allVisibleSelected =
    visibleItems.length > 0 && visibleItems.every((it) => selectedIds.has(it.id));

  const toggleSelectAllVisible = () => {
    if (allVisibleSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(visibleItems.map((it) => it.id)));
    }
  };

  const runBatchScan = async () => {
    const ids = Array.from(selectedIds);
    if (!ids.length) return;
    setBatchBusy(true);
    let totalNew = 0;
    let totalFound = 0;
    try {
      for (const id of ids) {
        const res = await scanSingleGamesWatch(id);
        totalNew += res.wishlisted_new;
        totalFound += res.matches_found;
      }
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Scanned ${ids.length} watch(es): ${totalFound} match(es), ${totalNew} wishlisted.`,
        totalNew > 0 ? 'success' : 'info',
      );
    } catch {
      window.showToast?.('Could not finish scanning selected watches.', 'error');
    } finally {
      setBatchBusy(false);
    }
  };

  const runBatchRemove = async () => {
    const ids = Array.from(selectedIds);
    if (!ids.length) return;
    if (!window.confirm(`Remove ${ids.length} selected watch${ids.length === 1 ? '' : 'es'}?`)) {
      return;
    }
    setBatchBusy(true);
    const left = new Set(ids);
    try {
      for (const id of ids) {
        await removeGamesWatch(id);
        left.delete(id);
      }
      setPickMode(false);
      window.showToast?.(`Removed ${ids.length} watch(es).`, 'info');
    } catch {
      window.showToast?.(
        `Removed ${ids.length - left.size} of ${ids.length}. The rest are still selected.`,
        'error',
      );
    } finally {
      // the ones that went are gone from the list and the selection, however far it got
      setSelectedIds(left);
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      setBatchBusy(false);
    }
  };

  const attentionChips: Array<{ id: AttentionFilter; label: string; count: number }> = [
    { id: 'all', label: 'All', count: items.length },
    { id: 'custom', label: 'Custom rules', count: customCount },
    { id: 'never', label: 'Never scanned', count: neverScannedCount },
    { id: 'matched', label: 'Has matches', count: matchedCount },
  ];

  return (
    <PageFrame id="games-watchlist-page">
      <div className={styles.page}>
        <header className={styles.top}>
          <div className={styles.topText}>
            <h1 className={styles.title}>Watchlist</h1>
            <p className={styles.subtitle}>
              {items.length > 0
                ? `${items.length} active watch${items.length === 1 ? '' : 'es'} · ${totalMatches} matched title${totalMatches === 1 ? '' : 's'}`
                : 'Auto-collect missing retro catalogs from developers, publishers & series — plus translations, hacks & DAT updates.'}
            </p>
          </div>

          <div className={styles.topActions}>
            <ActionMenu
              align="right"
              items={[
                {
                  key: 'defaults',
                  label: toolLabel(
                    'Watchlist defaults',
                    'Global release types, 1G1R, consoles & rating filters.',
                  ),
                  onSelect: () => setGlobalSettingsOpen(true),
                },
                {
                  key: 'wishlist',
                  label: toolLabel(
                    'Open Wishlist',
                    'Review titles your watches have queued to grab.',
                  ),
                  onSelect: () => void navigate({ to: '/games/wishlist' }),
                },
                {
                  key: 'automations',
                  label: toolLabel(
                    'Automations',
                    'Configure the Auto-Scan Games Watchlist schedule.',
                  ),
                  onSelect: () => void navigate({ to: '/automations', search: { media: 'games' } }),
                },
              ]}
              trigger={(props) => (
                <button
                  type="button"
                  className={styles.toolsBtn}
                  title="Watchlist defaults, wishlist, automations"
                  {...props}
                  ref={props.ref as (el: HTMLButtonElement | null) => void}
                >
                  <svg
                    viewBox="0 0 24 24"
                    width="17"
                    height="17"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    aria-hidden="true"
                  >
                    <path d="M4 7h10" />
                    <path d="M18 7h2" />
                    <circle cx="16" cy="7" r="2" />
                    <path d="M4 17h4" />
                    <path d="M12 17h8" />
                    <circle cx="10" cy="17" r="2" />
                  </svg>
                  Tools
                </button>
              )}
            />

            <button type="button" className={styles.ghostBtn} onClick={() => setAddOpen(true)}>
              <svg
                width="15"
                height="15"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.6"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <path d="M12 5v14" />
                <path d="M5 12h14" />
              </svg>
              Add watch
            </button>

            <button
              type="button"
              className={styles.ctaBtn}
              disabled={scan.isPending || items.length === 0}
              title="Check every watched developer, publisher, series, and DAT for missing titles"
              onClick={() => scan.mutate()}
            >
              <svg
                width="15"
                height="15"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.4"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M20 11a8 8 0 0 0-14.3-4.9L4 8" />
                <path d="M4 4v4h4" />
                <path d="M4 13a8 8 0 0 0 14.3 4.9L20 16" />
                <path d="M20 20v-4h-4" />
              </svg>
              {scan.isPending ? 'Scanning…' : 'Scan now'}
            </button>
          </div>
        </header>

        <div className={styles.sectionPills} role="tablist" aria-label="Watchlist sections">
          <button
            type="button"
            role="tab"
            aria-selected={kindFilter === 'all'}
            className={`${styles.sectionPill}${kindFilter === 'all' ? ` ${styles.sectionPillOn}` : ''}`}
            onClick={() => setKindFilter('all')}
          >
            All <span className={styles.pillCount}>{items.length}</span>
          </button>
          {KINDS.map((k) => {
            const count = items.filter((it) => it.kind === k.value).length;
            if (count === 0 && kindFilter !== k.value) return null;
            return (
              <button
                key={k.value}
                type="button"
                role="tab"
                aria-selected={kindFilter === k.value}
                className={`${styles.sectionPill}${kindFilter === k.value ? ` ${styles.sectionPillOn}` : ''}`}
                onClick={() => setKindFilter(k.value)}
              >
                {k.label} <span className={styles.pillCount}>{count}</span>
              </button>
            );
          })}
        </div>

        <section className={styles.statusDeck} aria-label="Global Watchlist scan settings">
          <div className={styles.statusDeckMain}>
            <div
              className={`${styles.statusOrb}${
                globalConfig.global_override_enabled ? ` ${styles.statusOrbWarn}` : ''
              }`}
              aria-hidden="true"
            >
              <svg
                width="20"
                height="20"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <circle cx="12" cy="12" r="3" />
                <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
              </svg>
            </div>
            <div className={styles.statusText}>
              <span className={styles.statusHeadline}>
                {globalConfig.global_override_enabled
                  ? 'Global override active — every watch follows global defaults'
                  : `Defaults: ${summarizeWatchRule(globalConfig)}`}
              </span>
              <span className={styles.statusSub}>
                {globalConfig.scan_igdb_catalog
                  ? 'IGDB studio discovery on'
                  : 'Local DAT catalog only'}
                {' · '}
                {globalConfig.auto_wishlist ? 'Auto-wishlist enabled' : 'Track only'}
                {customCount > 0
                  ? ` · ${customCount} watch${customCount === 1 ? '' : 'es'} with custom rules`
                  : ' · All watches inheriting defaults'}
              </span>
            </div>
          </div>

          <div className={styles.statusSide}>
            <Button size="sm" variant="secondary" onClick={() => setGlobalSettingsOpen(true)}>
              ⚙ Edit defaults
            </Button>
          </div>
        </section>

        {watchlist.isPending ? (
          <Skeleton style={{ height: 180, borderRadius: 16 }} />
        ) : watchlist.isError && !watchlist.data ? (
          <Notice tone="danger">
            {watchlist.error instanceof Error
              ? watchlist.error.message
              : 'The watchlist could not be read.'}
          </Notice>
        ) : items.length === 0 ? (
          <div className={styles.empty}>
            <h2 className={styles.emptyTitle}>Nothing on your Games Watchlist yet</h2>
            <p className={styles.emptySub}>
              Watchlist a developer (like Rockstar North or Square), a publisher, or a series to
              auto-collect their entire retro catalog — and fine-tune release types (retail,
              translations, hacks, prototypes), consoles, and rating filters globally or per watch.
            </p>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 6 }}>
              <Button variant="primary" onClick={() => setAddOpen(true)}>
                + Add your first watch
              </Button>
              <Button variant="secondary" onClick={() => setGlobalSettingsOpen(true)}>
                ⚙ Configure defaults
              </Button>
            </div>
          </div>
        ) : (
          <>
            <div className={styles.sectHead}>
              <div className={styles.sectHeadText}>
                <h2 className={styles.sectTitle}>Your watches</h2>
                <span className={styles.sectCount}>
                  {visibleItems.length !== items.length
                    ? `${visibleItems.length} of ${items.length}`
                    : items.length}
                </span>
              </div>
            </div>

            <div className={styles.cmdBar}>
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
                  value={filterText}
                  onChange={(e) => setFilterText(e.target.value)}
                  placeholder="Find a studio, series, or console…"
                  aria-label="Filter watches"
                />
              </label>

              <div className={styles.chipBar} role="group" aria-label="Filter watches by state">
                {attentionChips
                  .filter((c) => c.id === 'all' || c.count > 0 || attentionFilter === c.id)
                  .map((chip) => (
                    <button
                      key={chip.id}
                      type="button"
                      className={`${styles.chip}${attentionFilter === chip.id ? ` ${styles.chipOn}` : ''}`}
                      aria-pressed={attentionFilter === chip.id}
                      onClick={() => setAttentionFilter(chip.id)}
                    >
                      {chip.label}
                      {chip.id !== 'all' ? <span>{chip.count}</span> : null}
                    </button>
                  ))}
              </div>

              <span className={styles.cmdGrow} />

              <select
                className={styles.select}
                value={sort}
                onChange={(e) => setSort(e.target.value as WatchSort)}
                aria-label="Sort watches"
              >
                <option value="name-asc">Name A–Z</option>
                <option value="name-desc">Name Z–A</option>
                <option value="matches-desc">Most matches</option>
                <option value="scan-newest">Recently scanned</option>
                <option value="added-newest">Recently added</option>
              </select>

              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  if (pickMode) {
                    setPickMode(false);
                    setSelectedIds(new Set());
                  } else {
                    setPickMode(true);
                  }
                }}
              >
                {pickMode ? 'Done' : 'Select'}
              </Button>
            </div>

            {visibleItems.length === 0 ? (
              <div className={styles.empty}>
                <h2 className={styles.emptyTitle}>No matching watches</h2>
                <p className={styles.emptySub}>
                  Clear your filter or attention chips above to see all watched entries.
                </p>
              </div>
            ) : (
              <ul className={styles.watchGrid}>
                {visibleItems.map((item) => {
                  const meta = kindMeta(item.kind);
                  const effectiveRule =
                    globalConfig.global_override_enabled || !item.has_custom_config || !item.config
                      ? globalConfig
                      : item.config;
                  const isStudio = item.kind === 'developer' || item.kind === 'publisher';
                  const isSelected = selectedIds.has(item.id);
                  const neverScanned = !item.last_matched_at;

                  return (
                    <li
                      key={item.id}
                      className={`${styles.watchCard}${isSelected ? ` ${styles.watchCardSelected}` : ''}`}
                    >
                      <div className={styles.watchCardTop}>
                        {pickMode ? (
                          <input
                            type="checkbox"
                            className={styles.watchCheck}
                            checked={isSelected}
                            aria-label={`Select ${item.target}`}
                            onChange={() => toggleSelect(item.id)}
                          />
                        ) : null}

                        <span className={styles.watchIcon} aria-hidden="true">
                          {item.system_code ? (
                            <ConsoleLogo code={item.system_code} size={28} />
                          ) : (
                            meta.icon
                          )}
                        </span>

                        <div className={styles.rowMain}>
                          <div className={styles.rowTitleLine}>
                            {isStudio ? (
                              <Link
                                to="/games/company/$name"
                                params={{ name: item.target }}
                                className={styles.rowTitle}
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
                          </div>

                          <div className={styles.rowTitleLine}>
                            {item.has_custom_config && !globalConfig.global_override_enabled ? (
                              <Badge tone="warning">Own rules</Badge>
                            ) : (
                              <Badge tone="neutral">
                                {globalConfig.global_override_enabled
                                  ? 'Global override'
                                  : 'Defaults'}
                              </Badge>
                            )}
                            <Badge tone={effectiveRule.auto_wishlist ? 'success' : 'neutral'}>
                              {effectiveRule.auto_wishlist ? 'Auto-wishlist' : 'Track only'}
                            </Badge>
                          </div>

                          <p className={styles.rowMeta}>{summarizeWatchRule(effectiveRule)}</p>
                        </div>
                      </div>

                      <div className={styles.watchCardFoot}>
                        <span
                          className={`${styles.watchFootMeta}${
                            neverScanned ? ` ${styles.watchFootWarn}` : ''
                          }`}
                        >
                          {formatScanTime(item.last_matched_at)} · {item.last_match_count} match
                          {item.last_match_count === 1 ? '' : 'es'}
                        </span>

                        <div className={styles.watchCardActions}>
                          <Button
                            size="sm"
                            variant="secondary"
                            disabled={scanOne.isPending && scanningId === item.id}
                            onClick={() => scanOne.mutate(item.id)}
                            title={`Scan ${item.target} now`}
                          >
                            {scanOne.isPending && scanningId === item.id ? 'Scanning…' : 'Scan'}
                          </Button>
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => setEditingWatch(item)}
                            aria-label={`Configure scan rules for ${item.target}`}
                            title={`Configure scan rules for ${item.target}`}
                          >
                            ⚙
                          </Button>
                          <ActionMenu
                            align="right"
                            items={[
                              ...(isStudio
                                ? [
                                    {
                                      key: 'studio',
                                      label: 'Open studio page',
                                      onSelect: () =>
                                        void navigate({
                                          to: '/games/company/$name',
                                          params: { name: item.target },
                                        }),
                                    },
                                  ]
                                : []),
                              {
                                key: 'rules',
                                label: 'Configure scan rules…',
                                onSelect: () => setEditingWatch(item),
                              },
                              {
                                key: 'scan',
                                label: 'Scan now',
                                onSelect: () => scanOne.mutate(item.id),
                              },
                              {
                                key: 'remove',
                                label: 'Remove watch',
                                danger: true,
                                onSelect: () => remove.mutate(item.id),
                              },
                            ]}
                            trigger={(props) => (
                              <button
                                type="button"
                                className={styles.moreBtn}
                                style={{ width: 28, height: 28, fontSize: 14 }}
                                aria-label={`More actions for ${item.target}`}
                                {...props}
                                ref={props.ref as (el: HTMLButtonElement | null) => void}
                              >
                                ⋯
                              </button>
                            )}
                          />
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}

            {pickMode ? (
              <div className={styles.selBar} role="toolbar" aria-label="Selected watches">
                <span className={styles.selBarCount}>{selectedIds.size} selected</span>
                <Button size="sm" variant="secondary" onClick={toggleSelectAllVisible}>
                  {allVisibleSelected ? 'Clear visible' : 'Select all visible'}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={batchBusy || selectedIds.size === 0}
                  onClick={() => void runBatchScan()}
                >
                  Scan selected
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={batchBusy || selectedIds.size === 0}
                  onClick={() => void runBatchRemove()}
                >
                  Remove selected
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setSelectedIds(new Set());
                    setPickMode(false);
                  }}
                >
                  Done
                </Button>
              </div>
            ) : null}
          </>
        )}
      </div>

      {addOpen ? (
        <AddWatchModal
          systems={dashboard.data?.systems ?? []}
          adding={add.isPending}
          onAdd={(payload) => add.mutate(payload)}
          onClose={() => setAddOpen(false)}
        />
      ) : null}

      {globalSettingsOpen ? (
        <GamesWatchlistSettingsModal
          mode="global"
          globalConfig={globalConfig}
          onClose={() => setGlobalSettingsOpen(false)}
        />
      ) : null}

      {editingWatch ? (
        <GamesWatchlistSettingsModal
          mode="item"
          watch={editingWatch}
          globalConfig={globalConfig}
          onClose={() => setEditingWatch(null)}
        />
      ) : null}
    </PageFrame>
  );
}
