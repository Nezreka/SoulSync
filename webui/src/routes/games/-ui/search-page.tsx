/**
 * Games Search page (/games/search).
 *
 * Parity with Music (/search) and Video search:
 *   - Header row with Catalog | Files ModeTabs switcher
 *   - Hero search bar with live debounced search, clear ×, and System picker
 *   - Idle state: Recent searches chips, Browse by Console tiles, Quick discovery pills
 *   - Catalog mode: queries BOTH local DAT catalog and live IGDB metadata,
 *     with FilterPills (All, In Catalog, IGDB, Owned, Missing, Wishlisted, Co-op),
 *     3:4 boxart poster cards, hover quick-actions, and rich IGDB detail modal
 *   - Files mode: searches Prowlarr (Torrent / Usenet) and Soulseek directly
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useState } from 'react';

import { DialogFrame, DialogHeader } from '@/components/dialog';
import { Button } from '@/components/form/form';
import { PageFrame } from '@/components/page-header';
import { Badge, Notice, Skeleton } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import type {
  GamesFileSearchCandidate,
  GamesIgdbSearchHit,
  GamesLibraryItem,
} from '../-games.types';

import {
  addGameToWishlist,
  addGamesWatch,
  fetchGamesDashboard,
  searchGamesCatalog,
  searchGamesFiles,
} from '../-games.api';
import { formatBytes, ownedLabel } from '../-games.format';
import styles from './games-search.module.css';

type SearchMode = 'catalog' | 'files';
type CatalogFilter = 'all' | 'catalog' | 'igdb' | 'owned' | 'missing' | 'wishlisted' | 'coop';

const SUPPORTED_SYSTEMS: Array<{ code: string; label: string; era: string }> = [
  { code: 'snes', label: 'Super Nintendo', era: '16-bit Cartridge' },
  { code: 'nes', label: 'NES', era: '8-bit Cartridge' },
  { code: 'n64', label: 'Nintendo 64', era: '64-bit Cartridge' },
  { code: 'gba', label: 'Game Boy Advance', era: 'Handheld' },
  { code: 'gbc', label: 'Game Boy Color', era: 'Handheld' },
  { code: 'gb', label: 'Game Boy', era: 'Handheld' },
  { code: 'nds', label: 'Nintendo DS', era: 'Dual-Screen Handheld' },
  { code: 'gamecube', label: 'GameCube', era: 'Optical Disc' },
  { code: 'genesis', label: 'Sega Genesis', era: '16-bit Cartridge' },
  { code: 'dreamcast', label: 'Dreamcast', era: 'Optical Disc' },
  { code: 'saturn', label: 'Sega Saturn', era: 'Optical Disc' },
  { code: 'psx', label: 'PlayStation', era: 'Optical Disc' },
  { code: 'ps2', label: 'PlayStation 2', era: 'Optical Disc' },
  { code: 'psp', label: 'PSP', era: 'Optical Handheld' },
];

const QUICK_DISCOVER = [
  'Chrono Trigger',
  'Super Metroid',
  'Zelda',
  'Final Fantasy',
  'Castlevania',
  'Metal Gear Solid',
  'Resident Evil',
  'Sonic',
  'Mario Kart',
  'Street Fighter',
];

const RECENT_KEY = 'soulsync.games.recentSearches';
const MAX_RECENTS = 8;

interface UnifiedCardItem {
  key: string;
  source: 'catalog' | 'igdb';
  name: string;
  coverUrl: string | null;
  systemLabel: string;
  systemCode: string | null;
  systems: Array<{ code: string; label: string }>;
  releaseYear: string | null;
  developer: string | null;
  genres: string[];
  rating: number | null;
  ageRating: string | null;
  coop: boolean;
  owned: boolean;
  romsOwned: number;
  romsTotal: number;
  wishlisted: boolean;
  catalogGameId: number | null;
  igdbHit?: GamesIgdbSearchHit;
  catalogHit?: GamesLibraryItem;
}

function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  return (
    words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? '?').slice(0, 2)
  ).toUpperCase();
}

function yearOf(dateStr: string | null | undefined): string | null {
  if (!dateStr) return null;
  const match = /^(\d{4})/.exec(dateStr);
  return match ? match[1] : null;
}

function SearchIcon() {
  return (
    <svg
      width="17"
      height="17"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="11" cy="11" r="7" />
      <path d="m20 20-3.5-3.5" />
    </svg>
  );
}

function GridIcon() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="3" y="3" width="7" height="7" rx="1" />
      <rect x="14" y="3" width="7" height="7" rx="1" />
      <rect x="3" y="14" width="7" height="7" rx="1" />
      <rect x="14" y="14" width="7" height="7" rx="1" />
    </svg>
  );
}

function FileIcon() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <polyline points="14 2 14 8 20 8" />
    </svg>
  );
}

function ClockIcon() {
  return (
    <svg
      width="13"
      height="13"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </svg>
  );
}

function PlusIcon() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.4"
      strokeLinecap="round"
      aria-hidden="true"
    >
      <path d="M12 5v14M5 12h14" />
    </svg>
  );
}

function CheckIcon() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <polyline points="20 6 9 17 4 12" />
    </svg>
  );
}

function PlayIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M7 4.5v15a1 1 0 0 0 1.5.86l12-7.5a1 1 0 0 0 0-1.72l-12-7.5A1 1 0 0 0 7 4.5z" />
    </svg>
  );
}

function PosterCard({
  item,
  onOpen,
  onQuickAction,
  actionBusy,
}: {
  item: UnifiedCardItem;
  onOpen: () => void;
  onQuickAction?: () => void;
  actionBusy?: boolean;
}) {
  const [imgFailed, setImgFailed] = useState(false);
  const showImg = Boolean(item.coverUrl) && !imgFailed;

  const statusChip = item.owned
    ? { text: 'Owned', cls: styles.chipOwned }
    : item.romsOwned > 0
      ? {
          text: ownedLabel({
            owned: item.owned,
            roms_owned: item.romsOwned,
            roms_total: item.romsTotal,
          }),
          cls: '',
        }
      : item.wishlisted
        ? { text: 'Wishlisted', cls: styles.chipWish }
        : item.source === 'catalog'
          ? { text: 'In DAT', cls: '' }
          : { text: 'IGDB', cls: '' };

  const metaParts = [item.releaseYear, item.developer || item.genres[0] || null].filter(Boolean);

  const actionLabel = item.owned
    ? `Open ${item.name}`
    : item.wishlisted
      ? `${item.name} is on your wishlist`
      : item.catalogGameId != null
        ? `Wishlist & grab ${item.name}`
        : `Inspect ${item.name}`;

  return (
    <div
      className={styles.card}
      role="button"
      tabIndex={0}
      aria-label={item.name}
      onClick={onOpen}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onOpen();
        }
      }}
    >
      <div className={styles.poster}>
        {showImg ? (
          <img
            src={item.coverUrl as string}
            alt=""
            loading="lazy"
            onError={() => setImgFailed(true)}
          />
        ) : (
          <div className={styles.posterPh} aria-hidden="true">
            <span>{initials(item.name)}</span>
            <span className={styles.posterPhSys}>{item.systemLabel}</span>
          </div>
        )}

        <div className={styles.posterTop}>
          <span className={`${styles.chipDark} ${statusChip.cls}`}>{statusChip.text}</span>
          {item.rating != null ? (
            <span className={styles.chipDark}>★ {Math.round(item.rating)}</span>
          ) : null}
        </div>

        {onQuickAction ? (
          <button
            type="button"
            className={styles.coverAction}
            data-pinned={item.wishlisted ? 'true' : undefined}
            aria-label={actionLabel}
            title={actionLabel}
            disabled={actionBusy}
            onClick={(e) => {
              e.stopPropagation();
              onQuickAction();
            }}
          >
            {item.owned ? <PlayIcon /> : item.wishlisted ? <CheckIcon /> : <PlusIcon />}
          </button>
        ) : null}
      </div>

      <span className={styles.cardTitle}>{item.name}</span>
      {metaParts.length > 0 ? (
        <span className={styles.cardMeta}>{metaParts.join(' · ')}</span>
      ) : null}

      <div className={styles.cardTags}>
        {item.systems.length > 0 ? (
          item.systems.slice(0, 3).map((s) => (
            <span key={s.code} className={styles.miniTag}>
              {s.label}
            </span>
          ))
        ) : (
          <span className={styles.miniTag}>{item.systemLabel}</span>
        )}
        {item.coop ? <span className={styles.miniTag}>Co-op</span> : null}
        {item.ageRating ? <span className={styles.miniTag}>{item.ageRating}</span> : null}
      </div>
    </div>
  );
}

function IgdbDetailModal({
  hit,
  onClose,
  onSearchFiles,
  onFollowWatchlist,
  watchBusy,
}: {
  hit: GamesIgdbSearchHit;
  onClose: () => void;
  onSearchFiles: (title: string, system: string) => void;
  onFollowWatchlist: (hit: GamesIgdbSearchHit) => void;
  watchBusy: boolean;
}) {
  const yr = yearOf(hit.release_date);
  const metaBits = [
    yr,
    hit.developer,
    hit.publisher && hit.publisher !== hit.developer ? hit.publisher : null,
    hit.rating != null ? `★ ${Math.round(hit.rating)} / 100` : null,
    hit.age_rating,
  ].filter(Boolean);

  const preferredSystem = hit.catalog_system || hit.systems[0]?.code || 'snes';

  return (
    <DialogFrame
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      aria-label={hit.name}
    >
      <DialogHeader title={hit.name} />
      <div className={styles.modalBody}>
        <div className={styles.modalHero}>
          <div className={styles.modalCover}>
            {hit.cover_url ? (
              <img src={hit.cover_url} alt={hit.name} />
            ) : (
              <div className={styles.posterPh} style={{ height: '100%' }}>
                <span>{initials(hit.name)}</span>
              </div>
            )}
          </div>
          <div className={styles.modalMeta}>
            {metaBits.length > 0 ? (
              <div className={styles.modalMetaLine}>{metaBits.join(' · ')}</div>
            ) : null}

            <div className={styles.cardTags}>
              {hit.systems.map((s) => (
                <Badge key={s.code} tone="neutral">
                  {s.label}
                </Badge>
              ))}
              {hit.genres.slice(0, 4).map((g) => (
                <Badge key={g} tone="neutral">
                  {g}
                </Badge>
              ))}
              {hit.coop ? <Badge tone="success">Local co-op</Badge> : null}
              {hit.splitscreen ? <Badge tone="neutral">Split-screen</Badge> : null}
              {hit.max_players_offline && hit.max_players_offline > 1 ? (
                <Badge tone="neutral">Up to {hit.max_players_offline}P offline</Badge>
              ) : null}
            </div>

            {hit.summary ? (
              <p className={styles.modalSummary}>{hit.summary}</p>
            ) : (
              <p className={styles.modalMetaLine}>No summary provided by IGDB for this title.</p>
            )}
          </div>
        </div>

        <div className={styles.modalActions}>
          <Button
            variant="primary"
            onClick={() => {
              onSearchFiles(hit.name, preferredSystem);
              onClose();
            }}
          >
            Search Files (Prowlarr &amp; Soulseek)
          </Button>
          <Button variant="secondary" disabled={watchBusy} onClick={() => onFollowWatchlist(hit)}>
            {watchBusy ? 'Adding…' : 'Follow on Watchlist'}
          </Button>
          <Button variant="ghost" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </DialogFrame>
  );
}

export function GamesSearchPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [mode, setMode] = useState<SearchMode>('catalog');
  const [input, setInput] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [system, setSystem] = useState('');
  const [catalogFilter, setCatalogFilter] = useState<CatalogFilter>('all');
  const [selectedIgdb, setSelectedIgdb] = useState<GamesIgdbSearchHit | null>(null);
  const [fileSources, setFileSources] = useState<Record<string, boolean>>({
    torrent: true,
    usenet: true,
    soulseek: true,
  });
  const [recents, setRecents] = useState<string[]>(() => {
    try {
      const raw = window.localStorage?.getItem(RECENT_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === 'string') : [];
    } catch {
      return [];
    }
  });

  const persistRecents = useCallback((next: string[]) => {
    setRecents(next);
    try {
      window.localStorage?.setItem(RECENT_KEY, JSON.stringify(next));
    } catch {
      // ignore storage quota / private mode
    }
  }, []);

  const recordRecent = useCallback(
    (term: string) => {
      const cleaned = term.trim();
      if (!cleaned) return;
      const next = [
        cleaned,
        ...recents.filter((r) => r.toLowerCase() !== cleaned.toLowerCase()),
      ].slice(0, MAX_RECENTS);
      persistRecents(next);
    },
    [recents, persistRecents],
  );

  const removeRecent = useCallback(
    (term: string) => {
      persistRecents(recents.filter((r) => r !== term));
    },
    [recents, persistRecents],
  );

  // Debounce catalog searches for instant live results (mirrors Music Search)
  useEffect(() => {
    if (mode !== 'catalog') return;
    const trimmed = input.trim();
    if (!trimmed) {
      setDebouncedQuery('');
      return;
    }
    const timer = window.setTimeout(() => {
      setDebouncedQuery(trimmed);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [input, mode]);

  const dashboard = useQuery({
    queryKey: ['games', 'dashboard'],
    queryFn: fetchGamesDashboard,
  });

  const catalogSearch = useQuery({
    queryKey: ['games', 'search', debouncedQuery, system],
    queryFn: () => searchGamesCatalog(debouncedQuery, system || undefined, { includeIgdb: true }),
    enabled: mode === 'catalog' && debouncedQuery.length > 0,
  });

  const fileSearchMut = useMutation({
    mutationFn: (vars: { query: string; system: string; sources: string[] }) =>
      searchGamesFiles(vars),
  });

  const wishlistMut = useMutation({
    mutationFn: (gameId: number) => addGameToWishlist({ game_id: gameId, search_now: true }),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.search?.outcome === 'grabbed'
          ? 'Added to wishlist & started download.'
          : 'Added to Games Wishlist.',
        'success',
      );
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not add game to wishlist.',
        'error',
      );
    },
  });

  const watchMut = useMutation({
    mutationFn: (hit: GamesIgdbSearchHit) =>
      addGamesWatch({
        kind: 'franchise',
        target: hit.name,
        system: hit.catalog_system || undefined,
        auto_wishlist: true,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.('Added to your Games Watchlist.', 'success');
      setSelectedIgdb(null);
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not add to watchlist.',
        'error',
      );
    },
  });

  // Merge DAT catalog hits + IGDB live hits without duplicating matched titles
  const unifiedItems: UnifiedCardItem[] = useMemo(() => {
    const localHits = catalogSearch.data?.results ?? [];
    const igdbHits = catalogSearch.data?.igdb_results ?? [];
    const matchedCatalogIds = new Set<number>();
    const out: UnifiedCardItem[] = [];

    for (const hit of localHits) {
      matchedCatalogIds.add(hit.id);
      out.push({
        key: `cat-${hit.id}`,
        source: 'catalog',
        name: hit.name,
        coverUrl: hit.boxart_url ? appURL(hit.boxart_url) : null,
        systemLabel: hit.system.toUpperCase(),
        systemCode: hit.system,
        systems: [{ code: hit.system, label: hit.system.toUpperCase() }],
        releaseYear: null,
        developer: hit.region || null,
        genres: [],
        rating: null,
        ageRating: null,
        coop: false,
        owned: hit.owned,
        romsOwned: hit.roms_owned,
        romsTotal: hit.roms_total,
        wishlisted: Boolean(hit.wishlisted),
        catalogGameId: hit.id,
        catalogHit: hit,
      });
    }

    for (const hit of igdbHits) {
      if (hit.catalog_game_id != null && matchedCatalogIds.has(hit.catalog_game_id)) {
        // Upgrade the existing catalog card with IGDB cover/rating/metadata if missing
        const existing = out.find((c) => c.catalogGameId === hit.catalog_game_id);
        if (existing) {
          if (!existing.coverUrl && hit.cover_url) existing.coverUrl = hit.cover_url;
          existing.rating = hit.rating;
          existing.releaseYear = yearOf(hit.release_date);
          existing.developer = hit.developer;
          existing.genres = hit.genres;
          existing.ageRating = hit.age_rating;
          existing.coop = hit.coop;
          existing.igdbHit = hit;
        }
        continue;
      }
      out.push({
        key: `igdb-${hit.igdb_id}`,
        source: 'igdb',
        name: hit.name,
        coverUrl: hit.cover_url,
        systemLabel: hit.systems[0]?.label || 'Retro',
        systemCode: hit.catalog_system,
        systems: hit.systems,
        releaseYear: yearOf(hit.release_date),
        developer: hit.developer,
        genres: hit.genres,
        rating: hit.rating,
        ageRating: hit.age_rating,
        coop: hit.coop,
        owned: hit.owned,
        romsOwned: hit.roms_owned,
        romsTotal: hit.roms_total,
        wishlisted: hit.wishlisted,
        catalogGameId: hit.catalog_game_id,
        igdbHit: hit,
      });
    }

    return out;
  }, [catalogSearch.data]);

  const filterCounts = useMemo(() => {
    return {
      all: unifiedItems.length,
      catalog: unifiedItems.filter((i) => i.source === 'catalog' || i.catalogGameId != null).length,
      igdb: unifiedItems.filter((i) => i.source === 'igdb').length,
      owned: unifiedItems.filter((i) => i.owned).length,
      missing: unifiedItems.filter((i) => !i.owned).length,
      wishlisted: unifiedItems.filter((i) => i.wishlisted).length,
      coop: unifiedItems.filter((i) => i.coop).length,
    };
  }, [unifiedItems]);

  const visibleItems = useMemo(() => {
    switch (catalogFilter) {
      case 'catalog':
        return unifiedItems.filter((i) => i.source === 'catalog' || i.catalogGameId != null);
      case 'igdb':
        return unifiedItems.filter((i) => i.source === 'igdb');
      case 'owned':
        return unifiedItems.filter((i) => i.owned);
      case 'missing':
        return unifiedItems.filter((i) => !i.owned);
      case 'wishlisted':
        return unifiedItems.filter((i) => i.wishlisted);
      case 'coop':
        return unifiedItems.filter((i) => i.coop);
      default:
        return unifiedItems;
    }
  }, [unifiedItems, catalogFilter]);

  const systemOptions = useMemo(() => {
    const installed = dashboard.data?.systems ?? [];
    if (installed.length > 0) {
      const merged = new Map<string, string>();
      for (const s of installed) merged.set(s.code, s.name);
      for (const s of SUPPORTED_SYSTEMS) {
        if (!merged.has(s.code)) merged.set(s.code, s.label);
      }
      return Array.from(merged.entries()).map(([code, label]) => ({ code, label }));
    }
    return SUPPORTED_SYSTEMS.map((s) => ({ code: s.code, label: s.label }));
  }, [dashboard.data]);

  const runSearch = (e?: React.FormEvent) => {
    e?.preventDefault();
    const trimmed = input.trim();
    if (!trimmed) return;
    recordRecent(trimmed);
    if (mode === 'catalog') {
      setDebouncedQuery(trimmed);
      setCatalogFilter('all');
    } else {
      const enabledSources = Object.entries(fileSources)
        .filter(([, on]) => on)
        .map(([k]) => k);
      fileSearchMut.mutate({
        query: trimmed,
        system: system || 'snes',
        sources: enabledSources.length > 0 ? enabledSources : ['torrent', 'usenet', 'soulseek'],
      });
    }
  };

  const triggerQuery = (term: string, sysCode?: string) => {
    setInput(term);
    if (sysCode !== undefined) setSystem(sysCode);
    setCatalogFilter('all');
    recordRecent(term);
    setDebouncedQuery(term);
  };

  const jumpToFilesSearch = (title: string, sysCode: string) => {
    setMode('files');
    setInput(title);
    setSystem(sysCode);
    const enabledSources = Object.entries(fileSources)
      .filter(([, on]) => on)
      .map(([k]) => k);
    fileSearchMut.mutate({
      query: title,
      system: sysCode || 'snes',
      sources: enabledSources.length > 0 ? enabledSources : ['torrent', 'usenet', 'soulseek'],
    });
  };

  const servedBy = (catalogSearch.data?.served_by ?? []).join(' · ');
  const fileCandidates: GamesFileSearchCandidate[] = fileSearchMut.data?.candidates ?? [];

  return (
    <PageFrame id="games-search-page">
      <div className={styles.page}>
        <header className={styles.head}>
          <div className={styles.headMain}>
            <h1 className="pgf-title">Search</h1>
            <p className={styles.sub}>
              {mode === 'catalog'
                ? 'Search your No-Intro / Redump DAT catalog and live IGDB metadata.'
                : 'Search Prowlarr (Torrent / Usenet) and Soulseek directly for ROMs and disc images.'}
            </p>
          </div>

          <div className={styles.modes} role="tablist" aria-label="What to search">
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'catalog'}
              onClick={() => setMode('catalog')}
            >
              <GridIcon />
              Catalog
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'files'}
              onClick={() => setMode('files')}
            >
              <FileIcon />
              Files
            </button>
          </div>
        </header>

        <form className={styles.searchBox} onSubmit={runSearch} role="search">
          <span className={styles.searchIcon}>
            <SearchIcon />
          </span>
          <input
            type="search"
            className={styles.input}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={
              mode === 'catalog'
                ? 'Search games, franchises, consoles…'
                : 'Search ROM releases on Prowlarr & Soulseek…'
            }
            aria-label="Search games"
          />
          {input ? (
            <button
              type="button"
              className={styles.clear}
              aria-label="Clear search"
              onClick={() => {
                setInput('');
                setDebouncedQuery('');
              }}
            >
              ×
            </button>
          ) : null}
          <select
            className={styles.systemSelect}
            value={system}
            onChange={(e) => setSystem(e.target.value)}
            aria-label="System"
          >
            {mode === 'catalog' ? <option value="">All systems</option> : null}
            {systemOptions.map((s) => (
              <option key={s.code} value={s.code}>
                {s.label}
              </option>
            ))}
          </select>
          <button
            type="submit"
            className={styles.searchSubmit}
            disabled={!input.trim() || catalogSearch.isFetching || fileSearchMut.isPending}
          >
            {catalogSearch.isFetching || fileSearchMut.isPending ? 'Searching…' : 'Search'}
          </button>
        </form>

        {mode === 'files' ? (
          <>
            <div className={styles.filesBar}>
              <span>Sources:</span>
              {(['torrent', 'usenet', 'soulseek'] as const).map((src) => (
                <label key={src} className={styles.sourceToggle}>
                  <input
                    type="checkbox"
                    checked={Boolean(fileSources[src])}
                    onChange={(e) =>
                      setFileSources((prev) => ({ ...prev, [src]: e.target.checked }))
                    }
                  />
                  <span>
                    {src === 'torrent'
                      ? 'Prowlarr Torrent'
                      : src === 'usenet'
                        ? 'Prowlarr Usenet'
                        : 'Soulseek (slskd)'}
                  </span>
                </label>
              ))}
              <span className={styles.servedBy}>
                Every grabbed ROM is DAT hash-verified before filing.
              </span>
            </div>

            {fileSearchMut.isError ? (
              <Notice tone="danger">
                {fileSearchMut.error instanceof Error
                  ? fileSearchMut.error.message
                  : 'File search failed.'}
              </Notice>
            ) : null}

            {fileSearchMut.isPending ? (
              <Skeleton style={{ height: 220, borderRadius: 12 }} />
            ) : fileSearchMut.data ? (
              fileCandidates.length === 0 ? (
                <div className={styles.empty}>
                  <h2 className={styles.emptyTitle}>No releases found</h2>
                  <p className={styles.emptySub}>
                    No Prowlarr or Soulseek matches for “{fileSearchMut.data.query}” on{' '}
                    {fileSearchMut.data.system.toUpperCase()}. Check your Prowlarr indexers or
                    Soulseek connection in Settings → Connections.
                  </p>
                </div>
              ) : (
                <div className={styles.fileList}>
                  {fileCandidates.map((cand) => (
                    <div key={`${cand.source}-${cand.ref_key}`} className={styles.fileRow}>
                      <Badge tone={cand.accepted ? 'success' : 'danger'}>
                        {cand.source === 'soulseek'
                          ? 'Soulseek'
                          : cand.source === 'usenet'
                            ? 'Usenet'
                            : 'Torrent'}
                      </Badge>
                      <div className={styles.fileMain}>
                        <div className={styles.fileTitle} title={cand.release_title}>
                          {cand.release_title}
                        </div>
                        <div className={styles.fileSub}>
                          {cand.indexer_name ? <span>{cand.indexer_name}</span> : null}
                          {cand.username ? <span>Peer: {cand.username}</span> : null}
                          {cand.region ? <span>Region: {cand.region}</span> : null}
                          {cand.format_hint ? (
                            <span>Format: {cand.format_hint.toUpperCase()}</span>
                          ) : null}
                          {cand.is_set_pack ? <span>Cartridge Set Pack</span> : null}
                          {!cand.accepted && cand.reject_reason ? (
                            <span>Rejected: {cand.reject_reason}</span>
                          ) : null}
                        </div>
                      </div>
                      <div className={styles.fileMeta}>
                        {cand.size_bytes > 0 ? <span>{formatBytes(cand.size_bytes)}</span> : null}
                        {cand.seeders > 0 ? <span>· {cand.seeders} seeders</span> : null}
                        <span className={styles.mono}>· score {cand.score}</span>
                      </div>
                      <Button
                        variant="ghost"
                        onClick={() => {
                          void navigator.clipboard?.writeText(cand.release_title);
                          window.showToast?.('Release title copied', 'success');
                        }}
                      >
                        Copy
                      </Button>
                    </div>
                  ))}
                </div>
              )
            ) : (
              <div className={styles.empty}>
                <h2 className={styles.emptyTitle}>Direct file search</h2>
                <p className={styles.emptySub}>
                  Enter a game title and pick a system above to query Prowlarr (Torrent / Usenet)
                  and Soulseek directly. Cartridge systems include No-Intro full-set packs; disc
                  systems search single titles only.
                </p>
              </div>
            )}
          </>
        ) : !debouncedQuery ? (
          <div className={styles.idleStack}>
            {recents.length > 0 ? (
              <section>
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>Recent searches</h2>
                  <button
                    type="button"
                    className={styles.textLink}
                    onClick={() => persistRecents([])}
                  >
                    Clear all
                  </button>
                </div>
                <div className={styles.recentRow}>
                  {recents.map((term) => (
                    <span key={term} className={styles.recentChip}>
                      <button
                        type="button"
                        className={styles.recentBtn}
                        onClick={() => triggerQuery(term)}
                      >
                        <ClockIcon />
                        {term}
                      </button>
                      <button
                        type="button"
                        className={styles.recentRemove}
                        aria-label={`Remove ${term}`}
                        onClick={() => removeRecent(term)}
                      >
                        ×
                      </button>
                    </span>
                  ))}
                </div>
              </section>
            ) : null}

            <section>
              <div className={styles.sectionHead}>
                <h2 className={styles.sectionTitle}>Quick discover</h2>
              </div>
              <div className={styles.filters}>
                {QUICK_DISCOVER.map((term) => (
                  <button
                    key={term}
                    type="button"
                    className={styles.pill}
                    onClick={() => triggerQuery(term)}
                  >
                    {term}
                  </button>
                ))}
              </div>
            </section>

            <section>
              <div className={styles.sectionHead}>
                <h2 className={styles.sectionTitle}>Browse by console</h2>
              </div>
              <div className={styles.consoleGrid}>
                {SUPPORTED_SYSTEMS.slice(0, 10).map((sys) => (
                  <button
                    key={sys.code}
                    type="button"
                    className={styles.consoleTile}
                    onClick={() => triggerQuery(sys.label, sys.code)}
                  >
                    <span className={styles.consoleTileName}>{sys.label}</span>
                    <span className={styles.consoleTileSub}>{sys.era}</span>
                  </button>
                ))}
              </div>
            </section>
          </div>
        ) : catalogSearch.isPending ? (
          <div className={styles.grid}>
            {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => (
              <Skeleton key={i} style={{ height: 270, borderRadius: 12 }} />
            ))}
          </div>
        ) : catalogSearch.isError ? (
          <Notice tone="danger">
            {catalogSearch.error instanceof Error
              ? catalogSearch.error.message
              : 'Search request failed.'}
          </Notice>
        ) : (
          <>
            {catalogSearch.data?.igdb_error ? (
              <Notice tone="warning">
                IGDB search unavailable ({catalogSearch.data.igdb_error}) — showing local DAT
                catalog matches only.
              </Notice>
            ) : null}

            <div className={styles.filters} role="group" aria-label="Filter results">
              {(
                [
                  ['all', 'All', filterCounts.all],
                  ['catalog', 'In DAT Catalog', filterCounts.catalog],
                  ['igdb', 'IGDB', filterCounts.igdb],
                  ['owned', 'Owned', filterCounts.owned],
                  ['missing', 'Missing', filterCounts.missing],
                  ['wishlisted', 'Wishlisted', filterCounts.wishlisted],
                  ['coop', 'Co-op', filterCounts.coop],
                ] as Array<[CatalogFilter, string, number]>
              )
                .filter(([key, , count]) => key === 'all' || count > 0)
                .map(([key, label, count]) => (
                  <button
                    key={key}
                    type="button"
                    className={styles.pill}
                    aria-pressed={catalogFilter === key}
                    onClick={() => setCatalogFilter(key)}
                  >
                    {label}
                    <span className={styles.pillCount}>{count}</span>
                  </button>
                ))}
              {servedBy ? <span className={styles.servedBy}>from {servedBy}</span> : null}
            </div>

            {visibleItems.length === 0 ? (
              <div className={styles.empty}>
                <h2 className={styles.emptyTitle}>No games matched “{debouncedQuery}”</h2>
                <p className={styles.emptySub}>
                  Try broadening your system filter, checking spelling, or switching to{' '}
                  <strong>Files</strong> mode to search Prowlarr and Soulseek directly.
                </p>
              </div>
            ) : (
              <div className={styles.grid}>
                {visibleItems.map((item) => (
                  <PosterCard
                    key={item.key}
                    item={item}
                    actionBusy={wishlistMut.isPending}
                    onOpen={() => {
                      if (item.catalogGameId != null) {
                        void navigate({
                          to: '/games/library/$gameId',
                          params: { gameId: String(item.catalogGameId) },
                        });
                      } else if (item.igdbHit) {
                        setSelectedIgdb(item.igdbHit);
                      }
                    }}
                    onQuickAction={() => {
                      if (item.catalogGameId != null) {
                        if (item.owned || item.wishlisted) {
                          void navigate({
                            to: '/games/library/$gameId',
                            params: { gameId: String(item.catalogGameId) },
                          });
                        } else {
                          wishlistMut.mutate(item.catalogGameId);
                        }
                      } else if (item.igdbHit) {
                        setSelectedIgdb(item.igdbHit);
                      }
                    }}
                  />
                ))}
              </div>
            )}
          </>
        )}

        {selectedIgdb ? (
          <IgdbDetailModal
            hit={selectedIgdb}
            onClose={() => setSelectedIgdb(null)}
            onSearchFiles={jumpToFilesSearch}
            onFollowWatchlist={(hit) => watchMut.mutate(hit)}
            watchBusy={watchMut.isPending}
          />
        ) : null}
      </div>
    </PageFrame>
  );
}
