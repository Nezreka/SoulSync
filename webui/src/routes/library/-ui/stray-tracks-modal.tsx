import { useEffect, useState } from 'react';

import { apiClient, readJson } from '@/app/api-client';
import { useTranslation } from '@/i18n';

import styles from './library-v2-page.module.css';
import { LibraryToolDialog } from './tool-dialog';

interface StrayTrack {
  id: number;
  title: string;
  track_number: number | null;
  disc_number: number;
}

interface StrayAnswer {
  success?: boolean;
  error?: string;
  tracks?: StrayTrack[];
  removed?: number;
}

/**
 * "Clean up the tracklist": the songs an album holds that its matched release
 * doesn't, left from earlier matches and downloads (a second track 1, a second
 * track 2). Listed first, all ticked; only the ticked ones go. A song with a
 * file or one you hearted is never listed (the server decides, and checks
 * again when it removes).
 */
export function StrayTracksModal({
  albumId,
  albumTitle,
  onClose,
  onRemoved,
}: {
  albumId: number;
  albumTitle: string;
  onClose: () => void;
  onRemoved: () => void;
}) {
  const { t } = useTranslation();
  const [tracks, setTracks] = useState<StrayTrack[] | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const url = `library/v2/albums/${albumId}/stray-tracks`;

  useEffect(() => {
    let live = true;
    void (async () => {
      try {
        const answer = await readJson<StrayAnswer>(apiClient.get(url));
        if (!live) return;
        const list = answer.tracks ?? [];
        setTracks(list);
        setPicked(new Set(list.map((t) => t.id)));
      } catch {
        if (live)
          setError(
            t('library.stray.readFailed', {
              defaultValue: "Couldn't read the tracklist. Try again in a moment.",
            }),
          );
      }
    })();
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url]);

  const remove = async () => {
    setBusy(true);
    try {
      const answer = await readJson<StrayAnswer>(
        apiClient.post(url, { json: { track_ids: [...picked] } }),
      );
      if (!answer.success) {
        setError(
          answer.error ||
            t('library.stray.nothingRemoved', { defaultValue: 'Nothing was removed.' }),
        );
        return;
      }
      const n = answer.removed ?? 0;
      window.showToast?.(
        t('library.stray.removedSongs', {
          count: n,
          defaultValue_one: 'Removed {{count}} leftover song',
          defaultValue_other: 'Removed {{count}} leftover songs',
        }),
        'success',
      );
      onRemoved();
      onClose();
    } catch {
      setError(
        t('library.stray.removeFailed', {
          defaultValue: 'That did not go through. Try again in a moment.',
        }),
      );
    } finally {
      setBusy(false);
    }
  };

  const toggle = (id: number) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const footer = (
    <div className={styles.modalActions}>
      <button type="button" className={styles.btnGhost} onClick={onClose}>
        {tracks?.length
          ? t('common.action.cancel', { defaultValue: 'Cancel' })
          : t('common.action.close', { defaultValue: 'Close' })}
      </button>
      {tracks?.length ? (
        <button
          type="button"
          className={styles.btnPrimary}
          data-requires-write=""
          disabled={busy || picked.size === 0}
          onClick={() => void remove()}
        >
          {t('library.stray.removeButton', {
            count: picked.size,
            defaultValue_one: 'Remove {{count}} song',
            defaultValue_other: 'Remove {{count}} songs',
          })}
        </button>
      ) : null}
    </div>
  );

  return (
    <LibraryToolDialog
      title={t('library.stray.title', { defaultValue: 'Clean up the tracklist' })}
      description={t('library.stray.description', {
        defaultValue:
          "Songs {{album}} holds that its release doesn't, left from earlier matches. A song with a file, or one you hearted, is never one of them.",
        album: albumTitle,
      })}
      footer={footer}
      onClose={onClose}
      fitContent
    >
      {error ? <div className={styles.searchError}>{error}</div> : null}
      {tracks === null && !error ? (
        <div className={styles.inlineLoading}>
          {t('library.stray.checking', { defaultValue: 'Checking…' })}
        </div>
      ) : null}
      {tracks?.length === 0 ? (
        <div className={styles.inlineLoading}>
          {t('library.stray.empty', {
            defaultValue: 'Nothing to clean up: every song here is in the release.',
          })}
        </div>
      ) : null}
      {tracks?.length ? (
        <ul aria-label={t('library.stray.leftoverAria', { defaultValue: 'Leftover songs' })}>
          {tracks.map((t) => (
            <li key={t.id}>
              <label>
                <input type="checkbox" checked={picked.has(t.id)} onChange={() => toggle(t.id)} />{' '}
                {t.disc_number > 1 ? `${t.disc_number}-` : ''}
                {t.track_number ?? '?'}. {t.title}
              </label>
            </li>
          ))}
        </ul>
      ) : null}
    </LibraryToolDialog>
  );
}
