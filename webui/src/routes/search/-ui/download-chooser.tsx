import { Dialog } from '@base-ui/react/dialog';
import { useEffect, useState, type CSSProperties } from 'react';

import { DialogFrame } from '@/components/dialog';
import { t as i18nT, useTranslation } from '@/i18n';

import type { DownloadMode, DownloadTarget } from '../-basic.types';

import { artColors, formatSize, qualityLabel } from '../-basic.helpers';
import styles from './download-chooser.module.css';

const LAST_MODE_KEY = 'soulsync.basicSearch.downloadMode';

interface Option {
  mode: DownloadMode;
  title: string;
  text: string;
  tag?: string;
  icon: React.ReactNode;
}

function downloadOptions(): Option[] {
  return [
    {
      mode: 'plain',
      title: i18nT('search.downloadChooser.plainTitle', { defaultValue: 'Download as-is' }),
      text: i18nT('search.downloadChooser.plainText', {
        defaultValue:
          'Keeps the file exactly as shared: its own name, its own tags. Lands in your music library folder.',
      }),
      icon: (
        <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <path
            d="M10 3v9M6 8.5l4 4 4-4M4 16h12"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      ),
    },
    {
      mode: 'enriched',
      title: i18nT('search.downloadChooser.enrichedTitle', { defaultValue: 'Enriched download' }),
      text: i18nT('search.downloadChooser.enrichedText', {
        defaultValue:
          'Matches it to a release, then tags, adds cover art and files it into your library.',
      }),
      tag: i18nT('search.downloadChooser.recommended', { defaultValue: 'Recommended' }),
      icon: (
        <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <path
            d="M10 2.5 11.6 8.4 17.5 10l-5.9 1.6L10 17.5l-1.6-5.9L2.5 10l5.9-1.6z"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinejoin="round"
          />
        </svg>
      ),
    },
    {
      mode: 'manual',
      title: i18nT('search.common.tagItYourself', { defaultValue: 'Tag it yourself' }),
      text: i18nT('search.downloadChooser.manualText', {
        defaultValue:
          'For recordings no service knows, like bootlegs, live sets and mixtapes. You fill in the details.',
      }),
      icon: (
        <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <path
            d="M13.5 3.5 16.5 6.5 7 16H4v-3zM11.5 5.5l3 3"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      ),
    },
  ];
}

function lastMode(): DownloadMode {
  try {
    const stored = localStorage.getItem(LAST_MODE_KEY);
    if (stored === 'plain' || stored === 'enriched' || stored === 'manual') return stored;
  } catch {
    // private mode, blocked storage: fall through to the default
  }
  return 'enriched';
}

/** what the header says the target is */
function describe(target: DownloadTarget) {
  if (target.kind === 'album') {
    const { album } = target;
    const count = album.tracks?.length || album.track_count || 0;
    return {
      title:
        album.album_title || i18nT('search.common.unknownAlbum', { defaultValue: 'Unknown album' }),
      artist:
        album.artist || i18nT('search.common.unknownArtist', { defaultValue: 'Unknown artist' }),
      detail: i18nT('search.downloadChooser.trackCount', {
        count,
        defaultValue_one: '{{count}} track',
        defaultValue_other: '{{count}} tracks',
      }),
      quality: qualityLabel(album),
      size: formatSize(album.total_size),
      uploader: album.username,
      seed: `${album.artist ?? ''}${album.album_title ?? ''}`,
      files: count,
    };
  }
  const track = target.kind === 'track' ? target.track : target.album.tracks[target.trackIndex];
  const albumName = target.kind === 'albumTrack' ? target.album.album_title : (track?.album ?? '');
  return {
    title: track?.title || i18nT('search.common.unknownTitle', { defaultValue: 'Unknown title' }),
    artist:
      track?.artist ||
      (target.kind === 'albumTrack' ? target.album.artist : '') ||
      i18nT('search.common.unknownArtist', { defaultValue: 'Unknown artist' }),
    detail: albumName || '',
    quality: track ? qualityLabel(track) : '',
    size: formatSize(track?.size),
    uploader: track?.username || (target.kind === 'albumTrack' ? target.album.username : ''),
    seed: `${track?.artist ?? ''}${albumName || track?.title || ''}`,
    files: 1,
  };
}

/**
 * Pick how a result comes in. opens from any Download button.
 *
 * the last pick is remembered, so someone who always wants files as-is isn't
 * re-choosing every time. Enter or the primary button goes.
 */
export function DownloadChooser({
  target,
  onClose,
  onChoose,
}: {
  target: DownloadTarget | null;
  onClose: () => void;
  onChoose: (target: DownloadTarget, mode: DownloadMode) => void;
}) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<DownloadMode>(lastMode);
  const options = downloadOptions();

  // re-read on each open, another tab may have changed it
  useEffect(() => {
    if (target) setMode(lastMode());
  }, [target]);

  if (!target) return null;
  const info = describe(target);
  const [light, dark] = artColors(info.seed || '?');

  const go = () => {
    try {
      localStorage.setItem(LAST_MODE_KEY, mode);
    } catch {
      // not remembered, that's fine
    }
    onClose();
    onChoose(target, mode);
  };

  return (
    <DialogFrame open onOpenChange={(open) => !open && onClose()} className={styles.popup}>
      <div className={styles.head}>
        <div
          className={styles.art}
          aria-hidden="true"
          style={{ '--art-light': light, '--art-dark': dark } as CSSProperties}
        />
        <div className={styles.meta}>
          <Dialog.Title className={styles.title}>{info.title}</Dialog.Title>
          <div className={styles.sub}>
            {info.artist}
            {info.detail ? (
              <>
                <span className={styles.sep}>·</span>
                {info.detail}
              </>
            ) : null}
            {info.quality ? (
              <>
                <span className={styles.sep}>·</span>
                {info.quality}
              </>
            ) : null}
          </div>
        </div>
        <Dialog.Close
          className={styles.close}
          aria-label={t('search.common.close', { defaultValue: 'Close' })}
        >
          ×
        </Dialog.Close>
      </div>

      <div
        className={styles.body}
        role="radiogroup"
        aria-label={t('search.downloadChooser.chooseAria', {
          defaultValue: 'How should this come in?',
        })}
        onKeyDown={(event) => {
          if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            const index = options.findIndex((option) => option.mode === mode);
            const step = event.key === 'ArrowDown' ? 1 : -1;
            setMode(options[(index + step + options.length) % options.length].mode);
          }
        }}
      >
        {options.map((option) => (
          <button
            key={option.mode}
            type="button"
            role="radio"
            aria-checked={mode === option.mode}
            className={styles.option}
            data-mode={option.mode}
            onClick={() => setMode(option.mode)}
            onDoubleClick={go}
          >
            <span className={styles.icon}>{option.icon}</span>
            <span>
              <span className={styles.optionTitle}>
                {option.title}
                {option.tag ? <span className={styles.tag}>{option.tag}</span> : null}
              </span>
              <span className={styles.optionText}>{option.text}</span>
            </span>
            <span className={styles.radio} aria-hidden="true" />
          </button>
        ))}
      </div>

      <div className={styles.foot}>
        <span className={styles.note}>
          {info.files > 1
            ? `${t('search.common.filesCount', {
                defaultValue: '{{count}} files',
                count: info.files,
              })} · `
            : ''}
          {info.size}
          {info.uploader
            ? ` ${t('search.downloadChooser.fromUploader', {
                defaultValue: 'from {{uploader}}',
                uploader: info.uploader,
              })}`
            : ''}
        </span>
        <button type="button" className={styles.button} onClick={onClose}>
          {t('search.common.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button type="button" className={`${styles.button} ${styles.primary}`} onClick={go}>
          {mode === 'plain'
            ? t('search.common.download', { defaultValue: 'Download' })
            : t('search.downloadChooser.continue', { defaultValue: 'Continue' })}
        </button>
      </div>
    </DialogFrame>
  );
}
