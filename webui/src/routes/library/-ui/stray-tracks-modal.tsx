import { useEffect, useState } from 'react';

import { apiClient, readJson } from '@/app/api-client';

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
        if (live) setError("Couldn't read the tracklist. Try again in a moment.");
      }
    })();
    return () => {
      live = false;
    };
  }, [url]);

  const remove = async () => {
    setBusy(true);
    try {
      const answer = await readJson<StrayAnswer>(
        apiClient.post(url, { json: { track_ids: [...picked] } }),
      );
      if (!answer.success) {
        setError(answer.error || 'Nothing was removed.');
        return;
      }
      const n = answer.removed ?? 0;
      window.showToast?.(`Removed ${n} leftover song${n === 1 ? '' : 's'}`, 'success');
      onRemoved();
      onClose();
    } catch {
      setError('That did not go through. Try again in a moment.');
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
        {tracks?.length ? 'Cancel' : 'Close'}
      </button>
      {tracks?.length ? (
        <button
          type="button"
          className={styles.btnPrimary}
          data-requires-write=""
          disabled={busy || picked.size === 0}
          onClick={() => void remove()}
        >
          Remove {picked.size} song{picked.size === 1 ? '' : 's'}
        </button>
      ) : null}
    </div>
  );

  return (
    <LibraryToolDialog
      title="Clean up the tracklist"
      description={`Songs ${albumTitle} holds that its release doesn't, left from earlier matches. A song with a file, or one you hearted, is never one of them.`}
      footer={footer}
      onClose={onClose}
      fitContent
    >
      {error ? <div className={styles.searchError}>{error}</div> : null}
      {tracks === null && !error ? <div className={styles.inlineLoading}>Checking…</div> : null}
      {tracks?.length === 0 ? (
        <div className={styles.inlineLoading}>
          Nothing to clean up: every song here is in the release.
        </div>
      ) : null}
      {tracks?.length ? (
        <ul aria-label="Leftover songs">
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
