/**
 * #2333: the bulk bar's "Delete files…". It asks first, saying exactly what
 * goes: how many artists, albums and files, how big, and whether they can be
 * restored. A big delete asks for the word DELETE typed out as well.
 */

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { DialogFrame, DialogHeader } from '@/components/dialog';
import { t as i18nT, useTranslation } from '@/i18n';

import {
  LIBRARY_V2_QUERY_KEY,
  previewLibraryV2BulkFileDelete,
  type LibraryV2BulkFileDeletePreview,
} from '../-library-v2.api';
import { InPlaylists } from '../../artist-detail/-ui/in-playlists';
import styles from './library-v2-page.module.css';

/** past this, the word has to be typed */
export const TYPE_TO_CONFIRM_ARTISTS = 5;
export const TYPE_TO_CONFIRM_FILES = 200;
export const CONFIRM_WORD = 'DELETE';

const artistCount = (n: number) =>
  i18nT('library.bulkDelete.artistCount', {
    count: n,
    n: n.toLocaleString(),
    defaultValue_one: '{{n}} artist',
    defaultValue_other: '{{n}} artists',
  });

const albumCount = (n: number) =>
  i18nT('library.bulkDelete.albumCount', {
    count: n,
    n: n.toLocaleString(),
    defaultValue_one: '{{n}} album',
    defaultValue_other: '{{n}} albums',
  });

const fileCount = (n: number) =>
  i18nT('library.bulkDelete.fileCount', {
    count: n,
    n: n.toLocaleString(),
    defaultValue_one: '{{n}} file',
    defaultValue_other: '{{n}} files',
  });

const dayCount = (n: number) =>
  i18nT('library.bulkDelete.dayCount', {
    count: n,
    n: n.toLocaleString(),
    defaultValue_one: '{{n}} day',
    defaultValue_other: '{{n}} days',
  });

const artistWord = (n: number) =>
  i18nT('library.bulkDelete.artistWord', {
    count: n,
    defaultValue_one: 'artist',
    defaultValue_other: 'artists',
  });

const albumWord = (n: number) =>
  i18nT('library.bulkDelete.albumWord', {
    count: n,
    defaultValue_one: 'album',
    defaultValue_other: 'albums',
  });

const fileWord = (n: number) =>
  i18nT('library.bulkDelete.fileWord', {
    count: n,
    defaultValue_one: 'file',
    defaultValue_other: 'files',
  });

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = bytes / 1024;
  let unit = units[0];
  for (let i = 1; i < units.length && value >= 1024; i += 1) {
    value /= 1024;
    unit = units[i];
  }
  return `${value.toFixed(1)} ${unit}`;
}

export function deleteSummary(preview: LibraryV2BulkFileDeletePreview): string {
  return i18nT('library.bulkDelete.summary', {
    defaultValue: 'Delete {{artists}}: {{albums}}, {{files}}, {{size}}.',
    artists: artistCount(preview.artists),
    albums: albumCount(preview.albums),
    files: fileCount(preview.files),
    size: formatSize(preview.total_size),
  });
}

export function restoreNote(preview: LibraryV2BulkFileDeletePreview): string {
  if (preview.mode !== 'quarantine')
    return i18nT('library.bulkDelete.restorePermanent', {
      defaultValue: 'The files are deleted for good and can’t be restored.',
    });
  if (preview.keep_days > 0)
    return i18nT('library.bulkDelete.restoreDays', {
      defaultValue: 'Files go to the deleted-files folder and can be restored for {{days}}.',
      days: dayCount(preview.keep_days),
    });
  return i18nT('library.bulkDelete.restoreFolder', {
    defaultValue:
      'Files go to the deleted-files folder and can be restored from there until you empty it.',
  });
}

export function needsTypedConfirm(preview: LibraryV2BulkFileDeletePreview): boolean {
  return preview.artists > TYPE_TO_CONFIRM_ARTISTS || preview.files > TYPE_TO_CONFIRM_FILES;
}

export function BulkDeleteFilesDialog({
  ids,
  onCancel,
  onConfirm,
}: {
  ids: number[];
  onCancel: () => void;
  /** the preview, so the bar can skip what it already knows is refused */
  onConfirm: (preview: LibraryV2BulkFileDeletePreview) => void;
}) {
  const { t } = useTranslation();
  const [typed, setTyped] = useState('');
  const preview = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'bulk-delete-files-preview', ids],
    queryFn: () => previewLibraryV2BulkFileDelete(ids),
    staleTime: 0,
    gcTime: 0,
  });
  const data = preview.data;
  const typedOk = !data || !needsTypedConfirm(data) || typed.trim() === CONFIRM_WORD;
  const deletable = data ? data.artists - data.blocked.length : 0;
  const canDelete = Boolean(data) && deletable > 0 && typedOk;

  return (
    <DialogFrame
      open
      onOpenChange={(open) => {
        if (!open) onCancel();
      }}
      className={`${styles.modal} ${styles.modalFramed}`}
    >
      <DialogHeader
        title={t('library.bulkDelete.deleteFiles', { defaultValue: 'Delete files' })}
        closeLabel={t('common.action.close', { defaultValue: 'Close' })}
        compact
        className={styles.dialogHead}
      />
      <div className={styles.modalContent}>
        {preview.isLoading ? (
          <p className={styles.muted}>
            {t('library.bulkDelete.countingFiles', {
              defaultValue: 'Counting the files of {{artists}}…',
              artists: artistCount(ids.length),
            })}
          </p>
        ) : null}
        {preview.isError ? (
          <div className={styles.mutationError} role="alert">
            {preview.error instanceof Error
              ? preview.error.message
              : t('library.bulkDelete.previewFailed', { defaultValue: 'Delete preview failed' })}
          </div>
        ) : null}
        {data ? (
          <>
            <p>
              <strong>{deleteSummary(data)}</strong>
            </p>
            <div className={styles.fileRemovalSummary}>
              <span>
                <strong>{data.artists.toLocaleString()}</strong> {artistWord(data.artists)}
              </span>
              <span>
                <strong>{data.albums.toLocaleString()}</strong> {albumWord(data.albums)}
              </span>
              <span>
                <strong>{data.files.toLocaleString()}</strong> {fileWord(data.files)}
              </span>
              <span>
                <strong>{formatSize(data.total_size)}</strong>{' '}
                {t('library.bulkDelete.total', { defaultValue: 'total' })}
              </span>
            </div>
            <p>{restoreNote(data)}</p>
            <p>
              {t('library.bulkDelete.releasesComeOff', {
                defaultValue:
                  'The artists and their releases come off your library and every watchlist.',
              })}
            </p>
            <InPlaylists what={{ artist_ids: ids }} />
            {data.missing > 0 ? (
              <div className={styles.mutedNotice}>
                {t('library.bulkDelete.missingGone', {
                  count: data.missing,
                  n: data.missing.toLocaleString(),
                  defaultValue_one: '{{n}} file is already gone from disk; only its entry goes.',
                  defaultValue_other:
                    '{{n}} files are already gone from disk; only their entries go.',
                })}
              </div>
            ) : null}
            {data.blocked.length > 0 ? (
              <div className={styles.mutationError} role="alert">
                {t('library.bulkDelete.blockedNotice', {
                  count: data.blocked.length,
                  n: data.blocked.length.toLocaleString(),
                  names: data.blocked.map((b) => `${b.name} (${b.reason})`).join('; '),
                  defaultValue_one: '{{n}} artist will be skipped and keep its files: {{names}}',
                  defaultValue_other:
                    '{{n}} artists will be skipped and keep their files: {{names}}',
                })}
              </div>
            ) : null}
            {needsTypedConfirm(data) && deletable > 0 ? (
              <label className={styles.muted}>
                {t('library.bulkDelete.typeToConfirm', {
                  defaultValue: 'Type {{word}} to confirm',
                  word: CONFIRM_WORD,
                })}
                <input
                  type="text"
                  className={styles.searchInput}
                  aria-label={t('library.bulkDelete.typeToConfirm', {
                    defaultValue: 'Type {{word}} to confirm',
                    word: CONFIRM_WORD,
                  })}
                  autoComplete="off"
                  spellCheck={false}
                  value={typed}
                  onChange={(event) => setTyped(event.target.value)}
                />
              </label>
            ) : null}
          </>
        ) : null}
        <div className={styles.modalActions}>
          <button type="button" className={styles.btnGhost} onClick={onCancel}>
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button
            type="button"
            className={styles.btnDanger}
            disabled={!canDelete}
            onClick={() => data && onConfirm(data)}
          >
            {data
              ? t('library.bulkDelete.deleteCount', {
                  count: data.files,
                  n: data.files.toLocaleString(),
                  defaultValue_one: 'Delete {{n}} file',
                  defaultValue_other: 'Delete {{n}} files',
                })
              : t('library.bulkDelete.deleteFiles', { defaultValue: 'Delete files' })}
          </button>
        </div>
      </div>
    </DialogFrame>
  );
}
