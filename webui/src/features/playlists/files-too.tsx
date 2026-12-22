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
const STAYS: [string, string][] = [
  ['other_playlist', 'in another playlist'],
  ['liked', 'liked or rated'],
  ['library', 'also added another way'],
  ['busy', 'on a wishlist or downloading'],
  ['unsure', 'maybe not from this playlist'],
];

const songs = (n: number) => `${n.toLocaleString()} ${n === 1 ? 'song' : 'songs'}`;

export function staysText(preview: FilesPreview): string {
  if (!preview.kept) return '';
  if (preview.reasons.likes_unknown)
    return "Your media server couldn't say which songs people like, so the files stay.";
  const why = STAYS.filter(([key]) => preview.reasons[key]).map(
    ([key, text]) => `${preview.reasons[key].toLocaleString()} ${text}`,
  );
  return `${songs(preview.kept)} ${preview.kept === 1 ? 'stays' : 'stay'}: ${why.join(', ')}.`;
}

/** what the toast adds after the playlist's own words */
export function filesText(files: FilesDeleted | undefined): string {
  if (!files) return '';
  if (files.running) return "The files are still being deleted. You'll hear when that's done.";
  const failed = files.failed ? ` ${songs(files.failed)} couldn't be deleted.` : '';
  if (!files.deleted) return failed.trim() || 'The files stayed: something else wants them now.';
  return `${songs(files.deleted)} deleted too, ${formatBytes(files.bytes)}.${failed}`;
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
  if (!preview) return null;
  if (preview.checking)
    return (
      <p className={styles.note} role="status">
        Looking for files nothing else needs…
      </p>
    );
  const stays = staysText(preview);
  if (!preview.songs) return stays ? <p className={styles.note}>{stays}</p> : null;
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
          <span className={styles.what}>
            {preview.songs === 1
              ? `Also delete the song ${many ? 'they' : 'it'} downloaded`
              : `Also delete the ${songs(preview.songs)} ${many ? 'they' : 'it'} downloaded`}
          </span>
          <span className={styles.detail}>
            {formatBytes(preview.bytes)}. They go to the library&apos;s recycle bin first, where
            they can be put back.
          </span>
        </span>
      </label>
      {stays ? <p className={styles.note}>{stays}</p> : null}
    </div>
  );
}
