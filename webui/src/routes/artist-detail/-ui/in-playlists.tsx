/** in a delete dialog: which playlists have the songs that are going */

import { useEffect, useState } from 'react';

import { t as i18nT } from '@/i18n';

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
const lists = (n: number) =>
  i18nT('artist.inPlaylists.playlistCount', {
    count: n,
    n: n.toLocaleString(),
    defaultValue_one: '{{n}} playlist',
    defaultValue_other: '{{n}} playlists',
  });

/** "In 5 of your playlists: Road trip, Gym, Kitchen and 2 more." */
export function holdingText(found: PlaylistsHolding, one: boolean): string {
  if (!found.total && !found.others) return '';
  const out: string[] = [];
  const partial = Boolean(found.partial);
  if (found.total) {
    const names = found.playlists.slice(0, NAMED).map((p) => p.name);
    const more = found.total - names.length;
    const said = more
      ? i18nT('artist.inPlaylists.namesAndMore', {
          defaultValue: '{{names}} and {{more}} more',
          names: names.join(', '),
          more: more.toLocaleString(),
        })
      : names.length > 1
        ? i18nT('artist.inPlaylists.namesAnd', {
            defaultValue: '{{head}} and {{last}}',
            head: names.slice(0, -1).join(', '),
            last: names.at(-1) ?? '',
          })
        : (names[0] ?? '');
    const count = found.total.toLocaleString();
    out.push(
      partial
        ? i18nT('artist.inPlaylists.yourPlaylistsPartial', {
            defaultValue: 'In at least {{count}} of your playlists: {{said}}',
            count,
            said,
          })
        : i18nT('artist.inPlaylists.yourPlaylists', {
            defaultValue: 'In {{count}} of your playlists: {{said}}',
            count,
            said,
          }),
    );
    if (found.others)
      out.push(
        i18nT('artist.inPlaylists.othersToo', {
          defaultValue: '{{lists}} of other profiles too',
          lists: lists(found.others),
        }),
      );
  } else {
    out.push(
      partial
        ? i18nT('artist.inPlaylists.otherProfilesPartial', {
            defaultValue: 'In at least {{lists}} of other profiles',
            lists: lists(found.others),
          })
        : i18nT('artist.inPlaylists.otherProfiles', {
            defaultValue: 'In {{lists}} of other profiles',
            lists: lists(found.others),
          }),
    );
  }
  const what =
    out.length > 1
      ? i18nT('artist.inPlaylists.join', {
          defaultValue: '{{a}}, and {{b}}',
          a: out[0],
          b: out[1],
        })
      : (out[0] ?? '');
  return one
    ? i18nT('artist.inPlaylists.messageOne', {
        defaultValue: "{{what}}. It stays listed there but won't play.",
        what,
      })
    : i18nT('artist.inPlaylists.messageMany', {
        defaultValue: "{{what}}. They stay listed there but won't play.",
        what,
      });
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
