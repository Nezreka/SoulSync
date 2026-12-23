/**
 * Flagship Games Developer & Publisher Studio Page (/games/company/$name).
 *
 * Best-in-class studio showcase matching SoulSync's Console Hub & Title pages:
 *   - Atmospheric billboard hero with 1080p key-art backdrop, tasteful frosted
 *     studio logo plate, country/founded/role metadata, parent-company pill with
 *     logo, expandable studio history, and KPI collection-completeness card
 *   - Role-accurate Watchlist controls (Developer and/or Publisher) + quick Scan
 *   - Visual Subsidiaries & Partner Studios roster with real studio logos
 *   - Owned Games quick-play shelf (1-click Play)
 *   - Signature Classics spotlight shelf (#1–#3) with 1-click Get modal
 *   - Iconic Franchises strip with 1-click Watchlist Series
 *   - Full searchable/filterable Retro Catalog (Role, Console logos, Genre,
 *     Missing/Owned/Co-op, Sort) with 3:4 poster grid & shared Games Get Modal
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useState } from 'react';

import { Button } from '@/components/form/form';
import { PageFrame } from '@/components/page-header';
import { Badge, Notice, Skeleton } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import type { GamesCompanyGame, GamesCompanyRef } from '../-games.types';

import {
  addGamesWatch,
  fetchGameCompanyDetail,
  removeGamesWatch,
  scanGamesWatchlist,
  startGameSession,
} from '../-games.api';
import { initialsFor, ownedLabel } from '../-games.format';
import styles from './company-page.module.css';
import { ConsoleLogo } from './console-logos';
import { CoverImg } from './cover-img';
import { GameGetModal, type GameGetTarget } from './game-get-modal';

type RoleFilter = 'all' | 'developer' | 'publisher';
type StatusFilter = 'all' | 'missing' | 'owned' | 'coop';
type SortKey = 'rating' | 'newest' | 'oldest' | 'title';

function resolveMedia(url: string | null | undefined): string | null {
  if (!url) return null;
  if (/^https?:\/\//i.test(url)) return url;
  return appURL(url);
}

function yearOf(dateStr: string | null | undefined): string | null {
  if (!dateStr) return null;
  const m = /^(\d{4})/.exec(dateStr);
  return m ? m[1] : null;
}

function SubsidiaryCard({ sub }: { sub: GamesCompanyRef }) {
  const [imgErr, setImgErr] = useState(false);
  const showLogo = Boolean(sub.logo_url) && !imgErr;
  const metaParts = [
    sub.country,
    sub.founded_year ? `Est. ${sub.founded_year}` : null,
    sub.game_count ? `${sub.game_count} game${sub.game_count === 1 ? '' : 's'}` : null,
  ].filter(Boolean);

  return (
    <Link to="/games/company/$name" params={{ name: sub.name }} className={styles.subCard}>
      <div className={`${styles.subLogoStage} ${!showLogo ? styles.subLogoStageFallback : ''}`}>
        {showLogo ? (
          <img
            src={sub.logo_url as string}
            alt=""
            loading="lazy"
            className={styles.subLogoImg}
            onError={() => setImgErr(true)}
          />
        ) : (
          <span>{initialsFor(sub.name)}</span>
        )}
      </div>
      <div className={styles.subBody}>
        <span className={styles.subName}>{sub.name}</span>
        {metaParts.length > 0 ? (
          <span className={styles.subMeta}>{metaParts.join(' · ')}</span>
        ) : (
          <span className={styles.subMeta}>Subsidiary studio</span>
        )}
      </div>
    </Link>
  );
}

export function GameCompanyPage({ name }: { name: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [queryText, setQueryText] = useState('');
  const [roleFilter, setRoleFilter] = useState<RoleFilter>('all');
  const [consoleFilter, setConsoleFilter] = useState<string>('all');
  const [genreFilter, setGenreFilter] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [sortBy, setSortBy] = useState<SortKey>('rating');
  const [descExpanded, setDescExpanded] = useState(false);
  const [getTarget, setGetTarget] = useState<GameGetTarget | null>(null);
  const [logoFailed, setLogoFailed] = useState(false);
  const [parentLogoFailed, setParentLogoFailed] = useState(false);

  // Reset per-studio UI state when navigating between parent/subsidiary studio pages
  useEffect(() => {
    setQueryText('');
    setRoleFilter('all');
    setConsoleFilter('all');
    setGenreFilter('all');
    setStatusFilter('all');
    setDescExpanded(false);
    setLogoFailed(false);
    setParentLogoFailed(false);
    setGetTarget(null);
  }, [name]);

  const detail = useQuery({
    queryKey: ['games', 'company', name],
    queryFn: () => fetchGameCompanyDetail(name, 60),
  });

  const toggleWatchMut = useMutation({
    mutationFn: async (opts: {
      kind: 'developer' | 'publisher';
      watchId: number | null;
      target: string;
    }) => {
      if (opts.watchId != null) {
        await removeGamesWatch(opts.watchId);
        return { added: false, kind: opts.kind, target: opts.target };
      }
      await addGamesWatch({ kind: opts.kind, target: opts.target, auto_wishlist: true });
      return { added: true, kind: opts.kind, target: opts.target };
    },
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'company', name] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.(
        res.added
          ? `Watchlisted ${res.target} (${res.kind})`
          : `Removed ${res.target} (${res.kind}) from Watchlist`,
        res.added ? 'success' : 'info',
      );
    },
    onError: () => window.showToast?.('Could not update Games Watchlist', 'error'),
  });

  const watchSeriesMut = useMutation({
    mutationFn: (series: string) =>
      addGamesWatch({ kind: 'series', target: series, auto_wishlist: true }),
    onSuccess: (_res, series) => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.(`Watchlisted ${series} series`, 'success');
    },
    onError: () => window.showToast?.('Could not add series to Watchlist', 'error'),
  });

  const scanWatchMut = useMutation({
    mutationFn: () => scanGamesWatchlist(),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.wishlisted_new > 0
          ? `Watchlist scan wishlisted ${res.wishlisted_new} new title(s)`
          : `Scanned ${res.watches_checked} watch(es) — everything up to date`,
        res.wishlisted_new > 0 ? 'success' : 'info',
      );
    },
    onError: () => window.showToast?.('Watchlist scan failed', 'error'),
  });

  const playMut = useMutation({
    mutationFn: (gameId: number) =>
      startGameSession({ game_id: gameId, client_kind: 'desktop', instant_resume: true }),
    onSuccess: (res) => {
      if (res.toast) window.showToast?.(res.toast, 'info');
      void navigate({ to: '/games/play/$sessionId', params: { sessionId: res.session.id } });
    },
    onError: (err) => {
      window.showToast?.(err instanceof Error ? err.message : 'Could not launch game', 'error');
    },
  });

  const data = detail.data;
  const company = data?.company;

  const ownedGames = useMemo(
    () => (data?.games ?? []).filter((g) => g.owned && g.catalog_game_id != null),
    [data?.games],
  );

  const filteredGames = useMemo(() => {
    const base = data?.games ?? [];
    const q = queryText.trim().toLowerCase();
    let list = base;
    if (q) {
      list = list.filter(
        (g) =>
          g.name.toLowerCase().includes(q) ||
          g.genres.some((gn) => gn.toLowerCase().includes(q)) ||
          (g.franchises ?? []).some((fr) => fr.toLowerCase().includes(q)),
      );
    }
    if (roleFilter !== 'all') {
      list = list.filter((g) => g.roles.includes(roleFilter));
    }
    if (consoleFilter !== 'all') {
      list = list.filter((g) => g.systems.some((s) => s.code === consoleFilter));
    }
    if (genreFilter !== 'all') {
      list = list.filter((g) => g.genres.includes(genreFilter));
    }
    if (statusFilter === 'owned') {
      list = list.filter((g) => g.owned || g.roms_owned > 0);
    } else if (statusFilter === 'missing') {
      list = list.filter((g) => !g.owned);
    } else if (statusFilter === 'coop') {
      list = list.filter((g) => g.coop);
    }
    const copy = [...list];
    if (sortBy === 'rating') {
      copy.sort((a, b) => (b.rating ?? -1) - (a.rating ?? -1));
    } else if (sortBy === 'newest') {
      copy.sort((a, b) => (b.release_date ?? '').localeCompare(a.release_date ?? ''));
    } else if (sortBy === 'oldest') {
      copy.sort((a, b) => (a.release_date ?? '9999').localeCompare(b.release_date ?? '9999'));
    } else {
      copy.sort((a, b) => a.name.localeCompare(b.name));
    }
    return copy;
  }, [data?.games, queryText, roleFilter, consoleFilter, genreFilter, statusFilter, sortBy]);

  const filtersActive = Boolean(
    queryText.trim() ||
    roleFilter !== 'all' ||
    consoleFilter !== 'all' ||
    genreFilter !== 'all' ||
    statusFilter !== 'all',
  );

  const showSpotlight = !filtersActive && sortBy === 'rating' && filteredGames.length >= 4;
  const spotlightGames = showSpotlight ? filteredGames.slice(0, 3) : [];
  const gridGames = showSpotlight ? filteredGames.slice(3) : filteredGames;

  const openTitle = (g: GamesCompanyGame) => {
    const titleId =
      g.catalog_game_id != null
        ? String(g.catalog_game_id)
        : g.igdb_id != null
          ? `igdb-${g.igdb_id}`
          : '';
    if (!titleId) return;
    void navigate({
      to: '/games/$system/$titleId',
      params: { system: g.primary_system, titleId },
    });
  };

  const openGet = (g: GamesCompanyGame) => {
    setGetTarget({
      title: g.name,
      system: g.primary_system,
      systemLabel: g.primary_system_label,
      titleId:
        g.catalog_game_id != null
          ? String(g.catalog_game_id)
          : g.igdb_id != null
            ? `igdb-${g.igdb_id}`
            : null,
      catalogGameId: g.catalog_game_id,
      igdbId: g.igdb_id,
      coverUrl: resolveMedia(g.cover_url),
      summary: g.summary,
      releaseYear: yearOf(g.release_date),
      developer: g.developer || company?.name || null,
      genres: g.genres,
      rating: g.rating,
      owned: g.owned,
      romsOwned: g.roms_owned,
      romsTotal: g.roms_total,
      wishlisted: g.wishlisted,
    });
  };

  const isAnyWatched = Boolean(
    data?.watchlist.developer_watched || data?.watchlist.publisher_watched,
  );
  const eraSpan =
    data?.stats.first_release_year && data?.stats.last_release_year
      ? data.stats.first_release_year === data.stats.last_release_year
        ? String(data.stats.first_release_year)
        : `${data.stats.first_release_year}–${data.stats.last_release_year}`
      : null;

  return (
    <PageFrame id="games-company-page">
      <div className={styles.page}>
        <div className={styles.topBar}>
          <nav className={styles.crumbRow} aria-label="Breadcrumb">
            <button
              type="button"
              className={styles.crumbLink}
              onClick={() => {
                if (window.history.length > 1) window.history.back();
                else void navigate({ to: '/games/search' });
              }}
            >
              ← Back
            </button>
            <span aria-hidden="true">/</span>
            <Link to="/games/search" className={styles.crumbLink}>
              Search
            </Link>
            <span aria-hidden="true">/</span>
            <span className={styles.crumbCurrent}>{company?.name || name}</span>
          </nav>

          <div className={styles.topLinks}>
            <Link to="/games/watchlist" className={styles.crumbLink}>
              Watchlist
            </Link>
            <Link to="/games/wishlist" className={styles.crumbLink}>
              Wishlist
            </Link>
          </div>
        </div>

        {detail.isPending ? (
          <>
            <Skeleton style={{ height: 240, borderRadius: 18 }} />
            <div className={styles.grid}>
              {[0, 1, 2, 3, 4, 5].map((i) => (
                <Skeleton key={i} style={{ height: 250, borderRadius: 12 }} />
              ))}
            </div>
          </>
        ) : detail.isError || !data || !company ? (
          <Notice tone="danger">
            {detail.error instanceof Error
              ? detail.error.message
              : `Could not load studio details for "${name}".`}
          </Notice>
        ) : (
          <>
            {/* ── Cinematic Billboard Hero ───────────────────────────────── */}
            <header className={styles.hero}>
              {company.backdrop_url ? (
                <div
                  className={styles.heroBackdrop}
                  style={{ backgroundImage: `url('${company.backdrop_url}')` }}
                  aria-hidden="true"
                />
              ) : null}
              <div className={styles.heroScrim} aria-hidden="true" />

              <div className={styles.heroInner}>
                <div className={styles.heroLeft}>
                  <div className={styles.heroIdentity}>
                    <div
                      className={`${styles.logoStage} ${
                        !company.logo_url || logoFailed ? styles.logoStageFallback : ''
                      }`}
                    >
                      {company.logo_url && !logoFailed ? (
                        <img
                          src={company.logo_url}
                          alt={company.name}
                          className={styles.logoImg}
                          onError={() => setLogoFailed(true)}
                        />
                      ) : (
                        <span>{initialsFor(company.name)}</span>
                      )}
                    </div>

                    <div className={styles.titleBlock}>
                      <div className={styles.eyebrow}>
                        <Badge tone="neutral">
                          {data.stats.developed_count > 0 && data.stats.published_count > 0
                            ? 'Developer & Publisher'
                            : data.stats.developed_count > 0
                              ? 'Game Developer'
                              : data.stats.published_count > 0
                                ? 'Game Publisher'
                                : company.subsidiaries.length > 0
                                  ? 'Parent Company'
                                  : 'Game Studio'}
                        </Badge>
                        {company.country ? <span>{company.country}</span> : null}
                        {company.founded_year ? (
                          <>
                            {company.country ? <span className={styles.metaDot}>·</span> : null}
                            <span>Founded {company.founded_year}</span>
                          </>
                        ) : null}
                        {company.parent ? (
                          <Link
                            to="/games/company/$name"
                            params={{ name: company.parent.name }}
                            className={styles.parentPill}
                          >
                            {company.parent.logo_url && !parentLogoFailed ? (
                              <span className={styles.parentMiniLogo}>
                                <img
                                  src={company.parent.logo_url}
                                  alt=""
                                  onError={() => setParentLogoFailed(true)}
                                />
                              </span>
                            ) : null}
                            <span>Parent: {company.parent.name} →</span>
                          </Link>
                        ) : null}
                      </div>

                      <h1 className={styles.title}>{company.name}</h1>
                    </div>
                  </div>

                  {company.description ? (
                    <div className={styles.descWrap}>
                      <p className={`${styles.desc} ${!descExpanded ? styles.descClamped : ''}`}>
                        {company.description}
                      </p>
                      {company.description.length > 220 ? (
                        <button
                          type="button"
                          className={styles.readMoreBtn}
                          onClick={() => setDescExpanded((v) => !v)}
                        >
                          {descExpanded ? 'Show less' : 'Read full history'}
                        </button>
                      ) : null}
                    </div>
                  ) : null}

                  <div className={styles.actions}>
                    {data.stats.developed_count > 0 ||
                    data.watchlist.developer_watched ||
                    data.stats.published_count === 0 ? (
                      <Button
                        variant={data.watchlist.developer_watched ? 'secondary' : 'primary'}
                        disabled={toggleWatchMut.isPending}
                        onClick={() =>
                          toggleWatchMut.mutate({
                            kind: 'developer',
                            watchId: data.watchlist.developer_watch_id,
                            target: company.name,
                          })
                        }
                      >
                        {data.watchlist.developer_watched
                          ? '✓ Watchlisted as Developer'
                          : '+ Watchlist Developer'}
                      </Button>
                    ) : null}

                    {data.stats.published_count > 0 || data.watchlist.publisher_watched ? (
                      <Button
                        variant={
                          data.stats.developed_count === 0 && !data.watchlist.publisher_watched
                            ? 'primary'
                            : 'secondary'
                        }
                        disabled={toggleWatchMut.isPending}
                        onClick={() =>
                          toggleWatchMut.mutate({
                            kind: 'publisher',
                            watchId: data.watchlist.publisher_watch_id,
                            target: company.name,
                          })
                        }
                      >
                        {data.watchlist.publisher_watched
                          ? '✓ Watchlisted as Publisher'
                          : '+ Watchlist Publisher'}
                      </Button>
                    ) : null}

                    {isAnyWatched ? (
                      <Button
                        variant="ghost"
                        disabled={scanWatchMut.isPending}
                        onClick={() => scanWatchMut.mutate()}
                      >
                        {scanWatchMut.isPending ? 'Scanning…' : 'Scan Watchlist Now'}
                      </Button>
                    ) : null}

                    {company.websites.slice(0, 2).map((w) => (
                      <a
                        key={w.url}
                        href={w.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={styles.siteLink}
                      >
                        {w.label} ↗
                      </a>
                    ))}
                  </div>

                  <p className={styles.watchNote}>
                    Watchlisting {company.name} tells the Games Watchlist automation to
                    auto-wishlist missing retro catalog titles whenever DATs update or enrich.
                  </p>
                </div>

                {/* Right-hand Collection Completeness & Studio Stats Card */}
                <aside className={styles.kpiCard} aria-label="Studio retro stats">
                  <div className={styles.kpiHeader}>
                    <span className={styles.kpiLabel}>Collection progress</span>
                    <span className={styles.kpiPct}>{data.stats.completeness_pct ?? 0}%</span>
                  </div>
                  <div className={styles.progressTrack} aria-hidden="true">
                    <div
                      className={styles.progressFill}
                      style={{ width: `${Math.min(100, data.stats.completeness_pct ?? 0)}%` }}
                    />
                  </div>
                  <div className={styles.kpiGrid}>
                    <div className={styles.kpiTile}>
                      <span className={styles.kpiNum}>{data.stats.total_games}</span>
                      <span className={styles.kpiSub}>
                        Retro titles
                        {data.stats.developed_count > 0 && data.stats.published_count > 0
                          ? ` (${data.stats.developed_count} dev · ${data.stats.published_count} pub)`
                          : ''}
                      </span>
                    </div>
                    <div className={styles.kpiTile}>
                      <span className={styles.kpiNum}>
                        {data.stats.owned_games}
                        {data.stats.wishlisted_count
                          ? ` · ${data.stats.wishlisted_count} wish`
                          : ''}
                      </span>
                      <span className={styles.kpiSub}>Owned in library</span>
                    </div>
                    <div className={styles.kpiTile}>
                      <span className={styles.kpiNum}>
                        {data.stats.avg_rating != null ? `★ ${data.stats.avg_rating}` : '—'}
                      </span>
                      <span className={styles.kpiSub}>Avg IGDB rating</span>
                    </div>
                    <div className={styles.kpiTile}>
                      <span className={styles.kpiNum}>
                        {eraSpan || `${data.consoles.length} sys`}
                      </span>
                      <span className={styles.kpiSub}>
                        {data.consoles.length} retro console
                        {data.consoles.length === 1 ? '' : 's'}
                      </span>
                    </div>
                  </div>
                </aside>
              </div>
            </header>

            {/* ── Subsidiaries & Studios Visual Roster ───────────────────── */}
            {company.subsidiaries.length > 0 ? (
              <section className={styles.section} aria-label="Subsidiaries and studios">
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>
                    Subsidiaries & Studios
                    <span className={styles.sectionCount}>{company.subsidiaries.length}</span>
                  </h2>
                </div>
                <div className={styles.subGrid}>
                  {company.subsidiaries.map((sub) => (
                    <SubsidiaryCard key={sub.igdb_id} sub={sub} />
                  ))}
                </div>
              </section>
            ) : null}

            {/* ── Your Owned Games by This Studio ────────────────────────── */}
            {ownedGames.length > 0 ? (
              <section className={styles.section} aria-label="Owned games by this studio">
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>
                    In Your Library
                    <span className={styles.sectionCount}>{ownedGames.length}</span>
                  </h2>
                </div>
                <div className={styles.ownedStrip}>
                  {ownedGames.map((g) => {
                    const cover = resolveMedia(g.cover_url);
                    return (
                      <div key={`owned-${g.catalog_game_id}`} className={styles.ownedCard}>
                        <Link
                          to="/games/$system/$titleId"
                          params={{
                            system: g.primary_system,
                            titleId: String(g.catalog_game_id),
                          }}
                          className={styles.ownedThumb}
                        >
                          <CoverImg
                            src={cover}
                            alt=""
                            loading="lazy"
                            fallback={initialsFor(g.name)}
                          />
                        </Link>
                        <div className={styles.ownedBody}>
                          <Link
                            to="/games/$system/$titleId"
                            params={{
                              system: g.primary_system,
                              titleId: String(g.catalog_game_id),
                            }}
                            className={styles.ownedTitle}
                          >
                            {g.name}
                          </Link>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <ConsoleLogo code={g.primary_system} size={14} />
                            <Button
                              size="sm"
                              variant="primary"
                              disabled={playMut.isPending}
                              onClick={() => playMut.mutate(g.catalog_game_id as number)}
                            >
                              ▶ Play
                            </Button>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>
            ) : null}

            {/* ── Signature Classics Spotlight ────────────────────────────── */}
            {spotlightGames.length > 0 ? (
              <section className={styles.section} aria-label="Signature classics">
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>Signature Classics</h2>
                  <span className={styles.sectionCount}>Highest rated retro titles</span>
                </div>
                <div className={styles.spotGrid}>
                  {spotlightGames.map((g, idx) => {
                    const cover = resolveMedia(g.cover_url);
                    const bg = resolveMedia(g.backdrop_url || g.cover_url);
                    const yr = yearOf(g.release_date);
                    return (
                      <div
                        key={`spot-${g.igdb_id ?? g.catalog_game_id}-${g.primary_system}`}
                        className={styles.spotCard}
                        role="button"
                        tabIndex={0}
                        onClick={() => openTitle(g)}
                        onKeyDown={(e) => {
                          if (e.target !== e.currentTarget) return;
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            openTitle(g);
                          }
                        }}
                      >
                        {bg ? (
                          <div
                            className={styles.spotBg}
                            style={{ backgroundImage: `url('${bg}')` }}
                            aria-hidden="true"
                          />
                        ) : null}
                        <div className={styles.spotCover}>
                          <CoverImg
                            src={cover}
                            alt=""
                            loading="lazy"
                            fallback={initialsFor(g.name)}
                          />
                          <span className={styles.spotRank}>#{idx + 1}</span>
                        </div>
                        <div className={styles.spotBody}>
                          <div className={styles.spotMeta}>
                            <ConsoleLogo code={g.primary_system} size={14} />
                            <span>{g.primary_system_label}</span>
                            {g.rating != null ? <span>· ★ {Math.round(g.rating)}</span> : null}
                            {yr ? <span>· {yr}</span> : null}
                          </div>
                          <h3 className={styles.spotTitle}>{g.name}</h3>
                          {g.summary ? <p className={styles.spotSummary}>{g.summary}</p> : null}
                          <div className={styles.spotFooter} onClick={(e) => e.stopPropagation()}>
                            <Badge tone={g.owned ? 'success' : 'neutral'}>
                              {g.owned
                                ? 'Owned'
                                : g.roles.includes('developer') && g.roles.includes('publisher')
                                  ? 'Dev & Pub'
                                  : g.roles.includes('developer')
                                    ? 'Developed'
                                    : 'Published'}
                            </Badge>
                            <Button size="sm" variant="secondary" onClick={() => openGet(g)}>
                              ⤓ Get
                            </Button>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>
            ) : null}

            {/* ── Iconic Franchises / Series ─────────────────────────────── */}
            {(data.franchises?.length ?? 0) > 0 ? (
              <section className={styles.section} aria-label="Franchises and series">
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>Key Franchises</h2>
                  <span className={styles.sectionCount}>1-click Watchlist Series</span>
                </div>
                <div className={styles.franchiseRow}>
                  {(data.franchises ?? []).map((fr) => (
                    <span key={fr.name} className={styles.franchiseChip}>
                      <span>{fr.name}</span>
                      <span className={styles.pillCount}>{fr.count}</span>
                      <button
                        type="button"
                        className={styles.franchiseWatchBtn}
                        disabled={watchSeriesMut.isPending}
                        onClick={() => watchSeriesMut.mutate(fr.name)}
                      >
                        + Watchlist
                      </button>
                    </span>
                  ))}
                </div>
              </section>
            ) : null}

            {/* ── Full Retro Catalog Explorer ────────────────────────────── */}
            <section className={styles.section} aria-label="Retro catalog">
              <div className={styles.sectionHead}>
                <h2 className={styles.sectionTitle}>
                  Retro Catalog
                  <span className={styles.sectionCount}>{filteredGames.length}</span>
                </h2>
              </div>

              {data.igdb_error ? (
                <Notice tone="warning">
                  {data.igdb_error}, so these are only the matches in your own catalog.
                </Notice>
              ) : null}

              <div className={styles.catalogBar}>
                <div className={styles.toolbar}>
                  <div className={styles.pillStrip} role="group" aria-label="Filter by studio role">
                    <button
                      type="button"
                      className={styles.pill}
                      aria-pressed={roleFilter === 'all'}
                      onClick={() => setRoleFilter('all')}
                    >
                      All <span className={styles.pillCount}>{data.stats.total_games}</span>
                    </button>
                    {data.stats.developed_count > 0 ? (
                      <button
                        type="button"
                        className={styles.pill}
                        aria-pressed={roleFilter === 'developer'}
                        onClick={() => setRoleFilter('developer')}
                      >
                        Developed{' '}
                        <span className={styles.pillCount}>{data.stats.developed_count}</span>
                      </button>
                    ) : null}
                    {data.stats.published_count > 0 ? (
                      <button
                        type="button"
                        className={styles.pill}
                        aria-pressed={roleFilter === 'publisher'}
                        onClick={() => setRoleFilter('publisher')}
                      >
                        Published{' '}
                        <span className={styles.pillCount}>{data.stats.published_count}</span>
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className={styles.pill}
                      aria-pressed={statusFilter === 'missing'}
                      onClick={() =>
                        setStatusFilter((prev) => (prev === 'missing' ? 'all' : 'missing'))
                      }
                    >
                      Missing
                    </button>
                    {data.stats.owned_games > 0 ? (
                      <button
                        type="button"
                        className={styles.pill}
                        aria-pressed={statusFilter === 'owned'}
                        onClick={() =>
                          setStatusFilter((prev) => (prev === 'owned' ? 'all' : 'owned'))
                        }
                      >
                        Owned
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className={styles.pill}
                      aria-pressed={statusFilter === 'coop'}
                      onClick={() => setStatusFilter((prev) => (prev === 'coop' ? 'all' : 'coop'))}
                    >
                      Co-op
                    </button>
                  </div>

                  <div className={styles.toolbarRight}>
                    <input
                      type="search"
                      className={styles.searchInput}
                      value={queryText}
                      onChange={(e) => setQueryText(e.target.value)}
                      placeholder={`Filter ${company.name} catalog…`}
                      aria-label={`Filter ${company.name} catalog`}
                    />
                    <select
                      className={styles.sortSelect}
                      value={sortBy}
                      onChange={(e) => setSortBy(e.target.value as SortKey)}
                      aria-label="Sort games"
                    >
                      <option value="rating">Sort: Top rated</option>
                      <option value="newest">Sort: Newest</option>
                      <option value="oldest">Sort: Oldest</option>
                      <option value="title">Sort: A–Z</option>
                    </select>
                  </div>
                </div>

                {data.consoles.length > 1 ? (
                  <div className={styles.pillStrip} role="group" aria-label="Filter by console">
                    <button
                      type="button"
                      className={styles.pill}
                      aria-pressed={consoleFilter === 'all'}
                      onClick={() => setConsoleFilter('all')}
                    >
                      All consoles
                    </button>
                    {data.consoles.map((c) => (
                      <button
                        key={c.code}
                        type="button"
                        className={styles.pill}
                        aria-pressed={consoleFilter === c.code}
                        onClick={() =>
                          setConsoleFilter((prev) => (prev === c.code ? 'all' : c.code))
                        }
                      >
                        <ConsoleLogo code={c.code} size={15} />
                        {c.label} <span className={styles.pillCount}>{c.count}</span>
                      </button>
                    ))}
                  </div>
                ) : null}

                {(data.genres?.length ?? 0) > 1 ? (
                  <div className={styles.pillStrip} role="group" aria-label="Filter by genre">
                    <button
                      type="button"
                      className={styles.pill}
                      aria-pressed={genreFilter === 'all'}
                      onClick={() => setGenreFilter('all')}
                    >
                      All genres
                    </button>
                    {(data.genres ?? []).slice(0, 8).map((gn) => (
                      <button
                        key={gn.name}
                        type="button"
                        className={styles.pill}
                        aria-pressed={genreFilter === gn.name}
                        onClick={() =>
                          setGenreFilter((prev) => (prev === gn.name ? 'all' : gn.name))
                        }
                      >
                        {gn.name} <span className={styles.pillCount}>{gn.count}</span>
                      </button>
                    ))}
                  </div>
                ) : null}
              </div>

              {gridGames.length === 0 ? (
                <div className={styles.empty}>
                  <p>No retro console games match the current filters for {company.name}.</p>
                  {filtersActive ? (
                    <Button
                      variant="secondary"
                      onClick={() => {
                        setQueryText('');
                        setRoleFilter('all');
                        setConsoleFilter('all');
                        setGenreFilter('all');
                        setStatusFilter('all');
                      }}
                    >
                      Reset filters
                    </Button>
                  ) : null}
                </div>
              ) : (
                <div className={styles.grid}>
                  {gridGames.map((g) => {
                    const cover = resolveMedia(g.cover_url);
                    const yr = yearOf(g.release_date);
                    return (
                      <div
                        key={`${g.igdb_id ?? g.catalog_game_id}-${g.primary_system}`}
                        className={styles.card}
                        role="button"
                        tabIndex={0}
                        onClick={() => openTitle(g)}
                        onKeyDown={(e) => {
                          if (e.target !== e.currentTarget) return;
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            openTitle(g);
                          }
                        }}
                      >
                        <div className={styles.poster}>
                          <CoverImg
                            src={cover}
                            alt=""
                            loading="lazy"
                            fallback={
                              <div className={styles.posterPh}>
                                <span>{initialsFor(g.name)}</span>
                              </div>
                            }
                          />
                          <div className={styles.posterTop}>
                            <span
                              className={`${styles.chipDark} ${
                                g.owned ? styles.chipOwned : g.wishlisted ? styles.chipWish : ''
                              }`}
                            >
                              {g.owned
                                ? 'Owned'
                                : g.roms_owned > 0
                                  ? ownedLabel({
                                      owned: false,
                                      roms_owned: g.roms_owned,
                                      roms_total: g.roms_total,
                                    })
                                  : g.wishlisted
                                    ? 'Wishlisted'
                                    : g.roles.includes('developer') && g.roles.includes('publisher')
                                      ? 'Dev & Pub'
                                      : g.roles.includes('developer')
                                        ? 'Developed'
                                        : 'Published'}
                            </span>
                            {g.rating != null ? (
                              <span className={styles.chipDark}>★ {Math.round(g.rating)}</span>
                            ) : null}
                          </div>

                          <span className={styles.posterConsole}>
                            <ConsoleLogo code={g.primary_system} size={13} />
                            <span>{g.primary_system_label}</span>
                          </span>

                          <button
                            type="button"
                            className={styles.getBtn}
                            aria-label={`Get ${g.name}`}
                            title={`Get ${g.name}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              openGet(g);
                            }}
                          >
                            ⤓
                          </button>
                        </div>

                        <span className={styles.cardTitle}>{g.name}</span>
                        <span className={styles.cardMeta}>
                          {yr ? <span>{yr}</span> : null}
                          {g.genres[0] ? (
                            <>
                              {yr ? <span>·</span> : null}
                              <span>{g.genres[0]}</span>
                            </>
                          ) : null}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          </>
        )}

        <GameGetModal target={getTarget} onClose={() => setGetTarget(null)} />
      </div>
    </PageFrame>
  );
}
