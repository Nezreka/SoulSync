/**
 * a playlist as a list lidarr can follow (core/playlists/lidarr_feed.py).
 *
 * there is no link until one is made here. lidarr's "Custom List" reads it
 * every few hours and adds the artists on it. musicbrainz is asked about new
 * artists one a second, so the counts fill in while the sheet is open.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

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

export interface LidarrFeedSheetProps {
  playlistId: number;
  name: string;
  onClose: () => void;
}

export function LidarrFeedSheet({ playlistId, name, onClose }: LidarrFeedSheetProps) {
  const { t } = useTranslation();
  const [data, setData] = useState<LidarrFeed | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState<'yes' | 'no' | null>(null);
  const link = useRef<HTMLInputElement>(null);

  const run = useCallback(
    async (change: () => Promise<LidarrFeed>) => {
      setBusy(true);
      setError(null);
      setCopied(null);
      try {
        setData(await change());
      } catch (err) {
        setError(
          err instanceof Error
            ? err.message
            : t('sync.import.lidarrDidNotWork', { defaultValue: 'That did not work' }),
        );
      } finally {
        setBusy(false);
      }
    },
    [t],
  );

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
        t('sync.import.lidarrNewLinkTitle', { defaultValue: 'Make a new link?' }),
        t('sync.import.lidarrNewLinkBody', {
          defaultValue: 'The old one stops working, so put the new one in Lidarr.',
        }),
        t('sync.import.lidarrNewLinkConfirm', { defaultValue: 'New link' }),
      )
    )
      void run(() => saveLidarrFeed(playlistId, { new_link: true }));
  };

  const turnOff = async () => {
    if (
      await sure(
        t('sync.import.lidarrTurnOffTitle', { defaultValue: 'Turn this list off?' }),
        t('sync.import.lidarrTurnOffBody', {
          defaultValue: 'The link stops working. Lidarr keeps what it has.',
        }),
        t('sync.import.lidarrTurnOffConfirm', { defaultValue: 'Turn off' }),
      )
    )
      void run(() => removeLidarrFeed(playlistId));
  };

  return (
    <>
      <button
        type="button"
        className={styles.scrim}
        aria-label={t('sync.import.lidarrCloseSheet', {
          defaultValue: 'Close the Lidarr list',
        })}
        tabIndex={-1}
        onClick={onClose}
      />
      <div
        className={styles.sheet}
        role="dialog"
        aria-modal="true"
        aria-label={t('sync.import.lidarrListAria', {
          defaultValue: 'Lidarr list of {{name}}',
          name,
        })}
      >
        <div className={styles.sheetHead}>
          <div>
            <h2 className={styles.sheetTitle}>
              {t('sync.import.lidarrListTitle', { defaultValue: 'Lidarr list' })}
            </h2>
            <p className={styles.sheetSub}>{name}</p>
          </div>
          <button type="button" className={styles.done} onClick={onClose}>
            {t('sync.import.done', { defaultValue: 'Done' })}
          </button>
        </div>

        {error ? (
          <p className={own.error} role="alert">
            {error}
          </p>
        ) : null}
        {!data && !error ? (
          <p className={own.note}>
            {t('sync.import.loadingEllipsis', { defaultValue: 'Loading…' })}
          </p>
        ) : null}

        {data && !data.on ? (
          <>
            <div className={styles.group}>
              <div className={styles.row}>
                <span className={styles.rowText}>
                  <span className={styles.rowTitle}>
                    {t('sync.import.lidarrFollowTitle', {
                      defaultValue: 'Let Lidarr follow this playlist',
                    })}
                  </span>
                  <span className={`${styles.rowDesc} ${own.block}`}>
                    {t('sync.import.lidarrFollowDesc', {
                      defaultValue: "It adds the artists of the songs you don't have.",
                    })}
                  </span>
                </span>
                <button
                  type="button"
                  className={styles.link}
                  disabled={busy}
                  onClick={() => void run(() => saveLidarrFeed(playlistId, {}))}
                >
                  {t('sync.import.lidarrMakeLink', { defaultValue: 'Make a link' })}
                </button>
              </div>
            </div>
            <p className={own.note}>
              {t('sync.import.lidarrWorksByArtist', {
                defaultValue:
                  "Lidarr works by artist, so it gets artists and not single songs. How much of each it downloads is up to the list's settings in Lidarr.",
              })}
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
                  aria-label={t('sync.import.lidarrLinkAria', {
                    defaultValue: 'Link for Lidarr',
                  })}
                  value={url}
                  onFocus={(e) => e.target.select()}
                />
                <button type="button" className={styles.link} onClick={() => void copy()}>
                  {copied === 'yes'
                    ? t('sync.import.copied', { defaultValue: 'Copied' })
                    : t('sync.import.copy', { defaultValue: 'Copy' })}
                </button>
              </div>
              <div className={styles.row}>
                <span className={styles.rowTitle}>
                  {t('sync.import.lidarrArtistsOf', { defaultValue: 'Artists of' })}
                </span>
                <select
                  className={styles.field}
                  aria-label={t('sync.import.lidarrWhoseArtists', {
                    defaultValue: 'Whose artists',
                  })}
                  value={data.songs}
                  disabled={busy}
                  onChange={(e) =>
                    void run(() =>
                      saveLidarrFeed(playlistId, { songs: e.target.value as 'missing' | 'all' }),
                    )
                  }
                >
                  <option value="missing">
                    {t('sync.import.lidarrSongsYouDontHave', {
                      defaultValue: "Songs you don't have",
                    })}
                  </option>
                  <option value="all">
                    {t('sync.import.lidarrEverySong', { defaultValue: 'Every song' })}
                  </option>
                </select>
              </div>
              <div className={styles.row}>
                <span className={styles.rowText} role="status">
                  <span className={styles.rowTitle}>
                    {t('sync.import.lidarrArtistsOnItNow', {
                      count: data.artists,
                      defaultValue_one: '{{formatted}} artist on it now',
                      defaultValue_other: '{{formatted}} artists on it now',
                      formatted: data.artists.toLocaleString(),
                    })}
                  </span>
                  <span className={`${styles.rowDesc} ${own.block}`}>
                    {data.waiting
                      ? `${t('sync.import.lidarrLookingUpMore', {
                          count: data.waiting,
                          defaultValue: 'Looking up {{formatted}} more.',
                          hasCount: true,
                          formatted: data.waiting.toLocaleString(),
                        })} `
                      : ''}
                    {data.read_at
                      ? t('sync.import.lidarrLastRead', {
                          defaultValue: 'Last read {{when}}.',
                          when: timeAgo(data.read_at, Date.now()),
                        })
                      : t('sync.import.lidarrNobodyRead', {
                          defaultValue: 'Nobody has read it yet.',
                        })}
                  </span>
                </span>
              </div>
            </div>
            {copied === 'no' ? (
              <p className={own.note}>
                {t('sync.import.lidarrCopyBlocked', {
                  defaultValue:
                    'Your browser blocked copying. The link is selected, copy it from there.',
                })}
              </p>
            ) : null}
            {data.unknown.length ? (
              <p className={own.note}>
                {t('sync.import.lidarrUnknownArtists', {
                  defaultValue:
                    'Not on it, because MusicBrainz has nobody or several people by that name: {{names}}.',
                  names:
                    data.unknown.slice(0, 12).join(', ') +
                    (data.unknown.length > 12
                      ? t('sync.import.andMoreSuffix', {
                          count: data.unknown.length - 12,
                          defaultValue: ' and {{count}} more',
                          hasCount: true,
                        })
                      : ''),
                })}
              </p>
            ) : null}
            <p className={own.note}>
              {t('sync.import.lidarrSetupNote', {
                defaultValue:
                  'In Lidarr: Settings, Import Lists, add a Custom List and paste this as its List URL. Lidarr reads it every six hours and has to be able to reach this address. Anyone with the link can see the artists on it.',
              })}
            </p>
            <div className={own.footer}>
              <button
                type="button"
                className={`${styles.link} ${styles.linkQuiet}`}
                disabled={busy}
                onClick={() => void swap()}
              >
                {t('sync.import.lidarrNewLinkConfirm', { defaultValue: 'New link' })}
              </button>
              <button
                type="button"
                className={`${styles.link} ${styles.linkDanger}`}
                disabled={busy}
                onClick={() => void turnOff()}
              >
                {t('sync.import.lidarrTurnOffConfirm', { defaultValue: 'Turn off' })}
              </button>
            </div>
          </>
        ) : null}
      </div>
    </>
  );
}
