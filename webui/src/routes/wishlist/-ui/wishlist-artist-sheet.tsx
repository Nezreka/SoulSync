import { t as i18nT, useTranslation } from '@/i18n';

import type {
  ParsedWishlistTrack,
  WishlistAlbumGroup,
  WishlistArtistGroup,
} from '../-wishlist.types';

import {
  describeTrouble,
  failingTitle,
  groupTracks,
  orbImage,
  orbImageFallback,
  shortStamp,
} from '../-wishlist.helpers';
import { openWishlistSearch } from '../../library/-ui/interactive-search-host';
import { mayUseFile, openWishlistUseFile } from '../../library/-ui/use-file-host';
import { NebulaSheet } from './nebula-parts';
import { WishlistCover } from './wishlist-cover';

interface Props {
  group: WishlistArtistGroup;
  artistImages: Map<string, string>;
  /** CDN photos to paint while a cold local artwork build runs. */
  artistImageFallbacks?: Map<string, string>;
  onClose: () => void;
  onGrabArtist: () => void;
  onGrabAlbum: (album: WishlistAlbumGroup) => void;
  /** clear the backoff on these track ids and try them now. */
  onRetry: (ids: string[]) => void;
  onRemoveAlbum: (albumName: string, artistName: string) => void;
  onRemoveTrack: (trackId: string) => void;
  onRemoveArtist: () => void;
  /** a bulk action is in flight, the queue buttons stand down. */
  actionBusy?: boolean;
}

/** one sentence for the stuck tracks, so the panel says why before it lists. */
function troubleCallout(stuck: ParsedWishlistTrack[]): { headline: string; detail: string } {
  if (stuck.length === 1) {
    const [track] = stuck;
    const { headline, detail } = describeTrouble(track);
    const last = shortStamp(track.lastTried);
    return {
      headline,
      detail: last
        ? i18nT('wishlist.artistSheet.calloutDetailTriesLast', {
            defaultValue: '{{detail}} {{count}} tries, last {{last}}.',
            count: track.retry,
            detail,
            last,
          })
        : i18nT('wishlist.artistSheet.calloutDetailTries', {
            defaultValue: '{{detail}} {{count}} tries.',
            count: track.retry,
            detail,
          }),
    };
  }
  const counts = { rejected: 0, notfound: 0, failed: 0 };
  for (const track of stuck) {
    const kind = describeTrouble(track).kind;
    if (kind !== 'hunting') counts[kind] += 1;
  }
  const parts = [
    counts.rejected
      ? i18nT('wishlist.artistSheet.calloutRejected', {
          defaultValue: '{{count}} came in bad and got rejected',
          count: counts.rejected,
        })
      : '',
    counts.notfound
      ? i18nT('wishlist.artistSheet.calloutNotFound', {
          defaultValue: '{{count}} had no match on your sources',
          count: counts.notfound,
        })
      : '',
    counts.failed
      ? i18nT('wishlist.artistSheet.calloutFailed', {
          defaultValue: '{{count}} kept failing to download',
          count: counts.failed,
        })
      : '',
  ].filter(Boolean);
  return {
    headline: i18nT('wishlist.artistSheet.calloutHeadline', {
      defaultValue: '{{count}} tracks stuck',
      count: stuck.length,
    }),
    detail: `${parts.join(', ')}.`.replace(/^./, (c) => c.toUpperCase()),
  };
}

/**
 * the artist panel. opens beside the nebula instead of inside it, so the
 * field holds still. says what's wrong first, then lists what's wanted.
 */
export function WishlistArtistSheet({
  group,
  artistImages,
  artistImageFallbacks,
  onClose,
  onGrabArtist,
  onGrabAlbum,
  onRetry,
  onRemoveAlbum,
  onRemoveTrack,
  onRemoveArtist,
  actionBusy = false,
}: Props) {
  const { t } = useTranslation();
  const image = orbImage(group, artistImages);
  const stuck = groupTracks(group).filter((track) => track.failing);
  const callout = stuck.length > 0 ? troubleCallout(stuck) : null;

  return (
    <NebulaSheet
      label={t('wishlist.artistSheet.sheetLabel', {
        defaultValue: '{{name}} on the wishlist',
        name: group.name,
      })}
      image={image}
      imageFallback={orbImageFallback(group, artistImages, artistImageFallbacks ?? new Map())}
      avatarFallback={group.name.substring(0, 2).toUpperCase()}
      name={group.name}
      meta={
        <>
          {t('wishlist.artistSheet.tracksWanted', {
            count: group.total,
            defaultValue_one: '{{count}} track wanted',
            defaultValue_other: '{{count}} tracks wanted',
          })}
          {stuck.length > 0 ? (
            <span className="wlp-sheet-stuck">
              {t('wishlist.artistSheet.stuckCount', {
                defaultValue: ' · {{count}} stuck',
                count: stuck.length,
              })}
            </span>
          ) : null}
        </>
      }
      callout={callout}
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="wlp-btn wlp-btn--primary wlp-sheet-primary"
            disabled={actionBusy}
            title={t('wishlist.artistSheet.downloadAllTitle', {
              count: group.total,
              artist: group.name,
              defaultValue_one: 'Download all {{count}} track by {{artist}} now',
              defaultValue_other: 'Download all {{count}} tracks by {{artist}} now',
            })}
            aria-label={t('wishlist.artistSheet.downloadAllTracksAria', {
              defaultValue: 'Download all tracks by {{artist}} now',
              artist: group.name,
            })}
            onClick={onGrabArtist}
          >
            {group.total === 1
              ? t('wishlist.artistSheet.grabNow', { defaultValue: 'Grab now' })
              : t('wishlist.artistSheet.grabAllNow', {
                  defaultValue: 'Grab all {{count}} now',
                  count: group.total,
                })}
          </button>
          {stuck.length > 0 ? (
            <button
              type="button"
              className="wlp-btn wlp-sheet-ghost"
              disabled={actionBusy}
              title={t('wishlist.artistSheet.retryFailingTitle', {
                defaultValue: 'Search for the failing ones again now',
              })}
              onClick={() => onRetry(stuck.map((track) => track.id))}
            >
              {t('wishlist.common.retryNow', { defaultValue: 'Retry now' })}
            </button>
          ) : null}
          <button
            type="button"
            className="wlp-btn wlp-sheet-ghost"
            onClick={() => window._navigateToArtistFromWishlist?.(group.name)}
          >
            {t('wishlist.common.openArtist', { defaultValue: 'Open artist' })}
          </button>
        </>
      }
    >
      {group.albums.map((album) => (
        <section key={album.name} className="wlp-sheet-album" data-album={album.name}>
          <div className="wlp-sheet-album-head">
            <WishlistCover
              className="wlp-sheet-cover"
              src={album.image}
              fallback={album.imageFallback}
              placeholder={
                <div className="wlp-sheet-cover wlp-sheet-cover--ph" aria-hidden="true">
                  ♪
                </div>
              }
            />
            <div className="wlp-sheet-album-id">
              <div className="wlp-sheet-album-name" title={album.name}>
                {album.name}
              </div>
              <div className="wlp-sheet-album-count">
                {t('wishlist.artistSheet.tracksWanted', {
                  count: album.tracks.length,
                  defaultValue_one: '{{count}} track wanted',
                  defaultValue_other: '{{count}} tracks wanted',
                })}
              </div>
            </div>
            <button
              type="button"
              className="wlp-sheet-chip"
              disabled={actionBusy}
              title={t('wishlist.artistSheet.downloadAlbumTitle', {
                defaultValue: 'Download "{{album}}" now',
                album: album.name,
              })}
              aria-label={t('wishlist.artistSheet.downloadAlbumAria', {
                defaultValue: 'Download album {{album}} now',
                album: album.name,
              })}
              onClick={() => onGrabAlbum(album)}
            >
              {t('wishlist.common.grab', { defaultValue: 'Grab' })}
            </button>
            <button
              type="button"
              className="wlp-sheet-x"
              title={t('wishlist.artistSheet.removeAlbumTitle', {
                defaultValue: 'Remove album from the wishlist',
              })}
              aria-label={t('wishlist.artistSheet.removeAlbumAria', {
                defaultValue: 'Remove album {{album}}',
                album: album.name,
              })}
              onClick={() => onRemoveAlbum(album.name, group.name)}
            >
              ✕
            </button>
          </div>
          {album.tracks.map((track) => (
            <SheetTrack
              key={track.id || track.track}
              track={track}
              reasonAbove={stuck.length === 1}
              onRemove={() => onRemoveTrack(track.id)}
            />
          ))}
        </section>
      ))}

      {group.singles.length > 0 ? (
        <section className="wlp-sheet-album">
          <h3 className="wlp-sheet-label">
            {t('wishlist.common.singles', { defaultValue: 'Singles' })}
          </h3>
          {group.singles.map((track) => (
            <SheetTrack
              key={track.id || track.track}
              track={track}
              withCover
              reasonAbove={stuck.length === 1}
              onRemove={() => onRemoveTrack(track.id)}
            />
          ))}
        </section>
      ) : null}

      <button
        type="button"
        className="wlp-sheet-remove"
        title={t('wishlist.artistSheet.removeArtistTitle', {
          defaultValue: 'Remove {{name}} from the wishlist',
          name: group.name,
        })}
        aria-label={t('wishlist.artistSheet.removeArtistTitle', {
          defaultValue: 'Remove {{name}} from the wishlist',
          name: group.name,
        })}
        onClick={onRemoveArtist}
      >
        {t('wishlist.artistSheet.removeArtistButton', {
          defaultValue: 'Remove artist from wishlist',
        })}
      </button>
    </NebulaSheet>
  );
}

/** one wanted song: its name over the whole row, then how it's going, then what
 *  can be done. side by side the buttons left "N…" of the name (#3189). */
function SheetTrack({
  track,
  withCover = false,
  reasonAbove,
  onRemove,
}: {
  track: ParsedWishlistTrack;
  withCover?: boolean;
  /** the box at the top already tells this one stuck song's story. */
  reasonAbove: boolean;
  onRemove: () => void;
}) {
  const { t } = useTranslation();
  const trouble = describeTrouble(track);
  const told = track.failing && reasonAbove;
  const last = shortStamp(track.lastTried);
  const pill = track.failing
    ? t('wishlist.artistSheet.tries', { count: track.retry, defaultValue: '{{count}} tries' })
    : t('wishlist.common.waiting', { defaultValue: 'Waiting' });
  const line = track.failing
    ? last
      ? t('wishlist.artistSheet.lineWithLast', {
          defaultValue: '{{headline}} · last {{when}}',
          headline: trouble.headline,
          when: last,
        })
      : trouble.headline
    : trouble.detail;
  return (
    <div className={`wlp-sheet-track wlp-sheet-song${track.failing ? ' is-stuck' : ''}`}>
      {withCover ? (
        <WishlistCover
          className="wlp-sheet-track-cover"
          src={track.image}
          fallback={track.imageFallback}
          placeholder={
            <div className="wlp-sheet-track-cover wlp-sheet-cover--ph" aria-hidden="true">
              ♪
            </div>
          }
        />
      ) : null}
      <div className="wlp-sheet-track-main">
        <span className="wlp-sheet-track-name" title={track.track}>
          {track.track}
        </span>
        <div className="wlp-sheet-track-state">
          <span
            className={`wlp-sheet-pill${track.failing ? ' is-stuck' : ''}`}
            title={track.failing ? failingTitle(track) : undefined}
          >
            {pill}
          </span>
          {told ? null : (
            <span className="wlp-sheet-track-why" title={track.failReason || undefined}>
              {line}
            </span>
          )}
        </div>
        {/* why it keeps failing, on screen: in a tooltip it never reached a
            phone or a screenshot (TheHomeGuy's Chicken Fried said nothing) */}
        {!told && track.failing && track.failReason.trim() ? (
          <div className="wlp-sheet-track-why" title={track.failReason}>
            {trouble.detail}
          </div>
        ) : null}
        <div className="wlp-sheet-track-acts">
          <button
            type="button"
            className="wlp-sheet-chip"
            title={t('wishlist.artistSheet.interactiveSearchTitle', {
              defaultValue: 'Interactive Search — pick a source yourself',
            })}
            aria-label={t('wishlist.artistSheet.interactiveSearchAria', {
              defaultValue: 'Interactive Search for {{track}}',
              track: track.track,
            })}
            // the library's Interactive Search for a library track, else the inspector
            onClick={() => void openWishlistSearch(track)}
          >
            {t('common.action.search', { defaultValue: 'Search' })}
          </button>
          {!track.upgrade && mayUseFile() ? (
            <button
              type="button"
              className="wlp-sheet-chip"
              title={t('wishlist.artistSheet.useAFileTitle', {
                defaultValue:
                  'Use a file I have: link a file you already have instead of downloading',
              })}
              aria-label={t('wishlist.artistSheet.useAFileForTrack', {
                defaultValue: 'Use a file I have for {{track}}',
                track: track.track,
              })}
              onClick={() => void openWishlistUseFile(track)}
            >
              {t('wishlist.artistSheet.useAFileButton', { defaultValue: 'Use a file' })}
            </button>
          ) : null}
        </div>
      </div>
      <button
        type="button"
        className="wlp-sheet-x"
        title={t('wishlist.artistSheet.removeTrackTitle', { defaultValue: 'Remove track' })}
        aria-label={t('wishlist.artistSheet.removeTrackAria', {
          defaultValue: 'Remove {{track}}',
          track: track.track,
        })}
        onClick={onRemove}
      >
        ✕
      </button>
    </div>
  );
}
