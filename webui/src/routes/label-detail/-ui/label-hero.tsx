import { useTranslation } from '@/i18n';

import type { LabelWatchState } from '../-label-detail.types';

import { catalogMetaLine } from '../-label-detail.helpers';
import { LABEL_FALLBACK_NAME } from '../-label-detail.use-catalog';

/**
 * The label's identity block and its two controls.
 *
 * Class names are the vanilla's, unchanged: the stylesheet is the same one, and
 * the watch button deliberately reuses `.library-artist-watchlist-btn` so a
 * followed label looks exactly like a followed artist.
 */
export function LabelHero({
  name,
  total,
  artistCount,
  watch,
  ready,
  busy,
  onToggleWatch,
  onSetBacklog,
}: {
  name: string;
  total: number;
  artistCount: number;
  watch: LabelWatchState;
  /** The first page has landed — before that the vanilla hid both controls. */
  ready: boolean;
  busy: boolean;
  onToggleWatch: () => void;
  onSetBacklog: (backlog: boolean) => void;
}) {
  const { t } = useTranslation();
  // The page stores the English sentinel; only the heading it paints is translated.
  const title =
    name === LABEL_FALLBACK_NAME ? t('label.page.fallbackName', { defaultValue: 'Label' }) : name;
  return (
    <div className="label-detail-hero">
      <div className="label-detail-hero-art" id="label-detail-hero-art">
        🏷️
      </div>
      <div className="label-detail-hero-main">
        <div className="label-detail-eyebrow">
          {t('label.hero.eyebrow', { defaultValue: 'Record Label' })}
        </div>
        <h1 className="label-detail-name" id="label-detail-name">
          {title}
        </h1>
        {/* Empty until the first page resolves: the counts are unknown, and
            "0 releases · 0 artists" reads as an answer rather than a wait. */}
        <div className="label-detail-meta" id="label-detail-meta">
          {ready ? catalogMetaLine(total, artistCount) : ''}
        </div>
      </div>
      <div className="label-detail-hero-actions">
        <button
          className={`library-artist-watchlist-btn${watch.watching ? ' watching' : ''}`}
          id="label-detail-watch-btn"
          type="button"
          hidden={!ready}
          onClick={onToggleWatch}
        >
          <span className="watchlist-icon">👁️</span>
          <span className="watchlist-text">
            {busy
              ? t('label.watch.loading', { defaultValue: 'Loading...' })
              : watch.watching
                ? t('label.watch.watching', { defaultValue: 'Watching...' })
                : t('label.watch.add', { defaultValue: 'Add to Watchlist' })}
          </span>
        </button>
        {/* Backlog only means something for a label you follow. */}
        <div className="label-detail-backlog" id="label-detail-backlog" hidden={!watch.watching}>
          <span className="label-detail-backlog-label">
            {t('label.watch.monitor', { defaultValue: 'Monitor' })}
          </span>
          <div className="label-detail-seg">
            <button
              type="button"
              data-backlog="0"
              className={watch.backlog ? '' : 'active'}
              onClick={() => onSetBacklog(false)}
            >
              {t('label.watch.newReleases', { defaultValue: 'New releases' })}
            </button>
            <button
              type="button"
              data-backlog="1"
              className={watch.backlog ? 'active' : ''}
              onClick={() => onSetBacklog(true)}
            >
              {t('label.watch.fullBacklog', { defaultValue: 'Full backlog' })}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
