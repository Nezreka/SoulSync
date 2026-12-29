/**
 * "generate cover art" from a playlist's ⋯ menu. opens straight into making
 * one, shows it as a preview, and only "use this cover" puts it on the
 * playlist. try another rotates the art style. the free tier is one image
 * every 45s, so a refusal turns the button into a countdown instead of an
 * error you have to read.
 */
import { createPortal } from 'react-dom';

import { useAccessibleModal } from '@/components/dialog';
import { useTranslation } from '@/i18n';

import {
  COVER_DESIGNS,
  type CoverLook,
  needsName,
  vibeLine,
} from '../../../features/playlists/cover-art';
import { useCoverArt } from '../../../features/playlists/use-cover-art';

export interface CoverArtSheetProps {
  playlistId: number;
  playlistName: string;
  onClose: () => void;
  /** the cover is on the playlist now: refetch the detail. */
  onApplied: () => void;
}

export function CoverArtSheet({
  playlistId,
  playlistName,
  onClose,
  onApplied,
}: CoverArtSheetProps) {
  const { t } = useTranslation();
  const cover = useCoverArt({ playlistId, onClose, onApplied });
  const { preview, loading, applying, error, waiting, secondsLeft, busy } = cover;
  const { ref, onBackdropClick } = useAccessibleModal<HTMLDivElement>(cover.close);

  const made =
    preview?.style === 'local'
      ? t('sync.playlist.coverOwnAlbumArt', { defaultValue: "the playlist's own album art" })
      : vibeLine(preview?.vibe);
  const looks: Record<CoverLook, string> = {
    collage: t('sync.playlist.lookCollage', { defaultValue: 'Collage' }),
    type: t('sync.playlist.lookType', { defaultValue: 'Big type' }),
    duotone: t('sync.playlist.lookDuotone', { defaultValue: 'Duotone' }),
    haze: t('sync.playlist.lookHaze', { defaultValue: 'Haze' }),
    poster: t('sync.playlist.lookPoster', { defaultValue: 'Poster' }),
    ai: t('sync.playlist.styleAiImage', { defaultValue: 'AI image' }),
  };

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
            onClick={cover.close}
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
          {([...COVER_DESIGNS, 'ai'] as const).map((look) => (
            <button
              key={look}
              type="button"
              aria-pressed={cover.look === look}
              disabled={loading || applying}
              onClick={() => cover.pick(look)}
            >
              {looks[look]}
            </button>
          ))}
        </div>

        <label className="cover-art-name">
          <span>{t('sync.playlist.showNameOnCover', { defaultValue: 'Show name on cover' })}</span>
          <input
            type="checkbox"
            role="switch"
            checked={cover.showName}
            disabled={busy || needsName(cover.look)}
            onChange={(event) => void cover.setName(event.target.checked)}
          />
        </label>

        <div className="cover-art-actions">
          <button
            type="button"
            className="cover-art-btn cover-art-btn--ghost"
            disabled={busy || waiting}
            onClick={() => void cover.another()}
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
            onClick={() => void cover.use()}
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
