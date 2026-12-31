import clsx from 'clsx';

import { DialogFrame } from '@/components/dialog';
import { useTranslation } from '@/i18n';

import { InPlaylists, type DeletingWhat } from './in-playlists';
import styles from './smart-delete-dialog.module.css';

/**
 * The two-option delete dialog (library.js _showSmartDeleteDialog 3139 /
 * _showAlbumDeleteDialog 4061). Deliberately NOT window.confirm and not the
 * shared confirm modal: the vanilla offered a real choice — remove the DB row
 * only, or take the files with it — and blacklisting is intentionally absent
 * here (it lives in Source Info, where real download-source data exists).
 */

export interface SmartDeleteCopy {
  title: string;
  /** what's being deleted, when it isn't one track or one album
   *  ("3 songs", "other copy"); the question reads "the <noun>" */
  noun?: string;
  keepDesc: string;
  deleteTitle: string;
  deleteDesc: string;
  deleteChoice: string;
}

export const TRACK_DELETE_COPY: SmartDeleteCopy = {
  title: 'Delete Track',
  keepDesc: 'Remove the database entry only. File stays on disk.',
  deleteTitle: 'Delete File Too',
  deleteDesc: 'Remove from library and delete the audio file from disk.',
  deleteChoice: 'delete_file',
};

export const ALBUM_DELETE_COPY: SmartDeleteCopy = {
  title: 'Delete Album',
  keepDesc: 'Remove the album and all tracks from the database. Files on disk are not affected.',
  deleteTitle: 'Delete Files Too',
  deleteDesc:
    'Remove from library and delete all audio files from disk. Empty album folder will be cleaned up.',
  deleteChoice: 'delete_files',
};

export function SmartDeleteDialog({
  copy,
  what,
  onChoose,
  onClose,
}: {
  copy: SmartDeleteCopy;
  /** the songs that go, to say which playlists have them */
  what?: DeletingWhat;
  /** 'db_only' or the copy's destructive choice ('delete_file'/'delete_files'). */
  onChoose: (choice: string) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const isAlbum = copy.deleteChoice === ALBUM_DELETE_COPY.deleteChoice;
  const title =
    copy.title === TRACK_DELETE_COPY.title || copy.title === ALBUM_DELETE_COPY.title
      ? isAlbum
        ? t('artist.smartDelete.albumTitle', { defaultValue: 'Delete Album' })
        : t('artist.smartDelete.trackTitle', { defaultValue: 'Delete Track' })
      : copy.title;
  const keepDesc =
    copy.keepDesc === TRACK_DELETE_COPY.keepDesc
      ? t('artist.smartDelete.trackKeepDesc', {
          defaultValue: 'Remove the database entry only. File stays on disk.',
        })
      : copy.keepDesc === ALBUM_DELETE_COPY.keepDesc
        ? t('artist.smartDelete.albumKeepDesc', {
            defaultValue:
              'Remove the album and all tracks from the database. Files on disk are not affected.',
          })
        : copy.keepDesc;
  const deleteTitle =
    copy.deleteTitle === TRACK_DELETE_COPY.deleteTitle
      ? t('artist.smartDelete.trackDeleteTitle', { defaultValue: 'Delete File Too' })
      : copy.deleteTitle === ALBUM_DELETE_COPY.deleteTitle
        ? t('artist.smartDelete.albumDeleteTitle', { defaultValue: 'Delete Files Too' })
        : copy.deleteTitle;
  const deleteDesc =
    copy.deleteDesc === TRACK_DELETE_COPY.deleteDesc
      ? t('artist.smartDelete.trackDeleteDesc', {
          defaultValue: 'Remove from library and delete the audio file from disk.',
        })
      : copy.deleteDesc === ALBUM_DELETE_COPY.deleteDesc
        ? t('artist.smartDelete.albumDeleteDesc', {
            defaultValue:
              'Remove from library and delete all audio files from disk. Empty album folder will be cleaned up.',
          })
        : copy.deleteDesc;
  return (
    <DialogFrame
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      viewportClassName={clsx('modal-overlay', styles.overlay)}
      className="smart-delete-modal"
      aria-label={title}
    >
      <div className="smart-delete-header">
        <h3>{title}</h3>
        <button className="smart-delete-close" type="button" onClick={onClose}>
          ×
        </button>
      </div>
      <p className="smart-delete-desc">
        {copy.noun
          ? t('artist.smartDelete.questionNoun', {
              defaultValue: 'How should the {{noun}} be deleted?',
              noun: copy.noun,
            })
          : t('artist.smartDelete.questionWhat', {
              defaultValue: 'How should this {{what}} be deleted?',
              what: isAlbum
                ? t('artist.smartDelete.albumWord', { defaultValue: 'album' })
                : t('artist.smartDelete.trackWord', { defaultValue: 'track' }),
            })}
      </p>
      {what ? <InPlaylists what={what} one={what.track_ids?.length === 1} /> : null}
      <div className="smart-delete-options">
        <button className="smart-delete-option" type="button" onClick={() => onChoose('db_only')}>
          <div className="smart-delete-option-icon">📋</div>
          <div className="smart-delete-option-info">
            <div className="smart-delete-option-title">
              {t('artist.smartDelete.keepOptionTitle', { defaultValue: 'Remove from Library' })}
            </div>
            <div className="smart-delete-option-desc">{keepDesc}</div>
          </div>
        </button>
        <button
          className="smart-delete-option destructive"
          type="button"
          onClick={() => onChoose(copy.deleteChoice)}
        >
          <div className="smart-delete-option-icon">🗑️</div>
          <div className="smart-delete-option-info">
            <div className="smart-delete-option-title">{deleteTitle}</div>
            <div className="smart-delete-option-desc">{deleteDesc}</div>
          </div>
        </button>
      </div>
    </DialogFrame>
  );
}
