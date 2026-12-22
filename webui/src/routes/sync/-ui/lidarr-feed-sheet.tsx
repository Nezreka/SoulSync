/**
 * a playlist as a list lidarr can follow (core/playlists/lidarr_feed.py).
 *
 * there is no link until one is made here. lidarr's "Custom List" reads it
 * every few hours and adds the artists on it. musicbrainz is asked about new
 * artists one a second, so the counts fill in while the sheet is open.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { timeAgo } from '../-sync.mirrored';
import {
  fetchLidarrFeed,
  removeLidarrFeed,
  saveLidarrFeed,
  type LidarrFeed,
} from '../../../features/playlists/user-playlists';
import styles from './playlists.module.css';
import own from './share-sheet.module.css';

const LOOKING_EVERY_MS = 5000;

function people(n: number): string {
  return `${n.toLocaleString()} artist${n === 1 ? '' : 's'}`;
}

export interface LidarrFeedSheetProps {
  playlistId: number;
  name: string;
  onClose: () => void;
}

export function LidarrFeedSheet({ playlistId, name, onClose }: LidarrFeedSheetProps) {
  const [data, setData] = useState<LidarrFeed | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState<'yes' | 'no' | null>(null);
  const link = useRef<HTMLInputElement>(null);

  const run = useCallback(async (change: () => Promise<LidarrFeed>) => {
    setBusy(true);
    setError(null);
    setCopied(null);
    try {
      setData(await change());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'That did not work');
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    void run(() => fetchLidarrFeed(playlistId));
  }, [playlistId, run]);

  const waiting = data?.on ? data.waiting : 0;
  useEffect(() => {
    if (!waiting) return undefined;
    const timer = setInterval(() => {
      fetchLidarrFeed(playlistId)
        .then(setData)
        .catch(() => {
          /* the last counts stay, the next one tries again */
        });
    }, LOOKING_EVERY_MS);
    return () => clearInterval(timer);
  }, [playlistId, waiting]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  const url = data?.on ? window.location.origin + data.path : '';

  const copy = async () => {
    link.current?.select();
    let ok = false;
    try {
      // there's no clipboard on a plain http address
      if (navigator.clipboard) {
        await navigator.clipboard.writeText(url);
        ok = true;
      } else ok = document.execCommand('copy');
    } catch {
      ok = false;
    }
    setCopied(ok ? 'yes' : 'no');
  };

  const sure = async (title: string, message: string, confirmText: string) =>
    window.showConfirmDialog
      ? window.showConfirmDialog({ title, message, confirmText, destructive: true })
      : window.confirm(title);

  const swap = async () => {
    if (
      await sure(
        'Make a new link?',
        'The old one stops working, so put the new one in Lidarr.',
        'New link',
      )
    )
      void run(() => saveLidarrFeed(playlistId, { new_link: true }));
  };

  const turnOff = async () => {
    if (
      await sure(
        'Turn this list off?',
        'The link stops working. Lidarr keeps what it has.',
        'Turn off',
      )
    )
      void run(() => removeLidarrFeed(playlistId));
  };

  return (
    <>
      <button
        type="button"
        className={styles.scrim}
        aria-label="Close the Lidarr list"
        tabIndex={-1}
        onClick={onClose}
      />
      <div
        className={styles.sheet}
        role="dialog"
        aria-modal="true"
        aria-label={`Lidarr list of ${name}`}
      >
        <div className={styles.sheetHead}>
          <div>
            <h2 className={styles.sheetTitle}>Lidarr list</h2>
            <p className={styles.sheetSub}>{name}</p>
          </div>
          <button type="button" className={styles.done} onClick={onClose}>
            Done
          </button>
        </div>

        {error ? (
          <p className={own.error} role="alert">
            {error}
          </p>
        ) : null}
        {!data && !error ? <p className={own.note}>Loading…</p> : null}

        {data && !data.on ? (
          <>
            <div className={styles.group}>
              <div className={styles.row}>
                <span className={styles.rowText}>
                  <span className={styles.rowTitle}>Let Lidarr follow this playlist</span>
                  <span className={`${styles.rowDesc} ${own.block}`}>
                    It adds the artists of the songs you don&apos;t have.
                  </span>
                </span>
                <button
                  type="button"
                  className={styles.link}
                  disabled={busy}
                  onClick={() => void run(() => saveLidarrFeed(playlistId, {}))}
                >
                  Make a link
                </button>
              </div>
            </div>
            <p className={own.note}>
              Lidarr works by artist, so it gets artists and not single songs. How much of each it
              downloads is up to the list&apos;s settings in Lidarr.
            </p>
          </>
        ) : null}

        {data?.on ? (
          <>
            <div className={styles.group}>
              <div className={styles.row}>
                <input
                  ref={link}
                  readOnly
                  className={`${styles.field} ${own.grow}`}
                  aria-label="Link for Lidarr"
                  value={url}
                  onFocus={(e) => e.target.select()}
                />
                <button type="button" className={styles.link} onClick={() => void copy()}>
                  {copied === 'yes' ? 'Copied' : 'Copy'}
                </button>
              </div>
              <div className={styles.row}>
                <span className={styles.rowTitle}>Artists of</span>
                <select
                  className={styles.field}
                  aria-label="Whose artists"
                  value={data.songs}
                  disabled={busy}
                  onChange={(e) =>
                    void run(() =>
                      saveLidarrFeed(playlistId, { songs: e.target.value as 'missing' | 'all' }),
                    )
                  }
                >
                  <option value="missing">Songs you don&apos;t have</option>
                  <option value="all">Every song</option>
                </select>
              </div>
              <div className={styles.row}>
                <span className={styles.rowText} role="status">
                  <span className={styles.rowTitle}>{people(data.artists)} on it now</span>
                  <span className={`${styles.rowDesc} ${own.block}`}>
                    {data.waiting ? `Looking up ${data.waiting.toLocaleString()} more. ` : ''}
                    {data.read_at
                      ? `Last read ${timeAgo(data.read_at, Date.now())}.`
                      : 'Nobody has read it yet.'}
                  </span>
                </span>
              </div>
            </div>
            {copied === 'no' ? (
              <p className={own.note}>
                Your browser blocked copying. The link is selected, copy it from there.
              </p>
            ) : null}
            {data.unknown.length ? (
              <p className={own.note}>
                Not on it, because MusicBrainz has nobody or several people by that name:{' '}
                {data.unknown.slice(0, 12).join(', ')}
                {data.unknown.length > 12 ? ` and ${data.unknown.length - 12} more` : ''}.
              </p>
            ) : null}
            <p className={own.note}>
              In Lidarr: Settings, Import Lists, add a Custom List and paste this as its List URL.
              Lidarr reads it every six hours and has to be able to reach this address. Anyone with
              the link can see the artists on it.
            </p>
            <div className={own.footer}>
              <button
                type="button"
                className={`${styles.link} ${styles.linkQuiet}`}
                disabled={busy}
                onClick={() => void swap()}
              >
                New link
              </button>
              <button
                type="button"
                className={`${styles.link} ${styles.linkDanger}`}
                disabled={busy}
                onClick={() => void turnOff()}
              >
                Turn off
              </button>
            </div>
          </>
        ) : null}
      </div>
    </>
  );
}
