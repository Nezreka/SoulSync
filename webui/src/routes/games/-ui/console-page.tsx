/**
 * Dedicated Console Hub page (/games/$system).
 *
 * Best-in-class console destination on desktop and mobile:
 *   - Top breadcrumb + scrollable quick console switcher
 *   - Cinematic hero with pure console wordmark, brand glow, console era/spec
 *     pills, collection completeness card, and quick actions
 *   - Live in-console search (DAT + IGDB strictly scoped to this console)
 *   - Your Owned Games shelf with 1-click Play
 *   - Essential Classics spotlight row (swipeable carousel on mobile)
 *   - Genre filter pills (scrollable strip on mobile) + Co-op / Owned toggles
 *     + Sort + 3:4 boxart poster grid linking to /games/$system/$titleId
 *   - Emulation & Hardware Readiness panel (Cores + 1-click install, BIOS
 *     checklist, supported ROM/disc formats)
 */

import type { CSSProperties } from 'react';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useState } from 'react';

import { Button } from '@/components/form/form';
import { PageFrame } from '@/components/page-header';
import { Badge, Notice, Skeleton } from '@/components/primitives';
import { useMyPermissions } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';

import type { GamesIgdbSearchHit, GamesLibraryItem } from '../-games.types';

import {
  addGamesWatch,
  addGameToWishlist,
  fetchGameConsoleHub,
  gameGetMessage,
  installGamesCore,
  searchGamesCatalog,
  startGameSession,
  wishlistGameTitle,
} from '../-games.api';
import { ownedLabel } from '../-games.format';
import { CONSOLE_BRAND_RGB, ConsoleWordmark } from './console-logos';
import styles from './console-page.module.css';
import { GameGetModal, type GameGetTarget } from './game-get-modal';

type SortKey = 'rating' | 'newest' | 'oldest' | 'title';

const CONSOLE_SWITCHER: Array<{ code: string; label: string }> = [
  { code: 'snes', label: 'SNES' },
  { code: 'nes', label: 'NES' },
  { code: 'n64', label: 'N64' },
  { code: 'gba', label: 'GBA' },
  { code: 'gbc', label: 'GBC' },
  { code: 'gb', label: 'GB' },
  { code: 'nds', label: 'DS' },
  { code: 'gamecube', label: 'GameCube' },
  { code: 'genesis', label: 'Genesis' },
  { code: 'dreamcast', label: 'Dreamcast' },
  { code: 'saturn', label: 'Saturn' },
  { code: 'psx', label: 'PS1' },
  { code: 'ps2', label: 'PS2' },
  { code: 'ps3', label: 'PS3' },
  { code: 'psp', label: 'PSP' },
  { code: 'xbox', label: 'Xbox' },
  { code: 'xbox360', label: 'Xbox 360' },
];

interface ConsoleGameCard {
  key: string;
  source: 'catalog' | 'igdb';
  name: string;
  summary: string | null;
  coverUrl: string | null;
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
  igdbId: number | null;
}

function yearOf(dateStr: string | null | undefined): string | null {
  if (!dateStr) return null;
  const match = /^(\d{4})/.exec(dateStr);
  return match ? match[1] : null;
}

function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  return (
    words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? '?').slice(0, 2)
  ).toUpperCase();
}

/** a cover, or the name's letters: a picture that won't load isn't a broken one on the page */
function Cover({ url, name }: { url: string | null | undefined; name: string }) {
  const [failed, setFailed] = useState<string | null>(null);
  if (!url || failed === url) return <span>{initials(name)}</span>;
  return <img src={url} alt="" loading="lazy" onError={() => setFailed(url)} />;
}

function fromIgdbHit(hit: GamesIgdbSearchHit): ConsoleGameCard {
  return {
    key: `igdb-${hit.igdb_id}`,
    source: 'igdb',
    name: hit.name,
    summary: hit.summary,
    coverUrl: hit.cover_url,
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
    igdbId: hit.igdb_id,
  };
}

function fromCatalogItem(item: GamesLibraryItem): ConsoleGameCard {
  return {
    key: `cat-${item.id}`,
    source: 'catalog',
    name: item.name,
    summary: null,
    coverUrl: item.boxart_url ? appURL(item.boxart_url) : null,
    releaseDate: null,
    releaseYear: null,
    developer: item.region || null,
    genres: [],
    rating: null,
    ageRating: null,
    coop: false,
    owned: item.owned,
    romsOwned: item.roms_owned,
    romsTotal: item.roms_total,
    wishlisted: Boolean(item.wishlisted),
    catalogGameId: item.id,
    igdbId: null,
  };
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

function ConsolePosterCard({
  card,
  onOpen,
  onAction,
  busy,
}: {
  card: ConsoleGameCard;
  onOpen: () => void;
  onAction: () => void;
  busy: boolean;
}) {
  const [imgFailed, setImgFailed] = useState(false);
  const showImg = Boolean(card.coverUrl) && !imgFailed;

  const badge = card.owned
    ? { label: 'Owned', cls: styles.chipOwned }
    : card.romsOwned > 0
      ? {
          label: ownedLabel({
            owned: card.owned,
            roms_owned: card.romsOwned,
            roms_total: card.romsTotal,
          }),
          cls: '',
        }
      : card.wishlisted
        ? { label: 'Wishlisted', cls: styles.chipWish }
        : null;

  const metaParts = [card.releaseYear, card.developer || card.genres[0] || null].filter(Boolean);
  const actionLabel = card.owned ? `Open ${card.name}` : `Get ${card.name}`;

  return (
    <div
      className={styles.card}
      role="button"
      tabIndex={0}
      aria-label={card.name}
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
            src={card.coverUrl as string}
            alt=""
            loading="lazy"
            onError={() => setImgFailed(true)}
          />
        ) : (
          <div className={styles.posterPh} aria-hidden="true">
            {initials(card.name)}
          </div>
        )}

        <div className={styles.posterTop}>
          {badge ? (
            <span className={`${styles.chipDark} ${badge.cls}`}>{badge.label}</span>
          ) : (
            <span />
          )}
          {card.rating != null ? (
            <span className={styles.chipDark}>★ {Math.round(card.rating)}</span>
          ) : null}
        </div>

        <button
          type="button"
          className={styles.coverAction}
          data-pinned={card.wishlisted ? 'true' : undefined}
          aria-label={actionLabel}
          title={actionLabel}
          disabled={busy}
          onClick={(e) => {
            e.stopPropagation();
            onAction();
          }}
        >
          {card.owned ? <PlayIcon /> : card.wishlisted ? <CheckIcon /> : <PlusIcon />}
        </button>
      </div>

      <span className={styles.cardTitle}>{card.name}</span>
      {metaParts.length > 0 ? (
        <span className={styles.cardMeta}>{metaParts.join(' · ')}</span>
      ) : null}

      {card.genres.length > 0 || card.coop || card.ageRating ? (
        <div className={styles.cardTags}>
          {card.genres.slice(0, 2).map((g) => (
            <span key={g} className={styles.miniTag}>
              {g}
            </span>
          ))}
          {card.coop ? <span className={styles.miniTag}>Co-op</span> : null}
          {card.ageRating ? <span className={styles.miniTag}>{card.ageRating}</span> : null}
        </div>
      ) : null}
    </div>
  );
}

export function GameConsolePage({ system }: { system: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [getModalTarget, setGetModalTarget] = useState<GameGetTarget | null>(null);

  const [queryInput, setQueryInput] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [selectedGenre, setSelectedGenre] = useState<string>('all');
  const [coopOnly, setCoopOnly] = useState(false);
  const [ownedOnly, setOwnedOnly] = useState(false);
  const [sortBy, setSortBy] = useState<SortKey>('rating');
  const [installingCoreId, setInstallingCoreId] = useState<string | null>(null);

  // Reset filters when navigating between consoles
  useEffect(() => {
    setQueryInput('');
    setDebouncedQuery('');
    setSelectedGenre('all');
    setCoopOnly(false);
    setOwnedOnly(false);
    setSortBy('rating');
    setGetModalTarget(null);
  }, [system]);

  useEffect(() => {
    const trimmed = queryInput.trim();
    if (!trimmed) {
      setDebouncedQuery('');
      return;
    }
    const timer = window.setTimeout(() => setDebouncedQuery(trimmed), 280);
    return () => window.clearTimeout(timer);
  }, [queryInput]);

  const hub = useQuery({
    queryKey: ['games', 'console', system],
    queryFn: () => fetchGameConsoleHub(system, 36),
  });

  const canonicalCode = hub.data?.console.code || system.toLowerCase();
  const brandRgb = CONSOLE_BRAND_RGB[canonicalCode] ?? '139, 92, 246';

  const scopedSearch = useQuery({
    queryKey: ['games', 'console-search', canonicalCode, debouncedQuery],
    queryFn: () => searchGamesCatalog(debouncedQuery, canonicalCode, { includeIgdb: true }),
    enabled: debouncedQuery.length > 0,
  });

  const { isAdmin } = useMyPermissions();
  const wishlistMut = useMutation({
    mutationFn: (card: ConsoleGameCard) => {
      // a member's Get goes by title: games.get decides (add, or a request)
      if (card.catalogGameId != null && isAdmin) {
        return addGameToWishlist({ game_id: card.catalogGameId, search_now: true }).then((r) => ({
          mode: 'wishlist' as const,
          search: r.search,
        }));
      }
      return wishlistGameTitle({
        name: card.name,
        system: canonicalCode,
        igdb_id: card.igdbId,
        search_now: true,
      });
    },
    onSuccess: (res, card) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      const msg = gameGetMessage(res, card.name);
      window.showToast?.(msg.text, msg.tone);
    },
    onError: (err) => {
      window.showToast?.(err instanceof Error ? err.message : 'Wishlist request failed.', 'error');
    },
  });

  const watchlistConsoleMut = useMutation({
    mutationFn: () =>
      addGamesWatch({
        kind: 'dat_watch',
        target: hub.data?.console.short_name || canonicalCode.toUpperCase(),
        system: hub.data?.console.spec_code || canonicalCode,
        auto_wishlist: true,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.(
        `Added ${hub.data?.console.short_name || system.toUpperCase()} DAT watch to your Watchlist.`,
        'success',
      );
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not add console to Watchlist.',
        'error',
      );
    },
  });

  const playMut = useMutation({
    mutationFn: (gameId: number) =>
      startGameSession({ game_id: gameId, client_kind: 'desktop', instant_resume: true }),
    onSuccess: (res) => {
      void navigate({
        to: '/games/play/$sessionId',
        params: { sessionId: res.session.id },
      });
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not start play session.',
        'error',
      );
    },
  });

  const installCoreMut = useMutation({
    mutationFn: (coreId: string) => {
      setInstallingCoreId(coreId);
      return installGamesCore(coreId);
    },
    onSuccess: (res) => {
      setInstallingCoreId(null);
      void queryClient.invalidateQueries({ queryKey: ['games', 'console', system] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'cores'] });
      window.showToast?.(`Installed ${res.core.display_name}.`, 'success');
    },
    onError: (err) => {
      setInstallingCoreId(null);
      window.showToast?.(err instanceof Error ? err.message : 'Core install failed.', 'error');
    },
  });

  const baseCards: ConsoleGameCard[] = useMemo(() => {
    if (debouncedQuery) {
      const localHits = scopedSearch.data?.results ?? [];
      const igdbHits = scopedSearch.data?.igdb_results ?? [];
      const seenCatalog = new Set<number>();
      const merged: ConsoleGameCard[] = [];
      for (const hit of localHits) {
        seenCatalog.add(hit.id);
        merged.push(fromCatalogItem(hit));
      }
      for (const hit of igdbHits) {
        if (hit.catalog_game_id != null && seenCatalog.has(hit.catalog_game_id)) {
          const existing = merged.find((c) => c.catalogGameId === hit.catalog_game_id);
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
            existing.igdbId = hit.igdb_id;
          }
          continue;
        }
        merged.push(fromIgdbHit(hit));
      }
      return merged;
    }

    const igdbGames = hub.data?.games ?? [];
    if (igdbGames.length > 0) {
      return igdbGames.map(fromIgdbHit);
    }
    return (hub.data?.catalog_items ?? []).map(fromCatalogItem);
  }, [debouncedQuery, scopedSearch.data, hub.data]);

  const filteredCards = useMemo(() => {
    let list = baseCards;
    if (selectedGenre !== 'all') {
      list = list.filter((c) => c.genres.includes(selectedGenre));
    }
    if (coopOnly) {
      list = list.filter((c) => c.coop);
    }
    if (ownedOnly) {
      list = list.filter((c) => c.owned);
    }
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
  }, [baseCards, selectedGenre, coopOnly, ownedOnly, sortBy]);

  const showSpotlight =
    !debouncedQuery &&
    selectedGenre === 'all' &&
    !coopOnly &&
    !ownedOnly &&
    sortBy === 'rating' &&
    filteredCards.length >= 4 &&
    // without ratings the "highest rated" were the first three of the alphabet
    filteredCards.slice(0, 3).every((c) => c.rating != null);

  const spotlightCards = showSpotlight ? filteredCards.slice(0, 3) : [];
  const gridCards = showSpotlight ? filteredCards.slice(3) : filteredCards;

  const openTitle = (card: ConsoleGameCard) => {
    const titleId =
      card.catalogGameId != null
        ? String(card.catalogGameId)
        : card.igdbId != null
          ? `igdb-${card.igdbId}`
          : '';
    if (!titleId) return;
    void navigate({
      to: '/games/$system/$titleId',
      params: { system: canonicalCode, titleId },
    });
  };

  const heroBackdrop = hub.data?.games?.[0]?.cover_url || null;
  const installedCoresCount = (hub.data?.cores ?? []).filter(
    (c) => c.status === 'installed' || c.status === 'update_available',
  ).length;

  return (
    <PageFrame id="games-console-page">
      <div className={styles.page} style={{ '--console-rgb': brandRgb } as CSSProperties}>
        <div className={styles.topBar}>
          <nav className={styles.crumbRow} aria-label="Breadcrumb">
            <Link to="/games/search" className={styles.crumbLink}>
              ← Search
            </Link>
            <span aria-hidden="true">/</span>
            <Link to="/games" className={styles.crumbLink}>
              Games
            </Link>
            <span aria-hidden="true">/</span>
            <span className={styles.crumbCurrent}>
              {hub.data?.console.short_name || system.toUpperCase()}
            </span>
          </nav>

          <div className={styles.switcherWrap} aria-label="Switch console">
            {CONSOLE_SWITCHER.map((item) => (
              <Link
                key={item.code}
                to="/games/$system"
                params={{ system: item.code }}
                className={`${styles.switchPill} ${
                  item.code === canonicalCode ? styles.switchPillActive : ''
                }`}
              >
                {item.label}
              </Link>
            ))}
          </div>
        </div>

        {hub.isPending ? (
          <>
            <Skeleton style={{ height: 220, borderRadius: 16 }} />
            <div className={styles.grid}>
              {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => (
                <Skeleton key={i} style={{ height: 260, borderRadius: 12 }} />
              ))}
            </div>
          </>
        ) : hub.isError || !hub.data ? (
          <Notice tone="danger">
            {hub.error instanceof Error
              ? hub.error.message
              : `Could not load console hub for ${system}.`}
          </Notice>
        ) : (
          <>
            {/* ── Cinematic Console Hero ──────────────────────────────── */}
            <header className={styles.hero}>
              {heroBackdrop ? (
                <div
                  className={styles.heroBg}
                  style={{ backgroundImage: `url('${heroBackdrop}')` }}
                  aria-hidden="true"
                />
              ) : null}

              <div className={styles.heroLeft}>
                <div className={styles.heroLogoWrap}>
                  <ConsoleWordmark code={hub.data.console.code} className={styles.heroWordmark} />
                </div>

                <div className={styles.heroMeta}>
                  <span className={styles.metaTag}>{hub.data.console.manufacturer}</span>
                  {hub.data.console.release_year ? (
                    <span className={styles.metaTag}>{hub.data.console.release_year}</span>
                  ) : null}
                  <span className={styles.metaTag}>{hub.data.console.generation}</span>
                  <span className={styles.metaTag}>{hub.data.console.media_type}</span>
                  <span className={styles.metaTag}>
                    {hub.data.console.dat_source === 'redump' ? 'Redump DAT' : 'No-Intro DAT'}
                  </span>
                </div>

                {hub.data.console.tagline ? (
                  <p className={styles.heroTagline}>{hub.data.console.tagline}</p>
                ) : null}

                <div className={styles.heroActions}>
                  <Button variant="primary" onClick={() => void navigate({ to: '/games/import' })}>
                    Import {hub.data.console.short_name} ROMs
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => void navigate({ to: '/games/library' })}
                  >
                    Open Library
                  </Button>
                  <Button
                    variant="ghost"
                    disabled={watchlistConsoleMut.isPending}
                    onClick={() => watchlistConsoleMut.mutate()}
                    title="Watch for newly added dumps and revisions in this console's DAT"
                  >
                    {watchlistConsoleMut.isPending ? 'Adding…' : '+ Watchlist Console DAT'}
                  </Button>
                </div>
              </div>

              <aside className={styles.heroStatsCard} aria-label="Collection progress">
                <div className={styles.statsHeader}>
                  <span className={styles.statsLabel}>Collection Progress</span>
                  <span className={styles.statsPct}>
                    {Math.round((hub.data.stats.completeness || 0) * 100)}%
                  </span>
                </div>

                <div className={styles.progressTrack} aria-hidden="true">
                  <div
                    className={styles.progressFill}
                    style={{
                      width: `${Math.min(100, Math.max(0, Math.round((hub.data.stats.completeness || 0) * 100)))}%`,
                    }}
                  />
                </div>

                <div className={styles.kpiRow}>
                  <div className={styles.kpi}>
                    <span className={styles.kpiVal}>{hub.data.stats.owned_games}</span>
                    <span className={styles.kpiKey}>Owned</span>
                  </div>
                  <div className={styles.kpi}>
                    <span className={styles.kpiVal}>{hub.data.stats.catalog_games}</span>
                    <span className={styles.kpiKey}>In catalog</span>
                  </div>
                  <div className={styles.kpi}>
                    <span className={styles.kpiVal}>{hub.data.stats.wishlisted_count}</span>
                    <span className={styles.kpiKey}>Wishlisted</span>
                  </div>
                </div>

                <div className={styles.statusPills}>
                  <Badge tone={installedCoresCount > 0 ? 'success' : 'neutral'}>
                    {installedCoresCount > 0
                      ? `${installedCoresCount} core${installedCoresCount > 1 ? 's' : ''} ready`
                      : 'No core installed'}
                  </Badge>
                  <Badge
                    tone={
                      hub.data.bios.status === 'not_required' || hub.data.bios.status === 'verified'
                        ? 'success'
                        : 'warning'
                    }
                  >
                    {hub.data.bios.status === 'not_required'
                      ? 'No BIOS needed'
                      : hub.data.bios.status === 'verified'
                        ? 'BIOS verified'
                        : 'BIOS required'}
                  </Badge>
                </div>
              </aside>
            </header>

            {/* ── In-Console Scoped Search ────────────────────────────── */}
            <div className={styles.searchBar} role="search">
              <span className={styles.searchIcon}>
                <SearchIcon />
              </span>
              <input
                type="search"
                className={styles.searchInput}
                value={queryInput}
                onChange={(e) => setQueryInput(e.target.value)}
                placeholder={`Search ${hub.data.console.short_name} games…`}
                aria-label={`Search ${hub.data.console.short_name} games`}
              />
              {queryInput ? (
                <button
                  type="button"
                  className={styles.clearBtn}
                  aria-label="Clear console search"
                  onClick={() => {
                    setQueryInput('');
                    setDebouncedQuery('');
                  }}
                >
                  ×
                </button>
              ) : null}
            </div>

            {/* ── Your Owned Games Shelf ──────────────────────────────── */}
            {!debouncedQuery && hub.data.owned_items.length > 0 ? (
              <section className={styles.section}>
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>
                    Your {hub.data.console.short_name} Library
                    <span className={styles.sectionCount}>{hub.data.stats.owned_games} owned</span>
                  </h2>
                  <Link to="/games/library" className={styles.crumbLink}>
                    View all →
                  </Link>
                </div>

                <div className={styles.ownedShelf}>
                  {hub.data.owned_items.map((item) => (
                    <div key={item.id} className={styles.ownedCard}>
                      <Link
                        to="/games/$system/$titleId"
                        params={{ system: canonicalCode, titleId: String(item.id) }}
                        className={styles.ownedThumb}
                      >
                        <Cover
                          url={item.boxart_url ? appURL(item.boxart_url) : null}
                          name={item.name}
                        />
                      </Link>
                      <div className={styles.ownedBody}>
                        <Link
                          to="/games/$system/$titleId"
                          params={{ system: canonicalCode, titleId: String(item.id) }}
                          className={styles.ownedTitle}
                        >
                          {item.name}
                        </Link>
                        <div className={styles.ownedActions}>
                          <Button
                            variant="primary"
                            disabled={playMut.isPending}
                            onClick={() => playMut.mutate(item.id)}
                          >
                            ▶ Play
                          </Button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            ) : null}

            {/* ── Essential Classics Spotlight ────────────────────────── */}
            {spotlightCards.length > 0 ? (
              <section className={styles.section}>
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>
                    Essential {hub.data.console.short_name} Classics
                  </h2>
                  <span className={styles.sectionCount}>Highest rated on IGDB</span>
                </div>

                <div className={styles.spotGrid}>
                  {spotlightCards.map((card, idx) => (
                    <div
                      key={card.key}
                      className={styles.spotCard}
                      role="button"
                      tabIndex={0}
                      onClick={() => openTitle(card)}
                      onKeyDown={(e) => {
                        if (e.target !== e.currentTarget) return;
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          openTitle(card);
                        }
                      }}
                    >
                      {card.coverUrl ? (
                        <div
                          className={styles.spotBg}
                          style={{ backgroundImage: `url('${card.coverUrl}')` }}
                          aria-hidden="true"
                        />
                      ) : null}
                      <div className={styles.spotCover}>
                        <Cover url={card.coverUrl} name={card.name} />
                        <span className={styles.spotRank}>#{idx + 1}</span>
                      </div>
                      <div className={styles.spotBody}>
                        <div className={styles.spotMeta}>
                          {card.rating != null ? <span>★ {Math.round(card.rating)}</span> : null}
                          {card.releaseYear ? <span>{card.releaseYear}</span> : null}
                          {card.developer ? <span>{card.developer}</span> : null}
                        </div>
                        <h3 className={styles.spotTitle}>{card.name}</h3>
                        {card.summary ? <p className={styles.spotSummary}>{card.summary}</p> : null}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            ) : null}

            {/* ── Curated Catalog / Search Results ────────────────────── */}
            <section className={styles.section}>
              <div className={styles.sectionHead}>
                <h2 className={styles.sectionTitle}>
                  {debouncedQuery
                    ? `Results for “${debouncedQuery}”`
                    : `Explore ${hub.data.console.short_name}`}
                  <span className={styles.sectionCount}>{filteredCards.length}</span>
                </h2>
              </div>

              {hub.data.igdb_error && !debouncedQuery ? (
                <Notice tone="warning">
                  {hub.data.igdb_error}, so ratings and some covers are missing. These are the games
                  in your catalog.
                </Notice>
              ) : null}

              <div className={styles.toolbar}>
                <div className={styles.pillStrip} role="group" aria-label="Filter by genre">
                  <button
                    type="button"
                    className={styles.pill}
                    aria-pressed={selectedGenre === 'all'}
                    onClick={() => setSelectedGenre('all')}
                  >
                    All genres
                  </button>
                  {hub.data.genres.slice(0, 10).map((g) => (
                    <button
                      key={g.name}
                      type="button"
                      className={styles.pill}
                      aria-pressed={selectedGenre === g.name}
                      onClick={() => setSelectedGenre((prev) => (prev === g.name ? 'all' : g.name))}
                    >
                      {g.name}
                      <span className={styles.pillCount}>{g.count}</span>
                    </button>
                  ))}
                </div>

                <div className={styles.toolbarRight}>
                  <button
                    type="button"
                    className={styles.pill}
                    aria-pressed={coopOnly}
                    onClick={() => setCoopOnly((v) => !v)}
                  >
                    Co-op
                  </button>
                  {hub.data.stats.owned_games > 0 ? (
                    <button
                      type="button"
                      className={styles.pill}
                      aria-pressed={ownedOnly}
                      onClick={() => setOwnedOnly((v) => !v)}
                    >
                      Owned
                    </button>
                  ) : null}
                  <select
                    className={styles.sortSelect}
                    value={sortBy}
                    onChange={(e) => setSortBy(e.target.value as SortKey)}
                    aria-label="Sort games"
                  >
                    <option value="rating">Top rated</option>
                    <option value="newest">Newest</option>
                    <option value="oldest">Oldest</option>
                    <option value="title">Title A–Z</option>
                  </select>
                </div>
              </div>

              {debouncedQuery && scopedSearch.isPending ? (
                <div className={styles.grid}>
                  {[0, 1, 2, 3, 4, 5].map((i) => (
                    <Skeleton key={i} style={{ height: 255, borderRadius: 12 }} />
                  ))}
                </div>
              ) : debouncedQuery && scopedSearch.isError ? (
                <Notice tone="danger">
                  {scopedSearch.error instanceof Error
                    ? scopedSearch.error.message
                    : 'The search did not work.'}
                </Notice>
              ) : gridCards.length === 0 ? (
                <div className={styles.empty}>
                  <h3 className={styles.emptyTitle}>No matching titles</h3>
                  <p className={styles.emptySub}>
                    {debouncedQuery
                      ? `No ${hub.data.console.short_name} games matched “${debouncedQuery}”.`
                      : 'Try clearing a genre or toggle filter above.'}
                  </p>
                  {(selectedGenre !== 'all' || coopOnly || ownedOnly || debouncedQuery) && (
                    <Button
                      variant="secondary"
                      onClick={() => {
                        setQueryInput('');
                        setDebouncedQuery('');
                        setSelectedGenre('all');
                        setCoopOnly(false);
                        setOwnedOnly(false);
                      }}
                    >
                      Reset filters
                    </Button>
                  )}
                </div>
              ) : (
                <div className={styles.grid}>
                  {gridCards.map((card) => (
                    <ConsolePosterCard
                      key={card.key}
                      card={card}
                      busy={wishlistMut.isPending}
                      onOpen={() => openTitle(card)}
                      onAction={() => {
                        if (card.owned) {
                          openTitle(card);
                        } else {
                          setGetModalTarget({
                            title: card.name,
                            system: canonicalCode,
                            systemLabel: hub.data?.console.name ?? canonicalCode.toUpperCase(),
                            titleId:
                              card.catalogGameId != null
                                ? String(card.catalogGameId)
                                : card.igdbId != null
                                  ? `igdb-${card.igdbId}`
                                  : null,
                            catalogGameId: card.catalogGameId,
                            igdbId: card.igdbId,
                            coverUrl: card.coverUrl,
                            summary: card.summary,
                            releaseYear: card.releaseYear,
                            developer: card.developer,
                            genres: card.genres,
                            rating: card.rating,
                            owned: card.owned,
                            romsOwned: card.romsOwned,
                            romsTotal: card.romsTotal,
                            wishlisted: card.wishlisted,
                          });
                        }
                      }}
                    />
                  ))}
                </div>
              )}
            </section>

            {/* ── Emulation & Hardware Readiness Panel ────────────────── */}
            <section className={styles.section} aria-label="Emulation and hardware readiness">
              <div className={styles.sectionHead}>
                <h2 className={styles.sectionTitle}>Emulation & File Spec</h2>
                <Link to="/settings" search={{ tab: 'library' }} className={styles.crumbLink}>
                  Manage in Settings →
                </Link>
              </div>

              <div className={styles.readinessGrid}>
                <div className={styles.panel}>
                  <div className={styles.panelHead}>
                    <h3 className={styles.panelTitle}>Compatible Libretro Cores</h3>
                    <Badge tone={installedCoresCount > 0 ? 'success' : 'neutral'}>
                      {installedCoresCount} / {hub.data.cores.length} installed
                    </Badge>
                  </div>
                  {hub.data.cores.length === 0 ? (
                    <p className={styles.coreSub}>No cores registered for this system.</p>
                  ) : (
                    <div className={styles.coreList}>
                      {hub.data.cores.map((core) => {
                        const installed =
                          core.status === 'installed' || core.status === 'update_available';
                        return (
                          <div key={core.core_id} className={styles.coreRow}>
                            <div className={styles.coreInfo}>
                              <span className={styles.coreName}>{core.display_name}</span>
                              <span className={styles.coreSub}>
                                {core.tier.toUpperCase()} · {core.license}
                                {core.supports_run_ahead
                                  ? ` · Run-Ahead (${core.default_run_ahead_frames}f)`
                                  : ''}
                              </span>
                            </div>
                            {installed ? (
                              <Badge tone="success">Installed</Badge>
                            ) : (
                              <Button
                                variant="secondary"
                                disabled={
                                  !core.arch_supported ||
                                  (installCoreMut.isPending && installingCoreId === core.core_id)
                                }
                                onClick={() => installCoreMut.mutate(core.core_id)}
                              >
                                {installCoreMut.isPending && installingCoreId === core.core_id
                                  ? 'Installing…'
                                  : core.arch_supported
                                    ? 'Install'
                                    : `${core.arch_floor} only`}
                              </Button>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className={styles.panel}>
                  <div className={styles.panelHead}>
                    <h3 className={styles.panelTitle}>BIOS & Verified Formats</h3>
                    <Badge
                      tone={
                        hub.data.bios.status === 'not_required' ||
                        hub.data.bios.status === 'verified'
                          ? 'success'
                          : 'warning'
                      }
                    >
                      {hub.data.bios.status === 'not_required'
                        ? 'No BIOS required'
                        : hub.data.bios.status === 'verified'
                          ? 'Verified'
                          : hub.data.bios.status.replace(/_/g, ' ')}
                    </Badge>
                  </div>

                  {hub.data.bios.files.length === 0 ? (
                    <p className={styles.coreSub}>
                      This console does not require user-supplied BIOS dumps to launch.
                    </p>
                  ) : (
                    <div className={styles.biosList}>
                      {hub.data.bios.files.map((f) => (
                        <div key={f.filename} className={styles.biosRow}>
                          <div className={styles.coreInfo}>
                            <span className={styles.coreName}>
                              {f.filename} {f.required ? '' : '(optional)'}
                            </span>
                            <span className={styles.mono}>MD5 {f.expected_md5}</span>
                          </div>
                          <Badge tone={f.status === 'verified' ? 'success' : 'warning'}>
                            {f.status.replace(/_/g, ' ')}
                          </Badge>
                        </div>
                      ))}
                    </div>
                  )}

                  <div className={styles.extRow}>
                    <span className={styles.extLabel}>Formats:</span>
                    {hub.data.console.extensions.map((ext) => (
                      <span key={ext} className={styles.miniTag}>
                        {ext}
                      </span>
                    ))}
                    <span className={styles.miniTag}>
                      {hub.data.console.allows_set_extraction
                        ? 'Full-set extraction supported'
                        : 'Single-title search (Redump)'}
                    </span>
                  </div>
                </div>
              </div>
            </section>
          </>
        )}
        <GameGetModal target={getModalTarget} onClose={() => setGetModalTarget(null)} />
      </div>
    </PageFrame>
  );
}
