/**
 * "Get another copy" on a playlist's song: the file is bad, or a wrong version.
 * found by itself or picked by hand, through the library's own redownload, so
 * it takes the old file's place and the playlist keeps the song where it is.
 */

import { lazy, Suspense, useState } from 'react';
import { createPortal } from 'react-dom';

import { DialogFrame } from '@/components/dialog';
import { useTranslation } from '@/i18n';

import { resolvePlaylist, type PlaylistTrackLike } from './play-playlist';

// the library's own dialog, fetched when somebody asks for it
const RedownloadModal = lazy(() =>
  import('../../routes/artist-detail/-ui/redownload-modal').then((m) => ({
    default: m.RedownloadModal,
  })),
);

export interface CopyOf {
  /** its library song. looked up by name when the list doesn't know it */
  trackId?: number | null;
  title: string;
  artist: string;
  album?: string;
  /** the playlist's own row, with what it knows of the song */
  row?: PlaylistTrackLike;
}

async function librarySong(song: CopyOf): Promise<number | null> {
  if (song.trackId) return song.trackId;
  const found = await resolvePlaylist([
    song.row ?? { track_name: song.title, artist_name: song.artist },
  ]);
  return Number(found?.rows[0]?.lib2_track_id) || null;
}

export function AnotherCopy({
  song,
  onClose,
  onDone,
  say = (text) => window.showToast?.(text, 'error'),
}: {
  song: CopyOf;
  onClose: () => void;
  /** the new file is in */
  onDone: () => void;
  say?: (text: string) => void;
}) {
  const { t } = useTranslation();
  const [run, setRun] = useState<{ how: 'auto' | 'pick'; id: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const go = async (how: 'auto' | 'pick') => {
    setBusy(true);
    const id = await librarySong(song);
    if (id) {
      setRun({ how, id });
      return;
    }
    say(
      t('common.playlists.couldNotFindInLibrary', {
        defaultValue: "Couldn't find “{{title}}” in your library.",
        title: song.title,
      }),
    );
    onClose();
  };

  if (run) {
    // on the body: a playlist's own page clips what's inside it
    return createPortal(
      <Suspense fallback={null}>
        <RedownloadModal
          track={{ id: run.id, title: song.title }}
          album={{ id: 0, title: song.album ?? '' }}
          artistName={song.artist}
          another={run.how}
          onReload={onDone}
          onClose={onClose}
        />
      </Suspense>,
      document.body,
    );
  }
  const title = t('common.playlists.getAnotherCopy', { defaultValue: 'Get another copy' });
  return (
    <DialogFrame
      open
      onOpenChange={(open) => !open && onClose()}
      className="smart-delete-modal"
      aria-label={title}
    >
      <div className="smart-delete-header">
        <h3>{title}</h3>
        <button
          type="button"
          className="smart-delete-close"
          aria-label={t('common.playlists.close', { defaultValue: 'Close' })}
          onClick={onClose}
        >
          ×
        </button>
      </div>
      <p className="smart-delete-desc">
        {t('common.playlists.keepsItsPlace', {
          defaultValue:
            '“{{title}}” keeps its place in your playlists. The file you have is replaced.',
          title: song.title,
        })}
      </p>
      <div className="smart-delete-options">
        <button
          type="button"
          className="smart-delete-option"
          disabled={busy}
          onClick={() => void go('auto')}
        >
          <div className="smart-delete-option-info">
            <div className="smart-delete-option-title">
              {t('common.playlists.findOneForMe', { defaultValue: 'Find one for me' })}
            </div>
            <div className="smart-delete-option-desc">
              {t('common.playlists.findOneForMeDesc', {
                defaultValue: "Takes the best file that isn't one this song came from before.",
              })}
            </div>
          </div>
        </button>
        <button
          type="button"
          className="smart-delete-option"
          disabled={busy}
          onClick={() => void go('pick')}
        >
          <div className="smart-delete-option-info">
            <div className="smart-delete-option-title">
              {t('common.playlists.chooseTheFile', { defaultValue: 'Choose the file' })}
            </div>
            <div className="smart-delete-option-desc">
              {t('common.playlists.chooseTheFileDesc', {
                defaultValue: "See everything that's out there, listen first, and pick one.",
              })}
            </div>
          </div>
        </button>
      </div>
    </DialogFrame>
  );
}
