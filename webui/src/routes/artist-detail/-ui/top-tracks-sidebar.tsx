import { useEffect, useState } from 'react';

import { AddToPlaylistButton } from '@/features/playlists/add-to-playlist';
import { useTranslation } from '@/i18n';
import { getShellBridge } from '@/platform/shell/bridge';
import { useMusicGet } from '@/platform/shell/download-rights';

import type { ArtistDetailTrack } from '../-artist-detail.types';

import {
  EMPTY_TOP_TRACKS,
  formatPlaycount,
  loadTopTracks,
  playTrackByMetadata,
  type TopTracksState,
  topTracksBulkContext,
  trackArtistLabel,
  wishlistTrackBody,
} from '../-artist-detail.top-tracks';

interface Props {
  artistId: unknown;
  artistName: string;
}

/**
 * The hero top-tracks sidebar (_loadArtistTopTracks).
 *
 * Hidden until something loads, exactly as the vanilla was: it starts
 * display:none and only reveals itself once a pass produced rows, so an artist
 * with no popularity data shows no empty panel.
 */
export function TopTracksSidebar({ artistId, artistName }: Props) {
  const { t } = useTranslation();
  const [state, setState] = useState<TopTracksState>(EMPTY_TOP_TRACKS);

  useEffect(() => {
    if (!artistName) return;
    const controller = new AbortController();
    setState(EMPTY_TOP_TRACKS);

    void loadTopTracks(artistId, artistName, controller.signal).then((next) => {
      if (!controller.signal.aborted) setState(next);
    });

    // Aborted on artist change so a slow response for the previous artist
    // cannot land in the new artist's sidebar.
    return () => controller.abort();
  }, [artistId, artistName]);

  // a profile that asks first: the same adds, sent as requests. one that
  // can't get music at all (#2166) gets no download buttons here
  const { asksFirst, cantRequest } = useMusicGet();
  const offersGet = state.downloadable && !cantRequest;

  if (state.tracks.length === 0) return null;

  const play = (track: ArtistDetailTrack) => {
    // Read at click time, not render time: the vanilla shell attaches the
    // bridge asynchronously, and a sidebar that rendered before it landed would
    // otherwise hold null forever.
    void playTrackByMetadata(
      getShellBridge(),
      track.name ?? '',
      state.downloadable ? trackArtistLabel(track, artistName) : artistName,
      '',
    );
  };

  const wishlist = async (track: ArtistDetailTrack) => {
    // request limit used up: core.js says so instead of an add the server drops
    if (window.checkMusicRequestQuota && !(await window.checkMusicRequestQuota())) return;
    try {
      const response = await fetch('/api/add-album-to-wishlist', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(wishlistTrackBody(track, artistName, artistId)),
      });
      const data = await response.json();
      if (data?.success) {
        // a profile that asks first hears who it went to instead
        if (!window.announceWishlistRequest?.()) {
          window.showToast?.(
            t('artist.topTracks.addedToast', {
              defaultValue: 'Added "{{name}}" to wishlist',
              name: track.name,
            }),
            'success',
          );
        }
      } else {
        window.showToast?.(
          t('artist.topTracks.wishlistFailed', {
            defaultValue: 'Failed to wishlist "{{name}}": {{error}}',
            name: track.name,
            error: data?.error || t('artist.topTracks.unknownError', { defaultValue: 'unknown' }),
          }),
          'error',
        );
      }
    } catch {
      window.showToast?.(
        t('artist.topTracks.wishlistAddFailed', {
          defaultValue: 'Failed to add track to wishlist',
        }),
        'error',
      );
    }
  };

  const downloadAll = () => {
    const context = topTracksBulkContext(state, artistName, artistId);
    // Seven arguments on purpose: contextType 'playlist' renders the playlist
    // hero rather than an album hero, and the shell bridge's convenience
    // wrapper cannot express it.
    window.openDownloadMissingModalForArtistAlbum?.(
      context.virtualPlaylistId,
      context.playlistName,
      state.tracks,
      context.wrapperAlbum,
      context.artist,
      true,
      'playlist',
    );
  };

  return (
    <div className="artist-hero-right" id="artist-hero-sidebar">
      <div className="hero-sidebar-title" id="hero-sidebar-title">
        {state.title}
      </div>
      <div className="hero-top-tracks" id="hero-top-tracks">
        {state.tracks.map((track, index) => (
          <div
            className="hero-top-track"
            key={`${index}-${track.name ?? ''}`}
            data-index={state.downloadable ? index : undefined}
          >
            <span className="hero-top-track-num">{index + 1}</span>
            <button
              type="button"
              className="hero-top-track-play"
              title={t('artist.topTracks.play', { defaultValue: 'Play' })}
              onClick={(e) => {
                e.stopPropagation();
                play(track);
              }}
            >
              ▶
            </button>
            <span className="hero-top-track-name" title={track.name}>
              {track.name}
            </span>
            <AddToPlaylistButton
              track={{
                track_name: track.name ?? '',
                // the main artist, not the joined credit: identify matches on it
                artist_name: track.artists?.[0]?.name || artistName,
              }}
              className="hero-top-track-add"
              size={12}
            />
            {offersGet ? (
              <button
                type="button"
                className="hero-top-track-download"
                data-index={index}
                title={
                  asksFirst
                    ? t('artist.topTracks.request', { defaultValue: 'Request' })
                    : t('artist.topTracks.addToWishlist', { defaultValue: 'Add to wishlist' })
                }
                onClick={(e) => {
                  e.stopPropagation();
                  void wishlist(track);
                }}
              >
                ⬇
              </button>
            ) : state.downloadable ? null : (
              // Last.fm rows are display-only — a playcount, never a download.
              <span className="hero-top-track-plays">{formatPlaycount(track.playcount)}</span>
            )}
          </div>
        ))}
      </div>
      {offersGet ? (
        <button
          type="button"
          className="hero-top-tracks-download-all"
          id="hero-top-tracks-download-all"
          onClick={(e) => {
            e.stopPropagation();
            downloadAll();
          }}
        >
          {asksFirst
            ? t('artist.topTracks.requestAll', { defaultValue: 'Request All' })
            : t('artist.topTracks.downloadAll', { defaultValue: 'Download All' })}
        </button>
      ) : null}
    </div>
  );
}
