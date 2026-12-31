import clsx from 'clsx';
import { useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import { AUDIO_ACCEPT, fileSize } from '../-library-v2.use-file';
import styles from './use-file-modal.module.css';

/** The file picked from this computer, and how far it is on its way. */
export interface OwnFile {
  file: File;
  /** 0 to 1; 1 is with the server */
  sent: number;
  error: string;
}

/** "This computer": choose or drop one file, watch it go up, listen to it. */
export function ComputerPane({
  own,
  over,
  busy,
  onChoose,
}: {
  own: OwnFile | null;
  /** a file is being dragged over the window */
  over: boolean;
  busy: boolean;
  onChoose: (file: File) => void;
}) {
  const { t } = useTranslation();
  const input = useRef<HTMLInputElement>(null);
  const percent = own ? Math.round(own.sent * 100) : 0;
  return (
    <div
      className={clsx(styles.drop, own && styles.dropHeld, over && styles.dropOver)}
      data-testid="use-file-computer"
    >
      <input
        ref={input}
        type="file"
        accept={AUDIO_ACCEPT}
        hidden
        data-testid="use-file-input"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = '';
          if (file) onChoose(file);
        }}
      />
      {own ? (
        <div className={styles.own}>
          <Listen key={`${own.file.name}:${own.file.lastModified}`} file={own.file} />
          <span className={styles.rowMain}>
            <span className={styles.rowTitle} title={own.file.name}>
              {own.file.name}
            </span>
            <span className={styles.rowMeta}>
              {own.error
                ? t('library.useFileModal.notSent', { defaultValue: 'Not sent' })
                : own.sent < 1
                  ? t('library.useFileModal.sending', {
                      defaultValue: 'Sending to SoulSync, {{percent}}%',
                      percent,
                    })
                  : t('library.useFileModal.sent', { defaultValue: 'With SoulSync' })}
              {` · ${fileSize(own.file.size)}`}
            </span>
          </span>
          <button
            type="button"
            className="btn btn--sm btn--secondary"
            disabled={busy}
            onClick={() => input.current?.click()}
          >
            {t('library.useFileModal.chooseAnother', { defaultValue: 'Choose another' })}
          </button>
          {!own.error && own.sent < 1 ? (
            <progress
              className={styles.progress}
              max={100}
              value={percent}
              aria-label={t('library.useFileModal.sendingAria', {
                defaultValue: 'Sending the file',
              })}
            />
          ) : null}
        </div>
      ) : (
        <>
          <div className={styles.dropWords}>
            {over
              ? t('library.useFileModal.dropNow', { defaultValue: 'Let go to use this file' })
              : t('library.useFileModal.dropHere', {
                  defaultValue: "Drop the song's file anywhere in this window, or",
                })}
          </div>
          <button
            type="button"
            className="btn btn--sm btn--secondary"
            disabled={busy}
            onClick={() => input.current?.click()}
          >
            {t('library.useFileModal.chooseFile', { defaultValue: 'Choose a file' })}
          </button>
          <div className={styles.note}>
            {t('library.useFileModal.dropFormats', {
              defaultValue: 'FLAC, MP3, M4A, Ogg, Opus, WAV and more, up to 1 GB.',
            })}
          </div>
        </>
      )}
    </div>
  );
}

/** Hear the file before it goes anywhere. It plays from this computer. */
function Listen({ file }: { file: File }) {
  const { t } = useTranslation();
  const audio = useRef<HTMLAudioElement>(null);
  const [url, setUrl] = useState('');
  const [on, setOn] = useState(false);
  const [mute, setMute] = useState(false);

  useEffect(() => {
    const made = URL.createObjectURL(file);
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [file]);

  const label = mute
    ? t('library.useFileModal.cantListen', { defaultValue: "This browser can't play this format" })
    : on
      ? t('library.useFileModal.stopListening', { defaultValue: 'Stop' })
      : t('library.useFileModal.listen', { defaultValue: 'Listen to this file' });
  return (
    <>
      <audio
        ref={audio}
        src={url || undefined}
        preload="none"
        onPlay={() => setOn(true)}
        onPause={() => setOn(false)}
        onEnded={() => setOn(false)}
        onError={() => {
          setOn(false);
          setMute(true);
        }}
      />
      <button
        type="button"
        className={styles.listen}
        aria-label={label}
        title={label}
        disabled={mute}
        onClick={() => {
          const el = audio.current;
          if (!el) return;
          if (on) {
            el.pause();
            return;
          }
          // one thing at a time: the song in the player makes room
          window.pauseLibraryPlayback?.();
          void el.play().catch(() => setOn(false));
        }}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          {on ? <path d="M7 6h4v12H7zM13 6h4v12h-4z" /> : <path d="M8 5.5v13l11-6.5z" />}
        </svg>
      </button>
    </>
  );
}
