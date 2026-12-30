import { useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, Link, useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import type { DetailEpisode, VideoFile } from '../-player.types';

import { resumeFrom } from '../-engine/resume';
import { remaining, shortDate } from '../-lib/format';
import { backdropSet, remoteImage, stillSet, WIDE_SIZES } from '../-lib/images';
import { episodeItems } from '../-lib/play-items';
import { arrivalEpisode, playSearch, usePlayOnArrival } from '../-lib/play-on-arrival';
import { backdropUrl, fraction, moreLikeThis, posterUrl, proxiedImage } from '../-lib/rails';
import { rankVersions, resolutionLabel } from '../-lib/video';
import {
  episodeExtraQuery,
  extrasQuery,
  playerSettingsQuery,
  progressLookupQuery,
  requestOptionsQuery,
  requestTitle,
  showDetailQuery,
  showFilesQuery,
  videoCatalogQuery,
  type RequestMode,
  type RequestResult,
} from '../-player.api';
import { Comments } from '../-ui/comments';
import { MoreButton, openContextMenu, type ContextMenuTarget } from '../-ui/context-menu';
import { CopyButton } from '../-ui/copy-button';
import {
  DetailLayout,
  ExtrasVideos,
  Reviews,
  Gallery,
  InfoPanel,
  Keywords,
  MoreLikeThis,
  ownedByTmdb,
  RelatedDiscoveryRails,
  Section,
} from '../-ui/detail';
import { DownloadButton } from '../-ui/download-button';
import { Art, Badge, Hero, HScroll, ResumePlay, VerdictBadge, styles as s } from '../-ui/kit';
import { CrewList, mergeCrew, NetworkLink, VideoGenreLinks } from '../-ui/links';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { playItems } from '../-ui/playback/use-player';
import { PluginRows } from '../-ui/plugins/sections';
import { RateButton } from '../-ui/ratings/rate-sheet';
import { ServerReviews } from '../-ui/ratings/reviews-section';
import { ServerScore } from '../-ui/ratings/title-rating';
import { seasonReport, titleReport } from '../-ui/report-issue';
import { useSections } from '../-ui/sections';
import { BackgroundTrailer, TrailerButton } from '../-ui/trailer';
import {
  Facts,
  fileLanguages,
  LanguageSummary,
  languageName,
  languageNames,
  meaningfulAwards,
  Ratings,
} from '../-ui/video-facts';
import { CastRow, VersionPicker } from '../-ui/video-parts';
import { WatchlistButton } from '../-ui/watchlist';

export const Route = createFileRoute('/player/tv/$showId')({
  validateSearch: (
    search: Record<string, unknown>,
  ): { season?: number; episode?: number; play?: true } => {
    const sNum = Number(search.season);
    const eNum = Number(search.episode);
    return {
      ...(Number.isInteger(sNum) && sNum >= 0 ? { season: sNum } : {}),
      ...(Number.isInteger(eNum) && eNum >= 0 ? { episode: eNum } : {}),
      // ?play=1: the manager's Play button (#2525); with ?season= it plays that season
      ...playSearch(search),
    };
  },
  component: ShowPage,
});

function EpisodeRow({
  showId,
  showTitle,
  showTmdbId,
  seasonNumber,
  episode,
  files,
  position,
  duration,
  onPlay,
  filesKnown = true,
  requestMode = 'none',
  autoExpand = false,
}: {
  showId: number;
  showTitle: string;
  showTmdbId?: number | null;
  seasonNumber: number;
  episode: DetailEpisode;
  files: VideoFile[];
  position?: number;
  duration?: number | null;
  /** play this episode (and the rest of the show after it), in this version */
  onPlay?: (fileId?: number) => void;
  /** the show's file list has arrived (until then, ownership is the show's word) */
  filesKnown?: boolean;
  /** profile's show request permission ('download' | 'ask' | 'none') */
  requestMode?: RequestMode;
  autoExpand?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(autoExpand);
  const rowRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!autoExpand) return;
    setExpanded(true);
    const t = window.setTimeout(() => {
      rowRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, 120);
    return () => window.clearTimeout(t);
  }, [autoExpand]);
  const [reqBusy, setReqBusy] = useState(false);
  const [reqResult, setReqResult] = useState<RequestResult | null>(null);
  const queryClient = useQueryClient();
  // runtime on the picture only with the episode badges setting (the row below says it anyway)
  const badges = useQuery(playerSettingsQuery()).data?.settings?.show_episode_badges ?? false;
  const epExtra = useQuery({
    ...episodeExtraQuery(showTmdbId ?? 0, seasonNumber, episode.episode_number),
    enabled: expanded && !!showTmdbId && showTmdbId > 0,
  });
  // the show says what you own; the file list (versions, quality) only adds
  // detail. an episode is never greyed out just because that list is late
  const owned =
    episode.owned === true || (episode.owned !== false && (files.length > 0 || !filesKnown));
  const best = rankVersions(files)[0];
  const seconds =
    best?.runtime_seconds ??
    (episode.runtime_minutes
      ? episode.runtime_minutes * 60
      : epExtra.data?.runtime_minutes
        ? epExtra.data.runtime_minutes * 60
        : null);
  const done = position !== undefined ? fraction(position, duration ?? seconds) : undefined;
  const overview = episode.overview || epExtra.data?.overview || null;
  const langs = fileLanguages(best);
  const guestStars = epExtra.data?.guest_stars ?? [];
  const epCrew = epExtra.data?.crew ?? [];
  const epCode = `S${String(seasonNumber).padStart(2, '0')}E${String(episode.episode_number).padStart(2, '0')}`;
  const epIssueTitle = `${showTitle} · ${epCode}${episode.title ? ` — ${episode.title}` : ''}`;
  // not owned and not aired yet: a date after today, or no date at all
  const upcoming = !owned && (!episode.air_date || episode.air_date.slice(0, 10) > todayIso());
  const canRequestEpisode = !owned && !!showTmdbId && showTmdbId > 0 && requestMode !== 'none';
  const handleRequestEpisode = async () => {
    if (!canRequestEpisode || !showTmdbId || reqBusy) return;
    setReqBusy(true);
    try {
      const res = await requestTitle({
        kind: 'episode',
        tmdb_id: showTmdbId,
        title: showTitle,
        season: seasonNumber,
        episode: episode.episode_number,
        get: requestMode === 'download',
      });
      setReqResult(res);
      // the server stamps every asked-for episode: read it back so a page
      // change or another device says the same thing
      if (res.state !== 'error')
        void queryClient.invalidateQueries({ queryKey: ['player', 'show', showId] });
    } finally {
      setReqBusy(false);
    }
  };
  // already asked for, by anyone: the wishlist's own word, before any click
  const asked = owned ? null : (episode.wanted ?? null);
  const reqLabel =
    !reqResult && asked
      ? asked === 'requested'
        ? 'Requested'
        : asked === 'downloading'
          ? 'Downloading'
          : 'On your wishlist'
      : reqResult?.state === 'got'
        ? 'Added to wishlist'
        : reqResult?.state === 'asked'
          ? reqResult.already
            ? 'Already requested'
            : 'Requested'
          : reqResult?.state === 'on-the-way'
            ? 'On the way'
            : reqResult?.state === 'owned'
              ? 'In library'
              : reqBusy
                ? 'Requesting…'
                : requestMode === 'download'
                  ? 'Get episode'
                  : 'Request episode';
  const reqDone =
    (!reqResult && !!asked) ||
    reqResult?.state === 'got' ||
    reqResult?.state === 'asked' ||
    reqResult?.state === 'on-the-way' ||
    reqResult?.state === 'owned';
  /** the row's More menu: the same one right-click and the ⋯ open */
  const menuTarget = (): Omit<ContextMenuTarget, 'x' | 'y'> => ({
    kind: 'episode',
    id: String(episode.id),
    // the page's own merge of the player's place and the server's: its check is right
    watched: !!episode.watched,
    title: epIssueTitle,
    subtitle: showTitle,
    artwork: episode.has_still ? stillSet(episode.id).src : null,
    onPlay: owned && onPlay ? () => onPlay() : undefined,
    downloadType: owned ? 'episode' : null,
    downloadId: owned ? String(episode.id) : null,
    info: owned ? { type: 'episode', id: String(episode.id) } : null,
    report: titleReport('episode', episode.id, epIssueTitle, files),
  });
  return (
    <div
      ref={rowRef}
      className={s.episodeCard}
      style={
        autoExpand
          ? {
              boxShadow: '0 0 0 1.5px rgba(var(--accent-rgb, 129, 140, 248), 0.7)',
              borderRadius: 14,
            }
          : undefined
      }
      data-expanded={expanded ? 'true' : undefined}
      data-watched={episode.watched ? 'true' : undefined}
      data-missing={owned ? undefined : 'true'}
      data-upcoming={upcoming ? 'true' : undefined}
    >
      <div
        className={s.episodeHeader}
        role="button"
        tabIndex={0}
        aria-expanded={expanded}
        aria-label={`Episode ${episode.episode_number}: ${episode.title || `Episode ${episode.episode_number}`}`}
        onClick={() => setExpanded((v) => !v)}
        onContextMenu={(e) => {
          e.preventDefault();
          openContextMenu({ ...menuTarget(), x: e.clientX, y: e.clientY });
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            setExpanded((v) => !v);
          }
        }}
        data-show-id={showId}
        data-nav
      >
        <div
          className={s.episodeStill}
          onClick={(e) => {
            if (owned) {
              e.stopPropagation();
              onPlay?.();
            }
          }}
        >
          <Art
            src={episode.has_still ? stillSet(episode.id).src : null}
            srcSet={episode.has_still ? stillSet(episode.id).srcSet : undefined}
            sizes={WIDE_SIZES}
            alt={`Episode ${episode.episode_number}`}
          />
          <div className={s.episodeStillVignette} aria-hidden="true" />
          <span className={s.episodeNumBadge}>
            E{String(episode.episode_number).padStart(2, '0')}
          </span>
          {episode.watched ? (
            <span className={s.episodeWatchedBadge} title="Watched" aria-label="Watched">
              ✓
            </span>
          ) : null}
          {owned ? (
            <span className={s.episodePlayOrb} aria-hidden="true">
              ▶
            </span>
          ) : (
            // not aired yet reads differently from aired-but-missing
            <span
              className={s.episodeMissingPill}
              data-state={asked || reqDone ? 'wanted' : upcoming ? 'upcoming' : 'missing'}
            >
              {asked === 'requested' || (!asked && reqResult?.state === 'asked')
                ? 'REQUESTED'
                : asked === 'downloading'
                  ? 'DOWNLOADING'
                  : asked || reqDone
                    ? 'WANTED'
                    : upcoming
                      ? episode.air_date
                        ? `AIRS ${shortDate(episode.air_date).toUpperCase()}`
                        : 'NOT AIRED YET'
                      : 'MISSING'}
            </span>
          )}
          {badges && seconds ? (
            <span className={s.episodeRuntimeBadge}>{Math.max(1, Math.round(seconds / 60))}m</span>
          ) : null}
          {done !== undefined ? (
            <div className={s.rowBar}>
              <div className={s.progressFill} style={{ width: `${done * 100}%` }} />
            </div>
          ) : null}
        </div>
        <div className={s.rowMain}>
          <span className={s.rowTitle}>{episode.title || `Episode ${episode.episode_number}`}</span>
          <span className={s.rowSub}>
            {[
              upcoming && episode.air_date
                ? `Airs ${shortDate(episode.air_date)}`
                : shortDate(episode.air_date),
              episode.rating ? `★ ${episode.rating.toFixed(1)}` : '',
              best?.resolution ? resolutionLabel(best.resolution) : '',
              owned || upcoming ? '' : 'Not in library',
            ]
              .filter(Boolean)
              .join(' · ')}
            {position !== undefined && done !== undefined && done < 1
              ? ` · ${remaining(position, duration ?? seconds)}`
              : ''}
          </span>
          {!expanded && episode.overview ? (
            <span className={s.rowText}>{episode.overview}</span>
          ) : null}
        </div>
        <div className={s.rowEnd}>
          {canRequestEpisode ? (
            <button
              type="button"
              className={reqDone ? s.btn : s.epActionPrimary}
              disabled={reqBusy || reqDone}
              onClick={(e) => {
                e.stopPropagation();
                void handleRequestEpisode();
              }}
              style={
                reqDone
                  ? { height: 34, padding: '0 13px', fontSize: '0.8rem' }
                  : { height: 34, padding: '0 14px', fontSize: '0.8rem' }
              }
              data-nav
            >
              {reqLabel}
            </button>
          ) : null}
          {files.length > 1 ? (
            <button
              type="button"
              className={s.versionsToggle}
              aria-expanded={open}
              onClick={(e) => {
                e.stopPropagation();
                setOpen((v) => !v);
              }}
              data-nav
            >
              {files.length} versions
            </button>
          ) : null}
          {best?.playable ? (
            <VerdictBadge verdict={best.playable.verdict} reasons={best.playable.reasons} />
          ) : null}
          <MoreButton label={epIssueTitle} target={menuTarget} />
        </div>
      </div>
      {expanded ? (
        <div className={s.episodeExpandBody}>
          <div className={s.episodeChipRow}>
            <span className={s.epChipAccent}>{epCode}</span>
            {best?.resolution ? (
              <span className={s.epChip}>{resolutionLabel(best.resolution)}</span>
            ) : null}
            {best?.dynamic_range ? <span className={s.epChip}>{best.dynamic_range}</span> : null}
            {best?.atmos ? <span className={s.epChip}>Atmos</span> : null}
            {episode.rating || epExtra.data?.rating ? (
              <span className={s.epChipGold}>
                ★ {(episode.rating ?? epExtra.data?.rating ?? 0).toFixed(1)}
              </span>
            ) : null}
            {langs.audio.length ? (
              <span style={{ fontSize: '0.8rem', color: 'var(--pl-text-2)' }}>
                Audio: <LanguageSummary names={langs.audio} />
              </span>
            ) : null}
            {langs.subs.length ? (
              <span style={{ fontSize: '0.8rem', color: 'var(--pl-text-2)' }}>
                · Subtitles: <LanguageSummary names={langs.subs} />
              </span>
            ) : null}
          </div>

          {overview ? (
            <p
              style={{
                margin: 0,
                color: 'var(--pl-text-2)',
                fontSize: '0.94rem',
                lineHeight: 1.62,
              }}
            >
              {overview}
            </p>
          ) : null}

          <div className={s.episodeChipRow}>
            {owned ? (
              <button
                type="button"
                className={s.epActionPrimary}
                onClick={(e) => {
                  e.stopPropagation();
                  onPlay?.();
                }}
                data-nav
              >
                <span aria-hidden="true">▶</span>
                {position && done !== undefined && done < 1 ? 'Resume episode' : 'Play episode'}
              </button>
            ) : canRequestEpisode ? (
              <button
                type="button"
                className={reqDone ? s.btn : s.epActionPrimary}
                disabled={reqBusy || reqDone}
                onClick={(e) => {
                  e.stopPropagation();
                  void handleRequestEpisode();
                }}
                style={reqDone ? { height: 36, padding: '0 14px', fontSize: '0.82rem' } : undefined}
                data-nav
              >
                {reqLabel}
              </button>
            ) : null}
            {reqResult?.state === 'error' ? (
              <span style={{ fontSize: '0.82rem', color: '#ff7b7b' }}>{reqResult.message}</span>
            ) : null}
          </div>

          {epCrew.length > 0 ? (
            <div className={s.episodeChipRow}>
              {epCrew.map((c, idx) =>
                c.tmdb_id ? (
                  <Link
                    key={`${c.job}-${c.name}-${idx}`}
                    to="/player/person/$personId"
                    params={{ personId: String(c.tmdb_id) }}
                    className={s.episodeCrewChip}
                    data-nav
                  >
                    <span className={s.episodeCrewJob}>{c.job}:</span>
                    <span>{c.name}</span>
                  </Link>
                ) : (
                  <span key={`${c.job}-${c.name}-${idx}`} className={s.episodeCrewChip}>
                    <span className={s.episodeCrewJob}>{c.job}:</span>
                    <span>{c.name}</span>
                  </span>
                ),
              )}
            </div>
          ) : null}

          {guestStars.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <span className={s.episodeSubheading}>Guest stars &amp; cast</span>
              <HScroll className={s.people}>
                {guestStars.map((g, idx) => {
                  const content = (
                    <>
                      <span className={s.personPhoto}>
                        <Art src={remoteImage(g.photo)} alt={g.name} />
                      </span>
                      <span className={s.personName}>{g.name}</span>
                      {g.character ? <span className={s.personRole}>{g.character}</span> : null}
                    </>
                  );
                  return g.tmdb_id ? (
                    <Link
                      key={`${g.tmdb_id}-${idx}`}
                      to="/player/person/$personId"
                      params={{ personId: String(g.tmdb_id) }}
                      className={s.person}
                      data-nav
                    >
                      {content}
                    </Link>
                  ) : (
                    <div key={`${g.name}-${idx}`} className={s.person}>
                      {content}
                    </div>
                  );
                })}
              </HScroll>
            </div>
          ) : epExtra.isLoading && showTmdbId ? (
            <span style={{ fontSize: '0.82rem', color: 'var(--pl-text-2)' }}>
              Loading episode cast &amp; details…
            </span>
          ) : null}

          {files.length > 1 ? (
            <VersionPicker files={files} onChange={(fileId) => onPlay?.(fileId)} />
          ) : null}
        </div>
      ) : null}
      {open && !expanded ? (
        <div className={s.episodeExpandBody}>
          <VersionPicker files={files} onChange={(fileId) => onPlay?.(fileId)} />
        </div>
      ) : null}
    </div>
  );
}

function ShowPage() {
  const sections = useSections();
  const id = Number(Route.useParams().showId);
  const { season: wanted, episode: targetEpisode, play: playNow } = Route.useSearch();
  const navigate = useNavigate({ from: '/player/tv/$showId' });
  const ok = sections.tv && Number.isFinite(id);
  const detail = useQuery({ ...showDetailQuery(id), enabled: ok, retry: false });
  const catalog = useQuery({ ...videoCatalogQuery(), enabled: ok });
  const extras = useQuery({ ...extrasQuery('show', id), enabled: ok });
  const reqOptions = useQuery({ ...requestOptionsQuery(), enabled: ok });
  const showRequestMode: RequestMode = reqOptions.data?.show ?? 'none';

  const seasons = useMemo(
    () =>
      (detail.data?.seasons ?? [])
        .filter((x) => (x.episode_owned ?? x.episodes.length) > 0 || x.episodes.length > 0)
        .sort((a, b) =>
          a.season_number === 0
            ? 1
            : b.season_number === 0
              ? -1
              : a.season_number - b.season_number,
        ),
    [detail.data],
  );
  // the first season you own anything of, unless the url says otherwise
  // where you are: the season up next, else the first one you own anything of
  const nextSeason = detail.data?.next_up?.season_number;
  const firstOwned =
    seasons.find((x) => x.season_number === nextSeason) ??
    seasons.find((x) => (x.episode_owned ?? 0) > 0) ??
    seasons[0];
  const current = seasons.find((x) => x.season_number === wanted) ?? firstOwned;
  const [onlyMine, setOnlyMine] = useState(false);

  const files = useQuery({
    ...showFilesQuery(id),
    enabled: ok,
    retry: false,
  });
  // the up-next episode's own place too, for Resume / Start over in the hero
  const upNext = detail.data?.next_up;
  const upNextEpisode = upNext
    ? seasons
        .find((x) => x.season_number === upNext.season_number)
        ?.episodes.find((e) => e.episode_number === upNext.episode_number && e.owned !== false)?.id
    : undefined;
  const episodeIds = [
    ...new Set([
      ...(current?.episodes ?? []).map((e) => String(e.id)),
      ...(upNextEpisode !== undefined ? [String(upNextEpisode)] : []),
    ]),
  ];
  const progress = useQuery({
    ...progressLookupQuery('episode', episodeIds),
    enabled: ok && episodeIds.length > 0,
  });

  // the manager's Play (#2525): a season plays its first unwatched episode,
  // the show plays what's up next
  const arrival =
    detail.data && playNow ? arrivalEpisode(seasons, wanted, upNextEpisode) : undefined;
  usePlayOnArrival(
    playNow,
    detail.data && arrival !== undefined
      ? () => {
          const queue = episodeItems(detail.data!, seasons, arrival);
          if (queue.length) playItems(queue, 0);
        }
      : undefined,
    !sections.tv || detail.isError || (!!detail.data && arrival === undefined),
  );

  const filesByEpisode = useMemo(() => {
    const map = new Map<number, VideoFile[]>();
    for (const season of files.data?.seasons ?? [])
      for (const ep of season.episodes) map.set(ep.id, ep.files ?? []);
    return map;
  }, [files.data]);

  if (!sections.tv) return <NotPartOfProfile what="TV shows" />;
  if (detail.isLoading)
    return <div className={s.skeleton} style={{ height: '60vh', marginTop: '2rem' }} />;
  const show = detail.data;
  if (!show || detail.isError) return <NotFound what="Show" />;

  const firstYear = show.first_air_date?.slice(0, 4) ?? (show.year ? String(show.year) : '');
  const lastYear = show.last_air_date?.slice(0, 4) ?? '';
  const ended = (show.status ?? '').toLowerCase() === 'ended';
  const years =
    firstYear && ended && lastYear && lastYear !== firstYear
      ? `${firstYear}–${lastYear}`
      : firstYear;
  const next = show.next_up;
  // the episode up next (by season and number), else the first one owned
  const upNextId = upNextEpisode;
  const firstOwnedEpisode = episodeItems(show, seasons)[0]?.id;
  const upNextAt = upNextId !== undefined ? resumeFrom(progress.data?.[String(upNextId)]) : null;
  /** play from this episode on: the rest of the show follows */
  const playFrom = (episodeId?: number | string, fileId?: number, from?: 'saved' | 'start') => {
    const queue = episodeItems(show, seasons, episodeId ? Number(episodeId) : undefined);
    if (!queue.length) return;
    if (fileId) queue[0] = { ...queue[0], part: String(fileId) };
    playItems(queue, 0, from ? { from } : undefined);
  };
  const creators = show.crew?.filter((c) => c.job === 'Creator');
  // still airing: when the next one lands
  const nextAir = !ended ? extras.data?.next_episode : null;
  const genreMatches = moreLikeThis(catalog.data?.shows ?? [], { id, genres: show.genres ?? [] });
  const tmdbId = catalog.data?.shows.find((x) => x.id === id)?.tmdb_id ?? null;
  const owned = ownedByTmdb(catalog.data?.shows ?? []);
  const subs = languageNames(show.subtitle_langs);

  return (
    <>
      <Hero
        backdrop={show.has_backdrop !== false ? backdropUrl('show', id) : null}
        backdropSrcSet={backdropSet('show', id).srcSet}
        poster={show.has_poster !== false ? posterUrl('show', id, 500) : null}
        title={show.title}
        trailer={<BackgroundTrailer kind="show" id={id} />}
        logo={show.logo ? proxiedImage(show.logo) : null}
        meta={
          <>
            {years ? <span>{years}</span> : null}
            {show.network ? <NetworkLink network={show.network} /> : null}
            {seasons.length ? (
              <span>
                {seasons.length} season{seasons.length === 1 ? '' : 's'}
              </span>
            ) : null}
            <VideoGenreLinks kind="tv" genres={(show.genres ?? []).slice(0, 3)} />
          </>
        }
        badges={
          <>
            <div className={s.badges}>
              {show.content_rating ? <Badge>{show.content_rating}</Badge> : null}
              {show.status ? <Badge>{ended ? 'Ended' : 'Still airing'}</Badge> : null}
            </div>
            <Ratings d={show} extra={<ServerScore kind="show" id={String(id)} />} />
          </>
        }
        overview={show.overview}
        actions={
          <>
            <ResumePlay
              at={upNextAt}
              what={next ? `S${next.season_number} E${next.episode_number}` : undefined}
              label={
                next
                  ? `${next.resume ? 'Resume' : 'Play'} S${next.season_number} E${next.episode_number}`
                  : 'Play'
              }
              onPlay={
                upNextId || firstOwnedEpisode
                  ? (from) => playFrom(upNextId ?? firstOwnedEpisode, undefined, from)
                  : undefined
              }
              why="There are no episodes on disk yet."
            />
            {firstOwnedEpisode ? (
              <CopyButton
                key={id}
                kind="show"
                id={String(id)}
                title={show.title}
                label="Copy every episode"
              />
            ) : null}
            <WatchlistButton kind="show" id={id} />
            <RateButton kind="show" id={String(id)} meta={{ title: show.title }} />
            <TrailerButton kind="show" id={id} />
            <MoreButton
              label={show.title}
              heroClassName={s.btn}
              target={() => ({
                kind: 'show',
                page: true,
                id: String(id),
                // none watched: only "mark all watched"; some or all: both
                watched: show.watched_episodes ? null : false,
                title: show.title,
                artwork: show.has_poster !== false ? `/api/video/poster/show/${id}` : null,
                download: firstOwnedEpisode ? { type: 'show', id: String(id) } : null,
                report: { entityType: 'show', entityId: id, title: show.title },
                extraActions:
                  upNextId || firstOwnedEpisode
                    ? [
                        {
                          label: 'Start a Watch Party',
                          onSelect: () =>
                            void navigate({
                              to: '/player/watching',
                              search: {
                                start: `episode:${upNextId ?? firstOwnedEpisode}`,
                                title: next
                                  ? `${show.title} · S${next.season_number} E${next.episode_number}`
                                  : show.title,
                                artwork:
                                  show.has_poster !== false
                                    ? `/api/video/poster/show/${id}`
                                    : undefined,
                                backdrop:
                                  show.has_backdrop !== false
                                    ? `/api/video/backdrop/show/${id}`
                                    : undefined,
                              },
                            }),
                        },
                      ]
                    : undefined,
              })}
            />
            {next?.title ? <span className={s.notYet}>Up next: {next.title}</span> : null}
          </>
        }
      />

      <DetailLayout
        main={
          <>
            <Section title={seasons.length > 1 ? `Seasons (${seasons.length})` : 'Episodes'}>
              {seasons.length > 1 ? (
                <HScroll className={s.seasonStrip}>
                  {seasons.map((x) => {
                    const sOwned = x.episode_owned ?? 0;
                    const sTotal = Math.max(x.episode_total ?? 0, x.episodes.length);
                    const pct = sTotal > 0 ? Math.min(100, Math.round((sOwned / sTotal) * 100)) : 0;
                    const label =
                      x.title?.trim() ||
                      (x.season_number === 0 ? 'Specials' : `Season ${x.season_number}`);
                    const art =
                      x.has_poster && x.id > 0
                        ? posterUrl('season', x.id, 342)
                        : show.has_poster !== false
                          ? posterUrl('show', id, 342)
                          : null;
                    return (
                      <button
                        key={x.season_number}
                        type="button"
                        className={s.seasonCard}
                        aria-pressed={x.season_number === current?.season_number}
                        title={`${sOwned} of ${sTotal} episodes in your library`}
                        onClick={() =>
                          void navigate({ search: { season: x.season_number }, replace: true })
                        }
                        data-nav
                      >
                        <span className={s.seasonPoster}>
                          <Art src={art} alt={label} />
                          <span className={s.seasonVignette} aria-hidden="true" />
                          <span className={s.seasonCountPill}>
                            {sOwned}/{sTotal}
                          </span>
                          <span className={s.seasonBar} aria-hidden="true">
                            <span className={s.seasonBarFill} style={{ width: `${pct}%` }} />
                          </span>
                        </span>
                        <span className={s.seasonCardTitle}>{label}</span>
                      </button>
                    );
                  })}
                </HScroll>
              ) : null}

              {current ? (
                <div className={s.seasonHead}>
                  <span className={s.rowSub}>
                    {current.season_number === 0 ? 'Specials' : `Season ${current.season_number}`}
                    {' · '}
                    {current.episode_owned ?? 0} of{' '}
                    {current.episode_total ?? current.episodes.length} episodes in your library
                  </span>
                  <span className={s.seasonHeadActions}>
                    {current.id ? (
                      <RateButton
                        kind="season"
                        id={String(current.id)}
                        small
                        meta={{
                          title:
                            current.season_number === 0
                              ? 'Specials'
                              : `Season ${current.season_number}`,
                          subtitle: show.title,
                        }}
                      />
                    ) : null}
                    {(current.episode_owned ?? 0) > 0 ? (
                      <CopyButton
                        key={current.season_number}
                        kind="show"
                        id={String(id)}
                        season={current.season_number}
                        title={`${show.title} · ${current.season_number === 0 ? 'Specials' : `Season ${current.season_number}`}`}
                        label="Copy season"
                        small
                      />
                    ) : null}
                    {(current.episode_owned ?? 0) > 0 ? (
                      <DownloadButton
                        type="season"
                        id={`${id}:${current.season_number}`}
                        title={`${show.title} · ${current.season_number === 0 ? 'Specials' : `Season ${current.season_number}`}`}
                        label="Download season"
                        small
                      />
                    ) : null}
                    <MoreButton
                      label={`${show.title} · ${current.season_number === 0 ? 'Specials' : `Season ${current.season_number}`}`}
                      target={() => ({
                        kind: 'season',
                        page: true,
                        id: current.id ? String(current.id) : null,
                        title: `${show.title} · ${current.season_number === 0 ? 'Specials' : `Season ${current.season_number}`}`,
                        href: `/player/tv/${id}?season=${current.season_number}`,
                        report: seasonReport(id, show.title, current.season_number),
                        watchedItems: current.id
                          ? { type: 'season', ids: [String(current.id)] }
                          : null,
                        watched: current.episodes.some((e) => e.watched) ? null : false,
                      })}
                    />
                    {(current.episode_owned ?? 0) <
                    (current.episode_total ?? current.episodes.length) ? (
                      <button
                        type="button"
                        className={s.filterPill}
                        aria-pressed={onlyMine}
                        onClick={() => setOnlyMine((v) => !v)}
                        data-nav
                      >
                        {onlyMine ? '✓ In library only' : 'In library only'}
                      </button>
                    ) : null}
                  </span>
                </div>
              ) : null}

              <div className={s.episodeList} aria-label="Episodes">
                {(current?.episodes ?? [])
                  .filter((e) => !onlyMine || e.owned !== false)
                  .slice()
                  .sort((a, b) => a.episode_number - b.episode_number)
                  .map((episode) => {
                    const row = progress.data?.[String(episode.id)];
                    return (
                      <EpisodeRow
                        key={episode.id}
                        showId={id}
                        showTitle={show.title}
                        showTmdbId={tmdbId}
                        seasonNumber={current?.season_number ?? 1}
                        episode={episode}
                        autoExpand={targetEpisode === episode.episode_number}
                        files={filesByEpisode.get(episode.id) ?? []}
                        position={
                          row && !row.finished
                            ? row.position_seconds
                            : row?.finished
                              ? (row.duration_seconds ?? undefined)
                              : undefined
                        }
                        duration={row?.duration_seconds}
                        onPlay={(fileId) => playFrom(episode.id, fileId)}
                        filesKnown={!!files.data}
                        requestMode={showRequestMode}
                      />
                    );
                  })}
              </div>
            </Section>
            <ExtrasVideos videos={extras.data?.videos} />
            <Reviews extras={extras.data} />
            <CastRow cast={show.cast} />
            <RelatedDiscoveryRails
              kind="show"
              selfId={id}
              cast={show.cast}
              leadCrew={creators}
              studioOrNetwork={show.network}
              catalog={catalog.data}
            />
            <MoreLikeThis
              extras={extras.data}
              owned={owned}
              fallback={genreMatches}
              selfTmdb={tmdbId}
            />
            <PluginRows place="show" id={id} />
            <Gallery gallery={extras.data?.gallery} />
            <ServerReviews
              kind="show"
              id={String(id)}
              title={show.title}
              meta={{ title: show.title }}
            />
            <Comments itemType="show" itemId={String(id)} title={show.title} />
          </>
        }
        side={
          <>
            {creators?.length ? (
              <InfoPanel title={creators.length > 1 ? 'Creators' : 'Creator'}>
                <CrewList people={mergeCrew(creators)} />
              </InfoPanel>
            ) : null}
            <InfoPanel title="Details">
              <Facts
                rows={[
                  [
                    'Next episode',
                    nextAir?.air_date
                      ? `S${nextAir.season_number} E${nextAir.episode_number} · ${shortDate(nextAir.air_date)}`
                      : null,
                  ],
                  ['Network', show.network ? <NetworkLink network={show.network} /> : null],
                  ['Status', show.status ? (ended ? 'Ended' : 'Still airing') : null],
                  ['First aired', shortDate(show.first_air_date)],
                  ['Last aired', ended ? shortDate(show.last_air_date) : null],
                  ['Seasons', seasons.filter((x) => x.season_number > 0).length || null],
                  [
                    'In your library',
                    show.episode_total
                      ? `${show.episode_owned ?? 0} of ${show.episode_total} episodes` +
                        (show.special_owned
                          ? ` and ${show.special_owned} special${show.special_owned === 1 ? '' : 's'}`
                          : '')
                      : null,
                  ],
                  ['Watched', show.watched_episodes ? `${show.watched_episodes} episodes` : null],
                  ['Rated', show.content_rating],
                  ['Country', extras.data?.facts?.countries?.join(', ')],
                  [
                    'Language',
                    extras.data?.facts?.original_language
                      ? languageName(extras.data.facts.original_language)
                      : null,
                  ],
                  ['Awards', meaningfulAwards(show.awards)],
                ]}
              />
            </InfoPanel>
            {subs.length ? (
              <InfoPanel title="Languages">
                <Facts rows={[['Subtitles', <LanguageSummary key="s" names={subs} />]]} />
              </InfoPanel>
            ) : null}
            <Keywords words={extras.data?.keywords} />
          </>
        }
      />
    </>
  );
}

/** today as yyyy-mm-dd in local time, to compare with an episode's air date */
function todayIso(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}
