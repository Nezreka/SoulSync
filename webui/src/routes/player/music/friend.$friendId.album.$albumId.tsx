/**
 * an album at a friend's whose music is in your lists. a song you have too
 * plays from here, the others from there. visiting the friend's whole place
 * is another thing (the server's name in the sidebar).
 */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute } from '@tanstack/react-router';

import { runtime } from '../-lib/format';
import { libraryThumb } from '../-lib/images';
import {
  friendAlbumItems,
  friendAlbumQuery,
  friendArtistHref,
  useMergedFriends,
} from '../-lib/merged-friends';
import { songCount } from '../-lib/playlists';
import { CopyButton } from '../-ui/copy-button';
import { PlusIcon } from '../-ui/icons';
import { Hero, PlayButton, PlayerLink, styles as s } from '../-ui/kit';
import { openAddToPlaylist } from '../-ui/music/add-to-playlist';
import m from '../-ui/music/music.module.css';
import { TrackList, type TrackRow } from '../-ui/music/track-list';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { getEngine, playItems } from '../-ui/playback/use-player';
import { useSections } from '../-ui/sections';

export const Route = createFileRoute('/player/music/friend/$friendId/album/$albumId')({
  component: FriendAlbumPage,
});

function FriendAlbumPage() {
  const params = Route.useParams();
  const friendId = Number(params.friendId);
  const sections = useSections();
  const album = useQuery({
    ...friendAlbumQuery(friendId, Number(params.albumId)),
    enabled: sections.music && !sections.visiting,
  });
  // whether they answer changes while the page is open
  const now = useMergedFriends(sections.music).find((f) => f.id === friendId);

  if (!sections.music) return <NotPartOfProfile what="Music" single />;
  if (album.isLoading)
    return <div className={s.skeleton} style={{ height: '50vh', marginTop: '2rem' }} />;
  const a = album.data;
  if (!a) return <NotFound what="Album" />;

  const friend = now ?? a.friend;
  const queue = friendAlbumItems(a);
  const here = a.songs.filter((x) => x.track_id !== null).length;
  const total = a.songs.reduce((n, x) => n + (x.duration ?? 0), 0);
  const refs = a.songs.map((x) => ({
    title: x.title,
    artist: x.artist_name,
    album: a.title,
    duration_ms: x.duration,
    lib2_track_id: x.track_id,
  }));
  const rows: TrackRow[] = a.songs.map((x, i) => ({
    key: String(x.id),
    title: x.title,
    number: x.track_number ?? i + 1,
    trackId: x.track_id,
    artist: x.artist_name !== a.artist_name ? x.artist_name : undefined,
    duration: x.duration ? x.duration / 1000 : null,
    explicit: x.explicit,
    // the page says where they are
    why: '',
    song: refs[i],
    missing: x.track_id === null ? queue[i] : null,
  }));

  return (
    <>
      <Hero
        backdrop={a.image_url}
        poster={a.image_url}
        posterShape="square"
        kicker={`At ${friend.name}`}
        title={a.title}
        meta={
          <>
            {a.artist_id ? (
              <PlayerLink
                href={friendArtistHref(friend.id, a.artist_id)}
                className={s.railMore}
                data-nav
              >
                {a.artist_name}
              </PlayerLink>
            ) : (
              <span>{a.artist_name}</span>
            )}
            {a.year ? <span>{a.year}</span> : null}
            <span>{songCount(a.songs.length)}</span>
            {total ? <span>{runtime(total / 1000)}</span> : null}
            {here ? <span>{here.toLocaleString()} in your library too</span> : null}
          </>
        }
        actions={
          <>
            <PlayButton onPlay={() => playItems(queue)} />
            <PlayButton
              label="Shuffle"
              primary={false}
              onPlay={() => {
                playItems(queue, Math.floor(Math.random() * queue.length));
                getEngine().toggleShuffle();
              }}
            />
            <CopyButton
              kind="album"
              id={String(a.id)}
              title={a.title}
              from={{ id: friend.id, name: friend.name }}
            />
            <button
              type="button"
              className={s.btn}
              onClick={() => openAddToPlaylist(refs)}
              data-nav
            >
              <PlusIcon />
              Add to playlist
            </button>
          </>
        }
      />
      {friend.online ? null : (
        <p className={m.plNote} role="status">
          {friend.name} isn&apos;t answering right now. Songs play from there again when it does.
        </p>
      )}
      <div className={m.albumTrackCard}>
        <TrackList
          label={`Songs on ${a.title}`}
          rows={rows.map((r) => ({ ...r, art: libraryThumb(a.image_url) }))}
          onPlay={(index) => playItems(queue, index)}
        />
      </div>
    </>
  );
}
