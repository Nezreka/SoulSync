import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { usePermNotOff } from '@/platform/shell/my-permissions';

import type { RecommendedArtist } from '../-discover.recommended';

import { explanationLine, explanationTitle } from '../-discover.explanation';
import {
  recModalCountLabel,
  recModalGenres,
  recModalSource,
  recommendedMatches,
  recWatchlistClickable,
  recommendedIds,
} from '../-discover.recommended';
import { FeedbackMenu } from './feedback-menu';

/**
 * The Recommended Artists modal.
 *
 * Transcribed from discover.js 811-880.
 *
 * It is NOT the carousel card in a bigger box: this one carries genre tags, a
 * separate similarity line, and a source fallback that is three deep rather than
 * two — the modal can be opened from a primed cache with no fresh response to
 * read a source off, so the module-level cached source is the last resort.
 */

export interface RecommendedModalProps {
  artists: RecommendedArtist[];
  /** the hero's picks open this too, under their own name */
  title?: string;
  /** The source from the response that filled this modal, if there was one. */
  source: string | null;
  /** The module-level cached source — the last resort for a primed open. */
  cachedSource: string | null;
  watchingIds: Set<string>;
  images: Record<string, string>;
  addingAll?: boolean;
  buildDetailPath: (id: string, source: string | null) => string;
  onClose: () => void;
  onAddToWatchlist: (artistId: string, artistName: string) => void;
  onAddAll: () => void;
}

export function RecommendedModal({
  artists,
  title = i18nT('discover.recommendedModal.title', { defaultValue: 'Recommended Artists' }),
  source,
  cachedSource,
  watchingIds,
  images,
  addingAll,
  buildDetailPath,
  onClose,
  onAddToWatchlist,
  onAddAll,
}: RecommendedModalProps) {
  const [query, setQuery] = useState('');
  const { t } = useTranslation();
  // add all writes the watchlist too (#2209)
  const mayWatchAll = usePermNotOff('music.watchlist');

  // The count is of EVERYTHING, not of what survives the filter — it is the
  // size of the recommendation set, which typing does not change.
  const countLabel = recModalCountLabel(artists.length);

  return (
    <div className="modal-overlay" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal-container playlist-modal recommended-modal">
        <div className="playlist-modal-header">
          <div className="playlist-header-content" style={{ width: '100%' }}>
            <h2>{title}</h2>
            <div className="playlist-quick-info">
              <span className="playlist-track-count">{countLabel}</span>
            </div>
          </div>
          <button
            type="button"
            className="playlist-modal-close"
            aria-label={t('discover.recommendedModal.close', { defaultValue: 'Close' })}
            onClick={onClose}
          >
            ×
          </button>
        </div>
        <div className="playlist-modal-body">
          <div className="recommended-actions-bar">
            <div className="recommended-search-container">
              <input
                type="text"
                className="recommended-search-input"
                id="recommended-search-input"
                placeholder={t('discover.recommendedModal.searchPlaceholder', {
                  defaultValue: 'Search recommended artists...',
                })}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
            {mayWatchAll ? (
              <button
                type="button"
                className="recommended-add-all-btn"
                id="recommended-add-all-btn"
                disabled={addingAll}
                onClick={onAddAll}
              >
                {t('discover.recommendedModal.addAll', { defaultValue: 'Add All to Watchlist' })}
              </button>
            ) : null}
          </div>
          <div className="recommended-artists-grid" id="recommended-artists-grid">
            {artists
              .filter((a) => recommendedMatches((a.artist_name ?? '').toLowerCase(), query))
              .map((artist) => (
                <ModalCard
                  key={`${artist.artist_id ?? ''}:${artist.artist_name ?? ''}`}
                  artist={artist}
                  artistSource={recModalSource(artist, source, cachedSource)}
                  imageOverride={images[artist.artist_id ?? '']}
                  watching={watchingIds.has(artist.artist_id ?? '')}
                  buildDetailPath={buildDetailPath}
                  onClose={onClose}
                  onAddToWatchlist={onAddToWatchlist}
                />
              ))}
          </div>
        </div>
      </div>
    </div>
  );
}

interface ModalCardProps {
  artist: RecommendedArtist;
  artistSource: string;
  imageOverride?: string;
  watching: boolean;
  buildDetailPath: (id: string, source: string | null) => string;
  onClose: () => void;
  onAddToWatchlist: (artistId: string, artistName: string) => void;
}

function ModalCard({
  artist,
  artistSource,
  imageOverride,
  watching,
  buildDetailPath,
  onClose,
  onAddToWatchlist,
}: ModalCardProps) {
  const { t } = useTranslation();
  const [broken, setBroken] = useState(false);
  const [hidden, setHidden] = useState(false);
  const id = artist.artist_id ?? '';
  const name = artist.artist_name ?? '';
  const image = imageOverride || artist.image_url;
  const clickable = recWatchlistClickable(id, name);
  // no watchlist part, no watch button (#2209)
  const mayWatch = usePermNotOff('music.watchlist');

  if (hidden) return null;

  return (
    <div
      className="recommended-artist-card"
      data-artist-name={name.toLowerCase()}
      data-artist-id={id}
      data-artist-source={artistSource}
    >
      {mayWatch ? (
        <button
          type="button"
          className={
            watching
              ? 'recommended-card-watchlist-btn ya-watchlist-btn watching active'
              : 'recommended-card-watchlist-btn ya-watchlist-btn'
          }
          data-artist-id={id}
          data-artist-name={name}
          title={
            watching
              ? t('discover.recommendedModal.onWatchlist', { defaultValue: 'On watchlist' })
              : t('discover.recommendedModal.addToWatchlist', {
                  defaultValue: 'Add to watchlist',
                })
          }
          aria-label={
            watching
              ? t('discover.recommendedModal.onWatchlist', { defaultValue: 'On watchlist' })
              : t('discover.recommendedModal.addToWatchlist', {
                  defaultValue: 'Add to watchlist',
                })
          }
          disabled={!clickable || watching}
          onClick={(e) => {
            e.stopPropagation();
            onAddToWatchlist(id, name);
          }}
        >
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill={watching ? 'currentColor' : 'none'}
            stroke="currentColor"
            strokeWidth="2"
          >
            <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
            <circle cx="12" cy="12" r="3" />
          </svg>
          <span className="sr-only">
            {watching
              ? t('discover.recommendedModal.watchingSr', { defaultValue: 'Watching' })
              : t('discover.recommendedModal.addWatchlistSr', {
                  defaultValue: 'Add to Watchlist',
                })}
          </span>
        </button>
      ) : null}
      {name ? (
        <FeedbackMenu
          entity={{ type: 'artist', name, ids: recommendedIds(artist) }}
          explanation={artist.explanation}
          onHidden={() => setHidden(true)}
          className="recommended-card-feedback-btn"
        />
      ) : null}
      <a
        className="recommended-card-link"
        href={buildDetailPath(id, artistSource || null)}
        style={{ display: 'block', textDecoration: 'none', color: 'inherit' }}
        // Following the link leaves the page; the modal must not be left open
        // behind the navigation.
        onClick={onClose}
      >
        <div className="recommended-card-image">
          {image && !broken ? (
            <img src={image} alt={name} loading="lazy" onError={() => setBroken(true)} />
          ) : (
            <div className="recommended-card-image-fallback">🎤</div>
          )}
        </div>
        <div className="recommended-card-info">
          <span className="recommended-card-name">{name}</span>
          <span
            className="recommended-card-similarity"
            title={explanationTitle(artist.explanation)}
          >
            {explanationLine(artist.explanation)}
          </span>
          <div className="recommended-card-genres">
            {recModalGenres(artist).map((g) => (
              <span className="recommended-card-genre" key={g}>
                {g}
              </span>
            ))}
          </div>
        </div>
      </a>
    </div>
  );
}
