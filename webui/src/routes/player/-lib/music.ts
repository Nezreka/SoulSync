/** music display rules shared by the artist and album pages */

import type { ArtistListing, LibRelease, LibTrackFile } from '../-player.types';

/** the player shows what you own: library releases with at least one track present */
/** a release the library has no title for still needs words on its tile (the app's name for it) */
export const UNTITLED_ALBUM = 'Untitled album';
export const albumName = (title: string | null | undefined) => title?.trim() || UNTITLED_ALBUM;

export function ownedReleases(releases: LibRelease[] | undefined): LibRelease[] {
  return (releases ?? []).filter(isHere);
}

/** something of it is in the library */
export const isHere = (r: LibRelease) => r.origin !== 'discography' || (r.tracks_present ?? 0) > 0;

/** what an artist's page lists: what's here first, then, once the server says
 *  this profile plays those (``listing``), the releases that aren't */
export function pageReleases(
  releases: LibRelease[] | undefined,
  listing: ArtistListing | undefined,
): LibRelease[] {
  const here = ownedReleases(releases);
  if (!listing || listing.status === 'off') return here;
  return [...here, ...(releases ?? []).filter((r) => !isHere(r))];
}

/** FLAC 24/96, MP3 320: a quiet quality line from a track's file */
export function fileQuality(file: LibTrackFile | null | undefined): string {
  if (!file?.format) return '';
  const format = file.format.toUpperCase();
  if (file.bit_depth && file.sample_rate) {
    const khz = Math.round(file.sample_rate / 100) / 10;
    return `${format} ${file.bit_depth}/${khz % 1 ? khz : Math.round(khz)}`;
  }
  if (file.bitrate)
    return `${format} ${Math.round(file.bitrate > 2000 ? file.bitrate / 1000 : file.bitrate)}`;
  return format;
}
