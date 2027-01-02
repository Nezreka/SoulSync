/**
 * What help search finds in Settings (help plan 4.4): one entry per thing a
 * person would look for, with the tab it sits on and where on that tab.
 *
 *   anchor.id       an element id in the tab's markup (the input, its row)
 *   anchor.heading  a section title or heading on the tab, matched by text
 *   open            the card lives in a modal: a service tile (Connections)
 *                   or a source tile (Sources) opens it first; or it is on
 *                   one of the People tab's parts (Global policy, Templates,
 *                   ...), which openPeopleSettings brings up first
 *   side            only that side's settings page shows it (video-side.css
 *                   hides [data-music-only] / [data-video-only] blocks)
 *   file            the tab file the anchor is in; search-entries.test.ts
 *                   reads it, so an anchor that moves or goes fails there
 *
 * Labels are the field's own words where it has them. Settings is admin
 * only; a member's own things live in My Account (ACCOUNT_ENTRIES).
 */

import { t as i18nT } from '@/i18n';

import { nav, resolveTab } from './nav';
import { TAB_TITLES } from './shell';

export type SettingsTab =
  | 'connections'
  | 'downloads'
  | 'quality'
  | 'library'
  | 'discovery'
  | 'people'
  | 'devices'
  | 'plugins'
  | 'appearance'
  | 'advanced';

export type Anchor = { id: string } | { heading: string; key?: string };

export type PeoplePart = 'people' | 'policy' | 'templates' | 'invites' | 'activity';

export type Opener =
  | { service: string; kind?: 'music' | 'video' }
  | { source: string }
  | { people: PeoplePart };

export interface SettingsEntry {
  /** stable: recents remember it */
  id: string;
  label: string;
  tab: SettingsTab;
  anchor: Anchor;
  file: string;
  /** the words after "Settings › Tab": what it is for, in a few words */
  hint?: string;
  keywords?: string;
  side?: 'music' | 'video';
  open?: Opener;
}

type Row = Omit<SettingsEntry, 'id'> & { id?: string };

function slug(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '');
}

function entries(rows: Row[]): SettingsEntry[] {
  return rows.map((r) => {
    // copy the own descriptors: label and hint are getters that resolve the
    // language when read, and a spread would freeze them at import
    const entry = Object.defineProperties({}, Object.getOwnPropertyDescriptors(r)) as SettingsEntry;
    entry.id =
      r.id ??
      `setting:${r.tab}:${'id' in r.anchor ? r.anchor.id : slug(r.anchor.heading)}${
        r.side ? `:${r.side}` : ''
      }`;
    return entry;
  });
}

const id = (value: string): Anchor => ({ id: value });
const heading = (value: string, key?: string): Anchor => ({ heading: value, key });

export const SETTINGS_ENTRIES: SettingsEntry[] = entries([
  // ── Connections: media server ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.mediaServer', {
        defaultValue: 'Media server',
      });
    },
    tab: 'connections',
    anchor: heading('Server connections', 'settings.page.headings.serverConnections'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.plexJellyfinNavidromeOrNoneHint', {
        defaultValue: 'Plex, Jellyfin, Navidrome or none',
      });
    },
    keywords: 'plex jellyfin emby navidrome music assistant standalone server connect',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.plexServerUrl', {
        defaultValue: 'Plex server URL',
      });
    },
    tab: 'connections',
    anchor: id('plex-url'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.plexHint', { defaultValue: 'Plex' });
    },
    keywords: 'plex address host',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.plexToken', {
        defaultValue: 'Plex token',
      });
    },
    tab: 'connections',
    anchor: id('plex-token'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.plexHint', { defaultValue: 'Plex' });
    },
    keywords: 'plex sign in link',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.plexMusicLibrary', {
        defaultValue: 'Plex music library',
      });
    },
    tab: 'connections',
    anchor: id('plex-music-library'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.whichPlexLibraryIsMusicHint', {
        defaultValue: 'which Plex library is music',
      });
    },
    keywords: 'plex section',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.jellyfinServerUrl', {
        defaultValue: 'Jellyfin server URL',
      });
    },
    tab: 'connections',
    anchor: id('jellyfin-url'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.jellyfinHint', {
        defaultValue: 'Jellyfin',
      });
    },
    keywords: 'jellyfin emby address host',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.jellyfinApiKey', {
        defaultValue: 'Jellyfin API key',
      });
    },
    tab: 'connections',
    anchor: id('jellyfin-api-key'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.jellyfinHint', {
        defaultValue: 'Jellyfin',
      });
    },
    keywords: 'jellyfin emby token',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.jellyfinUser', {
        defaultValue: 'Jellyfin user',
      });
    },
    tab: 'connections',
    anchor: id('jellyfin-user'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.whoseLibraryToScanHint', {
        defaultValue: 'whose library to scan',
      });
    },
    keywords: 'jellyfin emby account library to scan',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.jellyfinMusicLibrary', {
        defaultValue: 'Jellyfin music library',
      });
    },
    tab: 'connections',
    anchor: id('jellyfin-music-library'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.jellyfinHint', {
        defaultValue: 'Jellyfin',
      });
    },
    keywords: 'jellyfin emby library',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.jellyfinApiTimeout', {
        defaultValue: 'Jellyfin API timeout',
      });
    },
    tab: 'connections',
    anchor: id('jellyfin-timeout'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.secondsBeforeGivingUpHint', {
        defaultValue: 'seconds before giving up',
      });
    },
    keywords: 'jellyfin slow',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.navidromeServerUrl', {
        defaultValue: 'Navidrome server URL',
      });
    },
    tab: 'connections',
    anchor: id('navidrome-url'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.navidromeHint', {
        defaultValue: 'Navidrome',
      });
    },
    keywords: 'navidrome subsonic address',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.navidromeLogin', {
        defaultValue: 'Navidrome login',
      });
    },
    tab: 'connections',
    anchor: id('navidrome-username'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.usernameAndPasswordHint', {
        defaultValue: 'username and password',
      });
    },
    keywords: 'navidrome subsonic user password',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.navidromeMusicLibrary', {
        defaultValue: 'Navidrome music library',
      });
    },
    tab: 'connections',
    anchor: id('navidrome-music-folder'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.navidromeHint', {
        defaultValue: 'Navidrome',
      });
    },
    keywords: 'navidrome folder',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.navidromePlaylistAccount', {
        defaultValue: 'Navidrome playlist account',
      });
    },
    tab: 'connections',
    anchor: id('navidrome-playlist-username'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.whoOwnsSyncedPlaylistsHint', {
        defaultValue: 'who owns synced playlists',
      });
    },
    keywords: 'navidrome playlists owner',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.musicAssistantUrl', {
        defaultValue: 'Music Assistant URL',
      });
    },
    tab: 'connections',
    anchor: id('music_assistant-url'),
    file: 'connections-servers.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.musicAssistantHint', {
        defaultValue: 'Music Assistant',
      });
    },
    keywords: 'home assistant',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.videoServer', {
        defaultValue: 'Video server',
      });
    },
    tab: 'connections',
    anchor: id('stg-video-server-card'),
    file: 'connections-video-server.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.plexOrJellyfinForMoviesAndTvHint', {
        defaultValue: 'Plex or Jellyfin for movies and TV',
      });
    },
    keywords: 'plex jellyfin emby movies tv shows server connect',
    side: 'video',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.serverActivity', {
        defaultValue: 'Server Activity',
      });
    },
    tab: 'advanced',
    anchor: heading('Now playing', 'settings.page.headings.nowPlaying'),
    file: 'server-activity-settings.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.whoIsPlayingWhatUploadSpeedHint', {
        defaultValue: 'who is playing what, upload speed',
      });
    },
    keywords: 'tautulli streams now playing bandwidth',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.serverActivityUploadSpeed', {
        defaultValue: 'Server Activity upload speed',
      });
    },
    tab: 'advanced',
    anchor: id('sa-upload-mbps'),
    file: 'server-activity-settings.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.mbpsHint', { defaultValue: 'Mbps' });
    },
    keywords: 'bandwidth upload',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.keepPlayHistoryFor', {
        defaultValue: 'Keep play history for',
      });
    },
    tab: 'advanced',
    anchor: id('sa-retention'),
    file: 'server-activity-settings.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.serverActivityHint', {
        defaultValue: 'Server Activity',
      });
    },
    keywords: 'retention plays history',
  },

  // ── Connections: metadata and services ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.primaryMetadataSource', {
        defaultValue: 'Primary metadata source',
      });
    },
    tab: 'connections',
    anchor: id('metadata-fallback-source'),
    file: 'connections-metadata.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.connections.whereArtistAndAlbumDetailsComeFromHint',
        { defaultValue: 'where artist and album details come from' },
      );
    },
    keywords: 'spotify deezer itunes apple musicbrainz discogs default source fallback',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.libraryDiscographySource', {
        defaultValue: 'Library discography source',
      });
    },
    tab: 'connections',
    anchor: id('library-discography-source'),
    file: 'connections-metadata.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.whoseDiscographyTheLibraryShowsHint', {
        defaultValue: 'whose discography the library shows',
      });
    },
    keywords: 'albums releases metadata',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.spotifyClientIdAndSecret', {
        defaultValue: 'Spotify client ID and secret',
      });
    },
    tab: 'connections',
    anchor: id('spotify-client-id'),
    file: 'connections-metadata.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.spotifyHint', {
        defaultValue: 'Spotify',
      });
    },
    keywords: 'spotify api app credentials oauth',
    side: 'music',
    open: { service: 'spotify' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.tidalClientId', {
        defaultValue: 'Tidal client ID',
      });
    },
    tab: 'connections',
    anchor: id('tidal-client-id'),
    file: 'connections-metadata.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.tidalPlaylistsAndMetadataHint', {
        defaultValue: 'Tidal playlists and metadata',
      });
    },
    keywords: 'tidal api credentials',
    side: 'music',
    open: { service: 'tidal' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.discogsToken', {
        defaultValue: 'Discogs token',
      });
    },
    tab: 'connections',
    anchor: id('discogs-token'),
    file: 'connections-metadata.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.discogsHint', {
        defaultValue: 'Discogs',
      });
    },
    keywords: 'discogs personal access token',
    side: 'music',
    open: { service: 'discogs' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.qobuzToken', {
        defaultValue: 'Qobuz token',
      });
    },
    tab: 'connections',
    anchor: id('qobuz-connection-token'),
    file: 'connections-metadata.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.qobuzMetadataAndEnrichmentHint', {
        defaultValue: 'Qobuz metadata and enrichment',
      });
    },
    keywords: 'qobuz login',
    side: 'music',
    open: { service: 'qobuz' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.musicbrainzServerUrl', {
        defaultValue: 'MusicBrainz server URL',
      });
    },
    tab: 'connections',
    anchor: id('musicbrainz-base-url'),
    file: 'connections-metadata.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.musicbrainzOrYourOwnMirrorHint', {
        defaultValue: 'MusicBrainz, or your own mirror',
      });
    },
    keywords: 'musicbrainz mirror local',
    side: 'music',
    open: { service: 'musicbrainz' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.musicbrainzRequestRate', {
        defaultValue: 'MusicBrainz request rate',
      });
    },
    tab: 'connections',
    anchor: id('musicbrainz-rate-mode'),
    file: 'connections-metadata.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.requestsPerSecondHint', {
        defaultValue: 'requests per second',
      });
    },
    keywords: 'musicbrainz rate limit speed',
    side: 'music',
    open: { service: 'musicbrainz' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.hydrabase', {
        defaultValue: 'Hydrabase',
      });
    },
    tab: 'connections',
    anchor: id('hydrabase-url'),
    file: 'connections-metadata.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.websocketUrlAndApiKeyHint', {
        defaultValue: 'WebSocket URL and API key',
      });
    },
    keywords: 'hydrabase',
    side: 'music',
    open: { service: 'hydrabase' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.lastFmApiKey', {
        defaultValue: 'Last.fm API key',
      });
    },
    tab: 'connections',
    anchor: id('lastfm-api-key'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.lastFmHint', {
        defaultValue: 'Last.fm',
      });
    },
    keywords: 'lastfm last fm scrobble secret',
    side: 'music',
    open: { service: 'lastfm' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.scrobbleToLastFm', {
        defaultValue: 'Scrobble to Last.fm',
      });
    },
    tab: 'connections',
    anchor: id('lastfm-scrobble-enabled'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.lastFmHint', {
        defaultValue: 'Last.fm',
      });
    },
    keywords: 'lastfm scrobbling plays',
    side: 'music',
    open: { service: 'lastfm' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.listenbrainzToken', {
        defaultValue: 'ListenBrainz token',
      });
    },
    tab: 'connections',
    anchor: id('listenbrainz-token'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.listenbrainzHint', {
        defaultValue: 'ListenBrainz',
      });
    },
    keywords: 'listenbrainz scrobble user token',
    side: 'music',
    open: { service: 'listenbrainz' },
  },
  {
    get label() {
      return i18nT(
        'settings.page.searchEntries.connections.listenbrainzAddressSelfHostedMalojaKoito',
        { defaultValue: 'ListenBrainz address (self-hosted, Maloja, Koito)' },
      );
    },
    tab: 'connections',
    anchor: id('listenbrainz-base-url'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.listenbrainzHint', {
        defaultValue: 'ListenBrainz',
      });
    },
    keywords: 'listenbrainz maloja koito self-hosted scrobbler api base url server',
    side: 'music',
    open: { service: 'listenbrainz' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.geniusAccessToken', {
        defaultValue: 'Genius access token',
      });
    },
    tab: 'connections',
    anchor: id('genius-access-token'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.lyricsAndAnnotationsHint', {
        defaultValue: 'lyrics and annotations',
      });
    },
    keywords: 'genius lyrics',
    side: 'music',
    open: { service: 'genius' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.linkYourAcoustidAccount', {
        defaultValue: 'Link your AcoustID account',
      });
    },
    tab: 'connections',
    anchor: id('acoustid-link-row'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.neededForLookupsFrom2027Hint', {
        defaultValue: 'needed for lookups from 2027',
      });
    },
    keywords: 'acoustid account link user key fingerprint',
    side: 'music',
    open: { service: 'acoustid' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.acoustidUserKey', {
        defaultValue: 'AcoustID user key',
      });
    },
    tab: 'connections',
    anchor: id('acoustid-user-key'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.yourOwnAcoustidKeyHint', {
        defaultValue: 'your own AcoustID key',
      });
    },
    keywords: 'acoustid user api key account',
    side: 'music',
    open: { service: 'acoustid' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.acoustidApiKey', {
        defaultValue: 'AcoustID API key',
      });
    },
    tab: 'connections',
    anchor: id('acoustid-api-key'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.fingerprintVerificationHint', {
        defaultValue: 'fingerprint verification',
      });
    },
    keywords: 'acoustid fingerprint chromaprint verify',
    side: 'music',
    open: { service: 'acoustid' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.approveSongsAcoustidDoesnTKnow', {
        defaultValue: "Approve songs AcoustID doesn't know",
      });
    },
    tab: 'connections',
    anchor: id('acoustid-approve-unknown'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.byMusicbrainzIdAndLengthHint', {
        defaultValue: 'by MusicBrainz ID and length',
      });
    },
    keywords: 'acoustid not found unverified review approve automatically musicbrainz',
    side: 'music',
    open: { service: 'acoustid' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.pollinationsApiKey', {
        defaultValue: 'Pollinations API key',
      });
    },
    tab: 'connections',
    anchor: id('pollinations-api-key'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.playlistCoverArtHint', {
        defaultValue: 'playlist cover art',
      });
    },
    keywords: 'pollinations ai cover art',
    side: 'music',
    open: { service: 'pollinations' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.fanartTvApiKey', {
        defaultValue: 'fanart.tv API key',
      });
    },
    tab: 'connections',
    anchor: id('artist-fanart-api-key'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.artistArtworkHint', {
        defaultValue: 'artist artwork',
      });
    },
    keywords: 'fanart artist images',
    side: 'music',
    open: { service: 'artist-fanart' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.concertsNearYou', {
        defaultValue: 'Concerts near you',
      });
    },
    tab: 'connections',
    anchor: id('concerts-country'),
    file: 'connections-extras.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.ticketmasterAndSetlistFmHint', {
        defaultValue: 'Ticketmaster and Setlist.fm',
      });
    },
    keywords: 'concerts gigs tours ticketmaster setlist country',
    side: 'music',
    open: { service: 'concerts' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.metasync', {
        defaultValue: 'MetaSync',
      });
    },
    tab: 'connections',
    anchor: { id: 'metasync-node-url' },
    file: 'connections-metasync.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.theSharedMetadataNetworkHint', {
        defaultValue: 'the shared metadata network',
      });
    },
    keywords: 'metasync node pool network',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.giveBackToMusicbrainzAndAcoustid', {
        defaultValue: 'Give back to MusicBrainz and AcoustID',
      });
    },
    tab: 'connections',
    anchor: { id: 'giveback-acoustid' },
    file: 'connections-giveback.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.connections.sendFingerprintsIsrcsAndMissingAlbumsHint',
        { defaultValue: 'send fingerprints, ISRCs and missing albums' },
      );
    },
    keywords: 'give back contribute musicbrainz acoustid isrc fingerprint submit release add album',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.tmdb', { defaultValue: 'TMDB' });
    },
    tab: 'connections',
    anchor: heading('TMDB'),
    file: 'connections-video-api.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.movieAndShowDetailsHint', {
        defaultValue: 'movie and show details',
      });
    },
    keywords: 'tmdb themoviedb api key',
    side: 'video',
    open: { service: 'tmdb', kind: 'video' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.tvdb', { defaultValue: 'TVDB' });
    },
    tab: 'connections',
    anchor: heading('TVDB'),
    file: 'connections-video-api.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.episodeNumberingHint', {
        defaultValue: 'episode numbering',
      });
    },
    keywords: 'tvdb thetvdb api key anime',
    side: 'video',
    open: { service: 'tvdb', kind: 'video' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.opensubtitles', {
        defaultValue: 'OpenSubtitles',
      });
    },
    tab: 'connections',
    anchor: heading('OpenSubtitles (Subtitles)', 'settings.page.headings.openSubtitles'),
    file: 'connections-video-api.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.subtitlesHint', {
        defaultValue: 'subtitles',
      });
    },
    keywords: 'subtitles subs opensubtitles login',
    side: 'video',
    open: { service: 'opensubtitles', kind: 'video' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.omdb', { defaultValue: 'OMDb' });
    },
    tab: 'connections',
    anchor: heading('OMDb (Ratings)', 'settings.page.headings.omdb'),
    file: 'connections-video-api.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.imdbAndRottenTomatoesRatingsHint', {
        defaultValue: 'IMDb and Rotten Tomatoes ratings',
      });
    },
    keywords: 'omdb imdb rotten tomatoes ratings',
    side: 'video',
    open: { service: 'omdb', kind: 'video' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.trakt', { defaultValue: 'Trakt' });
    },
    tab: 'connections',
    anchor: heading('Trakt (Audience Rating)', 'settings.page.headings.trakt'),
    file: 'connections-video-api.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.audienceRatingHint', {
        defaultValue: 'audience rating',
      });
    },
    keywords: 'trakt',
    side: 'video',
    open: { service: 'trakt', kind: 'video' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.connections.notifications', {
        defaultValue: 'Notifications',
      });
    },
    tab: 'connections',
    anchor: heading('Notifications', 'settings.page.headings.notifications'),
    file: 'video-row-lists.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.connections.discordTelegramNtfyAndMoreHint', {
        defaultValue: 'Discord, Telegram, ntfy and more',
      });
    },
    keywords: 'notify discord telegram pushbullet gotify ntfy webhook alerts',
  },

  // ── Sources ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.soulseekSlskdUrl', {
        defaultValue: 'Soulseek (slskd) URL',
      });
    },
    tab: 'downloads',
    anchor: id('soulseek-url'),
    file: 'source-panels.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.slskdHint', { defaultValue: 'slskd' });
    },
    keywords: 'slskd soulseek address host',
    open: { source: 'soulseek' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.soulseekSlskdApiKey', {
        defaultValue: 'Soulseek (slskd) API key',
      });
    },
    tab: 'downloads',
    anchor: id('soulseek-api-key'),
    file: 'source-panels.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.slskdHint', { defaultValue: 'slskd' });
    },
    keywords: 'slskd soulseek key',
    open: { source: 'soulseek' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.minimumPeerUploadSpeed', {
        defaultValue: 'Minimum peer upload speed',
      });
    },
    tab: 'downloads',
    anchor: id('soulseek-min-peer-speed'),
    file: 'source-panels.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.soulseekHint', {
        defaultValue: 'Soulseek',
      });
    },
    keywords: 'slskd slow uploaders speed',
    open: { source: 'soulseek' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.maxPeerQueueLength', {
        defaultValue: 'Max peer queue length',
      });
    },
    tab: 'downloads',
    anchor: id('soulseek-max-peer-queue'),
    file: 'source-panels.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.soulseekHint', {
        defaultValue: 'Soulseek',
      });
    },
    keywords: 'slskd queued uploaders',
    open: { source: 'soulseek' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.slskdCleanupScope', {
        defaultValue: 'slskd cleanup scope',
      });
    },
    tab: 'downloads',
    anchor: id('soulseek-cleanup-scope'),
    file: 'source-panels.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.soulseekHint', {
        defaultValue: 'Soulseek',
      });
    },
    keywords: 'slskd clear finished transfers',
    open: { source: 'soulseek' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.lidarrUrl', {
        defaultValue: 'Lidarr URL',
      });
    },
    tab: 'downloads',
    anchor: id('lidarr-url'),
    file: 'source-panels.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.lidarrHint', { defaultValue: 'Lidarr' });
    },
    keywords: 'lidarr api key',
    open: { source: 'lidarr' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.qobuzDownloadToken', {
        defaultValue: 'Qobuz download token',
      });
    },
    tab: 'downloads',
    anchor: id('qobuz-download-token'),
    file: 'source-panels.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.qobuzDownloadsHint', {
        defaultValue: 'Qobuz downloads',
      });
    },
    keywords: 'qobuz login hires',
    open: { source: 'qobuz' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.soundcloudOauthToken', {
        defaultValue: 'SoundCloud OAuth token',
      });
    },
    tab: 'downloads',
    anchor: id('soundcloud-download-oauth-token'),
    file: 'source-panels.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.soundcloudHint', {
        defaultValue: 'SoundCloud',
      });
    },
    keywords: 'soundcloud go',
    open: { source: 'soundcloud' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.youtubeBrowserCookies', {
        defaultValue: 'YouTube browser cookies',
      });
    },
    tab: 'downloads',
    anchor: id('youtube-cookies-browser'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.youtubeHint', {
        defaultValue: 'YouTube',
      });
    },
    keywords: 'youtube cookies sign in bot age restricted yt-dlp',
    open: { source: 'youtube' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.ytDlpReleaseChannel', {
        defaultValue: 'yt-dlp release channel',
      });
    },
    tab: 'downloads',
    anchor: id('ytdlp-channel'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.youtubeHint', {
        defaultValue: 'YouTube',
      });
    },
    keywords: 'ytdlp youtube nightly stable update',
    open: { source: 'youtube' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.keepYtDlpUpToDate', {
        defaultValue: 'Keep yt-dlp up to date',
      });
    },
    tab: 'downloads',
    anchor: id('ytdlp-auto-update'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.youtubeHint', {
        defaultValue: 'YouTube',
      });
    },
    keywords: 'ytdlp youtube update daily automatic 403 forbidden',
    open: { source: 'youtube' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.downloadWholeAlbumsFromYoutubeMusic', {
        defaultValue: 'Download whole albums from YouTube Music',
      });
    },
    tab: 'downloads',
    anchor: id('youtube-album-bundle'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.youtubeHint', {
        defaultValue: 'YouTube',
      });
    },
    keywords: 'youtube music album',
    open: { source: 'youtube' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.prowlarr', { defaultValue: 'Prowlarr' });
    },
    tab: 'downloads',
    anchor: id('prowlarr-url'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.indexersForTorrentsAndUsenetHint', {
        defaultValue: 'Indexers for torrents and usenet',
      });
    },
    keywords: 'prowlarr indexers jackett api key flaresolverr rate limit',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.jackett', { defaultValue: 'Jackett' });
    },
    tab: 'downloads',
    anchor: id('jackett-url'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.downloads.torrentIndexersInsteadOfOrAsWellAsProwlarrHint',
        { defaultValue: 'Torrent indexers, instead of or as well as Prowlarr' },
      );
    },
    keywords: 'jackett torznab indexers torrent api key',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.downloadClients', {
        defaultValue: 'Download clients',
      });
    },
    tab: 'downloads',
    anchor: id('download-clients'),
    file: 'downloads/clients-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.torrentUsenetClientConnectionsHint', {
        defaultValue: 'Torrent & Usenet client connections',
      });
    },
    keywords: 'clients qbittorrent deluge transmission aria2 sabnzbd nzbget multiple',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.libraryDownloads', {
        defaultValue: 'Library Downloads',
      });
    },
    tab: 'downloads',
    anchor: id('library-downloads-view'),
    file: 'downloads/library-downloads-view.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.downloads.perLibraryClientsIndexersCategoriesAndPathsHint',
        { defaultValue: 'Per-library clients, indexers, categories and paths' },
      );
    },
    keywords: 'library downloads routing override effective config category save path',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.minimumSeedersStalledTorrents', {
        defaultValue: 'Minimum seeders & stalled torrents',
      });
    },
    tab: 'downloads',
    anchor: id('torrent-min-seeders'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.policiesSharedHint', {
        defaultValue: 'Policies > Shared',
      });
    },
    keywords: 'seeders stall timeout abandon pause dead torrent policy',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.musicTorrentSeedingGoals', {
        defaultValue: 'Music torrent seeding goals',
      });
    },
    tab: 'downloads',
    anchor: id('music-seed-ratio'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.policiesMusicHint', {
        defaultValue: 'Policies > Music',
      });
    },
    keywords: 'seed ratio hours remove torrent retention music policy',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.videoTorrentSeedingPerIndexerGoals', {
        defaultValue: 'Video torrent seeding & per-indexer goals',
      });
    },
    tab: 'downloads',
    anchor: id('video-seed-ratio'),
    file: 'video-source-blocks.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.policiesVideoHint', {
        defaultValue: 'Policies > Video',
      });
    },
    keywords: 'seed ratio hours pack tracker indexer override video policy',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.audiobookTorrentSeedingCleanup', {
        defaultValue: 'Audiobook torrent seeding & cleanup',
      });
    },
    tab: 'downloads',
    anchor: id('audiobook-seed-ratio'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.policiesAudiobooksHint', {
        defaultValue: 'Policies > Audiobooks',
      });
    },
    keywords: 'audiobook seed ratio hours private tracker mam retention usenet cleanup',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.torrentClient', {
        defaultValue: 'Torrent client',
      });
    },
    tab: 'downloads',
    anchor: id('torrent-client-url'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.qbittorrentTransmissionDelugeHint', {
        defaultValue: 'qBittorrent, Transmission, Deluge',
      });
    },
    keywords: 'torrent qbittorrent transmission deluge client',
    open: { source: 'torrent' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.torrentDownloadFolder', {
        defaultValue: 'Torrent download folder',
      });
    },
    tab: 'downloads',
    anchor: id('torrent-download-path'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.whereTheClientSavesHint', {
        defaultValue: 'where the client saves',
      });
    },
    keywords: 'torrent path save folder',
    open: { source: 'torrent' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.usenetClient', {
        defaultValue: 'Usenet client',
      });
    },
    tab: 'downloads',
    anchor: id('usenet-client-url'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.sabnzbdOrNzbgetHint', {
        defaultValue: 'SABnzbd or NZBGet',
      });
    },
    keywords: 'usenet sabnzbd nzbget nzb client',
    open: { source: 'usenet' },
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.usenetDownloadFolder', {
        defaultValue: 'Usenet download folder',
      });
    },
    tab: 'downloads',
    anchor: id('usenet-download-path'),
    file: 'source-panels-more.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.whereTheClientSavesHint', {
        defaultValue: 'where the client saves',
      });
    },
    keywords: 'usenet sabnzbd path folder',
    open: { source: 'usenet' },
  },

  // ── Downloads ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.whenYouApproveARequest', {
        defaultValue: 'When you approve a request',
      });
    },
    tab: 'downloads',
    anchor: id('stg-approval-music'),
    file: 'downloads/approval-card.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.policiesMusicHint', {
        defaultValue: 'Policies > Music',
      });
    },
    keywords: 'approval approve requests pick release manual automatic hold music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.whenYouApproveARequest', {
        defaultValue: 'When you approve a request',
      });
    },
    tab: 'downloads',
    anchor: id('stg-approval-video'),
    file: 'downloads/approval-card.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.policiesVideoHint', {
        defaultValue: 'Policies > Video',
      });
    },
    keywords: 'approval approve requests pick release manual automatic hold movies tv',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.whenYouApproveARequest', {
        defaultValue: 'When you approve a request',
      });
    },
    tab: 'downloads',
    anchor: id('stg-approval-audiobooks'),
    file: 'downloads/approval-card.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.policiesAudiobooksHint', {
        defaultValue: 'Policies > Audiobooks',
      });
    },
    keywords: 'approval approve requests pick release manual automatic hold audiobooks books',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.downloadBehaviour', {
        defaultValue: 'Download Behaviour',
      });
    },
    tab: 'downloads',
    anchor: heading('Download behaviour', 'settings.page.headings.downloadBehaviour'),
    file: 'downloads/behaviour-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.concurrencyTimeoutsPreviewSourceHint', {
        defaultValue: 'concurrency, timeouts, preview source',
      });
    },
    keywords: 'downloads queue',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.concurrentDownloads', {
        defaultValue: 'Concurrent downloads',
      });
    },
    tab: 'downloads',
    anchor: id('max-concurrent-downloads'),
    file: 'downloads/behaviour-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.howManyAtOnceHint', {
        defaultValue: 'how many at once',
      });
    },
    keywords: 'parallel simultaneous at once',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.sourceSearchTimeout', {
        defaultValue: 'Source search timeout',
      });
    },
    tab: 'downloads',
    anchor: id('source-search-timeout'),
    file: 'downloads/behaviour-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.secondsPerSourceHint', {
        defaultValue: 'seconds per source',
      });
    },
    keywords: 'search slow timeout',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.streamAndPreviewSource', {
        defaultValue: 'Stream and preview source',
      });
    },
    tab: 'downloads',
    anchor: id('stream-source'),
    file: 'downloads/behaviour-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.whatPlaysAPreviewHint', {
        defaultValue: 'what plays a preview',
      });
    },
    keywords: 'preview play stream',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.retryLogic', {
        defaultValue: 'Retry Logic',
      });
    },
    tab: 'downloads',
    anchor: heading('Retry logic', 'settings.page.headings.retryLogic'),
    file: 'downloads/behaviour-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.nextBestCandidateExhaustiveRetryHint', {
        defaultValue: 'next-best candidate, exhaustive retry',
      });
    },
    keywords: 'retry retries failed mismatch exhaustive',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.albumPublishing', {
        defaultValue: 'Album Publishing',
      });
    },
    tab: 'downloads',
    anchor: heading('Album publishing', 'settings.page.headings.albumPublishing'),
    file: 'downloads/behaviour-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.publishAlbumsOnlyWhenCompleteHint', {
        defaultValue: 'publish albums only when complete',
      });
    },
    keywords: 'atomic complete albums partial',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.filtering', {
        defaultValue: 'Filtering',
      });
    },
    tab: 'downloads',
    anchor: heading('Explicit content', 'settings.page.headings.explicitContent'),
    file: 'downloads/filtering-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.explicitSizeGenresHint', {
        defaultValue: 'explicit, size, genres',
      });
    },
    keywords: 'filter block',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.allowExplicitContent', {
        defaultValue: 'Allow explicit content',
      });
    },
    tab: 'downloads',
    anchor: id('allow-explicit'),
    file: 'downloads/filtering-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.filteringHint', {
        defaultValue: 'Filtering',
      });
    },
    keywords: 'explicit clean parental',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.maximumMusicDownloadSize', {
        defaultValue: 'Maximum music download size',
      });
    },
    tab: 'downloads',
    anchor: id('music-max-mb-per-minute'),
    file: 'downloads/filtering-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.mbPerMinuteHint', {
        defaultValue: 'MB per minute',
      });
    },
    keywords: 'size limit large files',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.preferredVersion', {
        defaultValue: 'Preferred version',
      });
    },
    tab: 'downloads',
    anchor: id('preferred-version'),
    file: 'downloads/filtering-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.remasterDeluxeOriginalHint', {
        defaultValue: 'remaster, deluxe, original',
      });
    },
    keywords: 'version remaster deluxe live',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.genreWhitelist', {
        defaultValue: 'Genre whitelist',
      });
    },
    tab: 'downloads',
    anchor: id('genre-whitelist-enabled'),
    file: 'downloads/filtering-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.strictGenreFilteringHint', {
        defaultValue: 'strict genre filtering',
      });
    },
    keywords: 'genres allow list',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.downloads.downloadSourceOrder', {
        defaultValue: 'Download source order',
      });
    },
    tab: 'downloads',
    anchor: heading('Download order', 'settings.page.headings.downloadOrder'),
    file: 'downloads/sources-view.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.downloads.whichSourceIsTriedFirstHint', {
        defaultValue: 'which source is tried first',
      });
    },
    keywords: 'chain hybrid priority order fallback sources',
  },

  // ── Quality ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.musicQualityProfile', {
        defaultValue: 'Music quality profile',
      });
    },
    tab: 'quality',
    anchor: heading('Quality profiles', 'settings.page.headings.qualityProfiles'),
    file: 'quality-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.formatsBitDepthBitrateHint', {
        defaultValue: 'formats, bit depth, bitrate',
      });
    },
    keywords: 'flac mp3 lossless hires bitrate profile quality',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.upgradeUntilCutoff', {
        defaultValue: 'Upgrade until cutoff',
      });
    },
    tab: 'quality',
    anchor: id('quality-upgrade-cutoff'),
    file: 'quality-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.keepUpgradingUntilThisHint', {
        defaultValue: 'keep upgrading until this',
      });
    },
    keywords: 'upgrade cutoff better quality',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.acceptOffListQuality', {
        defaultValue: 'Accept off-list quality',
      });
    },
    tab: 'quality',
    anchor: id('quality-fallback-enabled'),
    file: 'quality-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.whenNothingOnTheListExistsHint', {
        defaultValue: 'when nothing on the list exists',
      });
    },
    keywords: 'fallback quality',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.replaceLowerQualityFilesOnImport', {
        defaultValue: 'Replace lower quality files on import',
      });
    },
    tab: 'quality',
    anchor: id('import-replace-lower-quality'),
    file: 'quality-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.qualityOnImportHint', {
        defaultValue: 'Quality on Import',
      });
    },
    keywords: 'upgrade replace import',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.downsampleHiResFlac', {
        defaultValue: 'Downsample Hi-Res FLAC',
      });
    },
    tab: 'quality',
    anchor: id('downsample-hires'),
    file: 'quality-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.toCdQualityHint', {
        defaultValue: 'to CD quality',
      });
    },
    keywords: '24 bit 16 bit 44.1 hires downsample',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.lossyCopyOfFlacDownloads', {
        defaultValue: 'Lossy copy of FLAC downloads',
      });
    },
    tab: 'quality',
    anchor: id('lossy-copy-enabled'),
    file: 'quality-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.postDownloadConversionHint', {
        defaultValue: 'Post-Download Conversion',
      });
    },
    keywords: 'mp3 opus aac convert transcode lossy copy',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.onlyAcoustidVerifiedTracks', {
        defaultValue: 'Only AcoustID-verified tracks',
      });
    },
    tab: 'quality',
    anchor: id('acoustid-require-verified'),
    file: 'quality-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.audioVerificationHint', {
        defaultValue: 'Audio Verification',
      });
    },
    keywords: 'acoustid fingerprint verify wrong song',
  },
  {
    get label() {
      return i18nT(
        'settings.page.searchEntries.quality.tryTheNextCopyWhenALongerFileCannotBeConfirmed',
        { defaultValue: 'Try the next copy when a longer file cannot be confirmed' },
      );
    },
    tab: 'quality',
    anchor: id('acoustid-reject-longer-unconfirmed'),
    file: 'quality-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.audioVerificationHint', {
        defaultValue: 'Audio Verification',
      });
    },
    keywords: 'acoustid longer live version unconfirmed next candidate',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.verifyRealAudioWithFfmpeg', {
        defaultValue: 'Verify real audio with ffmpeg',
      });
    },
    tab: 'quality',
    anchor: id('audio-completeness-check'),
    file: 'quality-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.audioVerificationHint', {
        defaultValue: 'Audio Verification',
      });
    },
    keywords: 'truncated broken files ffmpeg',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.checkEveryDownloadForDamage', {
        defaultValue: 'Check every download for damage',
      });
    },
    tab: 'quality',
    anchor: id('verify-decode'),
    file: 'quality-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.audioVerificationHint', {
        defaultValue: 'Audio Verification',
      });
    },
    keywords: 'damaged corrupt broken cut off truncated decode flac mp3',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.videoQualityProfiles', {
        defaultValue: 'Video quality profiles',
      });
    },
    tab: 'quality',
    anchor: id('vq-profile-select'),
    file: 'video-quality.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.resolutionsSourcesCustomFormatsHint', {
        defaultValue: 'resolutions, sources, custom formats',
      });
    },
    keywords: '1080p 2160p 4k remux bluray web quality profile movies tv',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.customFormats', {
        defaultValue: 'Custom formats',
      });
    },
    tab: 'quality',
    anchor: heading('Custom formats', 'settings.page.headings.customFormats'),
    file: 'video-quality.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.scoresForReleaseTagsHint', {
        defaultValue: 'scores for release tags',
      });
    },
    keywords: 'custom formats score hdr dolby vision x265',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.quality.youtubeQuality', {
        defaultValue: 'YouTube quality',
      });
    },
    tab: 'quality',
    anchor: id('yq-resolution'),
    file: 'video-quality.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.quality.channelDownloadsHint', {
        defaultValue: 'channel downloads',
      });
    },
    keywords: 'youtube resolution',
  },

  // ── Library ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.downloadPath', {
        defaultValue: 'Download path',
      });
    },
    tab: 'library',
    anchor: id('download-path'),
    file: 'library-folders.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.whereDownloadsArriveInputHint', {
        defaultValue: 'where downloads arrive (input)',
      });
    },
    keywords: 'download folder input slskd downloads path docker',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.musicLibraryFolder', {
        defaultValue: 'Music library folder',
      });
    },
    tab: 'library',
    anchor: id('transfer-path'),
    file: 'library-folders.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.whereFinishedMusicIsFiledOutputHint', {
        defaultValue: 'where finished music is filed (output)',
      });
    },
    keywords: 'transfer library folder output music path destination',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.secondaryLibrary', {
        defaultValue: 'Secondary library',
      });
    },
    tab: 'library',
    anchor: id('secondary-enabled'),
    file: 'library-secondary.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.holidayMusicInAFolderOfItsOwnHint', {
        defaultValue: 'holiday music in a folder of its own',
      });
    },
    keywords:
      'secondary library holiday christmas xmas kids folder route rules second library navidrome',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.importFolder', {
        defaultValue: 'Import folder',
      });
    },
    tab: 'library',
    anchor: id('staging-path'),
    file: 'library-folders.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.filesToImportHint', {
        defaultValue: 'files to import',
      });
    },
    keywords: 'import staging folder path',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.musicVideosFolder', {
        defaultValue: 'Music videos folder',
      });
    },
    tab: 'library',
    anchor: id('music-videos-path'),
    file: 'library-folders.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.foldersHint', { defaultValue: 'Folders' });
    },
    keywords: 'music videos path',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.podcastsFolder', {
        defaultValue: 'Podcasts folder',
      });
    },
    tab: 'library',
    anchor: id('podcasts-path'),
    file: 'library-folders.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.whereEpisodesLiveHint', {
        defaultValue: 'where episodes live',
      });
    },
    keywords: 'podcasts path',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.audiobooksFolder', {
        defaultValue: 'Audiobooks folder',
      });
    },
    tab: 'library',
    anchor: id('audiobooks-path'),
    file: 'library-audiobooks.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.whereFinishedBooksLiveHint', {
        defaultValue: 'where finished books live',
      });
    },
    keywords: 'audiobooks path',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.m3uPathPrefixRewrite', {
        defaultValue: 'M3U path prefix rewrite',
      });
    },
    tab: 'library',
    anchor: id('m3u-entry-base-path'),
    file: 'library-folders.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.playlistPathsForYourPlayerHint', {
        defaultValue: 'playlist paths for your player',
      });
    },
    keywords: 'm3u playlist path prefix',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.videoLibraryFolders', {
        defaultValue: 'Video library folders',
      });
    },
    tab: 'library',
    anchor: heading("Your library's folders", 'settings.page.headings.videoLibraryFolders'),
    file: 'library-video-folders.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.pathsForMoviesAndTvHint', {
        defaultValue: 'paths for movies and TV',
      });
    },
    keywords: 'movies tv shows folders path drives docker',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.videoDownloadFolder', {
        defaultValue: 'Video download folder',
      });
    },
    tab: 'library',
    anchor: id('video-download-path'),
    file: 'library-video-folders.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.whereVideoDownloadsArriveHint', {
        defaultValue: 'where video downloads arrive',
      });
    },
    keywords: 'movies tv download path',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.n4kLibraries', {
        defaultValue: '4K libraries',
      });
    },
    tab: 'library',
    anchor: heading('4K libraries', 'settings.page.headings.fourKLibraries'),
    file: 'library-video-folders.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.aSecondCopyIn4kHint', {
        defaultValue: 'a second copy in 4K',
      });
    },
    keywords: '4k uhd 2160p library anime',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.extraVideoFolders', {
        defaultValue: 'Extra video folders',
      });
    },
    tab: 'library',
    anchor: heading('Extra folders', 'settings.page.headings.extraFolders'),
    file: 'library-video-folders.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.moreMovieAndTvFoldersToManageHint', {
        defaultValue: 'more movie and TV folders to manage',
      });
    },
    keywords: 'additional extra movies tv folders second drive standalone',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.albumPathTemplate', {
        defaultValue: 'Album path template',
      });
    },
    tab: 'library',
    anchor: id('template-album-path'),
    file: 'library-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.howFilesAreNamedHint', {
        defaultValue: 'how files are named',
      });
    },
    keywords: 'naming template folder structure rename organize',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.singlePathTemplate', {
        defaultValue: 'Single path template',
      });
    },
    tab: 'library',
    anchor: id('template-single-path'),
    file: 'library-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.howSinglesAreNamedHint', {
        defaultValue: 'how singles are named',
      });
    },
    keywords: 'naming template singles',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.compilationPathTemplate', {
        defaultValue: 'Compilation path template',
      });
    },
    tab: 'library',
    anchor: id('template-compilation-path'),
    file: 'library-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.variousArtistsHint', {
        defaultValue: 'various artists',
      });
    },
    keywords: 'naming template compilations various artists',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.playlistPathTemplate', {
        defaultValue: 'Playlist path template',
      });
    },
    tab: 'library',
    anchor: id('template-playlist-path'),
    file: 'library-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.playlistFoldersHint', {
        defaultValue: 'playlist folders',
      });
    },
    keywords: 'naming template playlists',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.multiDiscFolderLabel', {
        defaultValue: 'Multi-disc folder label',
      });
    },
    tab: 'library',
    anchor: id('disc-label'),
    file: 'library-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.discCdOrNoAutomaticDiscFoldersHint', {
        defaultValue: 'Disc, CD, or no automatic disc folders',
      });
    },
    keywords: 'disc cd multi flatten disable',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.artistTagSeparator', {
        defaultValue: 'Artist tag separator',
      });
    },
    tab: 'library',
    anchor: id('artist-separator'),
    file: 'library-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.howSeveralArtistsAreJoinedHint', {
        defaultValue: 'how several artists are joined',
      });
    },
    keywords: 'featuring feat multiple artists tags',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.collaborativeAlbumArtist', {
        defaultValue: 'Collaborative album artist',
      });
    },
    tab: 'library',
    anchor: id('collab-artist-mode'),
    file: 'library-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.albumsByTwoArtistsHint', {
        defaultValue: 'albums by two artists',
      });
    },
    keywords: 'collab collaboration album artist',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.titlesShownAs', {
        defaultValue: 'Titles shown as',
      });
    },
    tab: 'library',
    anchor: id('video-library-title'),
    file: 'library-video-prefs.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.library.originalOrLocalizedMovieAndShowTitlesHint',
        { defaultValue: 'original or localized movie and show titles' },
      );
    },
    keywords: 'title language original localized translated french country name display',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.movieNamingTemplate', {
        defaultValue: 'Movie naming template',
      });
    },
    tab: 'library',
    anchor: id('vo-movie-template'),
    file: 'library-video-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.howMovieFilesAreNamedHint', {
        defaultValue: 'how movie files are named',
      });
    },
    keywords: 'naming template rename movies',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.episodeNamingTemplate', {
        defaultValue: 'Episode naming template',
      });
    },
    tab: 'library',
    anchor: id('vo-episode-template'),
    file: 'library-video-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.howEpisodesAreNamedHint', {
        defaultValue: 'how episodes are named',
      });
    },
    keywords: 'naming template rename tv episodes',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.animeEpisodeNamingTemplate', {
        defaultValue: 'Anime episode naming template',
      });
    },
    tab: 'library',
    anchor: id('vo-anime-episode-template'),
    file: 'library-video-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.howAnimeEpisodesAreNamedHint', {
        defaultValue: 'how anime episodes are named',
      });
    },
    keywords: 'naming template rename anime absolute episodes',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.recycleDeletedVideoFiles', {
        defaultValue: 'Recycle deleted video files',
      });
    },
    tab: 'library',
    anchor: id('vo-recycle'),
    file: 'library-video-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.insteadOfErasingThemHint', {
        defaultValue: 'instead of erasing them',
      });
    },
    keywords: 'recycle bin trash delete',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.downloadSubtitles', {
        defaultValue: 'Download subtitles',
      });
    },
    tab: 'library',
    anchor: id('vo-subs-dl'),
    file: 'library-video-organization.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.subtitlesForMoviesAndTvHint', {
        defaultValue: 'subtitles for movies and TV',
      });
    },
    keywords: 'subtitles subs srt languages',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.postProcessing', {
        defaultValue: 'Post-Processing',
      });
    },
    tab: 'library',
    anchor: id('metadata-enabled'),
    file: 'library-processing.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.taggingArtworkLyricsHint', {
        defaultValue: 'tagging, artwork, lyrics',
      });
    },
    keywords: 'tags tagging cover art lyrics replaygain',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.generateSyncedLyricsLocallyWithWhisper', {
        defaultValue: 'Generate synced lyrics locally with Whisper',
      });
    },
    tab: 'library',
    anchor: id('whisper-lyrics-enabled'),
    file: 'library-processing.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.library.postProcessingLocalLyricsTranscriptionHint',
        { defaultValue: 'Post-Processing, local lyrics transcription' },
      );
    },
    keywords: 'whisper lyrics lrc transcribe automatic generate speech',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.import', { defaultValue: 'Import' });
    },
    tab: 'library',
    anchor: id('import-folder-artist-override'),
    file: 'library-processing.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.autoImportAndMatchingHint', {
        defaultValue: 'auto-import and matching',
      });
    },
    keywords: 'auto import match',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.importDefaultSearchSource', {
        defaultValue: 'Import default search source',
      });
    },
    tab: 'library',
    anchor: id('import-default-search-source'),
    file: 'library-processing.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.whereImportSearchesFirstHint', {
        defaultValue: 'where Import searches first',
      });
    },
    keywords: 'import search source musicbrainz default identify match any source',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.durationTolerance', {
        defaultValue: 'Duration tolerance',
      });
    },
    tab: 'library',
    anchor: id('duration-tolerance-seconds'),
    file: 'library-processing.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.secondsAMatchMayDifferHint', {
        defaultValue: 'seconds a match may differ',
      });
    },
    keywords: 'length duration match tolerance',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.library.audibleMarketplace', {
        defaultValue: 'Audible marketplace',
      });
    },
    tab: 'library',
    anchor: id('audiobook-marketplace'),
    file: 'library-audiobooks.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.library.audiobooksHint', {
        defaultValue: 'Audiobooks',
      });
    },
    keywords: 'audible region country',
  },

  // ── Discovery ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.discovery.playlistSyncMode', {
        defaultValue: 'Playlist sync mode',
      });
    },
    tab: 'discovery',
    anchor: id('playlist-sync-mode'),
    file: 'discovery-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.playlistsHint', {
        defaultValue: 'Playlists',
      });
    },
    keywords: 'sync mirror playlists',
  },
  {
    get label() {
      return i18nT(
        'settings.page.searchEntries.discovery.addMissingTracksToTheWishlistDuringSync',
        { defaultValue: 'Add missing tracks to the wishlist during sync' },
      );
    },
    tab: 'discovery',
    anchor: id('playlist-sync-wishlist-missing'),
    file: 'discovery-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.playlistsHint', {
        defaultValue: 'Playlists',
      });
    },
    keywords: 'wishlist missing sync',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.discovery.autoSaveM3uFiles', {
        defaultValue: 'Auto-save M3U files',
      });
    },
    tab: 'discovery',
    anchor: id('m3u-export-enabled'),
    file: 'discovery-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.playlistsHint', {
        defaultValue: 'Playlists',
      });
    },
    keywords: 'm3u export playlist file',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.discovery.listeningStats', {
        defaultValue: 'Listening stats',
      });
    },
    tab: 'discovery',
    anchor: heading('Listening stats', 'settings.page.headings.listeningStats'),
    file: 'discovery-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.pollYourServerForPlaysHint', {
        defaultValue: 'poll your server for plays',
      });
    },
    keywords: 'listening history plays stats scrobbles',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.discovery.discoveryLookbackPeriod', {
        defaultValue: 'Discovery lookback period',
      });
    },
    tab: 'discovery',
    anchor: id('discovery-lookback-period'),
    file: 'discovery-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.howFarBackToScanHint', {
        defaultValue: 'how far back to scan',
      });
    },
    keywords: 'new releases lookback discover',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.discovery.keepSongsFor', {
        defaultValue: 'Keep songs for',
      });
    },
    tab: 'discovery',
    anchor: id('discover-pool-keep-days'),
    file: 'discovery-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.howLongTheDiscoveryPoolKeepsASongHint', {
        defaultValue: 'how long the discovery pool keeps a song',
      });
    },
    keywords: 'discovery pool days retention database size cleanup backup',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.discovery.hemisphere', {
        defaultValue: 'Hemisphere',
      });
    },
    tab: 'discovery',
    anchor: id('discovery-hemisphere'),
    file: 'discovery-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.seasonalPlaylistsHint', {
        defaultValue: 'seasonal playlists',
      });
    },
    keywords: 'seasons north south',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.discovery.holidayMusicInMixes', {
        defaultValue: 'Holiday music in mixes',
      });
    },
    tab: 'discovery',
    anchor: id('holiday-music-mode'),
    file: 'discovery-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.christmasSongsOnlyInSeasonHint', {
        defaultValue: 'christmas songs only in season',
      });
    },
    keywords: 'christmas xmas holiday season mixes radio december',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.discovery.writeAHolidayGenreToYourFiles', {
        defaultValue: 'Write a Holiday genre to your files',
      });
    },
    tab: 'discovery',
    anchor: id('holiday-write-tag'),
    file: 'discovery-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.forNavidromeAndAudiomuseHint', {
        defaultValue: 'for Navidrome and AudioMuse',
      });
    },
    keywords: 'christmas holiday genre tag navidrome audiomuse',
    side: 'music',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.discovery.adventurousness', {
        defaultValue: 'Adventurousness',
      });
    },
    tab: 'discovery',
    anchor: id('discover-adventurousness'),
    file: 'discovery-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.safeOrSurprisingPicksHint', {
        defaultValue: 'safe or surprising picks',
      });
    },
    keywords: 'recommendations discover',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.discovery.importLists', {
        defaultValue: 'Import lists',
      });
    },
    tab: 'discovery',
    anchor: heading('Import lists', 'settings.common.videoRowLists.cardTitleImport'),
    file: 'video-row-lists.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.discovery.traktImdbLetterboxdListsHint', {
        defaultValue: 'Trakt, IMDb, Letterboxd lists',
      });
    },
    keywords: 'lists trakt imdb letterboxd mdblist import',
    side: 'video',
  },

  // ── Appearance ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.appearance.theme', { defaultValue: 'Theme' });
    },
    tab: 'appearance',
    anchor: id('profile-theme-picker'),
    file: 'appearance-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.appearance.systemLightDimDarkOrOledHint', {
        defaultValue: 'system, light, dim, dark or oled',
      });
    },
    keywords: 'theme light mode dark mode dim oled system appearance',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.appearance.accentColor', {
        defaultValue: 'Accent color',
      });
    },
    tab: 'appearance',
    anchor: id('accent-preset'),
    file: 'appearance-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.appearance.theAppColorHint', {
        defaultValue: 'the app color',
      });
    },
    keywords: 'theme colour color accent',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.appearance.sidebarVisualizer', {
        defaultValue: 'Sidebar visualizer',
      });
    },
    tab: 'appearance',
    anchor: id('sidebar-visualizer-type'),
    file: 'appearance-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.appearance.audioReactiveEdgeHint', {
        defaultValue: 'audio reactive edge',
      });
    },
    keywords: 'visualizer animation',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.appearance.backgroundParticles', {
        defaultValue: 'Background particles',
      });
    },
    tab: 'appearance',
    anchor: id('particles-enabled'),
    file: 'appearance-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.appearance.eyeCandyHint', {
        defaultValue: 'eye candy',
      });
    },
    keywords: 'particles animation gpu',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.appearance.reduceVisualEffects', {
        defaultValue: 'Reduce visual effects',
      });
    },
    tab: 'appearance',
    anchor: id('reduce-effects-enabled'),
    file: 'appearance-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.appearance.calmerAndFasterHint', {
        defaultValue: 'calmer and faster',
      });
    },
    keywords: 'animations motion performance slow',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.appearance.maximumPerformance', {
        defaultValue: 'Maximum performance',
      });
    },
    tab: 'appearance',
    anchor: id('max-performance-enabled'),
    file: 'appearance-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.appearance.everyEffectOffHint', {
        defaultValue: 'every effect off',
      });
    },
    keywords: 'performance slow lag fast',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.appearance.sidebarWeather', {
        defaultValue: 'Sidebar weather',
      });
    },
    tab: 'appearance',
    anchor: id('sw-enabled'),
    file: 'appearance-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.appearance.liveWeatherBehindTheSidebarHint', {
        defaultValue: 'live weather behind the sidebar',
      });
    },
    keywords: 'weather rain snow location holidays',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.appearance.showOnlyWhatYouUse', {
        defaultValue: 'Show only what you use',
      });
    },
    tab: 'appearance',
    anchor: heading('Show only what you use', 'settings.page.headings.showOnlyWhatYouUse'),
    file: 'appearance-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.appearance.hidePagesYouNeverOpenHint', {
        defaultValue: 'hide pages you never open',
      });
    },
    keywords: 'customize sidebar hide features pages music only lightweight turn off video games',
  },

  // ── System ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.autosave', { defaultValue: 'Autosave' });
    },
    tab: 'advanced',
    anchor: id('settings-autosave-enabled'),
    file: 'system-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.generalHint', { defaultValue: 'General' });
    },
    keywords: 'save automatically',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.logLevel', { defaultValue: 'Log level' });
    },
    tab: 'advanced',
    anchor: id('log-level-select'),
    file: 'system-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.generalLoggingHint', {
        defaultValue: 'General, Logging',
      });
    },
    keywords: 'debug verbose logging logs',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.concurrentWorkers', {
        defaultValue: 'Concurrent workers',
      });
    },
    tab: 'advanced',
    anchor: id('max-workers'),
    file: 'system-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.generalDatabaseUpdatesHint', {
        defaultValue: 'General, Database updates',
      });
    },
    keywords: 'workers threads database',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.backgroundTasks', {
        defaultValue: 'Background tasks',
      });
    },
    tab: 'advanced',
    anchor: heading('Outside services', 'settings.page.headings.outsideServices'),
    file: 'system/tasks-view.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.advanced.tasksEveryWorkerStuckRunsPausedServicesHint',
        { defaultValue: 'Tasks: every worker, stuck runs, paused services' },
      );
    },
    keywords: 'tasks workers jobs running stuck paused outage down resume services enrichment',
  },
  {
    // the id it had before settings-bic phase 6: recents remember it
    id: 'setting:advanced:database-maintenance',
    get label() {
      return i18nT('settings.page.searchEntries.advanced.databaseMaintenance', {
        defaultValue: 'Database maintenance',
      });
    },
    tab: 'advanced',
    anchor: id('db-maintenance-info'),
    file: 'system-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.sizeTidyUpBiggestTablesHint', {
        defaultValue: 'size, tidy up, biggest tables',
      });
    },
    keywords: 'database vacuum sqlite size compact wal tidy tables',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.compactTheDatabase', {
        defaultValue: 'Compact the database',
      });
    },
    tab: 'advanced',
    anchor: id('db-vacuum-btn'),
    file: 'system-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.maintenanceDangerZoneHint', {
        defaultValue: 'Maintenance, danger zone',
      });
    },
    keywords: 'vacuum compact shrink database',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.clearQuarantine', {
        defaultValue: 'Clear quarantine',
      });
    },
    tab: 'advanced',
    anchor: id('quarantine-clear-btn'),
    file: 'system-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.maintenanceDangerZoneHint', {
        defaultValue: 'Maintenance, danger zone',
      });
    },
    keywords: 'quarantine acoustid failed downloads delete',
  },
  {
    // the id it had before settings-bic phase 6: recents remember it
    id: 'setting:advanced:soulsync-api',
    get label() {
      return i18nT('settings.page.searchEntries.advanced.apiKeys', { defaultValue: 'API keys' });
    },
    tab: 'advanced',
    anchor: heading('API keys', 'settings.page.headings.apiKeys'),
    file: 'system-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.restKeysAndInboundEndpointsHint', {
        defaultValue: 'REST keys and inbound endpoints',
      });
    },
    keywords: 'api key rest token lidarr seerr overseerr jellyseerr webhook radarr sonarr mcp',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.artworkCache', {
        defaultValue: 'Artwork cache',
      });
    },
    tab: 'advanced',
    anchor: heading('Artwork cache', 'settings.page.headings.artworkCache'),
    file: 'system-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.localCopiesOfCoverArtHint', {
        defaultValue: 'local copies of cover art',
      });
    },
    keywords: 'image cache artwork covers posters size',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.developerMode', {
        defaultValue: 'Developer mode',
      });
    },
    tab: 'advanced',
    anchor: heading('Developer mode', 'settings.page.headings.developerMode'),
    file: 'system-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.advancedLogViewerHint', {
        defaultValue: 'advanced log viewer',
      });
    },
    keywords: 'developer debug',
  },
  {
    // the id it had before settings-bic phase 6: recents remember it
    id: 'setting:advanced:security-access',
    get label() {
      return i18nT('settings.page.searchEntries.advanced.securityAndAccess', {
        defaultValue: 'Security and access',
      });
    },
    tab: 'advanced',
    anchor: heading('Sign-in', 'settings.page.headings.signIn'),
    file: 'system-security.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.pinPasswordsSignInHint', {
        defaultValue: 'PIN, passwords, sign-in',
      });
    },
    keywords: 'security pin password login lock sign in',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.adminPin', { defaultValue: 'Admin PIN' });
    },
    tab: 'advanced',
    anchor: id('security-new-pin'),
    file: 'system-security.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.securityLockWithAPinHint', {
        defaultValue: 'Security, Lock with a PIN',
      });
    },
    keywords: 'pin lock code',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.loginPassword', {
        defaultValue: 'Login password',
      });
    },
    tab: 'advanced',
    anchor: id('security-login-password'),
    file: 'system-security.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.securitySignInHint', {
        defaultValue: 'Security, Sign-in',
      });
    },
    keywords: 'password login sign in',
  },
  {
    // the id it had before settings-bic phase 6: recents remember it
    id: 'setting:advanced:security-oidc-issuer',
    get label() {
      return i18nT('settings.page.searchEntries.advanced.singleSignOnOidc', {
        defaultValue: 'Single sign-on (OIDC)',
      });
    },
    tab: 'advanced',
    anchor: id('security-oidc-signin'),
    file: 'system-security.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.authentikAutheliaKeycloakHint', {
        defaultValue: 'Authentik, Authelia, Keycloak',
      });
    },
    keywords: 'oidc sso openid authentik authelia keycloak',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.reverseProxyAuthHeader', {
        defaultValue: 'Reverse proxy auth header',
      });
    },
    tab: 'advanced',
    anchor: id('security-auth-proxy-header'),
    file: 'system-security.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.trustedHeaderSignInHint', {
        defaultValue: 'trusted header sign-in',
      });
    },
    keywords: 'reverse proxy remote user header nginx traefik',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.allowedWebsocketOrigins', {
        defaultValue: 'Allowed WebSocket origins',
      });
    },
    tab: 'advanced',
    anchor: id('security-cors-origins'),
    file: 'system-security.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.corsHint', { defaultValue: 'CORS' });
    },
    keywords: 'cors websocket origin domain',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.experimentalFeatures', {
        defaultValue: 'Experimental features',
      });
    },
    tab: 'advanced',
    anchor: heading('Experimental', 'settings.connections.metadata.experimentalTitle'),
    file: 'connections-metadata.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.jiosaavnBandcampHint', {
        defaultValue: 'JioSaavn, Bandcamp',
      });
    },
    keywords: 'experimental preview jiosaavn bandcamp',
    side: 'music',
  },

  // ── People (#2166): the parts along the top of the tab. a part's own
  // pane id where it has one, else its button (people-tab.tsx PILLS) ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.people.people', { defaultValue: 'People' });
    },
    tab: 'people',
    anchor: id('ppl-pill-people'),
    file: 'people/people-tab.tsx',
    open: { people: 'people' },
    get hint() {
      return i18nT('settings.page.searchEntries.people.everyoneWhoUsesSoulsyncHereHint', {
        defaultValue: 'everyone who uses SoulSync here',
      });
    },
    keywords: 'people profiles users members family manage add person edit access permissions',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.people.globalPolicy', {
        defaultValue: 'Global policy',
      });
    },
    tab: 'people',
    anchor: id('ppl-pol-pane'),
    file: 'people/policy-screen.tsx',
    open: { people: 'policy' },
    get hint() {
      return i18nT('settings.page.searchEntries.people.theMostAnyMemberCanHaveHint', {
        defaultValue: 'the most any member can have',
      });
    },
    keywords: 'policy ceiling limit everyone members cap permissions',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.people.templates', { defaultValue: 'Templates' });
    },
    tab: 'people',
    anchor: id('ppl-tpl-pane'),
    file: 'people/templates-screen.tsx',
    open: { people: 'templates' },
    get hint() {
      return i18nT('settings.page.searchEntries.people.adultTeenKidsGuestAndYourOwnHint', {
        defaultValue: 'Adult, Teen, Kids, Guest and your own',
      });
    },
    keywords: 'template preset adult teen kids guest presets permissions sidebar look',
  },
  {
    id: 'setting:people:signup-template',
    get label() {
      return i18nT('settings.page.searchEntries.people.newPeopleStartAs', {
        defaultValue: 'New people start as',
      });
    },
    tab: 'people',
    anchor: id('ppl-tpl-pane'),
    file: 'people/templates-screen.tsx',
    open: { people: 'templates' },
    get hint() {
      return i18nT('settings.page.searchEntries.people.theTemplateForPlexAndOidcSignUpsHint', {
        defaultValue: 'the template for Plex and OIDC sign-ups',
      });
    },
    keywords: 'signup sign up register new profiles plex oidc default template start',
  },
  {
    id: 'setting:people:moderator',
    get label() {
      return i18nT('settings.page.searchEntries.people.moderator', { defaultValue: 'Moderator' });
    },
    tab: 'people',
    anchor: id('ppl-tpl-pane'),
    file: 'people/templates-screen.tsx',
    open: { people: 'templates' },
    get hint() {
      return i18nT(
        'settings.page.searchEntries.people.requestsModerationInATemplateOrAPersonHint',
        { defaultValue: 'Requests & moderation, in a template or a person' },
      );
    },
    keywords: 'moderator moderate approve decline requests issues see everyone',
  },
  {
    id: 'setting:people:request-quality',
    get label() {
      return i18nT('settings.page.searchEntries.people.requestQuality', {
        defaultValue: 'Request quality',
      });
    },
    tab: 'people',
    anchor: id('ppl-pol-pane'),
    file: 'people/policy-screen.tsx',
    open: { people: 'policy' },
    get hint() {
      return i18nT('settings.page.searchEntries.people.qualityMembersMayPick4kAlwaysAsksHint', {
        defaultValue: 'quality members may pick, 4K always asks',
      });
    },
    keywords: 'quality 4k request ask needs my ok starts on movies tv profile',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.people.importFromPlex', {
        defaultValue: 'Import from Plex',
      });
    },
    tab: 'people',
    anchor: id('ppl-plex-import'),
    file: 'people/people-home.tsx',
    open: { people: 'people' },
    get hint() {
      return i18nT(
        'settings.page.searchEntries.people.profilesForEveryoneYourPlexServerIsSharedWithHint',
        { defaultValue: 'profiles for everyone your Plex server is shared with' },
      );
    },
    keywords: 'import plex users friends shared home users bulk add sign in seerr',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.people.invites', { defaultValue: 'Invites' });
    },
    tab: 'people',
    anchor: id('ppl-pill-invites'),
    file: 'people/people-tab.tsx',
    open: { people: 'invites' },
    get hint() {
      return i18nT('settings.page.searchEntries.people.linksThatLetSomeoneJoinHint', {
        defaultValue: 'links that let someone join',
      });
    },
    keywords: 'invite link join share token',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.people.activity', { defaultValue: 'Activity' });
    },
    tab: 'people',
    anchor: id('ppl-pill-activity'),
    file: 'people/people-tab.tsx',
    open: { people: 'activity' },
    get hint() {
      return i18nT('settings.page.searchEntries.people.whoChangedWhatHint', {
        defaultValue: 'who changed what',
      });
    },
    keywords: 'activity audit log history changes',
  },

  // ── Devices: listen anywhere (devices/devices-tab.tsx) ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.devices.addADevice', {
        defaultValue: 'Add a device',
      });
    },
    tab: 'devices',
    anchor: id('devices-add'),
    file: 'devices/devices-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.devices.pairAPhoneCarOrSpeakerAppWithACodeHint', {
        defaultValue: 'pair a phone, car or speaker app with a code',
      });
    },
    keywords:
      'device devices pair pairing code qr phone app car speaker listen anywhere unpair revoke',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.devices.linkByCode', {
        defaultValue: 'Link a TV by the code on its screen',
      });
    },
    tab: 'devices',
    anchor: id('devices-short-code'),
    file: 'devices/link-by-code.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.devices.linkByCodeHint', {
        defaultValue: 'type the six characters a TV or phone shows',
      });
    },
    keywords: 'link device tv roku fire shield code short six sign in with a code pair own devices',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.devices.setUpAMusicApp', {
        defaultValue: 'Set up a music app',
      });
    },
    tab: 'devices',
    anchor: id('music-app-set-up'),
    file: 'devices/music-apps.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.devices.playYourLibraryInASubsonicOrOpensubsonicAppHint',
        { defaultValue: 'play your library in a Subsonic or OpenSubsonic app' },
      );
    },
    keywords:
      'music app apps subsonic opensubsonic app password api key username server stream offline symfonium feishin amperfy',
  },
  {
    get label() {
      return i18nT(
        'settings.page.searchEntries.devices.streamFilesSoulsyncCanTReadThroughYourMediaServe',
        { defaultValue: "Stream files SoulSync can't read through your media server" },
      );
    },
    tab: 'devices',
    anchor: id('music-app-format'),
    file: 'devices/music-apps.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.devices.musicAppsConvertToMp3OrOpusAndPlayThroughPlexJelHint',
        {
          defaultValue:
            'music apps: convert to mp3 or opus, and play through plex, jellyfin or navidrome',
        },
      );
    },
    keywords:
      'transcode convert mp3 opus bitrate bridge media server plex jellyfin navidrome cant read',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.devices.songsConvertedAtOnce', {
        defaultValue: 'Songs converted at once',
      });
    },
    tab: 'devices',
    anchor: id('music-app-slots'),
    file: 'devices/music-apps.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.devices.musicAppsHowManySongsConvertTogetherOnePastThatWHint',
        {
          defaultValue: 'music apps: how many songs convert together, one past that waits its turn',
        },
      );
    },
    keywords: 'transcode convert slots ffmpeg cpu busy at once mobile data wait',
  },
  {
    id: 'setting:devices:remote-address',
    get label() {
      return i18nT('settings.page.searchEntries.devices.remoteAddress', {
        defaultValue: 'Remote address',
      });
    },
    tab: 'devices',
    anchor: id('devices-remote-url'),
    file: 'devices/devices-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.devices.howDevicesReachThisServerFromOutsideHint', {
        defaultValue: 'how devices reach this server from outside',
      });
    },
    keywords:
      'remote address domain tunnel port forward reachability reachable outside https tailscale',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.devices.waysInWithoutOpeningAPort', {
        defaultValue: 'Ways in without opening a port',
      });
    },
    tab: 'devices',
    anchor: id('devices-ways-in'),
    file: 'devices/remote-access.tsx',
    get hint() {
      return i18nT(
        'settings.page.searchEntries.devices.whyTheAppCanTGetInFromOutsideAndTwoFreeWaysArounHint',
        { defaultValue: "why the app can't get in from outside, and two free ways around it" },
      );
    },
    keywords:
      'reach from anywhere remote access outside away cgnat carrier nat port forward blocked isp tailscale tailnet magicdns cloudflare tunnel cloudflared reachable',
  },
  {
    id: 'setting:advanced:server-fingerprint',
    get label() {
      return i18nT('settings.page.searchEntries.advanced.serverFingerprint', {
        defaultValue: 'Server fingerprint',
      });
    },
    tab: 'advanced',
    anchor: id('security-server-fingerprint'),
    file: 'devices/server-fingerprint.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.thisServerSOwnIdShownInPairedAppsHint', {
        defaultValue: "this server's own ID, shown in paired apps",
      });
    },
    keywords: 'fingerprint server identity lookup id key server_key',
  },

  // ── Plugins (plugins/plugins-tab.tsx) ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.plugins.addAPlugin', {
        defaultValue: 'Add a plugin',
      });
    },
    tab: 'plugins',
    anchor: id('plugins-source'),
    file: 'plugins/plugins-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.plugins.fromGithubOrAZipFileHint', {
        defaultValue: 'from GitHub or a zip file',
      });
    },
    keywords: 'plugin plugins extension addon add-on install github zip custom sdk',
  },
  {
    get label() {
      return i18nT('settings.page.searchEntries.plugins.safeMode', { defaultValue: 'Safe mode' });
    },
    tab: 'plugins',
    anchor: id('plugins-safe-mode'),
    file: 'plugins/plugins-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.plugins.turnsEveryPluginOffAtOnceHint', {
        defaultValue: 'turns every plugin off at once',
      });
    },
    keywords: 'plugin plugins off broken disable all safe mode',
  },

  // ── Logs ──
  {
    get label() {
      return i18nT('settings.page.searchEntries.advanced.liveLogs', { defaultValue: 'Live logs' });
    },
    tab: 'advanced',
    anchor: id('log-viewer-autoscroll'),
    file: 'logs-tab.tsx',
    get hint() {
      return i18nT('settings.page.searchEntries.advanced.streamingLogViewerHint', {
        defaultValue: 'streaming log viewer',
      });
    },
    keywords: 'logs errors debug console viewer',
  },
]);

/**
 * A member's own settings: My Account (shell/my-accounts.ts), the one place
 * a member changes anything. The headings are that modal's own ids.
 */
export interface AccountEntry {
  id: string;
  label: string;
  hint: string;
  keywords: string;
  /** a heading id in the My Account modal */
  anchor: string;
}

export const ACCOUNT_ENTRIES: AccountEntry[] = [
  {
    id: 'account:server',
    get label() {
      return i18nT('settings.page.searchEntries.account.yourMediaServerLogin', {
        defaultValue: 'Your media server login',
      });
    },
    get hint() {
      return i18nT('settings.page.searchEntries.account.myAccountHint', {
        defaultValue: 'My Account',
      });
    },
    keywords: 'plex jellyfin navidrome user library account login who am i',
    anchor: 'ma-server-h',
  },
  {
    id: 'account:services',
    get label() {
      return i18nT('settings.page.searchEntries.account.yourMusicServices', {
        defaultValue: 'Your music services',
      });
    },
    get hint() {
      return i18nT(
        'settings.page.searchEntries.account.myAccountSpotifyTidalListenbrainzLastFmHint',
        { defaultValue: 'My Account · Spotify, Tidal, ListenBrainz, Last.fm' },
      );
    },
    keywords: 'spotify tidal listenbrainz lastfm last fm scrobble connect playlists',
    anchor: 'ma-services-h',
  },
  {
    id: 'account:signin',
    get label() {
      return i18nT('settings.page.searchEntries.account.signIn', { defaultValue: 'Sign-in' });
    },
    get hint() {
      return i18nT('settings.page.searchEntries.account.myAccountHint', {
        defaultValue: 'My Account',
      });
    },
    keywords: 'sso oidc login password',
    anchor: 'ma-signin-h',
  },
  {
    id: 'account:weather',
    get label() {
      return i18nT('settings.page.searchEntries.account.yourSidebarWeather', {
        defaultValue: 'Your sidebar weather',
      });
    },
    get hint() {
      return i18nT('settings.page.searchEntries.account.myAccountHint', {
        defaultValue: 'My Account',
      });
    },
    keywords: 'weather location rain snow',
    anchor: 'ma-weather-h',
  },
  {
    id: 'account:listening',
    get label() {
      return i18nT('settings.page.searchEntries.account.yourListening', {
        defaultValue: 'Your listening',
      });
    },
    get hint() {
      return i18nT(
        'settings.page.searchEntries.account.myAccountShareListeningPrivateSessionHint',
        { defaultValue: 'My Account · share listening, private session' },
      );
    },
    keywords: 'share listening blend private session privacy scrobble history',
    anchor: 'ma-privacy-h',
  },
];

export function tabTitle(tab: SettingsTab): string {
  return TAB_TITLES[tab]?.title ?? tab;
}

// ── landing on one ─────────────────────────────────────────────────────

/** host.tsx puts the two modal openers on window when Settings mounts */
type Openers = {
  openServiceModal?: (id: string) => void;
  openSourceModal?: (id: string) => void;
  openPeopleSettings?: (part: PeoplePart) => void;
};
const openers = () => window as unknown as Openers;

const SETTLE_MS = 100;
const SETTLE_TRIES = 40;

function wait(test: () => boolean): Promise<boolean> {
  return new Promise((resolve) => {
    let tries = 0;
    const attempt = () => {
      if (test()) return resolve(true);
      tries += 1;
      if (tries >= SETTLE_TRIES) return resolve(false);
      setTimeout(attempt, SETTLE_MS);
    };
    attempt();
  });
}

function textOf(el: Element): string {
  return (el.textContent || '').replace(/\s+/g, ' ').trim().toLowerCase();
}

/** the anchor on the page (in the settings page, or in a modal it opened) */
export function findAnchor(anchor: Anchor, root: ParentNode = document): HTMLElement | null {
  if ('id' in anchor) {
    const el = (root as Document).getElementById
      ? (root as Document).getElementById(anchor.id)
      : root.querySelector<HTMLElement>(`#${CSS.escape(anchor.id)}`);
    return el as HTMLElement | null;
  }
  const want = anchor.heading.toLowerCase();
  const wanted = anchor.key
    ? [want, i18nT(anchor.key, { defaultValue: anchor.heading }).toLowerCase()]
    : [want];
  const heads = Array.from(
    root.querySelectorAll<HTMLElement>(
      '#settings-page h3, #settings-page h4, #settings-page .service-title, [role="dialog"] h3, [role="dialog"] h4',
    ),
  );
  return heads.find((h) => wanted.includes(textOf(h))) ?? null;
}

function visible(el: HTMLElement): boolean {
  return !!(el.offsetParent || el.getClientRects().length);
}

/** a collapsed section, a closed media tab, another pill, a closed "More
 *  options": open what hides it */
export function reveal(el: HTMLElement): void {
  // a pill of a rebuilt tab: its panel says which
  const view = el.closest<HTMLElement>('[data-stg-view]');
  if (view?.hidden && view.dataset.stgTab) nav.go(view.dataset.stgTab, view.dataset.stgView);
  // anything hidden with a button that controls it: a "More options" body,
  // a kind's panel (Music / Video)
  for (
    let hidden = el.closest<HTMLElement>('[hidden][id]');
    hidden;
    hidden = hidden.parentElement?.closest<HTMLElement>('[hidden][id]') ?? null
  ) {
    document
      .querySelector<HTMLElement>(
        `[aria-controls="${CSS.escape(hidden.id)}"]:not([aria-expanded="true"]):not([aria-selected="true"])`,
      )
      ?.click();
  }
  // the anchor is a section's own header: open it
  const header = el.closest<HTMLElement>('.settings-section-header');
  if (header?.classList.contains('collapsed')) header.click();
  const body = el.closest<HTMLElement>('.settings-section-body');
  if (body?.classList.contains('collapsed')) {
    const head = body.previousElementSibling as HTMLElement | null;
    if (head?.classList.contains('settings-section-header')) head.click();
    else {
      body.classList.remove('collapsed');
      body.style.display = '';
    }
  }
  // the Library media cards are React tabs: a click moves their own state
  const panel = el.closest<HTMLElement>('[role="tabpanel"]');
  if (panel?.id && (panel.hidden || !visible(panel))) {
    document.querySelector<HTMLElement>(`[aria-controls="${CSS.escape(panel.id)}"]`)?.click();
  }
}

export function flash(el: HTMLElement): void {
  const target = el.closest<HTMLElement>('[data-row], .form-group, .settings-group') ?? el;
  target.scrollIntoView?.({ block: 'center', behavior: 'auto' });
  target.classList.add('stg-search-target');
  window.setTimeout(() => target.classList.remove('stg-search-target'), 2000);
  const control = el.matches('input, select, textarea')
    ? el
    : el.querySelector<HTMLElement>('input, select, textarea');
  // a hidden or disabled control won't take focus: the row takes it instead
  control?.focus({ preventScroll: true });
  if (!control || document.activeElement !== control) {
    if (!target.hasAttribute('tabindex')) target.tabIndex = -1;
    target.focus({ preventScroll: true });
  }
}

/** go to Settings, open the tab (and the modal), and show the field */
export async function landSetting(entry: SettingsEntry, side: 'music' | 'video'): Promise<boolean> {
  const goTo = side === 'video' ? 'video-settings' : 'settings';
  if (goTo === 'video-settings') {
    document.querySelector<HTMLElement>('.nav-button[data-video-page="video-settings"]')?.click();
  } else {
    void window.navigateToPage?.('settings');
  }
  // an entry may still name a tab by a key that went (a saved recent)
  const place = resolveTab(entry.tab);
  const ready = await wait(
    () =>
      !!document.querySelector(`#settings-page .stg-tab[data-tab="${place.tab}"]`) &&
      typeof window.switchSettingsTab === 'function',
  );
  if (!ready) return false;
  window.switchSettingsTab?.(entry.tab);
  if (entry.open && 'service' in entry.open) {
    if (entry.open.kind) window.switchServiceKind?.(entry.open.kind);
    openers().openServiceModal?.(entry.open.service);
  } else if (entry.open && 'source' in entry.open) {
    openers().openSourceModal?.(entry.open.source);
  } else if (entry.open && 'people' in entry.open) {
    openers().openPeopleSettings?.(entry.open.people);
  }
  let el: HTMLElement | null = null;
  await wait(() => {
    el = findAnchor(entry.anchor);
    return !!el;
  });
  if (!el) return false;
  reveal(el);
  // the click above re-renders a React card: find it again before scrolling
  await new Promise((r) => setTimeout(r, 30));
  el = findAnchor(entry.anchor) ?? el;
  flash(el);
  return true;
}

/** open My Account and bring the section up */
export async function landAccount(entry: AccountEntry): Promise<boolean> {
  window.openMyAccountsModal?.();
  const found = await wait(() => !!document.getElementById(entry.anchor));
  const el = document.getElementById(entry.anchor);
  if (!found || !el) return false;
  el.scrollIntoView?.({ block: 'start', behavior: 'auto' });
  return true;
}
