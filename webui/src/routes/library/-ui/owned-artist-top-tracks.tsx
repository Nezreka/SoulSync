import { AddToPlaylistButton } from '@/features/playlists/add-to-playlist';
import { useTranslation } from '@/i18n';
import { getShellBridge } from '@/platform/shell/bridge';
import { useMusicGet } from '@/platform/shell/download-rights';

import type { ArtistDetailTrack } from '../../artist-detail/-artist-detail.types';

import {
  playTrackByMetadata,
  topTracksBulkContext,
  trackArtistLabel,
  wishlistTrackBody,
} from '../../artist-detail/-artist-detail.top-tracks';
import { LineIcon } from './line-icon';

// dev's top-tracks row actions for the owned hero: play, add to playlist and
// a real wishlist add (or a request). nick's bookmark (monitor) stays next to
// them, and the list keeps both bulk actions: nick's Monitor All (mark them
// wanted) and dev's Download All (fetch them now, through the missing-tracks
// modal).

// nick's top-track rows and dev's share the provider track shape
type TopTrack = { name?: string | null; artists?: Array<{ name?: string }> | null };

export function OwnedTopTrackActions({
  track,
  artistName,
  artistId,
  downloadable,
}: {
  track: TopTrack;
  artistName: string;
  artistId: unknown;
  downloadable: boolean;
}) {
  const { t } = useTranslation();
  // ask first says Request; can't request (#2166) has no button
  const { asksFirst, cantRequest } = useMusicGet();
  const wishlist = async () => {
    if (window.checkMusicRequestQuota && !(await window.checkMusicRequestQuota())) return;
    try {
      const response = await fetch('/api/add-album-to-wishlist', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(wishlistTrackBody(track as ArtistDetailTrack, artistName, artistId)),
      });
      const data = await response.json();
      if (data?.success) {
        if (!window.announceWishlistRequest?.())
          window.showToast?.(
            t('library.artistTopTracks.addedToWishlist', {
              defaultValue: 'Added "{{name}}" to wishlist',
              name: track.name ?? '',
            }),
            'success',
          );
      } else {
        window.showToast?.(
          t('library.artistTopTracks.wishlistFailed', {
            defaultValue: 'Failed to wishlist "{{name}}": {{error}}',
            name: track.name ?? '',
            error:
              data?.error || t('library.artistTopTracks.unknownError', { defaultValue: 'unknown' }),
          }),
          'error',
        );
      }
    } catch {
      window.showToast?.(
        t('library.artistTopTracks.wishlistAddFailed', {
          defaultValue: 'Failed to add track to wishlist',
        }),
        'error',
      );
    }
  };
  const playLabel = t('library.artistTopTracks.play', { defaultValue: 'Play' });
  const wishLabel = asksFirst
    ? t('library.artistTopTracks.request', { defaultValue: 'Request' })
    : t('library.artistTopTracks.addToWishlist', { defaultValue: 'Add to wishlist' });
  return (
    <>
      <button
        type="button"
        className="hero-top-track-play"
        title={playLabel}
        aria-label={`${playLabel} ${track.name ?? ''}`}
        onClick={(e) => {
          e.stopPropagation();
          void playTrackByMetadata(
            getShellBridge(),
            track.name ?? '',
            downloadable ? trackArtistLabel(track as ArtistDetailTrack, artistName) : artistName,
            '',
          );
        }}
      >
        ▶
      </button>
      <AddToPlaylistButton
        track={{
          track_name: track.name ?? '',
          artist_name: track.artists?.[0]?.name || artistName,
        }}
        className="hero-top-track-add"
        size={12}
      />
      {downloadable && !cantRequest ? (
        <button
          type="button"
          className="hero-top-track-download"
          title={wishLabel}
          aria-label={`${wishLabel} ${track.name ?? ''}`}
          onClick={(e) => {
            e.stopPropagation();
            void wishlist();
          }}
        >
          <LineIcon name="download" size={14} />
        </button>
      ) : null}
    </>
  );
}

export function OwnedTopTracksDownloadAll({
  tracks,
  source,
  artistName,
  artistId,
}: {
  tracks: TopTrack[];
  source: string;
  artistName: string;
  artistId: unknown;
}) {
  const { t } = useTranslation();
  const { asksFirst, cantRequest } = useMusicGet();
  if (!tracks.length || cantRequest) return null;
  return (
    <button
      type="button"
      className="hero-top-tracks-download-all"
      onClick={(e) => {
        e.stopPropagation();
        const context = topTracksBulkContext(
          { source, title: '', tracks: tracks as ArtistDetailTrack[], downloadable: true },
          artistName,
          artistId,
        );
        void window.openDownloadMissingModalForArtistAlbum?.(
          context.virtualPlaylistId,
          context.playlistName,
          tracks,
          context.wrapperAlbum,
          context.artist,
          true,
          'playlist',
        );
      }}
    >
      {asksFirst
        ? t('library.artistTopTracks.requestAll', { defaultValue: 'Request All' })
        : t('library.artistTopTracks.downloadAll', { defaultValue: 'Download All' })}
    </button>
  );
}
