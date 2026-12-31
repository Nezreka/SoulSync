/**
 * a song's own two buttons where it plays: the heart (Liked Songs, the
 * playlist every music app pins first) and add to playlist. full screen now
 * playing adds the song's radio and a sonic adventure from it (journeys).
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { currentPlace } from '@/platform/place';
import { usePermMode } from '@/platform/shell/my-permissions';

import type { PlayItem } from '../../-engine/types';

import { songFromItem } from '../../-lib/playlists';
import { playlistEdits, playlistsQuery } from '../../-player.api';
import { DownloadIcon, HeartIcon, PlusIcon, SendIcon, SparkIcon } from '../icons';
import s from '../playback/playback.module.css';
import { openAddToPlaylist } from './add-to-playlist';
import { getSong } from './get-song';
import { openAdventure, startRadio } from './sonic-adventure';

/** is it in your Liked Songs, and the way in and out of them */
export function useLike(item: PlayItem) {
  const song = songFromItem(item);
  const queryClient = useQueryClient();
  const lists = useQuery({ ...playlistsQuery(), enabled: !!song });
  const liked = lists.data?.yours.find((p) => p.liked) ?? null;
  const key = ['player', 'playlist-membership', song ? `${song.artist}|${song.title}` : ''];
  const membership = useQuery({
    queryKey: key,
    queryFn: () => playlistEdits.membership([song!]),
    enabled: !!song,
    staleTime: 60_000,
  });
  const [busy, setBusy] = useState(false);
  const isLiked = !!liked && (membership.data?.playlists[String(liked.id)] ?? 0) > 0;

  const toggle = async () => {
    if (!song) return;
    setBusy(true);
    try {
      if (isLiked) await playlistEdits.unlike([song]);
      else await playlistEdits.like([song]);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['player', 'playlist-membership'] }),
        queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] }),
        liked
          ? queryClient.invalidateQueries({ queryKey: ['player', 'playlist', liked.id] })
          : null,
      ]);
    } finally {
      setBusy(false);
    }
  };
  return { song, isLiked, busy, toggle };
}

/** a song that isn't in the library can be fetched, once, by whoever may */
export function useFetchSong(item: PlayItem) {
  const mayGet = usePermMode('music') !== 'none';
  const [got, setGot] = useState<string | null>(null);
  return {
    offered: !!item.missing && mayGet,
    asked: got === item.id,
    fetch: () => {
      setGot(item.id);
      void getSong(item).then((ok) => ok || setGot(null));
    },
  };
}

/** radio and a journey start from a song of the library you're in */
export const startsJourneys = (item: PlayItem) =>
  item.type === 'track' && !item.missing && !currentPlace();

export function SongActions({ item, journeys = false }: { item: PlayItem; journeys?: boolean }) {
  const { song, isLiked, busy, toggle } = useLike(item);
  const missing = useFetchSong(item);
  if (!song) return null;
  return (
    <span className={s.songActions}>
      <button
        type="button"
        className={s.ctl}
        data-on={isLiked ? 'true' : undefined}
        aria-pressed={isLiked}
        aria-label={isLiked ? 'Take out of Liked Songs' : 'Add to Liked Songs'}
        title={isLiked ? 'In your Liked Songs' : 'Like'}
        disabled={busy}
        onClick={() => void toggle()}
        data-nav
      >
        <HeartIcon filled={isLiked} />
      </button>
      <button
        type="button"
        className={s.ctl}
        aria-label="Add to playlist"
        title="Add to playlist"
        onClick={() => openAddToPlaylist([song])}
        data-nav
      >
        <PlusIcon />
      </button>
      {missing.offered ? (
        <button
          type="button"
          className={s.ctl}
          aria-label={`Get ${item.title}`}
          title="Get it for your library"
          disabled={missing.asked}
          onClick={missing.fetch}
          data-nav
        >
          <DownloadIcon />
        </button>
      ) : null}
      {journeys && startsJourneys(item) ? (
        <>
          <button
            type="button"
            className={s.ctl}
            aria-label="Start radio from this song"
            title="Start radio"
            onClick={() => void startRadio(item)}
            data-nav
          >
            <SparkIcon />
          </button>
          <button
            type="button"
            className={s.ctl}
            aria-label="Sonic adventure from this song"
            title="Sonic adventure"
            onClick={() => openAdventure(item)}
            data-nav
          >
            <SendIcon />
          </button>
        </>
      ) : null}
    </span>
  );
}
