import { t as i18nT } from '@/i18n';

/**
 * What each pill is for, in one short line under the pills (the maintainer's
 * call on the hero sentences: a plain description, not the settings read
 * back). Keyed `tab/view`, or `tab/view/kind` where a pill's kinds differ
 * (Library). What needs a look is said on the row or card it is about, not
 * here. A tab with one view (People, Appearance) has no line: its
 * subtitle already says what it is for. A pill's line never repeats its
 * tab's subtitle (about.test.ts holds both).
 */

export const ABOUT: Record<string, string> = {
  get 'connections/services'() {
    return i18nT('settings.common.about.connectionsServices', {
      defaultValue: 'Pick the metadata source, and test each connection.',
    });
  },
  get 'connections/metasync'() {
    return i18nT('settings.common.about.connectionsMetasync', {
      defaultValue: 'Connect to MetaSync and join a pool to share metadata.',
    });
  },
  get 'connections/games'() {
    return i18nT('settings.common.about.connectionsGames', {
      defaultValue: 'Connect game catalog credentials, box art and relay servers.',
    });
  },
  get 'connections/giveback'() {
    return i18nT('settings.common.about.connectionsGiveback', {
      defaultValue: 'Send what SoulSync identified back to MusicBrainz and AcoustID.',
    });
  },
  get 'connections/notifications'() {
    return i18nT('settings.common.about.connectionsNotifications', {
      defaultValue: 'Where SoulSync sends a message when something happens.',
    });
  },

  get 'downloads/sources'() {
    return i18nT('settings.common.about.downloadsSources', {
      defaultValue: 'Connect each one, tune its settings, and test them all.',
    });
  },
  get 'downloads/clients'() {
    return i18nT('settings.common.about.downloadsClients', {
      defaultValue: 'Set up torrent and usenet clients once, then share them.',
    });
  },
  get 'downloads/indexers'() {
    return i18nT('settings.common.about.downloadsIndexers', {
      defaultValue: 'Connect your indexer hub, pick trackers by name, and pace searches.',
    });
  },
  get 'downloads/libraries'() {
    return i18nT('settings.common.about.downloadsLibraries', {
      defaultValue: 'See every library setup and override clients, indexers, categories and paths.',
    });
  },
  get 'downloads/policies'() {
    return i18nT('settings.common.about.downloadsPolicies', {
      defaultValue: 'Rules for retries, stalls, seeding goals and cleanup after import.',
    });
  },
  get 'downloads/games'() {
    return i18nT('settings.common.about.downloadsGames', {
      defaultValue: 'Set game region priority, cartridge set unpacking and upgrades.',
    });
  },
  get 'downloads/filtering'() {
    return i18nT('settings.common.about.downloadsFiltering', {
      defaultValue: 'Explicit versions, size limits, a preferred version and genres.',
    });
  },

  get 'quality/music'() {
    return i18nT('settings.common.about.qualityMusic', {
      defaultValue: 'Which music formats SoulSync takes, and when it upgrades.',
    });
  },
  get 'quality/audiobooks'() {
    return i18nT('settings.common.about.qualityAudiobooks', {
      defaultValue: 'Which audiobook formats and bitrates SoulSync takes.',
    });
  },
  get 'quality/video'() {
    return i18nT('settings.common.about.qualityVideo', {
      defaultValue: 'Which movie and TV qualities SoulSync grabs and upgrades to.',
    });
  },
  get 'quality/youtube'() {
    return i18nT('settings.common.about.qualityYoutube', {
      defaultValue: 'How videos from followed YouTube channels are downloaded.',
    });
  },
  get 'quality/games'() {
    return i18nT('settings.common.about.qualityGames', {
      defaultValue: 'Control live play sessions, latency reduction and stream limits.',
    });
  },

  get 'library/folders/music'() {
    return i18nT('settings.common.about.libraryFoldersMusic', {
      defaultValue: 'Where music downloads land and where your library lives.',
    });
  },
  get 'library/folders/audiobooks'() {
    return i18nT('settings.common.about.libraryFoldersAudiobooks', {
      defaultValue: 'Where finished audiobooks go, and the other folders SoulSync reads.',
    });
  },
  get 'library/folders/podcasts'() {
    return i18nT('settings.common.about.libraryFoldersPodcasts', {
      defaultValue: 'The folder podcast episodes are saved in.',
    });
  },
  get 'library/folders/video'() {
    return i18nT('settings.common.about.libraryFoldersVideo', {
      defaultValue: 'Where video downloads land and where movies and shows live.',
    });
  },
  get 'library/folders/games'() {
    return i18nT('settings.common.about.libraryFoldersGames', {
      defaultValue: 'Where game roms, bios files, cores and saves sit.',
    });
  },
  get 'library/naming/music'() {
    return i18nT('settings.common.about.libraryNamingMusic', {
      defaultValue: 'The pattern every music file and folder follows.',
    });
  },
  get 'library/naming/audiobooks'() {
    return i18nT('settings.common.about.libraryNamingAudiobooks', {
      defaultValue: 'The pattern every audiobook file and folder follows.',
    });
  },
  get 'library/naming/podcasts'() {
    return i18nT('settings.common.about.libraryNamingPodcasts', {
      defaultValue: 'The pattern every podcast episode file and folder follows.',
    });
  },
  get 'library/naming/video'() {
    return i18nT('settings.common.about.libraryNamingVideo', {
      defaultValue: 'The pattern every movie and episode file follows.',
    });
  },
  get 'library/naming/games'() {
    return i18nT('settings.common.about.libraryNamingGames', {
      defaultValue: 'How verified roms and M3U playlists are arranged.',
    });
  },
  get 'library/tags/music'() {
    return i18nT('settings.common.about.libraryTagsMusic', {
      defaultValue: 'What is written into music files: tags, artwork and lyrics.',
    });
  },
  get 'library/tags/audiobooks'() {
    return i18nT('settings.common.about.libraryTagsAudiobooks', {
      defaultValue: 'What is written into audiobooks: tags, covers and sidecars.',
    });
  },
  get 'library/tags/video'() {
    return i18nT('settings.common.about.libraryTagsVideo', {
      defaultValue: 'What goes with a finished video: subtitles, artwork and NFO files.',
    });
  },
  get 'library/import/music'() {
    return i18nT('settings.common.about.libraryImportMusic', {
      defaultValue: 'How the Import page and library scans treat music files.',
    });
  },
  get 'library/import/audiobooks'() {
    return i18nT('settings.common.about.libraryImportAudiobooks', {
      defaultValue: 'When a book counts as done, and how its files are joined.',
    });
  },
  get 'library/import/podcasts'() {
    return i18nT('settings.common.about.libraryImportPodcasts', {
      defaultValue: 'Whether podcasts are kept as audio, video or both.',
    });
  },
  get 'library/import/video'() {
    return i18nT('settings.common.about.libraryImportVideo', {
      defaultValue: 'How video files are moved in, upgraded and deleted.',
    });
  },
  get 'library/import/games'() {
    return i18nT('settings.common.about.libraryImportGames', {
      defaultValue: 'How rom folders are hash-verified against game catalogs on import.',
    });
  },
  get 'library/subtitles'() {
    return i18nT('settings.common.about.librarySubtitles', {
      defaultValue: 'Which subtitles SoulSync fetches, in what languages and from where.',
    });
  },
  get 'library/emulation'() {
    return i18nT('settings.common.about.libraryEmulation', {
      defaultValue: 'Download emulator cores on demand and verify user-supplied bios files.',
    });
  },

  get 'discovery/recommendations'() {
    return i18nT('settings.common.about.discoveryRecommendations', {
      defaultValue: 'How new music is picked for you, and what it learns from.',
    });
  },
  get 'discovery/playlists'() {
    return i18nT('settings.common.about.discoveryPlaylists', {
      defaultValue: 'How playlists sync to your server, and the M3U files.',
    });
  },
  get 'discovery/import-lists'() {
    return i18nT('settings.common.about.discoveryImportLists', {
      defaultValue: 'Lists SoulSync watches for new movies and shows to add.',
    });
  },

  get 'devices/paired'() {
    return i18nT('settings.common.about.devicesPaired', {
      defaultValue: 'What plays from here, whose it is, and when it last did.',
    });
  },
  get 'devices/outside'() {
    return i18nT('settings.common.about.devicesOutside', {
      defaultValue: 'How devices get in when they are away from home.',
    });
  },
  get 'devices/apps'() {
    return i18nT('settings.common.about.devicesApps', {
      defaultValue: 'Listen in a player you already like, with its own password.',
    });
  },
  get 'devices/friends'() {
    return i18nT('settings.common.about.devicesFriends', {
      defaultValue: "Another person's SoulSync, linked with yours.",
    });
  },
  get 'devices/workers'() {
    return i18nT('settings.common.about.devicesWorkers', {
      defaultValue: 'Idle computers in the house that work on songs, intros and thumbnails.',
    });
  },

  get 'advanced/general'() {
    return i18nT('settings.common.about.advancedGeneral', {
      defaultValue: 'How settings save, database workers and the server log level.',
    });
  },
  get 'advanced/security'() {
    return i18nT('settings.common.about.advancedSecurity', {
      defaultValue: 'Who can get into SoulSync, and how they sign in.',
    });
  },
  get 'advanced/api'() {
    return i18nT('settings.common.about.advancedApi', {
      defaultValue: 'Keys that let other apps talk to SoulSync.',
    });
  },
  get 'advanced/maintenance'() {
    return i18nT('settings.common.about.advancedMaintenance', {
      defaultValue: 'Keep the database and artwork cache tidy, and reset things.',
    });
  },
  get 'advanced/backups'() {
    return i18nT('settings.common.about.advancedBackups', {
      defaultValue: 'Back up and restore every database, and download your key.',
    });
  },
  get 'advanced/tasks'() {
    return i18nT('settings.common.about.advancedTasks', {
      defaultValue: 'Everything running in the background, and the outside services it calls.',
    });
  },
  get 'advanced/activity'() {
    return i18nT('settings.common.about.advancedActivity', {
      defaultValue: 'The play log, and what Now playing shows about streams.',
    });
  },
  get 'advanced/developer'() {
    return i18nT('settings.common.about.advancedDeveloper', {
      defaultValue: 'Developer mode, preview tools and experimental features.',
    });
  },
  get 'advanced/logs'() {
    return i18nT('settings.common.about.advancedLogs', {
      defaultValue: 'What the server writes to its log, and the live viewer.',
    });
  },
};

/** a pill's line: its kind's own first, else the pill's */
export function aboutOf(tab: string, view: string, kind?: string): string | null {
  return (kind ? ABOUT[`${tab}/${view}/${kind}`] : undefined) ?? ABOUT[`${tab}/${view}`] ?? null;
}
