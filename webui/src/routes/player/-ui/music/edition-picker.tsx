/**
 * an album's other editions, right under its name: the standard one, the
 * deluxe, the anniversary reissue. each is an album of its own with its own
 * page; this is the way between them.
 */

import type { AlbumEdition } from '../../-player.api';

import { PlayerLink } from '../kit';
import f from './favorites.module.css';

export function EditionPicker({
  albumId,
  editions,
}: {
  albumId: number;
  editions: AlbumEdition[];
}) {
  if (editions.length < 2) return null;
  return (
    <nav className={f.editions} aria-label="Editions of this album">
      {editions.map((e) => (
        <PlayerLink
          key={e.id}
          href={`/player/music/album/${e.id}`}
          className={f.edition}
          aria-current={e.id === albumId ? 'page' : undefined}
          data-away={e.here ? undefined : ''}
          title={e.here ? e.title : `${e.title} (not in your library)`}
          data-nav
        >
          {e.label}
          {e.note ? <small>{e.note}</small> : e.songs ? <small>{e.songs} songs</small> : null}
        </PlayerLink>
      ))}
    </nav>
  );
}
