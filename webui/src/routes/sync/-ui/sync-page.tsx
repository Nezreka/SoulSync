/**
 * The sync page — the assembly. `useSyncPage()` owns the wiring; this owns the
 * markup and the panel map.
 *
 * CORRECTION — Beatport. This header previously said the tab was "a sub-shell
 * of its own: two inner tabs (My Playlists / Rebuild) … three nav buttons that
 * switch to a genre browser and two Top-100 views". That was inferred from a
 * skim and the read disproved all of it. The inner tab strip is
 * `style="display: none"` with its own comment saying Browse is the only view,
 * so there is ONE reachable pane; and the two Top-100 buttons do not switch
 * views at all, they scrape and open the download modal. `BeatportTab` is that
 * one pane. The lesson is the usual one: the skim invented structure the
 * vanilla does not have.
 *
 * Two panels are views, not lists. The server tab swaps between the playlist
 * list and the compare editor; that state lives here because `ServerPlaylistList`
 * signals `onOpenCompare` and has no idea what a compare view is, and
 * `ServerCompareEditor` had no mount site anywhere before this file.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { takePendingMirroredOpen } from '@/features/metasync/charts';
import { takeAddPlaylist, takeSetupPlaylistLink } from '@/features/onboarding/handoff';
import { useTranslation } from '@/i18n';
import { linkService } from '@/routes/player/-lib/playlist-from-link';

import type { MirroredMatch, ServerPlaylist } from '../-sync.server';
import type { SyncTabId } from '../-sync.shell';

import { recordServerLink } from '../-sync.api';
import { syncHistoryDownloadArtist } from '../-sync.history';
import { metadataSourceLabel } from '../-sync.modal-core';
import { locateMirrorOnServer } from '../-sync.server';
import { normalizeSyncTab } from '../-sync.shell';
import { DETECTED_SOURCE_TAB_IDS, detectPlaylistUrl, isDetected } from '../-sync.url-detect';
import { useAutoSync, useAutoSyncActions } from '../-sync.use-autosync';
import { useSyncHistory } from '../-sync.use-history';
import { useSyncPage } from '../-sync.use-page';
import { QobuzTab, TidalTab, YTMusicTab } from './account-tab';
import { DeezerArlTab, SpotifyTab } from './account-tabs';
import { ActivityModal, type ActivityTab } from './activity-modal';
import { AddPlaylistSheet } from './add-playlist-sheet';
import { AutoSyncModal } from './autosync-modal';
import { BeatportTab } from './beatport-tab';
import { BulkRunHost } from './bulk-run-host';
import { ImportFileTab } from './import-file-tab';
import { LastfmSyncTab } from './lastfm-sync-tab';
import { ListenBrainzSyncTab } from './lb-sync-tab';
import { MirrorMatchEditor } from './mirror-match-editor';
import { MirroredTab, type SyncLibrarySummary } from './mirrored-tab';
import { ServerCompareEditor } from './server-compare-editor';
import { ServerPlaylistList } from './server-playlist-list';
import { ShareALinkHost } from './share-a-link';
import { SoulsyncDiscoveryTab } from './soulsync-discovery-tab';
import { SyncModals } from './sync-modals';
import { SyncShell } from './sync-shell';
import { DeezerLinkTab, ITunesLinkTab, SpotifyPublicTab, YouTubeTab } from './url-import-tab';
import { type ImportLanding, ImportLandingProvider } from './use-importer';

/** The server tab's two views (2226-2236 vs the compare editor). */
interface CompareView {
  playlist: ServerPlaylist;
  mirrored: MirroredMatch | null;
}

/**
 * The legacy mirrored detail modal. This page no longer opens it — the React
 * modal is used everywhere here — but the declaration stays for the one
 * fallback below, and because other pages still call the vanilla function.
 */
declare global {
  interface Window {
    openMirroredPlaylistModal?: (playlistId: number) => Promise<void> | void;
  }
}

export function SyncPage({
  openMirrored,
  openMine,
  onOpened,
}: {
  /** a playlist to open the window of, from another page's link */
  openMirrored?: number;
  openMine?: number;
  onOpened?: () => void;
} = {}) {
  const { t } = useTranslation();
  const page = useSyncPage();
  const [autoSyncOpen, setAutoSyncOpen] = useState(false);
  const [activityOpen, setActivityOpen] = useState(false);
  const [activityTab, setActivityTab] = useState<ActivityTab>('syncs');
  const [compare, setCompare] = useState<CompareView | null>(null);
  /** a mirror not on the server yet: its pre-sync match editor (#1958) */
  const [presync, setPresync] = useState<MirroredMatch | null>(null);

  /**
   * The shell's tab opener, filled on its mount. Only the import tab needs it,
   * and only after a successful write.
   */
  const openTab = useRef<((tab: SyncTabId) => void) | undefined>(undefined);
  const registerOpenTab = useCallback((open: (tab: SyncTabId) => void) => {
    openTab.current = open;
  }, []);

  /**
   * The Add-playlist sheet, and the link it routed.
   *
   * The sheet only DECIDES which tab a link belongs to; the tab still loads it,
   * so the four bespoke loaders are untouched. The pending link is held here
   * because the tab that must parse it may not be mounted at the moment the
   * sheet closes — opening it is what mounts it.
   */
  const [addOpen, setAddOpen] = useState(false);
  // a link setup was given that the sheet itself looks at
  const [addLink, setAddLink] = useState('');
  /** what the header's status line says, from the Mirrored library */
  const [summary, setSummary] = useState<SyncLibrarySummary | null>(null);
  /** Add › Start fresh: bumping one opens that tab's create row */
  const [createMine, setCreateMine] = useState(0);
  const [createRequest, setCreateRequest] = useState(0);
  const [createSmart, setCreateSmart] = useState(0);
  const startNew = useCallback((kind: 'user' | 'smart' | 'requests') => {
    if (kind === 'smart') {
      openTab.current?.('my-playlists');
      setCreateSmart((n) => n + 1);
    } else if (kind === 'user') {
      openTab.current?.('my-playlists');
      setCreateMine((n) => n + 1);
    } else {
      openTab.current?.('request-lists');
      setCreateRequest((n) => n + 1);
    }
  }, []);
  const [pending, setPending] = useState<{ tab: string; url: string } | null>(null);
  const routeAdd = useCallback((tab: string, url?: string) => {
    if (url) setPending({ tab, url });
    openTab.current?.(normalizeSyncTab(tab));
  }, []);
  const clearPending = useCallback(() => {
    setPending(null);
  }, []);

  // a playlist link pasted during first-run setup lands here, routed exactly
  // like the Add playlist sheet would. SyncShell registers openTab in its own
  // effect, which runs before this one.
  useEffect(() => {
    if (takeAddPlaylist()) setAddOpen(true);
    const url = takeSetupPlaylistLink();
    if (!url) return;
    const detection = detectPlaylistUrl(url);
    if (isDetected(detection)) routeAdd(DETECTED_SOURCE_TAB_IDS[detection.source], url);
    else if (linkService(url)) {
      setAddLink(url);
      setAddOpen(true);
    }
  }, [routeAdd]);

  /**
   * The mirrored tab's detail-modal opener.
   *
   * Everything on this page opens the SAME modal now. The legacy
   * `openMirroredPlaylistModal` is a second implementation over the same
   * endpoint with different visuals, and the Auto-Sync monitor and the
   * SoulSync Discovery tab were reaching for it — so the same playlist looked
   * different depending on which button you pressed. The vanilla function is
   * left alive because other PAGES still call it.
   */
  const openMirroredDetail = useRef<((playlistId: number) => void) | undefined>(undefined);
  const registerOpenDetail = useCallback((open: (playlistId: number) => void) => {
    openMirroredDetail.current = open;
  }, []);
  // My Playlists opens its window the same way. That tab mounts the first
  // time it's shown, so a copy landing there (#1913) can arrive before its
  // opener does: the id waits and opens on registration.
  const openMineDetail = useRef<((playlistId: number) => void) | undefined>(undefined);
  const pendingMine = useRef<number | null>(null);
  const registerOpenMineDetail = useCallback((open: (playlistId: number) => void) => {
    openMineDetail.current = open;
    if (pendingMine.current !== null) {
      const id = pendingMine.current;
      pendingMine.current = null;
      open(id);
    }
  }, []);
  const showMineDetail = useCallback((playlistId: number) => {
    if (openMineDetail.current) openMineDetail.current(playlistId);
    else pendingMine.current = playlistId;
  }, []);
  const showMirroredDetail = useCallback((playlistId: number) => {
    // Mirrored is the default tab, so the opener is registered before anything
    // can ask for it. The fallback covers a future where it is not.
    if (openMirroredDetail.current) openMirroredDetail.current(playlistId);
    else void window.openMirroredPlaylistModal?.(playlistId);
  }, []);
  // SyncShell and the default tab have registered theirs by now
  useEffect(() => {
    if (openMirrored) {
      openTab.current?.('mirrored');
      showMirroredDetail(openMirrored);
    } else if (openMine) {
      openTab.current?.('my-playlists');
      showMineDetail(openMine);
    } else return;
    onOpened?.();
  }, [openMirrored, openMine, onOpened, showMirroredDetail, showMineDetail]);
  /**
   * The server editor for a mirror, from wherever the mirror shows: its window
   * on Mirrored, or its card on the source tab it came from. Same editor the
   * Server Playlists tab opens, already paired with this mirror, so a swap
   * there is saved as this mirror's match and the next sync keeps it.
   */
  const openServerEditor = useCallback(
    async (mirrorId: number, name?: string) => {
      const found = await locateMirrorOnServer(mirrorId);
      if (found.status === 'error') {
        window.showToast?.(found.message, 'error');
        return false;
      }
      if (found.status === 'not-synced') {
        // nothing on the server to edit yet, but which library track each song
        // will sync as can be checked and changed now (#1958)
        if (!found.mirror) {
          const title = name || t('sync.shell.thisPlaylist', { defaultValue: 'This playlist' });
          window.showToast?.(
            t('sync.shell.notOnServerYet', {
              defaultValue: "{{title}} isn't on your server yet",
              title,
            }),
            'info',
          );
          return false;
        }
        setCompare(null);
        setPresync(found.mirror);
        openTab.current?.('server');
        return true;
      }
      if (found.serverType) recordServerLink(found.mirror.id, found.playlist.id, found.serverType);
      setPresync(null);
      setCompare({ playlist: found.playlist, mirrored: found.mirror });
      openTab.current?.('server');
      return true;
    },
    [t],
  );
  // A SoulSync chart opened from the dashboard or Discover lands here with its
  // (already matched) playlist to show (features/metasync/charts.ts). The
  // mirrored tab registers its opener in a child effect, which runs before
  // this one, so the detail opens on the first render.
  useEffect(() => {
    const playlistId = takePendingMirroredOpen();
    if (playlistId) showMirroredDetail(playlistId);
  }, [showMirroredDetail]);
  /** The pending url, but only for the tab it was meant for. */
  const pendingFor = useCallback(
    (tab: string) => (pending && pending.tab === tab ? pending.url : undefined),
    [pending],
  );

  /**
   * Open for the Auto-Sync modal OR for Activity's scheduled-runs tab, which
   * reads the same run history. Leaving it closed there would show an empty
   * list on a tab whose whole job is that list.
   */
  const autoSync = useAutoSync({
    open: autoSyncOpen || (activityOpen && activityTab === 'runs'),
    runPipeline: page.pipeline.run,
  });
  const syncHistory = useSyncHistory({
    active: activityOpen && activityTab === 'syncs',
    // The download-type re-sync path is the vanilla download modal, which this
    // port does not own and does not replace.
    openDownloadModal: async (entry) => {
      setActivityOpen(false);
      await window.openDownloadMissingModalForArtistAlbum?.(
        String(entry.playlist_id ?? `resync_${entry.id}`),
        entry.playlist_name ?? '',
        entry.tracks ?? [],
        entry.album_context ?? {
          id: `resync_album_${entry.id}`,
          name: entry.playlist_name,
          album_type: entry.sync_type === 'album' ? 'album' : 'compilation',
          images: entry.thumb_url ? [{ url: entry.thumb_url }] : [],
          total_tracks: entry.total_tracks,
        },
        syncHistoryDownloadArtist(entry.artist_context),
        false,
        entry.sync_type === 'album' ? 'artist_album' : 'playlist',
      );
    },
  });

  /**
   * The live metadata-source name. The vanilla interpolates
   * `currentMusicSourceName`, which is declared 'Spotify' at core.js 15 and
   * never assigned — so its labels always said Spotify whatever the configured
   * source was. `metadataSourceLabel()` is the knowing fix already made for the
   * discovery modal's headers; using it here keeps ONE answer to "what is the
   * metadata source called" rather than two that disagree.
   */
  const sourceName = metadataSourceLabel();

  // see useAutoSyncActions for the unschedule trap it guards
  const { boardActions, weeklyActions } = useAutoSyncActions(autoSync);

  const openSourceModal = page.modals.openModal;

  /**
   * Where an import from a source tab lands: the Mirrored tab, with the new
   * playlist's window open. The source tabs only find playlists now; the
   * Mirrored tab is where one is managed, and importing starts its
   * identification in the background.
   */
  const importLanding = useMemo<ImportLanding>(
    () => ({
      land: (mirrorId, name, already) => {
        openTab.current?.('mirrored');
        page.reloadMirrored();
        showMirroredDetail(mirrorId);
        window.showToast?.(
          already
            ? t('sync.shell.alreadyInSoulsync', {
                defaultValue: '{{name}} is already in SoulSync',
                name,
              })
            : t('sync.shell.importedIdentifying', {
                defaultValue: "Imported {{name}}. It's identifying in the background",
                name,
              }),
          already ? 'info' : 'success',
        );
      },
      showList: () => {
        openTab.current?.('mirrored');
        page.reloadMirrored();
      },
      openEditor: openServerEditor,
      showMine: () => {
        openTab.current?.('my-playlists');
        page.reloadMirrored();
      },
      landMine: (playlistId, name) => {
        openTab.current?.('my-playlists');
        page.reloadMirrored();
        showMineDetail(playlistId);
        window.showToast?.(
          t('sync.shell.landedMine', {
            defaultValue:
              "{{name}} is in My Playlists. It's yours to edit, and it won't change with the source",
            name,
          }),
          'success',
        );
      },
    }),
    [page, showMirroredDetail, showMineDetail, openServerEditor, t],
  );

  const onImported = useCallback(() => {
    // importFileSubmit's tail (449-455): show the mirrored tab, then reload it.
    openTab.current?.('mirrored');
    page.reloadMirrored();
  }, [page]);

  const panels: Partial<Record<SyncTabId, React.ReactNode>> = {
    server: presync ? (
      <MirrorMatchEditor key={presync.id} mirrored={presync} onBack={() => setPresync(null)} />
    ) : compare ? (
      <ServerCompareEditor
        // it reads its playlist once; a different one opened from elsewhere is a new editor
        key={compare.playlist.id}
        playlist={compare.playlist}
        mirrored={compare.mirrored}
        onBack={() => setCompare(null)}
        onAdopted={(mirrored) => setCompare({ playlist: compare.playlist, mirrored })}
      />
    ) : (
      <ServerPlaylistList
        onOpenCompare={(playlist, mirrored) => {
          setPresync(null);
          setCompare({ playlist, mirrored });
        }}
      />
    ),
    // the source tabs find playlists and import them (use-importer); the
    // imported playlist is managed under Mirrored
    spotify: <SpotifyTab />,
    'spotify-public': (
      <SpotifyPublicTab
        pendingUrl={pendingFor('spotify-public')}
        onPendingConsumed={clearPending}
      />
    ),
    'itunes-link': (
      <ITunesLinkTab pendingUrl={pendingFor('itunes-link')} onPendingConsumed={clearPending} />
    ),
    tidal: <TidalTab />,
    qobuz: <QobuzTab />,
    beatport: <BeatportTab />,
    deezer: <DeezerArlTab />,
    // The link variant is the same SERVICE: one config, one vertical, one
    // modal id space. Only the way a playlist arrives differs.
    'deezer-link': (
      <DeezerLinkTab pendingUrl={pendingFor('deezer-link')} onPendingConsumed={clearPending} />
    ),
    youtube: <YouTubeTab pendingUrl={pendingFor('youtube')} onPendingConsumed={clearPending} />,
    ytmusic: <YTMusicTab />,
    'listenbrainz-sync': <ListenBrainzSyncTab />,
    'lastfm-sync': <LastfmSyncTab />,
    'soulsync-discovery-sync': <SoulsyncDiscoveryTab />,
    'import-file': <ImportFileTab onImported={onImported} />,
    mirrored: (
      <MirroredTab
        vertical={page.mirrored}
        onOpen={(sourceId) => openSourceModal('mirrored', sourceId)}
        sourceName={sourceName}
        pipeline={page.pipeline}
        registerReload={page.registerMirroredReload}
        registerOpenDetail={registerOpenDetail}
        onOpenServerEditor={openServerEditor}
        onSummary={setSummary}
      />
    ),
    // the same tab over the playlists made here: one vertical, one pipeline
    'my-playlists': (
      <MirroredTab
        scope="user"
        vertical={page.mirrored}
        onOpen={(sourceId) => openSourceModal('mirrored', sourceId)}
        sourceName={sourceName}
        pipeline={page.pipeline}
        registerReload={page.registerMirroredReload}
        registerOpenDetail={registerOpenMineDetail}
        createSignal={createMine}
        smartSignal={createSmart}
      />
    ),
    'request-lists': (
      <MirroredTab
        scope="requests"
        vertical={page.mirrored}
        onOpen={(sourceId) => openSourceModal('mirrored', sourceId)}
        sourceName={sourceName}
        pipeline={page.pipeline}
        registerReload={page.registerMirroredReload}
        onOpenServerEditor={openServerEditor}
        createSignal={createRequest}
      />
    ),
  };

  return (
    <ImportLandingProvider value={importLanding}>
      {addOpen && (
        <AddPlaylistSheet
          onRoute={routeAdd}
          onNew={startNew}
          onMade={onImported}
          start={addLink}
          onClose={() => {
            setAddOpen(false);
            setAddLink('');
          }}
        />
      )}
      <SyncShell
        panels={panels}
        summary={summary}
        onAddPlaylist={() => setAddOpen(true)}
        onUpdateList={() => page.reloadMirrored()}
        onAutoSync={() => setAutoSyncOpen(true)}
        onActivity={() => setActivityOpen(true)}
        registerOpenTab={registerOpenTab}
        status={<BulkRunHost onFinished={() => page.reloadMirrored()} />}
      />

      <SyncModals
        vertical={page.mirrored}
        modals={page.modals}
        standalone={page.standalone}
        mirroredSource={sourceName}
      />

      <ShareALinkHost />

      <ActivityModal
        open={activityOpen}
        tab={activityTab}
        onTab={setActivityTab}
        onClose={() => setActivityOpen(false)}
        now={autoSync.now}
        failedRuns={autoSync.state.runHistory.filter((r) => r.status === 'error').length}
        syncs={{
          entries: syncHistory.entries,
          stats: syncHistory.stats,
          total: syncHistory.total,
          page: syncHistory.page,
          pageSize: syncHistory.pageSize,
          source: syncHistory.source,
          loading: syncHistory.loading,
          error: syncHistory.error,
          resyncs: syncHistory.resyncs,
          onSelectSource: syncHistory.selectSource,
          onPage: syncHistory.goToPage,
          onResync: syncHistory.resync,
          onCancel: syncHistory.cancel,
          onDelete: syncHistory.remove,
        }}
        runs={{
          history: autoSync.state.runHistory,
          total: autoSync.state.runHistoryTotal,
          filter: autoSync.historyFilter,
          onFilterChange: autoSync.setHistoryFilter,
          onLoadMore: autoSync.loadMoreHistory,
          onRunAgain: (playlistId) => autoSync.runNow(playlistId),
        }}
      />

      {autoSyncOpen ? (
        <AutoSyncModal
          state={autoSync.state}
          loading={autoSync.loading}
          loadError={autoSync.loadError}
          now={autoSync.now}
          historyFilter={autoSync.historyFilter}
          onHistoryFilterChange={autoSync.setHistoryFilter}
          onLoadMoreHistory={autoSync.loadMoreHistory}
          onRefresh={autoSync.refresh}
          onClose={() => {
            setAutoSyncOpen(false);
            // That modal writes the same automations the library's Scheduled /
            // Unscheduled tabs are built from, through its own copy of the
            // state. Without this the tab keeps the cadence it last read.
            page.reloadMirrored();
          }}
          boardActions={boardActions}
          weeklyActions={weeklyActions}
          onBulkSchedule={autoSync.bulkSchedule}
          onBulkUnschedule={autoSync.bulkUnschedule}
          // The monitor's Details button (auto-sync.js 1180) opens the shared
          // vanilla mirrored modal, which five vanilla files call and the flip
          // does not delete. MirroredTab's own React detail modal is internal
          // to that tab, so this is the vanilla's own target, not a second one.
          onOpenDetails={showMirroredDetail}
          // runNow takes only the id; the modal offers the name too. Dropping
          // it here is the adapter, not a lost argument.
          onRunAgain={(playlistId) => autoSync.runNow(playlistId)}
          onDraggingChange={autoSync.setDragging}
        />
      ) : null}
    </ImportLandingProvider>
  );
}
