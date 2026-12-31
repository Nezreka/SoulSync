/**
 * favorites: albums and artists you want to keep an eye on, in your library
 * or not. the heart on their pages, the entry in a card's menu, and the
 * Favorites tab of the Music page. the same mark a music app's star sets. it
 * gets nothing by itself; what isn't here has a button for that.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { outIn } from '@/lib/out-in';
import { currentPlace } from '@/platform/place';
import { usePermMode } from '@/platform/shell/my-permissions';

import type { RailCard } from '../../-lib/rails';

import { libraryThumb, remoteImage } from '../../-lib/images';
import { HeartIcon } from '../icons';
import { Card, Empty, styles as s } from '../kit';
import { notify } from '../notice';
import {
  FAVORITES_KEY,
  favoriteIdsQuery,
  favoritesQuery,
  getFavorite,
  setFavorite,
  type FavoriteAlbum,
  type FavoriteArtist,
  type FavoriteKind,
} from './favorites-api';
import f from './favorites.module.css';

/** is it one of yours, and the way in and out. a friend's albums have their
 *  own numbers, so there's none of it at a friend's place */
export function useFavorite(kind: FavoriteKind | null, id: number | null) {
  const queryClient = useQueryClient();
  const offered = kind !== null && id !== null && Number.isInteger(id) && id > 0 && !currentPlace();
  const mine = useQuery({ ...favoriteIdsQuery(), enabled: offered });
  const [busy, setBusy] = useState(false);
  const on = offered && !!mine.data?.[kind].includes(id);
  const toggle = async () => {
    if (!offered || busy) return;
    setBusy(true);
    try {
      await setFavorite({ kind, id, on: !on });
      await queryClient.invalidateQueries({ queryKey: FAVORITES_KEY });
    } catch {
      notify('Couldn’t save that. Try again in a moment.', 'error');
    } finally {
      setBusy(false);
    }
  };
  return { offered: offered && !!mine.data, on, busy, toggle };
}

export function FavoriteButton({
  kind,
  id,
  title,
}: {
  kind: FavoriteKind;
  id: number;
  title: string;
}) {
  const favorite = useFavorite(kind, id);
  if (!favorite.offered) return null;
  return (
    <button
      type="button"
      className={s.btn}
      aria-pressed={favorite.on}
      aria-label={`${title} is a favorite`}
      title={favorite.on ? 'Take it out of your favorites' : 'Keep it in your favorites'}
      disabled={favorite.busy}
      onClick={() => void favorite.toggle()}
      data-nav
    >
      <span className={f.heart} data-on={favorite.on || undefined}>
        <HeartIcon filled={favorite.on} />
      </span>
      Favorite
    </button>
  );
}

const albumCard = (a: FavoriteAlbum): RailCard => ({
  key: a.id === null ? `x${a.catalogue_id}` : `al${a.id}`,
  title: a.title,
  subtitle: [a.artist, a.year].filter(Boolean).join(' · '),
  art: libraryThumb(a.image_url) ?? remoteImage(a.remote_image_url),
  href: a.id === null ? undefined : `/player/music/album/${a.id}`,
  play: a.here && a.id !== null ? { kind: 'album', id: a.id } : undefined,
  badge: outIn(a.release_date) || undefined,
  shape: 'square',
  muted: a.here ? undefined : 'Not in your library',
});

const artistCard = (a: FavoriteArtist): RailCard => ({
  key: a.id === null ? `x${a.catalogue_id}` : `ar${a.id}`,
  title: a.name,
  subtitle: a.albums ? `${a.albums} ${a.albums === 1 ? 'album' : 'albums'}` : undefined,
  art: libraryThumb(a.image_url) ?? remoteImage(a.remote_image_url),
  href: a.id === null ? undefined : `/player/music/artist/${a.id}`,
  shape: 'square',
  muted: a.here ? undefined : 'Not in your library',
});

function GetButton({ album }: { album: FavoriteAlbum }) {
  const mode = usePermMode('music');
  const [state, setState] = useState<'idle' | 'busy' | 'done'>('idle');
  if (mode === 'none') return null;
  const asks = mode === 'ask';
  const later = !!outIn(album.release_date);
  const get = async () => {
    setState('busy');
    try {
      const failed = await getFavorite(album);
      setState('done');
      if (failed) notify(`${failed} of its songs couldn’t be asked for.`, 'error');
    } catch {
      setState('idle');
      notify(`Couldn’t ask for ${album.title}. Try again in a moment.`, 'error');
    }
  };
  return (
    <button
      type="button"
      className={f.get}
      disabled={state !== 'idle'}
      aria-label={`${asks ? 'Request' : 'Get'} ${album.title}${later ? ' when it’s out' : ''}`}
      onClick={() => void get()}
      data-nav
    >
      {state === 'busy'
        ? 'Asking…'
        : state === 'done'
          ? asks
            ? 'Requested'
            : 'On your wishlist'
          : asks
            ? 'Request it'
            : later
              ? 'Get it when it’s out'
              : 'Get it'}
    </button>
  );
}

type Which = 'all' | 'here' | 'not-here';

/** the Music page's Favorites tab */
export function MusicFavorites() {
  const queryClient = useQueryClient();
  const favorites = useQuery(favoritesQuery());
  const [which, setWhich] = useState<Which>('all');
  if (favorites.isLoading) return <div className={s.skeleton} style={{ height: '40vh' }} />;
  if (!favorites.data)
    return <Empty title="Could not load your favorites">Try again in a moment.</Empty>;
  const { albums, artists } = favorites.data;
  if (!albums.length && !artists.length)
    return (
      <Empty title="No favorites yet">
        Press Favorite on an album or an artist to keep it here, whether you have it or not.
      </Empty>
    );
  const away = [...albums, ...artists].filter((x) => !x.here).length;
  const picks = away > 0 && away < albums.length + artists.length;
  const shows = (x: { here: boolean }) =>
    !picks || which === 'all' || x.here === (which === 'here');
  const drop = (kind: FavoriteKind, x: { id: number | null; catalogue_id?: number }) => [
    {
      label: 'Remove from Favorites',
      onSelect: () => {
        void setFavorite({
          kind,
          id: (x.id ?? x.catalogue_id)!,
          on: false,
          catalogue: x.id === null || undefined,
        })
          .then(() => queryClient.invalidateQueries({ queryKey: FAVORITES_KEY }))
          .catch(() => notify('Couldn’t save that. Try again in a moment.', 'error'));
      },
    },
  ];
  const shownAlbums = albums.filter(shows);
  const shownArtists = artists.filter(shows);
  return (
    <>
      {picks ? (
        <div className={f.picks} role="group" aria-label="Which favorites">
          {(
            [
              ['all', 'All'],
              ['here', 'In your library'],
              ['not-here', 'Not in your library'],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              className={s.filterPill}
              aria-pressed={which === key}
              onClick={() => setWhich(key)}
              data-nav
            >
              {label}
            </button>
          ))}
        </div>
      ) : null}
      {shownArtists.length ? (
        <section aria-label="Artists" className={f.group}>
          <h2 className={s.sectionTitle}>Artists</h2>
          <div className={s.grid} data-shape="square">
            {shownArtists.map((a) => {
              const card = artistCard(a);
              return (
                <div key={card.key} className={f.cell}>
                  <Card card={card} round actions={a.id === null ? drop('artist', a) : undefined} />
                </div>
              );
            })}
          </div>
        </section>
      ) : null}
      {shownAlbums.length ? (
        <section aria-label="Albums" className={f.group}>
          <h2 className={s.sectionTitle}>Albums</h2>
          <div className={s.grid} data-shape="square">
            {shownAlbums.map((a) => {
              const card = albumCard(a);
              return (
                <div key={card.key} className={f.cell}>
                  <Card card={card} actions={a.id === null ? drop('album', a) : undefined} />
                  {a.here ? null : <GetButton album={a} />}
                </div>
              );
            })}
          </div>
        </section>
      ) : null}
    </>
  );
}
