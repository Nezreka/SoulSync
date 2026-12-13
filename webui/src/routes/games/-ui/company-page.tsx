/**
 * Games Developer & Publisher Studio Page (/games/company/$name).
 *
 * Parity with Video's Studio Detail page (video-studio.js), tailored for retro
 * games and the IGDB company hierarchy (e.g., Take-Two Interactive ↔ Rockstar):
 *   - Company logo / monogram, founded year, description, websites
 *   - Parent company link & Subsidiaries studio chip rail
 *   - One-click "Watchlist Developer" and "Watchlist Publisher" toggles
 *   - Developed / Published / All tabs + Console filter pills + Owned toggle
 *   - 3:4 poster grid linking to /games/$system/$titleId + shared Games Get Modal
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useState } from 'react';

import { Button } from '@/components/form/form';
import { PageFrame } from '@/components/page-header';
import { Badge, Notice, Skeleton } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import type { GamesCompanyGame } from '../-games.types';

import { addGamesWatch, fetchGameCompanyDetail, removeGamesWatch } from '../-games.api';
import { initialsFor, ownedLabel } from '../-games.format';
import styles from './company-page.module.css';
import { ConsoleLogo } from './console-logos';
import { GameGetModal, type GameGetTarget } from './game-get-modal';

type RoleFilter = 'all' | 'developer' | 'publisher';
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

export function GameCompanyPage({ name }: { name: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [roleFilter, setRoleFilter] = useState<RoleFilter>('all');
  const [consoleFilter, setConsoleFilter] = useState<string>('all');
  const [ownedOnly, setOwnedOnly] = useState(false);
  const [sortBy, setSortBy] = useState<SortKey>('rating');
  const [getTarget, setGetTarget] = useState<GameGetTarget | null>(null);
  const [logoFailed, setLogoFailed] = useState(false);

  // Reset per-studio UI state when navigating between parent/subsidiary studio pages
  useEffect(() => {
    setRoleFilter('all');
    setConsoleFilter('all');
    setOwnedOnly(false);
    setLogoFailed(false);
  }, [name]);

  const detail = useQuery({
    queryKey: ['games', 'company', name],
    queryFn: () => fetchGameCompanyDetail(name),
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

  const data = detail.data;
  const company = data?.company;

  const filteredGames = useMemo(() => {
    const base = data?.games ?? [];
    let list = base;
    if (roleFilter !== 'all') {
      list = list.filter((g) => g.roles.includes(roleFilter));
    }
    if (consoleFilter !== 'all') {
      list = list.filter((g) => g.systems.some((s) => s.code === consoleFilter));
    }
    if (ownedOnly) {
      list = list.filter((g) => g.owned || g.roms_owned > 0);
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
  }, [data?.games, roleFilter, consoleFilter, ownedOnly, sortBy]);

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

  return (
    <PageFrame id="games-company-page">
      <div className={styles.page}>
        <div className={styles.topBar}>
          <nav className={styles.crumbRow} aria-label="Breadcrumb">
            <button
              type="button"
              className={styles.crumbLink}
              style={{ border: 0, background: 'transparent', cursor: 'pointer', padding: 0 }}
              onClick={() => {
                if (window.history.length > 1) window.history.back();
                else void navigate({ to: '/games/search' });
              }}
            >
              ← Back
            </button>
            <span aria-hidden="true">/</span>
            <Link to="/games" className={styles.crumbLink}>
              Games
            </Link>
            <span aria-hidden="true">/</span>
            <span className={styles.crumbCurrent}>{company?.name || name}</span>
          </nav>

          <Link to="/games/watchlist" className={styles.crumbLink}>
            Games Watchlist →
          </Link>
        </div>

        {detail.isPending ? (
          <>
            <Skeleton style={{ height: 200, borderRadius: 18 }} />
            <div className={styles.grid}>
              {[0, 1, 2, 3, 4, 5].map((i) => (
                <Skeleton key={i} style={{ height: 240, borderRadius: 12 }} />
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
            <header className={styles.hero}>
              <div
                className={`${styles.logoBox} ${!company.logo_url || logoFailed ? styles.logoBoxFallback : ''}`}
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

              <div className={styles.heroBody}>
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
                  {company.founded_year ? <span>Founded {company.founded_year}</span> : null}
                  {company.parent ? (
                    <Link
                      to="/games/company/$name"
                      params={{ name: company.parent.name }}
                      className={styles.parentChip}
                    >
                      Parent: {company.parent.name} →
                    </Link>
                  ) : null}
                </div>

                <h1 className={styles.title}>{company.name}</h1>

                {company.description ? <p className={styles.desc}>{company.description}</p> : null}

                <div className={styles.statsRow}>
                  <span>
                    <strong>{data.stats.total_games}</strong> retro title
                    {data.stats.total_games === 1 ? '' : 's'}
                  </span>
                  {data.stats.developed_count > 0 ? (
                    <span>
                      <strong>{data.stats.developed_count}</strong> developed
                    </span>
                  ) : null}
                  {data.stats.published_count > 0 ? (
                    <span>
                      <strong>{data.stats.published_count}</strong> published
                    </span>
                  ) : null}
                  <span>
                    <strong>{data.stats.owned_games}</strong> owned
                  </span>
                </div>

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
                  {company.websites.slice(0, 1).map((w) => (
                    <a
                      key={w.url}
                      href={w.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={styles.crumbLink}
                    >
                      {w.label} ↗
                    </a>
                  ))}
                </div>

                <p className={styles.watchNote}>
                  Watchlisting a developer or publisher tells the Games Watchlist automation to
                  automatically add missing retro catalog titles by {company.name} to your Games
                  Wishlist whenever DAT catalogs load, update, or enrich.
                </p>
              </div>
            </header>

            {company.subsidiaries.length > 0 ? (
              <section className={styles.section}>
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>
                    Subsidiaries & Studios
                    <span className={styles.sectionCount}>{company.subsidiaries.length}</span>
                  </h2>
                </div>
                <div className={styles.subRail}>
                  {company.subsidiaries.map((sub) => (
                    <Link
                      key={sub.igdb_id}
                      to="/games/company/$name"
                      params={{ name: sub.name }}
                      className={styles.subChip}
                    >
                      {sub.name} →
                    </Link>
                  ))}
                </div>
              </section>
            ) : null}

            <section className={styles.section}>
              <div className={styles.sectionHead}>
                <h2 className={styles.sectionTitle}>
                  Retro Catalog
                  <span className={styles.sectionCount}>{filteredGames.length}</span>
                </h2>
              </div>

              {data.igdb_error ? (
                <Notice tone="warning">
                  IGDB lookup returned an error ({data.igdb_error}) — showing local catalog matches.
                </Notice>
              ) : null}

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
                  {data.stats.owned_games > 0 ? (
                    <button
                      type="button"
                      className={styles.pill}
                      aria-pressed={ownedOnly}
                      onClick={() => setOwnedOnly((v) => !v)}
                    >
                      Owned only
                    </button>
                  ) : null}
                </div>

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
                      onClick={() => setConsoleFilter((prev) => (prev === c.code ? 'all' : c.code))}
                    >
                      <ConsoleLogo code={c.code} size={14} />
                      {c.label} <span className={styles.pillCount}>{c.count}</span>
                    </button>
                  ))}
                </div>
              ) : null}

              {filteredGames.length === 0 ? (
                <div className={styles.empty}>
                  <p>No retro console games match the current filters for {company.name}.</p>
                </div>
              ) : (
                <div className={styles.grid}>
                  {filteredGames.map((g) => {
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
                          {cover ? (
                            <img src={cover} alt="" loading="lazy" />
                          ) : (
                            <div className={styles.posterPh}>
                              <span>{initialsFor(g.name)}</span>
                            </div>
                          )}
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
                                    : g.primary_system_label}
                            </span>
                            {g.rating != null ? (
                              <span className={styles.chipDark}>★ {Math.round(g.rating)}</span>
                            ) : null}
                          </div>

                          <button
                            type="button"
                            className={styles.getBtn}
                            aria-label={`Get ${g.name}`}
                            title={`Get ${g.name}`}
                            onClick={(e) => {
                              e.stopPropagation();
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
                                coverUrl: cover,
                                summary: g.summary,
                                releaseYear: yr,
                                developer: g.developer || company.name,
                                genres: g.genres,
                                rating: g.rating,
                                owned: g.owned,
                                romsOwned: g.roms_owned,
                                romsTotal: g.roms_total,
                                wishlisted: g.wishlisted,
                              });
                            }}
                          >
                            ⤓
                          </button>
                        </div>

                        <span className={styles.cardTitle}>{g.name}</span>
                        <span className={styles.cardMeta}>
                          <span>{g.primary_system_label}</span>
                          {yr ? (
                            <>
                              <span>·</span>
                              <span>{yr}</span>
                            </>
                          ) : null}
                          {g.roles.length > 0 ? (
                            <>
                              <span>·</span>
                              <span>
                                {g.roles.includes('developer') && g.roles.includes('publisher')
                                  ? 'Dev & Pub'
                                  : g.roles.includes('developer')
                                    ? 'Developed'
                                    : 'Published'}
                              </span>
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
