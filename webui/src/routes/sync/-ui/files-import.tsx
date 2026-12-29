/**
 * Many playlist files, or a zip of them (#3156): read them all, tick, import.
 * A file nothing could be read from is named with the reason.
 */

import { useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import { type FilesRead, fileMirrorPayload, readPlaylistFiles } from '../-sync.files';
import { PickPlaylists } from './pick-playlists';

export function FilesImport({
  files,
  onClear,
  onImported,
  onNewPipe,
}: {
  files: File[];
  onClear: () => void;
  onImported: () => void;
  /** the zip turned out to be a NewPipe backup */
  onNewPipe: (file: File) => void;
}) {
  const { t } = useTranslation();
  const [read, setRead] = useState<FilesRead | null>(null);
  const [error, setError] = useState('');
  const [done, setDone] = useState(0);
  const newPipe = useRef(onNewPipe);
  newPipe.current = onNewPipe;

  useEffect(() => {
    let live = true;
    readPlaylistFiles(files, (n) => live && setDone(n))
      .then((found) => {
        if (!live) return;
        if (found.newpipe && files.length === 1) newPipe.current(files[0]);
        else setRead(found);
      })
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e)));
    return () => {
      live = false;
    };
  }, [files]);

  return (
    <div id="files-import-section">
      <div className="import-file-info-bar">
        <span className="import-file-info-filename">
          {files.length === 1
            ? files[0].name
            : t('sync.import.filesChosen', {
                count: files.length,
                defaultValue_one: '{{count}} file',
                defaultValue_other: '{{count}} files',
              })}
        </span>
        <span className="import-file-info-count" role="status">
          {read
            ? t('sync.import.playlistsFound', {
                count: read.playlists.length,
                defaultValue_one: '{{count}} playlist found',
                defaultValue_other: '{{count}} playlists found',
              })
            : error
              ? ''
              : t('sync.import.readingFiles', {
                  defaultValue: 'Reading {{done}} of {{count}}...',
                  done,
                  count: files.length,
                })}
        </span>
        <button
          type="button"
          className="import-file-clear-btn"
          title={t('sync.import.clearAndStartOver', { defaultValue: 'Clear and start over' })}
          onClick={onClear}
        >
          ✕
        </button>
      </div>

      {error && <div className="playlist-placeholder">{error}</div>}

      {read && read.playlists.length > 0 && (
        <PickPlaylists
          prefix="files-import"
          playlists={read.playlists.map((p) => ({ ...p, from: p.file }))}
          payload={fileMirrorPayload}
          importedText={(count) =>
            t('sync.import.importedFiles', {
              count,
              defaultValue_one: 'Imported {{count}} playlist',
              defaultValue_other: 'Imported {{count}} playlists',
            })
          }
          note={
            <p className="newpipe-import-note">
              {t('sync.import.filesUpdateInPlace', {
                defaultValue:
                  'Under Mirrored, the same file imported again updates the playlist it made.',
              })}
            </p>
          }
          onDone={(mine) => {
            onClear();
            if (!mine) onImported();
          }}
        />
      )}

      {read && read.unreadable.length > 0 && (
        <UnreadableFiles files={read.unreadable} open={read.playlists.length === 0} />
      )}
    </div>
  );
}

export function UnreadableFiles({
  files,
  open,
}: {
  files: { file: string; error: string }[];
  open?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <details className="files-import-unread" open={open}>
      <summary>
        {t('sync.import.couldntRead', {
          count: files.length,
          defaultValue_one: "{{count}} file couldn't be read",
          defaultValue_other: "{{count}} files couldn't be read",
        })}
      </summary>
      <ul>
        {files.map((f, i) => (
          // eslint-disable-next-line react/no-array-index-key
          <li key={`${f.file}-${i}`}>
            <b>{f.file}</b> {f.error}
          </li>
        ))}
      </ul>
    </details>
  );
}
