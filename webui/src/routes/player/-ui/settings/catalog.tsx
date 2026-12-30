/**
 * every settings section: where it sits in the list, what's inside, and
 * where its settings are saved (the same words the old badges used).
 */

import type { ReactNode } from 'react';

import {
  BellIcon,
  BookmarkIcon,
  CamcorderIcon,
  DownloadIcon,
  GearIcon,
  GridIcon,
  GuideIcon,
  InfoIcon,
  LanguageIcon,
  LaptopIcon,
  LinkIcon,
  ListIcon,
  MusicIcon,
  PeopleIcon,
  PhoneIcon,
  PlayIcon,
  PuzzleIcon,
  SparkIcon,
  TvIcon,
} from '../icons';

export type SectionId =
  | 'playback'
  | 'languages'
  | 'picture'
  | 'subtitles'
  | 'music'
  | 'look'
  | 'sidebar'
  | 'notifications'
  | 'watchlist'
  | 'sharing'
  | 'share-links'
  | 'plugins'
  | 'link'
  | 'computer'
  | 'setup'
  | 'downloads'
  | 'converting'
  | 'live-tv'
  | 'guide'
  | 'issues';

export type SectionGroup = 'you' | 'server';

export interface SectionInfo {
  id: SectionId;
  group: SectionGroup;
  icon: ReactNode;
  title: string;
  /** what's inside, in the list */
  inside: string;
  /** one line under the title */
  description: string;
  /** where it is saved */
  scope: string;
}

export const SECTION_IDS: readonly SectionId[] = [
  'playback',
  'languages',
  'picture',
  'subtitles',
  'music',
  'look',
  'sidebar',
  'notifications',
  'watchlist',
  'sharing',
  'share-links',
  'plugins',
  'link',
  'computer',
  'setup',
  'downloads',
  'converting',
  'live-tv',
  'guide',
  'issues',
];

export const isSectionId = (v: unknown): v is SectionId =>
  typeof v === 'string' && (SECTION_IDS as readonly string[]).includes(v);

export const DEFAULT_SECTION: SectionId = 'playback';

const YOU: SectionInfo[] = [
  {
    id: 'playback',
    group: 'you',
    icon: <PlayIcon />,
    title: 'Playback',
    inside: 'Autoplay, still watching, sharing',
    description:
      'What happens when an episode ends, and whether others can see what you are playing.',
    scope: 'All screens',
  },
  {
    id: 'languages',
    group: 'you',
    icon: <LanguageIcon />,
    title: 'Languages',
    inside: 'Audio and subtitles',
    description: 'What films and shows are spoken in, and when subtitles come on by themselves.',
    scope: 'All screens',
  },
  {
    id: 'picture',
    group: 'you',
    icon: <TvIcon />,
    title: 'Picture',
    inside: 'Quality, shape, brightness, trailers',
    description: 'How video looks on this browser, TV or phone. Each screen keeps its own.',
    scope: 'This screen',
  },
  {
    id: 'subtitles',
    group: 'you',
    icon: <ListIcon />,
    title: 'Subtitles',
    inside: 'Size, dark box',
    description:
      'How subtitles look on this screen. A TV across the room may want them bigger than a laptop.',
    scope: 'This screen',
  },
  {
    id: 'music',
    group: 'you',
    icon: <MusicIcon />,
    title: 'Music',
    inside: 'Quality, crossfade, gapless, visuals',
    description: 'How songs run into each other, what loads ahead, and the Now Playing backdrop.',
    scope: 'This screen',
  },
  {
    id: 'look',
    group: 'you',
    icon: <SparkIcon />,
    title: 'Look & feel',
    inside: 'Accent, poster cards, home rows',
    description: "Your highlight color, what movie and TV cards show, and your home page's rows.",
    scope: 'All screens',
  },
  {
    id: 'sidebar',
    group: 'you',
    icon: <GridIcon />,
    title: 'Sidebar',
    inside: "Your order and what's hidden",
    description:
      "Move the places in the sidebar and leave out the ones you don't use. A hidden place still opens from a link or search.",
    scope: 'This profile',
  },
  {
    id: 'notifications',
    group: 'you',
    icon: <BellIcon />,
    title: 'Notifications',
    inside: 'New episodes, films, quiet hours',
    description:
      'What the bell and your phone tell you about: new episodes of your shows, good films, requests and invites. Quiet hours and a daily digest keep it calm.',
    scope: 'This profile',
  },
  {
    id: 'watchlist',
    group: 'you',
    icon: <BookmarkIcon />,
    title: 'Watchlist sync',
    inside: 'Plex, Jellyfin, Emby',
    description:
      'Keep your watchlist in step with your own Plex watchlist or your Jellyfin or Emby favorites. Nothing is downloaded or asked for.',
    scope: 'This profile',
  },
  {
    id: 'sharing',
    group: 'you',
    icon: <PeopleIcon />,
    title: 'Reactions and sharing',
    inside: 'Reactions while watching, sending',
    description:
      'Whose reactions show while you watch, and whether people who send you something hear that you watched it.',
    scope: 'This profile',
  },
  {
    id: 'link',
    group: 'you',
    icon: <PhoneIcon />,
    title: 'Link a device',
    inside: 'Type the code a TV shows',
    description:
      'A TV or phone that shows a short code joins this server when you type that code here. No server address to type on a remote.',
    scope: 'This profile',
  },
];

const SERVER: SectionInfo[] = [
  {
    id: 'setup',
    group: 'server',
    icon: <GearIcon />,
    title: 'Setup & libraries',
    inside: 'Libraries, people, sidebar',
    description:
      'What everyone on this server sees: its name, its libraries, who sees which, and the sidebar.',
    scope: 'Admin',
  },
  {
    id: 'downloads',
    group: 'server',
    icon: <DownloadIcon />,
    title: 'Downloads',
    inside: 'Smaller copies, room',
    description:
      'Phones keep downloads, and the web player saves files to a computer. A smaller copy is made once by the server and kept for the next person who asks.',
    scope: 'Admin',
  },
  {
    id: 'converting',
    group: 'server',
    icon: <CamcorderIcon />,
    title: 'Converting',
    inside: 'GPU, how many at once, song cache',
    description:
      "Video a screen can't play is converted as it streams. Pick the GPU, how many run at once, and test it. Songs a browser can't play are converted once and kept.",
    scope: 'Admin',
  },
  {
    id: 'live-tv',
    group: 'server',
    icon: <TvIcon />,
    title: 'Live TV',
    inside: 'Antenna tuners, M3U, XMLTV',
    description:
      'Add an HDHomeRun antenna tuner or your own M3U playlist and XMLTV guide. Viewers on the same channel share a tuner.',
    scope: 'Admin',
  },
  {
    id: 'guide',
    group: 'server',
    icon: <GuideIcon />,
    title: 'Live guide',
    inside: 'Seasonal channels, retro commercials',
    description:
      'Holiday channels made from your library, and commercial breaks built into the guide’s clock, so every viewer sees the same spots and comes back to the next show in sync.',
    scope: 'Server-wide',
  },
  {
    id: 'issues',
    group: 'server',
    icon: <InfoIcon />,
    title: 'Reported issues',
    inside: 'Broken files, bad metadata',
    description:
      'Broken files, sync issues or bad metadata flagged from movies, episodes, YouTube, music, podcasts and audiobooks.',
    scope: 'Admin queue',
  },
];

/** a member's own reports sit with their things; the queue is the admin's */
const MY_REPORTS: SectionInfo = {
  ...SERVER.find((x) => x.id === 'issues')!,
  group: 'you',
  inside: 'What you flagged',
  description:
    'Files and details you flagged as broken. An admin looks at each one and marks it fixed.',
  scope: 'My reports',
};

/** for whoever an admin lets share one-time links */
const SHARE_LINKS: SectionInfo = {
  id: 'share-links',
  group: 'you',
  icon: <LinkIcon />,
  title: 'Shared links',
  inside: 'Links you gave people',
  description:
    'Links you gave people with no account. A one-time link opens once and lasts a day, one to a playlist stays until you end it. End one here and it stops playing for them.',
  scope: 'This profile',
};

/** when there are any */
const PLUGINS: SectionInfo = {
  id: 'plugins',
  group: 'you',
  icon: <PuzzleIcon />,
  title: 'Plugins',
  inside: 'On or off for you, and what they need to know',
  description:
    'Switch one off and it is gone for you: its rows, its page, its entries in menus and search. It doesn’t hear about your downloads, your playlists or what you play either. Others keep it.',
  scope: 'This profile',
};

/** the desktop app's own, only inside of it */
const COMPUTER: SectionInfo = {
  id: 'computer',
  group: 'you',
  icon: <LaptopIcon />,
  title: 'This computer',
  inside: 'Server, closing, updates',
  description:
    'The desktop app: which SoulSync it opens, what it does when you close it, and its updates.',
  scope: 'This computer',
};

export function sectionsFor(
  isAdmin: boolean,
  canShareLinks = isAdmin,
  plugins = false,
  inApp = false,
): SectionInfo[] {
  const you = YOU.flatMap((x) =>
    x.id === 'sharing'
      ? [x, ...(canShareLinks ? [SHARE_LINKS] : []), ...(plugins ? [PLUGINS] : [])]
      : [x],
  );
  if (inApp) you.push(COMPUTER);
  return isAdmin ? [...you, ...SERVER] : [...you, MY_REPORTS];
}

/** the section to show: the asked one when this person may see it */
export function pickSection(asked: SectionId | undefined, list: SectionInfo[]): SectionInfo {
  return list.find((x) => x.id === asked) ?? list.find((x) => x.id === DEFAULT_SECTION) ?? list[0];
}
