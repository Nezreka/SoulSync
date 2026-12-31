/**
 * the player's sections and who sees them. a section follows the profile's
 * media access (the same permission rows the manager uses), so a music-only
 * profile never sees a Movies entry, and a page it can't open is never a
 * link. the server refuses anyway; this keeps the nav honest.
 */

import type { ReactNode } from 'react';

import { useQuery } from '@tanstack/react-query';

import { useSidesOff } from '@/platform/features';
import { currentPlace } from '@/platform/place';
import { useHasAccess, useMyPermissions, usePermNotOff } from '@/platform/shell/my-permissions';

import { useMyPlugins } from '../-lib/plugins';
import { sharedHereQuery } from '../-player.api';
import {
  BookIcon,
  GamepadIcon,
  GuideIcon,
  HomeIcon,
  MovieIcon,
  MusicIcon,
  PeopleIcon,
  PlaylistIcon,
  PuzzleIcon,
  PodcastIcon,
  TvIcon,
  StarIcon,
  WatchlistIcon,
  YoutubeIcon,
} from './icons';

export interface SectionAccess {
  music: boolean;
  movies: boolean;
  tv: boolean;
  /** youtube and the video catalog ride on either video kind */
  video: boolean;
  podcasts: boolean;
  audiobooks: boolean;
  games: boolean;
  isAdmin: boolean;
  /** a profile other servers can see (music.social, off for children) */
  friends?: boolean;
  /** a plugin has a page of its own */
  plugins?: boolean;
  /** at a friend's place: only what they share, and nothing about you */
  visiting: boolean;
}

/** the pages there are at a friend's place */
const AT_A_FRIENDS = new Set(['/player', '/player/movies', '/player/tv', '/player/music']);

export const navFor = (access: SectionAccess): NavEntry[] =>
  NAV.filter((e) => e.visible(access) && (!access.visiting || AT_A_FRIENDS.has(e.to)));

export function useSections(): SectionAccess {
  // a side off for the whole server (#2783) leaves the nav, admins' too
  const off = useSidesOff();
  const music = useHasAccess('music') && !off.includes('music');
  const videoOn = !off.includes('video');
  const movies = useHasAccess('movies') && videoOn;
  const tv = useHasAccess('tv') && videoOn;
  const podcasts = useHasAccess('podcasts') && !off.includes('podcasts');
  const audiobooks = useHasAccess('books') && !off.includes('audiobooks');
  const games = useHasAccess('games') && !off.includes('games');
  const { isAdmin } = useMyPermissions();
  const friends = usePermNotOff('music.social') && music;
  const plugins = useMyPlugins().some((p) => p.page);
  const visiting = currentPlace() !== null;
  // what the friend shares, already held to what this profile may see
  const shared = useQuery({ ...sharedHereQuery(), enabled: visiting }).data;
  if (visiting) {
    const got = {
      music: music && (shared?.music ?? false),
      movies: movies && (shared?.movies ?? false),
      tv: tv && (shared?.tv ?? false),
    };
    return {
      ...got,
      video: got.movies || got.tv,
      podcasts: false,
      audiobooks: false,
      games: false,
      isAdmin: false,
      visiting,
    };
  }
  const video = movies || tv;
  return {
    visiting,
    music,
    movies,
    tv,
    video,
    podcasts,
    audiobooks,
    games,
    isAdmin,
    friends,
    plugins,
  };
}

// 'foot': drawn at the bottom of the sidebar with Users & Downloads and
// Settings, not in the groups above (still in the phone's More sheet)
export type NavGroup = 'main' | 'watch' | 'listen' | 'play' | 'foot';

export const NAV_GROUPS: { id: NavGroup; label?: string }[] = [
  { id: 'main' },
  { id: 'watch', label: 'Watch' },
  { id: 'listen', label: 'Listen' },
  { id: 'play', label: 'Play' },
];

export interface NavEntry {
  to: string;
  label: string;
  group: NavGroup;
  /** a shorter label for the phone tab bar */
  short?: string;
  icon: ReactNode;
  exact?: boolean;
  /** other paths that belong to it (a single playlist's page is under Playlists) */
  also?: string[];
  /** one of the phone's few tabs; the rest sit under More */
  tab?: boolean;
  visible: (access: SectionAccess) => boolean;
}

export const NAV: NavEntry[] = [
  {
    to: '/player',
    label: 'Home',
    group: 'main',
    icon: <HomeIcon />,
    exact: true,
    tab: true,
    visible: () => true,
  },
  {
    to: '/player/guide',
    label: 'Guide',
    group: 'main',
    icon: <GuideIcon />,
    tab: true,
    visible: (a) => a.video || a.music,
  },
  {
    to: '/player/calendar',
    label: 'Calendar',
    group: 'main',
    icon: (
      <svg
        width="18"
        height="18"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <rect x="3" y="4" width="18" height="18" rx="2" ry="2" />
        <line x1="16" y1="2" x2="16" y2="6" />
        <line x1="8" y1="2" x2="8" y2="6" />
        <line x1="3" y1="10" x2="21" y2="10" />
      </svg>
    ),
    visible: (a) => a.video,
  },
  {
    to: '/player/watchlist',
    label: 'Watchlist',
    group: 'main',
    icon: <WatchlistIcon />,
    visible: (a) => a.video,
  },
  {
    to: '/player/ratings',
    label: 'Your ratings',
    short: 'Ratings',
    group: 'foot',
    icon: <StarIcon />,
    visible: () => true,
  },
  {
    to: '/player/watching',
    label: 'Watching now',
    short: 'Now',
    group: 'main',
    icon: <PeopleIcon />,
    visible: () => true,
  },
  {
    to: '/player/social',
    label: 'Friends',
    short: 'Friends',
    group: 'main',
    icon: <PeopleIcon />,
    also: ['/player/social/'],
    visible: (a) => a.friends ?? false,
  },

  {
    to: '/player/movies',
    label: 'Movies',
    group: 'watch',
    icon: <MovieIcon />,
    tab: true,
    visible: (a) => a.movies,
  },
  {
    to: '/player/tv',
    label: 'TV',
    group: 'watch',
    icon: <TvIcon />,
    tab: true,
    visible: (a) => a.tv,
  },
  {
    to: '/player/youtube',
    label: 'YouTube',
    group: 'watch',
    icon: <YoutubeIcon />,
    visible: (a) => a.video,
  },
  {
    to: '/player/video-playlists',
    label: 'Video playlists',
    short: 'Playlists',
    group: 'watch',
    icon: <PlaylistIcon />,
    visible: (a) => a.video,
  },
  {
    to: '/player/music',
    label: 'Music',
    group: 'listen',
    icon: <MusicIcon />,
    tab: true,
    visible: (a) => a.music,
  },
  {
    to: '/player/music/playlists',
    label: 'Playlists',
    group: 'listen',
    also: ['/player/music/playlist', '/player/music/discover'],
    icon: <PlaylistIcon />,
    visible: (a) => a.music,
  },

  {
    to: '/player/podcasts',
    label: 'Podcasts',
    group: 'listen',
    icon: <PodcastIcon />,
    visible: (a) => a.podcasts,
  },
  {
    to: '/player/audiobooks',
    label: 'Audiobooks',
    group: 'listen',
    short: 'Books',
    icon: <BookIcon />,
    visible: (a) => a.audiobooks,
  },
  {
    to: '/player/plugins',
    label: 'Plugins',
    group: 'play',
    icon: <PuzzleIcon />,
    visible: (a) => a.plugins ?? false,
  },
  {
    to: '/player/games',
    label: 'Games',
    group: 'play',
    icon: <GamepadIcon />,
    visible: (a) => a.games,
  },
];
