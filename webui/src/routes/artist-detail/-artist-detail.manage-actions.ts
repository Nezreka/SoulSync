/**
 * The Enhanced view's track/album actions — the API calls and message shaping
 * behind the smart-delete dialogs, the source-info popover, and the art
 * pickers. Transcribed from library.js (deleteLibraryTrack 3096, deleteLibraryAlbum
 * 4020, showTrackSourceInfo 3192, openAlbumArtPicker 1669, openArtistArtPicker 1836).
 */

import { t as i18nT } from '@/i18n';

export type DeleteTrackChoice = 'db_only' | 'delete_file';
export type DeleteAlbumChoice = 'db_only' | 'delete_files';

export interface ActionToast {
  message: string;
  tone: 'success' | 'warning' | 'error';
  /** A second, longer-lived toast the vanilla showed for file errors (3122). */
  extra?: string;
}

/** DELETE /api/library/track/<id>[?delete_file=true] + the vanilla's toast wording. */
export async function deleteLibraryTrackRequest(
  trackId: unknown,
  choice: DeleteTrackChoice,
): Promise<ActionToast> {
  const params = new URLSearchParams();
  if (choice === 'delete_file') params.set('delete_file', 'true');
  const response = await fetch(`/api/library/track/${trackId}?${params}`, { method: 'DELETE' });
  const result = await response.json();
  if (!result.success) throw new Error(result.error);

  let message = i18nT('artist.manage.trackRemoved', { defaultValue: 'Track removed from library' });
  let tone: ActionToast['tone'] = 'success';
  if (result.file_deleted) {
    message = i18nT('artist.manage.trackDeleted', {
      defaultValue: 'Track deleted from library and disk',
    });
  } else if (result.file_error) {
    message = i18nT('artist.manage.trackRemovedFileFailed', {
      defaultValue: 'Track removed from library but file could not be deleted',
    });
    tone = 'warning';
  }
  if (result.blacklisted)
    message += i18nT('artist.manage.sourceBlacklisted', {
      defaultValue: ' (source blacklisted)',
    });
  return { message, tone, extra: result.file_error || undefined };
}

/** DELETE /api/library/album/<id>[?delete_files=true] + the vanilla's toast wording. */
export async function deleteLibraryAlbumRequest(
  albumId: unknown,
  choice: DeleteAlbumChoice,
): Promise<ActionToast> {
  const params = choice === 'delete_files' ? '?delete_files=true' : '';
  const response = await fetch(`/api/library/album/${albumId}${params}`, { method: 'DELETE' });
  const result = await response.json();
  if (!result.success) throw new Error(result.error);

  let message = i18nT('artist.manage.albumRemoved', {
    count: result.tracks_deleted || 0,
    defaultValue_one: 'Album removed from library ({{count}} track)',
    defaultValue_other: 'Album removed from library ({{count}} tracks)',
  });
  let tone: ActionToast['tone'] = 'success';
  if (choice === 'delete_files') {
    if (result.files_deleted > 0) {
      message = i18nT('artist.manage.albumDeleted', {
        count: result.files_deleted,
        defaultValue_one: 'Album deleted — {{count}} file removed from disk',
        defaultValue_other: 'Album deleted — {{count}} files removed from disk',
      });
    }
    if (result.files_failed > 0) {
      message += i18nT('artist.manage.filesFailed', {
        count: result.files_failed,
        defaultValue_one: ' ({{count}} file could not be deleted)',
        defaultValue_other: ' ({{count}} files could not be deleted)',
      });
      tone = 'warning';
    }
  }
  return { message, tone };
}

// ---- Track source info (showTrackSourceInfo, 3192) ----

/** Download-provenance services (3250-3251) — icons and labels stay paired. */
export const SOURCE_SERVICES: Record<string, { icon: string; label: string }> = {
  soulseek: { icon: '🔍', label: 'Soulseek' },
  youtube: { icon: '▶️', label: 'YouTube' },
  tidal: { icon: '🌊', label: 'Tidal' },
  qobuz: { icon: '🎵', label: 'Qobuz' },
  hifi: { icon: '🎧', label: 'HiFi' },
  deezer: { icon: '💜', label: 'Deezer' },
  lidarr: { icon: '📦', label: 'Lidarr' },
  amazon: { icon: '🛒', label: 'Amazon Music' },
  soundcloud: { icon: '☁️', label: 'SoundCloud' },
  auto_import: { icon: '📥', label: 'Auto-Import' },
  staging: { icon: '📥', label: 'Staging' },
  torrent: { icon: '🧲', label: 'Torrent' },
  usenet: { icon: '📰', label: 'Usenet' },
};

/** Source slugs whose label is a word and not a brand; the rest stay as they are. */
function sourceServiceWord(slug: string): string {
  switch (slug) {
    case 'auto_import':
      return i18nT('artist.sourceServices.autoImport', { defaultValue: 'Auto-Import' });
    case 'staging':
      return i18nT('artist.sourceServices.staging', { defaultValue: 'Staging' });
    case 'torrent':
      return i18nT('artist.sourceServices.torrent', { defaultValue: 'Torrent' });
    default:
      return SOURCE_SERVICES[slug]?.label ?? slug;
  }
}

/** One source slug as its icon and its label in the interface language. */
export function sourceService(slug: string): { icon: string; label: string } {
  const svc = SOURCE_SERVICES[slug] ?? { icon: '📦', label: slug };
  return { icon: svc.icon, label: sourceServiceWord(slug) };
}

export interface SourceDownload {
  source_service?: string;
  source_username?: string;
  source_filename?: string;
  source_size?: number;
  audio_quality?: string;
  bit_depth?: number;
  sample_rate?: number;
  bitrate?: number;
  created_at?: string;
  status?: string;
  track_title?: string;
  track_artist?: string;
}

export async function fetchTrackSourceInfo(trackId: unknown): Promise<SourceDownload[]> {
  const res = await fetch(`/api/library/track/${trackId}/source-info`);
  const data = await res.json();
  if (!data.success) return [];
  return data.downloads || [];
}

/** The detail rows the popover shows for the most recent download (3260-3297). */
export function sourceInfoRows(
  dl: SourceDownload,
): { label: string; value: string; mono?: boolean; tone?: 'error' }[] {
  const svc = sourceService(dl.source_service || '');
  const rows: { label: string; value: string; mono?: boolean; tone?: 'error' }[] = [
    {
      label: i18nT('artist.sourceInfo.service', { defaultValue: 'Service' }),
      value: `${svc.icon} ${svc.label}`,
    },
  ];
  if (dl.source_service === 'soulseek' && dl.source_username) {
    rows.push({
      label: i18nT('artist.sourceInfo.user', { defaultValue: 'User' }),
      value: dl.source_username,
      mono: true,
    });
  }
  const displayFile = dl.source_filename
    ? dl.source_filename.replace(/\\/g, '/').split('/').pop() ||
      i18nT('artist.sourceInfo.unknown', { defaultValue: 'Unknown' })
    : i18nT('artist.sourceInfo.unknown', { defaultValue: 'Unknown' });
  rows.push({
    label: i18nT('artist.sourceInfo.originalFile', { defaultValue: 'Original File' }),
    value: displayFile,
    mono: true,
  });
  if (dl.source_size)
    rows.push({
      label: i18nT('artist.sourceInfo.size', { defaultValue: 'Size' }),
      value: `${(dl.source_size / 1048576).toFixed(1)} MB`,
    });
  if (dl.audio_quality)
    rows.push({
      label: i18nT('artist.sourceInfo.quality', { defaultValue: 'Quality' }),
      value: dl.audio_quality,
    });
  const audio = [
    dl.bit_depth ? `${dl.bit_depth}-bit` : '',
    dl.sample_rate ? `${(dl.sample_rate / 1000).toFixed(1)}kHz` : '',
    dl.bitrate ? `${Math.round(dl.bitrate / 1000)}kbps` : '',
  ].filter(Boolean);
  if (audio.length)
    rows.push({
      label: i18nT('artist.sourceInfo.audio', { defaultValue: 'Audio' }),
      value: audio.join(' · '),
    });
  if (dl.status && dl.status !== 'completed') {
    rows.push({
      label: i18nT('artist.sourceInfo.status', { defaultValue: 'Status' }),
      value: dl.status,
      tone: 'error',
    });
  }
  return rows;
}

/** POST /api/library/blacklist — reason is always user_rejected here (3313-3323). */
export async function blacklistSourceRequest(
  dl: SourceDownload,
  fallbackTitle: string,
): Promise<{ success: boolean; error?: string }> {
  const res = await fetch('/api/library/blacklist', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      track_title: dl.track_title || fallbackTitle,
      track_artist: dl.track_artist || '',
      blocked_filename: dl.source_filename,
      blocked_username: dl.source_username,
      reason: 'user_rejected',
    }),
  });
  return res.json();
}

// ---- Art pickers (openAlbumArtPicker 1669 / openArtistArtPicker 1836) ----

export interface ArtCandidate {
  url: string;
  source: string;
}

export interface ArtPickerTarget {
  kind: 'album' | 'artist';
  id: unknown;
  /** Query context for the album variant (1718): artist + album title. */
  artistName?: string;
  albumTitle?: string;
}

export async function fetchArtOptions(target: ArtPickerTarget): Promise<ArtCandidate[]> {
  const url =
    target.kind === 'album'
      ? `/api/album/${encodeURIComponent(String(target.id))}/art-options` +
        `?artist=${encodeURIComponent(target.artistName || '')}` +
        `&album=${encodeURIComponent(target.albumTitle || '')}`
      : `/api/artist/${encodeURIComponent(String(target.id))}/art-options`;
  const res = await fetch(url);
  const data = await res.json();
  return (data && data.candidates) || [];
}

export interface ArtApplyResult {
  success: boolean;
  error?: string;
  server_updated?: boolean;
  /** the artist path's artist.jpg. */
  disk_written?: boolean;
  /** why artist.jpg wasn't written, when the artist has no folder of their own. */
  disk_skipped?: string | null;
  /** the album path's cover.jpg. */
  cover_written?: boolean;
}

function artEndpoint(target: ArtPickerTarget): string {
  return target.kind === 'album'
    ? `/api/album/${encodeURIComponent(String(target.id))}/art`
    : `/api/artist/${encodeURIComponent(String(target.id))}/art`;
}

export async function applyArtRequest(
  target: ArtPickerTarget,
  url: string,
): Promise<ArtApplyResult> {
  const res = await fetch(artEndpoint(target), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url }),
  });
  return res.json();
}

/**
 * Give the art back to the media server (DELETE on the same endpoint).
 *
 * Applying a pick LOCKS it, which is the whole point — a library sync used to
 * overwrite hand-picked covers. But the picker only offers art it can find on
 * external sources and may find none at all, so without this a user who locked
 * art they no longer want would have nothing to switch to. The image stays put
 * until the next sync replaces it.
 */
export async function releaseArtRequest(target: ArtPickerTarget): Promise<ArtApplyResult> {
  const res = await fetch(artEndpoint(target), { method: 'DELETE' });
  return res.json();
}

/** The artist apply-toast suffix listing what else got the new photo (1972-1976). */
export function artistArtAppliedMessage(result: ArtApplyResult): string {
  const parts = [];
  if (result.server_updated)
    parts.push(i18nT('artist.manage.alsoServer', { defaultValue: 'server' }));
  if (result.disk_written) parts.push('artist.jpg');
  const message =
    i18nT('artist.manage.artistPhotoUpdated', { defaultValue: 'Artist photo updated' }) +
    (parts.length
      ? i18nT('artist.manage.alsoUpdated', {
          defaultValue: ' (also updated: {{parts}})',
          parts: parts.join(', '),
        })
      : '');
  return result.disk_skipped ? `${message}. ${result.disk_skipped}` : message;
}

/** the album twin: the server poster and cover.jpg now get the pick too. */
export function albumArtAppliedMessage(result: ArtApplyResult): string {
  const parts = [];
  if (result.server_updated)
    parts.push(i18nT('artist.manage.alsoServer', { defaultValue: 'server' }));
  if (result.cover_written) parts.push('cover.jpg');
  return (
    i18nT('artist.manage.coverArtUpdated', { defaultValue: 'Cover art updated' }) +
    (parts.length
      ? i18nT('artist.manage.alsoUpdated', {
          defaultValue: ' (also updated: {{parts}})',
          parts: parts.join(', '),
        })
      : '')
  );
}

/**
 * DELETE /api/album/<id>/metadata-lock: hand a hand-tagged album back to
 * enrichment and the maintenance jobs. true when it worked.
 */
export async function unlockHandTaggedAlbumRequest(albumId: unknown): Promise<boolean> {
  try {
    const response = await fetch(
      `/api/album/${encodeURIComponent(String(albumId))}/metadata-lock`,
      {
        method: 'DELETE',
      },
    );
    return response.ok;
  } catch {
    return false;
  }
}
