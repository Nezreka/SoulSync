/** an artist at a friend's whose music is in your lists: every album they have there */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute } from '@tanstack/react-router';

import { friendAlbumCard, friendArtistQuery, useMergedFriends } from '../-lib/merged-friends';
import { CardGrid, Hero, styles as s } from '../-ui/kit';
import m from '../-ui/music/music.module.css';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { useSections } from '../-ui/sections';

export const Route = createFileRoute('/player/music/friend/$friendId/artist/$artistId')({
  component: FriendArtistPage,
});

function FriendArtistPage() {
  const params = Route.useParams();
  const friendId = Number(params.friendId);
  const sections = useSections();
  const artist = useQuery({
    ...friendArtistQuery(friendId, Number(params.artistId)),
    enabled: sections.music && !sections.visiting,
  });
  const now = useMergedFriends(sections.music).find((f) => f.id === friendId);

  if (!sections.music) return <NotPartOfProfile what="Music" single />;
  if (artist.isLoading)
    return <div className={s.skeleton} style={{ height: '50vh', marginTop: '2rem' }} />;
  const a = artist.data;
  if (!a) return <NotFound what="Artist" />;
  const friend = now ?? a.friend;

  return (
    <>
      <Hero
        backdrop={a.image_url}
        poster={a.image_url}
        posterShape="square"
        posterRound
        kicker={`At ${friend.name}`}
        title={a.name}
        meta={
          <span>
            {a.albums.length} album{a.albums.length === 1 ? '' : 's'}
          </span>
        }
      />
      {friend.online ? null : (
        <p className={m.plNote} role="status">
          {friend.name} isn&apos;t answering right now. Songs play from there again when it does.
        </p>
      )}
      <CardGrid
        shape="square"
        cards={a.albums.map((x) => ({
          ...friendAlbumCard({ ...x, artist_name: null, friend }),
          // every one is there: the page says so once
          from: undefined,
          ...(x.here ? { have: 'In your library too' } : {}),
        }))}
      />
    </>
  );
}
