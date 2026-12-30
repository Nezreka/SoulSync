/**
 * the header search: one box across everything the profile can open.
 *
 * - your library first, ranked by how well it matches (-lib/search.ts:
 *   accents, punctuation and word order don't matter, a typo is forgiven,
 *   "alien 1979" means the 1979 one): movies, shows, artists, albums,
 *   songs, youtube, podcasts, audiobooks, and the things that group them
 *   (genres, studios, networks, franchises, channels)
 * - then people and titles you don't have, from tmdb, each one click from
 *   its page or a request
 * - a top result up front, filters by type, arrows and enter to pick, "/"
 *   from anywhere to start, and the last few searches kept on
 *   this device
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useRouterState } from '@tanstack/react-router';
import { useDeferredValue, useEffect, useId, useMemo, useRef, useState } from 'react';

import { appURL } from '@/platform/url-base';

import type { PlayItem } from '../-engine/types';

import {
  autoChannels,
  numberChannels,
  specChannel,
  studioCollectionChannels,
  type Channel,
} from '../-lib/channels';
import { albumArtwork, libraryThumb, posterSet, remoteImage, youtubeThumb } from '../-lib/images';
import {
  formatLinkMatchBadge,
  isMusicLinkInput,
  resolveMusicLink,
  runLinkAction,
  type ResolvedMusicLink,
} from '../-lib/link-resolve';
import { fetchLiveChannels } from '../-lib/live';
import { friendAlbumHref, friendArtistHref, useMergedFriends } from '../-lib/merged-friends';
import { usePlaysMissing } from '../-lib/missing-songs';
import { songItems, youtubeItems } from '../-lib/play-items';
import { playlistItems, songPlays } from '../-lib/playlists';
import {
  asRow,
  pluginItemHref,
  type PluginItem,
  pluginSearchQuery,
  type PluginSection,
  useMyPlugins,
} from '../-lib/plugins';
import { bookCover, posterUrl, youtubeVideoHref } from '../-lib/rails';
import { parseQuery, rank, scoreHit, type Query } from '../-lib/search';
import { useDebounced } from '../-lib/use-debounced';
import { genresOf } from '../-lib/video';
import { fetchVideoPlaylists } from '../-lib/video-playlists';
import {
  albumsQuery,
  artistsQuery,
  booksQuery,
  guideChannelsQuery,
  playerGamesCatalogQuery,
  playlistsQuery,
  podcastSubsQuery,
  songsQuery,
  studioCollectionsQuery,
  tmdbSearchQuery,
  videoCatalogQuery,
  youtubeHomeQuery,
} from '../-player.api';
import { SearchIcon } from './icons';
import { PlayerLink } from './kit';
import { openAddByLink } from './music/add-by-link-host';
import { getSong } from './music/get-song';
import { tuneIn } from './playback/tuner';
import { playItems } from './playback/use-player';
import s from './player.module.css';
import { pressPlugin } from './plugins/action-sheet';
import { NAV, useSections } from './sections';

interface Hit {
  key: string;
  title: string;
  sub?: string;
  art?: string | null;
  href: string;
  round?: boolean;
  score: number;
  /** what it is, for the top result ("Movie", "Artist") */
  type: string;
  /** a song or a video: picking it plays it, instead of opening its page */
  playNow?: PlayItem;
  /** custom action (e.g. tuning directly into a live guide channel) */
  onSelect?: () => void;
}

interface Group {
  id: string;
  label: string;
  hits: Hit[];
}

const PER_GROUP = 5;
const EXPANDED = 30;
const RECENT_KEY = 'ss-player-recent-searches';

function readRecent(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]');
    return Array.isArray(raw) ? raw.filter((x) => typeof x === 'string').slice(0, 8) : [];
  } catch {
    return [];
  }
}

function writeRecent(list: string[]) {
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, 8)));
  } catch {
    // private window or blocked storage: recents just aren't kept
  }
}

/** a substring match, for callers that don't rank */
export function matches(text: string | null | undefined, query: string): boolean {
  if (!text) return false;
  return text.toLocaleLowerCase().includes(query);
}

function ranked<T>(
  items: readonly T[],
  q: Query,
  fields: (
    item: T,
  ) => [string | null | undefined, (string | null | undefined)[]?, (number | string | null)?],
  toHit: (item: T, score: number) => Omit<Hit, 'score'>,
  limit = EXPANDED,
): Hit[] {
  const scored = items.map((item) => {
    const [main, others, year] = fields(item);
    return { item, score: scoreHit(q, main, others ?? [], year) };
  });
  return rank(scored, (x) => x.score, limit).map((x) => ({
    ...toHit(x.item, x.score),
    score: x.score,
  }));
}

/** something a plugin found, as a row of the results */
function pluginHit(
  section: PluginSection,
  item: PluginItem,
  key: string,
  plays: boolean,
): Hit | null {
  const base = { key: `plugin:${section.plugin}:${key}`, score: 0, type: section.plugin_name };
  if (item.kind === 'song') {
    const row = asRow(item, 0);
    const href = item.album_id ? `/player/music/album/${item.album_id}` : '/player/music';
    const play = songPlays(row, plays)
      ? playlistItems({ id: 0, name: section.title, songs: [row] }, href, plays)[0]
      : undefined;
    return {
      ...base,
      title: item.song.title,
      sub: `${item.song.artist}${item.id === null ? ' · Not in your library' : ''}`,
      art: albumArtwork(item.album_id) ?? remoteImage(item.image),
      href,
      playNow: play,
      onSelect: play
        ? undefined
        : () =>
            void getSong({
              title: item.song.title,
              subtitle: item.song.artist,
              parentTitle: item.song.album || undefined,
            }),
    };
  }
  const row = {
    ...base,
    title: item.title,
    sub: item.subtitle || undefined,
    art:
      remoteImage(item.image) ??
      (item.kind === 'album'
        ? albumArtwork(item.id)
        : item.kind === 'movie' || item.kind === 'show'
          ? posterSet(item.kind, item.id).src
          : null),
  };
  switch (item.kind) {
    case 'text':
      return null;
    case 'set': {
      const queue = playlistItems(
        { id: 0, name: item.title, songs: item.songs.map(asRow) },
        '/player',
        plays,
      );
      return queue.length ? { ...row, href: '/player', onSelect: () => playItems(queue, 0) } : null;
    }
    case 'link':
      return { ...row, href: '/player/music', onSelect: () => openAddByLink(item.url) };
    case 'url':
      return {
        ...row,
        href: item.url,
        onSelect: () => void window.open(item.url, '_blank', 'noopener,noreferrer'),
      };
    case 'action':
      return {
        ...row,
        href: '/player',
        onSelect: () => pressPlugin(section.plugin, item, { about: item.about }),
      };
    default:
      return { ...row, href: pluginItemHref(item, section.plugin) ?? '/player' };
  }
}

export function Search() {
  const sections = useSections();
  const [text, setText] = useState('');
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState('all');
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [active, setActive] = useState(0);
  const [recent, setRecent] = useState<string[]>(() => readRecent());
  // the results work from the deferred text: a keystroke paints the box at
  // once and the results follow, instead of each key waiting on them
  const raw = useDeferredValue(useDebounced(text.trim(), 120));
  const q = useMemo(() => parseQuery(raw), [raw]);
  const ref = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const listId = useId();
  const navigate = useNavigate();
  const searching = raw.length >= 2 && q.text.length >= 1;
  const isLink = useMemo(() => isMusicLinkInput(raw), [raw]);
  const remote = raw.length >= 2 ? raw : '';
  const [linkActionState, setLinkActionState] = useState<'idle' | 'wishlisted' | 'queued' | 'busy'>(
    'idle',
  );
  useEffect(() => {
    setLinkActionState('idle');
  }, [raw]);

  const linkQuery = useQuery({
    queryKey: ['player', 'link-resolve', raw],
    queryFn: ({ signal }) => resolveMusicLink(raw, signal),
    enabled: open && isLink,
    staleTime: 60_000,
    retry: false,
  });
  const resolvedLink: ResolvedMusicLink | null =
    isLink && linkQuery.data?.available ? linkQuery.data : null;

  // a friend's music in your lists is found with yours
  const theirs = useMergedFriends(open && sections.music).length
    ? { friends: '1' as const }
    : undefined;
  const artists = useQuery({
    ...artistsQuery({ search: q.text, limit: 12, ...theirs }),
    enabled: searching && !isLink && sections.music,
  });
  const albums = useQuery({
    ...albumsQuery({ search: q.text, limit: 12, sort: 'title', ...theirs }),
    enabled: searching && !isLink && sections.music,
  });
  const songs = useQuery({
    ...songsQuery({ search: q.text, limit: 12, ...theirs }),
    enabled: searching && !isLink && sections.music,
  });
  const catalog = useQuery({ ...videoCatalogQuery(), enabled: open && sections.video });
  const youtube = useQuery({ ...youtubeHomeQuery(), enabled: open && sections.video });
  const guideSaved = useQuery({
    ...guideChannelsQuery(),
    enabled: open && (sections.video || sections.music),
  });
  const studioCols = useQuery({ ...studioCollectionsQuery(), enabled: open && sections.video });
  const liveTv = useQuery({
    queryKey: ['live', 'channels'],
    queryFn: () => fetchLiveChannels(),
    enabled: open && sections.video,
    staleTime: 60_000,
  });
  const musicPlaylists = useQuery({ ...playlistsQuery(), enabled: open && sections.music });
  const videoPlaylists = useQuery({
    queryKey: ['player', 'video-playlists'],
    queryFn: fetchVideoPlaylists,
    enabled: open && sections.video,
    staleTime: 30_000,
  });
  const tmdb = useQuery({ ...tmdbSearchQuery(remote), enabled: searching && sections.video });
  const podcasts = useQuery({ ...podcastSubsQuery(), enabled: open && sections.podcasts });
  const books = useQuery({ ...booksQuery(), enabled: open && sections.audiobooks });
  const gamesCat = useQuery({ ...playerGamesCatalogQuery(), enabled: open && sections.games });
  // the games and video catalogs are fetched once the page is idle, not when
  // the box is focused: on a busy server the games one took seconds, and a
  // quick search found no games because they weren't in yet
  const pluginSearch = useMyPlugins().some((p) => p.search);
  const fromPlugins = useQuery({
    ...pluginSearchQuery(remote),
    enabled: open && searching && !isLink && pluginSearch,
  });
  const plays = usePlaysMissing();
  const queryClient = useQueryClient();
  useEffect(() => {
    const warm = () => {
      if (sections.games) void queryClient.prefetchQuery(playerGamesCatalogQuery());
      if (sections.video) void queryClient.prefetchQuery(videoCatalogQuery());
    };
    const idle = window.requestIdleCallback
      ? window.requestIdleCallback(warm, { timeout: 4000 })
      : window.setTimeout(warm, 1500);
    return () => {
      if (window.cancelIdleCallback) window.cancelIdleCallback(idle);
      else window.clearTimeout(idle);
    };
  }, [queryClient, sections.games, sections.video]);

  const genres = useMemo(() => {
    const cat = catalog.data;
    return cat ? { movie: genresOf(cat.movies), show: genresOf(cat.shows) } : null;
  }, [catalog.data]);

  // the guide's channels come from the whole catalog: built once when it
  // loads, not on every keystroke (it was inside the results' memo)
  const guideChannels = useMemo(() => {
    const cat = catalog.data;
    const list: Channel[] = [];
    if (cat && sections.video) {
      list.push(...autoChannels(cat));
      if (studioCols.data?.length) {
        list.push(...studioCollectionChannels(studioCols.data, cat));
      }
      for (const saved of [...(guideSaved.data?.server ?? []), ...(guideSaved.data?.mine ?? [])]) {
        const ch = specChannel(saved, cat, Date.now());
        if (ch) list.push(ch);
      }
    }
    return numberChannels(list);
  }, [catalog.data, sections.video, studioCols.data, guideSaved.data]);

  const groups = useMemo<Group[]>(() => {
    if (!searching) return [];
    const out: Group[] = [];
    const push = (id: string, label: string, hits: Hit[]) =>
      hits.length && out.push({ id, label, hits });
    const cat = catalog.data;
    const liveHits: Hit[] = [
      ...ranked(
        guideChannels,
        q,
        (ch) => [ch.name, [ch.number ? `Ch ${ch.number}` : null, ch.blurb]],
        (ch) => ({
          key: `lch:${ch.id}`,
          title: ch.name,
          sub: [ch.number ? `Ch ${ch.number}` : null, ch.blurb || 'Live Channel']
            .filter(Boolean)
            .join(' · '),
          art: ch.pool[0]?.art ?? null,
          href: '/player/guide',
          type: 'Live Channel',
          onSelect: () => {
            if (!tuneIn(ch)) void navigate({ to: '/player/guide' });
          },
        }),
      ),
      ...ranked(
        liveTv.data ?? [],
        q,
        (ch) => [
          ch.display_name || ch.name,
          [ch.guide_number ? `Ch ${ch.guide_number}` : null, ch.group_title],
        ],
        (ch) => ({
          key: `ltv:${ch.id}`,
          title: ch.display_name || ch.name,
          sub: [ch.guide_number ? `Ch ${ch.guide_number}` : null, ch.group_title || 'Live TV']
            .filter(Boolean)
            .join(' · '),
          art: ch.logo_url ?? null,
          href: '/player/guide',
          type: 'Live TV',
        }),
      ),
    ]
      .sort((a, b) => b.score - a.score)
      .slice(0, EXPANDED);
    push('live-channels', 'Live Channels', liveHits);
    const playlistHits: Hit[] = [
      ...(sections.video
        ? ranked(
            videoPlaylists.data ?? [],
            q,
            (p) => [p.name, [p.description]],
            (p) => ({
              key: `vpl:${p.id}`,
              title: p.name,
              sub: `Video playlist · ${p.item_count} ${p.item_count === 1 ? 'video' : 'videos'}`,
              art: p.cover_artwork ?? null,
              href: '/player/video-playlists',
              type: 'Video Playlist',
            }),
          )
        : []),
      ...(sections.music
        ? ranked(
            [...(musicPlaylists.data?.yours ?? []), ...(musicPlaylists.data?.mirrored ?? [])],
            q,
            (p) => [p.name],
            (p) => ({
              key: `mpl:${p.id}`,
              title: p.name,
              sub: `Music playlist · ${p.track_count} ${p.track_count === 1 ? 'track' : 'tracks'}`,
              art: libraryThumb(p.image_url) ?? remoteImage(p.cover_tiles?.[0] ?? null),
              href: `/player/music/playlist/${p.id}`,
              type: 'Music Playlist',
            }),
          )
        : []),
    ]
      .sort((a, b) => b.score - a.score)
      .slice(0, EXPANDED);
    push('playlists', 'Playlists', playlistHits);
    if (cat) {
      if (sections.movies)
        push(
          'movies',
          'Movies',
          ranked(
            cat.movies,
            q,
            (m) => [m.title, [], m.year],
            (m) => ({
              key: `m${m.id}`,
              title: m.title,
              sub: [m.year, m.studio].filter(Boolean).join(' · ') || 'Movie',
              art: m.has_poster ? posterUrl('movie', m.id, 154) : null,
              href: `/player/movies/${m.id}`,
              type: 'Movie',
            }),
          ),
        );
      if (sections.tv)
        push(
          'tv',
          'TV shows',
          ranked(
            cat.shows,
            q,
            (x) => [x.title, [], x.year],
            (x) => ({
              key: `s${x.id}`,
              title: x.title,
              sub: [x.year, x.network].filter(Boolean).join(' · ') || 'Show',
              art: x.has_poster ? posterUrl('show', x.id, 154) : null,
              href: `/player/tv/${x.id}`,
              type: 'TV show',
            }),
          ),
        );
    }
    // people from tmdb: cast and crew, each with a person page
    const people = (tmdb.data ?? []).filter((r) => r.kind === 'person');
    push(
      'people',
      'People',
      ranked(
        people,
        q,
        (p) => [p.title],
        (p) => ({
          key: `p${p.tmdb_id}`,
          title: p.title,
          sub: [p.department === 'Acting' ? 'Actor' : p.department, p.known_for]
            .filter(Boolean)
            .join(' · '),
          art: remoteImage(p.poster),
          href: `/player/person/${p.tmdb_id}`,
          round: true,
          type: 'Person',
        }),
        12,
      ),
    );
    if (sections.music) {
      push(
        'artists',
        'Artists',
        ranked(
          artists.data?.artists ?? [],
          q,
          (a) => [a.name],
          (a) => ({
            key: a.friend ? `far${a.friend.id}-${a.id}` : `ar${a.id}`,
            title: a.name,
            sub: a.friend ? `Artist at ${a.friend.name}` : 'Artist',
            art: libraryThumb(a.image_url) ?? remoteImage(a.remote_image_url),
            href: a.friend ? friendArtistHref(a.friend.id, a.id) : `/player/music/artist/${a.id}`,
            round: true,
            type: 'Artist',
          }),
        ),
      );
      push(
        'albums',
        'Albums',
        ranked(
          albums.data?.albums ?? [],
          q,
          (a) => [a.title, [a.artist_name], a.year],
          (a) => ({
            key: a.friend ? `fal${a.friend.id}-${a.id}` : `al${a.id}`,
            title: a.title,
            sub:
              [a.artist_name, a.year, a.friend && `at ${a.friend.name}`]
                .filter(Boolean)
                .join(' · ') || 'Album',
            art: libraryThumb(a.image_url) ?? remoteImage(a.remote_image_url),
            href: a.friend ? friendAlbumHref(a.friend.id, a.id) : `/player/music/album/${a.id}`,
            play: a.friend
              ? { kind: 'friend-album' as const, id: Number(a.id), friend: a.friend.id }
              : { kind: 'album' as const, id: Number(a.id) },
            type: 'Album',
          }),
        ),
      );
      push(
        'songs',
        'Songs',
        ranked(
          (songs.data?.songs ?? []).filter((x) => x.album_id),
          q,
          (x) => [x.title, [x.artist_name, x.album_title]],
          (x) => {
            const [item] = songItems([x]);
            return {
              key: `so${item.id}`,
              title: x.title,
              sub:
                [x.artist_name, x.album_title, x.friend && `at ${x.friend.name}`]
                  .filter(Boolean)
                  .join(' · ') || 'Song',
              art: item.artwork,
              href: item.href ?? '/player/music',
              type: 'Song',
              playNow: item,
            };
          },
        ),
      );
    }
    if (sections.video && youtube.data) {
      const seen = new Set<string>();
      const videos = [...youtube.data.downloads, ...youtube.data.latest].filter(
        (v) => !seen.has(v.id) && seen.add(v.id),
      );
      push(
        'channels',
        'Channels',
        ranked(
          youtube.data.channels,
          q,
          (c) => [c.title, [c.handle]],
          (c) => ({
            key: `yc${c.id}`,
            title: c.title,
            sub: c.followed ? 'Channel you follow' : 'Channel',
            art: remoteImage(c.avatar),
            href: `/player/youtube/${encodeURIComponent(c.id)}`,
            round: true,
            type: 'Channel',
          }),
        ),
      );
      push(
        'youtube',
        'YouTube',
        ranked(
          videos,
          q,
          (v) => [v.title, [v.channel_title]],
          (v) => ({
            key: `y${v.id}`,
            title: v.title,
            sub: [v.channel_title, v.watched ? 'Watched' : null, v.downloaded ? 'Downloaded' : null]
              .filter(Boolean)
              .join(' · '),
            art: youtubeThumb(v.thumbnail, 'card', v.id),
            href: youtubeVideoHref(v.id, v.channel_id) ?? '/player/youtube',
            type: 'Video',
            // a downloaded video plays here; the rest open their channel
            playNow: youtubeItems([v])[0],
          }),
        ),
      );
    }
    push(
      'podcasts',
      'Podcasts',
      ranked(
        podcasts.data ?? [],
        q,
        (p) => [p.title, [p.author]],
        (p) => ({
          key: `pc${p.id}`,
          title: p.title,
          sub: p.author ?? 'Podcast',
          art: remoteImage(p.artwork_url),
          href: `/player/podcasts/${p.id}`,
          type: 'Podcast',
        }),
      ),
    );
    push(
      'books',
      'Audiobooks',
      ranked(
        books.data ?? [],
        q,
        (b) => [b.title, [b.author, b.series_title, b.narrator]],
        (b) => ({
          key: `b${b.asin}`,
          title: b.title,
          sub: [b.author, b.series_title].filter(Boolean).join(' · ') || 'Audiobook',
          art: bookCover(b),
          href: `/player/audiobooks/${encodeURIComponent(b.asin)}`,
          type: 'Audiobook',
        }),
      ),
    );
    if (sections.games) {
      push(
        'games',
        'Games',
        ranked(
          gamesCat.data?.games ?? [],
          q,
          (g) => [g.name, [g.system_name, g.system, g.developer, g.publisher, ...g.genres], g.year],
          (g) => ({
            key: `gm${g.id}`,
            title: g.name,
            sub:
              [g.system_name, g.year, g.developer].filter(Boolean).join(' · ') ||
              g.system.toUpperCase(),
            art: remoteImage(g.boxart_url),
            href: `/player/games/${encodeURIComponent(g.system)}/${g.id}`,
            type: 'Game',
          }),
        ),
      );
    }
    // the things that group titles: genres, studios, networks, franchises
    if (cat) {
      const cover = (
        list: { id: number; rating: number | null; has_poster: boolean }[],
        kind: 'movie' | 'show',
      ) => {
        const pick = list
          .filter((x) => x.has_poster)
          .sort((a, b) => (b.rating ?? 0) - (a.rating ?? 0))[0];
        return pick ? posterUrl(kind, pick.id, 154) : null;
      };
      const browse: Hit[] = [];
      const add = (list: Hit[]) => browse.push(...list);
      if (genres && sections.movies)
        add(
          ranked(
            genres.movie,
            q,
            (g) => [g],
            (g) => ({
              key: `gm${g}`,
              title: g,
              sub: 'Movie genre',
              art: cover(
                cat.movies.filter((m) => m.genres.includes(g)),
                'movie',
              ),
              href: `/player/movies?tab=library&genre=${encodeURIComponent(g)}`,
              type: 'Genre',
            }),
          ),
        );
      if (genres && sections.tv)
        add(
          ranked(
            genres.show,
            q,
            (g) => [g],
            (g) => ({
              key: `gs${g}`,
              title: g,
              sub: 'TV genre',
              art: cover(
                cat.shows.filter((x) => x.genres.includes(g)),
                'show',
              ),
              href: `/player/tv?tab=library&genre=${encodeURIComponent(g)}`,
              type: 'Genre',
            }),
          ),
        );
      const names = (values: (string | null | undefined)[]) => [
        ...new Set(values.filter((v): v is string => !!v)),
      ];
      if (sections.movies) {
        add(
          ranked(
            names(cat.movies.map((m) => m.studio)),
            q,
            (n) => [n],
            (n) => ({
              key: `st${n}`,
              title: n,
              sub: 'Studio',
              art: cover(
                cat.movies.filter((m) => m.studio === n),
                'movie',
              ),
              href: `/player/movies/studio/${encodeURIComponent(n)}`,
              type: 'Studio',
            }),
          ),
        );
        const franchises = new Map<number, string>();
        for (const m of cat.movies)
          if (m.collection_id && m.collection) franchises.set(m.collection_id, m.collection);
        add(
          ranked(
            [...franchises.entries()],
            q,
            ([, n]) => [n.replace(/ Collection$/, '')],
            ([id, n]) => ({
              key: `fr${id}`,
              title: n.replace(/ Collection$/, ''),
              sub: 'Collection',
              art: cover(
                cat.movies.filter((m) => m.collection_id === id),
                'movie',
              ),
              href: `/player/movies/collection/${id}`,
              type: 'Collection',
            }),
          ),
        );
      }
      if (sections.tv)
        add(
          ranked(
            names(cat.shows.map((x) => x.network)),
            q,
            (n) => [n],
            (n) => ({
              key: `nw${n}`,
              title: n,
              sub: 'Network',
              art: cover(
                cat.shows.filter((x) => x.network === n),
                'show',
              ),
              href: `/player/tv/network/${encodeURIComponent(n)}`,
              type: 'Network',
            }),
          ),
        );
      push(
        'browse',
        'Genres, studios & collections',
        rank(browse, (h) => h.score),
      );
    }
    // titles you don't have: tmdb's, owned ones left to the groups above
    // by kind: tmdb numbers movies and shows apart (#2596)
    const ownedTmdb = new Set([
      ...(cat?.movies ?? []).filter((x) => x.tmdb_id).map((x) => `movie:${x.tmdb_id}`),
      ...(cat?.shows ?? []).filter((x) => x.tmdb_id).map((x) => `show:${x.tmdb_id}`),
    ]);
    push(
      'elsewhere',
      'Not in your library',
      ranked(
        (tmdb.data ?? []).filter(
          (r) =>
            r.kind !== 'person' &&
            !r.library_id &&
            !ownedTmdb.has(`${r.kind === 'movie' ? 'movie' : 'show'}:${r.tmdb_id}`) &&
            (r.kind === 'movie' ? sections.movies : sections.tv),
        ),
        q,
        (r) => [r.title, [], r.year],
        (r) => ({
          key: `t${r.kind}${r.tmdb_id}`,
          title: r.title,
          sub: [r.kind === 'movie' ? 'Movie' : 'TV show', r.year].filter(Boolean).join(' · '),
          art: remoteImage(r.poster),
          href: `/player/title/${r.kind}/${r.tmdb_id}`,
          type:
            r.kind === 'movie' ? 'Movie · not in your library' : 'TV show · not in your library',
        }),
        12,
      ),
    );
    // what plugins found, as they found it: their own order, a group each
    (fromPlugins.data?.sections ?? []).forEach((section, i) =>
      push(
        `plugin:${section.plugin}:${i}`,
        section.title ? `${section.title} · ${section.plugin_name}` : section.plugin_name,
        section.items.flatMap((item, n) => {
          const hit = pluginHit(section, item, `${i}:${n}`, plays);
          return hit ? [hit] : [];
        }),
      ),
    );
    return out;
  }, [
    searching,
    q,
    sections,
    catalog.data,
    tmdb.data,
    artists.data,
    albums.data,
    songs.data,
    youtube.data,
    podcasts.data,
    books.data,
    gamesCat.data,
    guideChannels,
    liveTv.data,
    musicPlaylists.data,
    videoPlaylists.data,
    navigate,
    genres,
    fromPlugins.data,
    plays,
  ]);

  // the single best thing, if it clearly leads: shown big up front
  const top = useMemo(() => {
    const best = groups
      .filter((g) => g.id !== 'elsewhere' && !g.id.startsWith('plugin:'))
      .flatMap((g) => g.hits.slice(0, 1))
      .sort((a, b) => b.score - a.score)[0];
    return best && best.score >= 65 ? best : null;
  }, [groups]);

  const shown = useMemo(
    () =>
      groups
        .filter((g) => filter === 'all' || g.id === filter)
        .map((g) => ({
          ...g,
          total: g.hits.length,
          hits: g.hits
            .filter((h) => filter !== 'all' || h.key !== top?.key)
            .slice(0, filter !== 'all' || expanded.has(g.id) ? EXPANDED : PER_GROUP),
        }))
        .filter((g) => g.hits.length),
    [groups, filter, expanded, top],
  );
  const flat = useMemo(
    () => [...(filter === 'all' && top ? [top] : []), ...shown.flatMap((g) => g.hits)],
    [shown, top, filter],
  );

  useEffect(() => setActive(0), [raw, filter]);

  // a result opened (by mouse, enter or a remote): the page changed, so the
  // panel goes and the box lets go of focus
  const href = useRouterState({ select: (st) => st.location.href });
  const lastHref = useRef(href);
  useEffect(() => {
    if (href === lastHref.current) return;
    lastHref.current = href;
    setOpen(false);
    if (document.activeElement === input.current) input.current?.blur();
  }, [href]);
  useEffect(() => {
    if (filter !== 'all' && !groups.some((g) => g.id === filter)) setFilter('all');
  }, [groups, filter]);

  const loading =
    searching &&
    (artists.isFetching ||
      albums.isFetching ||
      songs.isFetching ||
      tmdb.isFetching ||
      catalog.isLoading ||
      gamesCat.isLoading);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [open]);

  // "/" from anywhere in the player starts a search (ctrl/cmd+k is the help panel's, app wide)
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing =
        target &&
        (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable);
      if (event.key === '/' && !typing && !event.ctrlKey && !event.metaKey) {
        event.preventDefault();
        input.current?.focus();
        input.current?.select();
        setOpen(true);
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);

  const remember = (query: string) => {
    const next = [query, ...recent.filter((r) => r.toLowerCase() !== query.toLowerCase())].slice(
      0,
      8,
    );
    setRecent(next);
    writeRecent(next);
  };

  const go = (hit: Hit) => {
    remember(raw);
    setOpen(false);
    input.current?.blur();
    if (hit.onSelect) hit.onSelect();
    else if (hit.playNow) playItems([hit.playNow]);
    else void navigate({ to: hit.href as '/player' });
  };

  // where to go instead of typing: the player's own sections this profile has
  const browse = NAV.filter((n) => n.group !== 'main' && n.visible(sections));

  const close = () => {
    setOpen(false);
    input.current?.blur();
  };

  const hitRow = (hit: Hit, index: number, big = false, showType = true) => (
    <PlayerLink
      key={`${big ? 'top-' : ''}${hit.key}`}
      id={`${listId}-${index}`}
      href={hit.href}
      className={big ? s.searchTop : s.searchHit}
      data-active={index === active ? 'true' : undefined}
      role="option"
      aria-selected={index === active}
      onMouseEnter={() => setActive(index)}
      onClick={(e) => {
        remember(raw);
        setOpen(false);
        if (hit.onSelect) {
          // it does something here (a channel tunes in): enter already did
          e.preventDefault();
          hit.onSelect();
        } else if (hit.playNow) {
          // songs and videos play; albums, shows and the rest open
          e.preventDefault();
          playItems([hit.playNow]);
        }
      }}
      data-nav
    >
      {hit.art ? (
        <img
          className={big ? s.searchTopThumb : s.searchThumb}
          data-round={hit.round ? 'true' : undefined}
          data-poster={
            hit.type.startsWith('Movie') ||
            hit.type.startsWith('TV') ||
            hit.type === 'Audiobook' ||
            hit.type === 'Game'
              ? 'true'
              : undefined
          }
          src={hit.art.startsWith('/') ? appURL(hit.art) : hit.art}
          alt=""
          loading="lazy"
          onError={(e) => {
            e.currentTarget.style.display = 'none';
          }}
        />
      ) : (
        <span
          className={big ? s.searchTopThumb : s.searchThumb}
          data-round={hit.round ? 'true' : undefined}
          data-poster={
            hit.type.startsWith('Movie') ||
            hit.type.startsWith('TV') ||
            hit.type === 'Audiobook' ||
            hit.type === 'Game'
              ? 'true'
              : undefined
          }
        >
          {hit.title.charAt(0).toUpperCase()}
        </span>
      )}
      <span className={s.searchHitText}>
        {big ? <div className={s.searchTopType}>{hit.type}</div> : null}
        <div className={big ? s.searchTopTitle : s.searchHitTitle}>{hit.title}</div>
        {hit.sub ? <div className={s.searchHitSub}>{hit.sub}</div> : null}
      </span>
      {!big && showType ? (
        <span className={s.searchTypePill}>{hit.type.split(' · ')[0]}</span>
      ) : null}
    </PlayerLink>
  );

  let index = 0;
  const showStart = open && !searching && (recent.length > 0 || browse.length > 0);

  return (
    <div className={s.search} ref={ref} role="search" data-open={open ? 'true' : undefined}>
      <span className={s.searchIcon}>
        <SearchIcon />
      </span>
      <input
        ref={input}
        className={s.searchInput}
        type="search"
        placeholder="Search everything"
        aria-label="Search"
        role="combobox"
        aria-expanded={open && searching}
        aria-controls={listId}
        aria-activedescendant={open && flat.length ? `${listId}-${active}` : undefined}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            if (text) setText('');
            else {
              setOpen(false);
              input.current?.blur();
            }
            e.preventDefault();
          } else if (e.key === 'ArrowDown' && flat.length) {
            setActive((a) => Math.min(flat.length - 1, a + 1));
            e.preventDefault();
          } else if (e.key === 'ArrowUp' && flat.length) {
            setActive((a) => Math.max(0, a - 1));
            e.preventDefault();
          } else if (e.key === 'Enter' && flat[active]) {
            go(flat[active]);
            e.preventDefault();
          }
        }}
        data-nav
        data-own-arrows
      />
      {!text ? (
        <kbd className={s.searchKey} aria-hidden="true">
          /
        </kbd>
      ) : null}
      {/* phones: search is its own screen, and this leaves it */}
      <button
        type="button"
        className={s.searchCancel}
        onMouseDown={(e) => e.preventDefault()}
        onClick={() => {
          setText('');
          close();
        }}
      >
        Cancel
      </button>

      {showStart ? (
        <div className={s.searchPanel}>
          {recent.length ? (
            <div className={s.searchGroup}>
              <div className={s.searchGroupHead}>
                <span className={s.searchGroupLabel}>Recent searches</span>
                <button
                  type="button"
                  className={s.searchMore}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => {
                    setRecent([]);
                    writeRecent([]);
                  }}
                >
                  Clear
                </button>
              </div>
              {recent.map((r) => (
                <button
                  key={r}
                  type="button"
                  className={s.searchRecent}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => {
                    setText(r);
                    input.current?.focus();
                  }}
                  data-nav
                >
                  <SearchIcon />
                  <span className={s.searchRecentText}>{r}</span>
                </button>
              ))}
            </div>
          ) : null}
          {browse.length ? (
            <div className={s.searchGroup}>
              <div className={s.searchGroupHead}>
                <span className={s.searchGroupLabel}>Browse</span>
              </div>
              <div className={s.searchBrowse}>
                {browse.map((n) => (
                  <PlayerLink
                    key={n.to}
                    href={n.to}
                    className={s.searchBrowseTile}
                    onClick={() => close()}
                    data-nav
                  >
                    <span className={s.searchBrowseIcon} aria-hidden="true">
                      {n.icon}
                    </span>
                    {n.label}
                  </PlayerLink>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {open && (searching || isLink) ? (
        <div className={s.searchPanel} id={listId} role="listbox" aria-label="Search results">
          {isLink ? (
            <div className={s.searchGroup}>
              <div className={s.searchGroupLabel}>Pasted link</div>
              {linkQuery.isLoading ? (
                <div className={s.searchEmpty}>Resolving link…</div>
              ) : resolvedLink ? (
                <div className={s.searchLinkCard} data-link-resolved="true">
                  {resolvedLink.image_url ? (
                    <img
                      className={s.searchTopThumb}
                      src={
                        resolvedLink.image_url.startsWith('/')
                          ? appURL(resolvedLink.image_url)
                          : resolvedLink.image_url
                      }
                      alt=""
                    />
                  ) : (
                    <span className={s.searchTopThumb}>
                      {(resolvedLink.title || '?').charAt(0).toUpperCase()}
                    </span>
                  )}
                  <div className={s.searchLinkBody}>
                    <div className={s.searchTopType}>
                      {formatLinkMatchBadge(resolvedLink)}
                      {resolvedLink.kind ? ` · ${resolvedLink.kind}` : ''}
                      {resolvedLink.library?.in_library ? ' · In your library' : ''}
                    </div>
                    <div className={s.searchTopTitle}>{resolvedLink.title}</div>
                    <div className={s.searchHitSub}>
                      {[
                        resolvedLink.artist,
                        resolvedLink.album && resolvedLink.kind === 'track'
                          ? resolvedLink.album
                          : null,
                        resolvedLink.isrc ? `ISRC ${resolvedLink.isrc}` : null,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </div>
                    <div className={s.searchLinkActions}>
                      {resolvedLink.library?.playable && resolvedLink.library.track_id ? (
                        <button
                          type="button"
                          className={s.searchLinkBtn}
                          data-primary="true"
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => {
                            const lib = resolvedLink.library!;
                            playItems([
                              {
                                type: 'track',
                                id: String(lib.track_id),
                                title: resolvedLink.title || 'Track',
                                subtitle: resolvedLink.artist,
                                artwork: lib.album_id
                                  ? albumArtwork(lib.album_id)
                                  : resolvedLink.image_url || undefined,
                                href: lib.album_id
                                  ? `/player/music/album/${lib.album_id}`
                                  : '/player/music',
                                duration: resolvedLink.duration_ms
                                  ? resolvedLink.duration_ms / 1000
                                  : null,
                                parentId: lib.album_id ? String(lib.album_id) : undefined,
                                parentTitle: resolvedLink.album || undefined,
                              },
                            ]);
                            close();
                          }}
                        >
                          Play now
                        </button>
                      ) : null}
                      {resolvedLink.library?.album_id ? (
                        <button
                          type="button"
                          className={s.searchLinkBtn}
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => {
                            void navigate({
                              to: `/player/music/album/${resolvedLink.library!.album_id}` as '/player',
                            });
                            close();
                          }}
                        >
                          Open album
                        </button>
                      ) : null}
                      {resolvedLink.from_link ? (
                        <button
                          type="button"
                          className={s.searchLinkBtn}
                          data-primary="true"
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => {
                            openAddByLink(raw);
                            close();
                          }}
                        >
                          Make a playlist
                        </button>
                      ) : null}
                      {resolvedLink.actions?.wishlist ? (
                        <button
                          type="button"
                          className={s.searchLinkBtn}
                          disabled={linkActionState === 'busy' || linkActionState === 'wishlisted'}
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => {
                            setLinkActionState('busy');
                            void runLinkAction('wishlist', resolvedLink).then((r) =>
                              setLinkActionState(r.success ? 'wishlisted' : 'idle'),
                            );
                          }}
                        >
                          {linkActionState === 'wishlisted' ? 'On wishlist' : 'Add to wishlist'}
                        </button>
                      ) : null}
                      {resolvedLink.actions?.download_now ? (
                        <button
                          type="button"
                          className={s.searchLinkBtn}
                          data-primary="true"
                          disabled={linkActionState === 'busy' || linkActionState === 'queued'}
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => {
                            setLinkActionState('busy');
                            void runLinkAction('download', resolvedLink).then((r) =>
                              setLinkActionState(r.success ? 'queued' : 'idle'),
                            );
                          }}
                        >
                          {linkActionState === 'queued'
                            ? 'Queued'
                            : resolvedLink.kind === 'album'
                              ? 'Download album'
                              : 'Download now'}
                        </button>
                      ) : null}
                    </div>
                  </div>
                </div>
              ) : (
                <div className={s.searchEmpty}>
                  {linkQuery.data?.error || "Couldn't resolve that link."}
                </div>
              )}
            </div>
          ) : null}

          {!isLink && groups.length > 1 ? (
            <div className={s.searchFilters} role="tablist" aria-label="Show">
              {[{ id: 'all', label: 'All' }, ...groups].map((g) => (
                <button
                  key={g.id}
                  type="button"
                  role="tab"
                  aria-selected={filter === g.id}
                  className={s.searchFilter}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setFilter(g.id)}
                >
                  {g.label === 'Genres, studios & collections' ? 'Browse' : g.label}
                </button>
              ))}
            </div>
          ) : null}

          {filter === 'all' && top ? (
            <div className={s.searchGroup}>
              <div className={s.searchGroupLabel}>Top result</div>
              {hitRow(top, index++, true)}
            </div>
          ) : null}

          {shown.map((group) => (
            <div key={group.id} className={s.searchGroup}>
              <div className={s.searchGroupHead}>
                <span className={s.searchGroupLabel}>{group.label}</span>
                {filter === 'all' &&
                group.total > PER_GROUP + (group.hits.length < PER_GROUP ? 1 : 0) ? (
                  <button
                    type="button"
                    className={s.searchMore}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() =>
                      setExpanded((prev) => {
                        const next = new Set(prev);
                        if (next.has(group.id)) next.delete(group.id);
                        else next.add(group.id);
                        return next;
                      })
                    }
                  >
                    {expanded.has(group.id) ? 'Fewer' : `All ${group.total}`}
                  </button>
                ) : null}
              </div>
              {/* a group of one kind says what it is once, in its label: the
                  rows only name their kind where the group mixes them */}
              {group.hits.map((hit) =>
                hitRow(
                  hit,
                  index++,
                  false,
                  new Set(group.hits.map((h) => h.type.split(' · ')[0])).size > 1,
                ),
              )}
            </div>
          ))}

          {!isLink && !shown.length && !top ? (
            <div className={s.searchEmpty}>
              {loading ? 'Searching…' : `Nothing matches “${raw}”`}
            </div>
          ) : !isLink && loading ? (
            <div className={s.searchStatus}>Still looking…</div>
          ) : null}
          <div className={s.searchHint} aria-hidden="true">
            <span>
              <kbd>↑</kbd>
              <kbd>↓</kbd> to move
            </span>
            <span>
              <kbd>enter</kbd> to open
            </span>
            <span>
              <kbd>esc</kbd> to clear
            </span>
          </div>
        </div>
      ) : null}
    </div>
  );
}
