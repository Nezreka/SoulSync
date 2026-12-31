/**
 * The NewPipe branch of the import tab: read the backup, tick playlists,
 * mirror them. Re-importing a newer backup updates the same mirrors.
 */

import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { NewPipePlaylist } from '../-sync.newpipe';

import { newpipeMirrorPayload, parseNewPipeBackup } from '../-sync.newpipe';
import { PickPlaylists } from './pick-playlists';

type Phase =
  | { kind: 'reading' }
  | { kind: 'error'; message: string }
  | { kind: 'ready'; playlists: NewPipePlaylist[]; bookmarked: number };

export function NewPipeImport({
  file,
  onClear,
  onImported,
}: {
  file: File;
  onClear: () => void;
  onImported: () => void;
}) {
  const { t } = useTranslation();
  const [phase, setPhase] = useState<Phase>({ kind: 'reading' });

  useEffect(() => {
    let live = true;
    parseNewPipeBackup(file)
      .then((res) => {
        if (!live) return;
        if (!res.success) {
          setPhase({
            kind: 'error',
            message:
              res.error ||
              i18nT('sync.import.couldNotReadBackup', {
                defaultValue: 'Could not read that backup.',
              }),
          });
          return;
        }
        setPhase({
          kind: 'ready',
          playlists: res.playlists ?? [],
          bookmarked: res.bookmarked ?? 0,
        });
      })
      .catch((error: unknown) => {
        if (live)
          setPhase({
            kind: 'error',
            message:
              error instanceof Error
                ? error.message
                : i18nT('sync.import.couldNotReadBackup', {
                    defaultValue: 'Could not read that backup.',
                  }),
          });
      });
    return () => {
      live = false;
    };
  }, [file]);

  const playlists = phase.kind === 'ready' ? phase.playlists : [];
  const count = playlists.length;

  return (
    <div id="newpipe-import-section">
      <div className="import-file-info-bar">
        <span className="import-file-info-filename">{file.name}</span>
        <span className="import-file-info-count">
          {phase.kind === 'ready'
            ? t('sync.import.newpipeBackupCount', {
                count,
                defaultValue_one: 'NewPipe backup · {{count}} playlist',
                defaultValue_other: 'NewPipe backup · {{count}} playlists',
              })
            : phase.kind === 'reading'
              ? t('sync.import.readingNewpipe', {
                  defaultValue: 'Reading NewPipe backup...',
                })
              : ''}
        </span>
        <button
          type="button"
          className="import-file-clear-btn"
          title={t('sync.import.clearAndStartOver', {
            defaultValue: 'Clear and start over',
          })}
          onClick={onClear}
        >
          ✕
        </button>
      </div>

      {phase.kind === 'error' && <div className="playlist-placeholder">{phase.message}</div>}

      {phase.kind === 'ready' && count === 0 && (
        <div className="playlist-placeholder">
          {t('sync.import.backupNoLocalPlaylists', {
            defaultValue: 'This backup has no local playlists.',
          })}
        </div>
      )}

      {phase.kind === 'ready' && count > 0 && (
        <PickPlaylists
          prefix="newpipe-import"
          playlists={playlists}
          payload={newpipeMirrorPayload}
          importedText={(done) =>
            t('sync.import.importedNewpipe', {
              count: done,
              defaultValue_one: 'Imported {{count}} NewPipe playlist',
              defaultValue_other: 'Imported {{count}} NewPipe playlists',
            })
          }
          note={
            <p className="newpipe-import-note">
              {t('sync.import.newpipeUpdatesInPlace', {
                defaultValue: 'Playlists you imported from NewPipe before are updated in place.',
              })}
              {phase.bookmarked > 0 &&
                ` ${t('sync.import.newpipeBookmarked', {
                  count: phase.bookmarked,
                  defaultValue_one:
                    '{{count}} bookmarked YouTube playlist is only a link in the backup; add it from the YouTube tab.',
                  defaultValue_other:
                    '{{count}} bookmarked YouTube playlists are only a link in the backup; add those from the YouTube tab.',
                })}`}
            </p>
          }
          onDone={(mine) => {
            onClear();
            if (!mine) onImported();
          }}
        />
      )}
    </div>
  );
}
