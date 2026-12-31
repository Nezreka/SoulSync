/**
 * under a playlist of yours: songs that would fit in it, each with why (it
 * sounds like one in there, its artist is like one in there). hear it, add
 * it, or ask for more. the same ones the main app suggests.
 */

import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { fetchPlaylistSuggestions, type SuggestedTrack } from '@/features/playlists/user-playlists';

import type { PlayItem } from '../../-engine/types';

import { remoteImage } from '../../-lib/images';
import { playlistEdits } from '../../-player.api';
import { PlayIcon, PlusIcon } from '../icons';
import { styles as k } from '../kit';
import { notify } from '../notice';
import { playItems } from '../playback/use-player';
import { RetryImg } from '../retry-img';
import m from './music.module.css';

const keyOf = (t: SuggestedTrack) =>
  `${t.lib2_track_id ?? ''}|${t.track_name}|${t.artist_name}`.toLowerCase();

function itemOf(t: SuggestedTrack): PlayItem | null {
  if (!t.lib2_track_id) return null;
  return {
    type: 'track',
    id: String(t.lib2_track_id),
    title: t.track_name,
    subtitle: t.artist_name,
    parentTitle: t.album_name || undefined,
    artwork: remoteImage(t.image_url),
    duration: t.duration_ms ? t.duration_ms / 1000 : null,
  };
}

export function PlaylistSuggestions({ playlistId }: { playlistId: number }) {
  const queryClient = useQueryClient();
  const found = useInfiniteQuery({
    queryKey: ['player', 'playlist-suggestions', playlistId],
    queryFn: ({ pageParam }) => fetchPlaylistSuggestions(playlistId, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => (last.more ? pages.length : undefined),
    // the list under your finger doesn't change because a song was added
    staleTime: Infinity,
    retry: false,
  });
  const [state, setState] = useState<Record<string, 'adding' | 'added'>>({});

  const seen = new Set<string>();
  const songs = (found.data?.pages ?? [])
    .flatMap((p) => p.tracks)
    .filter((t) => !seen.has(keyOf(t)) && seen.add(keyOf(t)));
  if (!songs.length) return null;

  const add = async (t: SuggestedTrack) => {
    const key = keyOf(t);
    const say = (now?: 'adding' | 'added') =>
      setState((all) => {
        const { [key]: _was, ...rest } = all;
        return now ? { ...rest, [key]: now } : rest;
      });
    say('adding');
    try {
      await playlistEdits.add(playlistId, [
        {
          title: t.track_name,
          artist: t.artist_name,
          album: t.album_name ?? null,
          duration_ms: t.duration_ms ?? null,
          lib2_track_id: t.lib2_track_id ?? null,
        },
      ]);
      say('added');
      await queryClient.invalidateQueries({ queryKey: ['player', 'playlist', playlistId] });
      await queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] });
    } catch {
      say();
      notify(`${t.track_name} couldn't be added. Try again in a moment`, 'error');
    }
  };

  return (
    <section className={m.fits} aria-label="Songs that would fit">
      <h2 className={m.fitsTitle}>Songs that would fit</h2>
      <ul className={m.fitsList}>
        {songs.map((t) => {
          const key = keyOf(t);
          const item = itemOf(t);
          const art = remoteImage(t.image_url);
          return (
            <li key={key} className={m.fitsRow}>
              <button
                type="button"
                className={m.fitsPlay}
                disabled={!item}
                aria-label={item ? `Play ${t.track_name}` : `${t.track_name}, not in your library`}
                onClick={() => item && playItems([item])}
                data-nav
              >
                {art ? <RetryImg src={art} alt="" loading="lazy" /> : null}
                {item ? <PlayIcon /> : null}
              </button>
              <span className={m.fitsText}>
                <span className={m.fitsName}>{t.track_name}</span>
                <span className={m.fitsSub}>{t.artist_name}</span>
              </span>
              <span className={m.fitsWhy}>
                {[t.reason, t.in_library ? null : 'Not in your library']
                  .filter(Boolean)
                  .join(' · ')}
              </span>
              <button
                type="button"
                className={k.btn}
                disabled={key in state}
                aria-label={
                  state[key] === 'added' ? `${t.track_name} added` : `Add ${t.track_name}`
                }
                onClick={() => void add(t)}
                data-nav
              >
                {state[key] === 'added' ? null : <PlusIcon />}
                {state[key] === 'added' ? 'Added' : 'Add'}
              </button>
            </li>
          );
        })}
      </ul>
      {found.hasNextPage ? (
        <button
          type="button"
          className={k.btn}
          disabled={found.isFetchingNextPage}
          onClick={() => void found.fetchNextPage()}
          data-nav
        >
          {found.isFetchingNextPage ? 'Looking…' : 'More like these'}
        </button>
      ) : null}
    </section>
  );
}
