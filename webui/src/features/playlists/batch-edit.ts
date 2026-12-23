/**
 * several songs of a playlist at once (core/playlists/bulk_edit.py): take them
 * out, to the top or the end, copied or moved to another playlist. one save,
 * an answer for each song, and one undo.
 *
 * the playlists page and the player both run their edits through editSongs, so
 * they say the same thing about the same outcome.
 */

import { t as i18nT } from '@/i18n';

import { json, send } from './user-playlists';

/** where a song was, and which one: its row's source_track_id. a page that's
 *  behind never hits the song that took its place */
export interface PickedSong {
  position: number;
  key: string;
}

export type BatchAction = 'remove' | 'top' | 'bottom' | 'copy' | 'move';

export type SongOutcome = 'removed' | 'moved' | 'copied' | 'already_there' | 'gone' | 'hidden';

export interface BatchResult {
  songs: { position: number; outcome: SongOutcome }[];
  counts: Partial<Record<SongOutcome, number>>;
  track_count: number;
  /** the playlist they went to */
  to?: { id: number; name: string; track_count: number };
  /** hand it back to undoSongs. null: nothing changed */
  undo: string | null;
}

export async function batchEdit(
  playlistId: number,
  action: BatchAction,
  songs: readonly PickedSong[],
  to?: number,
  anyway = false,
): Promise<BatchResult> {
  return send(
    `/api/user-playlists/${playlistId}/tracks/batch`,
    json('POST', {
      action,
      songs,
      ...(to === undefined ? {} : { to }),
      ...(anyway ? { allow_duplicates: true } : {}),
    }),
  );
}

export async function undoSongs(token: string): Promise<{ playlists: number[] }> {
  return send('/api/user-playlists/undo', json('POST', { undo: token }));
}

const songs = (n: number) =>
  i18nT('common.playlists.songsCount', {
    count: n,
    formatted: n.toLocaleString(),
    defaultValue_one: '{{formatted}} song',
    defaultValue_other: '{{formatted}} songs',
  });

/** what happened, in a line. ``title`` is the one song's, when it was one */
export function batchText(action: BatchAction, result: BatchResult, title?: string): string {
  const { counts } = result;
  const done = (counts.removed ?? 0) + (counts.moved ?? 0) + (counts.copied ?? 0);
  const there = counts.already_there ?? 0;
  const gone = counts.gone ?? 0;
  const hidden = counts.hidden ?? 0;
  const name =
    result.to?.name ?? i18nT('common.playlists.thePlaylist', { defaultValue: 'the playlist' });
  const what = title && done === 1 ? title : songs(done);
  if (!done) {
    if (there)
      return i18nT('common.playlists.alreadyIn', {
        defaultValue: 'Already in {{name}}',
        name,
      });
    if (hidden)
      return i18nT('common.playlists.explicitHidden', {
        defaultValue: 'Explicit songs are hidden for this profile',
      });
    return gone > 1
      ? i18nT('common.playlists.notInPlaylistMany', {
          defaultValue: "Those songs aren't in this playlist any more",
        })
      : i18nT('common.playlists.notInPlaylistOne', {
          defaultValue: "That song isn't in this playlist any more",
        });
  }
  const parts = [
    {
      remove: i18nT('common.playlists.tookOut', { defaultValue: 'Took out {{what}}', what }),
      top: i18nT('common.playlists.movedTop', {
        defaultValue: 'Moved {{what}} to the top',
        what,
      }),
      bottom: i18nT('common.playlists.movedEnd', {
        defaultValue: 'Moved {{what}} to the end',
        what,
      }),
      copy: i18nT('common.playlists.copiedTo', {
        defaultValue: 'Copied {{what}} to {{name}}',
        what,
        name,
      }),
      move: i18nT('common.playlists.movedTo', {
        defaultValue: 'Moved {{what}} to {{name}}',
        what,
        name,
      }),
    }[action],
  ];
  if (there)
    parts.push(
      action === 'move'
        ? i18nT('common.playlists.alreadyThereMove', {
            count: there,
            formatted: there.toLocaleString(),
            defaultValue_one: '{{formatted}} was already there and stayed here',
            defaultValue_other: '{{formatted}} were already there and stayed here',
          })
        : i18nT('common.playlists.alreadyThere', {
            count: there,
            formatted: there.toLocaleString(),
            defaultValue_one: '{{formatted}} was already there',
            defaultValue_other: '{{formatted}} were already there',
          }),
    );
  if (hidden)
    parts.push(
      i18nT('common.playlists.hiddenStayed', {
        count: hidden,
        formatted: hidden.toLocaleString(),
        defaultValue_one: '{{formatted}} song hidden for this profile stayed',
        defaultValue_other: '{{formatted}} songs hidden for this profile stayed',
      }),
    );
  if (gone)
    parts.push(
      i18nT('common.playlists.hadGone', {
        formatted: gone.toLocaleString(),
        defaultValue: '{{formatted}} had already gone',
      }),
    );
  return parts.join('. ');
}

export interface SayAction {
  label: string;
  run: () => void;
}
export type Say = (
  text: string,
  kind: 'success' | 'info' | 'error',
  action?: SayAction | null,
) => void;

export interface EditSongs {
  playlistId: number;
  action: BatchAction;
  songs: readonly PickedSong[];
  /** the one song's title, for the line that says what happened */
  title?: string;
  to?: { id: number; name: string };
  /** put a song in even when it looks like it's there already */
  anyway?: boolean;
  say: Say;
  /** the lists changed: show them again. also runs after an undo */
  changed: () => unknown;
}

/** do it, say what happened with Undo (or "anyway") beside it, and refresh.
 *  null when it didn't save. */
export async function editSongs(edit: EditSongs): Promise<BatchResult | null> {
  const { playlistId, action, songs: picked, title, to, anyway, say, changed } = edit;
  let result: BatchResult;
  try {
    result = await batchEdit(playlistId, action, picked, to?.id, anyway);
  } catch (err) {
    say(
      err instanceof Error
        ? err.message
        : i18nT('common.playlists.changeFailed', { defaultValue: "Couldn't change the playlist" }),
      'error',
    );
    await changed();
    return null;
  }
  const { undo } = result;
  let act: SayAction | null = null;
  if (undo) {
    act = {
      label: i18nT('common.playlists.undo', { defaultValue: 'Undo' }),
      run: () => {
        undoSongs(undo)
          .then(() =>
            say(
              i18nT('common.playlists.putBack', { defaultValue: 'Put back the way it was' }),
              'success',
            ),
          )
          .catch((err: unknown) =>
            say(
              err instanceof Error
                ? err.message
                : i18nT('common.playlists.undoFailed', { defaultValue: "Couldn't undo that" }),
              'error',
            ),
          )
          .finally(() => void changed());
      },
    };
  } else if (to && result.counts.already_there) {
    act = {
      label:
        action === 'move'
          ? i18nT('common.playlists.moveAnyway', { defaultValue: 'Move anyway' })
          : i18nT('common.playlists.copyAnyway', { defaultValue: 'Copy anyway' }),
      run: () => void editSongs({ ...edit, anyway: true }),
    };
  }
  const nothing = !result.counts.removed && !result.counts.moved && !result.counts.copied;
  say(batchText(action, result, title), nothing ? 'info' : 'success', act);
  await changed();
  return result;
}
