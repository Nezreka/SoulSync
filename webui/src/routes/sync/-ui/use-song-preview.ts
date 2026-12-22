/**
 * hearing one song of a playlist that isn't in SoulSync yet: your own file when
 * you have the song, otherwise it's looked up and played the way a search
 * result is. the sheet covers the player, so its row pauses it too.
 */

import { useEffect, useRef, useState } from 'react';

import { useNowPlaying } from '../../../features/playback/use-now-playing';
import { resolvePlaylist } from '../../../features/playlists/play-playlist';
import { streamSearchTrack } from '../../search/-search.actions';

export interface HeardSong {
  name: string;
  artist: string;
  album: string;
  durationMs: number | null;
}

async function playSong(song: HeardSong): Promise<void> {
  const mine = await resolvePlaylist([
    { track_name: song.name, artist_name: song.artist, album_name: song.album },
  ]);
  if (mine?.owned && window.playTrackList) {
    const out = await window.playTrackList(mine.rows, song.name);
    if (!out || out.status === 'played' || out.status === 'superseded') return;
  }
  await streamSearchTrack({
    name: song.name,
    artist: song.artist,
    album: song.album,
    duration_ms: song.durationMs ?? 0,
  });
}

export function useSongPreview() {
  /** the row being looked up: one at a time, a search takes a while */
  const [finding, setFinding] = useState<number | null>(null);
  /** the row the player is on */
  const [on, setOn] = useState<number | null>(null);
  const row = useRef<number | null>(null);
  const { playing } = useNowPlaying();

  useEffect(() => {
    // a song that starts while one is looked up is that one; any other is
    // somebody else's, and the row lets go of the player
    const changed = (event: Event) =>
      setOn((event as CustomEvent<unknown>).detail ? row.current : null);
    window.addEventListener('ss:now-playing', changed);
    return () => window.removeEventListener('ss:now-playing', changed);
  }, []);

  const press = async (index: number, song: HeardSong) => {
    if (index === on) {
      window.togglePlayback?.();
      return;
    }
    if (finding !== null) return;
    row.current = index;
    setFinding(index);
    try {
      await playSong(song);
    } finally {
      row.current = null;
      setFinding(null);
    }
  };

  return { finding, on, playing, press };
}
