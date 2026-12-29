/** "add to library" for the songs a playlist keeps out of it. an import takes a
 *  moment: the list is asked again until they're in */

import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';

import type { PlaylistDetail } from '../../-player.api';

import { keepApartSongs } from '../../-lib/apart-songs';
import { songCount } from '../../-lib/playlists';
import { notify } from '../notice';

const LOOK_AGAIN_MS = 4000;
const LOOK_TIMES = 15;

export function useKeepApart(playlist: PlaylistDetail | undefined) {
  const queryClient = useQueryClient();
  const [asked, setAsked] = useState<ReadonlySet<number>>(new Set());
  const looks = useRef(0);
  const id = playlist?.id;
  const waiting = playlist?.songs.some((x) => x.apart && asked.has(x.apart)) ?? false;

  useEffect(() => {
    if (!waiting || id === undefined) return;
    const timer = setInterval(() => {
      if (++looks.current > LOOK_TIMES) {
        // it didn't get in: the button is there again
        setAsked(new Set());
        return;
      }
      void queryClient.invalidateQueries({ queryKey: ['player', 'playlist', id] });
    }, LOOK_AGAIN_MS);
    return () => clearInterval(timer);
  }, [waiting, id, queryClient]);

  const keep = useCallback(async (songs: readonly number[], title?: string) => {
    if (!songs.length) return;
    looks.current = 0;
    setAsked((had) => new Set([...had, ...songs]));
    try {
      await keepApartSongs({ songs: [...songs] });
      notify(`Adding ${title ?? songCount(songs.length)} to your library`);
    } catch {
      setAsked((had) => new Set([...had].filter((n) => !songs.includes(n))));
      notify("Couldn't add that. Try again.", 'error');
    }
  }, []);
  return { asked, keep };
}
