import { useState } from 'react';

import { useTranslation } from '@/i18n';

import {
  type BulkEditValues,
  bulkEditTitle,
  bulkEditUpdates,
  EMPTY_BULK_EDIT,
} from '../-artist-detail.enhanced';
import { pollBatchRgStatus } from '../-artist-detail.tags-rg';
import { BatchTagPreviewModal } from './batch-tag-preview-modal';
import { BodyPortal } from './portal';

interface Props {
  /** Track ids currently ticked across every open album. */
  selected: Set<string>;
  isAdmin: boolean;
  onClear: () => void;
  /** Applies a batch edit to the loaded albums, as updateLocalEnhancedData did. */
  onEdited: (trackIds: string[], updates: Record<string, unknown>) => void;
}

/**
 * The bulk action bar (#enhanced-bulk-bar) and its Batch Edit modal.
 *
 * Visible only while something is ticked, and only for an admin — the vanilla
 * hid it outright for everyone else rather than showing disabled actions.
 */
export function EnhancedBulkBar({ selected, isAdmin, onClear, onEdited }: Props) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [tagging, setTagging] = useState(false);
  const trackIds = [...selected];
  const visible = isAdmin && trackIds.length > 0;

  const analyzeReplayGain = async () => {
    try {
      const response = await fetch('/api/library/tracks/analyze-replaygain-batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ track_ids: trackIds }),
      });
      const data = await response.json();
      if (!data.success) {
        window.showToast?.(
          t('artist.enhancedBulkBar.rgError', {
            defaultValue: 'ReplayGain: {{error}}',
            error: data.error,
          }),
          'error',
        );
        return;
      }
      window.showToast?.(
        t('artist.enhancedBulkBar.rgStarted', {
          count: trackIds.length,
          defaultValue_one: 'ReplayGain analysis started for {{count}} track…',
          defaultValue_other: 'ReplayGain analysis started for {{count}} tracks…',
        }),
        'info',
      );
      pollBatchRgStatus();
    } catch {
      window.showToast?.(
        t('artist.enhancedBulkBar.rgStartFailed', {
          defaultValue: 'Failed to start batch ReplayGain analysis',
        }),
        'error',
      );
    }
  };

  // Both the bar and the modal are position:fixed, and the vanilla kept them at
  // body level for that reason.
  return (
    <BodyPortal>
      <div className={`enhanced-bulk-bar${visible ? ' visible' : ''}`} id="enhanced-bulk-bar">
        <div className="enhanced-bulk-bar-info">
          <span className="enhanced-bulk-bar-count" id="enhanced-bulk-count">
            {trackIds.length}
          </span>
          <span className="enhanced-bulk-bar-label">
            {t('artist.enhancedBulkBar.tracksSelected', { defaultValue: 'tracks selected' })}
          </span>
        </div>
        <div className="enhanced-bulk-bar-actions">
          <button
            type="button"
            className="btn btn--sm btn--secondary enhanced-bulk-btn"
            onClick={() => setEditing(true)}
          >
            {t('artist.enhancedBulkBar.editSelected', { defaultValue: 'Edit selected' })}
          </button>
          <button
            type="button"
            className="btn btn--sm btn--secondary enhanced-bulk-btn tag-write"
            // The vanilla modal takes the ids explicitly, so it works across
            // the boundary without reading the old selection state.
            onClick={() => setTagging(true)}
          >
            {t('artist.enhancedBulkBar.writeTags', { defaultValue: 'Write tags' })}
          </button>
          <button
            type="button"
            className="btn btn--sm btn--secondary enhanced-bulk-btn rg-analyze"
            onClick={() => void analyzeReplayGain()}
          >
            ReplayGain
          </button>
          <button
            type="button"
            className="btn btn--sm btn--danger enhanced-bulk-btn"
            onClick={onClear}
          >
            {t('artist.enhancedBulkBar.clear', { defaultValue: 'Clear' })}
          </button>
        </div>
      </div>

      {editing ? (
        <BulkEditModal
          trackIds={trackIds}
          onClose={() => setEditing(false)}
          onApplied={(updates) => {
            setEditing(false);
            onEdited(trackIds, updates);
            onClear();
          }}
        />
      ) : null}
      {tagging ? (
        <BatchTagPreviewModal
          trackIds={trackIds}
          albumTitle={null}
          onClose={() => setTagging(false)}
        />
      ) : null}
    </BodyPortal>
  );
}

function BulkEditModal({
  trackIds,
  onClose,
  onApplied,
}: {
  trackIds: string[];
  onClose: () => void;
  onApplied: (updates: Record<string, unknown>) => void;
}) {
  const { t } = useTranslation();
  const [values, setValues] = useState<BulkEditValues>(EMPTY_BULK_EDIT);

  const set = (field: keyof BulkEditValues) => (e: { target: { value: string } }) =>
    setValues((current) => ({ ...current, [field]: e.target.value }));

  const apply = async () => {
    const updates = bulkEditUpdates(values);
    if (Object.keys(updates).length === 0) {
      window.showToast?.(
        t('artist.enhancedBulkBar.noChanges', { defaultValue: 'No changes to apply' }),
        'error',
      );
      return;
    }
    try {
      const response = await fetch('/api/library/tracks/batch', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ track_ids: trackIds, updates }),
      });
      const result = await response.json();
      if (!result.success) throw new Error(result.error);

      window.showToast?.(
        t('artist.enhancedBulkBar.updated', {
          count: result.updated_count,
          defaultValue_one: 'Updated {{count}} track',
          defaultValue_other: 'Updated {{count}} tracks',
        }),
        'success',
      );
      onApplied(updates);
    } catch (error) {
      window.showToast?.(
        t('artist.enhancedBulkBar.bulkEditFailed', {
          defaultValue: 'Bulk edit failed: {{error}}',
          error: (error as Error).message,
        }),
        'error',
      );
    }
  };

  return (
    <div className="modal-overlay" id="enhanced-bulk-edit-overlay">
      <div className="enhanced-bulk-modal">
        <div className="enhanced-bulk-modal-header">
          <h3 id="enhanced-bulk-modal-title">{bulkEditTitle(trackIds.length)}</h3>
        </div>
        <div className="enhanced-bulk-modal-body" id="enhanced-bulk-modal-body">
          {/* Every field is "leave blank to skip": one value goes to many
              tracks, so an empty box must never mean "clear it on all". */}
          <div className="enhanced-bulk-modal-field">
            <label>
              {t('artist.enhancedBulkBar.fieldTrackNumber', {
                defaultValue: 'Track Number (leave blank to skip)',
              })}
            </label>
            <input
              type="number"
              id="bulk-edit-track-number"
              placeholder={t('artist.enhancedBulkBar.placeholderTrackNumber', {
                defaultValue: 'Track number...',
              })}
              min="1"
              value={values.track_number}
              onChange={set('track_number')}
            />
          </div>
          <div className="enhanced-bulk-modal-field">
            <label>
              {t('artist.enhancedBulkBar.fieldBpm', {
                defaultValue: 'BPM (leave blank to skip)',
              })}
            </label>
            <input
              type="number"
              id="bulk-edit-bpm"
              placeholder={t('artist.enhancedBulkBar.placeholderBpm', {
                defaultValue: 'BPM...',
              })}
              step="0.1"
              value={values.bpm}
              onChange={set('bpm')}
            />
          </div>
          <div className="enhanced-bulk-modal-field">
            <label>
              {t('artist.enhancedBulkBar.fieldStyle', {
                defaultValue: 'Style (leave blank to skip)',
              })}
            </label>
            <input
              type="text"
              id="bulk-edit-style"
              placeholder={t('artist.enhancedBulkBar.placeholderStyle', {
                defaultValue: 'Style...',
              })}
              value={values.style}
              onChange={set('style')}
            />
          </div>
          <div className="enhanced-bulk-modal-field">
            <label>
              {t('artist.enhancedBulkBar.fieldMood', {
                defaultValue: 'Mood (leave blank to skip)',
              })}
            </label>
            <input
              type="text"
              id="bulk-edit-mood"
              placeholder={t('artist.enhancedBulkBar.placeholderMood', {
                defaultValue: 'Mood...',
              })}
              value={values.mood}
              onChange={set('mood')}
            />
          </div>
          <div className="enhanced-bulk-modal-field">
            <label>{t('artist.enhancedBulkBar.fieldExplicit', { defaultValue: 'Explicit' })}</label>
            <select id="bulk-edit-explicit" value={values.explicit} onChange={set('explicit')}>
              <option value="">
                {t('artist.enhancedBulkBar.optionNoChange', { defaultValue: '-- No change --' })}
              </option>
              <option value="0">
                {t('artist.enhancedBulkBar.optionNo', { defaultValue: 'No' })}
              </option>
              <option value="1">
                {t('artist.enhancedBulkBar.optionYes', { defaultValue: 'Yes' })}
              </option>
            </select>
          </div>
        </div>
        <div className="enhanced-bulk-modal-footer">
          <button type="button" className="btn btn--sm btn--secondary" onClick={onClose}>
            {t('artist.enhancedBulkBar.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button type="button" className="btn btn--sm btn--primary" onClick={() => void apply()}>
            {t('artist.enhancedBulkBar.apply', { defaultValue: 'Apply' })}
          </button>
        </div>
      </div>
    </div>
  );
}
