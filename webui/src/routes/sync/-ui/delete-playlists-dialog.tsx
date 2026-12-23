/**
 * "Delete playlist?" for an admin: the same dialog as every other confirm,
 * plus the files the playlist downloaded (files-too.tsx). everybody else keeps
 * the plain confirm, they can't delete files of the library.
 */

import clsx from 'clsx';
import { useState } from 'react';

import { DialogFrame } from '@/components/dialog';
import { FilesToo, useFilesPreview } from '@/features/playlists/files-too';
import { useTranslation } from '@/i18n';

import styles from './delete-playlists-dialog.module.css';

export interface DeleteQuestion {
  ids: number[];
  title: string;
  message: string;
}

/** what was answered. files is the token to delete them with, null: keep them */
export type DeleteAnswer = { files: string | null } | null;

export function DeletePlaylistsDialog({
  question,
  onAnswer,
}: {
  question: DeleteQuestion;
  onAnswer: (answer: DeleteAnswer) => void;
}) {
  const { t } = useTranslation();
  const [files, setFiles] = useState(false);
  const preview = useFilesPreview(question.ids, true);
  return (
    <DialogFrame
      open
      onOpenChange={(next) => {
        if (!next) onAnswer(null);
      }}
      viewportClassName={clsx('modal-overlay', styles.overlay)}
      className="confirm-modal"
      aria-label={question.title}
    >
      <div className="confirm-modal-header">
        <h2 className={styles.title}>{question.title}</h2>
        <button
          type="button"
          className="confirm-modal-close"
          aria-label={t('sync.playlist.close', { defaultValue: 'Close' })}
          onClick={() => onAnswer(null)}
        >
          ✕
        </button>
      </div>
      <div className="confirm-modal-content">
        <p className={styles.message}>{question.message}</p>
        <FilesToo preview={preview} on={files} onChange={setFiles} many={question.ids.length > 1} />
      </div>
      <div className="confirm-modal-actions">
        <button
          type="button"
          className="modal-button modal-button--secondary"
          onClick={() => onAnswer(null)}
        >
          {t('sync.playlist.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button
          type="button"
          className="modal-button modal-button--cancel"
          onClick={() => onAnswer({ files: files ? (preview?.token ?? null) : null })}
        >
          {files
            ? t('sync.playlist.deleteWithFiles', { defaultValue: 'Delete with files' })
            : t('sync.playlist.delete', { defaultValue: 'Delete' })}
        </button>
      </div>
    </DialogFrame>
  );
}
