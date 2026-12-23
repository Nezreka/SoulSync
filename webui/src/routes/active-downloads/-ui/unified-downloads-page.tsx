/**
 * The unified Downloads page: music + video in ONE place.
 *
 * The Music | Video switch lives in the header now (dl-header.tsx). This page
 * owns its state: which side is showing (deep-linkable via ?media=, the old
 * /video-downloads route redirects here with media=video) and how many
 * downloads each side has moving, so the switch can show the other side's
 * count without you going over there.
 */

import { useNavigate } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useState } from 'react';

import { useSideOff } from '@/platform/features';
import { fetchGamesDownloads } from '@/routes/games/-games.api';

import type { DownloadsMedia, DownloadsMediaState } from './dl-header';

import { fetchVideoDownloads } from '../-vdl.api';
import { vdlIsActive } from '../-vdl.helpers';
import { Route } from '../route';
import { ActiveDownloadsPage } from './active-downloads-page';
import { DownloadsMediaContext } from './dl-header';
import { GamesDownloadsView } from './games-downloads-view';
import { VideoDownloadsView } from './video-downloads-view';

export type { DownloadsMedia };

/** How often the hidden video side is counted while you're on music. */
export const OTHER_SIDE_POLL_MS = 10_000;

export function UnifiedDownloadsPage() {
  const { media } = Route.useSearch();
  const navigate = useNavigate();
  // a side that is off for the whole server (#2783) isn't asked for its count
  const videoOff = useSideOff('video');
  const gamesOff = useSideOff('games');
  const [active, setActive] = useState<Record<DownloadsMedia, number | null>>(() => ({
    music:
      typeof window.__soulsyncMusicActiveDownloads === 'number'
        ? window.__soulsyncMusicActiveDownloads
        : null,
    video: null,
    games: null,
  }));

  const reportActive = useCallback((side: DownloadsMedia, count: number) => {
    setActive((prev) => (prev[side] === count ? prev : { ...prev, [side]: count }));
  }, []);

  const setMedia = useCallback(
    (next: DownloadsMedia) => {
      if (next === media) return;
      void navigate({ to: '/active-downloads', search: { media: next } });
    },
    [media, navigate],
  );

  // music: the status push already carries the server-side total (core.js)
  useEffect(() => {
    const onPush = (e: Event) => {
      const n = (e as CustomEvent<number>).detail;
      if (typeof n === 'number') reportActive('music', n);
    };
    document.addEventListener('soulsync:music-active-downloads', onPush);
    return () => document.removeEventListener('soulsync:music-active-downloads', onPush);
  }, [reportActive]);

  // video: nothing pushes it, so count it gently while it's the hidden side
  useEffect(() => {
    if (media === 'video' || videoOff) return undefined;
    let alive = true;
    const count = async () => {
      if (document.hidden) return;
      try {
        const data = await fetchVideoDownloads();
        if (alive && data.downloads) {
          reportActive('video', data.downloads.filter((d) => vdlIsActive(d.status)).length);
        }
      } catch {
        // video side unavailable — leave count as-is
      }
    };
    void count();
    const timer = setInterval(() => void count(), OTHER_SIDE_POLL_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [media, videoOff, reportActive]);

  // games: gently count active games downloads when hidden (409 setup-incomplete is quiet)
  useEffect(() => {
    if (media === 'games' || gamesOff) return undefined;
    let alive = true;
    const count = async () => {
      if (document.hidden) return;
      try {
        // only the counts are read: ask for one row, not the whole list
        const data = await fetchGamesDownloads({ limit: 1, jobLimit: 1 });
        if (alive && data.counts) {
          reportActive('games', data.counts.active);
        }
      } catch {
        // setup incomplete or games API unavailable — stay quiet
      }
    };
    void count();
    const timer = setInterval(() => void count(), OTHER_SIDE_POLL_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [media, gamesOff, reportActive]);

  const value = useMemo<DownloadsMediaState>(
    () => ({ media, setMedia, active, reportActive }),
    [media, setMedia, active, reportActive],
  );

  return (
    <DownloadsMediaContext.Provider value={value}>
      <div className="page-shell pgf-shell adl-unified">
        {media === 'video' ? (
          <VideoDownloadsView />
        ) : media === 'games' ? (
          <GamesDownloadsView />
        ) : (
          <ActiveDownloadsPage />
        )}
      </div>
    </DownloadsMediaContext.Provider>
  );
}
