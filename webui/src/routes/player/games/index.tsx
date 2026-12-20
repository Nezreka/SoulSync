/**
 * Desktop /player Games Library (/player/games).
 *
 * Parity with /player/movies and /player/tv:
 * - For you: Hero Spotlight with ambient console glow, Continue Playing (per-profile),
 *   Live Now (Watch Live / Join Co-op), Browse by Console (official vector logos),
 *   Co-op & Couch Multiplayer, Recently Added, and Top Rated Classics.
 * - Consoles: Full console logo grid with owned counts.
 * - Library: Best-in-class filter & sort workbench (search, console, genre, era,
 *   co-op/saved quick filters, sort, grid/list view toggle) + 1-click Play.
 */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useState, type CSSProperties } from 'react';

import { appURL } from '@/platform/url-base';
import { CONSOLE_BRAND_RGB, ConsoleLogo, ConsoleWordmark } from '@/routes/games/-ui/console-logos';
import { RemotePlayShelf } from '@/routes/games/-ui/remote-play-shelf';

import type { PlayerGame } from '../-player.api';

import { ago } from '../-lib/format';
import { remoteImage } from '../-lib/images';
import { type RailCard } from '../-lib/rails';
import { playTimeText, playerGamesCatalogQuery } from '../-player.api';
import { ControllerModal } from '../-ui/controller-modal';
import g from '../-ui/games-player.module.css';
import { GamepadIcon, PlayIcon } from '../-ui/icons';
import {
  Art,
  Badge,
  CardRail,
  Empty,
  PlayerLink,
  Tabs,
  useViewMode,
  ViewToggle,
  styles as k,
} from '../-ui/kit';
import { NotPartOfProfile } from '../-ui/not-part';
import { useSections } from '../-ui/sections';
import { useGameControllers } from '../-ui/use-game-controllers';

type GamesTab = 'foryou' | 'consoles' | 'library';
type GamesSort = 'added' | 'title' | 'rating' | 'year' | 'played' | 'console';
type QuickFilter = 'all' | 'coop' | 'saved' | 'resume';

interface GamesSearch {
  tab?: GamesTab;
  console?: string;
  genre?: string;
  decade?: string;
  filter?: QuickFilter;
  sort?: GamesSort;
  q?: string;
}

const VALID_TABS = new Set<GamesTab>(['foryou', 'consoles', 'library']);
const VALID_SORTS = new Set<GamesSort>(['added', 'title', 'rating', 'year', 'played', 'console']);
const VALID_FILTERS = new Set<QuickFilter>(['all', 'coop', 'saved', 'resume']);

function validateGamesSearch(raw: Record<string, unknown>): GamesSearch {
  const str = (v: unknown) => (typeof v === 'string' && v.trim() ? v.trim() : undefined);
  const tab = str(raw.tab) as GamesTab | undefined;
  const sort = str(raw.sort) as GamesSort | undefined;
  const filter = str(raw.filter) as QuickFilter | undefined;
  return {
    tab: tab && VALID_TABS.has(tab) ? tab : undefined,
    console: str(raw.console),
    genre: str(raw.genre),
    decade: str(raw.decade),
    filter: filter && VALID_FILTERS.has(filter) ? filter : undefined,
    sort: sort && VALID_SORTS.has(sort) ? sort : undefined,
    q: str(raw.q),
  };
}

/** the HTTP status a refused catalog load came back with (ky's HTTPError carries it) */
function catalogErrorStatus(err: unknown): number | undefined {
  return (err as { response?: { status?: number } } | null)?.response?.status;
}

export const Route = createFileRoute('/player/games/')({
  validateSearch: validateGamesSearch,
  component: PlayerGamesPage,
});

function decadeLabel(year: number | null): string | null {
  if (!year || year < 1970) return null;
  return `${Math.floor(year / 10) * 10}s`;
}

function gameRailCard(game: PlayerGame): RailCard {
  return {
    key: `pgame:${game.id}`,
    title: game.name,
    subtitle:
      [game.system_name, game.year].filter(Boolean).join(' · ') || game.system.toUpperCase(),
    art: remoteImage(game.boxart_url),
    href: `/player/games/${encodeURIComponent(game.system)}/${game.id}`,
    shape: 'poster',
    badge: game.rating ? `★ ${Math.round(game.rating)}` : game.coop ? 'CO-OP' : undefined,
  };
}

function PlayerGamesPage() {
  const sections = useSections();
  const navigate = useNavigate({ from: '/player/games/' });
  const search = Route.useSearch();
  const [view, setView] = useViewMode('games');
  const [padModalOpen, setPadModalOpen] = useState(false);
  const [spotIdx, setSpotIdx] = useState(0);
  const { controllers, activeController } = useGameControllers();

  const catalogQ = useQuery({ ...playerGamesCatalogQuery(), enabled: sections.games });
  const data = catalogQ.data;
  const games = useMemo(() => data?.games ?? [], [data]);
  const systems = useMemo(() => data?.systems ?? [], [data]);
  const continuePlaying = useMemo(() => data?.continue_playing ?? [], [data]);
  const liveSessions = useMemo(() => data?.live_sessions ?? [], [data]);

  const {
    console: sysFilter = '',
    genre = '',
    decade = '',
    filter = 'all',
    sort = 'added',
    q = '',
  } = search;
  const hasFilters = Boolean(sysFilter || genre || decade || filter !== 'all' || q);
  const tab: GamesTab = search.tab ?? (hasFilters ? 'library' : 'foryou');

  const updateSearch = (patch: Partial<GamesSearch>) => {
    void navigate({
      search: (prev) => ({
        ...prev,
        ...patch,
      }),
      replace: true,
    });
  };

  // Spotlight slides: prioritize profile's recently played, then highest rated with art
  const spotlightGames = useMemo(() => {
    const byId = new Map(games.map((item) => [item.id, item]));
    const picked: PlayerGame[] = [];
    const seen = new Set<number>();
    for (const c of continuePlaying) {
      const hit = byId.get(c.game_id);
      if (hit && !seen.has(hit.id)) {
        seen.add(hit.id);
        picked.push(hit);
      }
      if (picked.length >= 3) break;
    }
    const topRated = [...games]
      .sort((a, b) => (b.rating ?? 0) - (a.rating ?? 0))
      .filter((item) => item.boxart_url || item.backdrop_url);
    for (const item of topRated) {
      if (!seen.has(item.id)) {
        seen.add(item.id);
        picked.push(item);
      }
      if (picked.length >= 5) break;
    }
    for (const item of games) {
      if (!seen.has(item.id)) {
        seen.add(item.id);
        picked.push(item);
      }
      if (picked.length >= 5) break;
    }
    return picked;
  }, [games, continuePlaying]);

  useEffect(() => {
    if (spotlightGames.length <= 1) return;
    const id = window.setInterval(() => {
      setSpotIdx((i) => (i + 1) % spotlightGames.length);
    }, 9000);
    return () => window.clearInterval(id);
  }, [spotlightGames.length]);

  const activeSpotlight = spotlightGames[spotIdx % Math.max(1, spotlightGames.length)] ?? null;
  const activeSpotlightLive = activeSpotlight
    ? (liveSessions.find((s) => s.game_id === activeSpotlight.id) ?? null)
    : null;

  // Facets for Library filters
  const genres = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of games) {
      for (const gn of item.genres) counts.set(gn, (counts.get(gn) ?? 0) + 1);
    }
    return [...counts.entries()]
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .map(([n]) => n);
  }, [games]);

  const decades = useMemo(() => {
    const set = new Set<string>();
    for (const item of games) {
      const d = decadeLabel(item.year);
      if (d) set.add(d);
    }
    return [...set].sort();
  }, [games]);

  const filteredGames = useMemo(() => {
    const needle = q.toLowerCase();
    const list = games.filter((item) => {
      if (sysFilter && item.system !== sysFilter) return false;
      if (genre && !item.genres.includes(genre)) return false;
      if (decade && decadeLabel(item.year) !== decade) return false;
      if (filter === 'coop' && !item.coop && (item.max_players_offline ?? 1) < 2) return false;
      if (filter === 'saved' && !item.has_sram && !item.has_instant_resume) return false;
      if (filter === 'resume' && !item.has_instant_resume) return false;
      if (needle) {
        const hay = [
          item.name,
          item.system_name,
          item.system,
          item.developer ?? '',
          item.publisher ?? '',
          ...item.genres,
        ]
          .join(' ')
          .toLowerCase();
        if (!hay.includes(needle)) return false;
      }
      return true;
    });

    const sorted = [...list];
    if (sort === 'title') {
      sorted.sort((a, b) => a.name.localeCompare(b.name));
    } else if (sort === 'rating') {
      sorted.sort((a, b) => (b.rating ?? -1) - (a.rating ?? -1) || a.name.localeCompare(b.name));
    } else if (sort === 'year') {
      sorted.sort((a, b) => (b.year ?? 0) - (a.year ?? 0) || a.name.localeCompare(b.name));
    } else if (sort === 'played') {
      sorted.sort(
        (a, b) =>
          String(b.last_played_at ?? '').localeCompare(String(a.last_played_at ?? '')) ||
          a.name.localeCompare(b.name),
      );
    } else if (sort === 'console') {
      sorted.sort(
        (a, b) => a.system_name.localeCompare(b.system_name) || a.name.localeCompare(b.name),
      );
    } else {
      // Recently added (default order from server)
      sorted.sort(
        (a, b) =>
          String(b.imported_at ?? '').localeCompare(String(a.imported_at ?? '')) ||
          a.name.localeCompare(b.name),
      );
    }
    return sorted;
  }, [games, sysFilter, genre, decade, filter, q, sort]);

  const coopCards = useMemo(
    () =>
      games
        .filter((item) => item.coop || (item.max_players_offline ?? 1) >= 2)
        .slice(0, 24)
        .map(gameRailCard),
    [games],
  );

  const topRatedCards = useMemo(
    () =>
      [...games]
        .filter((item) => (item.rating ?? 0) > 0)
        .sort((a, b) => (b.rating ?? 0) - (a.rating ?? 0))
        .slice(0, 24)
        .map(gameRailCard),
    [games],
  );

  const recentCards = useMemo(() => games.slice(0, 24).map(gameRailCard), [games]);

  // Surprise me: a game from the library, picked once a visit, leaning to
  // ones not played yet (then the least played)
  const surprise = useMemo(() => {
    if (!games.length) return null;
    const unplayed = games.filter((gm) => !gm.play_seconds);
    const pool = unplayed.length
      ? unplayed
      : [...games].sort((a, b) => (a.play_seconds ?? 0) - (b.play_seconds ?? 0)).slice(0, 12);
    return pool[Math.floor(Math.random() * pool.length)] ?? null;
  }, [games]);

  // this profile's starred games, newest first
  const favoriteCards = useMemo(() => {
    const byId = new Map(games.map((gm) => [gm.id, gm]));
    return (data?.favorites ?? [])
      .map((id) => byId.get(id))
      .filter((gm): gm is PlayerGame => Boolean(gm))
      .map(gameRailCard);
  }, [data, games]);

  // wide cards, the game's own scene where it has one: where you were,
  // when, and whether it picks up exactly there (Instant Resume)
  const continueCards = useMemo<RailCard[]>(() => {
    const byId = new Map(games.map((gm) => [gm.id, gm]));
    return continuePlaying.map((item) => {
      const game = byId.get(item.game_id);
      const when = ago(item.last_played_at);
      return {
        key: `gcont:${item.game_id}`,
        title: item.game_name,
        subtitle: [
          game?.system_name ?? item.system.toUpperCase(),
          item.has_instant_resume ? 'Instant Resume' : 'In-game save',
          when,
        ]
          .filter(Boolean)
          .join(' · '),
        art: remoteImage(game?.backdrop_url ?? item.boxart_url),
        href: `/player/games/play/${item.game_id}`,
        shape: 'wide',
        badge: item.has_instant_resume ? 'RESUME' : 'SAVED',
      };
    });
  }, [continuePlaying, games]);

  if (!sections.games) return <NotPartOfProfile what="Games" />;

  return (
    <>
      <div className={g.headRow}>
        <h1>Games</h1>
        {surprise ? (
          <PlayerLink
            href={`/player/games/${encodeURIComponent(surprise.system)}/${surprise.id}`}
            className={k.btn}
            title={`Surprise me: ${surprise.name}`}
            data-nav
          >
            Surprise me
          </PlayerLink>
        ) : null}
        <button
          type="button"
          className={g.controllerPill}
          data-connected={activeController ? 'true' : undefined}
          onClick={() => setPadModalOpen(true)}
          data-nav
        >
          <span className={g.statusDot} data-live={activeController ? 'true' : undefined} />
          <GamepadIcon />
          <span>
            {activeController
              ? controllers.length > 1
                ? `${activeController.name} (+${controllers.length - 1})`
                : `${activeController.name} · Ready`
              : 'Controllers · USB / Bluetooth'}
          </span>
        </button>
      </div>

      <div className={k.browseTabs}>
        <Tabs
          label="Games sections"
          value={tab}
          options={[
            { value: 'foryou' as GamesTab, label: 'For you' },
            { value: 'consoles' as GamesTab, label: `Consoles (${systems.length})` },
            { value: 'library' as GamesTab, label: `Library (${games.length})` },
          ]}
          onChange={(next) => updateSearch({ tab: next })}
        />
      </div>

      {catalogQ.isLoading ? (
        <div className={k.skeleton} style={{ height: '48vh', margin: '0 var(--pl-gutter)' }} />
      ) : null}

      {catalogQ.isError ? (
        <div style={{ padding: '0 var(--pl-gutter)' }}>
          {/* the server says why: games off for this profile (403), not set up (409) */}
          {catalogErrorStatus(catalogQ.error) === 403 ? (
            <Empty title="Games are off for this profile">
              Whoever runs this server can turn them on for you. You can still watch live games from
              Watching now.
            </Empty>
          ) : catalogErrorStatus(catalogQ.error) === 409 ? (
            <Empty title="Games aren't set up on this server yet">
              An admin finishes setting them up on the Games page of the manager.
            </Empty>
          ) : (
            <Empty title="Could not load your games library">Try refreshing in a moment.</Empty>
          )}
        </div>
      ) : null}

      {data && !data.ready && games.length === 0 ? (
        <div style={{ padding: '0 var(--pl-gutter)' }}>
          <Empty title="Games setup isn’t finished yet">
            {sections.isAdmin ? (
              <>
                Configure IGDB, ScreenScraper, and your ROM library folder in SoulSync Settings to
                start playing here.{' '}
                <a
                  href={appURL('/settings?media=games&tab=library&view=folders&kind=games')}
                  style={{ color: 'var(--accent-light)', fontWeight: 700 }}
                >
                  Open Games Settings →
                </a>
              </>
            ) : (
              'Ask an admin to finish Games setup and import ROMs to play here.'
            )}
          </Empty>
        </div>
      ) : null}

      {data && data.ready && games.length === 0 ? (
        <div style={{ padding: '0 var(--pl-gutter)' }}>
          <Empty title="No verified games in your library yet">
            {sections.isAdmin ? (
              <>
                Import or download verified ROMs on the Games side and they will appear here ready
                to play.{' '}
                <a
                  href={appURL('/games/import')}
                  style={{ color: 'var(--accent-light)', fontWeight: 700 }}
                >
                  Open ROM Import →
                </a>
              </>
            ) : (
              'Once games are added to this server, you can browse and play them here with your own profile saves.'
            )}
          </Empty>
        </div>
      ) : null}

      {/* ── FOR YOU TAB ───────────────────────────────────────────────────── */}
      {data && games.length > 0 && tab === 'foryou' ? (
        <>
          {activeSpotlight ? (
            <section
              className={g.spotlight}
              aria-label="Featured game"
              style={
                {
                  '--console-rgb': CONSOLE_BRAND_RGB[activeSpotlight.system] ?? 'var(--accent-rgb)',
                } as CSSProperties
              }
            >
              {activeSpotlight.backdrop_url || activeSpotlight.boxart_url ? (
                <img
                  className={g.spotlightBg}
                  src={
                    remoteImage(activeSpotlight.backdrop_url ?? activeSpotlight.boxart_url) ?? ''
                  }
                  alt=""
                />
              ) : null}
              <div className={g.spotlightScrim} />

              <div className={g.spotlightBody}>
                <div className={g.spotlightEyebrow}>
                  <ConsoleLogo code={activeSpotlight.system} size={20} />
                  <span>{activeSpotlight.system_name}</span>
                  {activeSpotlight.has_instant_resume ? (
                    <Badge tone="yes">Instant Resume</Badge>
                  ) : activeSpotlight.has_sram ? (
                    <Badge tone="yes">Saved on your profile</Badge>
                  ) : null}
                  {activeSpotlight.coop ? <Badge>Co-op</Badge> : null}
                </div>

                <h2 className={g.spotlightTitle}>{activeSpotlight.name}</h2>

                <div className={g.spotlightMeta}>
                  {(activeSpotlight.disc_count ?? 0) > 1 ? (
                    <span>{activeSpotlight.disc_count} discs</span>
                  ) : null}
                  {playTimeText(activeSpotlight.play_seconds) ? (
                    <span>{playTimeText(activeSpotlight.play_seconds)} played</span>
                  ) : null}
                  {activeSpotlight.year ? <span>{activeSpotlight.year}</span> : null}
                  {activeSpotlight.developer ? <span>{activeSpotlight.developer}</span> : null}
                  {activeSpotlight.rating ? (
                    <span>★ {Math.round(activeSpotlight.rating)}/100</span>
                  ) : null}
                  {activeSpotlight.genres.slice(0, 3).map((gn) => (
                    <Badge key={gn}>{gn}</Badge>
                  ))}
                </div>

                {activeSpotlight.summary ? (
                  <p className={g.spotlightSummary}>{activeSpotlight.summary}</p>
                ) : null}

                <div className={g.spotlightActions}>
                  <PlayerLink
                    href={`/player/games/play/${activeSpotlight.id}`}
                    className={k.btnPrimary}
                    data-nav
                  >
                    <PlayIcon />
                    {activeSpotlight.has_instant_resume || activeSpotlight.has_sram
                      ? 'Continue playing'
                      : 'Play now'}
                  </PlayerLink>
                  {activeSpotlightLive ? (
                    <PlayerLink
                      href={`/player/games/watch/${encodeURIComponent(activeSpotlightLive.id)}`}
                      className={k.btn}
                      data-nav
                    >
                      {activeSpotlightLive.coop_available ? 'Watch or Join Co-op' : 'Watch Live'}
                    </PlayerLink>
                  ) : null}
                  <PlayerLink
                    href={`/player/games/${encodeURIComponent(activeSpotlight.system)}/${activeSpotlight.id}`}
                    className={k.btn}
                    data-nav
                  >
                    Details &amp; Saves
                  </PlayerLink>
                </div>

                {spotlightGames.length > 1 ? (
                  <div className={g.spotlightDots} role="tablist" aria-label="Spotlight slides">
                    {spotlightGames.map((item, idx) => (
                      <button
                        key={item.id}
                        type="button"
                        role="tab"
                        aria-selected={idx === spotIdx % spotlightGames.length}
                        aria-label={`Spotlight ${item.name}`}
                        className={g.spotlightDot}
                        data-active={idx === spotIdx % spotlightGames.length ? 'true' : undefined}
                        onClick={() => setSpotIdx(idx)}
                      />
                    ))}
                  </div>
                ) : null}
              </div>

              {activeSpotlight.boxart_url ? (
                <div className={g.spotlightCover}>
                  <img src={remoteImage(activeSpotlight.boxart_url) ?? ''} alt="" />
                </div>
              ) : null}
            </section>
          ) : null}

          {liveSessions.length > 0 ? (
            <section className={k.rail} aria-label="Live games">
              <div className={k.railHead}>
                <h2 className={k.sectionTitle}>Live now · Watch or Join Co-op</h2>
                <span className={k.railMore}>
                  {liveSessions.length} {liveSessions.length === 1 ? 'session' : 'sessions'}
                </span>
              </div>
              <div className={g.liveGrid}>
                {liveSessions.map((sess) => (
                  <article key={sess.id} className={g.liveCard}>
                    <div className={g.liveTop}>
                      <span className={g.liveBadge}>● LIVE · {sess.system_code.toUpperCase()}</span>
                      <span
                        style={{ fontSize: 'calc(var(--u) * 0.78)', color: 'var(--pl-text-3)' }}
                      >
                        {sess.viewer_count} watching
                      </span>
                    </div>
                    <div>
                      <div style={{ fontWeight: 700, fontSize: 'calc(var(--u) * 1.02)' }}>
                        {sess.game_name}
                      </div>
                      <div style={{ fontSize: 'calc(var(--u) * 0.8)', color: 'var(--pl-text-2)' }}>
                        {sess.coop_available
                          ? `Up to ${sess.max_players || 2}P co-op · Live chat & handoff`
                          : 'Spectator stream · Live chat & controller handoff'}
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: 'calc(var(--u) * 0.5)', flexWrap: 'wrap' }}>
                      <PlayerLink
                        href={`/player/games/watch/${encodeURIComponent(sess.id)}`}
                        className={k.btnPrimary}
                        data-nav
                      >
                        <PlayIcon />
                        {sess.coop_available ? 'Watch / Join Co-op' : 'Watch Live'}
                      </PlayerLink>
                      <PlayerLink
                        href={`/player/games/${encodeURIComponent(sess.system_code)}/${sess.game_id}`}
                        className={k.btn}
                        data-nav
                      >
                        Details
                      </PlayerLink>
                    </div>
                  </article>
                ))}
              </div>
            </section>
          ) : null}

          {continueCards.length > 0 ? (
            <CardRail title="Continue playing" cards={continueCards} />
          ) : null}
          <RemotePlayShelf variant="player" />
          {favoriteCards.length > 0 ? <CardRail title="Favorites" cards={favoriteCards} /> : null}

          {systems.length > 0 ? (
            <section className={k.rail} aria-label="Browse by console">
              <div className={k.railHead}>
                <h2 className={k.sectionTitle}>Consoles</h2>
                <button
                  type="button"
                  className={k.railMore}
                  style={{ background: 'none', border: 0, cursor: 'pointer' }}
                  onClick={() => updateSearch({ tab: 'consoles' })}
                >
                  All {systems.length}
                </button>
              </div>
              <div className={g.consoleStrip}>
                {systems.map((sys) => (
                  <button
                    key={sys.code}
                    type="button"
                    className={g.consoleCard}
                    style={
                      {
                        '--console-rgb': CONSOLE_BRAND_RGB[sys.code] ?? 'var(--accent-rgb)',
                      } as CSSProperties
                    }
                    onClick={() => updateSearch({ tab: 'library', console: sys.code })}
                    data-nav
                  >
                    <span className={g.consoleLogoBox}>
                      <ConsoleWordmark code={sys.code} />
                    </span>
                    <span className={g.consoleCount}>
                      {sys.owned_games} {sys.owned_games === 1 ? 'game' : 'games'}
                    </span>
                  </button>
                ))}
              </div>
            </section>
          ) : null}

          {coopCards.length > 0 ? (
            <CardRail
              title="Co-op & couch multiplayer"
              cards={coopCards}
              more={{ to: '/player/games?tab=library&filter=coop', label: 'See all' }}
            />
          ) : null}

          {recentCards.length > 0 ? (
            <CardRail
              title="Recently added"
              cards={recentCards}
              more={{ to: '/player/games?tab=library', label: `All ${games.length}` }}
            />
          ) : null}

          {topRatedCards.length > 0 ? (
            <CardRail
              title="Highest rated classics"
              cards={topRatedCards}
              more={{ to: '/player/games?tab=library&sort=rating', label: 'See all' }}
            />
          ) : null}
        </>
      ) : null}

      {/* ── CONSOLES TAB ──────────────────────────────────────────────────── */}
      {data && games.length > 0 && tab === 'consoles' ? (
        <div className={g.consoleGrid} style={{ paddingBottom: 'calc(var(--u) * 2.5)' }}>
          {systems.map((sys) => (
            <button
              key={sys.code}
              type="button"
              className={g.consoleCard}
              style={
                {
                  '--console-rgb': CONSOLE_BRAND_RGB[sys.code] ?? 'var(--accent-rgb)',
                } as CSSProperties
              }
              onClick={() => updateSearch({ tab: 'library', console: sys.code })}
              data-nav
            >
              <span className={g.consoleLogoBox}>
                <ConsoleWordmark code={sys.code} />
              </span>
              <span className={g.consoleCount}>
                {sys.name} · {sys.owned_games} {sys.owned_games === 1 ? 'game' : 'games'}
              </span>
            </button>
          ))}
        </div>
      ) : null}

      {/* ── LIBRARY TAB ───────────────────────────────────────────────────── */}
      {data && games.length > 0 && tab === 'library' ? (
        <>
          <div className={g.toolbar}>
            <div className={g.toolbarRow}>
              <input
                type="search"
                className={g.searchInput}
                placeholder="Search games, studios, consoles, genres…"
                aria-label="Filter games library"
                value={q}
                onChange={(e) => updateSearch({ q: e.target.value || undefined })}
              />
              <select
                className={g.select}
                aria-label="Filter by console"
                value={sysFilter}
                onChange={(e) => updateSearch({ console: e.target.value || undefined })}
              >
                <option value="">All consoles ({systems.length})</option>
                {systems.map((sys) => (
                  <option key={sys.code} value={sys.code}>
                    {sys.name} ({sys.owned_games})
                  </option>
                ))}
              </select>
              {genres.length > 0 ? (
                <select
                  className={g.select}
                  aria-label="Filter by genre"
                  value={genre}
                  onChange={(e) => updateSearch({ genre: e.target.value || undefined })}
                >
                  <option value="">All genres</option>
                  {genres.map((gn) => (
                    <option key={gn} value={gn}>
                      {gn}
                    </option>
                  ))}
                </select>
              ) : null}
              {decades.length > 0 ? (
                <select
                  className={g.select}
                  aria-label="Filter by era"
                  value={decade}
                  onChange={(e) => updateSearch({ decade: e.target.value || undefined })}
                >
                  <option value="">All eras</option>
                  {decades.map((d) => (
                    <option key={d} value={d}>
                      {d}
                    </option>
                  ))}
                </select>
              ) : null}
              <select
                className={g.select}
                aria-label="Sort games"
                value={sort}
                onChange={(e) => updateSearch({ sort: e.target.value as GamesSort })}
              >
                <option value="added">Recently added</option>
                <option value="played">Recently played</option>
                <option value="title">Title (A–Z)</option>
                <option value="rating">Highest rated</option>
                <option value="year">Release year</option>
                <option value="console">Console</option>
              </select>
              <ViewToggle value={view} onChange={setView} />
            </div>

            <div className={g.toolbarRow}>
              <div className={g.filterPills} role="group" aria-label="Quick filters">
                {(
                  [
                    ['all', 'All games'],
                    ['coop', 'Co-op & Multiplayer'],
                    ['saved', 'Your saves'],
                    ['resume', 'Instant Resume'],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    className={g.filterPill}
                    data-active={filter === key ? 'true' : undefined}
                    onClick={() => updateSearch({ filter: key === 'all' ? undefined : key })}
                    data-nav
                  >
                    {label}
                  </button>
                ))}
                {hasFilters ? (
                  <button
                    type="button"
                    className={g.filterPill}
                    onClick={() =>
                      updateSearch({
                        console: undefined,
                        genre: undefined,
                        decade: undefined,
                        filter: undefined,
                        q: undefined,
                      })
                    }
                    data-nav
                  >
                    Clear filters
                  </button>
                ) : null}
              </div>
              <span className={g.countLabel}>
                {filteredGames.length} {filteredGames.length === 1 ? 'game' : 'games'}
              </span>
            </div>
          </div>

          {filteredGames.length === 0 ? (
            <div style={{ padding: '0 var(--pl-gutter)' }}>
              <Empty title="No games match these filters">
                Try clearing a console, genre, or quick filter.
              </Empty>
            </div>
          ) : view === 'list' ? (
            <div className={g.gameList}>
              {filteredGames.map((item) => (
                <div key={item.id} className={g.gameListRow}>
                  <PlayerLink
                    href={`/player/games/${encodeURIComponent(item.system)}/${item.id}`}
                    className={g.listThumb}
                  >
                    <Art src={remoteImage(item.boxart_url)} alt={item.name} />
                  </PlayerLink>
                  <div className={g.listMain}>
                    <PlayerLink
                      href={`/player/games/${encodeURIComponent(item.system)}/${item.id}`}
                      className={g.gameTitle}
                      style={{ textDecoration: 'none' }}
                    >
                      {item.name}
                    </PlayerLink>
                    <div className={g.gameSub}>
                      <span>{item.system_name}</span>
                      {item.year ? <span>· {item.year}</span> : null}
                      {item.developer ? <span>· {item.developer}</span> : null}
                      {item.rating ? <span>· ★ {Math.round(item.rating)}</span> : null}
                      {item.has_instant_resume ? (
                        <span className={g.saveChip}>· Instant Resume</span>
                      ) : item.has_sram ? (
                        <span className={g.saveChip}>· Saved</span>
                      ) : null}
                    </div>
                  </div>
                  <div className={g.listActions}>
                    <PlayerLink
                      href={`/player/games/play/${item.id}`}
                      className={k.btnPrimary}
                      data-nav
                    >
                      <PlayIcon />
                      Play
                    </PlayerLink>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className={g.gameGrid}>
              {filteredGames.map((item) => (
                <div
                  key={item.id}
                  className={g.gameCard}
                  style={
                    {
                      '--console-rgb': CONSOLE_BRAND_RGB[item.system] ?? 'var(--accent-rgb)',
                    } as CSSProperties
                  }
                >
                  <div className={g.gameArtWrap}>
                    <PlayerLink
                      href={`/player/games/${encodeURIComponent(item.system)}/${item.id}`}
                      style={{ display: 'block', width: '100%', height: '100%' }}
                      data-nav
                    >
                      <Art
                        src={remoteImage(item.boxart_url)}
                        alt={item.name}
                        className={g.gameArtImg}
                      />
                    </PlayerLink>
                    <div className={g.gameBadgesTop}>
                      <span className={g.sysPill}>{item.system}</span>
                      {item.rating ? (
                        <span className={g.ratingPill}>★ {Math.round(item.rating)}</span>
                      ) : null}
                    </div>
                    <PlayerLink
                      href={`/player/games/play/${item.id}`}
                      className={g.quickPlayBtn}
                      aria-label={`Play ${item.name}`}
                      title={`Play ${item.name}`}
                      data-nav
                    >
                      <PlayIcon />
                    </PlayerLink>
                  </div>
                  <PlayerLink
                    href={`/player/games/${encodeURIComponent(item.system)}/${item.id}`}
                    className={g.gameTitle}
                    style={{ textDecoration: 'none' }}
                  >
                    {item.name}
                  </PlayerLink>
                  <div className={g.gameSub}>
                    <span>{item.year ?? item.system_name}</span>
                    {item.coop ? <span>· Co-op</span> : null}
                    {item.has_instant_resume ? (
                      <span className={g.saveChip}>· Resume</span>
                    ) : item.has_sram ? (
                      <span className={g.saveChip}>· Saved</span>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      ) : null}

      {padModalOpen ? <ControllerModal onClose={() => setPadModalOpen(false)} /> : null}
    </>
  );
}
