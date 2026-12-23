/**
 * deleting a playlist can take the files it downloaded with it. off until
 * ticked, and only an admin is asked: the same people who can delete a file
 * in the library. how many songs and how much space is said before anything
 * goes, and which of its songs stay because something else wants them.
 *
 * the playlists page and the player each have their own dialog around this.
 */

import { useEffect, useState } from 'react';

import { formatBytes } from '@/features/video-library/format';
import { t as i18nT, useTranslation } from '@/i18n';

import styles from './files-too.module.css';

export interface FilesPreview {
  allowed: boolean;
  songs: number;
  bytes: number;
  kept: number;
  reasons: Record<string, number>;
  /** the media server is being asked what people like */
  checking: boolean;
  /** goes with the delete, for exactly these files */
  token: string | null;
}

/** what a delete did with the files */
export interface FilesDeleted {
  deleted: number;
  bytes: number;
  failed: number;
  running: boolean;
}

/** the first that applies is why a song stays */
const STAYS: [string, (n: number) => string][] = [
  [
    'other_playlist',
    (n) =>
      i18nT('common.playlists.staysReasonOtherPlaylist', {
        count: n,
        formatted: n.toLocaleString(),
        defaultValue: '{{formatted}} in another playlist',
      }),
  ],
  [
    'liked',
    (n) =>
      i18nT('common.playlists.staysReasonLiked', {
        count: n,
        formatted: n.toLocaleString(),
        defaultValue: '{{formatted}} liked or rated',
      }),
  ],
  [
    'library',
    (n) =>
      i18nT('common.playlists.staysReasonLibrary', {
        count: n,
        formatted: n.toLocaleString(),
        defaultValue: '{{formatted}} also added another way',
      }),
  ],
  [
    'busy',
    (n) =>
      i18nT('common.playlists.staysReasonBusy', {
        count: n,
        formatted: n.toLocaleString(),
        defaultValue: '{{formatted}} on a wishlist or downloading',
      }),
  ],
  [
    'unsure',
    (n) =>
      i18nT('common.playlists.staysReasonUnsure', {
        count: n,
        formatted: n.toLocaleString(),
        defaultValue: '{{formatted}} maybe not from this playlist',
      }),
  ],
];

export function staysText(preview: FilesPreview): string {
  if (!preview.kept) return '';
  if (preview.reasons.likes_unknown)
    return i18nT('common.playlists.staysLikesUnknown', {
      defaultValue: "Your media server couldn't say which songs people like, so the files stay.",
    });
  const why = STAYS.filter(([key]) => preview.reasons[key]).map(([key, phrase]) =>
    phrase(preview.reasons[key]),
  );
  return i18nT('common.playlists.staysSentence', {
    count: preview.kept,
    formatted: preview.kept.toLocaleString(),
    why: why.join(', '),
    defaultValue_one: '{{formatted}} song stays: {{why}}.',
    defaultValue_other: '{{formatted}} songs stay: {{why}}.',
  });
}

/** what the toast adds after the playlist's own words */
export function filesText(files: FilesDeleted | undefined): string {
  if (!files) return '';
  if (files.running)
    return i18nT('common.playlists.filesStillDeleting', {
      defaultValue: "The files are still being deleted. You'll hear when that's done.",
    });
  const failed = files.failed
    ? i18nT('common.playlists.filesCouldNotDelete', {
        count: files.failed,
        formatted: files.failed.toLocaleString(),
        defaultValue_one: "{{formatted}} song couldn't be deleted.",
        defaultValue_other: "{{formatted}} songs couldn't be deleted.",
      })
    : '';
  if (!files.deleted)
    return (
      failed ||
      i18nT('common.playlists.filesStayed', {
        defaultValue: 'The files stayed: something else wants them now.',
      })
    );
  return failed
    ? i18nT('common.playlists.filesDeletedWithFailed', {
        count: files.deleted,
        formatted: files.deleted.toLocaleString(),
        bytes: formatBytes(files.bytes),
        failed,
        defaultValue_one: '{{formatted}} song deleted too, {{bytes}}. {{failed}}',
        defaultValue_other: '{{formatted}} songs deleted too, {{bytes}}. {{failed}}',
      })
    : i18nT('common.playlists.filesDeleted', {
        count: files.deleted,
        formatted: files.deleted.toLocaleString(),
        bytes: formatBytes(files.bytes),
        defaultValue_one: '{{formatted}} song deleted too, {{bytes}}.',
        defaultValue_other: '{{formatted}} songs deleted too, {{bytes}}.',
      });
}

/** what could go with these playlists; null while asking, and when it can't
 *  be said the playlist can still be deleted on its own */
export function useFilesPreview(ids: readonly number[], ask: boolean): FilesPreview | null {
  const [preview, setPreview] = useState<FilesPreview | null>(null);
  const key = ids.join(',');
  useEffect(() => {
    if (!ask || !key) return;
    let live = true;
    let timer: number | undefined;
    const look = async () => {
      try {
        const res = await fetch('/api/mirrored-playlists/delete-preview', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ids: key.split(',').map(Number) }),
        });
        const got = (await res.json()) as FilesPreview;
        if (!live || !res.ok || !got.allowed) return;
        setPreview(got);
        if (got.checking) timer = window.setTimeout(() => void look(), 1500);
      } catch {
        // offline or an older server: just the playlist, as before
      }
    };
    void look();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [ask, key]);
  return preview;
}

export function FilesToo({
  preview,
  on,
  onChange,
  disabled,
  many,
}: {
  preview: FilesPreview | null;
  on: boolean;
  onChange: (on: boolean) => void;
  disabled?: boolean;
  /** several playlists are going */
  many?: boolean;
}) {
  const { t } = useTranslation();
  if (!preview) return null;
  if (preview.checking)
    return (
      <p className={styles.note} role="status">
        {t('common.playlists.lookingForFiles', {
          defaultValue: 'Looking for files nothing else needs…',
        })}
      </p>
    );
  const stays = staysText(preview);
  if (!preview.songs) return stays ? <p className={styles.note}>{stays}</p> : null;
  const label =
    preview.songs === 1
      ? many
        ? t('common.playlists.deleteSongThey', {
            defaultValue: 'Also delete the song they downloaded',
          })
        : t('common.playlists.deleteSongIt', {
            defaultValue: 'Also delete the song it downloaded',
          })
      : many
        ? t('common.playlists.deleteSongsThey', {
            count: preview.songs,
            formatted: preview.songs.toLocaleString(),
            defaultValue: 'Also delete the {{formatted}} songs they downloaded',
          })
        : t('common.playlists.deleteSongsIt', {
            count: preview.songs,
            formatted: preview.songs.toLocaleString(),
            defaultValue: 'Also delete the {{formatted}} songs it downloaded',
          });
  return (
    <div className={styles.files}>
      <label className={styles.choice}>
        <input
          type="checkbox"
          checked={on}
          disabled={disabled}
          onChange={(e) => onChange(e.target.checked)}
          data-nav
        />
        <span className={styles.words}>
          <span className={styles.what}>{label}</span>
          <span className={styles.detail}>
            {t('common.playlists.deleteDetail', {
              defaultValue:
                "{{bytes}}. They go to the library's recycle bin first, where they can be put back.",
              bytes: formatBytes(preview.bytes),
            })}
          </span>
        </span>
      </label>
      {stays ? <p className={styles.note}>{stays}</p> : null}
    </div>
  );
}
