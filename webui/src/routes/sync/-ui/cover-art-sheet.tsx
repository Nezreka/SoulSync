/**
 * "generate cover art" from a playlist's ⋯ menu. opens straight into making
 * one, shows it as a preview, and only "use this cover" puts it on the
 * playlist. try another rotates the art style. the free tier is one image
 * every 45s, so a refusal turns the button into a countdown instead of an
 * error you have to read.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import { useAccessibleModal } from '@/components/dialog';
import { useTranslation } from '@/i18n';

import {
  applyCoverArt,
  CoverArtError,
  type CoverArtPreview,
  type CoverArtStyle,
  discardCoverArtPreview,
  generateCoverArt,
  setCoverArtName,
  vibeLine,
} from '../../../features/playlists/cover-art';

export interface CoverArtSheetProps {
  playlistId: number;
  playlistName: string;
  onClose: () => void;
  /** the cover is on the playlist now: refetch the detail. */
  onApplied: () => void;
}

/** the server's message without its own "try again in Ns", the button counts down instead. */
export function withoutRetryHint(message: string): string {
  return message.replace(/\s*(?:Try again in \d+s|Повторите через \d+ с)\.?\s*$/i, '').trim();
}

export function CoverArtSheet({
  playlistId,
  playlistName,
  onClose,
  onApplied,
}: CoverArtSheetProps) {
  const { t } = useTranslation();
  const [preview, setPreview] = useState<CoverArtPreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [readyAt, setReadyAt] = useState<number | null>(null);
  // the playlist's name drawn on the cover. a ref too, so generate reads the
  // current choice without being rebuilt (that would re-run the first generate)
  const [showName, setShowName] = useState(true);
  const showNameRef = useRef(true);
  // made here from the album art (instant, no mark), or an ai image
  const [style, setStyle] = useState<CoverArtStyle>('local');
  const styleRef = useRef<CoverArtStyle>('local');
  const [renaming, setRenaming] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const attempt = useRef(0);
  const alive = useRef(true);
  // the apply owns the preview from here: closing mid-save must not throw it away
  const saving = useRef(false);
  const madePreview = useRef(false);

  const close = useCallback(() => {
    if (madePreview.current && !saving.current) void discardCoverArtPreview(playlistId);
    onClose();
  }, [onClose, playlistId]);
  const { ref, onBackdropClick } = useAccessibleModal<HTMLDivElement>(close);

  const generate = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await generateCoverArt(
        playlistId,
        attempt.current,
        showNameRef.current,
        styleRef.current,
      );
      if (!alive.current) return;
      madePreview.current = true;
      attempt.current += 1;
      setPreview(result);
      // keyed: no wait. free: the next one is 45s out, show that up front
      const at = Date.now();
      setNow(at);
      setReadyAt(result.keyed || styleRef.current === 'local' ? null : at + 46_000);
    } catch (err) {
      if (!alive.current) return;
      const wait = err instanceof CoverArtError ? err.retryAfter : null;
      setError(
        withoutRetryHint(
          err instanceof Error
            ? err.message
            : t('sync.playlist.couldNotMakeCover', { defaultValue: "Couldn't make a cover" }),
        ),
      );
      const at = Date.now();
      setNow(at);
      setReadyAt(wait ? at + wait * 1000 : null);
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [playlistId, t]);

  // once per open. strict mode runs effects twice, and a second free call
  // inside 45s would just come back refused
  const started = useRef(false);
  useEffect(() => {
    alive.current = true;
    if (!started.current) {
      started.current = true;
      void generate();
    }
    return () => {
      alive.current = false;
    };
  }, [generate]);

  // tick only while there's a countdown to show
  const waiting = readyAt !== null && readyAt > now;
  useEffect(() => {
    if (readyAt === null) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [readyAt]);
  const secondsLeft = waiting && readyAt !== null ? Math.ceil((readyAt - now) / 1000) : 0;

  const toggleName = async (next: boolean) => {
    showNameRef.current = next;
    setShowName(next);
    if (!preview) return;
    setRenaming(true);
    setError(null);
    try {
      const result = await setCoverArtName(playlistId, next);
      if (!alive.current) return;
      setPreview((current) => (current ? { ...current, ...result } : current));
    } catch (err) {
      if (!alive.current) return;
      showNameRef.current = !next;
      setShowName(!next);
      setError(
        err instanceof Error
          ? err.message
          : t('sync.playlist.couldNotChangeCover', { defaultValue: "Couldn't change the cover" }),
      );
    } finally {
      if (alive.current) setRenaming(false);
    }
  };

  const use = async () => {
    if (!preview || applying) return;
    saving.current = true;
    setApplying(true);
    setError(null);
    try {
      await applyCoverArt(playlistId);
      onApplied();
      onClose();
    } catch (err) {
      saving.current = false;
      setError(
        err instanceof Error
          ? err.message
          : t('sync.playlist.couldNotSaveCover', { defaultValue: "Couldn't save the cover" }),
      );
    } finally {
      if (alive.current) setApplying(false);
    }
  };

  const made =
    preview?.style === 'local'
      ? t('sync.playlist.coverOwnAlbumArt', { defaultValue: "the playlist's own album art" })
      : vibeLine(preview?.vibe);
  const busy = loading || applying || renaming;

  return createPortal(
    <div className="cover-art-overlay" onClick={onBackdropClick}>
      <div
        ref={ref}
        className="cover-art-sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby="cover-art-title"
      >
        <div className="cover-art-head">
          <div>
            <h3 id="cover-art-title">
              {t('sync.playlist.coverArt', { defaultValue: 'Cover art' })}
            </h3>
            <p className="cover-art-for">{playlistName}</p>
          </div>
          <button
            type="button"
            className="cover-art-close"
            aria-label={t('sync.playlist.close', { defaultValue: 'Close' })}
            onClick={close}
          >
            &times;
          </button>
        </div>

        <div className="cover-art-frame" aria-busy={loading || undefined}>
          {preview ? (
            <img
              className={`cover-art-img${loading ? ' cover-art-img--dim' : ''}`}
              src={preview.preview_url}
              alt={t('sync.playlist.generatedCoverPreview', {
                defaultValue: 'Generated cover preview',
              })}
            />
          ) : null}
          {loading ? (
            <div className="cover-art-status">
              <span className="cover-art-spin" aria-hidden="true" />
              <span>{t('sync.playlist.painting', { defaultValue: 'Painting…' })}</span>
            </div>
          ) : !preview && error ? (
            <div className="cover-art-status cover-art-status--error">{error}</div>
          ) : null}
        </div>

        <p className="cover-art-vibe">
          {preview && error ? (
            <span className="cover-art-inline-error">{error}</span>
          ) : preview ? (
            made ? (
              t('sync.playlist.madeFrom', { defaultValue: 'Made from {{made}}', made })
            ) : (
              t('sync.playlist.madeFromName', {
                defaultValue: "Made from the playlist's name",
              })
            )
          ) : loading ? (
            t('sync.playlist.readingPlaylist', {
              defaultValue: 'Reading the playlist for genres, mood and era',
            })
          ) : (
            ''
          )}
        </p>

        <div
          className="cover-art-styles"
          role="group"
          aria-label={t('sync.playlist.coverStyle', { defaultValue: 'Cover style' })}
        >
          {(
            [
              [
                'local',
                t('sync.playlist.styleFromAlbumArt', { defaultValue: 'From the album art' }),
              ],
              ['ai', t('sync.playlist.styleAiImage', { defaultValue: 'AI image' })],
            ] as const
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              aria-pressed={style === value}
              disabled={loading || applying}
              onClick={() => {
                if (style === value) return;
                styleRef.current = value;
                setStyle(value);
                attempt.current = 0;
                setReadyAt(null);
                void generate();
              }}
            >
              {label}
            </button>
          ))}
        </div>

        <label className="cover-art-name">
          <span>{t('sync.playlist.showNameOnCover', { defaultValue: 'Show name on cover' })}</span>
          <input
            type="checkbox"
            role="switch"
            checked={showName}
            disabled={loading || applying || renaming}
            onChange={(event) => void toggleName(event.target.checked)}
          />
        </label>

        <div className="cover-art-actions">
          <button
            type="button"
            className="cover-art-btn cover-art-btn--ghost"
            disabled={busy || waiting}
            onClick={() => void generate()}
          >
            {waiting
              ? preview
                ? t('sync.playlist.tryAnotherIn', {
                    defaultValue: 'Try another in {{seconds}}s',
                    seconds: secondsLeft,
                  })
                : t('sync.playlist.tryAgainIn', {
                    defaultValue: 'Try again in {{seconds}}s',
                    seconds: secondsLeft,
                  })
              : preview
                ? t('sync.playlist.tryAnother', { defaultValue: 'Try another' })
                : t('sync.playlist.tryAgain', { defaultValue: 'Try again' })}
          </button>
          <button
            type="button"
            className="cover-art-btn cover-art-btn--primary"
            disabled={!preview || busy}
            onClick={() => void use()}
          >
            {applying
              ? t('sync.playlist.saving', { defaultValue: 'Saving…' })
              : t('sync.playlist.useThisCover', { defaultValue: 'Use this cover' })}
          </button>
        </div>

        {preview && !preview.keyed && preview.style === 'ai' ? (
          <p className="cover-art-note">
            {t('sync.playlist.freeImageNote', {
              defaultValue:
                'Free images carry a small Pollinations mark and come one every 45 seconds. A key in Settings → Pollinations removes both.',
            })}
          </p>
        ) : null}
      </div>
    </div>,
    document.body,
  );
}
