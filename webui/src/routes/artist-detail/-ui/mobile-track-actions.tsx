import { useTranslation } from '@/i18n';

import type { EnhancedTrack } from '../-artist-detail.enhanced';

import { BodyPortal } from './portal';

/**
 * The mobile action sheet (_showMobileTrackActions, library.js:2905): the
 * per-track actions as a bottom popover, since the action columns are hidden
 * on small screens. Each action closes the sheet first, as the vanilla did,
 * then runs the SAME handler its desktop button uses — the row owns those.
 */
export function MobileTrackActions({
  track,
  isAdmin,
  onPlay,
  onQueue,
  onAddToPlaylist,
  onTagPreview,
  onSourceInfo,
  onRedownload,
  onDelete,
  onMissingManage,
  onClose,
}: {
  track: EnhancedTrack;
  isAdmin: boolean;
  onPlay: () => void;
  onQueue: () => void;
  /** opens the playlist picker; absent when the row has no title/artist */
  onAddToPlaylist?: () => void;
  onTagPreview: () => void;
  onSourceInfo: () => void;
  onRedownload: () => void;
  onDelete: () => void;
  /** a missing row's only action; the desktop Manage column is hidden on a phone. */
  onMissingManage?: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const run = (action: () => void) => () => {
    onClose();
    action();
  };
  const hasFile = Boolean(track.file_path);
  const missing = Boolean((track as { _missingExpected?: boolean })._missingExpected);
  const actionable = Boolean((track as { _hasActionableContext?: boolean })._hasActionableContext);

  // Body-level, as the vanilla appended it: the sheet is position:fixed and
  // must not depend on the table's stacking context.
  return (
    <BodyPortal>
      <div className="mobile-popover-overlay" onClick={onClose} />
      <div className="enhanced-mobile-actions-popover">
        <div className="popover-title">
          {String(
            track.title || t('artist.mobileTrackActions.trackFallback', { defaultValue: 'Track' }),
          )}
        </div>
        {missing && onMissingManage ? (
          <button type="button" onClick={run(onMissingManage)}>
            <span className="popover-icon">＋</span>
            {t('artist.mobileTrackActions.manageMissing', { defaultValue: 'Manage missing track' })}
          </button>
        ) : null}
        {missing && actionable ? (
          <button type="button" onClick={run(onQueue)}>
            <span className="popover-icon">+</span>
            {t('artist.mobileTrackActions.queueDownload', { defaultValue: 'Queue and download' })}
          </button>
        ) : null}
        {hasFile ? (
          <>
            <button type="button" onClick={run(onPlay)}>
              <span className="popover-icon">▶</span>
              {t('artist.mobileTrackActions.play', { defaultValue: 'Play' })}
            </button>
            <button type="button" onClick={run(onQueue)}>
              <span className="popover-icon">+</span>
              {t('artist.mobileTrackActions.addToQueue', { defaultValue: 'Add to Queue' })}
            </button>
          </>
        ) : null}
        {onAddToPlaylist ? (
          <button type="button" onClick={run(onAddToPlaylist)}>
            <span className="popover-icon">≡</span>
            {t('artist.mobileTrackActions.addToPlaylist', { defaultValue: 'Add to playlist' })}
          </button>
        ) : null}
        {isAdmin && hasFile ? (
          <button type="button" onClick={run(onTagPreview)}>
            <span className="popover-icon">✎</span>
            {t('artist.mobileTrackActions.writeTags', { defaultValue: 'Write Tags' })}
          </button>
        ) : null}
        {isAdmin && !missing ? (
          <>
            <button type="button" onClick={run(onSourceInfo)}>
              <span className="popover-icon">ℹ</span>
              {t('artist.mobileTrackActions.sourceInfo', { defaultValue: 'Source Info' })}
            </button>
            <button type="button" onClick={run(onRedownload)}>
              <span className="popover-icon">↻</span>
              {t('artist.mobileTrackActions.redownloadTrack', { defaultValue: 'Redownload Track' })}
            </button>
            <button type="button" className="popover-delete" onClick={run(onDelete)}>
              <span className="popover-icon">✕</span>
              {t('artist.mobileTrackActions.deleteTrack', { defaultValue: 'Delete Track' })}
            </button>
          </>
        ) : null}
        <button type="button" className="popover-cancel" onClick={onClose}>
          {t('artist.mobileTrackActions.cancel', { defaultValue: 'Cancel' })}
        </button>
      </div>
    </BodyPortal>
  );
}
