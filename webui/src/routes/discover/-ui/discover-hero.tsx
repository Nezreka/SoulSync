import { useState } from 'react';

import { useTranslation } from '@/i18n';
import { usePermNotOff } from '@/platform/shell/my-permissions';

import type { HeroWatchlistButton, WatchAllPhase } from '../-discover.hero';
import type { DiscoverHeroArtist } from '../-discover.types';

import { explanationLine, explanationParts, explanationTitle } from '../-discover.explanation';
import {
  heroGenres,
  heroIndicators,
  heroPopularityClass,
  heroPopularityWords,
  heroShowsPopularity,
  heroWatchlistLabel,
  watchAllState,
  heroIds,
} from '../-discover.hero';
import { BackdropVideo } from './backdrop-video';
import { FeedbackMenu } from './feedback-menu';

/**
 * The discover page's hero billboard.
 *
 * Transcribed from index.html 4245-4304 for the markup, against the decisions
 * already ported into `-discover.hero`.
 *
 * Everything conditional here has a reason that is not obvious from the markup:
 * a popularity of zero is REAL and must render, the arrows and indicators are
 * pointless with one artist, and the empty state has to say what to do rather
 * than leave a blank billboard.
 */

export interface DiscoverHeroProps {
  artist: DiscoverHeroArtist | null;
  /** How many artists are in the rotation — decides the arrows and the dots. */
  count: number;
  index: number;
  /**
   * The resolved watchlist button, or null when the check has not answered.
   *
   * Null is not "not watching": a check that failed says NOTHING about
   * membership, and the vanilla leaves the button exactly as it was rather than
   * guessing. The default copy is the same either way, so the distinction only
   * shows in the class the stylesheet keys off.
   */
  watchlist: HeroWatchlistButton | null;
  watchAllPhase: WatchAllPhase;
  watchlistPending?: boolean;
  discographyHref: string;
  onNavigate: (direction: number) => void;
  onJump: (index: number) => void;
  onToggleWatchlist: () => void;
  onWatchAll: () => void;
  onViewRecommended: () => void;
  onOpenBlacklist: () => void;
  /** The hero query is still in flight — show loading copy, not empty copy. */
  loading?: boolean;
  /**
   * the whole rotation, so the dots can be the artists themselves: a strip of
   * faces you can pick from instead of eight identical dots. optional, dots
   * without it.
   */
  artists?: DiscoverHeroArtist[];
  /** the pointer or focus is on the hero: hold the rotation while they read. */
  onPauseChange?: (paused: boolean) => void;
  /** 'r, g, b' from the artist's photo: the glow matches the picture */
  glowRgb?: string | null;
  /** the hero root's element, for the video stage's visibility watch */
  rootRef?: (el: HTMLElement | null) => void;
  /**
   * the active artist's music video, hidden behind the still until the
   * reader asks for the preview. null (or absent) means no button, no video.
   */
  videoId?: string | null;
  /** mount the video's player: the preview is on and the stage granted it */
  videoPlaying?: boolean;
  /** the reader asked for the preview */
  preview?: boolean;
  /** the reader is closing the preview: the exit crossfade is running */
  closing?: boolean;
  /** the video is actually playing: the still fades out over it */
  videoLive?: boolean;
  /** the hero's video is the one with sound */
  soundOn?: boolean;
  /** start the preview, or close it */
  onTogglePreview?: () => void;
  /** youtube refused this video: fall back to the still */
  onUnplayable?: (videoId: string) => void;
  /** the video started or stopped actually playing (the crossfade's cue) */
  onLiveChange?: (live: boolean) => void;
}

/** the reason line, with the artists it names set apart from the words around them. */
function HeroReason({ artist }: { artist: DiscoverHeroArtist }) {
  const { t } = useTranslation();
  const parts = explanationParts(artist.explanation);
  if (!parts) {
    return (
      <>
        {explanationLine(artist.explanation) ||
          (artist.is_watchlist
            ? t('discover.hero.watchlistSubtitle', { defaultValue: 'On your watchlist' })
            : '')}
      </>
    );
  }
  return (
    <>
      {parts.lead}{' '}
      {parts.names.map((name, i) => (
        <span key={name}>
          {i > 0 ? (parts.more > 0 ? ', ' : ' & ') : ''}
          <strong className="discover-hero-seed">{name}</strong>
        </span>
      ))}
      {parts.more > 0
        ? t('discover.hero.moreCount', { defaultValue: ' +{{count}} more', count: parts.more })
        : ''}
    </>
  );
}

/**
 * one face in the rotation strip. an image that fails to load shows the
 * artist's initial, never the browser's broken-image icon: a cached image can
 * lose its source (an index rebuild does exactly that) and the strip has to
 * survive it.
 */
function HeroFace({ artist }: { artist: DiscoverHeroArtist }) {
  const [broken, setBroken] = useState(false);
  if (artist.image_url && !broken) {
    return (
      <img
        className="hero-indicator-face"
        src={artist.image_url}
        alt=""
        loading="lazy"
        onError={() => setBroken(true)}
      />
    );
  }
  return (
    <span className="hero-indicator-face hero-indicator-face--blank" aria-hidden="true">
      {artist.artist_name.slice(0, 1)}
    </span>
  );
}

/** five bars, lit by popularity. reads at a glance where "84/100" needs reading. */
function PopularityMeter({ value }: { value: number }) {
  const lit = Math.max(1, Math.min(5, Math.round(value / 20)));
  return (
    <span className="hero-pop-meter" aria-hidden="true">
      {[0, 1, 2, 3, 4].map((i) => (
        <span key={i} className={i < lit ? 'on' : ''} />
      ))}
    </span>
  );
}

export function DiscoverHero({
  artist,
  count,
  index,
  watchlist,
  watchAllPhase,
  discographyHref,
  onNavigate,
  onJump,
  onToggleWatchlist,
  onWatchAll,
  onViewRecommended,
  onOpenBlacklist,
  loading = false,
  watchlistPending = false,
  artists,
  onPauseChange,
  glowRgb,
  rootRef,
  videoId = null,
  videoPlaying = false,
  preview = false,
  closing = false,
  videoLive = false,
  soundOn = false,
  onTogglePreview,
  onUnplayable,
  onLiveChange,
}: DiscoverHeroProps) {
  const { t } = useTranslation();
  const empty = !artist;
  // a member without the watchlist part gets no watch buttons (#2209)
  const mayWatch = usePermNotOff('music.watchlist');
  const watchLabel = watchlist?.label ?? heroWatchlistLabel(false);
  const watchAll = watchAllState(watchAllPhase);
  const indicators = heroIndicators(count, index);
  // One artist is not a slideshow: arrows and dots that go nowhere read as
  // broken controls.
  const rotates = count > 1;
  // the crossfade engages only when the video is really playing: before
  // that the still stays, so the reader never watches a black gap load.
  // while the exit fade runs the live class comes off, so the still's own
  // transition carries it back in over the video fading out above it.
  const videoShown = preview && videoLive && !closing;
  // the preview switch describes the click it will take, not the state it
  // is leaving: while the exit fade runs a click reopens the preview, so
  // the switch already reads as the offer again — unlit and unpressed —
  // instead of a lit "close" that would do the opposite of its label.
  const activelyPreviewing = preview && !closing;
  const previewLabel = activelyPreviewing
    ? t('discover.hero.closePreview', { defaultValue: 'Close preview' })
    : t('discover.hero.previewVideo', { defaultValue: 'Preview music video' });

  return (
    <div
      ref={rootRef}
      className={`discover-hero${empty ? ' discover-hero--empty' : ''}${loading ? ' discover-hero--loading' : ''}${videoShown ? ' discover-hero--video-live' : ''}${closing ? ' discover-hero--video-closing' : ''}`}
      style={glowRgb ? ({ '--hero-rgb': glowRgb } as React.CSSProperties) : undefined}
      onMouseEnter={() => onPauseChange?.(true)}
      onMouseLeave={() => onPauseChange?.(false)}
      onFocus={() => onPauseChange?.(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) onPauseChange?.(false);
      }}
    >
      <div
        className="discover-hero-background"
        id="discover-hero-bg"
        style={
          artist?.image_url
            ? {
                backgroundImage: `url('${artist.image_url}')`,
                backgroundSize: 'cover',
                backgroundPosition: 'center',
              }
            : undefined
        }
      />
      {videoId ? (
        <BackdropVideo
          videoId={videoId}
          playing={videoPlaying}
          onUnplayable={onUnplayable}
          muted={!soundOn}
          onLiveChange={onLiveChange}
        />
      ) : null}
      <div className="discover-hero-overlay" />

      {rotates && (
        <>
          <button
            type="button"
            className="discover-hero-nav discover-hero-nav-prev"
            aria-label={t('discover.hero.prevArtist', { defaultValue: 'Previous artist' })}
            onClick={() => onNavigate(-1)}
          >
            <span>‹</span>
          </button>
          <button
            type="button"
            className="discover-hero-nav discover-hero-nav-next"
            aria-label={t('discover.hero.nextArtist', { defaultValue: 'Next artist' })}
            onClick={() => onNavigate(1)}
          >
            <span>›</span>
          </button>
        </>
      )}

      <button
        type="button"
        className="tool-help-button discover-page-help-button"
        data-tool="discover-page"
        title={t('discover.hero.learnPage', { defaultValue: 'Learn about the Discover page' })}
        aria-label={t('discover.hero.learnPage', { defaultValue: 'Learn about the Discover page' })}
      >
        ?
      </button>
      <button
        type="button"
        className="discover-blacklist-btn"
        title={t('discover.hero.blockedArtists', { defaultValue: 'Blocked artists' })}
        aria-label={t('discover.hero.blockedArtists', { defaultValue: 'Blocked artists' })}
        onClick={onOpenBlacklist}
      >
        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
          <circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" strokeWidth="2" />
          <path d="M6 6l12 12" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
      </button>
      {/* the preview switch sits in the same frosted cluster as help and
          block: it is a property of the billboard, not of the artist, so it
          doesn't belong in the actions row with watchlist and discography.
          it exists only when this artist has a video to preview. */}
      {videoId && onTogglePreview ? (
        <button
          type="button"
          className={`discover-hero-preview-btn${activelyPreviewing ? ' on' : ''}`}
          title={previewLabel}
          aria-label={previewLabel}
          aria-pressed={activelyPreviewing}
          onClick={onTogglePreview}
        >
          {activelyPreviewing ? (
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <path
                d="M6 6l12 12M18 6L6 18"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
              />
            </svg>
          ) : (
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <path d="M8 5.5v13l11-6.5z" fill="currentColor" />
            </svg>
          )}
        </button>
      ) : null}

      <div className="discover-hero-content">
        <div className="discover-hero-info">
          <div className="discover-hero-label">
            <span className="discover-hero-label-dot" aria-hidden="true" />
            {artist
              ? t('discover.hero.picksTitle', { defaultValue: 'Picked for you' })
              : loading
                ? t('discover.hero.findingPicks', { defaultValue: 'Finding picks' })
                : t('discover.hero.gettingStarted', { defaultValue: 'Getting started' })}
            {artist && rotates ? (
              <span className="discover-hero-count">
                {t('discover.hero.slideOf', {
                  defaultValue: '{{current}} of {{total}}',
                  current: index + 1,
                  total: count,
                })}
              </span>
            ) : null}
          </div>
          <h1 className="discover-hero-title" id="discover-hero-title">
            {/* Three states, not two: while the hero payload is in flight
                (6-23s on the first visit after a restart — the server caches
                it after that) the copy says LOADING. The old two-state render
                told a 23-second lie: 'run a watchlist scan' while the scan's
                own data was busy arriving. */}
            {artist
              ? artist.artist_name
              : loading
                ? t('discover.hero.loadingTitle', {
                    defaultValue: 'Finding your next favorite artist…',
                  })
                : t('discover.hero.emptyTitle', { defaultValue: 'No Recommendations Yet' })}
          </h1>
          <p
            className="discover-hero-subtitle"
            id="discover-hero-subtitle"
            // The full provenance list; the visible line truncates (468-469).
            title={artist ? explanationTitle(artist.explanation) : undefined}
          >
            {/* NOT static copy: the server's explanation for this artist. The
                watchlist fallback has none (nothing recommended it), and says
                what it is instead of claiming a similarity it doesn't have.
                Empty state still explains what to do. */}
            {artist ? (
              <HeroReason artist={artist} />
            ) : loading ? (
              t('discover.hero.loadingSubtitle', {
                defaultValue:
                  'Warming up your recommendations — the first visit after a restart takes a few seconds.',
              })
            ) : (
              t('discover.hero.emptySubtitle', {
                defaultValue: 'Run a watchlist scan to generate personalized recommendations',
              })
            )}
          </p>
          {/* The vanilla's meta markup verbatim (474-499): a content wrapper,
              a banded popularity tile with icon/value/label, and the genres in
              their own .hero-genres item as .genre-tag pills. The first draft
              invented flat spans and "84% match" copy — it type-checked,
              passed its tests, and matched nothing style.css styles. */}
          <div className="discover-hero-meta" id="discover-hero-meta">
            <div className="discover-hero-meta-content">
              {artist && heroGenres(artist).length > 0 && (
                <div className="hero-meta-item hero-genres">
                  {heroGenres(artist).map((g) => (
                    <span className="genre-tag" key={g}>
                      {g}
                    </span>
                  ))}
                </div>
              )}
              {artist && heroShowsPopularity(artist) && (
                <div
                  className={`hero-meta-item hero-popularity ${heroPopularityClass(artist.popularity ?? 0)}`}
                  title={t('discover.hero.popularityTitle', {
                    defaultValue: 'Popularity {{value}}/100',
                    value: artist.popularity,
                  })}
                >
                  <PopularityMeter value={artist.popularity ?? 0} />
                  <span className="meta-value">{artist.popularity}/100</span>
                  <span className="meta-label">{heroPopularityWords(artist.popularity ?? 0)}</span>
                </div>
              )}
              {artist && typeof artist.owned_album_count === 'number' && (
                <div className="hero-meta-item">
                  <span
                    className={`hero-owned${artist.owned_album_count > 0 ? '' : ' hero-owned--none'}`}
                    title={t('discover.hero.albumsInLibraryTitle', {
                      defaultValue: 'Albums by this artist in your library',
                    })}
                  >
                    {artist.owned_album_count > 0
                      ? t('discover.hero.albumsInLibrary', {
                          count: artist.owned_album_count,
                          defaultValue: '{{count}} albums in your library',
                          defaultValue_one: '{{count}} album in your library',
                        })
                      : t('discover.hero.newToLibrary', { defaultValue: 'New to your library' })}
                  </span>
                </div>
              )}
            </div>
          </div>
          {!empty && (
            <div className="discover-hero-actions">
              {mayWatch ? (
                <button
                  type="button"
                  className={`discover-hero-button primary watchlist-toggle-btn${watchlist?.watching ? ' watching' : ''}`}
                  id="discover-hero-add"
                  onClick={onToggleWatchlist}
                  disabled={watchlistPending}
                  aria-busy={watchlistPending}
                >
                  <span className="watchlist-icon" aria-hidden="true">
                    {watchlist?.watching ? (
                      <svg viewBox="0 0 24 24" width="16" height="16">
                        <path
                          d="M5 12.5l4.5 4.5L19 7.5"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="2.4"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        />
                      </svg>
                    ) : (
                      <svg viewBox="0 0 24 24" width="16" height="16">
                        <path
                          d="M12 5v14M5 12h14"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="2.4"
                          strokeLinecap="round"
                        />
                      </svg>
                    )}
                  </span>
                  <span className="watchlist-text">{watchLabel}</span>
                </button>
              ) : null}
              <a
                className="discover-hero-button secondary"
                id="discover-hero-discography"
                href={discographyHref}
                style={{ textDecoration: 'none', color: 'inherit' }}
              >
                <span className="button-text">
                  {t('discover.hero.viewDiscography', { defaultValue: 'View discography' })}
                </span>
              </a>
              {artist?.artist_name ? (
                <FeedbackMenu
                  entity={{ type: 'artist', name: artist.artist_name, ids: heroIds(artist) }}
                  explanation={artist.explanation}
                  // the refetch drops it; move on now rather than keep showing it
                  onHidden={() => onNavigate(1)}
                  className="discover-hero-feedback-btn"
                />
              ) : null}
            </div>
          )}
        </div>
        <div className="discover-hero-image" id="discover-hero-image">
          {artist?.image_url ? (
            <img src={artist.image_url} alt={artist.artist_name} />
          ) : (
            <div className="hero-image-placeholder">🎧</div>
          )}
        </div>
      </div>

      {/* One reserved row for both. They used to be two absolutely positioned
          boxes sharing bottom: 24px, one centred and one right-aligned, so the
          dots painted straight through the Watch All pill on anything narrow.
          Now they are cells of the same flex row and cannot overlap. */}
      <div className="discover-hero-controls">
        <div className="discover-hero-indicators" id="discover-hero-indicators">
          {rotates &&
            indicators.map((ind) => (
              <button
                type="button"
                key={ind.index}
                className={`hero-indicator${ind.active ? ' active' : ''}${artists?.[ind.index] ? ' hero-indicator--face' : ''}`}
                aria-label={
                  artists?.[ind.index]?.artist_name
                    ? t('discover.hero.showArtist', {
                        defaultValue: 'Show {{name}}',
                        name: artists[ind.index].artist_name,
                      })
                    : ind.ariaLabel
                }
                title={artists?.[ind.index]?.artist_name}
                aria-current={ind.active ? 'true' : undefined}
                onClick={() => onJump(ind.index)}
              >
                {artists?.[ind.index] ? (
                  <HeroFace artist={artists[ind.index]} />
                ) : (
                  <span className="hero-indicator-dot" aria-hidden="true" />
                )}
              </button>
            ))}
        </div>

        <div className="discover-hero-bottom-actions">
          {mayWatch ? (
            <button
              type="button"
              id="discover-hero-watch-all"
              className={
                watchAll.allWatched
                  ? 'discover-hero-watch-all all-watched'
                  : 'discover-hero-watch-all'
              }
              disabled={watchAll.disabled || watchlistPending}
              aria-busy={watchAllPhase === 'busy' || watchlistPending}
              onClick={onWatchAll}
            >
              <span className="watch-all-text">
                {watchAllPhase === 'idle' && count > 1
                  ? t('discover.hero.watchAllCount', {
                      defaultValue: 'Watch all {{count}}',
                      count,
                    })
                  : watchAll.label}
              </span>
            </button>
          ) : null}
          <button
            type="button"
            className="discover-hero-view-all"
            id="discover-hero-view-all"
            onClick={onViewRecommended}
          >
            {t('discover.hero.seeAllPicks', { defaultValue: 'See all picks' })}
          </button>
        </div>
      </div>
    </div>
  );
}
