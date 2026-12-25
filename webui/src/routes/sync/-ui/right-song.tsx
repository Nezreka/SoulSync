/**
 * "That's the wrong song", answered on the playlist's own page: search the
 * library, pick the right one, sync. It took three menus before (the server
 * playlists, their compare view, its search).
 *
 * The pick is a match of your own: the sync uses it over whatever it finds.
 */

import { useTranslation } from '@/i18n';

import type { MirroredTrack } from '../-sync.mirrored';

import { setPresyncMatch } from '../-sync.server';
import { ServerSearchOverlay } from './server-search-overlay';

export function RightSong({
  playlistId,
  track,
  onSync,
  onSaved,
  onClose,
}: {
  playlistId: number;
  track: MirroredTrack;
  /** put the playlist on the server again, now */
  onSync?: () => void;
  /** the playlist changed: fetch it again */
  onSaved: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const failed = t('sync.mirrorDetail.couldNotSaveMatch', {
    defaultValue: 'Could not save the match',
  });
  return (
    <ServerSearchOverlay
      mode="replace"
      title={t('sync.playlist.pickRightSong', { defaultValue: 'Pick the right song' })}
      note={t('sync.playlist.pickRightSongNote', {
        defaultValue: 'The playlist uses the song you pick here from the next sync on',
      })}
      track={{
        match_status: 'missing',
        source_track: { name: track.track_name ?? '', artist: track.artist_name ?? '' },
        server_track: null,
      }}
      onClose={onClose}
      onSelect={async (songId, resolvePicked) => {
        try {
          const saved = await setPresyncMatch(
            playlistId,
            track.id ?? 0,
            songId,
            resolvePicked()?.title ?? '',
          );
          if (!saved.success) {
            window.showToast?.(saved.error || failed, 'error');
            return false;
          }
        } catch {
          window.showToast?.(failed, 'error');
          return false;
        }
        window.showToast?.(
          t('sync.playlist.rightSongSaved', {
            defaultValue: 'Saved. The next sync puts it on the playlist',
          }),
          'success',
          null,
          onSync
            ? {
                action: {
                  label: t('sync.playlist.syncNow', { defaultValue: 'Sync now' }),
                  run: onSync,
                },
              }
            : undefined,
        );
        onClose();
        onSaved();
        return true;
      }}
    />
  );
}
