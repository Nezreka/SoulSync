import {
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import { useRoutedArtists } from '@/features/audiobook-routes/audiobook-routes.queries';
import { t as i18nT, useTranslation } from '@/i18n';
import { useFeatureOn, useSideOff } from '@/platform/features';
import { usePermMode } from '@/platform/shell/my-permissions';
import { useProfile, useReactPageShell } from '@/platform/shell/route-controllers';
import { removeWithUndo, useRemoved } from '@/platform/undo';
import { ActionMenu } from '@/routes/artist-detail/-ui/action-menu';
import { clearAudiobookWishlist } from '@/routes/audiobooks/-audiobooks.api';

import type {
  ParsedWishlistTrack,
  WishlistAlbumGroup,
  WishlistArtistGroup,
  WishlistBulkAction,
  WishlistTracksResponse,
} from '../-wishlist.types';

import { isVideoMedia } from '../-video.types';
import {
  bulkWishlistActionChunked,
  lidarrWholeAlbumQueryOptions,
  removeWishlistAlbum,
  removeWishlistTrack,
  setWishlistRetryProfile,
  WISHLIST_ARTIST_IMAGE_CHUNK,
  WISHLIST_QUERY_KEY,
  wishlistArtistImagesQueryOptions,
  wishlistArtistPhotosQueryOptions,
  wishlistCycleQueryOptions,
  wishlistRetryProfileQueryOptions,
  wishlistStatsQueryOptions,
  wishlistTrackPagesQueryOptions,
} from '../-wishlist.api';
import {
  buildArtistImageFallbackMap,
  buildArtistImageMap,
  filterWishlistGroups,
  groupWishlistArtists,
  parseWishlistTrack,
  trackCountLabel,
  wishlistZones,
} from '../-wishlist.helpers';
import { useLiveWishlist } from '../-wishlist.live';
import {
  startWishlistDownload,
  stopWishlistRun,
  useWishlistRun,
  type WishlistRunScope,
} from '../-wishlist.run';
import { onUseFileLinked } from '../../library/-ui/use-file-host';
import { Route } from '../route';
import { NebulaStage, NebulaZone } from './nebula-parts';
import { VideoWishlist } from './video-wishlist';
import { WishlistArtistSheet } from './wishlist-artist-sheet';
import { WishlistAudiobooks } from './wishlist-audiobooks';
import { WishlistExportDialog } from './wishlist-export';
import { WishlistList } from './wishlist-list';
import { WishlistOrb } from './wishlist-orb';

/** the page's list for the undo toast (src/platform/undo.ts) */
const WANTED_TRACKS = 'wishlist-tracks';

type NebulaSort = 'busiest' | 'failing' | 'name';

/** built at render: the labels follow the active language */
function nebulaSorts(): { key: NebulaSort; label: string }[] {
  return [
    {
      key: 'busiest',
      label: i18nT('wishlist.page.nebulaSort.busiest', { defaultValue: 'Busiest first' }),
    },
    {
      key: 'failing',
      label: i18nT('wishlist.common.failingFirst', { defaultValue: 'Failing first' }),
    },
    { key: 'name', label: i18nT('wishlist.common.sortAZ', { defaultValue: 'A–Z' }) },
  ];
}

const RING_CIRCUMFERENCE = 2 * Math.PI * 26;

function groupTrackIds(group: WishlistArtistGroup): string[] {
  return [...group.albums.flatMap((album) => album.tracks), ...group.singles].map(
    (track) => track.id,
  );
}

/**
 * One wishlist page for both sides. Music and audiobooks are the music side's
 * tabs; movies, TV and YouTube are the video side's (the video sidebar hands
 * /video-wishlist off to here). Both render on the same grammar: hero, command
 * bar, zones by what's wrong, and the side panel.
 */
export function WishlistPage() {
  const search = Route.useSearch();
  // the video tabs ask for the video wishlist's permission, not the music one
  useReactPageShell('wishlist', isVideoMedia(search.media) ? `?media=${search.media}` : undefined);
  const { profileId, isAdmin } = useProfile();
  const navigate = useNavigate({ from: Route.fullPath });

  if (isVideoMedia(search.media)) {
    return (
      <div className="page-shell pgf-shell wlp wlp--video">
        <div className="pgf-page">
          <VideoWishlist
            profileId={profileId}
            canSeeEveryone={Boolean(isAdmin)}
            media={search.media}
            query={search.q}
            failing={search.failing}
            onMedia={(media) =>
              void navigate({ search: (prev) => ({ ...prev, media, q: '', failing: false }) })
            }
            onQuery={(q) => void navigate({ search: (prev) => ({ ...prev, q }), replace: true })}
            onFailing={(failing) => void navigate({ search: (prev) => ({ ...prev, failing }) })}
          />
        </div>
      </div>
    );
  }
  return <MusicWishlistPage />;
}

function MusicWishlistPage() {
  const { t } = useTranslation();
  // the retry profile is install-wide, so only an admin changes it
  const { profileId, isAdmin } = useProfile();
  const search = Route.useSearch();
  // music off for the whole server (#3051): the audiobooks are what's left
  const musicOff = useSideOff('music');
  const media = musicOff ? 'audiobooks' : search.media;
  const navigate = useNavigate({ from: Route.fullPath });
  const queryClient = useQueryClient();

  // audiobooks switched off (#1909): one list, so no tab row at all
  const audiobooksOn = useFeatureOn('audiobooks');
  const showMediaTabs = !musicOff && (audiobooksOn || media === 'audiobooks');
  const [abReloadKey, setAbReloadKey] = useState(0);
  const [exporting, setExporting] = useState(false);
  // The audiobook search box lives in WishlistAudiobooks; the audio plays listed
  // beneath it follow the same text.
  const [abQuery, setAbQuery] = useState('');

  // Only one orb open at a time, matching the vanilla accordion which cleared
  // `.expanded` from every group before setting it on the clicked one.
  const [expandedArtist, setExpandedArtist] = useState<string | null>(null);
  // Display-only view toggle: the nebula stays the default face; the list is
  // its operational twin. Persisted so the choice survives navigation.
  const [view, setView] = useState<'nebula' | 'list'>(() => {
    try {
      const stored = window.localStorage.getItem('wishlistView');
      return stored === 'list' ? 'list' : 'nebula';
    } catch {
      return 'nebula';
    }
  });
  const pickView = (next: 'nebula' | 'list') => {
    setView(next);
    try {
      window.localStorage.setItem('wishlistView', next);
    } catch {
      /* private mode — the toggle still works for the session */
    }
  };
  // The nebula keeps its own sort, independent of the list's triage sort —
  // each view remembers how you like to scan it.
  const [nebulaSort, setNebulaSort] = useState<NebulaSort>('busiest');

  // the music hero's figures: the audiobook tab never waits on them (#2603)
  const musicTab = media !== 'audiobooks';
  const statsQuery = useQuery({ ...wishlistStatsQueryOptions(profileId), enabled: musicTab });
  const cycleQuery = useQuery({ ...wishlistCycleQueryOptions(profileId), enabled: musicTab });
  const retryProfileQuery = useQuery(wishlistRetryProfileQueryOptions(profileId));
  // "Whole album via Lidarr": on, grabs go to Lidarr (whole albums); off, to
  // the next hybrid source. Starts at the setting's default.
  // Asked only where it applies: the music list, for a profile that downloads.
  const musicGet = usePermMode('music');
  const lidarrOptionQuery = useQuery({
    ...lidarrWholeAlbumQueryOptions(),
    enabled: media !== 'audiobooks' && musicGet === 'download',
  });
  const [wholeAlbumChoice, setWholeAlbumChoice] = useState<boolean | null>(null);
  const lidarrWholeAlbum = lidarrOptionQuery.data?.available
    ? (wholeAlbumChoice ?? lidarrOptionQuery.data.default)
    : undefined;
  // a page at a time, the next asked once the last answered (#2649)
  const albumsQuery = useTrackPages(profileId, 'albums');
  const singlesQuery = useTrackPages(profileId, 'singles');
  const photosQuery = useQuery(wishlistArtistPhotosQueryOptions(profileId));

  // The server counts every wanted track. Tracks by artists filed as audiobooks
  // are shown under Audiobooks instead, so they are taken out of the music
  // figures below (see routedGroups).
  const currentCycle = cycleQuery.data?.cycle || 'albums';

  const removedTracks = useRemoved(WANTED_TRACKS);
  const allGroups = useMemo(() => {
    const parse = (rows: unknown[] | undefined, type: 'album' | 'single') =>
      (rows ?? [])
        .map((row) => parseWishlistTrack(row as never, type))
        .filter((t): t is ParsedWishlistTrack => t !== null && !removedTracks.has(t.id));

    return groupWishlistArtists(
      parse(albumsQuery.data?.tracks, 'album'),
      parse(singlesQuery.data?.tracks, 'single'),
    );
  }, [albumsQuery.data?.tracks, singlesQuery.data?.tracks, removedTracks]);

  // Artists whose downloads are filed in the audiobook library. They are still
  // wanted through the music search, but they belong to the audiobook side, so
  // the music tab leaves them out and the audiobook tab lists them.
  const audiobookArtists = useRoutedArtists(allGroups.map((group) => group.name));
  const groups = useMemo(
    () => allGroups.filter((group) => !audiobookArtists.has(group.name)),
    [allGroups, audiobookArtists],
  );
  const routedGroups = useMemo(
    () => allGroups.filter((group) => audiobookArtists.has(group.name)),
    [allGroups, audiobookArtists],
  );
  const routedAlbumTracks = routedGroups.reduce(
    (sum, group) => sum + group.albums.reduce((n, album) => n + album.tracks.length, 0),
    0,
  );
  const routedSingleTracks = routedGroups.reduce((sum, group) => sum + group.singles.length, 0);

  // what the list holds, from the tracks themselves (#2689): the stats are a
  // separate read that can be slow or fail, and a missing answer is not zero.
  // the page used to say "your wishlist is empty" when the stats hadn't come
  const tracksReady = albumsQuery.data !== undefined && singlesQuery.data !== undefined;
  const tracksFailed =
    (albumsQuery.isError && albumsQuery.data === undefined) ||
    (singlesQuery.isError && singlesQuery.data === undefined);
  const listedAlbumTracks = groups.reduce(
    (sum, group) => sum + group.albums.reduce((n, album) => n + album.tracks.length, 0),
    0,
  );
  const listedSingleTracks = groups.reduce((sum, group) => sum + group.singles.length, 0);
  const stats = statsQuery.data;
  const albumCount = stats
    ? Math.max(0, (stats.albums ?? 0) - routedAlbumTracks)
    : listedAlbumTracks;
  const singleCount = stats
    ? Math.max(0, (stats.singles ?? 0) - routedSingleTracks)
    : listedSingleTracks;
  const total = stats
    ? Math.max(0, (stats.total ?? 0) - routedAlbumTracks - routedSingleTracks)
    : listedAlbumTracks + listedSingleTracks;
  // empty only once every page is in: a first page of nothing with more to
  // come is still loading
  const tracksComplete = tracksReady && !albumsQuery.hasMore && !singlesQuery.hasMore;
  const listState: 'loading' | 'failed' | 'empty' | 'ready' = tracksFailed
    ? 'failed'
    : !tracksReady
      ? 'loading'
      : listedAlbumTracks + listedSingleTracks === 0
        ? tracksComplete
          ? 'empty'
          : 'loading'
        : 'ready';
  const tracksExpected = (albumsQuery.expected ?? 0) + (singlesQuery.expected ?? 0);
  const tracksLoaded = albumsQuery.loaded + singlesQuery.loaded;
  const retryList = () => {
    void albumsQuery.refetch();
    void singlesQuery.refetch();
    void statsQuery.refetch();
  };

  // the artists' photos (#2690): the biggest orbs first, a chunk at a time,
  // each chunk asked once the last one answered, while the list is already up
  const imageChunks = useMemo(() => {
    const names = [...allGroups].sort((a, b) => b.total - a.total).map((g) => g.name);
    const out: string[][] = [];
    for (let i = 0; i < names.length; i += WISHLIST_ARTIST_IMAGE_CHUNK) {
      out.push(names.slice(i, i + WISHLIST_ARTIST_IMAGE_CHUNK));
    }
    return out;
  }, [allGroups]);
  const [imageChunksAllowed, setImageChunksAllowed] = useState(1);
  const imageQueries = useQueries({
    queries: imageChunks.map((names, i) => ({
      ...wishlistArtistImagesQueryOptions(profileId, names),
      enabled: i < imageChunksAllowed,
    })),
  });
  const imageChunksFetched = imageQueries.filter((q) => q.isFetched).length;
  useEffect(() => {
    if (imageChunksFetched >= imageChunksAllowed && imageChunksAllowed < imageChunks.length) {
      setImageChunksAllowed((n) => n + 1);
    }
  }, [imageChunksFetched, imageChunksAllowed, imageChunks.length]);
  const imageMaps = imageQueries.map((q) => q.data);
  const imageMapsKey = imageQueries.map((q) => q.dataUpdatedAt).join(',');

  const artistImages = useMemo(
    () =>
      buildArtistImageMap(
        [
          albumsQuery.data ?? {},
          singlesQuery.data ?? {},
          ...imageMaps.filter((m): m is NonNullable<typeof m> => m !== undefined),
        ],
        photosQuery.data ?? [],
      ),
    // imageMapsKey stands for imageMaps (a fresh array each render)
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [albumsQuery.data, singlesQuery.data, photosQuery.data, imageMapsKey],
  );

  // Painted only when a primary photo fails to load, which for a Library-v2
  // artist means the local artwork build is still cold.
  const artistImageFallbacks = useMemo(
    () =>
      buildArtistImageFallbackMap([
        albumsQuery.data ?? {},
        singlesQuery.data ?? {},
        ...imageMaps.filter((m): m is NonNullable<typeof m> => m !== undefined),
      ]),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [albumsQuery.data, singlesQuery.data, imageMapsKey],
  );

  const visibleGroups = useMemo(
    () => filterWishlistGroups(groups, search.q, search.failing),
    [groups, search.q, search.failing],
  );
  const visibleRoutedGroups = useMemo(
    () =>
      filterWishlistGroups(
        routedGroups,
        media === 'audiobooks' ? abQuery : search.q,
        search.failing,
      ),
    [routedGroups, media, abQuery, search.q, search.failing],
  );

  const nebulaGroups = useMemo(() => {
    const list = [...visibleGroups];
    if (nebulaSort === 'name') list.sort((a, b) => a.name.localeCompare(b.name));
    else if (nebulaSort === 'failing')
      list.sort(
        (a, b) =>
          b.failingCount - a.failingCount || b.total - a.total || a.name.localeCompare(b.name),
      );
    // 'busiest' is the helper's native order.
    return list;
  }, [visibleGroups, nebulaSort]);

  // the field splits by what's wrong; the sort still orders inside each zone.
  const nebulaZones = useMemo(() => wishlistZones(nebulaGroups), [nebulaGroups]);
  // the open artist, if it's still on screen. a filter or a removal that takes
  // it away closes the panel by itself.
  const sheetGroup = nebulaGroups.find((group) => group.name === expandedArtist) ?? null;

  const failingIds = useMemo(
    () =>
      groups
        .flatMap((group) => [...group.albums.flatMap((album) => album.tracks), ...group.singles])
        .filter((track) => track.failing)
        .map((track) => track.id),
    [groups],
  );
  const failingTotal = failingIds.length;

  // a read already going is joined, never cancelled and asked again (#2649):
  // with a run landing a track every few seconds, each refresh aborted the
  // list read the server was still working on and started another, so a big
  // wishlist stacked copies of the same minute-long read and never drew
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: WISHLIST_QUERY_KEY }, { cancelRefetch: false });

  // a file linked from a row's "use a file I have" takes the row off
  useEffect(
    () =>
      onUseFileLinked(() => {
        void queryClient.invalidateQueries(
          { queryKey: WISHLIST_QUERY_KEY },
          { cancelRefetch: false },
        );
      }),
    [queryClient],
  );

  const { processing: liveProcessing, batchId: liveBatchId } = useLiveWishlist(() => {
    void refresh();
  }, musicTab);
  // the id from our own start shows the strip at once; the live poll takes over
  // within a tick and also picks up runs the auto timer started
  const [startedBatchId, setStartedBatchId] = useState<string | null>(null);
  useEffect(() => {
    if (liveBatchId) setStartedBatchId(null);
  }, [liveBatchId]);
  const runBatchId = liveBatchId ?? startedBatchId;
  const processing = liveProcessing || startedBatchId !== null;
  const run = useWishlistRun(runBatchId);
  // our own start never confirmed by the live poll (a run that settled in
  // under a tick, or a batch already cleaned up) must not pin the strip open
  useEffect(() => {
    if (!startedBatchId) return;
    if (run?.stage === 'finished' || run?.stage === 'stopped') {
      setStartedBatchId(null);
      return;
    }
    const timer = window.setTimeout(() => setStartedBatchId(null), 15000);
    return () => window.clearTimeout(timer);
  }, [startedBatchId, run?.stage]);
  // say how it went once the run is over, the strip is gone by then
  const lastRun = useRef<typeof run>(null);
  useEffect(() => {
    if (processing) {
      if (run) lastRun.current = run;
      return;
    }
    const finished = lastRun.current;
    lastRun.current = null;
    if (finished && finished.total > 0) {
      window.showToast?.(
        finished.failed
          ? i18nT('wishlist.page.runDoneFailedToast', {
              defaultValue: 'Wishlist run done: {{done}} downloaded, {{failed}} failed',
              done: finished.done,
              failed: finished.failed,
            })
          : i18nT('wishlist.page.runDoneToast', {
              defaultValue: 'Wishlist run done: {{done}} downloaded',
              done: finished.done,
            }),
        finished.failed ? 'warning' : 'success',
      );
    }
  }, [processing, run]);

  const startRun = useMutation({
    mutationFn: (scope: WishlistRunScope) => startWishlistDownload(scope, lidarrWholeAlbum),
    onSuccess: (result) => {
      if (result.alreadyRunning) {
        window.showToast?.(
          i18nT('wishlist.page.alreadyDownloading', {
            defaultValue: 'The wishlist is already downloading',
          }),
          'info',
        );
        return;
      }
      if (result.batchId) setStartedBatchId(result.batchId);
    },
    onError: (error: Error) =>
      window.showToast?.(
        i18nT('wishlist.page.couldNotStart', {
          defaultValue: 'Could not start: {{error}}',
          error: error.message,
        }),
        'error',
      ),
  });

  const stopRun = useMutation({
    mutationFn: (batchId: string) => stopWishlistRun(batchId),
    onSuccess: () => {
      setStartedBatchId(null);
      window.showToast?.(
        i18nT('wishlist.page.stoppedToast', {
          defaultValue: 'Stopped. Downloads already running will finish.',
        }),
        'success',
      );
    },
    onError: (error: Error) =>
      window.showToast?.(
        i18nT('wishlist.page.couldNotStop', {
          defaultValue: 'Could not stop: {{error}}',
          error: error.message,
        }),
        'error',
      ),
  });

  const onStopRun = async () => {
    if (!runBatchId) return;
    const confirmed = await window.showConfirmDialog?.({
      title: i18nT('wishlist.page.stopDownloadConfirmTitle', {
        defaultValue: 'Stop downloading?',
      }),
      message: i18nT('wishlist.page.stopDownloadConfirmMessage', {
        defaultValue: 'Nothing new will start. Tracks already downloading will finish.',
      }),
      confirmText: i18nT('wishlist.page.stop', { defaultValue: 'Stop' }),
      destructive: true,
    });
    if (confirmed === false) return;
    stopRun.mutate(runBatchId);
  };

  // The countdown lives in downloads.js: it is bound to wishlistCountdownInterval,
  // socketConnected and _lastWishlistStats, all module-scoped, and writes into
  // #wishlist-next-auto-timer — which is why that id is rendered below.
  const nextRunSeconds = statsQuery.data?.next_run_in_seconds ?? 0;
  useEffect(() => {
    window.startWishlistCountdownTimer?.(currentCycle, nextRunSeconds);
  }, [currentCycle, nextRunSeconds]);

  const bulkAction = useMutation({
    // Chunked: the endpoint caps a call at 200 ids, and "grab the artist"
    // on a 500-track wishlist must not 400.
    mutationFn: ({ action, ids }: { action: WishlistBulkAction; ids: string[] }) =>
      bulkWishlistActionChunked(action, ids, { lidarrWholeAlbum }),
    onSuccess: (response, { action, ids }) => {
      const results = response.results ?? [];
      const okCount = results.filter((r) => r.ok).length;
      const allOk = results.length > 0 && okCount === results.length;
      const actionLabels: Record<string, string> = {
        grab: i18nT('wishlist.common.grab', { defaultValue: 'Grab' }),
        skip: i18nT('wishlist.page.bulkAction.skip', { defaultValue: 'Skip' }),
        retry: i18nT('wishlist.page.bulkAction.retry', { defaultValue: 'Retry' }),
      };
      const actionLabel = actionLabels[action] ?? `${action[0].toUpperCase()}${action.slice(1)}`;
      window.showToast?.(
        i18nT('wishlist.page.bulkResultToast', {
          defaultValue: '{{action}}: {{ok}}/{{total}} succeeded',
          action: actionLabel,
          ok: okCount,
          total: ids.length,
        }),
        allOk ? 'success' : 'warning',
      );
      void refresh();
      window.updateWishlistCount?.();
    },
    onError: (error: Error) =>
      window.showToast?.(
        i18nT('wishlist.page.errorToast', {
          defaultValue: 'Error: {{error}}',
          error: error.message,
        }),
        'error',
      ),
  });

  // The retry profile select lives in the hero stats. A custom ladder stays
  // API-only: it shows as the current value when active, but can't be picked.
  const retryProfileData = retryProfileQuery.data;
  const retryProfileOptions = retryProfileData?.profiles ?? [];
  const activeIsCustom =
    retryProfileData?.profile?.name === 'custom' &&
    !retryProfileOptions.some((p) => p.name === 'custom');
  const retryProfileMutation = useMutation({
    mutationFn: (name: string) => setWishlistRetryProfile(name),
    onSuccess: (response) => {
      window.showToast?.(
        i18nT('wishlist.page.retryProfileToast', {
          defaultValue: 'Retry profile: {{label}}',
          label:
            response.profile?.label ??
            i18nT('wishlist.page.retryProfileUpdated', { defaultValue: 'updated' }),
        }),
        'success',
      );
      void queryClient.invalidateQueries({
        queryKey: [...WISHLIST_QUERY_KEY, 'retry-profile'],
      });
    },
    onError: (error: Error) =>
      window.showToast?.(
        i18nT('wishlist.page.errorToast', {
          defaultValue: 'Error: {{error}}',
          error: error.message,
        }),
        'error',
      ),
  });

  /** every removal here: gone from the page now, sent when its Undo is over */
  const removeTracks = (ids: string[], message: string, send: () => Promise<unknown>) => {
    removeWithUndo({
      scope: WANTED_TRACKS,
      ids,
      message,
      commit: async () => {
        try {
          await send();
        } finally {
          await refresh();
          window.updateWishlistCount?.();
        }
      },
    });
  };

  const onRemoveTrack = (trackId: string) =>
    removeTracks(
      [trackId],
      i18nT('wishlist.page.removedTrackToast', {
        defaultValue: 'Removed the track from the wishlist',
      }),
      () => removeWishlistTrack(trackId),
    );

  const onRemoveAlbum = (albumName: string, artistName: string) => {
    const albums =
      allGroups
        .find((group) => group.name === artistName)
        ?.albums.filter((album) => album.name === albumName) ?? [];
    removeTracks(
      albums.flatMap((album) => album.tracks.map((track) => track.id)),
      i18nT('wishlist.page.removedAlbumToast', {
        defaultValue: 'Removed "{{album}}" from the wishlist',
        album: albumName,
      }),
      () => removeWishlistAlbum(albumName, artistName),
    );
  };

  /** New: one grab queues every wanted track by the artist, right now. */
  const onGrabArtist = (group: WishlistArtistGroup) => {
    const ids = groupTrackIds(group);
    if (ids.length > 0) bulkAction.mutate({ action: 'grab', ids });
  };

  /** "Search now" on the Audiobooks tab also sends the audio plays listed there
      (artists filed as audiobooks) to downloads, since only this page knows they
      belong together. Returns a sentence for the tab's notice. */
  const searchRouted = async (): Promise<string> => {
    const ids = routedGroups.flatMap(groupTrackIds);
    if (ids.length === 0) return '';
    try {
      const response = await bulkAction.mutateAsync({ action: 'grab', ids });
      const sent = (response.results ?? []).filter((result) => result.ok).length;
      return i18nT('wishlist.page.sentToDownloadsToast', {
        count: ids.length,
        defaultValue_one: 'Sent {{sent}} of {{count}} track from the music search to downloads.',
        defaultValue_other: 'Sent {{sent}} of {{count}} tracks from the music search to downloads.',
        sent,
      });
    } catch {
      return i18nT('wishlist.page.couldNotSendRouted', {
        defaultValue: 'Could not send the audio plays to downloads.',
      });
    }
  };

  /** New: queue one album's tracks without touching the rest of the artist. */
  const onGrabAlbum = (album: WishlistAlbumGroup) => {
    const ids = album.tracks.map((track) => track.id);
    if (ids.length > 0) bulkAction.mutate({ action: 'grab', ids });
  };

  /** search these again now: the failed-attempts clock goes back to zero, so
      a run that starts before this one isn't told to wait, and they are
      queued. a profile that can't download (or an automatic run in the way)
      leaves them for the next run, and the toast says which it was */
  const retryNow = useMutation({
    mutationFn: async (ids: string[]) => {
      await bulkWishlistActionChunked('retry', ids);
      if (musicGet !== 'download') return 0;
      try {
        const grabbed = await bulkWishlistActionChunked('grab', ids, { lidarrWholeAlbum });
        return (grabbed.results ?? []).filter((result) => result.ok).length;
      } catch {
        return 0;
      }
    },
    onSuccess: (started, ids) => {
      window.showToast?.(
        started > 0
          ? i18nT('wishlist.page.retryingToast', {
              count: started,
              defaultValue_one: 'Searching for {{count}} track again',
              defaultValue_other: 'Searching for {{count}} tracks again',
            })
          : i18nT('wishlist.page.nextRunToast', {
              count: ids.length,
              defaultValue_one: '{{count}} track will be tried in the next wishlist run',
              defaultValue_other: '{{count}} tracks will be tried in the next wishlist run',
            }),
        started > 0 ? 'success' : 'info',
      );
      void refresh();
      window.updateWishlistCount?.();
    },
    onError: (error: Error) =>
      window.showToast?.(
        i18nT('wishlist.page.errorToast', {
          defaultValue: 'Error: {{error}}',
          error: error.message,
        }),
        'error',
      ),
  });
  const onRetryIds = (ids: string[]) => {
    if (ids.length > 0) retryNow.mutate(ids);
  };
  const busy = bulkAction.isPending || retryNow.isPending;

  /** New: drop a whole artist from the wishlist.
      Removal goes through the bulk skip endpoint with exact track ids —
      the album-name endpoint matches by name across the whole wishlist,
      so a shared album title ("Greatest Hits") could nuke another
      artist's tracks. Skip removes by id and records the same ignore
      gate a manual remove does. */
  const onRemoveArtist = (group: WishlistArtistGroup) => {
    const ids = groupTrackIds(group);
    removeTracks(
      ids,
      i18nT('wishlist.page.removedArtistToast', {
        count: group.total,
        defaultValue_one: 'Removed {{count}} track by "{{artist}}" from the wishlist',
        defaultValue_other: 'Removed {{count}} tracks by "{{artist}}" from the wishlist',
        artist: group.name,
      }),
      async () => {
        const response = await bulkWishlistActionChunked('skip', ids);
        const gone = (response.results ?? []).filter((result) => result.ok).length;
        if (gone < ids.length)
          throw new Error(
            i18nT('wishlist.page.removeIncompleteError', {
              defaultValue: '{{left}} of {{total}} tracks stayed',
              left: ids.length - gone,
              total: ids.length,
            }),
          );
      },
    );
  };

  const onClearAudiobooks = async () => {
    const confirmed = await window.showConfirmDialog?.({
      title: i18nT('wishlist.page.clearAudiobookTitle', {
        defaultValue: 'Clear Audiobook Wishlist',
      }),
      message: i18nT('wishlist.page.clearAudiobookMessage', {
        defaultValue: 'Remove all audiobooks from your wishlist? This cannot be undone.',
      }),
      confirmText: i18nT('wishlist.common.clearAllButton', { defaultValue: 'Clear All' }),
      destructive: true,
    });
    if (confirmed === false) return;
    const ok = await clearAudiobookWishlist();
    if (ok) {
      window.showToast?.(
        i18nT('wishlist.page.audiobookWishlistCleared', {
          defaultValue: 'Audiobook wishlist cleared',
        }),
        'success',
      );
      setAbReloadKey((k) => k + 1);
    } else {
      window.showToast?.(
        i18nT('wishlist.page.clearFailed', { defaultValue: 'Failed to clear wishlist' }),
        'error',
      );
    }
  };

  const showFailing = () => void navigate({ search: (prev) => ({ ...prev, failing: true }) });

  // Music and audiobooks are kept as separate lists, the same isolation the
  // video side keeps between movies, shows and channels: they share a page and
  // nothing else. the switch sits in the header of whichever list is showing
  const mediaTabs = showMediaTabs ? (
    <div
      className="wlp-media-tabs"
      role="tablist"
      aria-label={t('wishlist.page.mediaTypeAria', { defaultValue: 'Wishlist media type' })}
    >
      <button
        type="button"
        role="tab"
        aria-selected={media === 'music'}
        onClick={() => void navigate({ search: (prev) => ({ ...prev, media: 'music' }) })}
      >
        {t('wishlist.page.musicTab', { defaultValue: 'Music' })}
      </button>
      <button
        type="button"
        role="tab"
        aria-selected={media === 'audiobooks'}
        onClick={() => void navigate({ search: (prev) => ({ ...prev, media: 'audiobooks' }) })}
      >
        {t('wishlist.page.audiobooksTab', { defaultValue: 'Audiobooks' })}
      </button>
    </div>
  ) : null;

  return (
    <div className="page-shell pgf-shell wlp">
      <div className="pgf-page">
        {media === 'audiobooks' ? (
          <>
            {/* Audiobooks share the music side's premier presentation — the
              same wlp hero, stats, triage and command bar — so the two tabs
              read as one page. Only the shared tab strip above is page-level;
              the rest of the panel lives in WishlistAudiobooks. */}
            <WishlistAudiobooks
              key={abReloadKey}
              mediaTabs={mediaTabs}
              onClearAll={() => void onClearAudiobooks()}
              onSearchAlso={searchRouted}
              onQueryChange={setAbQuery}
            />
            {routedGroups.length > 0 && (visibleRoutedGroups.length > 0 || !abQuery.trim()) && (
              <section
                className="wlp-routed"
                aria-label={t('wishlist.page.routedAria', {
                  defaultValue: 'Music releases filed as audiobooks',
                })}
              >
                <h2 className="wlp-routed-title">
                  {t('wishlist.page.routedTitle', {
                    defaultValue: 'Audio plays from the music search',
                  })}
                </h2>
                <p className="wlp-routed-note">
                  {t('wishlist.page.routedNoteLead', {
                    defaultValue:
                      'Wanted through the music search, but filed in your audiobook library because the artist is set to',
                  })}{' '}
                  <strong>
                    {t('wishlist.page.routedNoteStrong', { defaultValue: 'Treat as audiobook' })}
                  </strong>
                  .
                </p>
                <WishlistList
                  groups={visibleRoutedGroups}
                  artistImages={artistImages}
                  filterActive={Boolean(abQuery.trim()) || search.failing}
                  onRemoveAlbum={(albumName, artistName) => onRemoveAlbum(albumName, artistName)}
                  onRemoveTrack={onRemoveTrack}
                  onGrabArtist={onGrabArtist}
                  onBulkAction={(action, ids) => bulkAction.mutateAsync({ action, ids })}
                  bulkBusy={busy}
                  lidarrWholeAlbum={lidarrWholeAlbum}
                  onLidarrWholeAlbumChange={setWholeAlbumChoice}
                />
              </section>
            )}
          </>
        ) : (
          <>
            <header className="pgf-head wlp-hero">
              <div className="pgf-actions wlp-hero-side">
                {mediaTabs}
                <div className="wlp-nextrun">
                  <div className="wlp-ring" aria-hidden="true">
                    <svg viewBox="0 0 64 64">
                      <circle className="wlp-ring-bg" cx="32" cy="32" r="26" />
                      <circle
                        className={`wlp-ring-fg${processing ? ' is-live' : ''}`}
                        cx="32"
                        cy="32"
                        r="26"
                        strokeDasharray={`${RING_CIRCUMFERENCE * 0.22} ${RING_CIRCUMFERENCE}`}
                        strokeDashoffset={0}
                      />
                    </svg>
                    <span className="wlp-ring-center">{processing ? '⟳' : '◷'}</span>
                  </div>
                  <div className="wlp-nextrun-meta">
                    <span className="wlp-nextrun-label">
                      {processing
                        ? t('wishlist.page.autoRunWorking', { defaultValue: 'Auto-run working' })
                        : t('wishlist.page.nextAutoRun', { defaultValue: 'Next auto-run' })}
                    </span>
                    {/* downloads.js writes "Albums/EPs in 22m 57s" in here every second */}
                    <span className="wlp-nextrun-time" id="wishlist-next-auto-timer">
                      {currentCycle === 'albums'
                        ? t('wishlist.page.albumsEps', { defaultValue: 'Albums/EPs' })
                        : t('wishlist.common.singles', { defaultValue: 'Singles' })}
                    </span>
                  </div>
                </div>
              </div>
              <div className="pgf-head-main">
                <h1 className="pgf-title">
                  {t('wishlist.common.wishlist', { defaultValue: 'Wishlist' })}
                </h1>
                {/* the numbers are the status line; an empty wishlist says what
                  the page is for instead */}
                {total > 0 ? (
                  <div className="pgf-status wlp-stats">
                    <div className="wlp-stat">
                      <span className="wlp-stat-value wishlist-page-count">
                        {trackCountLabel(total)}
                      </span>
                      <span className="wlp-stat-label">
                        {t('wishlist.common.wanted', { defaultValue: 'Wanted' })}
                      </span>
                    </div>
                    <div className="wlp-stat">
                      <span className="wlp-stat-value" id="wishlist-stat-albums">
                        {albumCount}
                      </span>
                      <span className="wlp-stat-label">
                        {t('wishlist.page.statAlbumTracks', {
                          count: albumCount,
                          defaultValue: 'Album Tracks',
                        })}
                      </span>
                    </div>
                    <div className="wlp-stat">
                      <span className="wlp-stat-value" id="wishlist-stat-singles">
                        {singleCount}
                      </span>
                      <span className="wlp-stat-label">
                        {t('wishlist.page.statSingles', {
                          count: singleCount,
                          defaultValue: 'Singles',
                        })}
                      </span>
                    </div>
                    {failingTotal > 0 && (
                      <div className="wlp-stat">
                        <span className="wlp-stat-value wlp-stat-value--warn">{failingTotal}</span>
                        <span className="wlp-stat-label">
                          {t('wishlist.page.failing', { defaultValue: 'Failing' })}
                        </span>
                      </div>
                    )}
                    <div className="wlp-stat">
                      <span className="wlp-stat-value">
                        <select
                          className="wlp-retry-select"
                          aria-label={t('wishlist.page.retryProfileAria', {
                            defaultValue: 'Retry profile',
                          })}
                          title={
                            retryProfileData?.profile?.description ||
                            t('wishlist.page.retryProfileHint', {
                              defaultValue:
                                'How long repeatedly-failing tracks wait between scheduled retries',
                            })
                          }
                          value={retryProfileData?.profile?.name ?? 'standard'}
                          disabled={
                            !isAdmin ||
                            retryProfileQuery.isPending ||
                            retryProfileMutation.isPending
                          }
                          onChange={(event) => retryProfileMutation.mutate(event.target.value)}
                        >
                          {retryProfileOptions.map((p) => (
                            <option key={p.name} value={p.name} disabled={p.name === 'custom'}>
                              {p.label}
                              {p.name === 'custom'
                                ? ` ${t('wishlist.page.apiOnly', { defaultValue: '(API only)' })}`
                                : ''}
                            </option>
                          ))}
                          {activeIsCustom && (
                            <option value="custom" disabled>
                              {retryProfileData?.profile?.label ??
                                t('wishlist.page.customProfile', { defaultValue: 'Custom' })}{' '}
                              {t('wishlist.page.apiOnly', { defaultValue: '(API only)' })}
                            </option>
                          )}
                        </select>
                      </span>
                      <span className="wlp-stat-label">
                        {t('wishlist.page.retryProfileLabel', { defaultValue: 'Retry Profile' })}
                      </span>
                    </div>
                  </div>
                ) : (
                  <p className="pgf-status">
                    {t('wishlist.page.emptyHeroNote', {
                      defaultValue:
                        "Everything you're hunting down. The automation works this list around the clock.",
                    })}
                  </p>
                )}
              </div>
            </header>

            {failingTotal > 0 && (
              <div className="wlp-triage" role="alert">
                <span className="wlp-triage-icon" aria-hidden="true">
                  ⚠
                </span>
                <span className="wlp-triage-text">
                  <strong>
                    {t('wishlist.page.triageStrong', {
                      count: failingTotal,
                      defaultValue_one: '{{count}} track keeps failing.',
                      defaultValue_other: '{{count}} tracks keep failing.',
                    })}
                  </strong>{' '}
                  {t('wishlist.page.triageBody', {
                    defaultValue:
                      "They are tried less and less often. Search for them again now, or review what's wrong.",
                  })}
                </span>
                <div className="wlp-triage-actions">
                  <button
                    type="button"
                    className="wlp-btn wlp-btn--sm wlp-btn--primary"
                    disabled={busy}
                    onClick={() => onRetryIds(failingIds)}
                  >
                    <span aria-hidden="true">↻ </span>
                    {t('wishlist.page.retryAllNow', { defaultValue: 'Retry all now' })}
                  </button>
                  <button type="button" className="wlp-btn wlp-btn--sm" onClick={showFailing}>
                    {t('wishlist.page.reviewButton', { defaultValue: 'Review' })}
                  </button>
                </div>
              </div>
            )}

            {listState === 'ready' && (albumsQuery.hasMore || singlesQuery.hasMore) ? (
              albumsQuery.isError || singlesQuery.isError ? (
                <div className="wlp-triage" role="alert">
                  <span className="wlp-triage-text">
                    <strong>
                      {t('wishlist.page.partialLoadTitle', {
                        defaultValue: 'Some of your wishlist didn’t load.',
                      })}
                    </strong>{' '}
                    {t('wishlist.page.partialLoadBody', {
                      defaultValue: 'Showing {{loaded}} of {{total}} tracks.',
                      loaded: tracksLoaded,
                      total: tracksExpected,
                    })}
                  </span>
                  <div className="wlp-triage-actions">
                    <button type="button" className="wlp-btn wlp-btn--sm" onClick={retryList}>
                      {t('wishlist.common.tryAgain', { defaultValue: 'Try again' })}
                    </button>
                  </div>
                </div>
              ) : (
                <p className="pgf-status" role="status" aria-live="polite">
                  {t('wishlist.page.loadingProgress', {
                    defaultValue: 'Loading {{loaded}} of {{total}} tracks…',
                    loaded: tracksLoaded,
                    total: tracksExpected,
                  })}
                </p>
              )
            ) : null}

            {listState === 'loading' ? (
              <div className="wlp-empty" role="status" aria-live="polite">
                <h3>
                  {t('wishlist.page.loadingTitle', { defaultValue: 'Loading your wishlist…' })}
                </h3>
                <p>
                  {t('wishlist.page.loadingBody', {
                    defaultValue: 'A big wishlist takes a moment.',
                  })}
                </p>
              </div>
            ) : listState === 'failed' ? (
              <div className="wlp-empty" role="alert">
                <h3>
                  {t('wishlist.page.loadFailedTitle', {
                    defaultValue: 'Your wishlist didn’t load',
                  })}
                </h3>
                <p>
                  {t('wishlist.page.loadFailedBody', {
                    defaultValue:
                      'The server didn’t answer in time or had a problem. Nothing was lost; try again.',
                  })}
                </p>
                <button type="button" className="wlp-btn" onClick={retryList}>
                  {t('wishlist.common.tryAgain', { defaultValue: 'Try again' })}
                </button>
              </div>
            ) : listState === 'empty' ? (
              <div className="wlp-empty">
                <div className="wlp-empty-icon" aria-hidden="true">
                  <svg
                    width="40"
                    height="40"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="rgba(245,185,66,0.85)"
                    strokeWidth="1.5"
                  >
                    <path d="M9 18V5l12-2v13" />
                    <circle cx="6" cy="18" r="3" />
                    <circle cx="18" cy="16" r="3" />
                  </svg>
                </div>
                <h3>{t('wishlist.page.emptyTitle', { defaultValue: 'Your wishlist is empty' })}</h3>
                <p>
                  {t('wishlist.page.emptyBody', {
                    defaultValue:
                      'Failed downloads and tracks from watchlist scans will appear here automatically — then the hunt begins.',
                  })}
                </p>
              </div>
            ) : (
              <>
                <div className="pgf-bar wlp-cmdbar">
                  <div
                    className="pgf-pills wlp-segmented"
                    role="tablist"
                    aria-label={t('wishlist.page.viewAria', { defaultValue: 'Wishlist view' })}
                  >
                    <button
                      type="button"
                      className="pgf-pill"
                      role="tab"
                      aria-selected={view === 'nebula'}
                      title={t('wishlist.page.nebulaTitle', { defaultValue: 'The orbital view' })}
                      onClick={() => pickView('nebula')}
                    >
                      <span aria-hidden="true">✦ </span>
                      {t('wishlist.page.viewNebula', { defaultValue: 'Nebula' })}
                    </button>
                    <button
                      type="button"
                      className="pgf-pill"
                      role="tab"
                      aria-selected={view === 'list'}
                      title={t('wishlist.page.listTitle', {
                        defaultValue: 'Dense list with retry status — sortable',
                      })}
                      onClick={() => pickView('list')}
                    >
                      <span aria-hidden="true">☰ </span>
                      {t('wishlist.page.viewList', { defaultValue: 'List' })}
                    </button>
                  </div>
                  <button
                    type="button"
                    className={`pgf-pill wlp-chip wlp-chip--warn${search.failing ? ' active' : ''}`}
                    title={t('wishlist.page.failingChipTitle', {
                      defaultValue: 'Show only artists with tracks that keep failing to download',
                    })}
                    aria-pressed={search.failing}
                    onClick={() =>
                      void navigate({ search: (prev) => ({ ...prev, failing: !prev.failing }) })
                    }
                  >
                    <span aria-hidden="true">⚠ </span>
                    {t('wishlist.page.failing', { defaultValue: 'Failing' })}
                    {failingTotal > 0 && <span className="wlp-count">{failingTotal}</span>}
                  </button>
                  <div className="wlp-search">
                    <input
                      type="text"
                      placeholder={t('wishlist.common.filterWishlistPlaceholder', {
                        defaultValue: 'Filter wishlist…',
                      })}
                      aria-label={t('wishlist.common.filterWishlist', {
                        defaultValue: 'Filter wishlist',
                      })}
                      value={search.q}
                      onChange={(event) =>
                        void navigate({
                          search: (prev) => ({ ...prev, q: event.target.value }),
                          replace: true,
                        })
                      }
                    />
                  </div>
                  {view === 'nebula' && (
                    <label className="wlp-sort">
                      {t('wishlist.common.sort', { defaultValue: 'Sort' })}
                      <select
                        aria-label={t('wishlist.page.sortNebulaAria', {
                          defaultValue: 'Sort nebula',
                        })}
                        value={nebulaSort}
                        onChange={(event) => setNebulaSort(event.target.value as NebulaSort)}
                      >
                        {nebulaSorts().map((s) => (
                          <option key={s.key} value={s.key}>
                            {s.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                  {/* All three open modals owned by downloads.js and shared with the
                    wishlist hero button, so they are invoked rather than reimplemented.
                    they fold into one menu: rare jobs, and one of them wipes the list. */}
                  <ActionMenu
                    className="wlp-menu"
                    items={[
                      {
                        key: 'ignored',
                        label: t('wishlist.page.menuIgnored', { defaultValue: 'Ignored' }),
                        title: t('wishlist.page.menuIgnoredTitle', {
                          defaultValue:
                            'Tracks you removed or cancelled — auto-skipped until they expire. Un-ignore to allow auto-download again.',
                        }),
                        onSelect: () => window.openWishlistIgnoreModal?.(),
                      },
                      {
                        key: 'cleanup',
                        label: t('wishlist.page.menuCleanup', { defaultValue: 'Cleanup' }),
                        title: t('wishlist.page.menuCleanupTitle', {
                          defaultValue: 'Drop wanted tracks you already own',
                        }),
                        onSelect: () => window.cleanupWishlistOverview?.(),
                      },
                      {
                        key: 'export',
                        label: t('wishlist.common.exportEllipsis', { defaultValue: 'Export…' }),
                        title: t('wishlist.common.exportHint', {
                          defaultValue: 'Save the wishlist as CSV or JSON',
                        }),
                        onSelect: () => setExporting(true),
                      },
                      {
                        key: 'clear',
                        label: t('wishlist.common.clearAllButton', { defaultValue: 'Clear All' }),
                        danger: true,
                        onSelect: () => window.clearEntireWishlist?.(),
                      },
                    ]}
                    trigger={(props) => (
                      <button
                        type="button"
                        className="wlp-btn wlp-more"
                        title={t('wishlist.page.moreMenuTitle', {
                          defaultValue: 'Ignored, cleanup, export, clear all',
                        })}
                        aria-label={t('wishlist.common.moreActions', {
                          defaultValue: 'More wishlist actions',
                        })}
                        {...props}
                        ref={props.ref as (el: HTMLButtonElement | null) => void}
                      >
                        ⋯
                      </button>
                    )}
                  />
                  <div
                    className="wlp-split"
                    role="group"
                    aria-label={t('wishlist.page.downloadGroupAria', {
                      defaultValue: 'Download the wishlist',
                    })}
                  >
                    <button
                      type="button"
                      className="wlp-btn wlp-btn--primary wlp-split-main"
                      disabled={processing || startRun.isPending || total === 0}
                      title={t('wishlist.page.downloadAllTitle', {
                        defaultValue: 'Download every wanted track now',
                      })}
                      onClick={() => startRun.mutate('all')}
                    >
                      <span aria-hidden="true">⬇ </span>
                      {processing
                        ? t('wishlist.page.downloadingEllipsis', { defaultValue: 'Downloading…' })
                        : startRun.isPending
                          ? t('wishlist.page.startingEllipsis', { defaultValue: 'Starting…' })
                          : t('wishlist.common.downloadNow', { defaultValue: 'Download now' })}
                    </button>
                    <ActionMenu
                      className="wlp-menu"
                      items={[
                        {
                          key: 'all',
                          label: t('wishlist.page.downloadAllScope', {
                            defaultValue: 'Everything ({{total}})',
                            total,
                          }),
                          disabled: total === 0,
                          onSelect: () => startRun.mutate('all'),
                        },
                        {
                          key: 'albums',
                          label: t('wishlist.page.downloadAlbumsScope', {
                            defaultValue: 'Albums & EPs only ({{count}})',
                            count: albumCount,
                          }),
                          disabled: albumCount === 0,
                          onSelect: () => startRun.mutate('albums'),
                        },
                        {
                          key: 'singles',
                          label: t('wishlist.page.downloadSinglesScope', {
                            defaultValue: 'Singles only ({{count}})',
                            count: singleCount,
                          }),
                          disabled: singleCount === 0,
                          onSelect: () => startRun.mutate('singles'),
                        },
                      ]}
                      trigger={(props) => (
                        <button
                          type="button"
                          className="wlp-btn wlp-btn--primary wlp-split-more"
                          aria-label={t('wishlist.page.chooseDownloadScopeAria', {
                            defaultValue: 'Choose what to download',
                          })}
                          disabled={processing || startRun.isPending}
                          {...props}
                          ref={props.ref as (el: HTMLButtonElement | null) => void}
                        >
                          ▾
                        </button>
                      )}
                    />
                  </div>
                </div>

                {processing ? (
                  <div className="wlp-run" role="status" aria-live="polite">
                    <div className="wlp-run-head">
                      <span className="wlp-run-label">
                        {run?.label ??
                          t('wishlist.page.startingEllipsis', { defaultValue: 'Starting…' })}
                      </span>
                      <span className="wlp-run-actions">
                        <button
                          type="button"
                          className="wlp-btn"
                          // the old modal, opened on the run that's already going
                          onClick={() => void window._nebulaDownload?.()}
                        >
                          {t('wishlist.page.viewDetails', { defaultValue: 'View details' })}
                        </button>
                        <button
                          type="button"
                          className="wlp-btn"
                          disabled={!runBatchId || stopRun.isPending}
                          onClick={() => void onStopRun()}
                        >
                          {stopRun.isPending
                            ? t('wishlist.page.stoppingEllipsis', { defaultValue: 'Stopping…' })
                            : t('wishlist.page.stop', { defaultValue: 'Stop' })}
                        </button>
                      </span>
                    </div>
                    <div className="wlp-run-bar">
                      <i style={{ width: `${Math.round((run?.fraction ?? 0) * 100)}%` }} />
                    </div>
                  </div>
                ) : null}

                {view === 'list' ? (
                  <WishlistList
                    groups={visibleGroups}
                    artistImages={artistImages}
                    filterActive={Boolean(search.q?.trim()) || search.failing}
                    onRemoveAlbum={onRemoveAlbum}
                    onRemoveTrack={onRemoveTrack}
                    onGrabArtist={onGrabArtist}
                    onBulkAction={(action, ids) => bulkAction.mutateAsync({ action, ids })}
                    bulkBusy={busy}
                    lidarrWholeAlbum={lidarrWholeAlbum}
                    onLidarrWholeAlbumChange={setWholeAlbumChoice}
                    zoned
                    onRetryIds={onRetryIds}
                    failingTotal={failingTotal}
                  />
                ) : (
                  <NebulaStage
                    sheetOpen={sheetGroup !== null}
                    field={
                      <div
                        className={`wl-nebula-field wlp-field${processing ? ' nebula-processing' : ''}`}
                      >
                        {nebulaGroups.length === 0 ? (
                          <div className="wl-nebula-empty">
                            {t('wishlist.page.nebulaEmpty', {
                              defaultValue:
                                'Nothing matches — clear the filter to see the whole hunt.',
                            })}
                          </div>
                        ) : (
                          nebulaZones.map((zone) => (
                            <NebulaZone
                              key={zone.kind}
                              kind={zone.kind}
                              title={zone.title}
                              sub={zone.sub}
                              action={
                                // the banner already retries them when they're all here
                                zone.stuckIds.length > 0 && zone.stuckIds.length < failingTotal
                                  ? {
                                      label:
                                        zone.stuckIds.length === 1
                                          ? t('wishlist.common.retryNow', {
                                              defaultValue: 'Retry now',
                                            })
                                          : t('wishlist.page.retryAll', {
                                              defaultValue: 'Retry all {{count}}',
                                              count: zone.stuckIds.length,
                                            }),
                                      title: t('wishlist.common.searchAgainNow', {
                                        defaultValue: 'Search for these again now',
                                      }),
                                      disabled: busy,
                                      onClick: () => onRetryIds(zone.stuckIds),
                                    }
                                  : null
                              }
                            >
                              {zone.groups.map((group) => (
                                <WishlistOrb
                                  key={group.name}
                                  group={group}
                                  index={nebulaGroups.indexOf(group)}
                                  artistImages={artistImages}
                                  artistImageFallbacks={artistImageFallbacks}
                                  currentCycle={currentCycle}
                                  processing={processing}
                                  expanded={expandedArtist === group.name}
                                  onToggleExpand={() =>
                                    setExpandedArtist((current) =>
                                      current === group.name ? null : group.name,
                                    )
                                  }
                                />
                              ))}
                            </NebulaZone>
                          ))
                        )}
                      </div>
                    }
                    sheet={
                      sheetGroup ? (
                        <WishlistArtistSheet
                          key={sheetGroup.name}
                          group={sheetGroup}
                          artistImages={artistImages}
                          artistImageFallbacks={artistImageFallbacks}
                          onClose={() => setExpandedArtist(null)}
                          onGrabArtist={() => onGrabArtist(sheetGroup)}
                          onGrabAlbum={onGrabAlbum}
                          onRetry={onRetryIds}
                          onRemoveAlbum={onRemoveAlbum}
                          onRemoveTrack={onRemoveTrack}
                          onRemoveArtist={() => onRemoveArtist(sheetGroup)}
                          actionBusy={busy}
                        />
                      ) : null
                    }
                  />
                )}
              </>
            )}
          </>
        )}
      </div>
      {exporting ? <WishlistExportDialog side="music" onClose={() => setExporting(false)} /> : null}
    </div>
  );
}

/**
 * one category's tracks, a page at a time (#2649): the pages so far as one
 * answer, and the next page asked once the last one answered, never two at
 * once. a page that fails stops the paging; the page offers Try again
 */
function useTrackPages(profileId: number, category: 'albums' | 'singles') {
  const query = useInfiniteQuery(wishlistTrackPagesQueryOptions(profileId, category));
  const { data, hasNextPage, isFetching, isError, fetchNextPage } = query;
  useEffect(() => {
    if (hasNextPage && !isFetching && !isError) void fetchNextPage({ cancelRefetch: false });
  }, [hasNextPage, isFetching, isError, fetchNextPage]);
  const merged = useMemo<WishlistTracksResponse | undefined>(() => {
    if (!data) return undefined;
    const [first] = data.pages;
    return { ...first, tracks: data.pages.flatMap((page) => page.tracks ?? []) };
  }, [data]);
  const loaded = merged?.tracks?.length ?? 0;
  return {
    data: merged,
    isError,
    hasMore: Boolean(hasNextPage),
    // the server's count of the category, while pages are still coming
    expected: typeof merged?.total === 'number' ? merged.total : undefined,
    loaded,
    refetch: () => query.refetch({ cancelRefetch: false }),
  };
}
