import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { ArtApplyOutcome, ArtKind } from '../-library-v2.api';
import type { LibraryV2ArtCandidate } from '../-library-v2.types';

import {
  applyLibraryV2AlbumArt,
  applyLibraryV2ArtistArt,
  fetchLibraryV2AlbumArtOptions,
  fetchLibraryV2ArtistArtOptions,
  LIBRARY_V2_QUERY_KEY,
  releaseLibraryV2AlbumArt,
  releaseLibraryV2ArtistArt,
} from '../-library-v2.api';
import { fetchArtOriginal, revertArtToOriginal } from '../-library-v2.api';
import styles from './library-v2-page.module.css';
import { LibraryToolDialog } from './tool-dialog';

/** dd28-23: a timed-out apply is not a rejected apply. ky raises TimeoutError
 *  once its own budget runs out, but the request keeps running server-side and
 *  usually completes, so telling the user it "failed" is actively wrong. Name
 *  that case explicitly and point at the refresh the modal has already
 *  triggered. */
function applyErrorMessage(caught: unknown, subject: 'cover' | 'photo'): string {
  if (caught instanceof Error && caught.name === 'TimeoutError') {
    return subject === 'cover'
      ? i18nT('library.artPicker.slowApplyCover', {
          defaultValue:
            'The server is taking unusually long to apply this cover. It may still complete — reopen this dialog in a moment to check before retrying.',
        })
      : i18nT('library.artPicker.slowApplyPhoto', {
          defaultValue:
            'The server is taking unusually long to apply this photo. It may still complete — reopen this dialog in a moment to check before retrying.',
        });
  }
  if (caught instanceof Error) return caught.message;
  return subject === 'cover'
    ? i18nT('library.artPicker.applyFailedCover', { defaultValue: 'Failed to apply cover' })
    : i18nT('library.artPicker.applyFailedPhoto', { defaultValue: 'Failed to apply photo' });
}

/** What the pick reached, in words (3.6.1's picker said so). */
export function artAppliedMessage(outcome: ArtApplyOutcome, subject: 'cover' | 'photo'): string {
  const reached = [
    subject === 'cover'
      ? i18nT('library.artPicker.coverUpdated', { defaultValue: 'Cover updated in SoulSync' })
      : i18nT('library.artPicker.photoUpdated', { defaultValue: 'Photo updated in SoulSync' }),
  ];
  if (outcome.server_updated)
    reached.push(
      i18nT('library.artPicker.onMediaServer', { defaultValue: 'on your media server' }),
    );
  if (outcome.cover_written)
    reached.push(
      i18nT('library.artPicker.asCoverFile', {
        defaultValue: 'as cover.jpg in the album folder',
      }),
    );
  if (outcome.disk_written)
    reached.push(
      i18nT('library.artPicker.asArtistFile', {
        defaultValue: 'as artist.jpg in the artist folder',
      }),
    );
  let message = reached.join(', ');
  if (outcome.disk_skipped) message += `. ${outcome.disk_skipped}`;
  return message;
}

function announce(outcome: ArtApplyOutcome, subject: 'cover' | 'photo') {
  window.showToast?.(artAppliedMessage(outcome, subject), 'success');
  // the embed retag could not start: the pick stands, the files keep old art
  if (outcome.embed_warning) window.showToast?.(outcome.embed_warning, 'warning');
}

/** Paste any image link: 3.6.1's picker had it, for the cover no provider
 *  found. The server downloads and checks it like any candidate. */
function PasteImageUrl({
  subject,
  disabled,
  onApply,
}: {
  subject: 'cover' | 'photo';
  disabled: boolean;
  onApply: (url: string) => void;
}) {
  const [url, setUrl] = useState('');
  const valid = /^https?:\/\/\S+$/i.test(url.trim());
  return (
    <form
      className={styles.previewToolbar}
      onSubmit={(event) => {
        event.preventDefault();
        if (valid && !disabled) onApply(url.trim());
      }}
    >
      <input
        className={styles.searchInput}
        type="url"
        placeholder={
          subject === 'cover'
            ? i18nT('library.artPicker.pastePlaceholderCover', {
                defaultValue: '…or paste an image URL for the cover',
              })
            : i18nT('library.artPicker.pastePlaceholderPhoto', {
                defaultValue: '…or paste an image URL for the photo',
              })
        }
        aria-label={
          subject === 'cover'
            ? i18nT('library.artPicker.pasteAriaCover', {
                defaultValue: 'Image URL for the cover',
              })
            : i18nT('library.artPicker.pasteAriaPhoto', {
                defaultValue: 'Image URL for the photo',
              })
        }
        value={url}
        onChange={(event) => setUrl(event.target.value)}
      />
      <button type="submit" className={styles.btnGhost} disabled={!valid || disabled}>
        {i18nT('library.artPicker.useThisUrl', { defaultValue: 'Use this URL' })}
      </button>
    </form>
  );
}

/** Legacy "Change cover" parity (docs §49): candidate covers from Cover Art
 *  Archive + Deezer/iTunes/Spotify/AudioDB, click one to apply. The choice is
 *  pinned server-side so a later refresh won't revert it. */
/** "Revert to original": the image the folder had before it was first
 *  changed, shown only when one was kept */
function RevertToOriginal({
  kind,
  id,
  disabled,
  onDone,
  onError,
}: {
  kind: ArtKind;
  id: number;
  disabled: boolean;
  onDone: () => void;
  onError: (message: string) => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const kept = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'art-original', kind, id],
    queryFn: () => fetchArtOriginal(kind, id),
    staleTime: 0,
  });
  const [busy, setBusy] = useState(false);
  if (!kept.data?.kept) return null;
  return (
    <button
      type="button"
      className={styles.btnGhost}
      disabled={disabled || busy}
      title={t('library.artPicker.revertTitle', {
        defaultValue:
          'Put back the image this had before it was first changed, on disk and on your media server',
      })}
      onClick={() => {
        setBusy(true);
        revertArtToOriginal(kind, id)
          .then(async () => {
            await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
            window.showToast?.(
              t('library.artPicker.backToOriginal', { defaultValue: 'Back to the original' }),
              'success',
            );
            onDone();
          })
          .catch((e: unknown) => {
            onError(
              e instanceof Error
                ? e.message
                : t('library.artPicker.revertFailed', {
                    defaultValue: "Couldn't put the original back",
                  }),
            );
            setBusy(false);
          });
      }}
    >
      {busy
        ? t('library.artPicker.reverting', { defaultValue: 'Reverting…' })
        : t('library.artPicker.revertToOriginal', { defaultValue: 'Revert to original' })}
    </button>
  );
}

export function AlbumArtPickerModal({
  albumId,
  albumTitle,
  onClose,
  onApplied,
}: {
  albumId: number;
  albumTitle: string;
  onClose: () => void;
  /** after a pick landed: the Tools page closes the cover finding it came from */
  onApplied?: (outcome: ArtApplyOutcome) => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  // iss27-03: a 5-minute server cache can pin a partial result from a
  // transient provider hiccup — bumping this forces `?refresh=1`, a fresh
  // cache slot (so it can't collide with the still-displayed stale one).
  const [refreshNonce, setRefreshNonce] = useState(0);
  const optionsQuery = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'art-options', albumId, refreshNonce],
    queryFn: () => fetchLibraryV2AlbumArtOptions(albumId, { refresh: refreshNonce > 0 }),
    staleTime: 0,
  });
  const [busyUrl, setBusyUrl] = useState<string | null>(null);
  const [releasing, setReleasing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function apply(url: string) {
    setBusyUrl(url);
    setError(null);
    try {
      const outcome = await applyLibraryV2AlbumArt(albumId, url);
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      announce(outcome, 'cover');
      onApplied?.(outcome);
      onClose();
    } catch (caught) {
      // dd28-23: a client-side abort does not cancel the server-side apply —
      // it commits the override and rewrites the cache file regardless. Always
      // re-read after a failure so the UI shows what the server actually has,
      // instead of leaving a stale thumbnail next to a "failed" message.
      void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      setError(applyErrorMessage(caught, 'cover'));
      setBusyUrl(null);
    }
  }

  async function release() {
    if (busyUrl || releasing) return;
    setReleasing(true);
    setError(null);
    try {
      await releaseLibraryV2AlbumArt(albumId);
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      onClose();
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : t('library.artPicker.releaseCoverFailed', {
              defaultValue: 'Failed to release cover art',
            }),
      );
      setReleasing(false);
    }
  }

  // a candidate whose image never loads drops out (3.6.1 did) instead of
  // sitting there as an empty tile
  const [broken, setBroken] = useState<Set<string>>(new Set());
  const candidates = (optionsQuery.data ?? []).filter((c) => !broken.has(c.url));

  return (
    <LibraryToolDialog
      title={t('library.artPicker.changeCoverTitle', {
        defaultValue: 'Change Cover — {{album}}',
        album: albumTitle,
      })}
      description={t('library.artPicker.pickerDescription', {
        defaultValue: 'Select an image to apply it. Your choice is kept on refresh.',
      })}
      onClose={onClose}
      fitContent
      footer={
        <div className={styles.modalActions}>
          <button
            type="button"
            className={styles.btnGhost}
            disabled={busyUrl !== null || releasing}
            title={t('library.artPicker.releaseCoverTitle', {
              defaultValue: 'Stop overriding this cover and follow automatic/server artwork again',
            })}
            onClick={() => void release()}
          >
            {releasing
              ? t('library.artPicker.releasing', { defaultValue: 'Releasing…' })
              : t('library.artPicker.useServerArt', { defaultValue: 'Use server art' })}
          </button>
          <RevertToOriginal
            kind="album"
            id={albumId}
            disabled={busyUrl !== null || releasing}
            onDone={onClose}
            onError={setError}
          />
          <button type="button" className={styles.btnGhost} onClick={onClose}>
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
        </div>
      }
    >
      <div className={styles.previewToolbar}>
        <span className={styles.previewQuiet}>
          {t('library.artPicker.imageOptions', {
            count: candidates.length,
            defaultValue_one: '{{count}} image option',
            defaultValue_other: '{{count}} image options',
          })}
        </span>
        <button
          type="button"
          className={styles.btnGhost}
          title={t('library.artPicker.refreshTitle', {
            defaultValue: 'Refresh — re-query every provider instead of the cached result',
          })}
          disabled={optionsQuery.isFetching}
          onClick={() => {
            // review 4 R4-E-5: a fresh query gives a failed image another try
            setBroken(new Set());
            setRefreshNonce((n) => n + 1);
          }}
        >
          {optionsQuery.isFetching
            ? t('library.artPicker.refreshing', { defaultValue: 'Refreshing…' })
            : t('library.artPicker.refreshImages', { defaultValue: 'Refresh images' })}
        </button>
      </div>
      <PasteImageUrl
        subject="cover"
        disabled={busyUrl !== null || releasing}
        onApply={(url) => void apply(url)}
      />
      {error ? <div className={styles.searchError}>{error}</div> : null}

      <div className={styles.resultsWrap}>
        {optionsQuery.isLoading ? (
          <div className={styles.inlineLoading}>
            {t('library.artPicker.fetchingCovers', { defaultValue: 'Fetching candidate covers…' })}
          </div>
        ) : optionsQuery.isError ? (
          <div className={styles.searchError}>
            {optionsQuery.error instanceof Error
              ? optionsQuery.error.message
              : t('library.artPicker.failedCovers', { defaultValue: 'Failed to load covers' })}
          </div>
        ) : candidates.length === 0 ? (
          <div className={styles.inlineLoading}>
            {t('library.artPicker.noCovers', { defaultValue: 'No alternate covers found.' })}
          </div>
        ) : (
          <div className={styles.artPickerGrid}>
            {candidates.map((c, i) => (
              <ArtPickerCard
                key={`${c.source}:${c.url}:${i}`}
                candidate={c}
                busy={busyUrl === c.url}
                disabled={busyUrl !== null || releasing}
                onPick={() => void apply(c.url)}
                onBroken={() => setBroken((prev) => new Set(prev).add(c.url))}
              />
            ))}
          </div>
        )}
      </div>
    </LibraryToolDialog>
  );
}

/** Artist image picker (deep-dive A9): one candidate photo per configured
 *  source (Spotify/Deezer/iTunes/Discogs), click one to apply. Same pick/pin
 *  mechanism as the album cover picker (§49) — no cover-embed retag needed. */
export function ArtistImagePickerModal({
  artistId,
  artistName,
  onClose,
}: {
  artistId: number;
  artistName: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  // iss27-03: see the matching comment in AlbumArtPickerModal above.
  const [refreshNonce, setRefreshNonce] = useState(0);
  const optionsQuery = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'artist-art-options', artistId, refreshNonce],
    queryFn: () => fetchLibraryV2ArtistArtOptions(artistId, { refresh: refreshNonce > 0 }),
    staleTime: 0,
  });
  const [busyUrl, setBusyUrl] = useState<string | null>(null);
  const [releasing, setReleasing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function apply(url: string) {
    setBusyUrl(url);
    setError(null);
    try {
      const outcome = await applyLibraryV2ArtistArt(artistId, url);
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      announce(outcome, 'photo');
      onClose();
    } catch (caught) {
      // dd28-23: see the matching comment in AlbumArtPickerModal above.
      void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      setError(applyErrorMessage(caught, 'photo'));
      setBusyUrl(null);
    }
  }

  async function release() {
    if (busyUrl || releasing) return;
    setReleasing(true);
    setError(null);
    try {
      await releaseLibraryV2ArtistArt(artistId);
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      onClose();
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : t('library.artPicker.releasePhotoFailed', {
              defaultValue: 'Failed to release artist photo',
            }),
      );
      setReleasing(false);
    }
  }

  const [broken, setBroken] = useState<Set<string>>(new Set());
  const candidates = (optionsQuery.data ?? []).filter((c) => !broken.has(c.url));

  return (
    <LibraryToolDialog
      title={t('library.artPicker.changePhotoTitle', {
        defaultValue: 'Change Photo — {{artist}}',
        artist: artistName,
      })}
      description={t('library.artPicker.pickerDescription', {
        defaultValue: 'Select an image to apply it. Your choice is kept on refresh.',
      })}
      onClose={onClose}
      fitContent
      footer={
        <div className={styles.modalActions}>
          <a
            className={styles.btnGhost}
            href={`/api/library/v2/artwork/artist/${artistId}`}
            download={`${artistName}.jpg`}
          >
            {t('library.artPicker.downloadCurrentPhoto', {
              defaultValue: 'Download current photo',
            })}
          </a>
          <button
            type="button"
            className={styles.btnGhost}
            disabled={busyUrl !== null || releasing}
            title={t('library.artPicker.releasePhotoTitle', {
              defaultValue: 'Stop overriding this photo and follow automatic/server artwork again',
            })}
            onClick={() => void release()}
          >
            {releasing
              ? t('library.artPicker.releasing', { defaultValue: 'Releasing…' })
              : t('library.artPicker.useServerArt', { defaultValue: 'Use server art' })}
          </button>
          <RevertToOriginal
            kind="artist"
            id={artistId}
            disabled={busyUrl !== null || releasing}
            onDone={onClose}
            onError={setError}
          />
          <button type="button" className={styles.btnGhost} onClick={onClose}>
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
        </div>
      }
    >
      <div className={styles.previewToolbar}>
        <span className={styles.previewQuiet}>
          {t('library.artPicker.imageOptions', {
            count: candidates.length,
            defaultValue_one: '{{count}} image option',
            defaultValue_other: '{{count}} image options',
          })}
        </span>
        <button
          type="button"
          className={styles.btnGhost}
          title={t('library.artPicker.refreshTitle', {
            defaultValue: 'Refresh — re-query every provider instead of the cached result',
          })}
          disabled={optionsQuery.isFetching}
          onClick={() => {
            // review 4 R4-E-5: a fresh query gives a failed image another try
            setBroken(new Set());
            setRefreshNonce((n) => n + 1);
          }}
        >
          {optionsQuery.isFetching
            ? t('library.artPicker.refreshing', { defaultValue: 'Refreshing…' })
            : t('library.artPicker.refreshImages', { defaultValue: 'Refresh images' })}
        </button>
      </div>
      <PasteImageUrl
        subject="photo"
        disabled={busyUrl !== null || releasing}
        onApply={(url) => void apply(url)}
      />
      {error ? <div className={styles.searchError}>{error}</div> : null}

      <div className={styles.resultsWrap}>
        {optionsQuery.isLoading ? (
          <div className={styles.inlineLoading}>
            {t('library.artPicker.fetchingPhotos', { defaultValue: 'Fetching candidate photos…' })}
          </div>
        ) : optionsQuery.isError ? (
          <div className={styles.searchError}>
            {optionsQuery.error instanceof Error
              ? optionsQuery.error.message
              : t('library.artPicker.failedPhotos', { defaultValue: 'Failed to load photos' })}
          </div>
        ) : candidates.length === 0 ? (
          <div className={styles.inlineLoading}>
            {t('library.artPicker.noPhotos', { defaultValue: 'No alternate photos found.' })}
          </div>
        ) : (
          <div className={styles.artPickerGrid}>
            {candidates.map((c, i) => (
              <ArtPickerCard
                key={`${c.source}:${c.url}:${i}`}
                candidate={c}
                subject="photo"
                busy={busyUrl === c.url}
                disabled={busyUrl !== null || releasing}
                onPick={() => void apply(c.url)}
                onBroken={() => setBroken((prev) => new Set(prev).add(c.url))}
              />
            ))}
          </div>
        )}
      </div>
    </LibraryToolDialog>
  );
}

function ArtPickerCard({
  candidate,
  subject = 'cover',
  busy,
  disabled,
  onPick,
  onBroken,
}: {
  candidate: LibraryV2ArtCandidate;
  subject?: 'cover' | 'photo';
  busy: boolean;
  disabled: boolean;
  onPick: () => void;
  onBroken?: () => void;
}) {
  const { t } = useTranslation();
  return (
    <button
      type="button"
      className={styles.artPickerCard}
      disabled={disabled}
      title={
        subject === 'photo'
          ? t('library.artPicker.useThisPhotoFrom', {
              defaultValue: 'Use this photo from {{source}}',
              source: candidate.source,
            })
          : t('library.artPicker.useThisCoverFrom', {
              defaultValue: 'Use this cover from {{source}}',
              source: candidate.source,
            })
      }
      onClick={onPick}
    >
      <img
        className={styles.artPickerImg}
        src={candidate.url}
        alt={
          subject === 'photo'
            ? t('library.artPicker.photoOptionFrom', {
                defaultValue: 'Photo option from {{source}}',
                source: candidate.source,
              })
            : t('library.artPicker.coverOptionFrom', {
                defaultValue: 'Cover option from {{source}}',
                source: candidate.source,
              })
        }
        loading="lazy"
        onError={onBroken}
      />
      <span className={styles.artPickerBadge}>
        {busy ? t('library.artPicker.applying', { defaultValue: 'Applying…' }) : candidate.source}
      </span>
    </button>
  );
}
