/**
 * Universal More menu for every media card, row and page in /player (movies,
 * shows, seasons, episodes, albums, tracks, audiobooks, podcasts, YouTube,
 * home videos). Right-click, a long press or a ⋯ <MoreButton> opens it.
 * Mounted once in PlayerShell via <ContextMenuHost />, which also holds the
 * download and report sheets its items open.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';

import { type LeftOutThing, useLeftOut } from '@/features/left-out/left-out';
import { currentPlace } from '@/platform/place';
import { useMyPermissions, usePermOn } from '@/platform/shell/my-permissions';

import type { PlayItem } from '../-engine/types';
import type { DownloadItemType } from '../-lib/downloads';
import type { ShareItem } from '../-player.types';

import { resumeFrom } from '../-engine/resume';
import { addSongs, listeningRoom, playsElsewhere } from '../-lib/listening';
import { usePlaysMissing } from '../-lib/missing-songs';
import { GROUP_OF, offlineSettingsQuery, type GroupType } from '../-lib/offline';
import { albumItems, bookItem, episodeItems, movieItem } from '../-lib/play-items';
import { pressedOn, useMyPlugins } from '../-lib/plugins';
import { radioSetOf } from '../-lib/radio';
import { backdropUrl } from '../-lib/rails';
import { SHARE_LINKS_PERMISSION, shareLinkFor } from '../-lib/share-links';
import {
  addToWatchlist,
  albumQuery,
  booksQuery,
  markWatched,
  movieDetailQuery,
  progressLookupQuery,
  removeFromWatchlist,
  showDetailQuery,
  watchlistQuery,
  type InfoItemType,
  type SongRef,
} from '../-player.api';
import { openAddToVideoPlaylist } from './add-to-video-playlist';
import m from './context-menu.module.css';
import { COPIED_AS, COPIES_KEY, copyHome, copyKindOf, useCopying } from './copy-button';
import { DownloadSheet } from './download-sheet';
import {
  CheckIcon,
  DownloadIcon,
  HeartIcon,
  InfoIcon,
  LinkIcon,
  MoreIcon,
  PeopleIcon,
  PlayIcon,
  PuzzleIcon,
  PlusIcon,
  SendIcon,
  ShuffleIcon,
  SparkIcon,
  TagIcon,
  TasteIcon,
  WatchlistIcon,
  XIcon,
} from './icons';
import { openItemInfo } from './item-info';
import { openAddToPlaylist } from './music/add-to-playlist';
import { useFavorite } from './music/favorites';
import { openInPicard } from './music/picard-sheet';
import { openAdventure, startRadio, startSetRadio } from './music/sonic-adventure';
import { fetchAlbumQueue } from './playback/album-queue';
import { StartOverIcon } from './playback/icons';
import { getEngine, playFromStart, playInto, playItems } from './playback/use-player';
import { pressPlugin } from './plugins/action-sheet';
import { openRateSheet, RATEABLE } from './ratings/rate-sheet';
import { FlagIcon, ReportIssueDialog, type ReportTarget } from './report-issue';
import { openShareLink } from './share-link';
import { canListenTogether, openListenTogether } from './social/listen-together';
import { shareArtwork, SHAREABLE, useSocial } from './social/reactions';
import { openSendSheet } from './social/send-store';
import { inPlayer } from './trailer';

export interface ContextMenuExtraAction {
  label: string;
  icon?: ReactNode;
  onSelect: () => void;
  danger?: boolean;
}

export interface ContextMenuTarget {
  x: number;
  y: number;
  /** the ⋯ button it opened from: the menu hangs off it and focus goes back to it */
  anchor?: HTMLElement | null;
  kind:
    | 'movie'
    | 'show'
    | 'season'
    | 'episode'
    | 'album'
    | 'track'
    | 'audiobook'
    | 'podcast'
    | 'youtube'
    | 'other';
  /** what an 'other' is, in its header */
  kindLabel?: string;
  id?: string | null;
  title: string;
  subtitle?: string | null;
  artwork?: string | null;
  href?: string | null;
  /** Optional custom play handler (e.g. TrackList row play, YouTube onOpen, etc.) */
  onPlay?: () => void;
  /** play it after the one playing (only offered while something plays) */
  onPlayNext?: () => void;
  /** Optional custom queue handler */
  onQueue?: () => void;
  /** Optional like toggle for tracks */
  liked?: boolean;
  onToggleLike?: () => void;
  /** Optional SongRef for Add to Playlist */
  song?: SongRef | null;
  /** Optional Download itemType override */
  downloadType?: DownloadItemType | null;
  downloadId?: string | null;
  /** what the download sheet offers, when it isn't the download type and id above */
  download?: { type: GroupType; id: string; title?: string } | null;
  /** what Report an issue files against; null: not offered */
  report?: ReportTarget | null;
  /** Whether the user actually owns/has this item locally (default true) */
  owned?: boolean;
  /** Optional request action for missing/unowned items */
  onRequest?: () => void;
  /** what that is called, when it isn't a request */
  requestLabel?: string;
  /** Extra card-specific actions (e.g. Remove from Continue Watching) */
  extraActions?: ContextMenuExtraAction[];
  /** what the Info sheet asks about, when it isn't the kind and id above */
  info?: { type: InfoItemType; id: string } | null;
  /** a page's own ⋯: its hero already plays, queues and keeps a watchlist */
  page?: boolean;
  /** how far through it is (a card's progress line, 0 to 1) */
  progress?: number;
  /** whether it reads watched now (a card's check, a page's badge); null: some
   *  of it is (a show part way), so both marks are offered */
  watched?: boolean | null;
  /** what its watched mark covers, when it isn't the kind and id (a whole
   *  podcast's episodes, a season's library id); null: no mark */
  watchedItems?: { type: string; ids: string[] } | null;
}

/** player progress kinds the media server knows nothing of: no row is unwatched */
const PLAYER_ONLY = new Set(['audiobook', 'youtube', 'podcast_episode', 'home']);

/**
 * the watched mark a menu target offers (/api/player/watched): what it marks,
 * and whether it reads watched now. state null when that isn't known (a film
 * with no check here may be watched on plex): both ways are offered. either
 * way the next play starts at the beginning
 */
export function watchedFor(
  target: ContextMenuTarget,
  saved?: { finished?: boolean | null } | null,
): { type: string; ids: string[]; state: boolean | null } | null {
  if (target.owned === false) return null;
  let items: { type: string; ids: string[] } | null = null;
  if (target.watchedItems !== undefined) items = target.watchedItems;
  else if (target.info?.type === 'home') items = { type: 'home', ids: [target.info.id] };
  // an episode's place is kept under its key (the target's id), not the info sheet's sub:key
  else if (target.kind === 'podcast' && target.info?.type === 'podcast_episode' && target.id)
    items = { type: 'podcast_episode', ids: [target.id] };
  else if (
    target.id &&
    (target.kind === 'movie' ||
      target.kind === 'episode' ||
      target.kind === 'show' ||
      target.kind === 'audiobook' ||
      target.kind === 'youtube')
  )
    items = { type: target.kind, ids: [target.id] };
  if (!items || !items.ids.length) return null;
  let state: boolean | null = target.watched ?? null;
  if (target.watched === undefined && items.ids.length === 1) {
    if (saved) state = !!saved.finished;
    else if (PLAYER_ONLY.has(items.type)) state = false;
  }
  return { ...items, state };
}

/** what a target saves its place as (its progress row), when it's one thing that does */
export function progressItemFor(target: ContextMenuTarget): { type: string; id: string } | null {
  if (!target.id || target.page || target.owned === false) return null;
  if (
    target.kind === 'movie' ||
    target.kind === 'episode' ||
    target.kind === 'audiobook' ||
    target.kind === 'youtube'
  )
    return { type: target.kind, id: target.id };
  if (target.kind === 'podcast' && target.info?.type === 'podcast_episode')
    return { type: 'podcast_episode', id: target.id };
  return null;
}

/**
 * "Play from beginning": only for something partway through (its card's
 * progress line, or its saved place) that this menu can play
 */
export function offersFromStart(
  target: ContextMenuTarget,
  saved: { position_seconds?: number | null; finished?: boolean | null } | null | undefined,
): boolean {
  if (target.page || target.owned === false) return false;
  const playable =
    !!target.onPlay ||
    target.kind === 'movie' ||
    target.kind === 'show' ||
    target.kind === 'audiobook';
  if (!playable) return false;
  const partway = target.progress !== undefined && target.progress > 0 && target.progress < 1;
  return partway || resumeFrom(saved) !== null;
}

/** which play a "from beginning" applies to: that item, or a show's episode */
function fromStartMatch(target: ContextMenuTarget): (item: PlayItem) => boolean {
  const own = progressItemFor(target);
  if (own) return (item) => item.type === own.type && String(item.id) === own.id;
  if (target.kind === 'show') return (item) => item.type === 'episode';
  return () => true;
}

/** the Info sheet's item for a menu target: its own, else its kind and id */
export function infoFor(target: ContextMenuTarget): { type: InfoItemType; id: string } | null {
  if (target.info !== undefined) return target.info;
  if (target.owned === false || !target.id) return null;
  const byKind: Partial<Record<ContextMenuTarget['kind'], InfoItemType>> = {
    movie: 'movie',
    episode: 'episode',
    track: 'track',
    audiobook: 'audiobook',
    youtube: 'youtube',
  };
  const type = byKind[target.kind];
  return type ? { type, id: target.id } : null;
}

/** the album or artist a card is about, to mark as a favorite */
function favoriteThing(target: ContextMenuTarget): { kind: 'album' | 'artist'; id: number } | null {
  if (target.kind === 'album') return { kind: 'album', id: Number(target.id) };
  const artist = target.href?.match(/\/player\/music\/artist\/(\d+)$/)?.[1];
  return artist && target.kind === 'other' ? { kind: 'artist', id: Number(artist) } : null;
}

/** the song "don't learn my taste from this" is about, when the menu knows it by name */
function tasteThing(target: ContextMenuTarget): LeftOutThing | null {
  if (target.kind === 'track' && target.song?.artist)
    return { kind: 'track', name: target.song.title, artist: target.song.artist };
  return null;
}

type Listener = (target: ContextMenuTarget | null) => void;
const listeners = new Set<Listener>();
let currentTarget: ContextMenuTarget | null = null;

export function openContextMenu(target: ContextMenuTarget) {
  // a friend's title plays and queues; keeping it, liking it or reporting it
  // is for titles that are here
  const shown = currentPlace()
    ? {
        ...target,
        song: null,
        onToggleLike: undefined,
        downloadType: null,
        downloadId: null,
        report: null,
      }
    : target;
  currentTarget = shown;
  listeners.forEach((fn) => fn(shown));
}

export function closeContextMenu() {
  currentTarget = null;
  listeners.forEach((fn) => fn(null));
}

/** Infer a ContextMenuTarget from any RailCard */
export function inferContextTargetFromCard(
  e: Pick<React.MouseEvent, 'clientX' | 'clientY'>,
  card: {
    key?: string;
    title: string;
    subtitle?: string;
    art?: string | null;
    href?: string;
    source?: { itemType: string; itemId: string };
    preview?: { kind: 'movie' | 'show'; id: number };
    play?: { kind: string; id?: number | string };
    progress?: number;
    have?: string;
  },
  opts?: {
    onOpen?: () => void;
    extraActions?: ContextMenuExtraAction[];
  },
): ContextMenuTarget {
  const href = card.href ?? '';
  let kind: ContextMenuTarget['kind'] = 'other';
  let id: string | null = card.source?.itemId ?? null;
  let downloadType: DownloadItemType | null = null;
  let downloadId: string | null = null;
  let info: ContextMenuTarget['info'];

  if (
    card.source?.itemType === 'movie' ||
    card.preview?.kind === 'movie' ||
    /\/player\/movies\/(\d+)/.test(href)
  ) {
    kind = 'movie';
    id = id ?? String(card.preview?.id ?? href.match(/\/player\/movies\/(\d+)/)?.[1] ?? '');
    if (id) {
      downloadType = 'movie';
      downloadId = id;
    }
  } else if (card.source?.itemType === 'episode') {
    kind = 'episode';
    if (id) {
      downloadType = 'episode';
      downloadId = id;
    }
  } else if (/\/player\/tv\/(\d+)\?season=(\d+)/.test(href)) {
    kind = 'season';
    id = href.match(/\/player\/tv\/(\d+)/)?.[1] ?? id;
  } else if (
    card.source?.itemType === 'show' ||
    card.preview?.kind === 'show' ||
    /\/player\/tv\/(\d+)/.test(href)
  ) {
    kind = 'show';
    id = id ?? String(card.preview?.id ?? href.match(/\/player\/tv\/(\d+)/)?.[1] ?? '');
  } else if (card.source?.itemType === 'track') {
    // before its album: a song's card links there
    kind = 'track';
    if (id) {
      downloadType = 'track';
      downloadId = id;
    }
  } else if (card.play?.kind === 'album' || /\/player\/music\/album\/(\d+)/.test(href)) {
    kind = 'album';
    id = String(card.play?.id ?? href.match(/\/player\/music\/album\/(\d+)/)?.[1] ?? id ?? '');
  } else if (
    card.source?.itemType === 'audiobook' ||
    /\/player\/audiobooks\/([^/?#]+)/.test(href)
  ) {
    kind = 'audiobook';
    id = id ?? href.match(/\/player\/audiobooks\/([^/?#]+)/)?.[1] ?? null;
    if (id) {
      downloadType = 'audiobook';
      downloadId = id;
    }
  } else if (
    card.source?.itemType === 'podcast_episode' ||
    /\/player\/podcasts\/([^/?#]+)/.test(href)
  ) {
    kind = 'podcast';
    // an episode card can say what it is; a podcast's own card has no info
    info =
      card.source?.itemType === 'podcast_episode' && id ? { type: 'podcast_episode', id } : null;
    id = id ?? href.match(/\/player\/podcasts\/([^/?#]+)/)?.[1] ?? null;
    // no download: a card carries no enclosure url, and the player has no
    // podcast stream to fetch (it logged a download and saved an error page)
  } else if (card.source?.itemType === 'youtube') {
    kind = 'youtube';
    if (id) {
      downloadType = 'youtube';
      downloadId = id;
    }
  } else if (card.source?.itemType === 'home' && id) {
    info = { type: 'home', id };
  } else if (card.key?.startsWith('yt:')) {
    // a youtube video card links to its channel: its key names the video
    info = { type: 'youtube', id: card.key.slice(3) };
  }

  return {
    x: e.clientX,
    y: e.clientY,
    kind,
    id: id || null,
    title: card.title,
    subtitle: card.subtitle,
    artwork: card.art ?? null,
    href: card.href ?? null,
    onPlay: opts?.onOpen,
    downloadType,
    downloadId,
    extraActions: opts?.extraActions,
    info,
    progress: card.progress,
    // the card's check or bar says which way its watched mark goes
    watched:
      card.have === 'Watched' || card.have === 'All watched'
        ? true
        : card.progress !== undefined && card.progress > 0 && card.progress < 1
          ? false
          : undefined,
  };
}

const KIND_LABELS: Record<ContextMenuTarget['kind'], string> = {
  movie: 'Movie',
  show: 'TV Series',
  season: 'Season',
  episode: 'Episode',
  album: 'Album',
  track: 'Track',
  audiobook: 'Audiobook',
  podcast: 'Podcast',
  youtube: 'YouTube',
  other: 'Media',
};

/** what the download sheet offers for a menu target, if anything */
export function downloadFor(
  target: ContextMenuTarget,
): { type: GroupType; id: string; title: string } | null {
  if (target.owned === false) return null;
  if (target.download !== undefined) {
    return target.download ? { title: target.title, ...target.download } : null;
  }
  if (target.downloadType && target.downloadId) {
    return { type: GROUP_OF[target.downloadType], id: target.downloadId, title: target.title };
  }
  return null;
}

const MENU_W = 268;
const GAP = 4;
const EDGE = 12;

interface MenuItem {
  key: string;
  label: string;
  icon: ReactNode;
  tone?: 'accent' | 'danger';
  /** run after the menu closes; false keeps it open (it shows its own busy line) */
  run: () => void | Promise<void>;
  keepOpen?: boolean;
}

type Sheet =
  | { kind: 'download'; type: GroupType; id: string; title: string }
  | ({ kind: 'report' } & ReportTarget);

/** the menu's items, focusable, in order */
function menuItems(menu: HTMLElement | null): HTMLElement[] {
  if (!menu) return [];
  return [...menu.querySelectorAll<HTMLElement>('[role="menuitem"]:not(:disabled)')];
}

export function ContextMenuHost() {
  const [target, setTarget] = useState<ContextMenuTarget | null>(currentTarget);
  const [busyMsg, setBusyMsg] = useState<string | null>(null);
  const [statusNote, setStatusNote] = useState<string | null>(null);
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const returnTo = useRef<HTMLElement | null>(null);
  const navigate = useNavigate();
  const qc = useQueryClient();
  const offline = useQuery({ ...offlineSettingsQuery(), retry: false });
  const downloadsOff = !!offline.data && !offline.data.allow_downloads && !offline.data.is_admin;
  const social = useSocial();
  const copying = useCopying();
  const plugins = useMyPlugins();
  // your own taste: not in a friend's place
  const taste = useLeftOut(target && !currentPlace() ? tasteThing(target) : null);
  const canShareLinks = usePermOn(SHARE_LINKS_PERMISSION);
  const { isAdmin } = useMyPermissions();
  const playsMissing = usePlaysMissing();
  // an album's or artist's own page has the button already
  const marked = target && !target.page ? favoriteThing(target) : null;
  const favorite = useFavorite(marked?.kind ?? null, marked?.id ?? null);
  // its saved place, for "Play from beginning"
  const own = target ? progressItemFor(target) : null;
  const saved = useQuery({
    ...progressLookupQuery(own?.type ?? 'movie', own ? [own.id] : []),
    enabled: !!own,
  });
  const savedRow = own ? saved.data?.[own.id] : undefined;
  // whether it's on the watchlist: the menu offers add or remove, never both
  const watchlist = useQuery({ ...watchlistQuery(), enabled: !!target });

  useEffect(() => {
    const fn: Listener = (next) => {
      if (next) {
        const active = document.activeElement;
        returnTo.current = next.anchor ?? (active instanceof HTMLElement ? active : null);
      }
      setTarget(next);
      setBusyMsg(null);
      setStatusNote(null);
    };
    listeners.add(fn);
    return () => {
      listeners.delete(fn);
    };
  }, []);

  /** close and put focus back where it was */
  const closeAndReturn = () => {
    const back = returnTo.current;
    closeContextMenu();
    if (back?.isConnected) back.focus();
  };

  useEffect(() => {
    if (!target) return;
    const inside = (node: EventTarget | null, el: HTMLElement | null | undefined) =>
      node instanceof Node && !!el?.contains(node);
    const onDown = (e: MouseEvent) => {
      if (inside(e.target, menuRef.current)) return;
      // the ⋯ button toggles the menu itself
      if (inside(e.target, target.anchor)) return;
      closeContextMenu();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        closeAndReturn();
      }
    };
    const onScroll = (e: Event) => {
      if (inside(e.target, menuRef.current)) return;
      closeContextMenu();
    };
    const onResize = () => closeContextMenu();
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', onResize);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', onResize);
    };
  }, [target]);

  // place it (under the ⋯ button, or at the pointer), flipping up when there's
  // no room below, then put focus on the first item
  useLayoutEffect(() => {
    const menu = menuRef.current;
    if (!target || !menu) return;
    const w = menu.offsetWidth || MENU_W;
    const h = menu.offsetHeight;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left: number;
    let top: number;
    const rect = target.anchor?.isConnected ? target.anchor.getBoundingClientRect() : null;
    if (rect) {
      left = rect.right - w;
      top = rect.bottom + GAP;
      if (top + h > vh - EDGE && rect.top - h - GAP >= EDGE) top = rect.top - h - GAP;
    } else {
      left = target.x;
      top = target.y;
      if (top + h > vh - EDGE && target.y - h >= EDGE) top = target.y - h;
    }
    menu.style.left = `${Math.max(EDGE, Math.min(left, vw - w - EDGE))}px`;
    menu.style.top = `${Math.max(EDGE, Math.min(top, vh - h - EDGE))}px`;
  }, [target, busyMsg, statusNote, savedRow]);

  useEffect(() => {
    if (target) menuItems(menuRef.current)[0]?.focus();
  }, [target]);

  const sheetNode = sheet ? (
    sheet.kind === 'download' ? (
      <DownloadSheet
        type={sheet.type}
        id={sheet.id}
        title={sheet.title}
        onClose={() => setSheet(null)}
      />
    ) : (
      <ReportIssueDialog
        entityType={sheet.entityType}
        entityId={sheet.entityId}
        title={sheet.title}
        subtitle={sheet.subtitle}
        positionSec={sheet.positionSec}
        part={sheet.part}
        copies={sheet.copies}
        onClose={() => setSheet(null)}
      />
    )
  ) : null;

  if (!target) return sheetNode;

  const runPlay = async (shuffle = false) => {
    if (target.onPlay) {
      closeContextMenu();
      target.onPlay();
      return;
    }
    const idNum = target.id ? Number(target.id) : NaN;
    setBusyMsg('Starting playback…');
    try {
      if (target.kind === 'movie' && Number.isFinite(idNum)) {
        const movie = await qc.fetchQuery(movieDetailQuery(idNum));
        playItems([movieItem(movie)]);
        closeContextMenu();
        return;
      }
      if (target.kind === 'show' && Number.isFinite(idNum)) {
        const show = await qc.fetchQuery(showDetailQuery(idNum));
        const eps = episodeItems(show, show.seasons ?? []);
        if (eps.length) {
          playItems(eps, 0);
          closeContextMenu();
          return;
        }
      }
      if (target.kind === 'album' && Number.isFinite(idNum)) {
        const { album, items } = await fetchAlbumQueue(qc, idNum);
        if (!album) throw new Error('album not found');
        if (items.length) {
          playItems(items, shuffle ? Math.floor(Math.random() * items.length) : 0);
          if (shuffle) getEngine().toggleShuffle();
          closeContextMenu();
          return;
        }
      }
      if (target.kind === 'audiobook' && target.id) {
        const books = await qc.fetchQuery(booksQuery());
        const book = books.find((b) => b.asin === target.id);
        if (book) {
          playItems([bookItem(book)]);
          closeContextMenu();
          return;
        }
      }
      if (target.href) {
        closeContextMenu();
        void navigate({ to: target.href as '/player' });
        return;
      }
      // nothing to play (a show with no episodes yet) and nowhere to go
      setBusyMsg(null);
      setStatusNote('Nothing to play here yet');
    } catch {
      setBusyMsg(null);
      setStatusNote('Could not start playback');
    }
  };

  /** for the jukebox: the song, or everything in an album or a playlist */
  const runJukebox = async () => {
    if (target.kind === 'track' && target.id) {
      closeAndReturn();
      void addSongs([{ type: 'track', id: target.id, title: target.title }], 'end');
      return;
    }
    if (target.kind !== 'album') {
      void playInto(
        (songs) => void addSongs(songs, 'end'),
        () => runPlay(false),
      );
      return;
    }
    setBusyMsg('Adding to the jukebox…');
    try {
      const { items: songs } = await fetchAlbumQueue(qc, Number(target.id));
      closeAndReturn();
      void addSongs(songs, 'end');
    } catch {
      setBusyMsg(null);
      setStatusNote("Couldn't load the album");
    }
  };

  const runQueue = async () => {
    if (target.onQueue) {
      closeAndReturn();
      target.onQueue();
      return;
    }
    const idNum = target.id ? Number(target.id) : NaN;
    setBusyMsg('Adding to queue…');
    try {
      if (target.kind === 'album' && Number.isFinite(idNum)) {
        const { album, items } = await fetchAlbumQueue(qc, idNum);
        if (!album) throw new Error('album not found');
        if (items.length) {
          getEngine().append(items);
          closeContextMenu();
          return;
        }
      } else if (target.kind === 'movie' && Number.isFinite(idNum)) {
        const movie = await qc.fetchQuery(movieDetailQuery(idNum));
        getEngine().append([movieItem(movie)]);
        closeContextMenu();
        return;
      } else if (target.kind === 'audiobook' && target.id) {
        const books = await qc.fetchQuery(booksQuery());
        const book = books.find((b) => b.asin === target.id);
        if (book) {
          getEngine().append([bookItem(book)]);
          closeContextMenu();
          return;
        }
      }
    } catch {
      setStatusNote('Could not add to queue');
    } finally {
      setBusyMsg(null);
    }
  };

  const runAddAlbumToPlaylist = async () => {
    const idNum = target.id ? Number(target.id) : NaN;
    if (!Number.isFinite(idNum)) return;
    setBusyMsg('Loading tracks…');
    try {
      const album = await qc.fetchQuery(albumQuery(idNum));
      if (!album) throw new Error('album not found');
      const items = albumItems(album);
      const songs: SongRef[] = items.map((it) => ({
        title: it.title,
        artist: it.subtitle ?? '',
        album: album.title,
        duration_ms: it.duration ? Math.round(it.duration * 1000) : null,
        lib2_track_id: Number(it.id),
      }));
      closeContextMenu();
      if (songs.length) openAddToPlaylist(songs);
    } catch {
      setBusyMsg(null);
      setStatusNote('Could not load album tracks');
    }
  };

  const runWatchlist = async (add: boolean) => {
    if (!target.id || (target.kind !== 'movie' && target.kind !== 'show')) return;
    setBusyMsg(add ? 'Saving to watchlist…' : 'Removing from watchlist…');
    try {
      if (add) await addToWatchlist(target.kind, target.id);
      else await removeFromWatchlist(target.kind, target.id);
      void qc.invalidateQueries({ queryKey: ['player', 'watchlist'] });
      closeContextMenu();
    } catch {
      setBusyMsg(null);
      setStatusNote('Could not update watchlist');
    }
  };

  const runMarkWatched = async (mark: { type: string; ids: string[] }, on: boolean) => {
    setBusyMsg(on ? 'Marking watched…' : 'Marking unwatched…');
    try {
      await markWatched(mark.type, mark.ids, on);
      // every page, card, rail and place catches up (all of it is ['player', ...])
      void qc.invalidateQueries({ queryKey: ['player'] });
      closeAndReturn();
    } catch {
      setBusyMsg(null);
      setStatusNote("Couldn't save that");
    }
  };

  const isOwned = target.owned !== false;
  // a song that isn't in the library plays too, when its list says how
  const plays =
    isOwned ||
    (target.kind === 'track' && !!target.onPlay) ||
    (target.kind === 'album' && playsMissing);
  const info = infoFor(target);
  const download = downloadsOff ? null : downloadFor(target);
  const report = target.report ?? null;
  const musicId = target.kind === 'album' || target.kind === 'track' ? Number(target.id) || 0 : 0;

  const canPlayDirect =
    !target.page &&
    plays &&
    (!!target.onPlay ||
      target.kind === 'movie' ||
      target.kind === 'show' ||
      target.kind === 'album' ||
      target.kind === 'audiobook');

  const canQueue =
    !target.page &&
    plays &&
    (!!target.onQueue ||
      target.kind === 'album' ||
      target.kind === 'movie' ||
      target.kind === 'audiobook');

  const items: MenuItem[] = [];
  if (canPlayDirect) {
    items.push({
      key: 'play',
      label: 'Play now',
      icon: <PlayIcon />,
      run: () => runPlay(false),
      keepOpen: true,
    });
  }
  if (canPlayDirect && offersFromStart(target, savedRow)) {
    const match = fromStartMatch(target);
    items.push({
      key: 'from-start',
      label: 'Play from beginning',
      icon: <StartOverIcon />,
      run: () => playFromStart(match, () => runPlay(false)),
      keepOpen: true,
    });
  }
  if (!target.page && plays && target.kind === 'album') {
    items.push({
      key: 'shuffle',
      label: 'Shuffle album',
      icon: <ShuffleIcon />,
      run: () => runPlay(true),
      keepOpen: true,
    });
  }
  if (plays && target.onPlayNext) {
    const fn = target.onPlayNext;
    items.push({ key: 'next', label: 'Play next', icon: <QueueIcon />, run: fn });
  }
  // a song's radio and a journey from it (the app's, plexamp's): the songs
  // that sound like it, or the way from it to another song. a friend's server
  // doesn't share those
  if (isOwned && target.kind === 'track' && target.id && !currentPlace()) {
    const seed = {
      type: 'track' as const,
      id: target.id,
      title: target.title,
      subtitle: target.subtitle ?? undefined,
      artwork: target.artwork ?? null,
      href: target.href ?? undefined,
    };
    items.push({
      key: 'radio',
      label: 'Start radio',
      icon: <SparkIcon />,
      run: () => void startRadio(seed),
    });
    items.push({
      key: 'adventure',
      label: 'Sonic adventure',
      icon: <SendIcon />,
      run: () => openAdventure(seed),
    });
  }
  const radioFrom =
    target.page || !isOwned || currentPlace()
      ? null
      : target.kind === 'album' && target.id
        ? { kind: 'album' as const, id: target.id }
        : target.kind === 'other'
          ? radioSetOf(target.href)
          : null;
  if (radioFrom) {
    items.push({
      key: 'radio',
      label: 'Start radio',
      icon: <SparkIcon />,
      run: () => void startSetRadio(radioFrom, target.title),
    });
    // in a room already, playing it plays it there
    if (canPlayDirect && canListenTogether() && !listeningRoom())
      items.push({
        key: 'together',
        label: 'Listen together',
        icon: <PeopleIcon />,
        run: () =>
          playInto(
            (songs, index) => openListenTogether({ items: songs, index, title: target.title }),
            () => runPlay(false),
          ),
        keepOpen: true,
      });
  }
  // a jukebox on somebody else's device: this player's own queue is another list
  const jukebox = listeningRoom()?.party;
  const adds = jukebox && playsElsewhere(jukebox) ? jukebox.music?.can_add : 'no';
  const picks =
    isOwned &&
    !target.page &&
    ((target.kind === 'track' && !!target.id) || target.kind === 'album' || !!radioFrom);
  if (picks && (adds === 'yes' || adds === 'suggest')) {
    items.push({
      key: 'jukebox',
      label: adds === 'yes' ? 'Add to the jukebox' : 'Suggest for the jukebox',
      icon: <PeopleIcon />,
      run: () => runJukebox(),
      keepOpen: true,
    });
  }
  if (canQueue) {
    items.push({
      key: 'queue',
      label: 'Add to queue',
      icon: <QueueIcon />,
      run: () => runQueue(),
      keepOpen: true,
    });
  }
  if (isOwned && target.onToggleLike) {
    const fn = target.onToggleLike;
    items.push({
      key: 'like',
      label: target.liked ? 'Remove from Liked Songs' : 'Add to Liked Songs',
      icon: <HeartIcon filled={target.liked} />,
      run: fn,
    });
  }
  if (isOwned && !currentPlace() && (target.song || target.kind === 'album')) {
    const song = target.song;
    items.push({
      key: 'playlist',
      label: 'Add to playlist',
      icon: <PlusIcon />,
      run: song ? () => openAddToPlaylist([song]) : () => runAddAlbumToPlaylist(),
      keepOpen: !song,
    });
  }
  const copyKind = copyKindOf(target.kind);
  if (isOwned && copying && copyKind && target.id && copying.kinds.includes(COPIED_AS[copyKind])) {
    const { place } = copying;
    items.push({
      key: 'copy',
      label: 'Copy to our server',
      icon: <DownloadIcon />,
      run: () =>
        void copyHome(place, { kind: copyKind, id: String(target.id) }, target.title).then(() =>
          qc.invalidateQueries({ queryKey: COPIES_KEY }),
        ),
    });
  }
  const videoPlaylistKind: 'movie' | 'episode' | 'youtube' | 'home' | null =
    target.kind === 'movie' || target.kind === 'episode' || target.kind === 'youtube'
      ? target.kind
      : info?.type === 'home'
        ? 'home'
        : null;
  const videoPlaylistId = videoPlaylistKind === 'home' ? info?.id : target.id;
  if (isOwned && videoPlaylistKind && videoPlaylistId) {
    items.push({
      key: 'video-playlist',
      label: 'Add to video playlist',
      icon: <PlusIcon />,
      run: () =>
        openAddToVideoPlaylist({
          item_type: videoPlaylistKind,
          item_id: String(videoPlaylistId),
          title: target.title,
          subtitle: target.subtitle ?? '',
          artwork: target.artwork ?? null,
        }),
    });
  }
  const send = social && isOwned ? shareFor(target, info) : null;
  if (send) {
    items.push({
      key: 'send',
      label: 'Send to…',
      icon: <SendIcon />,
      run: () => openSendSheet({ item: send }),
    });
  }
  const link = canShareLinks && !currentPlace() ? shareLinkFor(target) : null;
  if (link) {
    items.push({
      key: 'share-link',
      label: 'Share a one-time link',
      icon: <LinkIcon />,
      run: () => openShareLink(link),
    });
  }
  // a title page has its own Rate with the main buttons: its ⋯ doesn't repeat it
  const rate = social && !target.page ? rateFor(target, info) : null;
  if (rate) {
    items.push({
      key: 'rate',
      label: 'Rate…',
      icon: <RateStarIcon />,
      run: () => openRateSheet(rate),
    });
  }
  if (favorite.offered) {
    items.push({
      key: 'favorite',
      label: favorite.on ? 'Remove from Favorites' : 'Add to Favorites',
      icon: <HeartIcon filled={favorite.on} />,
      run: () => void favorite.toggle(),
      keepOpen: true,
    });
  }
  if (!isOwned && target.onRequest) {
    const fn = target.onRequest;
    items.push({
      key: 'request',
      label: target.requestLabel ?? `Request ${KIND_LABELS[target.kind].toLowerCase()}`,
      icon: <PlusIcon />,
      tone: 'accent',
      run: fn,
    });
  }
  if (
    !target.page &&
    (target.kind === 'movie' || target.kind === 'show') &&
    target.id &&
    isOwned &&
    watchlist.data
  ) {
    const onList = watchlist.data.some(
      (w) => w.item_type === target.kind && String(w.item_id) === String(target.id),
    );
    items.push(
      onList
        ? {
            key: 'watchlist-remove',
            label: 'Remove from Watchlist',
            icon: <XIcon />,
            run: () => runWatchlist(false),
            keepOpen: true,
          }
        : {
            key: 'watchlist-add',
            label: 'Add to Watchlist',
            icon: <WatchlistIcon />,
            run: () => runWatchlist(true),
            keepOpen: true,
          },
    );
  }
  // watched or not, at every level. a card that has its own (continue
  // watching's "Mark as finished", youtube's card menu) keeps that one
  const ownMark = (target.extraActions ?? []).some((a) => a.label.startsWith('Mark '));
  const mark = ownMark ? null : watchedFor(target, savedRow);
  if (mark) {
    const all = mark.ids.length > 1 || mark.type === 'show' || mark.type === 'season';
    if (mark.state !== true)
      items.push({
        key: 'watched',
        label: all ? 'Mark all watched' : 'Mark watched',
        icon: <CheckIcon />,
        run: () => runMarkWatched(mark, true),
        keepOpen: true,
      });
    if (mark.state !== false)
      items.push({
        key: 'unwatched',
        label: all ? 'Mark all unwatched' : 'Mark unwatched',
        icon: <XIcon />,
        run: () => runMarkWatched(mark, false),
        keepOpen: true,
      });
  }
  if (download) {
    items.push({
      key: 'download',
      label: 'Download',
      icon: <DownloadIcon />,
      run: () => setSheet({ kind: 'download', ...download }),
    });
  }
  if (info) {
    items.push({
      key: 'info',
      label: 'Info',
      icon: <InfoIcon />,
      run: () => openItemInfo({ ...info, title: target.title }),
    });
  }
  if (taste.offered) {
    items.push({
      key: 'left-out',
      label: taste.label,
      icon: <TasteIcon />,
      run: () => void taste.toggle(),
    });
  }
  if (isAdmin && isOwned && !currentPlace() && musicId) {
    items.push({
      key: 'picard',
      label: 'Open in Picard',
      icon: <TagIcon />,
      run: () =>
        openInPicard({
          title: target.title,
          ...(target.kind === 'album' ? { album_id: musicId } : { track_ids: [musicId] }),
        }),
    });
  }
  if (report) {
    items.push({
      key: 'report',
      label: 'Report an issue',
      icon: <FlagIcon />,
      run: () => setSheet({ kind: 'report', ...report }),
    });
  }
  if (target.href && !target.page) {
    const to = target.href;
    items.push({
      key: 'open',
      label: 'Open details',
      icon: <OpenIcon />,
      run: () => void navigate({ to: to as '/player' }),
    });
  }
  // what plugins add for one of these
  const on = plugins.length ? pressedOn(target) : null;
  for (const plugin of on ? plugins : [])
    for (const action of plugin.actions) {
      if (!on || !action.on.includes(on.kind)) continue;
      items.push({
        key: `plugin:${plugin.id}:${action.name}`,
        label: action.label,
        icon: <PuzzleIcon />,
        run: () => pressPlugin(plugin.id, { ...action, action: action.name }, on),
      });
    }
  for (const act of target.extraActions ?? []) {
    items.push({
      key: `extra:${act.label}`,
      label: act.label,
      icon: act.icon ?? <DotIcon />,
      tone: act.danger ? 'danger' : undefined,
      run: act.onSelect,
    });
  }

  const choose = (item: MenuItem) => {
    if (item.keepOpen) {
      void item.run();
      return;
    }
    closeAndReturn();
    void item.run();
  };

  const onMenuKey = (e: React.KeyboardEvent) => {
    const list = menuItems(menuRef.current);
    if (!list.length) return;
    const at = list.indexOf(document.activeElement as HTMLElement);
    let next = -1;
    if (e.key === 'ArrowDown') next = at < 0 ? 0 : (at + 1) % list.length;
    else if (e.key === 'ArrowUp') next = at <= 0 ? list.length - 1 : at - 1;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = list.length - 1;
    else if (e.key === 'Tab') {
      e.preventDefault();
      closeAndReturn();
      return;
    }
    if (next >= 0) {
      e.preventDefault();
      e.stopPropagation();
      list[next].focus();
    }
  };

  const width = Math.min(MENU_W, window.innerWidth - EDGE * 2);

  return (
    <>
      {sheetNode}
      {inPlayer(
        <div
          ref={menuRef}
          role="menu"
          aria-label={`Actions for ${target.title}`}
          className={m.menu}
          style={{
            left: Math.max(EDGE, Math.min(target.x, window.innerWidth - width - EDGE)),
            top: Math.max(EDGE, target.y),
            width,
            zIndex: 100000,
          }}
          onContextMenu={(e) => e.preventDefault()}
          onKeyDown={onMenuKey}
          onClick={(e) => e.stopPropagation()}
        >
          <div className={m.head}>
            {target.artwork ? <img src={target.artwork} alt="" className={m.headArt} /> : null}
            <div className={m.headText}>
              <div className={m.headTitle}>{target.title}</div>
              <div className={m.headSub}>
                {target.kindLabel ?? KIND_LABELS[target.kind]}
                {target.subtitle ? ` · ${target.subtitle}` : ''}
              </div>
            </div>
          </div>

          {busyMsg ? (
            <div className={m.busy}>{busyMsg}</div>
          ) : (
            <div className={m.items}>
              {items.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  className={m.item}
                  data-tone={item.tone}
                  onClick={() => choose(item)}
                >
                  <span className={m.glyph}>{item.icon}</span>
                  <span>{item.label}</span>
                </button>
              ))}
            </div>
          )}

          {statusNote ? <div className={m.note}>{statusNote}</div> : null}
        </div>,
      )}
    </>
  );
}

/**
 * a menu target as something to rate: a song or an album (same stars as
 * the music apps), or anything else the player rates. the guest gets none
 * (the menu only offers it with the social side on)
 */
export function rateFor(
  target: ContextMenuTarget,
  info: { type: InfoItemType; id: string } | null,
): Parameters<typeof openRateSheet>[0] | null {
  const kind =
    target.kind === 'podcast'
      ? info?.type === 'podcast_episode'
        ? 'podcast_episode'
        : null
      : RATEABLE.has(target.kind)
        ? target.kind
        : null;
  const id = kind === 'podcast_episode' ? info?.id : target.id;
  if (!kind || !id || target.owned === false) return null;
  // the music apps' ids and seasons are numbers; a menu's "5:2" season isn't one
  if ((kind === 'track' || kind === 'album' || kind === 'season') && !/^\d+$/.test(id)) return null;
  return {
    kind: kind as Parameters<typeof openRateSheet>[0]['kind'],
    id,
    meta: {
      title: target.title,
      subtitle: target.subtitle ?? null,
      artwork: shareArtwork(target.artwork),
      href: target.href ?? undefined,
    },
  };
}

function RateStarIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M12 3.2l2.7 5.6 6.1.8-4.5 4.2 1.2 6.1L12 17l-5.5 2.9 1.2-6.1-4.5-4.2 6.1-.8z" />
    </svg>
  );
}

/** a menu target as something to send, when it can be sent */
export function shareFor(
  target: ContextMenuTarget,
  info: { type: InfoItemType; id: string } | null,
): ShareItem | null {
  const kind =
    target.kind === 'podcast'
      ? info?.type === 'podcast_episode'
        ? 'podcast_episode'
        : null
      : SHAREABLE.has(target.kind)
        ? target.kind
        : null;
  const id = kind === 'podcast_episode' ? info?.id : target.id;
  if (!kind || !id) return null;
  const href = target.href ?? '';
  const parent =
    kind === 'episode'
      ? href.match(/\/player\/tv\/(\d+)/)?.[1]
      : kind === 'track'
        ? href.match(/\/player\/music\/album\/(\d+)/)?.[1]
        : kind === 'podcast_episode'
          ? href.match(/\/player\/podcasts\/([^/?#]+)/)?.[1]
          : kind === 'youtube'
            ? href.match(/\/player\/youtube\/([^/?#]+)/)?.[1]
            : undefined;
  const wide =
    (kind === 'movie' || kind === 'show') && /^\d+$/.test(id)
      ? backdropUrl(kind, Number(id), 780)
      : null;
  return {
    item_type: kind,
    item_id: id,
    title: target.title,
    subtitle: target.subtitle ?? null,
    artwork: shareArtwork(wide ?? target.artwork),
    parent_id: parent ? decodeURIComponent(parent) : null,
  };
}

function QueueIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M3 6h13" />
      <path d="M3 12h9" />
      <path d="M3 18h9" />
      <path d="M18 14v6" />
      <path d="M15 17h6" />
    </svg>
  );
}

function OpenIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M7 17 17 7" />
      <path d="M8 7h9v9" />
    </svg>
  );
}

function DotIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="2.5" fill="currentColor" />
    </svg>
  );
}

/** is the menu open on this ⋯ button */
function useMenuOn(ref: React.RefObject<HTMLElement | null>): boolean {
  const [on, setOn] = useState(false);
  useEffect(() => {
    const fn: Listener = (next) => setOn(!!next && !!ref.current && next.anchor === ref.current);
    listeners.add(fn);
    return () => {
      listeners.delete(fn);
    };
  }, [ref]);
  return on;
}

/**
 * the ⋯ button on a row or at the end of a page's buttons: opens the More
 * menu under it (a second press closes it). `target` is built on press, so
 * rows pay nothing until it's used.
 */
export function MoreButton({
  target,
  className,
  heroClassName,
  label,
}: {
  target: () => Omit<ContextMenuTarget, 'x' | 'y' | 'anchor'>;
  /** a row's own round button class, in place of the plain one */
  className?: string;
  /** at the end of a page's hero buttons: the page's button class */
  heroClassName?: string;
  /** what the button is for, read out: "More for <title>" */
  label: string;
}) {
  const ref = useRef<HTMLButtonElement>(null);
  const on = useMenuOn(ref);
  return (
    <button
      ref={ref}
      type="button"
      className={heroClassName ? `${heroClassName} ${m.moreHero}` : (className ?? m.more)}
      aria-haspopup="menu"
      aria-expanded={on}
      aria-label={`More for ${label}`}
      title="More"
      onClick={(e) => {
        e.stopPropagation();
        if (on) {
          closeContextMenu();
          return;
        }
        const r = e.currentTarget.getBoundingClientRect();
        openContextMenu({ ...target(), x: r.right, y: r.bottom, anchor: e.currentTarget });
      }}
      onKeyDown={(e) => {
        // a row that plays on enter mustn't also play
        if (e.key === 'Enter' || e.key === ' ') e.stopPropagation();
      }}
      onContextMenu={(e) => e.stopPropagation()}
      data-nav
    >
      <MoreIcon />
    </button>
  );
}
