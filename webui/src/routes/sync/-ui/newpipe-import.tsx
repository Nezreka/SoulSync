/**
 * The NewPipe branch of the import tab: read the backup, tick playlists,
 * mirror them. Re-importing a newer backup updates the same mirrors.
 */

import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { NewPipePlaylist } from '../-sync.newpipe';

import { postMirrorPlaylist } from '../-sync.api';
import { importDestination } from '../-sync.destination';
import { keepAsMine } from '../-sync.importer';
import { newpipeImportable, newpipeMirrorPayload, parseNewPipeBackup } from '../-sync.newpipe';
import { useImportLanding } from './use-importer';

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
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [importing, setImporting] = useState(false);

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
        const playlists = res.playlists ?? [];
        setPhase({ kind: 'ready', playlists, bookmarked: res.bookmarked ?? 0 });
        setPicked(new Set(playlists.filter(newpipeImportable).map((p) => p.id)));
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

  const landing = useImportLanding();

  const toggle = (id: string) =>
    setPicked((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const importPicked = async () => {
    if (phase.kind !== 'ready') return;
    const chosen = phase.playlists.filter((p) => picked.has(p.id));
    if (chosen.length === 0) return;
    setImporting(true);
    const failed: string[] = [];
    const mine = importDestination() === 'mine';
    // one at a time: each is a full mirror write, and a failure names its playlist
    for (const playlist of chosen) {
      try {
        if (mine) {
          await keepAsMine(newpipeMirrorPayload(playlist));
          continue;
        }
        const res = await postMirrorPlaylist(newpipeMirrorPayload(playlist));
        if (res.success === false || res.error) failed.push(playlist.name);
      } catch {
        failed.push(playlist.name);
      }
    }
    setImporting(false);
    const done = chosen.length - failed.length;
    if (done > 0) {
      window.showToast?.(
        t('sync.import.importedNewpipe', {
          count: done,
          defaultValue_one: 'Imported {{count}} NewPipe playlist',
          defaultValue_other: 'Imported {{count}} NewPipe playlists',
        }),
        failed.length ? 'warning' : 'success',
      );
    }
    if (failed.length) {
      window.showToast?.(
        t('sync.import.couldntImportNames', {
          defaultValue: "Couldn't import: {{names}}",
          names: failed.join(', '),
        }),
        'error',
      );
      return;
    }
    onClear();
    if (mine && landing.showMine) landing.showMine();
    else onImported();
  };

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
        <>
          <div className="import-file-preview-table-wrap">
            <table className="import-file-preview-table" id="newpipe-import-table">
              <thead>
                <tr>
                  <th aria-label={t('sync.import.import', { defaultValue: 'Import' })} />
                  <th>{t('sync.import.playlistColumn', { defaultValue: 'Playlist' })}</th>
                  <th>{t('sync.import.tracksColumn', { defaultValue: 'Tracks' })}</th>
                </tr>
              </thead>
              <tbody>
                {playlists.map((p) => {
                  const importable = newpipeImportable(p);
                  return (
                    <tr key={p.id} className={importable ? '' : 'invalid-row'}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={t('sync.import.importNamed', {
                            defaultValue: 'Import {{name}}',
                            name: p.name,
                          })}
                          checked={picked.has(p.id)}
                          disabled={!importable || importing}
                          onChange={() => toggle(p.id)}
                        />
                      </td>
                      <td>{p.name}</td>
                      <td>
                        {importable
                          ? p.track_count
                          : t('sync.import.empty', { defaultValue: 'empty' })}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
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
          <div className="import-file-action-bar">
            <button
              type="button"
              className="import-file-import-btn"
              id="newpipe-import-btn"
              disabled={picked.size === 0 || importing}
              onClick={() => void importPicked()}
            >
              {importing
                ? t('sync.import.importing', { defaultValue: 'Importing...' })
                : t('sync.import.importPlaylistCount', {
                    count: picked.size,
                    defaultValue_one: 'Import {{count}} playlist',
                    defaultValue_other: 'Import {{count}} playlists',
                  })}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
