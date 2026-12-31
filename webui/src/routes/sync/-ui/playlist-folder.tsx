/**
 * The watched folder (#3156): files dropped into it become playlists by
 * themselves, one after the other. It's a folder on the server, so only
 * admins see this.
 */

import { useCallback, useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';
import { useMyPermissions } from '@/platform/shell/my-permissions';

import {
  type PlaylistFolder,
  fetchPlaylistFolder,
  lookIntoPlaylistFolder,
  savePlaylistFolder,
} from '../-sync.files';
import { UnreadableFiles } from './files-import';
import card from './import-card.module.css';
import ui from './playlists.module.css';

const LOOK_AGAIN_MS = 5000;

export function PlaylistFolderCard() {
  const { isAdmin } = useMyPermissions();
  return isAdmin ? <FolderCard /> : null;
}

function FolderCard() {
  const { t } = useTranslation();
  const [folder, setFolder] = useState<PlaylistFolder | null>(null);
  const [path, setPath] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    fetchPlaylistFolder()
      .then((now) => {
        if (!live || typeof now.path !== 'string') return;
        setFolder(now);
        setPath(now.path);
      })
      // no answer: the page works without this card
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);

  const on = folder?.on === true;
  useEffect(() => {
    if (!on) return;
    const timer = window.setInterval(() => {
      if (document.hidden) return;
      fetchPlaylistFolder()
        .then(setFolder)
        .catch(() => undefined);
    }, LOOK_AGAIN_MS);
    return () => window.clearInterval(timer);
  }, [on]);

  const run = useCallback(async (work: Promise<PlaylistFolder>) => {
    setBusy(true);
    setError('');
    try {
      const now = await work;
      setFolder(now);
      setPath(now.path);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, []);

  if (!folder) return null;
  const problem = error || folder.problem;
  const changed = path.trim() !== folder.path;

  return (
    <section className={card.folder} aria-labelledby="playlist-folder-title">
      <div className={card.folderHead}>
        <div>
          <h4 id="playlist-folder-title">
            {t('sync.import.folderTitle', { defaultValue: 'Watched folder' })}
          </h4>
          <p>
            {t('sync.import.folderWhat', {
              defaultValue:
                'Drop playlist files or a zip in here and each one becomes a playlist under Mirrored, one after the other. Files move to "processed", or to "failed" with the reason beside them.',
            })}
          </p>
        </div>
        <label className={ui.switch}>
          <input
            type="checkbox"
            role="switch"
            aria-labelledby="playlist-folder-title"
            checked={on}
            disabled={busy}
            onChange={(e) => void run(savePlaylistFolder(e.target.checked, path.trim()))}
          />
          <span />
        </label>
      </div>
      <form
        className={card.folderPath}
        onSubmit={(e) => {
          e.preventDefault();
          void run(savePlaylistFolder(on, path.trim()));
        }}
      >
        <input
          type="text"
          className="import-file-name-input"
          aria-label={t('sync.import.folderPath', { defaultValue: 'Folder on the server' })}
          placeholder={folder.default}
          value={path}
          spellCheck={false}
          onChange={(e) => setPath(e.target.value)}
        />
        {changed ? (
          <button type="submit" className={card.importAll} disabled={busy}>
            {t('sync.import.folderSave', { defaultValue: 'Save' })}
          </button>
        ) : (
          on && (
            <button
              type="button"
              className={card.importAll}
              disabled={busy}
              onClick={() => void run(lookIntoPlaylistFolder())}
            >
              {t('sync.import.folderLook', { defaultValue: 'Look now' })}
            </button>
          )
        )}
      </form>
      {problem && (
        <p className={card.stale} role="alert">
          {problem}
        </p>
      )}
      {on && !problem && (
        <p className={card.folderState} role="status">
          {folder.now
            ? t('sync.import.folderNow', { defaultValue: 'Reading {{file}}', file: folder.now })
            : folder.waiting > 0
              ? t('sync.import.folderWaiting', {
                  count: folder.waiting,
                  defaultValue_one: '{{count}} file waiting',
                  defaultValue_other: '{{count}} files waiting',
                })
              : t('sync.import.folderEmpty', { defaultValue: 'Nothing waiting' })}
          {folder.done > 0 &&
            ` · ${t('sync.import.folderDone', {
              count: folder.done,
              defaultValue_one: '{{count}} imported',
              defaultValue_other: '{{count}} imported',
            })}`}
        </p>
      )}
      {on && folder.failed.length > 0 && <UnreadableFiles files={folder.failed} />}
    </section>
  );
}
