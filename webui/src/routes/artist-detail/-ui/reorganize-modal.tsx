import { useState } from 'react';

import { useTranslation } from '@/i18n';

import type { EnhancedAlbum } from '../-artist-detail.enhanced';
import type { ReorganizePreviewTrack } from '../-artist-detail.reorganize';

import {
  classifyPreviewTrack,
  fetchReorganizePreview,
  queueReorganizeAllRequest,
  queueReorganizeRequest,
  refreshReorganizeQueue,
  summarizeReorganizePreview,
} from '../-artist-detail.reorganize';

/**
 * The Reorganize modals (showReorganizeModal library.js:5845 and
 * _showReorganizeAllModal 6174). Queue model: apply enqueues and closes;
 * progress arrives through the Reorganize Status panel, never a locked button.
 *
 * The plan comes from the catalogue, the same one the Library page's
 * Rename / Organize uses, so there is no source or metadata mode to pick.
 */

function ModalShell({
  title,
  onClose,
  children,
  footer,
}: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
  footer: React.ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <div
      className="modal-overlay"
      id="reorganize-overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="enhanced-bulk-modal reorganize-modal">
        <div className="enhanced-bulk-modal-header">
          <h3 id="reorganize-modal-title">{title}</h3>
          <button className="enhanced-bulk-modal-close" type="button" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="enhanced-bulk-modal-body" id="reorganize-modal-body">
          {children}
        </div>
        <div className="enhanced-bulk-modal-footer" id="reorganize-modal-footer">
          <button
            className="btn btn--sm btn--secondary enhanced-bulk-btn"
            type="button"
            onClick={onClose}
          >
            {t('artist.reorganizeModal.cancel', { defaultValue: 'Cancel' })}
          </button>
          {footer}
        </div>
      </div>
    </div>
  );
}

export function ReorganizeModal({ album, onClose }: { album: EnhancedAlbum; onClose: () => void }) {
  const { t } = useTranslation();
  const [preview, setPreview] = useState<{
    loading?: boolean;
    error?: string;
    tracks?: ReorganizePreviewTrack[];
  } | null>(null);
  const [applying, setApplying] = useState(false);

  const loadPreview = async () => {
    setPreview({ loading: true });
    try {
      const result = await fetchReorganizePreview(album.id);
      if (result.error) setPreview({ error: result.error });
      else setPreview({ tracks: result.tracks });
    } catch (error) {
      setPreview({
        error: t('artist.reorganizeModal.error', {
          defaultValue: 'Error: {{error}}',
          error: (error as Error).message,
        }),
      });
    }
  };

  const summary = preview?.tracks ? summarizeReorganizePreview(preview.tracks) : null;
  const canApply = Boolean(summary?.canApply) && !applying;

  const apply = async () => {
    setApplying(true);
    try {
      const message = await queueReorganizeRequest(album.id, String(album.title || 'album'));
      onClose();
      window.showToast?.(message, 'info');
      // Wake the status panel so the new item lands immediately rather than
      // waiting for the next poll tick.
      void refreshReorganizeQueue();
    } catch (error) {
      window.showToast?.(
        t('artist.reorganizeModal.failed', {
          defaultValue: 'Reorganize failed: {{error}}',
          error: (error as Error).message,
        }),
        'error',
      );
      setApplying(false);
    }
  };

  return (
    <ModalShell
      title={t('artist.reorganizeModal.title', {
        defaultValue: 'Reorganize: {{album}}',
        album: album.title || t('artist.reorganizeModal.albumFallback', { defaultValue: 'Album' }),
      })}
      onClose={onClose}
      footer={
        <button
          className="btn btn--sm btn--primary enhanced-bulk-btn"
          id="reorganize-apply-btn"
          type="button"
          disabled={!canApply}
          onClick={() => void apply()}
        >
          {applying
            ? t('artist.reorganizeModal.queueing', { defaultValue: 'Queueing...' })
            : t('artist.reorganizeModal.apply', { defaultValue: 'Apply' })}
        </button>
      }
    >
      <div className="reorganize-content">
        <div className="reorganize-template-hint">
          {t('artist.reorganizeModal.templateHint', {
            defaultValue:
              'File and folder names follow your organization template, built from the library’s own metadata. Tags are left alone.',
          })}{' '}
          {t('artist.reorganizeModal.touchesNote', {
            defaultValue:
              'Only files whose name actually changes are touched. Tip: renaming can reset play counts / date-added on your media server.',
          })}
        </div>

        <div className="reorganize-preview-section">
          <div className="reorganize-preview-header">
            <label className="reorganize-label">
              {t('artist.reorganizeModal.preview', { defaultValue: 'Preview' })}
            </label>
            <button
              className="reorganize-preview-btn"
              type="button"
              onClick={() => void loadPreview()}
            >
              {t('artist.reorganizeModal.generatePreview', { defaultValue: 'Generate Preview' })}
            </button>
          </div>
          <div id="reorganize-preview-body" className="reorganize-preview-body">
            {!preview ? (
              <div className="reorganize-preview-hint">
                {t('artist.reorganizeModal.previewHint', {
                  defaultValue: 'Click "Generate Preview" to see how files will be reorganized.',
                })}
              </div>
            ) : preview.loading ? (
              <div className="reorganize-preview-loading">
                {t('artist.reorganizeModal.previewLoading', {
                  defaultValue: 'Loading preview...',
                })}
              </div>
            ) : preview.error ? (
              <div className="reorganize-preview-error">{preview.error}</div>
            ) : (preview.tracks ?? []).length === 0 ? (
              <div className="reorganize-preview-hint">
                {t('artist.reorganizeModal.noTracks', { defaultValue: 'No tracks found.' })}
              </div>
            ) : (
              <>
                <div className="reorganize-preview-summary">
                  {summary?.chips.map((chip) => (
                    <span className={`reorganize-stat ${chip.className}`} key={chip.text}>
                      {chip.text}
                    </span>
                  ))}
                </div>
                <PreviewTable tracks={preview.tracks ?? []} />
              </>
            )}
          </div>
        </div>
      </div>
    </ModalShell>
  );
}

function PreviewTable({ tracks }: { tracks: ReorganizePreviewTrack[] }) {
  const { t } = useTranslation();
  return (
    <table className="reorganize-preview-table">
      <thead>
        <tr>
          <th>#</th>
          <th>{t('artist.reorganizeModal.columnTitle', { defaultValue: 'Title' })}</th>
          <th>{t('artist.reorganizeModal.columnCurrentPath', { defaultValue: 'Current Path' })}</th>
          <th />
          <th>{t('artist.reorganizeModal.columnNewPath', { defaultValue: 'New Path' })}</th>
        </tr>
      </thead>
      <tbody>
        {tracks.map((track, index) => {
          const view = classifyPreviewTrack(track);
          return (
            <tr className={view.rowClass} key={index}>
              <td>{track.track_number || ''}</td>
              <td>{track.title}</td>
              <td className="reorganize-path">
                {view.currentMissing ? (
                  <em>
                    {t('artist.reorganizeModal.fileNotFound', { defaultValue: 'File not found' })}
                  </em>
                ) : (
                  track.current_path
                )}
              </td>
              <td className="reorganize-arrow">{view.arrow}</td>
              <td className="reorganize-path">
                {view.newCell.kind === 'reason' ? (
                  <em>{view.newCell.text}</em>
                ) : view.newCell.kind === 'path' ? (
                  <>
                    {view.newCell.text}
                    {view.newCell.collision ? (
                      <em>
                        {' '}
                        {t('artist.reorganizeModal.collision', { defaultValue: '(collision)' })}
                      </em>
                    ) : null}
                  </>
                ) : null}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function ReorganizeAllModal({
  albums,
  artistId,
  artistName,
  onClose,
}: {
  albums: EnhancedAlbum[];
  artistId: unknown;
  artistName: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queueAll = async () => {
    const total = albums.length;
    const confirmed = await window.showConfirmDialog?.({
      title: t('artist.reorganizeModal.allConfirmTitle', { defaultValue: 'Reorganize All Albums' }),
      message: t('artist.reorganizeModal.allConfirmMessage', {
        count: total,
        artist: artistName,
        defaultValue_one:
          'This will queue {{count}} album for {{artist}} using your configured download template. Files will be moved and renamed. This cannot be undone.',
        defaultValue_other:
          'This will queue {{count}} albums for {{artist}} using your configured download template. Files will be moved and renamed. This cannot be undone.',
      }),
      confirmText: t('artist.reorganizeModal.confirmQueueAll', { defaultValue: 'Queue All' }),
      destructive: false,
    });
    if (!confirmed) return;
    onClose();
    try {
      const { message, tone } = await queueReorganizeAllRequest(artistId, artistName);
      window.showToast?.(message, tone);
      void refreshReorganizeQueue();
    } catch (error) {
      window.showToast?.(
        t('artist.reorganizeModal.allFailed', {
          defaultValue: 'Reorganize-all failed: {{error}}',
          error: (error as Error).message,
        }),
        'error',
      );
    }
  };

  return (
    <ModalShell
      title={t('artist.reorganizeModal.allTitle', {
        defaultValue: 'Reorganize All Albums — {{artist}}',
        artist: artistName,
      })}
      onClose={onClose}
      footer={
        <button
          className="btn btn--sm btn--primary enhanced-bulk-btn"
          id="reorganize-apply-btn"
          type="button"
          onClick={() => void queueAll()}
        >
          {t('artist.reorganizeModal.reorganizeAll', { defaultValue: 'Reorganize All' })}
        </button>
      }
    >
      <div className="reorganize-content">
        <div className="reorganize-template-hint">
          {t('artist.reorganizeModal.templateHint', {
            defaultValue:
              'File and folder names follow your organization template, built from the library’s own metadata. Tags are left alone.',
          })}
        </div>
        <div style={{ marginTop: 14 }}>
          <label className="reorganize-label">
            {t('artist.reorganizeModal.willReorganize', {
              count: albums.length,
              defaultValue_one: '{{count}} album will be reorganized:',
              defaultValue_other: '{{count}} albums will be reorganized:',
            })}
          </label>
          <div
            style={{
              maxHeight: 200,
              overflowY: 'auto',
              marginTop: 6,
              border: '1px solid var(--white-a08)',
              borderRadius: 8,
              padding: '6px 10px',
            }}
          >
            {albums.map((a, i) => (
              <div
                style={{
                  padding: '4px 0',
                  fontSize: '0.88em',
                  color: 'var(--white-a70)',
                  borderBottom: i < albums.length - 1 ? '1px solid var(--white-a04)' : 'none',
                }}
                key={String(a.id)}
              >
                {String(a.title || '')}{' '}
                <span style={{ color: 'var(--white-a30)' }}>
                  {t('artist.reorganizeModal.albumTracksCount', {
                    defaultValue: '({{n}} tracks)',
                    n: a.tracks ? a.tracks.length : '?',
                  })}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </ModalShell>
  );
}
