/**
 * As-is downloads from basic search: POST /api/download, the file keeps its
 * own name and tags. the server makes it a batch, so it shows on the
 * Downloads page.
 *
 * enriched downloads are their own flow in their own modal
 * (-ui/enriched-modal.tsx). stream is gone from the page on purpose.
 */

import { t as i18nT } from '@/i18n';

import type { DownloadResponse } from './-basic.api';
import type { BasicAlbum, BasicResult, BasicTrack, DownloadTarget } from './-basic.types';

import { postDownload } from './-basic.api';

/**
 * A blocklisted artist answers with {blocked}. Ask, and on yes send the same
 * download again with ignore_blocklist. Returns the final answer, or null when
 * the user said no.
 */
async function postWithBlocklistCheck(
  payload: BasicResult | (Record<string, unknown> & { result_type: string }),
): Promise<DownloadResponse | null> {
  const data = await postDownload(payload);
  if (!data.blocked) return data;
  const name =
    data.blocked_name || i18nT('search.basicActions.thisArtist', { defaultValue: 'this artist' });
  const ok = await window.showConfirmDialog?.({
    title: i18nT('search.basicActions.blocklistTitle', { defaultValue: 'On your blocklist' }),
    message: i18nT('search.basicActions.blocklistMessage', {
      defaultValue: '{{name}} is on your blocklist. Download this anyway?',
      name,
    }),
    confirmText: i18nT('search.basicActions.downloadAnyway', { defaultValue: 'Download anyway' }),
    cancelText: i18nT('search.basicActions.skip', { defaultValue: 'Skip' }),
  });
  if (!ok) {
    window.showToast?.(
      i18nT('search.basicActions.skippedBlocklisted', {
        defaultValue: 'Skipped, {{name}} is blocklisted',
        name,
      }),
      'info',
    );
    return null;
  }
  return postDownload({ ...payload, ignore_blocklist: true });
}

/** "started" for a download that went through; its warning when it has one */
export function startedToast(data: DownloadResponse, message: string): void {
  if (data.warning) window.showToast?.(data.warning, 'warning');
  else window.showToast?.(message, 'success');
}

export async function downloadTrack(track: BasicTrack): Promise<void> {
  try {
    const data = await postWithBlocklistCheck(track);
    if (!data) return;
    if (data.success)
      startedToast(
        data,
        i18nT('search.basicActions.downloadStarted', {
          defaultValue: 'Download started: {{title}}',
          title: track.title ?? '',
        }),
      );
    else
      window.showToast?.(
        i18nT('search.basicActions.downloadFailed', {
          defaultValue: 'Download failed: {{error}}',
          error: data.error,
        }),
        'error',
      );
  } catch (error) {
    console.error('Download error:', error);
    window.showToast?.(
      i18nT('search.basicActions.failedStartDownload', {
        defaultValue: 'Failed to start download',
      }),
      'error',
    );
  }
}

export async function downloadAlbum(album: BasicAlbum): Promise<void> {
  try {
    const data = await postDownload(album);
    // The album route answers with a per-album summary ("Started 12 of 14…"),
    // so its message is shown rather than a generic line.
    if (data.success) startedToast(data, data.message ?? '');
    else
      window.showToast?.(
        i18nT('search.basicActions.albumDownloadFailed', {
          defaultValue: 'Album download failed: {{error}}',
          error: data.error,
        }),
        'error',
      );
  } catch (error) {
    console.error('Album download error:', error);
    window.showToast?.(
      i18nT('search.basicActions.failedStartAlbumDownload', {
        defaultValue: 'Failed to start album download',
      }),
      'error',
    );
  }
}

/**
 * One track out of an album.
 *
 * `result_type` is forced to 'track': without it the server would take the
 * album branch and look for a `tracks` array this row doesn't have. the
 * server's TrackResult already stamps it, this just doesn't lean on that.
 */
export async function downloadAlbumTrack(album: BasicAlbum, trackIndex: number): Promise<void> {
  const track = album.tracks?.[trackIndex];
  if (!track) return;
  try {
    const data = await postWithBlocklistCheck({ ...track, result_type: 'track' });
    if (!data) return;
    if (data.success)
      startedToast(
        data,
        i18nT('search.basicActions.downloadStarted', {
          defaultValue: 'Download started: {{title}}',
          title: track.title ?? '',
        }),
      );
    else
      window.showToast?.(
        i18nT('search.basicActions.trackDownloadFailed', {
          defaultValue: 'Track download failed: {{error}}',
          error: data.error,
        }),
        'error',
      );
  } catch (error) {
    console.error('Track download error:', error);
    window.showToast?.(
      i18nT('search.basicActions.failedStartTrackDownload', {
        defaultValue: 'Failed to start track download',
      }),
      'error',
    );
  }
}

/** the chooser's as-is answer, sent where it goes */
export function startDownload(target: DownloadTarget): void {
  if (target.kind === 'track') void downloadTrack(target.track);
  else if (target.kind === 'album') void downloadAlbum(target.album);
  else void downloadAlbumTrack(target.album, target.trackIndex);
}
