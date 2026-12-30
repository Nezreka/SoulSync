/**
 * a playlist that plays from someone else's soulsync server, by the link they
 * gave out. the list is read there every time it's opened, and nothing of it is
 * kept here: its songs go in the queue like the ones that aren't in the library.
 */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useEffect, useState } from 'react';

import { refusalText } from '@/app/api-client';

import { runtime } from '../-lib/format';
import {
  followedItems,
  followSongsQuery,
  hostOf,
  playlistFollowsQuery,
} from '../-lib/playlist-follows';
import { songCount } from '../-lib/playlists';
import { ShuffleIcon } from '../-ui/icons';
import { Empty, PlayButton, styles as k } from '../-ui/kit';
import { StopFollowing } from '../-ui/music/followed-playlists';
import f from '../-ui/music/followed-playlists.module.css';
import m from '../-ui/music/music.module.css';
import { PlaylistCover } from '../-ui/music/playlist-cover';
import { TrackList, type TrackRow } from '../-ui/music/track-list';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { getEngine, playItems } from '../-ui/playback/use-player';
import { useSections } from '../-ui/sections';

export const Route = createFileRoute('/player/music/shared/$followId')({
  component: FollowedPlaylistPage,
});

function FollowedPlaylistPage() {
  const id = Number(Route.useParams().followId);
  const navigate = useNavigate();
  const sections = useSections();
  const follows = useQuery({ ...playlistFollowsQuery(), enabled: sections.music });
  const known = follows.data?.find((x) => x.id === id);
  const list = useQuery({ ...followSongsQuery(id), enabled: known?.mode === 'stream' });
  const [stopping, setStopping] = useState(false);
  const [why, setWhy] = useState<string | null>(null);
  useEffect(() => {
    let here = true;
    setWhy(null);
    if (list.error)
      void refusalText(list.error, "That server didn't answer. Try again in a moment.").then(
        (words) => here && setWhy(words),
      );
    return () => {
      here = false;
    };
  }, [list.error]);

  if (!sections.music) return <NotPartOfProfile what="Music" single />;
  if (follows.isLoading || (known && list.isLoading))
    return <div className={k.skeleton} style={{ height: '50vh', marginTop: '2rem' }} />;
  if (!known || known.mode !== 'stream') return <NotFound what="Playlist" />;

  const follow = list.data?.follow ?? known;
  const songs = list.data?.songs ?? [];
  const queue = followedItems(follow, songs);
  const total = songs.reduce((n, x) => n + x.duration_ms, 0);
  const away = songs.length - queue.length;
  const cover = {
    name: follow.name,
    image_url: follow.cover ?? null,
    cover_tiles: [],
    liked: false,
  };

  // the queue has the songs that play, in the same order
  const items = queue.values();
  const rows: TrackRow[] = songs.map((x, i) => ({
    key: `${i}:${x.title}`,
    title: x.title,
    number: i + 1,
    trackId: null,
    artist: x.artist,
    album: x.album,
    duration: x.duration_ms ? x.duration_ms / 1000 : null,
    why: x.id === null ? "Their server doesn't have this one" : '',
    song: {
      title: x.title,
      artist: x.artist,
      album: x.album || null,
      duration_ms: x.duration_ms || null,
      lib2_track_id: null,
    },
    missing: x.id === null ? null : (items.next().value ?? null),
  }));

  return (
    <>
      <header className={m.plHero}>
        <div className={m.plBackdrop} aria-hidden="true">
          <PlaylistCover playlist={cover} size="hero" />
        </div>
        <PlaylistCover playlist={cover} size="hero" />
        <div className={m.plText}>
          <span className={m.plKicker}>Plays from {hostOf(follow.origin)}</span>
          <h1 className={m.plTitle}>{follow.name}</h1>
          {list.data?.description ? <p className={m.plAbout}>{list.data.description}</p> : null}
          {songs.length ? (
            <div className={m.plMeta}>
              <span>{songCount(songs.length)}</span>
              {total ? <span>{runtime(total / 1000)}</span> : null}
              {away ? <span>{away.toLocaleString()} not on their server</span> : null}
            </div>
          ) : null}
          <div className={m.plActions}>
            <PlayButton
              onPlay={queue.length ? () => playItems(queue) : undefined}
              why={
                list.isError
                  ? "Their server isn't answering right now."
                  : 'Nothing in this one plays right now.'
              }
            />
            <button
              type="button"
              className={k.btn}
              disabled={queue.length < 2}
              onClick={() => {
                playItems(queue, Math.floor(Math.random() * queue.length));
                getEngine().toggleShuffle();
              }}
              data-nav
            >
              <ShuffleIcon />
              Shuffle
            </button>
            {list.isError ? (
              <button
                type="button"
                className={k.btn}
                disabled={list.isFetching}
                onClick={() => void list.refetch()}
                data-nav
              >
                {list.isFetching ? 'Trying…' : 'Try again'}
              </button>
            ) : null}
            <button type="button" className={k.btn} onClick={() => setStopping(true)} data-nav>
              Stop following
            </button>
          </div>
          {why ? (
            <p className={f.trouble} role="status">
              {why}
            </p>
          ) : null}
        </div>
      </header>

      {songs.length ? (
        <TrackList
          rows={rows}
          label={`Songs in ${follow.name}`}
          showAlbum
          onPlay={(index) => {
            const item = rows[index]?.missing;
            if (item) playItems(queue, queue.indexOf(item));
          }}
        />
      ) : list.data ? (
        <Empty title="No songs in it right now">It fills up here when they add some.</Empty>
      ) : null}
      {stopping ? (
        <StopFollowing
          follow={follow}
          onClose={() => setStopping(false)}
          onDone={() =>
            void navigate({ to: '/player/music/playlists', search: { kind: 'shared' } })
          }
        />
      ) : null}
    </>
  );
}
