/**
 * Playlists read out of a backup or a pile of files: tick the ones you want,
 * then they go in one after the other.
 */

import { type ReactNode, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { MirrorPayload } from '../-sync.import';

import { postMirrorPlaylist } from '../-sync.api';
import { importDestination } from '../-sync.destination';
import { keepAsMine } from '../-sync.importer';
import { useImportLanding } from './use-importer';

export interface Pickable {
  id: string;
  name: string;
  track_count: number;
  /** said under the name, when it isn't the same */
  from?: string;
}

export function PickPlaylists<T extends Pickable>({
  prefix,
  playlists,
  payload,
  importedText,
  note,
  onDone,
}: {
  /** the table's and the button's id start with it */
  prefix: string;
  playlists: T[];
  payload: (playlist: T) => MirrorPayload;
  importedText: (count: number) => string;
  note?: ReactNode;
  /** everything ticked is in */
  onDone: (mine: boolean) => void;
}) {
  const { t } = useTranslation();
  // an empty playlist has nothing to mirror, and can't overwrite a full one
  const importable = playlists.filter((p) => p.track_count > 0);
  const [picked, setPicked] = useState(() => new Set(importable.map((p) => p.id)));
  const [at, setAt] = useState<number | null>(null);
  const landing = useImportLanding();
  const importing = at !== null;
  const all = importable.length > 0 && picked.size === importable.length;

  const toggle = (id: string) =>
    setPicked((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const importPicked = async () => {
    const chosen = playlists.filter((p) => picked.has(p.id));
    if (chosen.length === 0) return;
    const failed: T[] = [];
    const mine = importDestination() === 'mine';
    // one at a time: each is a full mirror write, and a failure names its playlist
    for (const [i, playlist] of chosen.entries()) {
      setAt(i + 1);
      try {
        if (mine) {
          await keepAsMine(payload(playlist));
          continue;
        }
        const res = await postMirrorPlaylist(payload(playlist));
        if (res.success === false || res.error) failed.push(playlist);
      } catch {
        failed.push(playlist);
      }
    }
    setAt(null);
    const done = chosen.length - failed.length;
    if (done > 0) window.showToast?.(importedText(done), failed.length ? 'warning' : 'success');
    if (failed.length) {
      window.showToast?.(
        t('sync.import.couldntImportNames', {
          defaultValue: "Couldn't import: {{names}}",
          names: failed.map((p) => p.name).join(', '),
        }),
        'error',
      );
      // what's in is in: the button is for the rest
      setPicked(new Set(failed.map((p) => p.id)));
      return;
    }
    onDone(mine && Boolean(landing.showMine));
    if (mine) landing.showMine?.();
  };

  return (
    <>
      <div className="import-file-preview-table-wrap">
        <table className="import-file-preview-table" id={`${prefix}-table`}>
          <thead>
            <tr>
              <th>
                <input
                  type="checkbox"
                  aria-label={t('sync.import.pickAll', { defaultValue: 'All playlists' })}
                  checked={all}
                  ref={(box) => {
                    if (box) box.indeterminate = picked.size > 0 && !all;
                  }}
                  disabled={importing || importable.length === 0}
                  onChange={() => setPicked(new Set(all ? [] : importable.map((p) => p.id)))}
                />
              </th>
              <th>{t('sync.import.playlistColumn', { defaultValue: 'Playlist' })}</th>
              <th>{t('sync.import.tracksColumn', { defaultValue: 'Tracks' })}</th>
            </tr>
          </thead>
          <tbody>
            {playlists.map((p) => {
              const usable = p.track_count > 0;
              return (
                <tr key={p.id} className={usable ? '' : 'invalid-row'}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={t('sync.import.importNamed', {
                        defaultValue: 'Import {{name}}',
                        name: p.name,
                      })}
                      checked={picked.has(p.id)}
                      disabled={!usable || importing}
                      onChange={() => toggle(p.id)}
                    />
                  </td>
                  <td title={p.from}>{p.name}</td>
                  <td>
                    {usable ? p.track_count : t('sync.import.empty', { defaultValue: 'empty' })}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {note}
      <div className="import-file-action-bar">
        <button
          type="button"
          className="import-file-import-btn"
          id={`${prefix}-btn`}
          disabled={picked.size === 0 || importing}
          onClick={() => void importPicked()}
        >
          {importing
            ? t('sync.import.importingOf', {
                defaultValue: 'Importing {{at}} of {{count}}...',
                at,
                count: picked.size,
              })
            : t('sync.import.importPlaylistCount', {
                count: picked.size,
                defaultValue_one: 'Import {{count}} playlist',
                defaultValue_other: 'Import {{count}} playlists',
              })}
        </button>
      </div>
    </>
  );
}
