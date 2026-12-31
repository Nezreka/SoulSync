import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { DialogFrame } from '@/components/dialog';
import { useTranslation } from '@/i18n';

import type { LibrarySong } from '../-library-v2.songs';

import { formatQuality } from '../-bitrate';
import { deleteLibraryTrackRequest, fetchSongCopies, songQueueTrack } from '../-library-v2.songs';
import { SmartDeleteDialog, TRACK_DELETE_COPY } from '../../artist-detail/-ui/smart-delete-dialog';
import styles from './library-songs.module.css';
import { duration, SongCover } from './song-bits';

/**
 * Every copy of one song side by side (#1906): which album, which year, the
 * file's format, bitrate and size, best file first. Each plays, so you can
 * hear the difference; an admin can keep one and remove the rest, from the
 * library or from disk too.
 */

function size(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return '';
  return bytes >= 1024 * 1024 * 1024
    ? `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`
    : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function SongCopiesDialog({
  song,
  isAdmin,
  onClose,
  onChanged,
}: {
  song: LibrarySong;
  isAdmin: boolean;
  onClose: () => void;
  /** after copies were removed */
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const query = useQuery({
    queryKey: ['library', 'song-copies', String(song.id)],
    queryFn: () => fetchSongCopies(song.id),
  });
  const [keeping, setKeeping] = useState<LibrarySong | null>(null);
  const copies = query.data ?? [];

  const keepOnly = async (keep: LibrarySong, choice: string) => {
    setKeeping(null);
    const others = copies.filter((c) => String(c.id) !== String(keep.id));
    const mode = choice === 'delete_file' ? 'delete_file' : 'db_only';
    let failed = 0;
    let reason = '';
    for (const other of others) {
      try {
        // review 5 W2-WL-1: a file the disk wouldn't let go comes back as a
        // warning, not a throw, and that copy is still in the library
        const result = await deleteLibraryTrackRequest(other, mode);
        if (result.tone !== 'success') {
          failed += 1;
          reason ||= result.extra || result.message;
        }
      } catch (error) {
        failed += 1;
        reason ||= error instanceof Error ? error.message : '';
      }
    }
    window.showToast?.(
      failed
        ? reason
          ? t('library.songCopies.removedSomeReason', {
              defaultValue:
                "Removed {{done}} of {{total}} copies; {{failed}} couldn't be ({{reason}})",
              done: others.length - failed,
              total: others.length,
              failed,
              reason,
            })
          : t('library.songCopies.removedSome', {
              defaultValue: "Removed {{done}} of {{total}} copies; {{failed}} couldn't be",
              done: others.length - failed,
              total: others.length,
              failed,
            })
        : keep.album_title
          ? t('library.songCopies.keptCopy', {
              defaultValue: 'Kept the {{album}} copy, removed {{removed}}',
              album: keep.album_title,
              removed: others.length,
            })
          : t('library.songCopies.keptChosenCopy', {
              defaultValue: 'Kept the chosen copy, removed {{removed}}',
              removed: others.length,
            }),
      failed ? 'warning' : 'success',
    );
    onChanged();
    onClose();
  };

  return (
    <>
      <DialogFrame
        open
        onOpenChange={(next) => {
          if (!next) onClose();
        }}
        viewportClassName="modal-overlay"
        className={styles.copiesDialog}
        aria-label={t('library.songCopies.dialogAria', {
          defaultValue: 'Copies of {{title}}',
          title: song.title,
        })}
      >
        <header className={styles.copiesHead}>
          <div>
            <h3>
              {t('library.songCopies.copiesOf', {
                defaultValue: '{{count}} copies of {{title}}',
                count: copies.length || song.copies,
                title: song.title,
              })}
            </h3>
            <p>{song.artist_name}</p>
          </div>
          <button
            type="button"
            className={styles.iconBtn}
            aria-label={t('common.action.close', { defaultValue: 'Close' })}
            onClick={onClose}
          >
            ×
          </button>
        </header>
        {query.isPending ? (
          <p className={styles.copiesNote}>
            {t('library.songCopies.loading', { defaultValue: 'Loading the copies…' })}
          </p>
        ) : query.isError ? (
          <p className={styles.copiesNote}>
            {t('library.songCopies.loadFailed', { defaultValue: "Couldn't load the copies." })}
          </p>
        ) : (
          <ul className={styles.copiesList}>
            {copies.map((copy, index) => (
              <li key={copy.id} className={styles.copyRow}>
                <span className={styles.copyArt}>
                  <SongCover url={copy.album_thumb_url} />
                </span>
                <div className={styles.copyText}>
                  <div className={styles.copyAlbum}>
                    {copy.album_title ||
                      t('library.songCopies.unknownAlbum', { defaultValue: 'Unknown album' })}
                    {copy.year ? <span className={styles.dot}>·</span> : null}
                    {copy.year ?? ''}
                    {index === 0 && copies.length > 1 ? (
                      <span
                        className={styles.best}
                        title={t('library.songCopies.bestFileHint', {
                          defaultValue: 'Lossless before lossy, then the higher bitrate',
                        })}
                      >
                        {t('library.songCopies.bestFile', { defaultValue: 'Best file' })}
                      </span>
                    ) : null}
                  </div>
                  <div className={styles.copySpecs}>
                    {[formatQuality(copy).label, size(copy.file_size), duration(copy.duration)]
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                  {isAdmin && copy.file_path ? (
                    <div className={styles.copyPath} title={copy.file_path}>
                      {copy.file_path}
                    </div>
                  ) : null}
                </div>
                <div className={styles.copyActions}>
                  <button
                    type="button"
                    className={styles.barBtn}
                    disabled={!copy.file_path}
                    onClick={() => void window.playTrackList?.([songQueueTrack(copy)], song.title)}
                  >
                    {t('library.songCopies.play', { defaultValue: '▶ Play' })}
                  </button>
                  {isAdmin && copies.length > 1 ? (
                    <button
                      type="button"
                      className={styles.barBtn}
                      onClick={() => setKeeping(copy)}
                    >
                      {t('library.songCopies.keepThisOne', { defaultValue: 'Keep this one' })}
                    </button>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        )}
      </DialogFrame>
      {keeping ? (
        <SmartDeleteDialog
          copy={{
            ...TRACK_DELETE_COPY,
            title: keeping.album_title
              ? t('library.songCopies.keepDialogTitle', {
                  defaultValue: 'Keep the {{album}} copy',
                  album: keeping.album_title,
                })
              : t('library.songCopies.keepDialogChosenTitle', {
                  defaultValue: 'Keep the chosen copy',
                }),
            noun: t('library.songCopies.otherCopies', {
              count: copies.length - 1,
              defaultValue_one: 'other copy',
              defaultValue_other: '{{count}} other copies',
            }),
            keepDesc: t('library.songCopies.keepDesc', {
              defaultValue: 'Remove the other copies from the library. Their files stay on disk.',
            }),
            deleteTitle: t('library.songCopies.deleteTitle', {
              defaultValue: 'Delete Their Files Too',
            }),
            deleteDesc: t('library.songCopies.deleteDesc', {
              defaultValue: 'Remove the other copies and delete their audio files from disk.',
            }),
          }}
          onChoose={(choice) => void keepOnly(keeping, choice)}
          onClose={() => setKeeping(null)}
        />
      ) : null}
    </>
  );
}
