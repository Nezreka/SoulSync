import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { usePermNotOff } from '@/platform/shell/my-permissions';

import type { DiscoverSectionId } from '../-discover.layout';
import type { RecommendedArtist, RecommendedCard } from '../-discover.recommended';

import {
  recommendedCard,
  recommendedVisible,
  recWatchlistClickable,
  RECOMMENDED_SECTIONS,
} from '../-discover.recommended';
import { DiscoverSection } from './discover-section';
import { FeedbackMenu } from './feedback-menu';

/**
 * The two recommendation shelves.
 *
 * Transcribed from discover.js 965-1003 for the card and 1039-1114 for the two
 * section configs.
 *
 * They are one component because they ARE one card with two reason functions —
 * the vanilla passes `reasonFn`/`titleFn` in and shares everything else. The
 * only visible difference is the copy, which comes from the configs already
 * ported into `-discover.recommended`.
 */

export type RecommendedKind = 'recommended' | 'listening' | 'further';

export interface RecommendedShelfProps {
  kind: RecommendedKind;
  artists: RecommendedArtist[];
  /** The response's source, which each card may override with its own. */
  source: string;
  loaded: boolean;
  /** Ids known to be on the watchlist already. */
  watchingIds: Set<string>;
  /** Resolved images that arrived after the first paint. */
  images: Record<string, string>;
  buildDetailPath: (id: string, source: string | null) => string;
  onAddToWatchlist: (artistId: string, artistName: string, source?: string) => void;
  /** Opens the full-list modal for this shelf's artists. */
  onViewAll?: () => void;
}

const TITLES: Record<RecommendedKind, { title: string; subtitle: string }> = {
  recommended: {
    get title() {
      return i18nT('discover.recommendedShelf.recommendedTitle', {
        defaultValue: "Artists You'll Like",
      });
    },
    get subtitle() {
      return i18nT('discover.recommendedShelf.recommendedSub', {
        defaultValue: 'Similar to whole shelves of your library — not yet on your watchlist',
      });
    },
  },
  listening: {
    get title() {
      return i18nT('discover.recommendedShelf.listeningTitle', {
        defaultValue: 'Based On Your Listening',
      });
    },
    get subtitle() {
      return i18nT('discover.recommendedShelf.listeningSub', {
        defaultValue: "Artists you'd love — ranked from who you actually play the most",
      });
    },
  },
  further: {
    get title() {
      return i18nT('discover.recommendedShelf.furtherTitle', { defaultValue: 'Further Out' });
    },
    get subtitle() {
      return i18nT('discover.recommendedShelf.furtherSub', {
        defaultValue:
          'A step past your recommendations: who they sound like. The dial sets how far',
      });
    },
  },
};

const SECTION_IDS: Record<RecommendedKind, DiscoverSectionId> = {
  recommended: 'recommended-artists-section',
  listening: 'listening-recs-section',
  further: 'further-out',
};

export function RecommendedShelf({
  kind,
  artists,
  source,
  loaded,
  watchingIds,
  images,
  buildDetailPath,
  onAddToWatchlist,
  onViewAll,
}: RecommendedShelfProps) {
  const { t } = useTranslation();
  const visible = recommendedVisible(artists);
  const def = RECOMMENDED_SECTIONS[kind];
  const copy = TITLES[kind];

  return (
    <DiscoverSection
      id={SECTION_IDS[kind]}
      title={copy.title}
      subtitle={copy.subtitle}
      count={visible.length}
      loaded={loaded}
      emptyMessage={def.emptyMessage}
      actions={
        onViewAll && (
          <button
            type="button"
            className="btn btn--sm btn--secondary ya-header-btn ya-viewall-btn"
            onClick={onViewAll}
          >
            <span>{t('discover.recommendedShelf.viewAll', { defaultValue: 'View All' })}</span>
            <svg
              width="12"
              height="12"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.5"
            >
              <path d="M5 12h14" />
              <path d="M12 5l7 7-7 7" />
            </svg>
          </button>
        )
      }
    >
      {/* `.discover-grid`, not a bespoke class — the shelves share the page's
          grid, and the id is what the enrichment pass targets. */}
      <div className="discover-grid" id={`${def.id}-carousel`}>
        {visible.map((artist) => (
          <RecommendedMiniCard
            key={`${artist.artist_id ?? ''}:${artist.artist_name ?? ''}`}
            card={recommendedCard(artist, source)}
            imageOverride={images[artist.artist_id ?? '']}
            watching={watchingIds.has(artist.artist_id ?? '')}
            buildDetailPath={buildDetailPath}
            onAddToWatchlist={onAddToWatchlist}
          />
        ))}
      </div>
    </DiscoverSection>
  );
}

/** Not exported: the shelf is the only caller, and an export nothing outside
 *  uses is an untested contract by definition. */
interface RecommendedMiniCardProps {
  card: RecommendedCard;
  /** An image resolved by the enrichment pass, which wins over the payload's. */
  imageOverride?: string;
  watching: boolean;
  buildDetailPath: (id: string, source: string | null) => string;
  onAddToWatchlist: (artistId: string, artistName: string, source?: string) => void;
}

function RecommendedMiniCard({
  card,
  imageOverride,
  watching,
  buildDetailPath,
  onAddToWatchlist,
}: RecommendedMiniCardProps) {
  const { t } = useTranslation();
  // A broken image must fall back, not leave a hole. The vanilla does this with
  // an inline onerror that rewrites the parent; state is the React equivalent.
  const [broken, setBroken] = useState(false);
  // not now / block: the server hides it on the next load; this hides it now
  const [hidden, setHidden] = useState(false);
  const image = imageOverride || card.image;
  // Clickable = there is a SENDABLE id; a name alone 400s at the endpoint.
  const clickable = recWatchlistClickable(card.watchId, card.artistName) && card.watchId !== '';
  // no watchlist part, no watch button (#2209)
  const mayWatch = usePermNotOff('music.watchlist');

  if (hidden) return null;
  return (
    <div
      className="ya-card recommended-artist-card"
      data-artist-name={card.filterName}
      data-artist-id={card.artistId}
      data-artist-source={card.source}
    >
      <a
        className="recommended-card-link"
        href={buildDetailPath(card.artistId, card.source || null)}
        style={{ display: 'block', textDecoration: 'none', color: 'inherit' }}
      >
        <div className="ya-card-img recommended-card-image">
          {image && !broken ? (
            <img src={image} alt={card.artistName} loading="lazy" onError={() => setBroken(true)} />
          ) : (
            <div className="recommended-card-image-fallback">🎤</div>
          )}
        </div>
        <div className="ya-card-gradient" />
        <div className="ya-card-info">
          <div className="ya-card-name">{card.artistName}</div>
          {card.showReason ? (
            <div className="ya-card-sub" title={card.reasonTitle}>
              {card.reason}
            </div>
          ) : null}
          {card.showChips ? (
            <div className="ya-card-why">
              {card.chips.map((chip) => (
                <span className={`ya-why-chip ya-why-${chip.type}`} key={chip.label}>
                  {chip.icon} {chip.label}
                </span>
              ))}
            </div>
          ) : null}
        </div>
      </a>
      {mayWatch ? (
        <button
          type="button"
          className={
            watching
              ? 'recommended-card-watchlist-btn ya-watchlist-btn ya-card-reco-btn watching active'
              : 'recommended-card-watchlist-btn ya-watchlist-btn ya-card-reco-btn'
          }
          data-artist-id={card.artistId}
          data-artist-name={card.artistName}
          title={
            watching
              ? t('discover.recommendedShelf.onWatchlist', { defaultValue: 'On watchlist' })
              : t('discover.recommendedShelf.addToWatchlist', {
                  defaultValue: 'Add to watchlist',
                })
          }
          aria-label={
            watching
              ? t('discover.recommendedShelf.onWatchlist', { defaultValue: 'On watchlist' })
              : t('discover.recommendedShelf.addToWatchlist', {
                  defaultValue: 'Add to watchlist',
                })
          }
          // A card with neither an id nor a name cannot be watched — the request
          // would have nothing to identify.
          disabled={!clickable || watching}
          onClick={(e) => {
            e.stopPropagation();
            onAddToWatchlist(card.watchId, card.artistName, card.watchSource);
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
              ? t('discover.recommendedShelf.watchingSr', { defaultValue: 'Watching' })
              : t('discover.recommendedShelf.addWatchlistSr', {
                  defaultValue: 'Add to Watchlist',
                })}
          </span>
        </button>
      ) : null}
      {card.feedbackEntity.name ? (
        <FeedbackMenu
          entity={card.feedbackEntity}
          explanation={card.explanation}
          onHidden={() => setHidden(true)}
          className="ya-card-feedback-btn"
        />
      ) : null}
    </div>
  );
}
