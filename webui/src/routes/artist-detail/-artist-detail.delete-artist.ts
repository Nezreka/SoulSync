/**
 * Removing an artist from the library.
 *
 * Database only — no file on disk is touched. The confirm copy says that out
 * loud, because "delete" beside a music library reads as "erase my files" and
 * a yes/no box is the only place to correct that before it happens.
 */

import { t as i18nT } from '@/i18n';

export interface DeleteArtistResult {
  artist_name?: string;
  albums_deleted?: number;
  tracks_deleted?: number;
  /** A media-server artist comes back on the next scan; the toast says so. */
  returns_on_rescan?: boolean;
}

/** "45 albums and 234 tracks", with the singulars right. */
export function deleteArtistScope(albums: number, tracks: number): string {
  const album = i18nT('artist.delete.albumCount', {
    count: albums,
    defaultValue_one: '{{count}} album',
    defaultValue_other: '{{count}} albums',
  });
  const track = i18nT('artist.delete.trackCount', {
    count: tracks,
    defaultValue_one: '{{count}} track',
    defaultValue_other: '{{count}} tracks',
  });
  return i18nT('artist.delete.scope', {
    defaultValue: '{{albums}} and {{tracks}}',
    albums: album,
    tracks: track,
  });
}

/**
 * What the confirm box says.
 *
 * No counts: the page payload carries a track count but no album count, and a
 * confirm that says "and 0 albums" is worse than one that does not count at
 * all. The toast reports the real numbers once the server has them.
 *
 * The reassurance is its own paragraph rather than a trailing clause, because
 * "delete" next to a music library reads as "erase my files" and this box is
 * the only place to correct that before it happens.
 */
export function deleteArtistMessage(name: string): string {
  return i18nT('artist.delete.message', {
    defaultValue:
      'Remove {{name}} from your library, along with all of their albums and tracks?\n\nThis clears the database entries only. Not one file on disk is deleted — your music stays exactly where it is, and a rescan will find it again.',
    name,
  });
}

/** The toast after it lands. */
export function deleteArtistToast(name: string, result: DeleteArtistResult): string {
  const scope = deleteArtistScope(result.albums_deleted ?? 0, result.tracks_deleted ?? 0);
  const base = i18nT('artist.delete.toast', {
    defaultValue: 'Removed {{name}} from the library ({{scope}}). No files were deleted.',
    name,
    scope,
  });
  return result.returns_on_rescan
    ? i18nT('artist.delete.toastMediaServer', {
        defaultValue: '{{base}} It came from your media server, so a scan will add it back.',
        base,
      })
    : base;
}

export async function deleteArtistRequest(artistId: unknown): Promise<DeleteArtistResult> {
  const response = await fetch(`/api/library/artist/${encodeURIComponent(String(artistId))}`, {
    method: 'DELETE',
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data.success) {
    throw new Error(
      data.error ||
        i18nT('artist.delete.failed', {
          defaultValue: 'Delete failed ({{status}})',
          status: response.status,
        }),
    );
  }
  return data as DeleteArtistResult;
}
