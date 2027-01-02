import { t as i18nT } from '@/i18n';

/**
 * The names the app itself gives its automations, in the reader's language.
 *
 * The engine seeds its built-in automations (core/automation_engine.py
 * SYSTEM_AUTOMATIONS) and the repair jobs seed theirs ([System] <job>) with
 * English names stored in the DB row. The row's name is the user's afterwards —
 * they can rename it — so the stored text stays as it is and this table only
 * maps the shipped default to a key: a renamed row matches nothing here and
 * is shown exactly as typed. The mapping lives on the client because the
 * legacy automation builder reads the same /api/automations rows and would
 * save a translated name back into the DB.
 */
export const SYSTEM_AUTOMATION_NAMES: Record<string, string> = {
  get 'Auto-Backup Database'() {
    return i18nT('automations.names.autoBackupDatabase', {
      defaultValue: 'Auto-Backup Database',
    });
  },
  get 'Auto-Clean Old YouTube Episodes'() {
    return i18nT('automations.names.autoCleanOldYouTubeEpisodes', {
      defaultValue: 'Auto-Clean Old YouTube Episodes',
    });
  },
  get 'Auto-Clean Up Games Wishlist'() {
    return i18nT('automations.names.autoCleanUpGamesWishlist', {
      defaultValue: 'Auto-Clean Up Games Wishlist',
    });
  },
  get 'Auto-Deep Scan Library'() {
    return i18nT('automations.names.autoDeepScanLibrary', {
      defaultValue: 'Auto-Deep Scan Library',
    });
  },
  get 'Auto-Deep Scan Movie Library'() {
    return i18nT('automations.names.autoDeepScanMovieLibrary', {
      defaultValue: 'Auto-Deep Scan Movie Library',
    });
  },
  get 'Auto-Deep Scan TV Library'() {
    return i18nT('automations.names.autoDeepScanTVLibrary', {
      defaultValue: 'Auto-Deep Scan TV Library',
    });
  },
  get 'Auto-Process Audiobook Wishlist'() {
    return i18nT('automations.names.autoProcessAudiobookWishlist', {
      defaultValue: 'Auto-Process Audiobook Wishlist',
    });
  },
  get 'Auto-Process Episode Wishlist'() {
    return i18nT('automations.names.autoProcessEpisodeWishlist', {
      defaultValue: 'Auto-Process Episode Wishlist',
    });
  },
  get 'Auto-Process Games Wishlist'() {
    return i18nT('automations.names.autoProcessGamesWishlist', {
      defaultValue: 'Auto-Process Games Wishlist',
    });
  },
  get 'Auto-Process Movie Wishlist'() {
    return i18nT('automations.names.autoProcessMovieWishlist', {
      defaultValue: 'Auto-Process Movie Wishlist',
    });
  },
  get 'Auto-Process Wishlist'() {
    return i18nT('automations.names.autoProcessWishlist', {
      defaultValue: 'Auto-Process Wishlist',
    });
  },
  get 'Auto-Process YouTube Wishlist'() {
    return i18nT('automations.names.autoProcessYouTubeWishlist', {
      defaultValue: 'Auto-Process YouTube Wishlist',
    });
  },
  get 'Auto-Scan After Downloads'() {
    return i18nT('automations.names.autoScanAfterDownloads', {
      defaultValue: 'Auto-Scan After Downloads',
    });
  },
  get 'Auto-Scan Audiobook Authors'() {
    return i18nT('automations.names.autoScanAudiobookAuthors', {
      defaultValue: 'Auto-Scan Audiobook Authors',
    });
  },
  get 'Auto-Scan Audiobook Library'() {
    return i18nT('automations.names.autoScanAudiobookLibrary', {
      defaultValue: 'Auto-Scan Audiobook Library',
    });
  },
  get 'Auto-Scan Games Watchlist'() {
    return i18nT('automations.names.autoScanGamesWatchlist', {
      defaultValue: 'Auto-Scan Games Watchlist',
    });
  },
  get 'Auto-Scan Podcasts'() {
    return i18nT('automations.names.autoScanPodcasts', {
      defaultValue: 'Auto-Scan Podcasts',
    });
  },
  get 'Auto-Scan Video After Downloads'() {
    return i18nT('automations.names.autoScanVideoAfterDownloads', {
      defaultValue: 'Auto-Scan Video After Downloads',
    });
  },
  get 'Auto-Scan Watchlist'() {
    return i18nT('automations.names.autoScanWatchlist', {
      defaultValue: 'Auto-Scan Watchlist',
    });
  },
  get 'Auto-Scan Watchlist Channels'() {
    return i18nT('automations.names.autoScanWatchlistChannels', {
      defaultValue: 'Auto-Scan Watchlist Channels',
    });
  },
  get 'Auto-Scan Watchlist People'() {
    return i18nT('automations.names.autoScanWatchlistPeople', {
      defaultValue: 'Auto-Scan Watchlist People',
    });
  },
  get 'Auto-Scan Watchlist Playlists'() {
    return i18nT('automations.names.autoScanWatchlistPlaylists', {
      defaultValue: 'Auto-Scan Watchlist Playlists',
    });
  },
  get 'Auto-Scan Watchlist Studios'() {
    return i18nT('automations.names.autoScanWatchlistStudios', {
      defaultValue: 'Auto-Scan Watchlist Studios',
    });
  },
  get 'Auto-Sync Playlists After Database Update'() {
    return i18nT('automations.names.autoSyncPlaylistsAfterDatabaseUpdate', {
      defaultValue: 'Auto-Sync Playlists After Database Update',
    });
  },
  get 'Auto-Update Database (Hourly)'() {
    return i18nT('automations.names.autoUpdateDatabaseHourly', {
      defaultValue: 'Auto-Update Database (Hourly)',
    });
  },
  get 'Auto-Update Database After Scan'() {
    return i18nT('automations.names.autoUpdateDatabaseAfterScan', {
      defaultValue: 'Auto-Update Database After Scan',
    });
  },
  get 'Auto-Update Overlays'() {
    return i18nT('automations.names.autoUpdateOverlays', {
      defaultValue: 'Auto-Update Overlays',
    });
  },
  get 'Auto-Update Video Database (Hourly)'() {
    return i18nT('automations.names.autoUpdateVideoDatabaseHourly', {
      defaultValue: 'Auto-Update Video Database (Hourly)',
    });
  },
  get 'Auto-Update Video Database After Scan'() {
    return i18nT('automations.names.autoUpdateVideoDatabaseAfterScan', {
      defaultValue: 'Auto-Update Video Database After Scan',
    });
  },
  get 'Auto-Wishlist Episodes Airing Today'() {
    return i18nT('automations.names.autoWishlistEpisodesAiringToday', {
      defaultValue: 'Auto-Wishlist Episodes Airing Today',
    });
  },
  get 'Backup Game Saves'() {
    return i18nT('automations.names.backupGameSaves', {
      defaultValue: 'Backup Game Saves',
    });
  },
  get 'Check Deezer Sign-in'() {
    return i18nT('automations.names.checkDeezerSignIn', {
      defaultValue: 'Check Deezer Sign-in',
    });
  },
  get 'Clean Completed Downloads'() {
    return i18nT('automations.names.cleanCompletedDownloads', {
      defaultValue: 'Clean Completed Downloads',
    });
  },
  get 'Clean Search History'() {
    return i18nT('automations.names.cleanSearchHistory', {
      defaultValue: 'Clean Search History',
    });
  },
  get 'Clean Up Game Downloads'() {
    return i18nT('automations.names.cleanUpGameDownloads', {
      defaultValue: 'Clean Up Game Downloads',
    });
  },
  get 'Clean Up Plex Images'() {
    return i18nT('automations.names.cleanUpPlexImages', {
      defaultValue: 'Clean Up Plex Images',
    });
  },
  get 'Empty Audiobook Recycle Bin'() {
    return i18nT('automations.names.emptyAudiobookRecycleBin', {
      defaultValue: 'Empty Audiobook Recycle Bin',
    });
  },
  get 'Empty Recycle Bin'() {
    return i18nT('automations.names.emptyRecycleBin', {
      defaultValue: 'Empty Recycle Bin',
    });
  },
  get 'Full Cleanup'() {
    return i18nT('automations.names.fullCleanup', {
      defaultValue: 'Full Cleanup',
    });
  },
  get 'Games Library Health Audit'() {
    return i18nT('automations.names.gamesLibraryHealthAudit', {
      defaultValue: 'Games Library Health Audit',
    });
  },
  get 'Games Seeding Sweep'() {
    return i18nT('automations.names.gamesSeedingSweep', {
      defaultValue: 'Games Seeding Sweep',
    });
  },
  get 'Last.fm Listening Sync'() {
    return i18nT('automations.names.lastFmListeningSync', {
      defaultValue: 'Last.fm Listening Sync',
    });
  },
  get 'ListenBrainz Listening Sync'() {
    return i18nT('automations.names.listenbrainzListeningSync', {
      defaultValue: 'ListenBrainz Listening Sync',
    });
  },
  get 'Player Notifications'() {
    return i18nT('automations.names.playerNotifications', {
      defaultValue: 'Player Notifications',
    });
  },
  get 'RSS Sync (Instant Grabs)'() {
    return i18nT('automations.names.rssSyncInstantGrabs', {
      defaultValue: 'RSS Sync (Instant Grabs)',
    });
  },
  get 'Refresh Airing TV Schedules'() {
    return i18nT('automations.names.refreshAiringTVSchedules', {
      defaultValue: 'Refresh Airing TV Schedules',
    });
  },
  get 'Refresh Beatport Cache'() {
    return i18nT('automations.names.refreshBeatportCache', {
      defaultValue: 'Refresh Beatport Cache',
    });
  },
  get 'Refresh Fresh Releases'() {
    return i18nT('automations.names.refreshFreshReleases', {
      defaultValue: 'Refresh Fresh Releases',
    });
  },
  get 'Refresh MetaSync Charts'() {
    return i18nT('automations.names.refreshMetaSyncCharts', {
      defaultValue: 'Refresh MetaSync Charts',
    });
  },
  get 'Refresh Mirrored Playlists'() {
    return i18nT('automations.names.refreshMirroredPlaylists', {
      defaultValue: 'Refresh Mirrored Playlists',
    });
  },
  get 'Refresh Stale Metadata'() {
    return i18nT('automations.names.refreshStaleMetadata', {
      defaultValue: 'Refresh Stale Metadata',
    });
  },
  get 'Renew Smart Playlists'() {
    return i18nT('automations.names.renewSmartPlaylists', {
      defaultValue: 'Renew Smart Playlists',
    });
  },
  get 'Seeding Sweep'() {
    return i18nT('automations.names.seedingSweep', {
      defaultValue: 'Seeding Sweep',
    });
  },
  get 'Sync Collections'() {
    return i18nT('automations.names.syncCollections', {
      defaultValue: 'Sync Collections',
    });
  },
  get 'Sync Import Lists'() {
    return i18nT('automations.names.syncImportLists', {
      defaultValue: 'Sync Import Lists',
    });
  },
  get 'Weekly Cleanup'() {
    return i18nT('automations.names.weeklyCleanup', {
      defaultValue: 'Weekly Cleanup',
    });
  },
};

/** The repair-job seeded rows ("[System] <job display name>") read their name from the
 * tools catalog, which already carries every job's display name. */
export const REPAIR_JOB_AUTOMATION_NAMES: Record<string, string> = {
  get 'AcoustID Scanner'() {
    return i18nT('tools.server.jobs.acoustidScanner.name', {
      defaultValue: 'AcoustID Scanner',
    });
  },
  get 'Album Catalogue Backfill'() {
    return i18nT('tools.server.jobs.albumCatalogueBackfill.name', {
      defaultValue: 'Album Catalogue Backfill',
    });
  },
  get 'Album Completeness'() {
    return i18nT('tools.server.jobs.albumCompleteness.name', {
      defaultValue: 'Album Completeness',
    });
  },
  get 'Album Edition Review'() {
    return i18nT('tools.server.jobs.albumEditionReview.name', {
      defaultValue: 'Album Edition Review',
    });
  },
  get 'Album Release Year Alignment'() {
    return i18nT('tools.server.jobs.albumReleaseYearRepair.name', {
      defaultValue: 'Album Release Year Alignment',
    });
  },
  get 'Album Tag Consistency'() {
    return i18nT('tools.server.jobs.albumTagConsistency.name', {
      defaultValue: 'Album Tag Consistency',
    });
  },
  get 'Artist Merge Review'() {
    return i18nT('tools.server.jobs.artistMergeReview.name', {
      defaultValue: 'Artist Merge Review',
    });
  },
  get 'Artist NFO Backfill'() {
    return i18nT('tools.server.jobs.artistNfoBackfill.name', {
      defaultValue: 'Artist NFO Backfill',
    });
  },
  get 'BPM Backfill'() {
    return i18nT('tools.server.jobs.bpmBackfill.name', {
      defaultValue: 'BPM Backfill',
    });
  },
  get 'Cache Maintenance'() {
    return i18nT('tools.server.jobs.cacheEvictor.name', {
      defaultValue: 'Cache Maintenance',
    });
  },
  get 'Comma Artist Splitter'() {
    return i18nT('tools.server.jobs.commaArtistSplitter.name', {
      defaultValue: 'Comma Artist Splitter',
    });
  },
  get 'Compilation Songs to Original Albums'() {
    return i18nT('tools.server.jobs.compilationOrigins.name', {
      defaultValue: 'Compilation Songs to Original Albums',
    });
  },
  get 'Corrupt File Detector'() {
    return i18nT('tools.server.jobs.audioCorruptionDetector.name', {
      defaultValue: 'Corrupt File Detector',
    });
  },
  get 'Cover Art Filler'() {
    return i18nT('tools.server.jobs.missingCoverArt.name', {
      defaultValue: 'Cover Art Filler',
    });
  },
  get 'Dead File Cleaner'() {
    return i18nT('tools.server.jobs.deadFileCleaner.name', {
      defaultValue: 'Dead File Cleaner',
    });
  },
  get 'Discography Refresh'() {
    return i18nT('tools.server.jobs.monitoredDiscographyRefresh.name', {
      defaultValue: 'Discography Refresh',
    });
  },
  get 'Duplicate Detector'() {
    return i18nT('tools.server.jobs.nativeDuplicateDetector.name', {
      defaultValue: 'Duplicate Detector',
    });
  },
  get 'Empty Folder Cleaner'() {
    return i18nT('tools.server.jobs.emptyFolderCleaner.name', {
      defaultValue: 'Empty Folder Cleaner',
    });
  },
  get 'Expired Download Cleaner'() {
    return i18nT('tools.server.jobs.expiredDownloadCleaner.name', {
      defaultValue: 'Expired Download Cleaner',
    });
  },
  get 'Fake Lossless Detector'() {
    return i18nT('tools.server.jobs.fakeLosslessDetector.name', {
      defaultValue: 'Fake Lossless Detector',
    });
  },
  get 'Fix Unknown Artists'() {
    return i18nT('tools.server.jobs.unknownArtistFixer.name', {
      defaultValue: 'Fix Unknown Artists',
    });
  },
  get 'Genre Enrichment'() {
    return i18nT('tools.server.jobs.genreEnrichment.name', {
      defaultValue: 'Genre Enrichment',
    });
  },
  get 'Genre Tag Cleanup'() {
    return i18nT('tools.server.jobs.genreCleanup.name', {
      defaultValue: 'Genre Tag Cleanup',
    });
  },
  get 'Library Re-tag'() {
    return i18nT('tools.server.jobs.libraryRetag.name', {
      defaultValue: 'Library Re-tag',
    });
  },
  get 'Library Reorganize'() {
    return i18nT('tools.server.jobs.libraryReorganize.name', {
      defaultValue: 'Library Reorganize',
    });
  },
  get 'Live/Commentary Cleaner'() {
    return i18nT('tools.server.jobs.liveCommentaryCleaner.name', {
      defaultValue: 'Live/Commentary Cleaner',
    });
  },
  get 'Lossy Converter'() {
    return i18nT('tools.server.jobs.lossyConverter.name', {
      defaultValue: 'Lossy Converter',
    });
  },
  get 'Lyrics Filler'() {
    return i18nT('tools.server.jobs.missingLyrics.name', {
      defaultValue: 'Lyrics Filler',
    });
  },
  get 'MBID Mismatch Detector'() {
    return i18nT('tools.server.jobs.mbidMismatchDetector.name', {
      defaultValue: 'MBID Mismatch Detector',
    });
  },
  get 'Metadata Check'() {
    return i18nT('tools.server.jobs.metadataIntegrity.name', {
      defaultValue: 'Metadata Check',
    });
  },
  get 'Metadata Gap Filler'() {
    return i18nT('tools.server.jobs.metadataGapFiller.name', {
      defaultValue: 'Metadata Gap Filler',
    });
  },
  get 'Misfiled Song Repair'() {
    return i18nT('tools.server.jobs.misfiledSongRepair.name', {
      defaultValue: 'Misfiled Song Repair',
    });
  },
  get 'Native Artist Enrichment'() {
    return i18nT('tools.server.jobs.nativeEnrichmentSweep.name', {
      defaultValue: 'Native Artist Enrichment',
    });
  },
  get 'One Genre per Album'() {
    return i18nT('tools.server.jobs.oneGenre.name', {
      defaultValue: 'One Genre per Album',
    });
  },
  get 'Orphan File Detector'() {
    return i18nT('tools.server.jobs.orphanFileDetector.name', {
      defaultValue: 'Orphan File Detector',
    });
  },
  get 'Preview Clip Cleanup'() {
    return i18nT('tools.server.jobs.shortPreviewTrack.name', {
      defaultValue: 'Preview Clip Cleanup',
    });
  },
  get 'Provider ID Check'() {
    return i18nT('tools.server.jobs.providerIdCheck.name', {
      defaultValue: 'Provider ID Check',
    });
  },
  get 'Quality Info Backfill'() {
    return i18nT('tools.server.jobs.qualityInfoBackfill.name', {
      defaultValue: 'Quality Info Backfill',
    });
  },
  get 'Quality Profile Audit'() {
    return i18nT('tools.server.jobs.qualityProfileAudit.name', {
      defaultValue: 'Quality Profile Audit',
    });
  },
  get 'ReplayGain Filler'() {
    return i18nT('tools.server.jobs.replaygainFiller.name', {
      defaultValue: 'ReplayGain Filler',
    });
  },
  get 'Skip-Audit Cleanup'() {
    return i18nT('tools.server.jobs.skipAuditCleanup.name', {
      defaultValue: 'Skip-Audit Cleanup',
    });
  },
  get 'Stale Index Paths'() {
    return i18nT('tools.server.jobs.pathDriftReconcile.name', {
      defaultValue: 'Stale Index Paths',
    });
  },
  get 'Suspect Album Tags'() {
    return i18nT('tools.server.jobs.suspectAlbumTagDetector.name', {
      defaultValue: 'Suspect Album Tags',
    });
  },
  get 'Track Number Repair'() {
    return i18nT('tools.server.jobs.trackNumberRepair.name', {
      defaultValue: 'Track Number Repair',
    });
  },
  get 'Untagged Downloads'() {
    return i18nT('tools.server.jobs.untaggedDownloads.name', {
      defaultValue: 'Untagged Downloads',
    });
  },
  get 'Use File Tags'() {
    return i18nT('tools.server.jobs.useFileTags.name', {
      defaultValue: 'Use File Tags',
    });
  },
  get 'Watchlist & Wishlist Reconcile'() {
    return i18nT('tools.server.jobs.monitoringListReconcile.name', {
      defaultValue: 'Watchlist & Wishlist Reconcile',
    });
  },
  get 'Zero-Length AAC Fixer'() {
    return i18nT('tools.server.jobs.streamedAacRepair.name', {
      defaultValue: 'Zero-Length AAC Fixer',
    });
  },
};

/** A built-in automation's default name in the current language, or the name as
 * stored (a renamed row, a playlist's Auto-Sync name, any user-built one). */
export function automationName(name: string | null | undefined): string {
  const raw = String(name ?? '');
  return SYSTEM_AUTOMATION_NAMES[raw] ?? REPAIR_JOB_AUTOMATION_NAMES[raw] ?? raw;
}

/** The groups the app files its own rows under (the Sync page's Auto-Sync
 * schedules). A renamed group matches nothing here and prints as typed. */
export const AUTOMATION_GROUP_NAMES: Record<string, string> = {
  get 'Playlist Auto-Sync'() {
    return i18nT('automations.groups.playlistAutoSync', {
      defaultValue: 'Playlist Auto-Sync',
    });
  },
};

/** A group's name as the page shows it: the shipped group name in the reader's
 * language, or the stored name (a group the user made or renamed). */
export function automationGroupName(name: string | null | undefined): string {
  const raw = String(name ?? '');
  return AUTOMATION_GROUP_NAMES[raw] ?? raw;
}
