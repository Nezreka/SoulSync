import {
  keepPreviousData,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { createFileRoute, useNavigate, useRouteContext } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import { appURL } from '@/platform/url-base';

import type { ChannelFilter } from './-lib/channels';

import {
  CHANNEL_GROUPS,
  matchesFilter,
  applyLineup,
  channelMatches,
  specFromRule,
  marathonItems,
  marathonSeasons,
  type FullShow,
  type Channel,
  type PeopleTitles,
  type SavedChannel,
} from './-lib/channels';
import {
  dayLabel,
  GUIDE_WINDOW_HOURS,
  guideWindow,
  loadRules,
  PX_PER_MINUTE,
  saveRules,
} from './-lib/guide';
import { guideChannelList, scheduledChannels } from './-lib/guide-assembly';
import { sharedCommercials } from './-lib/guide-schedule';
import { albumArtwork } from './-lib/images';
import {
  fetchGuideSources,
  fetchLiveChannels,
  fetchLivePrograms,
  type GuideSources,
  type LiveChannel,
} from './-lib/live';
import { liveChannelToGuideChannel, liveSchedule } from './-lib/live-guide';
import {
  channelPassesLive,
  liveFiltersActive,
  TONE_LABEL,
  type CategoryTone,
} from './-lib/live-marks';
import { mergeIntoBlocks, programsInWindow, type GuideProgram } from './-lib/schedule';
import {
  favoritesNowQuery,
  favoritesQuery,
  guideChannelsQuery,
  personTitlesQuery,
  guideEdits,
  lineupQuery,
  showDetailQuery,
  musicChannelsQuery,
  playlistQuery,
  saveFavorites,
  seededSongsQuery,
  playlistsQuery,
  studioCollectionsQuery,
  guideCatalogQuery,
  guideCommercialsQuery,
  guidePremieresQuery,
  guideSeasonsQuery,
} from './-player.api';
import { ChannelForm } from './-ui/guide-form';
import { GuideDetail, GuideGrid, OnNow, type Picked } from './-ui/guide-grid';
import { GuideInline } from './-ui/guide-inline';
import { GuidePop, GuideStrip } from './-ui/guide-pop';
import { SearchIcon } from './-ui/icons';
import { Empty, PageTitle, Tabs, styles as s } from './-ui/kit';
import { LineupEditor } from './-ui/lineup-editor';
import { LiveGuideFilters, useLiveFilters } from './-ui/live-guide-filters';
import { LiveListingsNote } from './-ui/live-listings-note';
import { LivePlayerModal } from './-ui/live-player';
import { notifyError } from './-ui/notice';
import { setLineup } from './-ui/playback/tuner';
import { useSections } from './-ui/sections';
import { ConfirmSheet } from './-ui/sheet';
import { YourChannels } from './-ui/your-channels';

type GuideView = 'grid' | 'now';

export const Route = createFileRoute('/player/guide')({
  validateSearch: (
    search: Record<string, unknown>,
  ): { view?: GuideView; filter?: ChannelFilter } => {
    const out: { view?: GuideView; filter?: ChannelFilter } = {};
    if (search.view === 'grid' || search.view === 'now') out.view = search.view;
    if (['all', 'favorites', 'video', 'music', 'kids'].includes(String(search.filter)))
      out.filter = search.filter as ChannelFilter;
    return out;
  },
  component: GuidePage,
});

const PLAYLIST_CHANNELS = 8;
const MUSIC_POOL = 300;
/** how far the guide browses back and ahead, in hours */
const BROWSE_HOURS = 2;
const BROWSE_LIMIT = 24;

function useNow(everyMs = 10_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), everyMs);
    return () => clearInterval(id);
  }, [everyMs]);
  return now;
}

/** the music channel's pool: songs from all over the library, others each day */
function useMusicPool(enabled: boolean) {
  const songs = useQuery({
    ...seededSongsQuery(`music|${new Date().toDateString()}`, MUSIC_POOL),
    enabled,
  });
  return useMemo(
    () =>
      (songs.data?.songs ?? []).map((song) => ({
        id: song.id,
        title: song.title,
        artist: song.artist_name,
        seconds: song.duration ? song.duration / 1000 : null,
        href: song.album_id ? `/player/music/album/${song.album_id}` : undefined,
        art: song.album_id
          ? appURL(`/api/library/v2/artwork/album/${song.album_id}?size=thumb`)
          : null,
      })),
    [songs.data],
  );
}

/** what a viewer picked to see in the guide (#2673), kept on this screen */
type SourceView = 'all' | 'live' | 'soulsync';
const SOURCE_VIEW_KEY = 'ss-guide-sources';
/** live airings coloured by category (#2694): 'off' turns it off */
const COLORS_KEY = 'ss-guide-colors';
/** the program preview folded away (#2692) */
const PREVIEW_FOLDED_KEY = 'ss-guide-preview-folded';
const TONES: CategoryTone[] = ['sports', 'movie', 'kids', 'news', 'other'];

/** the grid cell a picked program is drawn as (its key there) */
function pickedKey(p: Picked | null): string | undefined {
  if (!p) return undefined;
  return p.block ? `${p.block.start}` : `${p.program.key}-${p.program.start}`;
}

/** when the grid draws it: a set starts with its first song */
const startOf = (p: Picked): number => p.block?.start ?? p.program.start;

function useFavorites() {
  const queryClient = useQueryClient();
  const favorites = useQuery(favoritesQuery());
  const save = useMutation({
    mutationFn: saveFavorites,
    onMutate: async (next) => {
      await queryClient.cancelQueries({ queryKey: favoritesQuery().queryKey });
      const before = queryClient.getQueryData(favoritesQuery().queryKey);
      queryClient.setQueryData(favoritesQuery().queryKey, next);
      return { before };
    },
    onError: (e, _next, ctx) => {
      if (ctx?.before) queryClient.setQueryData(favoritesQuery().queryKey, ctx.before);
      notifyError("Couldn't save your favorites")(e);
    },
    // home's Favorite channels row follows
    onSettled: () => queryClient.invalidateQueries({ queryKey: favoritesNowQuery().queryKey }),
  });
  const list = favorites.data ?? [];
  const set = useMemo(() => new Set(list), [list]);
  const toggle = (channel: Channel) =>
    save.mutate(
      set.has(channel.id) ? list.filter((id) => id !== channel.id) : [...list, channel.id],
    );
  return { list, set, toggle };
}

function GuidePage() {
  const sections = useSections();
  const { shell } = useRouteContext({ from: '/player' });
  const profileId = shell.profile?.profileId ?? 0;
  const search = Route.useSearch();
  const view = search.view ?? 'grid';
  // Channels or Favorites is remembered for this profile (#2710): a visit
  // without a filter in the address opens the one picked last
  const rowsKey = `ss.guide.rows.${profileId}`;
  const filter: ChannelFilter =
    search.filter ??
    (() => {
      try {
        return window.localStorage.getItem(rowsKey) === 'favorites' ? 'favorites' : 'all';
      } catch {
        return 'all';
      }
    })();
  const navigate = useNavigate({ from: '/player/guide' });
  const now = useNow();
  const [offset, setOffset] = useState(0);
  // the day's frozen pool: the same one every device schedules from
  const catalog = useQuery({ ...guideCatalogQuery(), enabled: sections.video });
  const studioCols = useQuery({
    ...studioCollectionsQuery(),
    enabled: sections.video,
    retry: false,
  });
  const playlists = useQuery({ ...playlistsQuery(), enabled: sections.music });
  const musicChannels = useQuery({ ...musicChannelsQuery(), enabled: sections.music });
  const firstPlaylists = useMemo(
    () =>
      (playlists.data?.yours ?? []).filter((p) => p.track_count > 2).slice(0, PLAYLIST_CHANNELS),
    [playlists.data],
  );
  const playlistTracks = useQueries({
    queries: firstPlaylists.map((p) => ({ ...playlistQuery(p.id), enabled: sections.music })),
  });
  const musicPool = useMusicPool(sections.music);
  const favorites = useFavorites();
  const made = useQuery(guideChannelsQuery());
  const lineupQ = useQuery(lineupQuery());
  const commConfigQ = useQuery(guideCommercialsQuery());
  const premieresQ = useQuery({ ...guidePremieresQuery(), enabled: sections.video });
  const seasonsQ = useQuery({ ...guideSeasonsQuery(), enabled: sections.video });
  const queryClient = useQueryClient();
  const [making, setMaking] = useState<SavedChannel | 'new' | null>(null);
  const [editingLineup, setEditingLineup] = useState(false);
  const [listingMade, setListingMade] = useState(false);
  const [removing, setRemoving] = useState<SavedChannel | null>(null);
  const madeList = useMemo(
    () => [...(made.data?.server ?? []), ...(made.data?.mine ?? [])],
    [made.data],
  );
  const refreshMade = () => queryClient.invalidateQueries({ queryKey: ['player', 'guide'] });

  // channels made before they lived on the server: moved there once, then gone from this browser
  const moved = useRef(false);
  useEffect(() => {
    if (moved.current || !made.data || made.data.mine.length) return;
    const local = loadRules(profileId);
    moved.current = true;
    if (!local.length) return;
    // only the ones the server took leave this browser: a failure (server
    // down, a rule it refuses) keeps them here for the next visit to try
    void Promise.all(
      local.map((r) =>
        guideEdits.add('mine', specFromRule(r)).then(
          () => true,
          () => false,
        ),
      ),
    ).then((done) => {
      saveRules(
        profileId,
        local.filter((_, i) => !done[i]),
      );
      void refreshMade();
    });
  }, [made.data, profileId]);

  // a marathon channel airs every episode of its show, in order; a picked
  // show airs every episode too (the catalog only samples them)
  const marathonShows = useMemo(
    () => [
      ...new Set([
        ...madeList.map((c) => c.spec.show).filter((x): x is number => !!x),
        ...madeList.flatMap((c) =>
          (c.spec.picks ?? []).filter((p) => p.type === 'show').map((p) => Number(p.id)),
        ),
      ]),
    ],
    [madeList],
  );
  const marathonDetails = useQueries({
    queries: marathonShows.map((id) => ({ ...showDetailQuery(id), enabled: sections.tv })),
  });
  const marathonKey = marathonDetails.map((q) => q.dataUpdatedAt).join(',');
  const marathons = useMemo(() => {
    const map = new Map<number, FullShow>();
    marathonShows.forEach((id, i) => {
      const show = marathonDetails[i]?.data;
      if (show)
        map.set(id, {
          title: show.title,
          episodes: marathonItems(show),
          seasons: marathonSeasons(show),
        });
    });
    return map;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [marathonShows, marathonKey]);
  // a channel of someone's work: their films and shows
  const personIds = useMemo(
    () => [...new Set(madeList.flatMap((c) => (c.spec.people ?? []).map((p) => p.id)))],
    [madeList],
  );
  const personTitles = useQueries({
    queries: personIds.map((id) => ({ ...personTitlesQuery(id), enabled: sections.video })),
  });
  const personKey = personTitles.map((q) => q.dataUpdatedAt).join(',');
  const peopleFor = useMemo(() => {
    const byId = new Map(personIds.map((id, i) => [id, personTitles[i]?.data]));
    return (spec: SavedChannel['spec']): PeopleTitles | null => {
      const all = (spec.people ?? []).map((p) => byId.get(p.id));
      if (!all.length || all.some((x) => !x)) return null;
      return {
        movies: new Set(all.flatMap((x) => x!.movies)),
        shows: new Set(all.flatMap((x) => x!.shows)),
      };
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [personIds, personKey]);
  // added-in-the-last-n-days moves once a day, not every tick
  const today = Math.floor(now / 86_400_000) * 86_400_000;
  const [picked, setPickedOnly] = useState<Picked | null>(null);
  const [watchingLive, setWatchingLive] = useState<{
    channel: LiveChannel;
    title?: string;
    startTs?: number;
    endTs?: number;
  } | null>(null);
  const liveChannelsQuery = useQuery({
    queryKey: ['player', 'live-channels'],
    queryFn: () => fetchLiveChannels(false),
    staleTime: 60_000,
    retry: false,
  });
  const liveProgramsQuery = useQuery({
    queryKey: ['player', 'live-programs', Math.floor(now / 300_000)],
    queryFn: () => {
      const startS = Math.floor(now / 1000) - 1800;
      return fetchLivePrograms(startS, startS + GUIDE_WINDOW_HOURS * 3600);
    },
    enabled: (liveChannelsQuery.data?.length ?? 0) > 0,
    staleTime: 60_000,
    // the window moves every 5 minutes: the listings on screen stay until the
    // next ones are in, instead of the grid going blank each time (#2727)
    placeholderData: keepPreviousData,
    // a failed fetch (a busy server turns calls away) is tried again in
    // seconds: with no retry the grid stayed blank until the next window
    retry: 3,
    retryDelay: (attempt) => Math.min(8000, 1000 * 2 ** attempt),
  });
  // the program it was picked from: the card pops in beside it
  const [pickedAt, setPickedAt] = useState<HTMLElement | null>(null);
  const [pickedByKey, setPickedByKey] = useState(false);
  const setPicked = (next: Picked | null, at?: HTMLElement, byKey = false) => {
    setPickedOnly(next);
    setPickedAt(at ?? null);
    setPickedByKey(byKey);
  };
  // what the pointer or focus rests on in the grid; settles before the panel follows
  const [preview, setPreview] = useState<Picked | null>(null);
  const previewTimer = useRef<number | undefined>(undefined);
  const hoverPreview = (p: Picked) => {
    window.clearTimeout(previewTimer.current);
    previewTimer.current = window.setTimeout(() => setPreview(p), 140);
  };
  useEffect(() => () => window.clearTimeout(previewTimer.current), []);

  // the query results change identity every render; when their data lands is what matters
  const playlistKey = playlistTracks.map((q) => q.dataUpdatedAt).join(',');
  const playlistData = useRef(playlistTracks);
  playlistData.current = playlistTracks;

  const cat = useMemo(
    () =>
      catalog.data ?? {
        movies: [],
        shows: [],
        youtube: [],
        recent_episodes: [],
        kinds: { movies: false, shows: false, youtube: false },
      },
    [catalog.data],
  );
  // the same list the server builds for the tv and phone apps (-lib/guide-assembly.ts)
  const allChannels = useMemo(
    () =>
      guideChannelList({
        catalog: cat,
        studioCollections: studioCols.data,
        musicPool,
        playlists: firstPlaylists.map((p, i) => ({
          id: p.id,
          name: p.name,
          songs: playlistData.current[i]?.data?.songs ?? [],
        })),
        seasons: seasonsQ.data ?? [],
        musicChannels: musicChannels.data ?? [],
        made: madeList,
        marathons,
        peopleFor,
        today,
        albumArt: albumArtwork,
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      cat,
      studioCols.data,
      musicPool,
      seasonsQ.data,
      musicChannels.data,
      playlistKey,
      madeList,
      marathons,
      peopleFor,
      firstPlaylists,
      today,
    ],
  );

  // this profile's lineup: its order and names; what it hid stays out of the guide
  const lined = useMemo(
    () => applyLineup(allChannels, lineupQ.data ?? []),
    [allChannels, lineupQ.data],
  );
  // no "air the unseen first" here: a channel is one shared timeline, the same
  // on every device and every profile, so what one profile has seen can't shape it
  const commercials = useMemo(() => sharedCommercials(commConfigQ.data), [commConfigQ.data]);

  const channels = useMemo(
    () => scheduledChannels(lined, today, commercials, premieresQ.data),
    [lined, today, commercials, premieresQ.data],
  );
  const numbers = useMemo(() => new Map(channels.map((c) => [c.id, c.number])), [channels]);

  // channel up / down follow the guide's numbers, from anywhere in the player
  useEffect(
    () => setLineup([...channels].sort((a, b) => (a.number ?? 0) - (b.number ?? 0))),
    [channels],
  );

  const { from, to } = guideWindow(now, offset);
  // a schedule only changes when the window or the half hour does
  const halfHour = Math.floor(now / 1_800_000);
  const schedules = useMemo(() => {
    const anchor = halfHour * 1_800_000;
    const map = new Map<string, GuideProgram[]>();
    for (const channel of channels)
      map.set(
        channel.id,
        programsInWindow(
          channel.id,
          channel.pool,
          Math.min(from, anchor),
          Math.max(to, anchor + 4 * 3_600_000),
          { ...channel.schedule, ordered: channel.ordered },
        ),
      );
    return map;
  }, [channels, from, to, halfHour]);

  // live tv on the same timeline (#2672): each channel's real airings, keyed
  // like any channel. what the admin lets the guide show, and what this
  // viewer picked: everything, live tv only, or soulsync's channels (#2673)
  const sourcesQ = useQuery({
    queryKey: ['player', 'live-guide-sources'],
    queryFn: fetchGuideSources,
    staleTime: 60_000,
    retry: false,
    enabled: (liveChannelsQuery.data?.length ?? 0) > 0,
  });
  const allowed: GuideSources = sourcesQ.data ?? {
    iptv: true,
    ota: true,
    generated: true,
    custom: true,
  };
  const [sourceView, setSourceViewState] = useState<SourceView>(() => {
    try {
      const v = window.localStorage.getItem(SOURCE_VIEW_KEY);
      return v === 'live' || v === 'soulsync' ? v : 'all';
    } catch {
      return 'all';
    }
  });
  const setSourceView = (v: SourceView) => {
    setSourceViewState(v);
    try {
      window.localStorage.setItem(SOURCE_VIEW_KEY, v);
    } catch {
      /* private mode: it opens on everything */
    }
  };
  const liveGuide = useMemo(() => {
    const programs = liveProgramsQuery.data ?? {};
    return (liveChannelsQuery.data ?? [])
      .filter((ch) => (ch.source_kind === 'hdhomerun' ? allowed.ota : allowed.iptv))
      .map((ch) => {
        const progs = programs[ch.id] ?? programs[ch.effective_epg_id] ?? [];
        const channel = liveChannelToGuideChannel(ch, progs);
        return { channel, schedule: liveSchedule(channel, progs) };
      });
  }, [liveChannelsQuery.data, liveProgramsQuery.data, allowed.ota, allowed.iptv]);
  const allSchedules = useMemo(() => {
    if (!liveGuide.length) return schedules;
    const map = new Map(schedules);
    for (const l of liveGuide) map.set(l.channel.id, l.schedule);
    return map;
  }, [schedules, liveGuide]);
  const hasLive = liveGuide.length > 0;
  const showLive = hasLive && sourceView !== 'soulsync';
  const showOwn = !hasLive || sourceView !== 'live';
  const ownAllowed = (c: Channel) =>
    c.kind === 'rule' || c.kind === 'server' ? allowed.custom : allowed.generated;

  const [find, setFind] = useState('');
  // the live lineup's groups and the feed's genres, for its own filters (#2695)
  const liveFilters = useLiveFilters(profileId);
  const liveGroups = useMemo(() => {
    const counts = new Map<string, { name: string; channels: number }>();
    for (const { channel } of liveGuide) {
      for (const name of channel.groups ?? []) {
        const k = name.toLowerCase();
        counts.set(k, {
          name: counts.get(k)?.name ?? name,
          channels: (counts.get(k)?.channels ?? 0) + 1,
        });
      }
    }
    return [...counts.values()].sort((a, b) => a.name.localeCompare(b.name));
  }, [liveGuide]);
  const liveGenres = useMemo(() => {
    const seen = new Map<string, string>();
    for (const { schedule } of liveGuide)
      for (const p of schedule)
        for (const c of p.live?.categories ?? [])
          if (!seen.has(c.toLowerCase())) seen.set(c.toLowerCase(), c);
    return [...seen.values()].sort((a, b) => a.localeCompare(b));
  }, [liveGuide]);
  const liveOn = showLive && liveFiltersActive(liveFilters.filters);
  const passes = (c: Channel) =>
    !liveOn || channelPassesLive(c, allSchedules.get(c.id) ?? [], liveFilters.filters);
  const shown = (showOwn ? channels.filter(ownAllowed) : []).filter(
    (c) => matchesFilter(c, filter, favorites.set) && channelMatches(c, find) && passes(c),
  );
  const liveRows = (showLive ? liveGuide.map((l) => l.channel) : []).filter(
    (c) => matchesFilter(c, filter, favorites.set) && channelMatches(c, find) && passes(c),
  );
  // category colours on the live airings (#2694): on unless turned off
  const [colors, setColorsState] = useState(() => {
    try {
      return window.localStorage.getItem(COLORS_KEY) !== 'off';
    } catch {
      return true;
    }
  });
  const setColors = (on: boolean) => {
    setColorsState(on);
    try {
      window.localStorage.setItem(COLORS_KEY, on ? 'on' : 'off');
    } catch {
      /* private mode: kept for the visit */
    }
  };
  // the program preview folds away (#2692), remembered on this device
  const [stripFolded, setStripFoldedState] = useState(() => {
    try {
      return window.localStorage.getItem(PREVIEW_FOLDED_KEY) === '1';
    } catch {
      return false;
    }
  });
  const toggleStrip = () => {
    const next = !stripFolded;
    setStripFoldedState(next);
    try {
      window.localStorage.setItem(PREVIEW_FOLDED_KEY, next ? '1' : '0');
    } catch {
      /* private mode */
    }
  };
  // every channel once, in its own place: a starred one is no longer
  // repeated in a group at the top (#2710). Favorites is the corner's button
  const groups = [
    { kind: 'live', label: 'Live TV', channels: liveRows },
    ...CHANNEL_GROUPS.map((group) => ({
      kind: group.kind as string,
      label: group.label,
      channels: shown.filter((c) => c.kind === group.kind),
    })),
  ].filter((group) => group.channels.length);

  // the guide fits the screen: the panel above and the channels below, the
  // channels scrolling inside. measured from where the stage starts to the
  // bottom of the screen (or the top of the playing bar)
  const stage = useRef<HTMLDivElement>(null);
  const [stageH, setStageH] = useState<string | undefined>(undefined);
  useEffect(() => {
    const measure = () => {
      const el = stage.current;
      if (!el) return;
      const bar = document.querySelector('section[aria-label="Now playing"]');
      const bottom = bar ? bar.getBoundingClientRect().top : window.innerHeight;
      const top = el.getBoundingClientRect().top + (el.closest('main')?.scrollTop ?? 0);
      setStageH(`${Math.max(360, Math.floor(bottom - top - 16))}px`);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(document.body);
    window.addEventListener('resize', measure);
    // the playing bar comes and goes without the page changing size: closing
    // it left its height empty under the guide. look again when it does
    let frame = 0;
    const soon = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(measure);
    };
    const root = document.querySelector('[data-player-root]') ?? document.body;
    const mo = new MutationObserver((changes) => {
      if (changes.some((c) => c.addedNodes.length || c.removedNodes.length)) soon();
    });
    mo.observe(root, { childList: true, subtree: true });
    return () => {
      ro.disconnect();
      mo.disconnect();
      cancelAnimationFrame(frame);
      window.removeEventListener('resize', measure);
    };
  }, [view, making]);

  // a live channel's program: what airs now opens the live player; a later
  // one shows in the panel above, the way a hovered program does (#2672)
  const watchLive = (liveId: string, at: number = Date.now()) => {
    const ch = liveChannelsQuery.data?.find((c) => c.id === liveId);
    if (!ch) return;
    const progs =
      liveProgramsQuery.data?.[ch.id] ?? liveProgramsQuery.data?.[ch.effective_epg_id] ?? [];
    const airing = progs.find(
      (p) =>
        p.start_ts * 1000 <= at &&
        p.end_ts * 1000 > at &&
        !(p as { placeholder?: boolean }).placeholder,
    );
    setWatchingLive({
      channel: ch,
      title: airing?.title,
      startTs: airing?.start_ts,
      endTs: airing?.end_ts,
    });
  };
  const openAt = picked ? { channel: picked.channel.id, start: startOf(picked) } : null;
  const pickProgram = (next: Picked, at?: HTMLElement, byKey = false) => {
    // in the grid every program opens under its own row, and picking it again
    // closes it (#3190). its Watch now, or the channel's name, tunes in
    if (view === 'grid') {
      const same = openAt?.channel === next.channel.id && openAt.start === startOf(next);
      setPicked(same ? null : next, at, byKey);
      return;
    }
    const liveId = next.channel.liveChannelId;
    if (!liveId) {
      setPicked(next, at);
      return;
    }
    const t = Date.now();
    if (next.program.start <= t && next.program.end > t) watchLive(liveId, t);
    else setPreview(next);
  };
  const closePicked = () => {
    const inside = document.activeElement?.closest('[data-guide-detail]');
    setPicked(null);
    // back on the program it was opened from
    if (inside && pickedAt?.isConnected) pickedAt.focus({ preventScroll: true });
  };
  // a live channel tuned from its row or On Now (playback/tuner sends it here)
  useEffect(() => {
    const onWatch = (e: Event) => {
      const id = (e as CustomEvent<{ id?: string }>).detail?.id;
      if (id) watchLive(id);
    };
    document.addEventListener('soulsync:live-watch', onWatch);
    return () => document.removeEventListener('soulsync:live-watch', onWatch);
  });

  // the made channel the panel shows, when it is one and this viewer may
  // change or remove it from there
  const pickedMade = picked
    ? madeList.find((m) => `made-${m.id}` === picked.channel.id)
    : undefined;
  const mayChange =
    pickedMade && (pickedMade.scope === 'mine' || made.data?.can_edit_server)
      ? pickedMade
      : undefined;

  // the panel above the grid starts on what's on now on the first channel
  const firstChannel = groups[0]?.channels[0];
  // a preview from before a filter or search changed is stale: clear it (#2692)
  const filtersKey = JSON.stringify(liveFilters.filters);
  useEffect(() => {
    setPreview(null);
    setPickedOnly(null);
  }, [filter, find, sourceView, filtersKey, view]);
  const firstOn = useMemo<Picked | null>(() => {
    if (!firstChannel) return null;
    const programs = allSchedules.get(firstChannel.id) ?? [];
    const program = programs.find((p) => p.start <= now && p.end > now);
    if (!program) return null;
    const block = firstChannel.music
      ? mergeIntoBlocks(programs).find((b) => b.start <= now && b.end > now)
      : undefined;
    return { channel: firstChannel, program, block };
  }, [firstChannel, allSchedules, now]);

  // the music channels take a library pass the first time; the guide doesn't wait for them
  const loading = catalog.isLoading || playlists.isLoading;
  const tuningMusic = musicChannels.isLoading && musicChannels.fetchStatus === 'fetching';
  const setSearch = (next: { view?: GuideView; filter?: ChannelFilter }) => {
    if (next.filter === 'favorites' || next.filter === 'all') {
      try {
        window.localStorage.setItem(
          rowsKey,
          next.filter === 'favorites' ? 'favorites' : 'channels',
        );
      } catch {
        /* private mode: kept for the visit */
      }
    }
    void navigate({ search: (prev) => ({ ...prev, ...next }), replace: true });
  };

  return (
    <>
      <div className={s.toolbar}>
        <PageTitle>Guide</PageTitle>
        <div className={s.fieldRow}>
          <Tabs
            label="View"
            value={view}
            options={[
              { value: 'grid', label: 'Grid' },
              { value: 'now', label: 'On now' },
            ]}
            onChange={(next) => setSearch({ view: next })}
          />
          <button type="button" className={s.btn} onClick={() => setEditingLineup(true)} data-nav>
            Your lineup
          </button>
          <button type="button" className={s.btn} onClick={() => setListingMade(true)} data-nav>
            Your channels
          </button>
          <button type="button" className={s.btnPrimary} onClick={() => setMaking('new')} data-nav>
            Make a channel
          </button>
        </div>
      </div>

      <div className={s.guideBar}>
        <label className={s.guideFind}>
          <SearchIcon />
          <input
            type="search"
            placeholder="Find a channel"
            value={find}
            onChange={(e) => setFind(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') setFind('');
            }}
            aria-label="Find a channel by name or number"
          />
        </label>
        {hasLive && (allowed.generated || allowed.custom) ? (
          <label className={s.guideSources}>
            Show
            <select
              aria-label="Which channels the guide shows"
              value={sourceView}
              onChange={(e) => setSourceView(e.target.value as SourceView)}
              data-nav
            >
              <option value="all">Every channel</option>
              <option value="live">Live TV only</option>
              <option value="soulsync">SoulSync channels only</option>
            </select>
          </label>
        ) : null}
        <div className={s.chips} role="tablist" aria-label="Channels">
          {(
            [
              ['all', 'All'],
              ['favorites', 'Favorites'],
              ['video', 'Movies & TV'],
              ['music', 'Music'],
              ['kids', 'Kids'],
            ] as [ChannelFilter, string][]
          ).map(([value, text]) => (
            <button
              key={value}
              type="button"
              role="tab"
              className={s.filterChip}
              aria-selected={filter === value}
              onClick={() => setSearch({ filter: value })}
              data-nav
            >
              {text}
            </button>
          ))}
        </div>
        {view === 'grid' ? (
          <div className={s.timeNav}>
            <button
              type="button"
              className={s.btn}
              disabled={offset <= -BROWSE_LIMIT}
              onClick={() => setOffset((o) => o - BROWSE_HOURS)}
              data-nav
            >
              ‹ Earlier
            </button>
            <button
              type="button"
              className={s.btn}
              aria-pressed={offset === 0}
              onClick={() => setOffset(0)}
              data-nav
            >
              Now
            </button>
            <button
              type="button"
              className={s.btn}
              disabled={offset >= BROWSE_LIMIT}
              onClick={() => setOffset((o) => o + BROWSE_HOURS)}
              data-nav
            >
              Later ›
            </button>
            <span className={s.notYet}>{dayLabel(from, now)}</span>
          </div>
        ) : null}
      </div>

      {showLive ? (
        <div className={s.guideLiveBar}>
          <LiveGuideFilters
            groups={liveGroups}
            genres={liveGenres}
            filters={liveFilters.filters}
            pinned={liveFilters.pinned}
            onChange={liveFilters.setFilters}
            onPin={liveFilters.setPinned}
          />
          {view === 'grid' ? (
            <div className={s.toneLegend} aria-label="Category colours">
              <label>
                <input
                  type="checkbox"
                  checked={colors}
                  onChange={(e) => setColors(e.target.checked)}
                  data-nav
                />{' '}
                Colour by category
              </label>
              {colors
                ? TONES.map((t) => (
                    <span key={t}>
                      <span className={s.toneSwatch} data-tone={t} aria-hidden="true" />
                      {TONE_LABEL[t]}
                    </span>
                  ))
                : null}
            </div>
          ) : null}
        </div>
      ) : null}

      {making ? (
        <ChannelForm
          catalog={cat}
          editing={making === 'new' ? null : making}
          canServer={!!made.data?.can_edit_server}
          onCancel={() => setMaking(null)}
          onSaved={() => {
            setMaking(null);
            void refreshMade();
          }}
        />
      ) : null}

      {listingMade ? (
        <YourChannels
          made={madeList}
          channels={lined.map((c) => ({ ...c, number: numbers.get(c.id) }))}
          canEditServer={!!made.data?.can_edit_server}
          onEdit={(c) => {
            setListingMade(false);
            setMaking(c);
          }}
          onRemove={(c) => setRemoving(c)}
          onMake={() => {
            setListingMade(false);
            setMaking('new');
          }}
          onClose={() => setListingMade(false)}
        />
      ) : null}

      {editingLineup ? (
        <LineupEditor
          channels={lined.map((c) => ({ ...c, number: numbers.get(c.id) }))}
          made={madeList}
          canEditServer={!!made.data?.can_edit_server}
          onChanged={() =>
            void queryClient.invalidateQueries({ queryKey: ['player', 'guide', 'lineup'] })
          }
          onEdit={(c) => {
            setEditingLineup(false);
            setMaking(c);
          }}
          onRemove={(c) => setRemoving(c)}
          onClose={() => setEditingLineup(false)}
        />
      ) : null}

      {removing ? (
        <ConfirmSheet
          title={`Remove ${removing.spec.name}?`}
          confirm="Remove"
          danger
          onClose={() => setRemoving(null)}
          onConfirm={() => {
            void guideEdits
              .remove(removing.id)
              .then(() => {
                setRemoving(null);
                setPicked(null);
                void refreshMade();
              })
              .catch((e: unknown) => {
                setRemoving(null);
                notifyError("Couldn't remove that channel")(e);
              });
          }}
        >
          {removing.scope === 'server'
            ? 'It goes from the guide for everyone on this server.'
            : 'It goes from your guide. The movies and shows on it stay in your library.'}
        </ConfirmSheet>
      ) : null}

      {/* the panel on top stays put; the channels scroll under it inside the screen */}
      <div
        ref={stage}
        className={s.guideStage}
        style={{ '--stage-h': stageH } as React.CSSProperties}
      >
        {view === 'grid' && (preview ?? firstOn) ? (
          <GuideStrip
            picked={(preview ?? firstOn)!}
            now={now}
            onOpen={(at) => pickProgram((preview ?? firstOn)!, at)}
            collapsed={stripFolded}
            onToggle={toggleStrip}
          />
        ) : null}

        {picked && view === 'now' ? (
          <GuidePop anchor={pickedAt} onClose={() => setPicked(null)}>
            <GuideDetail
              picked={picked}
              schedules={allSchedules}
              now={now}
              favorite={favorites.set.has(picked.channel.id)}
              onFavorite={favorites.toggle}
              onClose={() => setPicked(null)}
              onRemoveRule={mayChange ? () => setRemoving(mayChange) : undefined}
              onEditRule={mayChange ? () => setMaking(mayChange) : undefined}
            />
          </GuidePop>
        ) : null}

        {loading && !groups.length ? (
          <div className={s.skeleton} style={{ height: '50vh' }} />
        ) : null}
        {tuningMusic && groups.length ? (
          <div className={s.guideNote} role="status">
            Tuning in the music channels…
          </div>
        ) : null}
        {showLive && groups.length ? (
          <LiveListingsNote
            hasListings={Boolean(liveProgramsQuery.data)}
            fetching={liveProgramsQuery.isFetching}
            failed={liveProgramsQuery.isError}
            onRetry={() => void liveProgramsQuery.refetch()}
          />
        ) : null}

        {!loading && !tuningMusic && !groups.length && liveOn ? (
          <Empty title="Nothing on matches these filters">
            <button type="button" className={s.btn} onClick={liveFilters.reset} data-nav>
              Reset the filters
            </button>
          </Empty>
        ) : null}

        {!loading && !tuningMusic && !groups.length && !liveOn ? (
          <Empty
            title={
              find.trim()
                ? `No channel called “${find.trim()}”`
                : filter === 'favorites'
                  ? 'No favorite channels yet'
                  : 'No channels yet'
            }
          >
            {find.trim()
              ? 'Try part of its name, what it airs (horror, HBO, 1990s) or its number.'
              : filter === 'favorites'
                ? 'Star a channel and it shows here, on every screen you use. Channels shows them all again.'
                : 'Channels are made from what is in your library: a genre, a network, a decade, a mood. Once a few things with known runtimes are on disk, they appear here.'}
          </Empty>
        ) : null}

        {hasLive && filter === 'music' ? (
          <div className={s.guideNote} role="status">
            Live TV channels aren&apos;t in Music. They show under All, Favorites, Movies &amp; TV
            and, for kids stations, Kids.
          </div>
        ) : null}

        {watchingLive ? (
          <LivePlayerModal
            channel={watchingLive.channel}
            programTitle={watchingLive.title}
            programStartTs={watchingLive.startTs}
            programEndTs={watchingLive.endTs}
            onClose={() => setWatchingLive(null)}
          />
        ) : null}

        {groups.length && view === 'grid' ? (
          <GuideGrid
            groups={groups}
            schedules={allSchedules}
            from={from}
            to={to}
            now={now}
            pxPerMinute={PX_PER_MINUTE}
            favorites={favorites.set}
            onFavorite={favorites.toggle}
            onPick={pickProgram}
            onPreview={hoverPreview}
            previewKey={stripFolded ? undefined : pickedKey(preview ?? firstOn)}
            colors={colors}
            label={`Guide, ${GUIDE_WINDOW_HOURS} hours from ${new Date(from).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`}
            rowsView={filter === 'favorites' ? 'favorites' : 'channels'}
            onRowsView={(next) =>
              setSearch({
                filter:
                  next === 'favorites' ? 'favorites' : filter === 'favorites' ? 'all' : filter,
              })
            }
            columnKey={`ss.guide.chanWidth.${profileId}`}
            layoutKey={`${filter}|${find}|${sourceView}|${filtersKey}`}
            open={openAt}
            detail={
              picked ? (
                <div data-guide-detail>
                  <GuideInline
                    picked={picked}
                    programs={allSchedules.get(picked.channel.id) ?? []}
                    now={now}
                    favorite={favorites.set.has(picked.channel.id)}
                    onFavorite={favorites.toggle}
                    onPick={(next) => setPicked(next, pickedAt ?? undefined)}
                    onClose={closePicked}
                    onRemoveRule={mayChange ? () => setRemoving(mayChange) : undefined}
                    onEditRule={mayChange ? () => setMaking(mayChange) : undefined}
                    takeFocus={pickedByKey}
                  />
                </div>
              ) : null
            }
          />
        ) : null}

        {groups.length && view === 'now' ? (
          <OnNow
            channels={[
              ...new Map(groups.flatMap((g) => g.channels).map((c) => [c.id, c])).values(),
            ]}
            schedules={allSchedules}
            now={now}
            favorites={favorites.set}
            onFavorite={favorites.toggle}
            onPick={pickProgram}
          />
        ) : null}
      </div>
    </>
  );
}
