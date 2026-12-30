import type {
  DownloadMissingAlbumWorkflowInput,
  WishlistAlbumWorkflowInput,
} from '@/platform/workflows/album-workflows';
import type { IssueDomainBridge } from '@/routes/issues/-issues.types';
import type { MirroredPipelineState } from '@/routes/sync/-sync.pipeline';

import type { ShellProfileContext, ShellRouteDefinition, ShellPageId, VideoPageId } from './bridge';

/** the profile fields the sidebar rule reads (profile-nav.js) */
interface SoulSyncNavProfile {
  id: number;
  is_admin: boolean;
  can_download?: boolean;
  allowed_pages?: string[] | null;
  allowed_sides?: string | null;
  home_page?: string | null;
}

declare global {
  interface Window {
    openKometaReview?: () => Promise<void>;
    mountServerCollections?: (
      host: HTMLElement,
      toast: (text: string, bad?: boolean) => void,
    ) => Promise<() => void>;
    mountCollectionsGallery?: (
      host: HTMLElement,
      studio: {
        edit: (id: number) => void;
        create: () => void;
        presets: () => void;
        toast: (text: string, bad?: boolean) => void;
      },
    ) => Promise<{
      refresh: () => void;
      selected: () => number[];
      leave: () => boolean;
      unmount: () => void;
    }>;
    /** static/downloads.js. opts.history false shows the toast but keeps it
     *  out of the notification panel and its journal: a refusal or a
     *  progress line isn't something to come back to (#2191) */
    showToast?: (
      message: string,
      type?: string,
      durationOrContext?: number | string | null,
      opts?: {
        history?: boolean;
        journal?: boolean;
        /** a button on the toast (and on its line in the notification panel) */
        action?: { label: string; run?: () => void; page?: string };
        /** how long it stands, ms, instead of its type's own time */
        duration?: number;
        /** once, when it leaves the screen, whatever took it off */
        onClose?: () => void;
      },
    ) => void;
    /** src/platform/undo.ts: send what still waits on its Undo, before the profile changes */
    finishRemovals?: () => Promise<void>;
    /** index.html: the signed-in profile the server rendered in, null when it knows none (#2156) */
    /** keep: whose the answers are that this browser holds on to (app/kept-answers.ts) */
    SOULSYNC_BOOT_PROFILE?: (SoulSyncNavProfile & { keep?: string | null }) | null;
    /** index.html: /player was opened and nothing comes before it (app/player-first.ts) */
    SOULSYNC_PLAYER_FIRST?: boolean;
    /** static/profile-api-gate.js: api calls wait until somebody is in, and one
     *  the profile may not make is refused here (#1763) */
    SoulSyncProfileGate?: {
      setProfile(profile: SoulSyncNavProfile | null): void;
      open(): void;
    };
    /** the sides off for the whole server when the page was served (#2783) */
    SOULSYNC_SIDES_OFF?: string[];
    /** SOULSYNC_MUSIC_ONLY is set on the server: no switch here changes it (#2973) */
    SOULSYNC_MUSIC_ONLY?: boolean;
    /** static/profile-nav.js: the sidebar's permission rule and the landing page (#2154, #2156) */
    SoulSyncProfileNav?: {
      MUSIC_LANDING: string[];
      VIDEO_LANDING: string[];
      normalizePageId: (pageId: string) => string;
      allowedSides: (profile: SoulSyncNavProfile | null) => 'music' | 'video' | 'both';
      navButtonVisible: (
        profile: SoulSyncNavProfile | null,
        pageId: string,
        video: boolean,
      ) => boolean;
      apply: (profile: SoulSyncNavProfile | null, root?: Document) => void;
      featureHiddenPages: () => string[];
      landingPage: (opts: {
        home?: string;
        isAdmin?: boolean;
        adminPage?: string;
        order?: string[];
        allowed?: (pageId: string) => boolean;
        hidden?: string[];
        fallback: string;
      }) => string;
    };
    /** core.js: the latest server-side active music download count from the status push. */
    __soulsyncMusicActiveDownloads?: number;
    /** src/shell/oidc-signin.ts: sign-in is OIDC only right now (#1839), from /api/auth/oidc/available. */
    __soulsyncOidcOnly?: boolean;
    /** core.js: repaints the music Requests nav badge (admin: waiting, member: news). */
    refreshMusicRequestsBadge?: () => void;
    /** core.js: after a wishlist add, tells a profile that asks first it went out as a
     *  request. true when it spoke, so the caller skips its own "added" toast. */
    announceWishlistRequest?: () => boolean;
    /** core.js: before a wishlist add, false (after a toast) when a profile that asks
     *  first has used its request limit. true otherwise, and on any doubt. */
    checkMusicRequestQuota?: () => Promise<boolean>;
    showConfirmDialog?: (options?: {
      title?: string;
      message?: string;
      confirmText?: string;
      cancelText?: string;
      destructive?: boolean;
    }) => Promise<boolean>;
    /**
     * core.js: a confirm that opens at once, while what it asks about is still
     * looked up. the check says how far it is, and answers with the finished
     * question, or null to close the dialog.
     */
    showConfirmAfterCheck?: (
      options: {
        title: string;
        message: string;
        confirmText?: string;
        cancelText?: string;
        destructive?: boolean;
      },
      check: (dialog: {
        say: (message: string) => void;
        /** false once the user cancelled */
        open: () => boolean;
      }) => Promise<{ message: string; confirmText?: string } | null>,
    ) => Promise<boolean>;
    /** core.js: the confirm dialog with a second way to go on. null is cancelled */
    showChoiceDialog?: (options: {
      title: string;
      message: string;
      confirmText: string;
      altText: string;
      cancelText?: string;
    }) => Promise<'confirm' | 'alt' | null>;
    /**
     * Refreshes the watchlist nav badge and hero-button count.
     *
     * Owned by the vanilla shell (api-monitor.js) because those elements live
     * outside any React route — Library and Artist Detail call it too. The
     * React watchlist page calls it after a mutation for the same reason the
     * vanilla page did, and treats a failure as non-fatal.
     */
    updateWatchlistButtonCount?: () => void;
    /** Wishlist twin of updateWatchlistButtonCount — nav badge + hero count. */
    updateWishlistCount?: () => void;
    /** Discover inbox nav badge (src/shell/discover-inbox-badge.ts). */
    refreshDiscoverInboxBadge?: () => void;
    /** shell/manager-rest.ts: the player lies over the manager right now. */
    managerCovered?: () => boolean;
    /** Requests waiting on this profile, per side (src/shell/nav-badges.ts). */
    reportRequestsPending?: (side: 'music' | 'video' | 'games', n: number) => void;
    /**
     * Shared modals owned by other vanilla files and used from several pages
     * (origin-history.js, watchlist-history.js, blocklist.js). Declared as
     * top-level `function`s in classic scripts, so they are window properties.
     */
    openDownloadOriginsModal?: (tab: string) => void;
    /**
     * Wishlist -> search-page handoff. Drives the VANILLA search page's DOM
     * (filling #enhanced-search-input), so it stays where it is rather than
     * being reimplemented in React.
     */
    _navigateToArtistFromWishlist?: (artistName: string) => void;
    /** A download task's Interactive Search (routes/library/-ui/interactive-search-host, #2751). */
    openDownloadTaskInspector?: (
      taskId: string,
      track: { name?: string; artist?: string; album?: string },
    ) => void;
    /** Whether this profile may search for (and retry) a failed download. */
    canSearchDownloadTask?: () => boolean;
    /**
     * The wishlist download flow. Cannot move to React: it reads
     * `activeDownloadProcesses` and `WishlistModalState`, both module-scoped in
     * core.js, to decide between rehydrating an in-flight batch and offering the
     * category choice. Reads #wishlist-stat-albums / #wishlist-stat-singles for
     * the counts in its dialog, so the React page renders those ids.
     */
    _nebulaDownload?: () => void | Promise<void>;
    /**
     * Writes the "Next Auto" line into #wishlist-next-auto-timer and self-cancels
     * via `wishlistCountdownInterval`. Also module-scope bound (socketConnected,
     * _lastWishlistStats), so it stays in downloads.js.
     */
    startWishlistCountdownTimer?: (currentCycle: string, initialSeconds: number) => void;
    openWishlistIgnoreModal?: () => void;
    cleanupWishlistOverview?: () => void;
    /**
     * The automation builder (create/edit) stays in stats-automations.js and is
     * deliberately NOT ported: showVideoAutomationBuilder opens the very same
     * builder with a video context, so a React copy would be a second
     * implementation of something the video page still needs. The React page
     * hands the shell over for the edit instead — see -automations.builder.ts.
     */
    showAutomationBuilder?: (automationId?: number) => void;
    /** the same builder on the video side's blocks, saving `owned_by: 'video'` */
    showVideoAutomationBuilder?: (automationId?: number) => void;
    /** the same builder on the games side's blocks, saving `owned_by: 'games'` */
    showGamesAutomationBuilder?: (automationId?: number) => void;
    /**
     * Closes the shared builder. Wrapped by the React automations page so it
     * can reclaim the shell — every exit path (Back, Cancel, Save) calls it.
     */
    hideAutomationBuilder?: () => void;
    /**
     * Builds the Automation Hub section (pipelines, recipes, guides, reference,
     * tips) and returns the node. Shared verbatim with the VIDEO automations
     * page, so React mounts what it returns rather than restating its content.
     */
    _buildAutomationHub?: () => HTMLElement;
    /**
     * The "Runs: N" run-history modal. Appends itself to document.body rather
     * than into the page container, so it works unchanged from the React page.
     */
    showAutomationHistory?: (
      automationId: number,
      automationName: string,
      actionType: string,
    ) => void;
    clearEntireWishlist?: () => void;
    /**
     * Library page handoffs, all owned by vanilla and INVOKED rather than
     * reimplemented:
     *   - the two export / watch-all modals live in library.js
     *   - the empty-state CTA drives the vanilla /search page's DOM
     *   - showLibraryDownloadsSection is bound to `artistDownloadBubbles`,
     *     module state in core.js, so it cannot move into a module
     *   - currentMusicSourceName decides which provider id makes an artist
     *     watchable
     */
    _handoffLibrarySearchToEnhancedSearch?: (query: string) => void;
    showLibraryDownloadsSection?: () => void;
    currentMusicSourceName?: string;
    /**
     * library-globals.js — repaints the sidebar "Library / <Artist>"
     * breadcrumb. init.js calls it on every page change; the React artist page
     * calls it again once the payload lands, because the name it reads is only
     * synced after that.
     */
    _updateSidebarLibraryBreadcrumb?: () => void;
    /** library-globals — the Library page shows (or stopped showing) an artist:
     *  "Library / <Artist>" in the sidebar. */
    setLibraryArtistBreadcrumb?: (name: string | null) => void;
    updateWatchlistCount?: () => void;
    /** shared-helpers.js — drops JioSaavn entries unless the experimental
     *  source is enabled. Kept as the single source of truth for that flag. */
    filterJiosaavnServiceEntries?: <T>(items: T[], idKey?: string) => T[];
    /** core.js — points the shared IntersectionObserver at every [data-bg-src]
     *  inside a container. Cards render the attribute; without this call the
     *  artwork is never fetched and every tile stays blank. */
    observeLazyBackgrounds?: (container: Element | null) => void;
    /** core.js — reads the AudioDB logo off an existing img.audiodb-logo. */
    getAudioDBLogoURL?: () => string | null;
    /** stats-automations.js — reads artistDetailPageState for the artist id.
     *  Must be given the id explicitly once React owns the page. */
    playArtistRadio?: (artistId?: string | number, artistName?: string) => void;
    /** stats-automations.js — the parameterized radio core the Artist Web's
     *  "Play radio" and the discover Stations row hand off to (survives the
     *  discover.js deletion).
     *
     *  RESOLVES false when nothing could be played. It used to resolve
     *  undefined either way, so a caller reported success for a station that
     *  never started. */
    startArtistRadioById?: (
      artistId: string | number,
      artistName: string,
    ) => Promise<boolean | void> | boolean | void;
    /** media-player.js — seedless Library Radio: queues a ranked-random batch
     *  from the whole library and arms radio mode for refills. */
    npSetRadioMode?: (
      enabled: boolean,
      options: { toast: boolean; fetchIfNeeded: boolean },
    ) => void;
    startLibraryRadio?: () => void | Promise<void>;
    /** media-player.js: a radio from an album, an artist or a playlist.
     *  false when nothing plays; it says why itself. */
    startSetRadio?: (
      kind: 'album' | 'artist' | 'playlist',
      id: number,
      name: string,
    ) => Promise<boolean>;
    /** media-player.js — the track the player has loaded (title, artist,
     *  album, image_url, artist_id...), or null. */
    getCurrentTrack?: () => unknown;
    /** media-player.js — play a resolved library track list (radio-row shape)
     *  as the queue, labeled with a "Playing from" context. */
    cancelPendingPlayback?: () => void;
    /** media-player.js: pause what's loaded, or go on with it. */
    togglePlayback?: () => void;
    /** media-player.js: the player app starts something, so this one stops. */
    pauseLibraryPlayback?: () => void;
    /** media-player.js: the media keys are for the mini player again. */
    claimLibraryKeys?: () => void;
    /** media-player.js, for the desktop app's mini player: the songs after
     *  this one, and one of them now. */
    npQueueNext?: (most: number) => { title: string; artist: string; art: string; index: number }[];
    npQueueJump?: (index: number) => void;
    /** media-player.js: the queue's neighbours, and out with the song. */
    playPreviousInQueue?: () => void;
    playNextInQueue?: () => void;
    handleStop?: () => Promise<void>;
    openNowPlayingModal?: () => void;
    /** init.js: this profile's start page, and opening it. */
    getProfileHomePage?: () => string;
    openProfileHomePage?: (page: string) => void;
    /** media-player.js — the queue's auto-download switch for missing rows. */
    isQueueAutoDownloadEnabled?: () => boolean;
    playTrackList?: (
      tracks: unknown[],
      contextName?: string,
      options?: { isCurrent: () => boolean },
    ) =>
      | void
      | { status: string; error?: string }
      | Promise<void | { status: string; error?: string }>;
    /** routes/player/-engine/loudness.ts: the levelling rules, for the dock player. */
    SoulSyncLevelling?: Pick<
      typeof import('@/routes/player/-engine/loudness'),
      'dbToLinear' | 'inAlbumContext' | 'levelPrefsFrom' | 'songLevelDb'
    >;
    /** features/equalizer/dock.ts: /player's equalizer, for the dock player. */
    SoulSyncEqualizer?: typeof import('@/features/equalizer/dock').dockEqualizer;
    /** media-player-v2.js: follows the equalizer once it's there. */
    npv2SyncEqualizer?: () => void;
    /** lib/milkdrop: the visual, for the dock player. */
    SoulSyncMilkdrop?: typeof import('@/lib/milkdrop').milkdrop;
    /** media-player-v2.js: shows its row when it's the visual picked. */
    npv2SyncMilkdrop?: () => void;
    /** platform/audio-output.ts: the output picker, for the dock player. */
    SoulSyncAudioOutput?: Pick<
      typeof import('@/platform/audio-output'),
      | 'canPickOutput'
      | 'chooseOutput'
      | 'moreOutputs'
      | 'outputState'
      | 'refreshOutputs'
      | 'speakers'
      | 'subscribeOutput'
    >;
    /** media-player.js: shuffle everything a library view shows (the songs
     *  list's filters), however much that is: the queue fills up as it runs
     *  low. rejects when the songs can't be loaded. */
    shuffleLibraryView?: (
      view: Record<string, string>,
      contextName?: string,
    ) => Promise<{ status: string; error?: string }>;
    /** sync-services.js — the WHOLE ListenBrainz playlist sync: fetch, virtual
     *  playlist, status polling into the discover-lb-playlist-<id>-sync-*
     *  spans. Shared (survives discover.js's deletion), so the React page
     *  calls it and renders the span block it writes into. */
    startListenBrainzPlaylistSync?: (identifier: string) => void | Promise<void>;
    /** sync-spotify.js's per-playlist LB sync states — read to tell a
     * dead Sync (state never hydrated, e.g. a fresh lastfm radio) from a
     * live one. */
    listenbrainzPlaylistStates?: Record<string, unknown>;
    /** library.js — artist photo picker, opened from the hero image. */
    openArtistArtPicker?: () => void;
    /** shared-helpers.js / core.js — similar-artists section + its abort. */
    loadSimilarArtists?: (artistName: string) => void;
    cancelSimilarArtistsLoad?: () => void;
    /** core.js — full-page loading overlay used while a release opens. */
    showLoadingOverlay?: (message?: string) => void;
    hideLoadingOverlay?: () => void;
    /** library.js — quality-enhance eligibility probe (library artists only). */
    checkArtistEnhanceEligibility?: (artistId: unknown) => void;
    /** stats-automations.js — the Enhance Quality modal, opened from the hero. */
    openEnhanceQualityModal?: () => void;
    /**
     * The Enhanced view's album actions. All of these still live in library.js
     * (showReportIssueModal in stats-automations.js) and are invoked through
     * window until the modals slice ports them; two of them take the button
     * element itself, because they render progress onto it.
     */
    openAlbumArtPicker?: (album: unknown) => void;
    /** library.js's shared page state, exported for the React artist-detail page. */
    artistDetailPageState?: { enhancedData?: unknown; [key: string]: unknown };
    openManualMatchModal?: (
      entityType: string,
      entityId: unknown,
      service: string,
      title: string,
      artistId: unknown,
    ) => void;
    runEnrichment?: (
      entityType: string,
      entityId: unknown,
      service: string,
      title: string,
      artistName: string,
      artistId: unknown,
    ) => void;
    redownloadLibraryAlbum?: (album: unknown, artistName: string, button: HTMLElement) => void;
    deleteLibraryAlbum?: (albumId: unknown) => void;
    showReportIssueModal?: (
      entityType: string,
      entityId: unknown,
      title: string,
      artistName: string,
      /** Track reports add the album name; album reports omit it. */
      albumName?: string,
    ) => void;
    /**
     * The Enhanced view's per-track actions, still in library.js. The mobile
     * popover keeps its underscore name: it is a private helper being called
     * across the boundary until the popover itself is ported.
     */
    showTrackSourceInfo?: (track: unknown, button: HTMLElement) => void;
    showTrackRedownloadModal?: (track: unknown, album: unknown) => void;
    deleteLibraryTrack?: (trackId: unknown, albumId: unknown) => void;
    openMissingTrackManageModal?: (track: unknown, album: unknown) => void;
    _showMobileTrackActions?: (track: unknown, album: unknown) => void;
    /** media-player.js — the play queue. */
    addToQueue?: (payload: unknown) => void;
    /** several at once, one toast; starts playing if nothing is. */
    addTracksToQueue?: (payloads: unknown[]) => void;
    playNext?: (payload: unknown) => void;
    /**
     * shared-helpers.js — the download-missing modal. Called directly rather
     * than through the shell bridge because the bridge wrapper fixes the last
     * two arguments, and the top-tracks bulk download needs contextType
     * 'playlist' to render the playlist hero and route per-track album folders.
     */
    openDownloadMissingModalForArtistAlbum?: (
      virtualPlaylistId: string,
      playlistName: string,
      tracks: unknown[],
      album: unknown,
      artist: unknown,
      showLoadingOverlay?: boolean,
      contextType?: string,
    ) => void | Promise<void>;
    /**
     * shared-helpers.js 3390 — registers a Beatport download so its bubble
     * appears in `#beatport-downloads-section`.
     *
     * It writes into `beatportDownloadBubbles`, a top-level `let` in core.js
     * (555), so no module can maintain that registry itself — the React
     * Beatport tab must call this and must keep the section div for it to
     * render into.
     */
    registerBeatportDownload?: (
      chartName: string,
      chartImage: string,
      virtualPlaylistId: string,
    ) => void;
    /**
     * The generic engine entry (misnamed ForTidal) that tidal/qobuz/deezer/
     * spotify-public/itunes use — sync-services.js 1312. Unlike the YouTube
     * one it takes options and hydrates the organize preference (1494).
     */
    openDownloadMissingModalForTidal?: (
      virtualPlaylistId: string,
      playlistName: string,
      spotifyTracks: unknown[],
      options?: { forcePlaylistFolder?: boolean },
    ) => Promise<void> | void;
    /**
     * downloads.js:429 — the shared download-missing modal, YouTube-track
     * flavour. Discover's mixes, recent/seasonal/cache albums and the playlist
     * builder all hand their converted tracks to it; artist/album context is
     * optional and switches the modal into album mode.
     */
    openDownloadMissingModalForYouTube?: (
      virtualPlaylistId: string,
      playlistName: string,
      spotifyTracks: unknown[],
      artist?: unknown,
      album?: unknown,
      /** Explicit "who made this playlist". Without it the modal sniffs the id
       *  prefix and DEFAULTS to YouTube, which mislabels a SoulSync station. */
      sourceLabel?: string | null,
    ) => void | Promise<void>;
    /** init.js:1465 — the My Accounts / personal settings modal. */
    openPersonalSettings?: () => void | Promise<void>;
    /**
     * The React download-bar store's PUBLISHED globals — the names downloads.js
     * (954, 1806) and core.js call. Assigned at module load in
     * -discover.use-download-bar.ts; module scripts run after classic scripts,
     * so these assignments replace the vanilla function declarations and every
     * bare cross-file call resolves to the one store.
     */
    discoverDownloads?: unknown;
    addDiscoverDownload?: (
      playlistId: string,
      playlistName: string,
      playlistType: string,
      imageUrl?: string | null,
    ) => void;
    removeDiscoverDownload?: (playlistId: string) => void;
    updateDiscoverDownloadBar?: () => void;
    /**
     * shared-helpers.js — the per-playlist quality-profile <select>. The
     * Auto-Sync board renders it through the same `typeof === 'function'`
     * guard the vanilla uses (auto-sync.js 1927-1929), so an absent global
     * simply yields no select. `compact` is the third argument.
     */
    /**
     * stats-automations.js 4154-4186 — the trigger-label formatter. The port
     * reimplements it; this is consulted only for the block-definition branch
     * it cannot reproduce. See autoSyncFormatTrigger.
     */
    _autoFormatTrigger?: (type: string, config: unknown) => string;
    /** Root AutoSyncHost: legacy dialogs delegate to the native pipeline controller. */
    runMirroredPlaylistPipeline?: (
      playlistId: number,
      playlistName: string,
      skipWishlist?: boolean,
    ) => Promise<void> | void;
    pollMirroredPipelineStatus?: (playlistId: number, playlistName: string) => void;
    /** Classic mirrored cards still need their script-scoped state painted. */
    applyMirroredPipelineState?: (playlistId: number, state: MirroredPipelineState) => void;
    loadMirroredPlaylists?: () => Promise<void>;
    /**
     * manual-library-match.js — the Library Match tool. Stays vanilla: its
     * file is untouched by the sync flip (index.html header button, 2239).
     */
    openManualLibraryMatchTool?: () => void;
    /**
     * #1289: the sync page exposes the mirrored tab's refetch here so the
     * vanilla manual-match tool can invalidate the card counts after a
     * save/delete. Set on sync page mount, removed on unmount.
     */
    reloadMirroredTab?: () => void;
    /** wishlist-tools.js — the Sync History modal (index.html 2240). */
    openSyncHistoryModal?: () => void;
    /**
     * origin-history.js — the Download Origins modal. The sync page passes the
     * literal 'playlist'; the modal is shared and filters on it (2241).
     */
    openDownloadOriginsModal?: (scope: string) => void;
    playlistQualityProfileSelectHtml?: (
      playlistId: string | number | undefined,
      source: string | undefined,
      compact?: boolean,
    ) => string;
    /**
     * shared-helpers.js — fills those selects with the real profile list after
     * the markup lands (auto-sync.js 1089-1096).
     */
    hydratePlaylistQualityProfileSelects?: (
      playlistId: string | number | undefined,
      source: string | undefined,
      currentProfileId?: string | number | null,
    ) => Promise<void> | void;
    hydrateDiscoverDownloadsFromSnapshot?: () => Promise<void>;
    /** core.js bridge: one discover download's process record, or null. */
    discoverDownloadProcess?: (
      virtualPlaylistId: string,
    ) => { status?: string; modalElement?: unknown; modalId?: string } | null;
    rehydrateDiscoverDownloadModal?: (virtualPlaylistId: string) => Promise<boolean>;
    /** runningOnly: skip a finished run, so the caller opens a fresh check */
    reopenActiveDownloadModal?: (
      virtualPlaylistId: string,
      options?: { runningOnly?: boolean },
    ) => boolean;
    /**
     * sync-spotify.js — hydrates listenbrainzPlaylistStates from the backend
     * (/api/listenbrainz/playlists). The vanilla discover init called this
     * (discover.js 244); without it the discovery flow's cross-restart
     * resume/rehydration silently finds no state.
     */
    loadListenBrainzPlaylistsFromBackend?: () => Promise<void>;
    /**
     * core.js bridge: the LB/Last.fm playlist DISCOVERY download flow, moved
     * verbatim from discover.js (3934-4137) with tracks as a parameter. It
     * rehydrates an in-flight session or seeds a fresh discovery and opens the
     * sync-services discovery modal — the exact vanilla behaviour.
     */
    openLbPlaylistDiscovery?: (
      identifier: string,
      title: string,
      tracks: unknown[],
    ) => Promise<void>;
    /** core.js bridge: seed a virtual playlist + tracks, start the shared sync. */
    startDiscoverVirtualSync?: (
      virtualPlaylistId: string,
      name: string,
      spotifyTracks: unknown[],
    ) => Promise<unknown>;
    /**
     * wishlist-tools.js — groups quarantined entries that are alternative
     * candidates for the SAME track.
     *
     * Shared with the library-history quarantine tab, so the downloads page
     * calls it rather than reimplementing the rule; two copies of "are these
     * the same track" would drift apart.
     */
    _groupQuarantineEntries?: (entries: unknown[]) => { key: string | null; members: unknown[] }[];
    /**
     * core.js — opens the download modal for a batch on the Downloads page.
     *
     * Cannot move into React: it reads `activeDownloadProcesses`,
     * `rehydrateModal` and `WishlistModalState`, all script-scoped `let`s that
     * a module cannot reach. Moved there verbatim from _adlOpenBatchModal.
     */
    openDownloadBatchModal?: (batchId: string, playlistId: string, batchName: string) => void;
    /** wishlist-tools.js — relative time for a history row ("5h ago"). */
    formatHistoryTime?: (iso: string) => string;
    /** stats-automations.js — the per-download audit trail modal. */
    openDownloadAuditModal?: (entry: unknown) => void;
    /** library.js — the full download + import history modal. */
    openLibraryHistoryModal?: () => void;
    /** media-player.js — fills the player chrome before playback starts. */
    setTrackInfo?: (info: Record<string, unknown>) => void;
    showLoadingAnimation?: () => void;
    hideLoadingAnimation?: () => void;
    /** media-player.js — plays whatever the server just staged. */
    startAudioPlayback?: () => void | Promise<void>;
    /** media-player.js — starts streaming a search result in the player. */
    startStream?: (searchResult: unknown) => void | Promise<void>;
    /** media-player.js — plays a track directly from a search/preview context. */
    playTrackDirectly?: (info: {
      name: string;
      artist: string;
      album?: string;
      image_url?: string;
      source?: string;
    }) => void;
    /** Repaints the search download bubbles from the vanilla bubble store into
     *  #enhanced-main-results-area (shared-helpers.js). The React search page
     *  calls it on mount because it recreates that container each visit. */
    showSearchDownloadBubbles?: () => void;
    /** Active profile's display name, mirrored by init.js setCurrentProfile
     *  (the script-scoped `currentProfile` is unreachable from modules).
     *  Updated on profile switch alongside ss:webui-profile-context-changed. */
    _currentProfileName?: string;
    /** media-player.js — 'flac' from 'a/b/c.flac'; '' when there is no extension. */
    getFileExtension?: (filename: string) => string;
    /** media-player.js — can this browser play that file at all? */
    isAudioFormatSupported?: (filename: string) => boolean;
    /**
     * shared-helpers.js — sends the user to the Settings card for a source that
     * has no credentials, rather than firing a search that cannot succeed.
     */
    openSettingsForSource?: (source: string) => void;
    /**
     * Set by the React search page so the global download widget can sync the
     * query BEFORE clicking the Soulseek icon. Without it the icon click hands
     * off whatever the search page last had, overwriting the widget's query.
     */
    _searchPageSetQuery?: (query: string) => void;
    /** shared-helpers.js — registers a download in the search bubbles. */
    registerSearchDownload?: (
      item: Record<string, unknown>,
      type: string,
      virtualPlaylistId: string,
      artistName?: string,
    ) => void;
    /** media-player.js — can this browser decode that file's format? */
    isAudioFormatSupported?: (filename: string) => boolean;
    getFileExtension?: (filename: string) => string;
    /**
     * shared-helpers.js — samples an image and hands back its palette, which
     * applyDynamicGlow turns into the card's shadow. Callback-style, not a
     * promise.
     */
    extractImageColors?: (imageUrl: string, callback: (colors: unknown) => void) => void;
    applyDynamicGlow?: (cardElement: HTMLElement, colors: unknown) => void;
    /**
     * search.js — the shared enhanced-search call. Label detail uses it to
     * re-resolve a MusicBrainz release onto a source whose images actually
     * load; Cover Art Archive does not.
     */
    enhancedSearchFetch?: (
      query: string,
      options?: Record<string, unknown>,
    ) => Promise<{
      albums?: { id?: string; name?: string; artist?: string; source?: string }[];
      metadata_source?: string;
    }>;
    /**
     * init.js — where the label-detail Back button returns to.
     *
     * navigateToLabelDetail records the page you came from, because raw
     * history.back() is unreliable through the SPA router.
     */
    _labelDetailReturnTo?: string;
    /** downloads.js — the Add to Wishlist modal, opened from a release card. */
    openAddToWishlistModal?: (
      album: unknown,
      artist: unknown,
      tracks: unknown[],
      albumType: unknown,
      /** Per-track ownership map; the missing-track flow passes {name: false}. */
      ownedMap?: Record<string, boolean>,
    ) => Promise<void> | void;
    /** downloads.js — "Download Now" inside the wishlist modal just opened. */
    handleWishlistDownloadNow?: () => void;
    /** shared-helpers.js — records the album under Active Artist Downloads. */
    registerArtistDownload?: (
      artist: unknown,
      album: unknown,
      virtualPlaylistId: string,
      albumType: string,
    ) => void;
    /** shared-helpers.js — backfills per-track ownership behind the modal. */
    lazyLoadTrackOwnership?: (
      artistName: string,
      tracks: unknown[],
      card: unknown,
      albumName: unknown,
    ) => void;
    /**
     * stats-automations.js — opens the mirrored-playlist discovery modal.
     *
     * The explorer's Discover button calls it when it exists and falls back to
     * sending the user to the Sync page's mirrored tab when it does not, which
     * is exactly what the vanilla explorer did (it was already typeof-guarded
     * there).
     */
    discoverMirroredPlaylist?: (playlistId: number) => void | Promise<void>;
    openWatchlistHistoryModal?: () => void;
    openBlocklistModal?: (initialType: string) => void;
    /** the rest of the blocklist modal surface - lives in src/shell since the
     * aug 26 TS port; inline onclick handlers in its generated HTML use these. */
    closeBlocklistModal?: () => void;
    switchBlocklistTab?: (type: string) => void;
    onBlocklistSearchInput?: () => void;
    blockFromSearch?: (payloadEnc: string) => Promise<void>;
    unblockEntry?: (id: number) => Promise<void>;
    /** src/shell/sidebar-weather.ts: the weather line + particle scene (oct 6). */
    initSidebarWeather?: () => void;
    /** re-runnable weather boot, called from settings.js after a location/enabled change. */
    bootSidebarWeather?: () => Promise<void>;
    /** settings > advanced > developer: preview a sky in this tab only */
    getWeatherPreview?: () => { preset: string; date: string | null } | null;
    setWeatherPreview?: (preview: { preset: string; date: string | null } | null) => void;
    weatherPreviewPresets?: () => Array<{ key: string; label: string }>;
    /** ...and wiring its controls once the React System tab renders them */
    initWeatherPreviewSettings?: () => void;
    /** src/shell/oidc-signin.ts / oidc-only.ts: the OIDC boxes in Security & Access */
    initOidcAdminStatus?: () => void;
    refreshOidcOnlySettingsStatus?: () => Promise<void>;
    /** shared-helpers.js html escaper (also re-declared by downloads.js) */
    escapeHtml?: (text: unknown) => string;
    /** init.js - the active profile, or null before profiles load */
    getCurrentProfileContext?: () => ShellProfileContext | null;
    /** shared-helpers.js - refresh the sidebar service dots */
    fetchAndUpdateServiceStatus?: () => void;
    /** src/shell ports (aug 26): origin-history, watchlist-history (already
     * declared piecemeal below where react used them), my-accounts,
     * service-switch - inline onclick handlers in their generated markup */
    closeDownloadOriginsModal?: () => void;
    switchDownloadOriginTab?: (tab: string) => void;
    toggleOriginGroup?: (btn: HTMLElement) => void;
    toggleOriginEntry?: (id: number, on: boolean) => void;
    toggleAllOriginEntries?: (on: boolean) => void;
    deleteSelectedOriginEntries?: (singleId?: number) => Promise<void>;
    removeSelectedOriginEntries?: (singleId?: number) => Promise<void>;
    openMyAccountsModal?: () => void;
    /** clears vanilla's listenbrainz playlist caches after a connect/disconnect (init.js) */
    _invalidateListenBrainzCache?: () => void;
    closeMyAccountsModal?: () => void;
    connectMyAccount?: (serviceId: string) => void;
    saveMyAccountToken?: (serviceId: string) => Promise<void>;
    disconnectMyAccount?: (serviceId: string) => Promise<void>;
    openServiceSwitchModal?: (tab?: string) => void;
    closeServiceSwitchModal?: () => void;
    switchServiceSwitchTab?: (tab: string) => void;
    setActiveSource?: (kind: string, id: string) => Promise<void>;
    openServiceSwitchSettings?: (kind: string) => void;
    switchServiceKind?: (kind: string) => void;
    switchDownloadChain?: (kind: string) => void;
    closeWatchlistHistoryModal?: () => void;
    toggleWatchlistHistoryRun?: (runId: string, btn: HTMLElement) => Promise<void>;
    /** src/shell ports (aug 26, batch 3): library-globals, track-detail,
     * manual-library-match, server-activity */
    artistDetailBackLabels?: Record<string, string>;
    artistDetailLabelStack?: Array<
      { type: 'page'; pageId: string } | { type: 'artist'; name: string }
    >;
    navigateToArtistDetail?: (
      artistId: string | number,
      artistName: string,
      sourceOverride?: string | null,
      options?: { skipRouteChange?: boolean },
    ) => void;
    playLibraryTrack?: (
      track: Record<string, unknown>,
      albumTitle?: string,
      artistName?: string,
    ) => Promise<void>;
    clearArtistDetailPageState?: () => void;
    openTrackDetail?: (taskId: string) => Promise<void>;
    /** shell/quarantine-approve.ts: an approve that asks when the song has a file already */
    approveQuarantined?: typeof import('../../shell/quarantine-approve').approveQuarantined;
    closeTrackDetail?: () => void;
    _mlmClose?: () => void;
    _mlmSourceDebounce?: (q: string) => void;
    _mlmLibraryDebounce?: (q: string) => void;
    _mlmSelectSource?: (idx: number) => void;
    _mlmSelectLibrary?: (idx: number) => void;
    _mlmSaveMatch?: () => Promise<void>;
    _mlmDeleteMatch?: (id: number) => Promise<void>;
    ServerActivity?: {
      toggle: () => void;
      open: (tab?: string) => void;
      close: () => void;
      refresh: () => Promise<unknown>;
      _onSocket: (d: unknown) => void;
      _wantsLive: () => boolean;
      /** the open drawer hands each payload over, for the badge */
      _sawActivity?: (d: unknown) => void;
    };
    /** the help sheet (features/help/host.tsx); the ? button's shim in helper.js opens it */
    SoulSyncHelp?: {
      open: (view?: string, params?: Record<string, string>) => void;
      close: () => void;
      toggle: () => void;
      isOpen: () => boolean;
      openSearch: () => void;
    };
    /** docs.js: open a docs article on the Help & Docs page */
    navigateToDocsSection?: (id: string) => void;
    /** the React drawer (features/server-activity/host.tsx); the shell opens it */
    SoulSyncActivityDrawer?: {
      open: (tab?: string) => void;
      close: () => void;
      toggle: () => void;
      isOpen: () => boolean;
      wantsLive: () => boolean;
      push: (payload: unknown) => void;
    };
    /** the Activity drawer, running jobs and recent history (features/activity, #2769) */
    SoulSyncJobs?: {
      open: (tab?: string) => void;
      close: () => void;
      toggle: () => void;
      isOpen: () => boolean;
    };
    /** the bell's side of the Activity view (static/downloads.js): it hears every count */
    SoulSyncJobsBell?: {
      saw: (payload: { running?: number; active?: unknown[] }) => void;
    };
    SoulSyncActivitySocket?: {
      isConnected: () => boolean;
      subscribe: () => void;
      unsubscribe: () => void;
    };
    SoulSyncVideo?: {
      openDetail?: (args: { kind: string; id: number | string; source?: string }) => void;
      /** video-side.js videoPageAllowed: may this profile open a video page */
      pageAllowed?: (pageId: string) => boolean;
      /** video-side.js: the video page a top-level url (/video-search) opens, or null */
      pageOfPath?: (pathname: string) => string | null;
      /** video-side.js: onto the video side, then this page (the landing) */
      openPage?: (pageId: string, mode?: 'replace' | 'restore') => void;
    };
    /** video-download-view.js: the shared release-picker modal (manual search). */
    VideoDownload?: {
      manualSearch?: (opts: {
        title: string;
        scope: 'movie' | 'season' | 'episode' | 'series';
        season?: number | null;
        episode?: number | null;
        year?: number | string | null;
        poster?: string | null;
        /** the title's id for the grab: a tmdb id with mediaSource 'tmdb' */
        mediaId?: number | string | null;
        mediaSource?: string | null;
        tmdbId?: number | string | null;
        /** a show's seasons: the modal then offers whole series, a season or an episode (#2233) */
        seasons?: Array<{
          season: number;
          title?: string | null;
          total?: number;
          have?: number;
          episodes?: Array<{ episode: number; title?: string | null; have?: boolean }>;
        }>;
      }) => void;
    };
    /** video-poster-modal.js: the poster manager (search, then pick art). */
    VideoPoster?: { openSearch?: () => void };
    /** page-ready.js: runs it once every script of the page is here */
    whenPageReady?: (start: () => void) => void;
    /** early-data.js: the page's first calls. startLater: the manager's part of them */
    SoulSyncEarlyData?: { startLater: () => void };
    /** page-ready.js: the manager's scripts, which wait while the page opens on the player */
    SoulSyncManagerScripts?: {
      held: () => boolean;
      now: () => Promise<void>;
      here: () => Promise<void>;
      before: (start: () => void) => void;
    };
    /** on-demand.js: a side's own scripts, which come after the first page */
    SoulSyncSides?: { here: (side: 'video') => boolean; ready: (side: 'video') => Promise<void> };
    /** video-overlay-editor.js / video-collection-editor.js: the two studios. */
    VideoOverlayEditor?: { open?: () => void; openSettings?: () => void };
    VideoCollectionEditor?: { open?: () => void };
    /** video-worker-orbs.js: re-anchor to the video dashboard's orb stage. */
    videoWorkerOrbs?: { refresh: () => void; onStatus: (id: string, data: unknown) => void };
    /** video-enrichment.js: fill the worker buttons now, not at the next push. */
    videoEnrichmentPrime?: () => void;
    /** video-side.js: the calendar on a day, optionally with an episode open. */
    videoOpenCalendar?: (opts?: { date?: string; ep?: number | string }) => void;
    /** #2128: the video Library's recycle bin button (video-side.js) */
    videoOpenRecycleBin?: () => void;
    /** video-side.js: flip the shell chrome music <-> video (does NOT navigate). */
    _switchAppSide?: (side: 'music' | 'video', opts?: { force?: boolean }) => void;
    /** unified downloads page: true while any video download is active.
     *  video-wishlist.js's badge poll reads it (typeof-guarded). */
    _vdpgAnyActive?: () => boolean;
    SoulSyncIssueDomain?: IssueDomainBridge;
    SoulSyncWorkflowActions?: {
      openDownloadMissingAlbum: (input: DownloadMissingAlbumWorkflowInput) => void | Promise<void>;
      openAddToWishlistAlbum: (input: WishlistAlbumWorkflowInput) => void | Promise<void>;
      notify?: (message: string, type?: string) => void;
    };
    /** init.js — the performance switches' appliers, the exact functions the
     *  Settings checkboxes call (body classes + canvas loops + localStorage).
     *  The dashboard's quick-settings strip reuses them so both surfaces stay
     *  in perfect agreement. Max performance overrides Reduce effects. */
    applyReduceEffects?: (enabled: boolean) => void;
    applyMaxPerformance?: (enabled: boolean) => void;
    /** init.js:43 — recomputes the --accent[-light|-neon]-rgb custom
     *  properties app-wide and persists the per-device localStorage copy. */
    applyAccentColor?: (hex: string) => void;
    /** init.js:104/126 — the other two per-device appearance switches
     *  (canvas particles / header worker orbs), same applier contract. */
    applyParticlesSetting?: (enabled: boolean) => void;
    applyWorkerOrbsSetting?: (enabled: boolean) => void;
    /** init.js:3256 — THE cross-page navigation entry: permission guard,
     *  sidebar chrome (setActivePageChrome), currentPage bookkeeping, then
     *  the router. React components navigating BETWEEN pages must call
     *  this, not the raw SoulSyncWebRouter bridge below — the bridge moves
     *  the URL but leaves the sidebar marking the old page. */
    navigateToPage?: (
      pageId: string,
      options?: Record<string, unknown>,
    ) => boolean | Promise<boolean> | void;
    SoulSyncWebRouter?: {
      routeManifest: ShellRouteDefinition[];
      getCurrentPath: () => string;
      /** where the React router is, which can differ from the address bar
       *  while the video side shows one of its own pages */
      getRouterPath: () => string;
      resolvePageId: (pathname: string) => ShellPageId | null;
      navigateToPage: (
        pageId: ShellPageId,
        options?: {
          replace?: boolean;
          /** query params appended to the manifest path (e.g. ?media=video). */
          query?: Record<string, string | number | boolean | null | undefined>;
          artistId?: string | number;
          artistSource?: string | null;
          artistName?: string;
          focusAlbumId?: string | number;
          labelId?: string | number;
          labelName?: string;
        },
      ) => Promise<boolean>;
      /**
       * Navigate to a full in-app href, query string included.
       *
       * `navigateToPage` addresses a page by id and cannot carry search params,
       * so a plain `<a href="/library?artist=7">` — which is what a search
       * result card is — had no way in and fell through to the browser as a
       * full document load (iss29-B03).
       */
      navigateToHref: (href: string, options?: { replace?: boolean }) => Promise<boolean>;
    };
    SoulSyncWebShellBridge?: {
      getCurrentProfileContext: () => ShellProfileContext | null;
      /** search makes it media-aware: /wishlist?media=tv asks for video-wishlist. */
      isPageAllowed: (pageId: ShellPageId, search?: string) => boolean;
      /** a music page, help, or a video page when they land on the video side */
      getProfileHomePage: () => ShellPageId | VideoPageId;
      resolveLegacyPath: (pathname: string) => ShellPageId | null;
      setActivePageChrome: (pageId: ShellPageId) => void;
      activateLegacyPath: (pathname: string) => void;
      navigateToArtistDetail: (
        artistId: string | number,
        artistName: string,
        sourceOverride?: string | null,
        options?: {
          skipRouteChange?: boolean;
        },
      ) => void;
      navigateToLabelDetail: (
        labelId: string,
        labelName: string,
        options?: {
          skipRouteChange?: boolean;
        },
      ) => void;
      cancelSimilarArtistsLoad: () => void;
      showReactHost: (pageId: ShellPageId) => void;
      playLibraryTrack: (
        track: {
          id?: string | number | null;
          lib2_track_id?: string | number | null;
          legacy_track_id?: string | number | null;
          server_track_id?: string | number | null;
          title: string;
          file_path: string;
          bitrate?: string | number | null;
          artist_id?: string | number | null;
          /**
           * iss29-B08: the LIB2 artist id, when the track came from Library V2.
           * `artist_id` above is a legacy id and is correctly null for a
           * V2-native track — which left the player's "Go to artist" button
           * permanently disabled during V2 playback, because nothing routed to
           * `/library?artist=`.
           */
          lib2_artist_id?: string | number | null;
          album_id?: string | number | null;
          _stats_image?: string | null;
          /** Play this exact file: skip the title+artist re-resolve. */
          exact_path?: boolean;
        },
        albumTitle: string,
        artistName: string,
      ) => void | Promise<void>;
      startStream: (searchResult: Record<string, unknown>) => void | Promise<void>;
      showLoadingOverlay: (message?: string) => void;
      hideLoadingOverlay: () => void;
    };
    /**
     * Tools page — modals that stay VANILLA and are opened, not reimplemented.
     *
     * Each one is either self-contained in its own file, shared with another
     * page, or backed by markup that lives outside #tools-page:
     *
     * - openToolHelpModal reads TOOL_HELP_CONTENT and drives #tool-help-modal,
     *   which sits outside the tools region in index.html
     * - openDiscoveryPoolModal is in stats-automations.js and is also opened
     *   from the sync page's per-playlist menu. Its Wing It twin
     *   (openWingItPoolModal) is sync-page-only but lives in the same file and
     *   shares the whole fix/rematch flow, so it is adopted the same way — the
     *   React sync tab OPENS both; the flip must not delete either.
     * - openManualLibraryMatchTool is a self-contained file also opened from
     *   the sync-history markup, so it cannot move with this page
     * - openConfigExportModal is a self-contained IIFE covering BOTH sides
     *   (music config + video settings)
     * - openMetadataCacheModal drives #mcache-browse-modal, also outside the
     *   tools region
     * - openCacheHealthModal is in enrichment.js and is opened from the repair
     *   findings dashboard as well as the Metadata Cache card
     */
    openToolHelpModal?: (toolId: string) => void;
    openDiscoveryPoolModal?: (playlistId?: string | null) => void;
    openWingItPoolModal?: (playlistId?: string | null) => void;
    openManualLibraryMatchTool?: (prefill?: string) => void;
    openConfigExportModal?: () => void;
    openMetadataCacheModal?: () => void;
    openCacheHealthModal?: () => void;
    openBlacklistModal?: () => void;
    /**
     * Dashboard header seams, all owned by vanilla and INVOKED:
     * - openEnrichmentManager (enrichment-manager.js) — the Manage Workers
     *   modal, self-contained with markup outside the dashboard region
     * - openRepairModal (enrichment.js) — the repair orb's click: navigate to
     *   tools + scroll to the maintenance hero (kept through the tools flip
     *   exactly for this)
     * - isJiosaavnExperimentalEnabled (shared-helpers.js) — the JioSaavn orb's
     *   initial visibility; live toggles arrive via ss:jiosaavn-experimental
     * - openWishlistFromHero (init.js) — the wishlist hero button's
     *   fast/slow-path behaviour; reads activeDownloadProcesses /
     *   WishlistModalState / rehydrateModal, all script-scoped `let`s no
     *   module can reach
     */
    openEnrichmentManager?: () => void;
    openRepairModal?: () => void;
    isJiosaavnExperimentalEnabled?: () => boolean;
    openWishlistFromHero?: () => void | Promise<void>;
    /**
     * P5 seams:
     * - testDashboardConnection (settings.js) — the service cards' Test
     *   buttons: overlay + POST + toast + status refresh, all vanilla
     * - getActiveMetadataSource (core.js) — _lastStatusPayload's source with
     *   the 'spotify' fallback; the metadata Test button's pre-payload target
     * - switchSettingsTab (settings.js) — the chips' click-to-configure path
     * - isBandcampExperimentalEnabled (shared-helpers.js) — chip filtering
     * - _openRateModal (api-monitor.js) — the equalizer bars' detail modal;
     *   appends to document.body and reads its own _rateMonitorState
     * - _reduceEffectsActive/_maxPerfActive (init.js) — the performance
     *   switches that suppress the equalizer's ember particles
     */
    testDashboardConnection?: (service: string) => void | Promise<void>;
    getActiveMetadataSource?: () => string;
    switchSettingsTab?: (tab: string) => void;
    whenSettingsShow?: (run: () => void) => void;
    isBandcampExperimentalEnabled?: () => boolean;
    _openRateModal?: (serviceKey: string) => void;
    _reduceEffectsActive?: boolean;
    _maxPerfActive?: boolean;
    /** core.js's mirror of its script-scoped `socketConnected` — the React
     *  fallback pollers apply the same skip-while-socket-pushes gate the
     *  vanilla poller twins do. Kept in lockstep at every write site. */
    _socketConnected?: boolean;
    /**
     * P7 seams:
     * - openAutoSyncScheduleModal (AutoSyncHost) - the dashboard manager
     * - openSyncDetailModal (pages-extra.js) — a sync card's detail modal;
     *   appends to document.body
     * - showLoginScreen / showLaunchPinScreen (init.js) — the unlock screens a
     *   lapsed session surfaces from the sync-history 401 path
     * - checkForActiveProcesses (sync-spotify.js) — rehydrates the download
     *   bubble registries from /api/active-processes
     * - updateDashboardDownloads (wishlist-tools.js) — renders the Active
     *   Downloads ADOPTED REGION from the four script-scoped bubble
     *   registries; React provides only the shell
     */
    /**
     * worker-orbs.js — the canvas orb layer. Published unconditionally at
     * script load; setPage('dashboard') lazily re-anchors against the
     * React-rendered header (the page component re-pings it post-mount).
     */
    workerOrbs?: {
      setPage: (pageId: string) => void;
      onStatus: (id: string, data: unknown) => void;
    };
    openAutoSyncScheduleModal?: () => void | Promise<void>;
    openSyncDetailModal?: (entryId: number) => void | Promise<void>;
    showLoginScreen?: () => void;
    showLaunchPinScreen?: () => void;
    checkForActiveProcesses?: () => Promise<void>;
    updateDashboardDownloads?: () => void;
  }
}

export {};
