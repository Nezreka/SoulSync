/**
 * songs dragged to a playlist in the sidebar: a row, the ticked rows together,
 * or a whole album by its card. what's carried sits in the drag itself, so it
 * also arrives in another window of the player.
 */

import type { SongRef } from '../-player.api';

const SONGS = 'application/x-soulsync-songs';
const ALBUM = 'application/x-soulsync-album';
const ALBUM_PAGE = /\/player\/music\/album\/(\d+)(?:[?#]|$)/;

export type Carried = { songs: SongRef[] } | { album: string };

/** a finger scrolls and holds for the menu, only a mouse drags */
export const dragsHere = () =>
  typeof window !== 'undefined' && !!window.matchMedia?.('(pointer: fine)').matches;

/** what hangs at the mouse: the song's name, or how many */
function chip(e: DragEvent, text: string) {
  if (!e.dataTransfer?.setDragImage) return;
  const el = document.createElement('div');
  el.textContent = text;
  el.dataset.songDrag = '';
  document.body.append(el);
  e.dataTransfer.setDragImage(el, -12, -8);
  // the browser takes its picture right after this
  window.setTimeout(() => el.remove(), 0);
}

export function carrySongs(e: DragEvent, songs: SongRef[], moves: boolean) {
  if (!songs.length || !e.dataTransfer) return;
  e.dataTransfer.effectAllowed = moves ? 'copyMove' : 'copy';
  e.dataTransfer.setData(SONGS, JSON.stringify(songs));
  e.dataTransfer.setData('text/plain', songs.map((x) => `${x.artist} - ${x.title}`).join('\n'));
  if (!moves || songs.length > 1)
    chip(e, songs.length > 1 ? `${songs.length} songs` : songs[0].title);
}

/** an album's card is a link, and a link is dragged by itself: it only has to
 *  say which album it is */
export function carryAlbum(e: DragEvent) {
  const link = (e.target as Element | null)?.closest?.('a[href]');
  const album = ALBUM_PAGE.exec(link?.getAttribute('href') ?? '')?.[1];
  if (!album || !e.dataTransfer || e.dataTransfer.types.includes(SONGS)) return;
  e.dataTransfer.effectAllowed = 'copyLink';
  e.dataTransfer.setData(ALBUM, album);
}

/** while it's over something only the kind can be read, not what it is */
export const carries = (data: DataTransfer) =>
  data.types.includes(SONGS) || data.types.includes(ALBUM);

export function carriedIn(data: DataTransfer): Carried | null {
  const album = data.getData(ALBUM);
  if (/^\d+$/.test(album)) return { album };
  try {
    const songs = JSON.parse(data.getData(SONGS)) as SongRef[];
    return Array.isArray(songs) && songs.length ? { songs } : null;
  } catch {
    return null;
  }
}
