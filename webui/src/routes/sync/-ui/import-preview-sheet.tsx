/**
 * What's in a playlist before you bring it in (#1934). The source card opens
 * this instead of importing on any click: the songs, then Import or keep your
 * own copy. Any song can be heard first. Nothing is saved until one of those
 * is pressed.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import { useAccessibleModal } from '@/components/dialog';
import { t as i18nT, useTranslation } from '@/i18n';

import { formatDuration } from '../-sync.core';
import styles from './import-preview-sheet.module.css';
import { PlaylistArt } from './playlist-art';
import { useSongPreview } from './use-song-preview';

export interface PreviewTrack {
  name: string;
  artist: string;
  album: string;
  durationMs: number | null;
}

function untitled(): string {
  return i18nT('sync.import.untitled', { defaultValue: 'Untitled' });
}

/** one row from whatever shape a source's tracks come in */
export function previewTrack(raw: unknown): PreviewTrack {
  const t = (raw ?? {}) as Record<string, unknown>;
  const text = (v: unknown) => (typeof v === 'string' ? v : '');
  const named = (v: unknown) =>
    typeof v === 'string' ? v : text((v as { name?: unknown } | null)?.name);
  const artists = Array.isArray(t.artists)
    ? t.artists.map(named).filter(Boolean).join(', ')
    : text(t.artists);
  const duration = Number(t.duration_ms);
  return {
    name: text(t.track_name) || text(t.name) || text(t.title) || untitled(),
    artist: text(t.artist_name) || artists || text(t.artist),
    album: text(t.album_name) || named(t.album),
    durationMs: Number.isFinite(duration) && duration > 0 ? duration : null,
  };
}

export interface ImportPreviewSheetProps {
  name: string;
  meta: string;
  artUrl?: string | null;
  glyph?: string;
  load: () => Promise<PreviewTrack[]>;
  onImport: () => void;
  onCopy?: () => void;
  /** the tab's switch says My Playlists (#2921): that button is the main one */
  preferCopy?: boolean;
  onClose: () => void;
}

/** its number, and a play button in its place when you point at the row */
function PlayCell({
  index,
  track,
  heard,
}: {
  index: number;
  track: PreviewTrack;
  heard: ReturnType<typeof useSongPreview>;
}) {
  const { t } = useTranslation();
  // nothing to look it up by
  if (!track.artist || track.name === untitled())
    return <span className={styles.num}>{index + 1}</span>;
  const finding = heard.finding === index;
  const sounding = heard.on === index && heard.playing;
  const label = sounding
    ? t('sync.import.pauseTrack', { defaultValue: 'Pause {{title}}', title: track.name })
    : t('sync.import.playTrack', { defaultValue: 'Play {{title}}', title: track.name });
  return (
    <span className={styles.num}>
      <span className={styles.numText} aria-hidden="true">
        {index + 1}
      </span>
      <button
        type="button"
        className={styles.play}
        data-own-size
        data-busy={finding || undefined}
        disabled={heard.finding !== null}
        aria-busy={finding || undefined}
        aria-label={label}
        title={finding ? t('sync.import.lookingForIt', { defaultValue: 'Looking for it…' }) : label}
        onClick={() => void heard.press(index, track)}
      >
        {finding ? (
          <span className={styles.spinner} aria-hidden="true" />
        ) : (
          <svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true">
            <path d={sounding ? 'M7 5h3.5v14H7zM13.5 5H17v14h-3.5z' : 'M8 5v14l11-7z'} />
          </svg>
        )}
      </button>
    </span>
  );
}

export function ImportPreviewSheet({
  name,
  meta,
  artUrl,
  glyph,
  load,
  onImport,
  onCopy,
  preferCopy = false,
  onClose,
}: ImportPreviewSheetProps) {
  const { t } = useTranslation();
  const [tracks, setTracks] = useState<PreviewTrack[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const close = useCallback(() => onClose(), [onClose]);
  const { ref, onBackdropClick } = useAccessibleModal<HTMLDivElement>(close);
  const heard = useSongPreview();

  // once per opening: the card hands a fresh loader on every render
  const loadRef = useRef(load);
  useEffect(() => {
    let alive = true;
    loadRef
      .current()
      .then((rows) => alive && setTracks(rows))
      .catch((err: unknown) => {
        if (alive)
          setError(
            err instanceof Error
              ? err.message
              : i18nT('sync.import.couldntLoadSongs', {
                  defaultValue: "Couldn't load the songs",
                }),
          );
      });
    return () => {
      alive = false;
    };
  }, []);

  return createPortal(
    // a portal's events still bubble to the card that opened it, which would
    // open it again: they stop here
    <div
      className={styles.overlay}
      onClick={(e) => {
        e.stopPropagation();
        onBackdropClick(e);
      }}
      onKeyDown={(e) => e.stopPropagation()}
    >
      <div
        ref={ref}
        className={styles.sheet}
        role="dialog"
        aria-modal="true"
        aria-labelledby="import-preview-title"
      >
        <header className={styles.head}>
          <span className={styles.art}>
            <PlaylistArt url={artUrl} glyph={glyph ?? '🎵'} />
          </span>
          <div className={styles.titles}>
            <h3 id="import-preview-title">{name}</h3>
            <p>
              {tracks
                ? t('sync.import.songCount', {
                    count: tracks.length,
                    defaultValue_one: '{{count}} song',
                    defaultValue_other: '{{count}} songs',
                  })
                : meta}
            </p>
          </div>
          <button
            type="button"
            className={styles.close}
            aria-label={t('sync.import.close', { defaultValue: 'Close' })}
            onClick={close}
          >
            &times;
          </button>
        </header>

        <div className={styles.body} aria-busy={tracks === null && !error ? true : undefined}>
          {error ? (
            <p className={styles.state}>{error}</p>
          ) : tracks === null ? (
            <p className={styles.state}>
              <span className={styles.spinner} aria-hidden="true" />
              {t('sync.import.loadingSongs', { defaultValue: 'Loading the songs…' })}
            </p>
          ) : tracks.length === 0 ? (
            <p className={styles.state}>
              {t('sync.import.playlistEmpty', { defaultValue: 'This playlist is empty.' })}
            </p>
          ) : (
            <ol className={styles.list}>
              {tracks.map((track, i) => (
                <li key={i} className={styles.row} data-on={heard.on === i || undefined}>
                  <PlayCell index={i} track={track} heard={heard} />
                  <span className={styles.track}>
                    <span className={styles.trackName}>{track.name}</span>
                    <span className={styles.trackSub}>
                      {[track.artist, track.album].filter(Boolean).join(' · ')}
                    </span>
                  </span>
                  <span className={styles.time}>
                    {track.durationMs ? formatDuration(track.durationMs) : ''}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </div>

        <footer className={styles.foot}>
          {onCopy ? (
            <button
              type="button"
              className={preferCopy ? styles.primary : styles.secondary}
              title={t('sync.import.ownCopyTitle', {
                defaultValue:
                  "Your own copy in My Playlists. It won't refresh from the source, so it's yours to edit.",
              })}
              onClick={() => {
                onCopy();
                onClose();
              }}
            >
              {t('sync.import.addToMyPlaylistsBtn', { defaultValue: 'Add to My Playlists' })}
            </button>
          ) : null}
          <button
            type="button"
            className={onCopy && preferCopy ? styles.secondary : styles.primary}
            title={t('sync.import.mirroredTitle', {
              defaultValue: 'Under Mirrored. It follows its source.',
            })}
            onClick={() => {
              onImport();
              onClose();
            }}
          >
            {onCopy
              ? t('sync.import.importAsMirror', { defaultValue: 'Import as a mirror' })
              : t('sync.import.import', { defaultValue: 'Import' })}
          </button>
        </footer>
      </div>
    </div>,
    document.body,
  );
}
