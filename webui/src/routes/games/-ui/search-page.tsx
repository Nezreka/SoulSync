/**
 * Games Search page (/games/search).
 *
 * Best-in-class parity with Music (/search) and Video search:
 *   - Header row with Catalog | Files ModeTabs switcher
 *   - Hero search bar with live debounced search, clear ×, and System picker
 *   - Idle state: Recent searches chips, Quick Discover pills, Browse by Console
 *     logo tiles (opens real top-rated IGDB classics per console!)
 *   - Catalog results: Top-Result Spotlight hero card + FilterPills with live
 *     counts + Sort dropdown + 3:4 boxart poster grid with console badges,
 *     ratings, one-click wishlist/follow, and direct navigation to /games/$system/$titleId
 *   - Files mode: searches Prowlarr (Torrent/Usenet) & Soulseek using your
 *     Download Hierarchy priority, with live Grab buttons on accepted releases
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useState } from 'react';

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
  browseGamesConsole,
  fetchGamesDashboard,
  grabGameFile,
  searchGamesCatalog,
  searchGamesFiles,
  wishlistGameTitle,
} from '../-games.api';
import { formatBytes, ownedLabel } from '../-games.format';
import { ConsoleLogo } from './console-logos';
import styles from './games-search.module.css';

type SearchMode = 'catalog' | 'files';
type CatalogFilter = 'all' | 'catalog' | 'igdb' | 'owned' | 'missing' | 'wishlisted' | 'coop';
type SortKey = 'relevance' | 'rating' | 'newest' | 'oldest' | 'title';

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
  summary: string | null;
  coverUrl: string | null;
  systemLabel: string;
  systemCode: string | null;
  systems: Array<{ code: string; label: string }>;
  releaseDate: string | null;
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
        : `Wishlist / follow ${item.name}`;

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

function hydrateIgdbCard(hit: GamesIgdbSearchHit): UnifiedCardItem {
  return {
    key: `igdb-${hit.igdb_id}`,
    source: 'igdb',
    name: hit.name,
    summary: hit.summary,
    coverUrl: hit.cover_url,
    systemLabel: hit.systems[0]?.label || 'Retro',
    systemCode: hit.catalog_system,
    systems: hit.systems,
    releaseDate: hit.release_date,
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
  };
}

export function GamesSearchPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [mode, setMode] = useState<SearchMode>('catalog');
  const [input, setInput] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [browseSystem, setBrowseSystem] = useState<string | null>(null);
  const [system, setSystem] = useState('');
  const [catalogFilter, setCatalogFilter] = useState<CatalogFilter>('all');
  const [sortBy, setSortBy] = useState<SortKey>('relevance');
  const [fileSources, setFileSources] = useState<Record<string, boolean>>({
    torrent: true,
    usenet: true,
    soulseek: true,
  });
  const [grabbingRef, setGrabbingRef] = useState<string | null>(null);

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

  useEffect(() => {
    if (mode !== 'catalog') return;
    const trimmed = input.trim();
    if (!trimmed) {
      setDebouncedQuery('');
      return;
    }
    setBrowseSystem(null);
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

  const consoleBrowse = useQuery({
    queryKey: ['games', 'browse', browseSystem],
    queryFn: () => browseGamesConsole(browseSystem as string, 24),
    enabled: mode === 'catalog' && !debouncedQuery && Boolean(browseSystem),
  });

  const fileSearchMut = useMutation({
    mutationFn: (vars: { query: string; system: string; sources: string[] }) =>
      searchGamesFiles(vars),
  });

  const grabMut = useMutation({
    mutationFn: (cand: GamesFileSearchCandidate) => {
      setGrabbingRef(cand.ref_key);
      return grabGameFile({
        ref_key: cand.ref_key,
        system: fileSearchMut.data?.system || system || 'snes',
        title: fileSearchMut.data?.query || cand.release_title,
      });
    },
    onSuccess: (res) => {
      setGrabbingRef(null);
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.reason || (res.outcome === 'grabbed' ? 'Download started.' : 'Could not grab release.'),
        res.outcome === 'grabbed' ? 'success' : 'error',
      );
    },
    onError: (err) => {
      setGrabbingRef(null);
      window.showToast?.(err instanceof Error ? err.message : 'Grab failed.', 'error');
    },
  });

  const wishlistMut = useMutation({
    mutationFn: (item: UnifiedCardItem) => {
      if (item.catalogGameId != null) {
        return addGameToWishlist({ game_id: item.catalogGameId, search_now: true }).then((r) => ({
          mode: 'wishlist' as const,
          search: r.search,
        }));
      }
      return wishlistGameTitle({
        name: item.name,
        system: item.systemCode || item.systems[0]?.code || system || 'retro',
        igdb_id: item.igdbHit?.igdb_id ?? null,
        search_now: true,
      });
    },
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      if (res.mode === 'watchlist') {
        window.showToast?.(
          'Added to Games Watchlist (will auto-wishlist once this system DAT matches).',
          'success',
        );
      } else {
        window.showToast?.(
          res.search?.outcome === 'grabbed'
            ? 'Added to wishlist & started download.'
            : 'Added to Games Wishlist.',
          'success',
        );
      }
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not add game to wishlist.',
        'error',
      );
    },
  });

  const unifiedItems: UnifiedCardItem[] = useMemo(() => {
    if (!debouncedQuery && browseSystem) {
      return (consoleBrowse.data?.results ?? []).map(hydrateIgdbCard);
    }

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
        summary: null,
        coverUrl: hit.boxart_url ? appURL(hit.boxart_url) : null,
        systemLabel: hit.system.toUpperCase(),
        systemCode: hit.system,
        systems: [{ code: hit.system, label: hit.system.toUpperCase() }],
        releaseDate: null,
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
        const existing = out.find((c) => c.catalogGameId === hit.catalog_game_id);
        if (existing) {
          if (!existing.coverUrl && hit.cover_url) existing.coverUrl = hit.cover_url;
          existing.summary = hit.summary;
          existing.rating = hit.rating;
          existing.releaseDate = hit.release_date;
          existing.releaseYear = yearOf(hit.release_date);
          existing.developer = hit.developer;
          existing.genres = hit.genres;
          existing.ageRating = hit.age_rating;
          existing.coop = hit.coop;
          existing.igdbHit = hit;
        }
        continue;
      }
      out.push(hydrateIgdbCard(hit));
    }

    return out;
  }, [debouncedQuery, browseSystem, consoleBrowse.data, catalogSearch.data]);

  const filterCounts = useMemo(
    () => ({
      all: unifiedItems.length,
      catalog: unifiedItems.filter((i) => i.source === 'catalog' || i.catalogGameId != null).length,
      igdb: unifiedItems.filter((i) => i.source === 'igdb').length,
      owned: unifiedItems.filter((i) => i.owned).length,
      missing: unifiedItems.filter((i) => !i.owned).length,
      wishlisted: unifiedItems.filter((i) => i.wishlisted).length,
      coop: unifiedItems.filter((i) => i.coop).length,
    }),
    [unifiedItems],
  );

  const visibleItems = useMemo(() => {
    let list = unifiedItems;
    switch (catalogFilter) {
      case 'catalog':
        list = list.filter((i) => i.source === 'catalog' || i.catalogGameId != null);
        break;
      case 'igdb':
        list = list.filter((i) => i.source === 'igdb');
        break;
      case 'owned':
        list = list.filter((i) => i.owned);
        break;
      case 'missing':
        list = list.filter((i) => !i.owned);
        break;
      case 'wishlisted':
        list = list.filter((i) => i.wishlisted);
        break;
      case 'coop':
        list = list.filter((i) => i.coop);
        break;
      default:
        break;
    }
    if (sortBy === 'relevance') return list;
    const copy = [...list];
    if (sortBy === 'rating') {
      copy.sort((a, b) => (b.rating ?? -1) - (a.rating ?? -1));
    } else if (sortBy === 'newest') {
      copy.sort((a, b) => (b.releaseDate ?? '').localeCompare(a.releaseDate ?? ''));
    } else if (sortBy === 'oldest') {
      copy.sort((a, b) => (a.releaseDate ?? '9999').localeCompare(b.releaseDate ?? '9999'));
    } else if (sortBy === 'title') {
      copy.sort((a, b) => a.name.localeCompare(b.name));
    }
    return copy;
  }, [unifiedItems, catalogFilter, sortBy]);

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

  const openTitlePage = (item: UnifiedCardItem) => {
    const targetSystem =
      item.systemCode || item.systems[0]?.code || browseSystem || system || 'retro';
    if (item.catalogGameId != null) {
      void navigate({
        to: '/games/$system/$titleId',
        params: { system: targetSystem, titleId: String(item.catalogGameId) },
      });
    } else if (item.igdbHit) {
      void navigate({
        to: '/games/$system/$titleId',
        params: { system: targetSystem, titleId: `igdb-${item.igdbHit.igdb_id}` },
      });
    }
  };

  const runSearch = (e?: React.FormEvent) => {
    e?.preventDefault();
    const trimmed = input.trim();
    if (!trimmed) return;
    recordRecent(trimmed);
    setBrowseSystem(null);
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
    setBrowseSystem(null);
    setInput(term);
    if (sysCode !== undefined) setSystem(sysCode);
    setCatalogFilter('all');
    recordRecent(term);
    setDebouncedQuery(term);
  };

  const openConsoleBrowse = (sysCode: string) => {
    setInput('');
    setDebouncedQuery('');
    setSystem(sysCode);
    setBrowseSystem(sysCode);
    setCatalogFilter('all');
    setSortBy('rating');
  };

  const activeBrowseMeta = browseSystem
    ? SUPPORTED_SYSTEMS.find((s) => s.code === browseSystem)
    : null;
  const showingResults = Boolean(debouncedQuery || browseSystem);
  const resultsPending = debouncedQuery ? catalogSearch.isPending : consoleBrowse.isPending;
  const resultsError = debouncedQuery ? catalogSearch.error : consoleBrowse.error;
  const isResultsError = debouncedQuery ? catalogSearch.isError : consoleBrowse.isError;
  const servedBy = debouncedQuery
    ? (catalogSearch.data?.served_by ?? []).join(' · ')
    : browseSystem
      ? 'IGDB Top Rated'
      : '';
  const fileCandidates: GamesFileSearchCandidate[] = fileSearchMut.data?.candidates ?? [];

  // Spotlight the #1 match on text searches (when sorting by relevance with >=2 hits)
  const spotlightItem =
    debouncedQuery && catalogFilter === 'all' && sortBy === 'relevance' && visibleItems.length > 0
      ? visibleItems[0]
      : null;
  const gridItems = spotlightItem ? visibleItems.slice(1) : visibleItems;

  return (
    <PageFrame id="games-search-page">
      <div className={styles.page}>
        <header className={styles.head}>
          <div className={styles.headMain}>
            <h1 className="pgf-title">Search</h1>
            <p className={styles.sub}>
              {mode === 'catalog'
                ? 'Search your No-Intro / Redump DAT catalog and live IGDB metadata.'
                : 'Search Prowlarr (Torrent / Usenet) and Soulseek directly in your Download Hierarchy order.'}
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
          {input || browseSystem ? (
            <button
              type="button"
              className={styles.clear}
              aria-label="Clear search"
              onClick={() => {
                setInput('');
                setDebouncedQuery('');
                setBrowseSystem(null);
              }}
            >
              ×
            </button>
          ) : null}
          <select
            className={styles.systemSelect}
            value={system}
            onChange={(e) => {
              const next = e.target.value;
              setSystem(next);
              if (browseSystem) {
                setBrowseSystem(next || null);
              }
            }}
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
                Ranked by Settings → Downloads → Sources → Games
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
                    {fileSearchMut.data.system.toUpperCase()}. Check your indexers and source
                    priority in Settings → Downloads → Sources → Games.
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
                      <div style={{ display: 'flex', gap: 6 }}>
                        {cand.accepted ? (
                          <Button
                            variant="primary"
                            disabled={grabMut.isPending && grabbingRef === cand.ref_key}
                            onClick={() => grabMut.mutate(cand)}
                          >
                            {grabMut.isPending && grabbingRef === cand.ref_key
                              ? 'Grabbing…'
                              : 'Grab'}
                          </Button>
                        ) : null}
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
                    </div>
                  ))}
                </div>
              )
            ) : (
              <div className={styles.empty}>
                <h2 className={styles.emptyTitle}>Direct file search</h2>
                <p className={styles.emptySub}>
                  Enter a game title and pick a system above to query Prowlarr (Torrent / Usenet)
                  and Soulseek directly and grab verified releases.
                </p>
              </div>
            )}
          </>
        ) : !showingResults ? (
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
                {SUPPORTED_SYSTEMS.slice(0, 14).map((sys) => (
                  <button
                    key={sys.code}
                    type="button"
                    className={styles.consoleTile}
                    onClick={() => openConsoleBrowse(sys.code)}
                  >
                    <span className={styles.consoleLogoWrap}>
                      <ConsoleLogo code={sys.code} size={36} />
                    </span>
                    <span className={styles.consoleTileText}>
                      <span className={styles.consoleTileName}>{sys.label}</span>
                      <span className={styles.consoleTileSub}>{sys.era}</span>
                    </span>
                  </button>
                ))}
              </div>
            </section>
          </div>
        ) : resultsPending ? (
          <div className={styles.grid}>
            {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => (
              <Skeleton key={i} style={{ height: 270, borderRadius: 12 }} />
            ))}
          </div>
        ) : isResultsError ? (
          <Notice tone="danger">
            {resultsError instanceof Error ? resultsError.message : 'Search request failed.'}
          </Notice>
        ) : (
          <>
            {activeBrowseMeta ? (
              <div className={styles.browseBanner}>
                <div className={styles.browseBannerMain}>
                  <span className={styles.consoleLogoWrap}>
                    <ConsoleLogo code={activeBrowseMeta.code} size={36} />
                  </span>
                  <div>
                    <h2 className={styles.browseBannerTitle}>
                      Top {activeBrowseMeta.label} Classics
                    </h2>
                    <p className={styles.browseBannerSub}>
                      Highest-rated {activeBrowseMeta.era.toLowerCase()} titles from IGDB — click
                      any title to open its dedicated page.
                    </p>
                  </div>
                </div>
                <Button
                  variant="secondary"
                  onClick={() => {
                    setBrowseSystem(null);
                    setSystem('');
                  }}
                >
                  ← All consoles
                </Button>
              </div>
            ) : null}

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
              <select
                className={styles.sortSelect}
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as SortKey)}
                aria-label="Sort results"
              >
                <option value="relevance">Sort: Relevance</option>
                <option value="rating">Sort: Top rated</option>
                <option value="newest">Sort: Newest</option>
                <option value="oldest">Sort: Oldest</option>
                <option value="title">Sort: A–Z</option>
              </select>
              {servedBy ? <span className={styles.servedBy}>from {servedBy}</span> : null}
            </div>

            {visibleItems.length === 0 ? (
              <div className={styles.empty}>
                <h2 className={styles.emptyTitle}>
                  {debouncedQuery
                    ? `No games matched “${debouncedQuery}”`
                    : 'No titles returned for this console'}
                </h2>
                <p className={styles.emptySub}>
                  Try broadening your system filter or switching to <strong>Files</strong> mode to
                  search Prowlarr and Soulseek directly.
                </p>
              </div>
            ) : (
              <>
                {spotlightItem ? (
                  <div
                    className={styles.spotlight}
                    role="button"
                    tabIndex={0}
                    onClick={() => openTitlePage(spotlightItem)}
                    onKeyDown={(e) => {
                      if (e.target !== e.currentTarget) return;
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        openTitlePage(spotlightItem);
                      }
                    }}
                  >
                    {spotlightItem.coverUrl ? (
                      <div
                        className={styles.spotlightBg}
                        style={{ backgroundImage: `url('${spotlightItem.coverUrl}')` }}
                        aria-hidden="true"
                      />
                    ) : null}
                    <div className={styles.spotlightCover}>
                      {spotlightItem.coverUrl ? (
                        <img src={spotlightItem.coverUrl} alt="" />
                      ) : (
                        <div className={styles.posterPh}>{initials(spotlightItem.name)}</div>
                      )}
                    </div>
                    <div className={styles.spotlightBody}>
                      <div className={styles.spotlightEyebrow}>
                        <span>Top result</span>
                        {spotlightItem.rating != null ? (
                          <span>★ {Math.round(spotlightItem.rating)}</span>
                        ) : null}
                        {spotlightItem.releaseYear ? (
                          <span>{spotlightItem.releaseYear}</span>
                        ) : null}
                        {spotlightItem.developer ? <span>{spotlightItem.developer}</span> : null}
                      </div>
                      <h2 className={styles.spotlightTitle}>{spotlightItem.name}</h2>
                      {spotlightItem.summary ? (
                        <p className={styles.spotlightSummary}>{spotlightItem.summary}</p>
                      ) : null}
                      <div className={styles.cardTags}>
                        {spotlightItem.systems.slice(0, 5).map((s) => (
                          <span key={s.code} className={styles.miniTag}>
                            {s.label}
                          </span>
                        ))}
                        {spotlightItem.genres.slice(0, 3).map((g) => (
                          <span key={g} className={styles.miniTag}>
                            {g}
                          </span>
                        ))}
                      </div>
                    </div>
                    <div className={styles.spotlightActions} onClick={(e) => e.stopPropagation()}>
                      <Button variant="primary" onClick={() => openTitlePage(spotlightItem)}>
                        Open page
                      </Button>
                      {!spotlightItem.owned && !spotlightItem.wishlisted ? (
                        <Button
                          variant="secondary"
                          disabled={wishlistMut.isPending}
                          onClick={() => wishlistMut.mutate(spotlightItem)}
                        >
                          {spotlightItem.catalogGameId != null ? '+ Wishlist' : 'Follow / Wishlist'}
                        </Button>
                      ) : null}
                    </div>
                  </div>
                ) : null}

                {gridItems.length > 0 ? (
                  <div className={styles.grid}>
                    {gridItems.map((item) => (
                      <PosterCard
                        key={item.key}
                        item={item}
                        actionBusy={wishlistMut.isPending}
                        onOpen={() => openTitlePage(item)}
                        onQuickAction={() => {
                          if (!item.owned && !item.wishlisted) {
                            wishlistMut.mutate(item);
                          } else {
                            openTitlePage(item);
                          }
                        }}
                      />
                    ))}
                  </div>
                ) : null}
              </>
            )}
          </>
        )}
      </div>
    </PageFrame>
  );
}
