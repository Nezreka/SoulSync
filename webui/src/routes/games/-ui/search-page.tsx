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

import type { CSSProperties } from 'react';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useState } from 'react';

import { Button } from '@/components/form/form';
import { PageFrame } from '@/components/page-header';
import { Badge, Notice, Skeleton } from '@/components/primitives';
import { copyText } from '@/platform/copy-text';
import { useMyPermissions, usePermMode } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';

import type {
  GamesFileSearchCandidate,
  GamesIgdbSearchHit,
  GamesLibraryItem,
} from '../-games.types';

import {
  addGameToWishlist,
  fetchGamesDashboard,
  gameGetMessage,
  grabGameFile,
  searchGamesCatalog,
  searchGamesFiles,
  wishlistGameTitle,
} from '../-games.api';
import { formatBytes, ownedLabel, initialsFor } from '../-games.format';
import { CONSOLE_BRAND_RGB, ConsoleWordmark } from './console-logos';
import { CoverImg } from './cover-img';
import { GameGetModal, type GameGetTarget } from './game-get-modal';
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
  { code: 'ps3', label: 'PlayStation 3', era: 'Blu-ray Disc' },
  { code: 'psp', label: 'PSP', era: 'Optical Handheld' },
  { code: 'xbox', label: 'Xbox', era: 'Optical Disc' },
  { code: 'xbox360', label: 'Xbox 360', era: 'Optical Disc' },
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
  datAvailable?: boolean;
  linkedIgdbCatalog?: boolean;
  catalogGameId: number | null;
  igdbHit?: GamesIgdbSearchHit;
  catalogHit?: GamesLibraryItem;
}

function normalizeTitleKey(name: string): string {
  return name
    .replace(/\s*\([^)]*\)/g, '')
    .replace(/\s*\[[^\]]*\]/g, '')
    .replace(/[^a-z0-9]+/gi, ' ')
    .trim()
    .toLowerCase();
}

function regionRank(region: string | null | undefined): number {
  const low = (region ?? '').toLowerCase();
  if (!low) return 5;
  if (low.includes('usa')) return 0;
  if (low.includes('world')) return 1;
  if (low.includes('europe')) return 2;
  if (low.includes('japan')) return 3;
  return 4;
}

function canonicalSysCode(code: string | null | undefined): string {
  const c = (code ?? '').trim().toLowerCase();
  if (c === 'ps1') return 'psx';
  if (c === 'gc' || c === 'gcn') return 'gamecube';
  if (c === 'dc') return 'dreamcast';
  if (c === 'x360') return 'xbox360';
  return c;
}

function hydrateCatalogCard(hit: GamesLibraryItem): UnifiedCardItem {
  return {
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
    datAvailable: true,
    catalogGameId: hit.id,
    catalogHit: hit,
  };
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

  const actionLabel = item.owned ? `Open ${item.name}` : `Get ${item.name}`;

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
            <span>{initialsFor(item.name)}</span>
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

  const [picked, setMode] = useState<SearchMode>('catalog');
  // who has to ask for a game doesn't pick its release: the server says no
  const picksReleases = usePermMode('games') === 'download';
  const mode = picksReleases ? picked : 'catalog';
  const [input, setInput] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [system, setSystem] = useState('');
  const [catalogFilter, setCatalogFilter] = useState<CatalogFilter>('all');
  const [sortBy, setSortBy] = useState<SortKey>('relevance');
  const [fileSources, setFileSources] = useState<Record<string, boolean>>({
    torrent: true,
    usenet: true,
    soulseek: true,
  });
  // a release search is for one console: the one the picker shows
  const [fileSystem, setFileSystem] = useState('');
  const [grabbingRef, setGrabbingRef] = useState<string | null>(null);
  const [getModalTarget, setGetModalTarget] = useState<GameGetTarget | null>(null);

  const openGetModal = (item: UnifiedCardItem) => {
    const targetSystem = item.systemCode || item.systems[0]?.code || system || 'snes';
    const titleId =
      item.igdbHit && !item.linkedIgdbCatalog
        ? `igdb-${item.igdbHit.igdb_id}`
        : item.catalogGameId != null
          ? String(item.catalogGameId)
          : item.igdbHit
            ? `igdb-${item.igdbHit.igdb_id}`
            : null;
    setGetModalTarget({
      title: item.name,
      system: targetSystem,
      systemLabel: item.systemLabel,
      titleId,
      catalogGameId: item.catalogGameId,
      igdbId: item.igdbHit?.igdb_id ?? null,
      coverUrl: item.coverUrl,
      summary: item.summary,
      releaseYear: item.releaseYear,
      developer: item.developer,
      genres: item.genres,
      rating: item.rating,
      owned: item.owned,
      romsOwned: item.romsOwned,
      romsTotal: item.romsTotal,
      wishlisted: item.wishlisted,
    });
  };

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
    queryKey: ['games', 'search', 'igdb', debouncedQuery, system],
    queryFn: () => searchGamesCatalog(debouncedQuery, system || undefined, { includeIgdb: true }),
    enabled: mode === 'catalog' && debouncedQuery.length > 0,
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
        system: fileSearchMut.data?.system || filesFor,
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

  const { isAdmin } = useMyPermissions();
  const wishlistMut = useMutation({
    mutationFn: async (item: UnifiedCardItem) => {
      // a member's Get goes by title: games.get decides (add, or a request)
      if (item.catalogGameId != null && isAdmin) {
        const { search } = await addGameToWishlist({
          game_id: item.catalogGameId,
          search_now: true,
        });
        return { mode: 'wishlist' as const, search };
      }
      return wishlistGameTitle({
        name: item.name,
        system: item.systemCode || item.systems[0]?.code || system || 'retro',
        igdb_id: item.igdbHit?.igdb_id ?? null,
        search_now: true,
      });
    },
    onSuccess: (res, item) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      const msg = gameGetMessage(res, item.name);
      window.showToast?.(msg.text, msg.tone);
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not add game to wishlist.',
        'error',
      );
    },
  });

  const { unifiedItems, datCatalogItems } = useMemo(() => {
    const localHits = [...(catalogSearch.data?.results ?? [])].sort((a, b) => {
      if (a.owned !== b.owned) return a.owned ? -1 : 1;
      if (Boolean(a.wishlisted) !== Boolean(b.wishlisted)) return a.wishlisted ? -1 : 1;
      const rDiff = regionRank(a.region) - regionRank(b.region);
      if (rDiff !== 0) return rDiff;
      return a.name.localeCompare(b.name);
    });
    const igdbHits = catalogSearch.data?.igdb_results ?? [];

    // Raw DAT entries (for the explicit "DAT Entries" filter tab).
    const datCards = localHits.map(hydrateCatalogCard);

    if (igdbHits.length === 0) {
      // Offline / no-IGDB fallback: collapse un-owned regional DAT clones 1G1R
      // by clean title + system (preferring owned, wishlisted, then USA -> World -> Europe -> Japan).
      const collapsed: UnifiedCardItem[] = [];
      const seenKey = new Set<string>();
      for (const card of datCards) {
        if (card.owned || card.wishlisted) {
          collapsed.push(card);
          seenKey.add(`${canonicalSysCode(card.systemCode)}:${normalizeTitleKey(card.name)}`);
          continue;
        }
        const k = `${canonicalSysCode(card.systemCode)}:${normalizeTitleKey(card.name)}`;
        if (seenKey.has(k)) continue;
        seenKey.add(k);
        collapsed.push(card);
      }
      return { unifiedItems: collapsed, datCatalogItems: datCards };
    }

    // Index local DAT hits by id and by normalized clean title so we can merge
    // ownership, wishlist, and DAT availability directly onto rich IGDB cards
    // without polluting the primary grid with blank regional DAT clones.
    const localById = new Map<number, GamesLibraryItem>();
    const localByTitle = new Map<string, GamesLibraryItem[]>();
    for (const hit of localHits) {
      localById.set(hit.id, hit);
      const tKey = normalizeTitleKey(hit.name);
      const bucket = localByTitle.get(tKey);
      if (bucket) bucket.push(hit);
      else localByTitle.set(tKey, [hit]);
    }

    const mergedLocalIds = new Set<number>();
    const out: UnifiedCardItem[] = [];

    for (const hit of igdbHits) {
      const card = hydrateIgdbCard(hit);
      const igdbSysSet = new Set(hit.systems.map((s) => canonicalSysCode(s.code)));

      let matchedLocal: GamesLibraryItem | undefined;
      if (hit.catalog_game_id != null) {
        matchedLocal = localById.get(hit.catalog_game_id);
        card.linkedIgdbCatalog = Boolean(matchedLocal);
      }
      if (!matchedLocal) {
        const candidates = localByTitle.get(normalizeTitleKey(hit.name)) ?? [];
        matchedLocal = candidates.find(
          (c) => igdbSysSet.size === 0 || igdbSysSet.has(canonicalSysCode(c.system)),
        );
      }

      if (matchedLocal) {
        mergedLocalIds.add(matchedLocal.id);
        if (matchedLocal.owned || card.owned) {
          card.owned = true;
          card.romsOwned = Math.max(card.romsOwned, matchedLocal.roms_owned);
          card.romsTotal = Math.max(card.romsTotal, matchedLocal.roms_total);
        }
        if (matchedLocal.wishlisted) card.wishlisted = true;
        if (!card.coverUrl && matchedLocal.boxart_url) {
          card.coverUrl = appURL(matchedLocal.boxart_url);
        }
        card.datAvailable = true;
        card.catalogHit = matchedLocal;
        if (card.catalogGameId == null) {
          card.catalogGameId = matchedLocal.id;
          // the catalog game's system, not IGDB's first platform: a card linked
          // to a PlayStation game by name kept "n64" and searched as N64
          card.systemCode = matchedLocal.system;
        } else if (!card.systemCode) {
          card.systemCode = matchedLocal.system;
        }
      }
      out.push(card);
    }

    // Always surface any owned or wishlisted local library games that didn't match IGDB.
    const extraLocal: UnifiedCardItem[] = [];
    for (const hit of localHits) {
      if (mergedLocalIds.has(hit.id)) continue;
      if (!hit.owned && !hit.wishlisted) continue;
      extraLocal.push(hydrateCatalogCard(hit));
    }

    return {
      unifiedItems: [...extraLocal, ...out],
      datCatalogItems: datCards,
    };
  }, [catalogSearch.data]);

  const filterCounts = useMemo(
    () => ({
      all: unifiedItems.length,
      catalog: datCatalogItems.length,
      igdb: unifiedItems.filter((i) => i.source === 'igdb').length,
      owned: unifiedItems.filter((i) => i.owned).length,
      missing: unifiedItems.filter((i) => !i.owned).length,
      wishlisted: unifiedItems.filter((i) => i.wishlisted).length,
      coop: unifiedItems.filter((i) => i.coop).length,
    }),
    [unifiedItems, datCatalogItems],
  );

  const visibleItems = useMemo(() => {
    let list = catalogFilter === 'catalog' ? datCatalogItems : unifiedItems;
    switch (catalogFilter) {
      case 'catalog':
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
  }, [unifiedItems, datCatalogItems, catalogFilter, sortBy]);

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
  const filesFor = fileSystem || system || systemOptions[0].code;

  const openTitlePage = (item: UnifiedCardItem) => {
    const targetSystem = item.systemCode || item.systems[0]?.code || system || 'retro';
    if (item.igdbHit && !item.linkedIgdbCatalog) {
      void navigate({
        to: '/games/$system/$titleId',
        params: { system: targetSystem, titleId: `igdb-${item.igdbHit.igdb_id}` },
      });
    } else if (item.catalogGameId != null) {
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
    if (mode === 'catalog') {
      setDebouncedQuery(trimmed);
      setCatalogFilter('all');
    } else {
      const enabledSources = Object.entries(fileSources)
        .filter(([, on]) => on)
        .map(([k]) => k);
      fileSearchMut.mutate({
        query: trimmed,
        system: filesFor,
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

  const showingResults = Boolean(debouncedQuery);
  const resultsPending = catalogSearch.isPending;
  const resultsError = catalogSearch.error;
  const isResultsError = catalogSearch.isError;
  const servedBy = (catalogSearch.data?.served_by ?? []).join(' · ');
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

          {picksReleases ? (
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
          ) : null}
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
            value={mode === 'files' ? filesFor : system}
            onChange={(e) => {
              setSystem(e.target.value);
              setFileSystem(e.target.value);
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
                            copyText(cand.release_title, 'Release title copied');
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
                {SUPPORTED_SYSTEMS.map((sys) => (
                  <Link
                    key={sys.code}
                    to="/games/$system"
                    params={{ system: sys.code }}
                    className={styles.consoleTile}
                    style={
                      {
                        '--console-rgb': CONSOLE_BRAND_RGB[sys.code] ?? '139, 92, 246',
                      } as CSSProperties
                    }
                    aria-label={sys.label}
                    title={sys.label}
                  >
                    <ConsoleWordmark code={sys.code} className={styles.consoleWordmark} />
                  </Link>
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
            {catalogSearch.data?.igdb_error ? (
              <Notice tone="warning">
                {catalogSearch.data.igdb_error}, so these are only the matches in your own catalog.
              </Notice>
            ) : null}

            {(catalogSearch.data?.companies?.length ?? 0) > 0 ? (
              <section className={styles.companyShelf} aria-label="Developers and publishers">
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>Developers & Publishers</h2>
                </div>
                <div className={styles.companyStrip}>
                  {(catalogSearch.data?.companies ?? []).map((comp) => (
                    <Link
                      key={comp.igdb_id ?? comp.name}
                      to="/games/company/$name"
                      params={{ name: comp.name }}
                      className={styles.companyCard}
                    >
                      <span
                        className={`${styles.companyLogo} ${!comp.logo_url ? styles.companyLogoFallback : ''}`}
                      >
                        <CoverImg
                          src={comp.logo_url}
                          alt=""
                          loading="lazy"
                          fallback={initialsFor(comp.name)}
                        />
                      </span>
                      <span className={styles.companyInfo}>
                        <span className={styles.companyName}>{comp.name}</span>
                        <span className={styles.companySub}>
                          {comp.parent_name
                            ? `Subsidiary of ${comp.parent_name}`
                            : comp.game_count > 0
                              ? `${comp.game_count} game${comp.game_count === 1 ? '' : 's'}`
                              : 'Game Studio'}
                        </span>
                      </span>
                    </Link>
                  ))}
                </div>
              </section>
            ) : null}

            <div className={styles.filters} role="group" aria-label="Filter results">
              {(
                [
                  ['all', 'All', filterCounts.all],
                  ['igdb', 'IGDB', filterCounts.igdb],
                  ['owned', 'Owned', filterCounts.owned],
                  ['missing', 'Missing', filterCounts.missing],
                  ['wishlisted', 'Wishlisted', filterCounts.wishlisted],
                  ['coop', 'Co-op', filterCounts.coop],
                  ['catalog', 'DAT Entries', filterCounts.catalog],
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
                      <CoverImg
                        src={spotlightItem.coverUrl}
                        alt=""
                        fallback={
                          <div className={styles.posterPh}>{initialsFor(spotlightItem.name)}</div>
                        }
                      />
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
                      <Button variant="primary" onClick={() => openGetModal(spotlightItem)}>
                        ⤓ Get
                      </Button>
                      <Button variant="secondary" onClick={() => openTitlePage(spotlightItem)}>
                        Open page
                      </Button>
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
                          if (item.owned) {
                            openTitlePage(item);
                          } else {
                            openGetModal(item);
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
        <GameGetModal target={getModalTarget} onClose={() => setGetModalTarget(null)} />
      </div>
    </PageFrame>
  );
}
