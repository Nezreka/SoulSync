/**
 * The words for a duplicate copy's playlists, and the Keep Best summary the
 * confirm dialog shows (#2172). Pure, so the rules read the same in the
 * finding and in the dialog, and can be tested without a page.
 */
import { t as i18nT } from '@/i18n';

import type { KeepBestCopy } from './-tools.api';

import { listWords } from './-tools.finding-copy';

const quoted = (names: readonly string[]) => listWords(names.map((name) => `"${name}"`));

/** the playlists that still keep this copy after the plan */
export function playlistsLeft(copy: KeepBestCopy): string[] {
  const settled = new Set([
    ...copy.ignored_playlists,
    ...copy.playlists_covered,
    ...copy.playlist_moves,
  ]);
  return copy.playlists.filter((name) => !settled.has(name));
}

/** one line per thing worth saying about a copy's playlists */
export function copyPlaylistNotes(copy: KeepBestCopy): string[] {
  const notes: string[] = [];
  if (copy.action === 'keep') {
    if (copy.playlists.length) {
      notes.push(
        i18nT('tools.dups.notes.inKeep', {
          defaultValue: 'In {{playlists}}. Stays as it is.',
          playlists: quoted(copy.playlists),
        }),
      );
    }
    return notes;
  }
  if (copy.playlists_covered.length) {
    notes.push(
      i18nT('tools.dups.notes.inCovered', {
        defaultValue: 'In {{playlists}} with the kept copy, so no playlist loses the song.',
        playlists: quoted(copy.playlists_covered),
      }),
    );
  }
  if (copy.playlist_moves.length) {
    notes.push(
      i18nT('tools.dups.notes.moves', {
        defaultValue: 'Its entry in {{playlists}} moves to the kept copy, same place.',
        playlists: quoted(copy.playlist_moves),
      }),
    );
  }
  if (copy.ignored_playlists.length) {
    notes.push(
      i18nT('tools.dups.notes.ignored', {
        defaultValue: 'In {{playlists}}, which you set to never protect a copy.',
        playlists: quoted(copy.ignored_playlists),
      }),
    );
  }
  const left = playlistsLeft(copy);
  switch (copy.playlists_blocked) {
    case 'same_server_item':
      notes.push(
        i18nT('tools.dups.notes.sameServerItem', {
          defaultValue:
            "Your media server has one entry for both copies and SoulSync can't tell which file it plays, so this copy stays.",
        }),
      );
      break;
    case 'not_in_kept':
      notes.push(
        i18nT('tools.dups.notes.notInKept', {
          count: left.length,
          playlists: quoted(left),
          defaultValue_one:
            'Stays: it is in {{playlists}}, which the kept copy is not in. Turn on moving playlist entries to keep that playlist whole and remove it.',
          defaultValue_other:
            'Stays: it is in {{playlists}}, which the kept copy is not in. Turn on moving playlist entries to keep those playlists whole and remove it.',
        }),
      );
      break;
    case 'kept_not_on_server':
      notes.push(
        i18nT('tools.dups.notes.keptNotOnServer', {
          defaultValue:
            "Stays: the kept copy is not on your media server yet, so the entry in {{playlists}} can't move to it. Rescan the server, then try again.",
          playlists: quoted(left),
        }),
      );
      break;
    case 'move_failed':
      notes.push(
        i18nT('tools.dups.notes.moveFailed', {
          defaultValue: 'Stays: its entry in {{playlists}} could not be moved.',
          playlists: quoted(left),
        }),
      );
      break;
    default:
      break;
  }
  return notes;
}

const fileName = (path: string) => path.split(/[\\/]/).pop() || path;

/** what Keep Best will do, for the confirm dialog */
export function keepBestSummary(copies: readonly KeepBestCopy[]): string {
  const kept = copies.find((copy) => copy.action === 'keep');
  const removed = copies.filter((copy) => copy.action === 'remove');
  const stays = copies.filter((copy) => copy.action === 'protected');
  const parts: string[] = [];
  if (kept) {
    parts.push(
      i18nT('tools.dups.summary.keeps', {
        defaultValue: 'Keeps {{file}}.',
        file: fileName(kept.path),
      }),
    );
  }
  parts.push(
    removed.length
      ? i18nT('tools.dups.summary.movesRemoved', {
          count: removed.length,
          defaultValue_one: 'Moves {{count}} copy to recoverable quarantine.',
          defaultValue_other: 'Moves {{count}} copies to recoverable quarantine.',
        })
      : i18nT('tools.dups.summary.removesNothing', {
          defaultValue: 'Removes nothing: every other copy is protected.',
        }),
  );
  const moves = removed.flatMap((copy) => copy.playlist_moves);
  if (moves.length) {
    parts.push(
      i18nT('tools.dups.summary.points', {
        count: moves.length,
        playlists: quoted([...new Set(moves)]),
        defaultValue_one:
          'Points its entry in {{playlists}} at the kept copy first, in the same place.',
        defaultValue_other:
          'Points their entries in {{playlists}} at the kept copy first, in the same place.',
      }),
    );
  }
  if (stays.length) {
    parts.push(
      i18nT('tools.dups.summary.stays', {
        count: stays.length,
        defaultValue_one: '{{count}} copy stays, as listed.',
        defaultValue_other: '{{count}} copies stay, as listed.',
      }),
    );
  }
  return parts.join(' ');
}
