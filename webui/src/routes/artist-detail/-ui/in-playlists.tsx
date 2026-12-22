/** in a delete dialog: which playlists have the songs that are going */

import { useEffect, useState } from 'react';

import styles from './in-playlists.module.css';

export interface DeletingWhat {
  track_ids?: number[];
  album_ids?: number[];
  artist_ids?: number[];
}

export interface PlaylistsHolding {
  /** yours, most songs first, at most 50 of them */
  playlists: { id: number; name: string; songs: number }[];
  total: number;
  /** other people's, only counted */
  others: number;
  /** more songs than were looked at */
  partial?: boolean;
}

const NAMED = 3;
const lists = (n: number) => `${n.toLocaleString()} playlist${n === 1 ? '' : 's'}`;

/** "In 5 of your playlists: Road trip, Gym, Kitchen and 2 more." */
export function holdingText(found: PlaylistsHolding, one: boolean): string {
  if (!found.total && !found.others) return '';
  const out: string[] = [];
  const least = found.partial ? 'at least ' : '';
  const start = (text: string) => `In ${least}${text}`;
  if (found.total) {
    const names = found.playlists.slice(0, NAMED).map((p) => p.name);
    const more = found.total - names.length;
    const said = more
      ? `${names.join(', ')} and ${more.toLocaleString()} more`
      : [names.slice(0, -1).join(', '), names.at(-1)].filter(Boolean).join(' and ');
    out.push(start(`${found.total.toLocaleString()} of your playlists: ${said}`));
    if (found.others) out.push(`${lists(found.others)} of other profiles too`);
  } else {
    out.push(start(`${lists(found.others)} of other profiles`));
  }
  const stays = one
    ? "It stays listed there but won't play."
    : "They stay listed there but won't play.";
  return `${out.join(', and ')}. ${stays}`;
}

export function InPlaylists({ what, one = false }: { what: DeletingWhat; one?: boolean }) {
  const [found, setFound] = useState<PlaylistsHolding | null>(null);
  const ask = JSON.stringify(what);
  useEffect(() => {
    let live = true;
    setFound(null);
    fetch('/api/library/v2/playlists-holding', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: ask,
    })
      .then((r) => (r.ok ? (r.json() as Promise<PlaylistsHolding>) : null))
      // it's a word of warning: without an answer the dialog works as it did
      .then((got) => live && setFound(got))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [ask]);
  const text = found ? holdingText(found, one) : '';
  return text ? (
    <p className={styles.note} role="status">
      {text}
    </p>
  ) : null;
}
