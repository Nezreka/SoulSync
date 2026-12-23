/**
 * several songs of a playlist at once (core/playlists/bulk_edit.py): take them
 * out, to the top or the end, copied or moved to another playlist. one save,
 * an answer for each song, and one undo.
 *
 * the playlists page and the player both run their edits through editSongs, so
 * they say the same thing about the same outcome.
 */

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

const songs = (n: number) => `${n.toLocaleString()} ${n === 1 ? 'song' : 'songs'}`;

/** what happened, in a line. ``title`` is the one song's, when it was one */
export function batchText(action: BatchAction, result: BatchResult, title?: string): string {
  const { counts } = result;
  const done = (counts.removed ?? 0) + (counts.moved ?? 0) + (counts.copied ?? 0);
  const there = counts.already_there ?? 0;
  const gone = counts.gone ?? 0;
  const hidden = counts.hidden ?? 0;
  const name = result.to?.name ?? 'the playlist';
  const what = title && done === 1 ? title : songs(done);
  if (!done) {
    if (there) return `Already in ${name}`;
    if (hidden) return 'Explicit songs are hidden for this profile';
    return gone > 1
      ? "Those songs aren't in this playlist any more"
      : "That song isn't in this playlist any more";
  }
  const parts = [
    {
      remove: `Took out ${what}`,
      top: `Moved ${what} to the top`,
      bottom: `Moved ${what} to the end`,
      copy: `Copied ${what} to ${name}`,
      move: `Moved ${what} to ${name}`,
    }[action],
  ];
  if (there)
    parts.push(
      action === 'move'
        ? `${there.toLocaleString()} ${there === 1 ? 'was' : 'were'} already there and stayed here`
        : `${there.toLocaleString()} ${there === 1 ? 'was' : 'were'} already there`,
    );
  if (hidden) parts.push(`${songs(hidden)} hidden for this profile stayed`);
  if (gone) parts.push(`${gone.toLocaleString()} had already gone`);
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
    say(err instanceof Error ? err.message : "Couldn't change the playlist", 'error');
    await changed();
    return null;
  }
  const { undo } = result;
  let act: SayAction | null = null;
  if (undo) {
    act = {
      label: 'Undo',
      run: () => {
        undoSongs(undo)
          .then(() => say('Put back the way it was', 'success'))
          .catch((err: unknown) =>
            say(err instanceof Error ? err.message : "Couldn't undo that", 'error'),
          )
          .finally(() => void changed());
      },
    };
  } else if (to && result.counts.already_there) {
    act = {
      label: action === 'move' ? 'Move anyway' : 'Copy anyway',
      run: () => void editSongs({ ...edit, anyway: true }),
    };
  }
  const nothing = !result.counts.removed && !result.counts.moved && !result.counts.copied;
  say(batchText(action, result, title), nothing ? 'info' : 'success', act);
  await changed();
  return result;
}
