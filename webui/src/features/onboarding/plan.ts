/**
 * Pure rules for the setup flow: which steps apply, which folders a purpose
 * needs, whether a step can move on, and the exact settings the ready step
 * saves. No fetches, no DOM, so every decision here is unit tested.
 */

import { t } from '@/i18n';

import type { Draft, Environment, FolderKey, Purpose, SourceId, StepId } from './types';

export const PROFILE_COLORS = ['#1db954', '#8b5cf6', '#0ea5e9', '#f59e0b', '#f43f5e', '#e4e4e7'];

export const SOURCE_INFO: Record<SourceId, { name: string; free: boolean }> = {
  soulseek: { name: 'Soulseek', free: false },
  hifi: { name: 'HiFi', free: true },
  youtube: { name: 'YouTube', free: true },
  tidal: { name: 'Tidal', free: false },
  qobuz: { name: 'Qobuz', free: false },
  deezer_dl: { name: 'Deezer', free: false },
  soundcloud: { name: 'SoundCloud', free: true },
};

const SOURCE_DESC: Record<SourceId, () => string> = {
  soulseek: () =>
    t('onboarding.plan.sources.soulseek.desc', {
      defaultValue: 'Best selection. Whole albums from one person.',
    }),
  hifi: () =>
    t('onboarding.plan.sources.hifi.desc', {
      defaultValue: 'Free lossless, no account.',
    }),
  youtube: () =>
    t('onboarding.plan.sources.youtube.desc', {
      defaultValue: 'Almost everything, lossy.',
    }),
  tidal: () =>
    t('onboarding.plan.sources.tidal.desc', {
      defaultValue: 'Up to 24-bit FLAC.',
    }),
  qobuz: () =>
    t('onboarding.plan.sources.qobuz.desc', {
      defaultValue: 'Up to 24-bit 192 kHz.',
    }),
  deezer_dl: () =>
    t('onboarding.plan.sources.deezer_dl.desc', {
      defaultValue: 'FLAC with a paid account.',
    }),
  soundcloud: () =>
    t('onboarding.plan.sources.soundcloud.desc', {
      defaultValue: 'Mixes and uploads.',
    }),
};

const SOURCE_NEED: Record<SourceId, () => string> = {
  soulseek: () =>
    t('onboarding.plan.sources.soulseek.need', {
      defaultValue: 'Needs slskd',
    }),
  hifi: () =>
    t('onboarding.plan.sources.hifi.need', {
      defaultValue: 'No account',
    }),
  youtube: () =>
    t('onboarding.plan.sources.youtube.need', {
      defaultValue: 'No account',
    }),
  tidal: () =>
    t('onboarding.plan.sources.tidal.need', {
      defaultValue: 'Sign in with Tidal',
    }),
  qobuz: () =>
    t('onboarding.plan.sources.qobuz.need', {
      defaultValue: 'Sign in with Qobuz',
    }),
  deezer_dl: () =>
    t('onboarding.plan.sources.deezer_dl.need', {
      defaultValue: 'Paste an ARL token',
    }),
  soundcloud: () =>
    t('onboarding.plan.sources.soundcloud.need', {
      defaultValue: 'No account',
    }),
};

export function sourceDesc(id: SourceId): string {
  return SOURCE_DESC[id]();
}

export function sourceNeed(id: SourceId): string {
  return SOURCE_NEED[id]();
}

export const ALL_SOURCES = Object.keys(SOURCE_INFO) as SourceId[];

const STEP_LABEL: Record<StepId, () => string> = {
  welcome: () => t('onboarding.plan.steps.welcome', { defaultValue: 'Welcome' }),
  account: () => t('onboarding.plan.steps.account', { defaultValue: 'Your account' }),
  purpose: () => t('onboarding.plan.steps.purpose', { defaultValue: "What it's for" }),
  server: () => t('onboarding.plan.steps.server', { defaultValue: 'Media server' }),
  folders: () => t('onboarding.plan.steps.folders', { defaultValue: 'Folders' }),
  sources: () => t('onboarding.plan.steps.sources', { defaultValue: 'Download sources' }),
  metadata: () => t('onboarding.plan.steps.metadata', { defaultValue: 'Metadata and accounts' }),
  video: () => t('onboarding.plan.steps.video', { defaultValue: 'Movies and TV' }),
  games: () => t('onboarding.plan.steps.games', { defaultValue: 'Games' }),
  library: () => t('onboarding.plan.steps.library', { defaultValue: 'Make it yours' }),
  ready: () => t('onboarding.plan.steps.ready', { defaultValue: 'Ready' }),
};

export function stepLabel(id: StepId): string {
  return STEP_LABEL[id]();
}

const FOLDER_NAME: Record<FolderKey, () => string> = {
  download: () => t('onboarding.plan.folders.download.name', { defaultValue: 'Downloads' }),
  library: () => t('onboarding.plan.folders.library.name', { defaultValue: 'Music library' }),
  staging: () => t('onboarding.plan.folders.staging.name', { defaultValue: 'Import inbox' }),
  movies: () => t('onboarding.plan.folders.movies.name', { defaultValue: 'Movies' }),
  tv: () => t('onboarding.plan.folders.tv.name', { defaultValue: 'TV' }),
  youtube: () => t('onboarding.plan.folders.youtube.name', { defaultValue: 'YouTube' }),
  podcasts: () => t('onboarding.plan.folders.podcasts.name', { defaultValue: 'Podcasts' }),
  audiobooks: () => t('onboarding.plan.folders.audiobooks.name', { defaultValue: 'Audiobooks' }),
  games: () => t('onboarding.plan.folders.games.name', { defaultValue: 'Games library' }),
};

const FOLDER_HINT: Record<FolderKey, () => string> = {
  download: () =>
    t('onboarding.plan.folders.download.hint', { defaultValue: 'Where downloads land first' }),
  library: () =>
    t('onboarding.plan.folders.library.hint', { defaultValue: 'Finished, tagged music' }),
  staging: () =>
    t('onboarding.plan.folders.staging.hint', { defaultValue: 'Music you already have' }),
  movies: () => t('onboarding.plan.folders.movies.hint', { defaultValue: 'Finished films' }),
  tv: () => t('onboarding.plan.folders.tv.hint', { defaultValue: 'Finished episodes' }),
  youtube: () => t('onboarding.plan.folders.youtube.hint', { defaultValue: 'Followed channels' }),
  podcasts: () =>
    t('onboarding.plan.folders.podcasts.hint', { defaultValue: 'Downloaded episodes' }),
  audiobooks: () =>
    t('onboarding.plan.folders.audiobooks.hint', { defaultValue: 'Downloaded books' }),
  games: () =>
    t('onboarding.plan.folders.games.hint', {
      defaultValue: 'Verified ROMs organized by system',
    }),
};

export function folderName(key: FolderKey): string {
  return FOLDER_NAME[key]();
}

export function folderHint(key: FolderKey): string {
  return FOLDER_HINT[key]();
}

export function hasMusic(purposes: Purpose[]): boolean {
  return purposes.includes('music');
}

export function hasVideo(purposes: Purpose[]): boolean {
  return purposes.includes('video');
}

export function hasGames(purposes: Purpose[]): boolean {
  return purposes.includes('games');
}

/** the steps this install walks through, in order */
export function visibleSteps(purposes: Purpose[]): StepId[] {
  const steps: StepId[] = ['account', 'purpose', 'server', 'folders'];
  if (hasMusic(purposes)) steps.push('sources', 'metadata');
  if (hasVideo(purposes)) steps.push('video');
  if (hasGames(purposes)) steps.push('games');
  if (hasMusic(purposes)) steps.push('library');
  steps.push('ready');
  return steps;
}

export function folderRows(purposes: Purpose[]): FolderKey[] {
  const rows: FolderKey[] = [];
  const any = (...p: Purpose[]) => p.some((x) => purposes.includes(x));
  if (any('music', 'video', 'youtube', 'games')) rows.push('download');
  if (any('music')) rows.push('library', 'staging');
  if (any('video')) rows.push('movies', 'tv');
  if (any('youtube')) rows.push('youtube');
  if (any('podcasts')) rows.push('podcasts');
  if (any('audiobooks')) rows.push('audiobooks');
  if (any('games')) rows.push('games');
  return rows;
}

export function emptyDraft(env?: Partial<Environment>): Draft {
  const folders = {
    download: '',
    library: '',
    staging: '',
    movies: '',
    tv: '',
    youtube: '',
    podcasts: '',
    audiobooks: '',
    games: '',
    ...env?.folders,
  };
  return {
    account: { name: '', color: PROFILE_COLORS[0], lock: 'pin', pin: '', password: '' },
    purposes: ['music'],
    server: {
      kind: null,
      url: '',
      token: '',
      apiKey: '',
      username: '',
      password: '',
      serverName: '',
      connected: false,
      musicLibrary: null,
      moviesLibrary: null,
      tvLibrary: null,
      libraryPaths: {},
    },
    folders,
    chain: ['hifi', 'youtube'],
    slskd: { url: '', apiKey: '', connected: false },
    deezerArl: '',
    signedIn: {},
    preset: 'balanced',
    catalogue: 'deezer',
    spotify: { clientId: '', clientSecret: '' },
    listenbrainz: { token: '', user: '' },
    lastfm: { apiKey: '', username: '' },
    video: {
      tmdbKey: '',
      prowlarr: { url: '', apiKey: '' },
      client: { kind: 'qbittorrent', url: '', username: '', password: '', apiKey: '' },
    },
    games: {
      igdbClientId: '',
      igdbClientSecret: '',
      screenscraperUser: '',
      screenscraperPassword: '',
    },
    follows: [],
    playlistUrl: '',
  };
}

export interface Gate {
  ok: boolean;
  reason?: string;
}

/**
 * Can this step move on. Only things that would leave the install broken
 * block; everything optional is just left empty.
 */
export function canContinue(step: StepId, d: Draft): Gate {
  switch (step) {
    case 'account': {
      if (!d.account.name.trim())
        return {
          ok: false,
          reason: t('onboarding.plan.gate.addName', { defaultValue: 'Add your name' }),
        };
      if (d.account.lock === 'pin' && !/^\d{4,8}$/.test(d.account.pin))
        return {
          ok: false,
          reason: t('onboarding.plan.gate.pinLength', {
            defaultValue: 'A PIN is 4 to 8 digits',
          }),
        };
      if (d.account.lock === 'password' && d.account.password.length < 8)
        return {
          ok: false,
          reason: t('onboarding.plan.gate.passwordLength', {
            defaultValue: 'Use at least 8 characters',
          }),
        };
      return { ok: true };
    }
    case 'purpose':
      return d.purposes.length
        ? { ok: true }
        : {
            ok: false,
            reason: t('onboarding.plan.gate.pickOne', { defaultValue: 'Pick at least one' }),
          };
    case 'server': {
      const s = d.server;
      if (!s.kind)
        return {
          ok: false,
          reason: t('onboarding.plan.gate.pickServer', {
            defaultValue: 'Pick a server, or No server',
          }),
        };
      if (s.kind !== 'soulsync' && !s.connected)
        return {
          ok: false,
          reason: t('onboarding.plan.gate.connectFirst', {
            defaultValue: 'Connect {{name}} first',
            name: serverLabel(s.kind),
          }),
        };
      return { ok: true };
    }
    case 'sources': {
      if (!d.chain.length)
        return {
          ok: false,
          reason: t('onboarding.plan.gate.addSource', {
            defaultValue: 'Add at least one source',
          }),
        };
      if (d.chain.includes('soulseek') && !d.slskd.connected)
        return {
          ok: false,
          reason: t('onboarding.plan.gate.connectSlskd', {
            defaultValue: 'Connect slskd, or remove Soulseek',
          }),
        };
      if (d.chain.includes('deezer_dl') && !d.deezerArl.trim())
        return {
          ok: false,
          reason: t('onboarding.plan.gate.deezerArl', {
            defaultValue: 'Paste your Deezer ARL, or remove Deezer',
          }),
        };
      return { ok: true };
    }
    case 'metadata':
      if (
        d.catalogue === 'spotify' &&
        !(d.spotify.clientId.trim() && d.spotify.clientSecret.trim())
      )
        return {
          ok: false,
          reason: t('onboarding.plan.gate.spotifyKeys', {
            defaultValue: 'Spotify as the catalogue needs its app keys',
          }),
        };
      return { ok: true };
    default:
      return { ok: true };
  }
}

export function serverLabel(kind: Draft['server']['kind']): string {
  switch (kind) {
    case 'plex':
      return 'Plex';
    case 'jellyfin':
      return 'Jellyfin';
    case 'navidrome':
      return 'Navidrome';
    case 'music_assistant':
      return 'Music Assistant';
    case 'soulsync':
      return 'SoulSync';
    default:
      return 'a server';
  }
}

/** the values a server's own config section takes */
export function serverConfig(s: Draft['server']): Record<string, string> {
  let config: Record<string, string>;
  switch (s.kind) {
    case 'plex':
      config = { base_url: s.url.trim(), token: s.token.trim() };
      break;
    case 'jellyfin':
      config = { base_url: s.url.trim(), api_key: s.apiKey.trim() };
      break;
    case 'navidrome':
      config = { base_url: s.url.trim(), username: s.username.trim(), password: s.password };
      break;
    case 'music_assistant':
      config = { base_url: s.url.trim(), token: s.token.trim() };
      break;
    default:
      return {};
  }
  return withoutBlanks(config);
}

/**
 * A blank value is never written (#2607). A draft restored after "Finish
 * later" or a second run of the flow comes back with every secret blanked
 * (they never touch storage), and saving it wrote '' over the token, key or
 * password the server already had, so the media server read as not set up.
 */
function withoutBlanks(config: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(config).filter(([, value]) => value !== ''));
}

export function downloadSourceConfig(chain: SourceId[]): Record<string, unknown> {
  if (chain.length === 1) return { mode: chain[0] };
  return { mode: 'hybrid', hybrid_order: [...chain] };
}

/**
 * The one /api/settings payload the ready step saves. Only what the user
 * chose is in it, so a skipped step leaves the install's own defaults alone.
 */
export function buildSettingsPatch(d: Draft): Record<string, Record<string, unknown> | string> {
  const patch: Record<string, Record<string, unknown> | string> = {};
  const music = hasMusic(d.purposes);
  const rows = folderRows(d.purposes);
  const set = (section: string, values: Record<string, unknown>) => {
    const prev = (patch[section] as Record<string, unknown> | undefined) ?? {};
    patch[section] = { ...prev, ...values };
  };
  // setup is under way until the ready step completes it: the download
  // source written below would otherwise read as a finished setup, and the
  // saves after this one were refused with profile_required (#2598)
  set('setup', { in_progress: true });

  if (d.server.kind) {
    patch.active_media_server = d.server.kind;
    if (d.server.kind !== 'soulsync') set(d.server.kind, serverConfig(d.server));
  }

  if (rows.includes('download') && d.folders.download.trim())
    set('soulseek', { download_path: d.folders.download.trim() });
  if (music && d.folders.library.trim())
    set('soulseek', { transfer_path: d.folders.library.trim() });
  if (music && d.folders.staging.trim()) set('import', { staging_path: d.folders.staging.trim() });
  if (rows.includes('podcasts') && d.folders.podcasts.trim())
    set('podcasts', { download_path: d.folders.podcasts.trim() });
  if (rows.includes('audiobooks') && d.folders.audiobooks.trim())
    set('audiobooks', { download_path: d.folders.audiobooks.trim() });

  if (music) {
    if (d.chain.length) set('download_source', downloadSourceConfig(d.chain));
    if (d.chain.includes('soulseek'))
      set(
        'soulseek',
        withoutBlanks({ slskd_url: d.slskd.url.trim(), api_key: d.slskd.apiKey.trim() }),
      );
    if (d.chain.includes('deezer_dl') && d.deezerArl.trim())
      set('deezer_download', { arl: d.deezerArl.trim() });
    set('metadata', { fallback_source: d.catalogue });
    if (d.spotify.clientId.trim() && d.spotify.clientSecret.trim())
      set('spotify', {
        client_id: d.spotify.clientId.trim(),
        client_secret: d.spotify.clientSecret.trim(),
      });
    if (d.listenbrainz.token.trim()) set('listenbrainz', { token: d.listenbrainz.token.trim() });
    if (d.lastfm.apiKey.trim())
      set('lastfm', { api_key: d.lastfm.apiKey.trim(), username: d.lastfm.username.trim() });
  }

  if (hasVideo(d.purposes)) {
    const p = d.video.prowlarr;
    if (p.url.trim() && p.apiKey.trim())
      set('prowlarr', { url: p.url.trim(), api_key: p.apiKey.trim() });
    const c = d.video.client;
    if (c.url.trim()) {
      if (c.kind === 'qbittorrent')
        set('torrent_client', {
          type: 'qbittorrent',
          url: c.url.trim(),
          username: c.username.trim(),
          password: c.password,
        });
      else set('usenet_client', { type: 'sabnzbd', url: c.url.trim(), api_key: c.apiKey.trim() });
    }
  }
  return patch;
}

/** POST /api/video/downloads/config, or null when the video side wasn't picked */
export function buildVideoDownloadConfig(d: Draft): Record<string, unknown> | null {
  const video = hasVideo(d.purposes);
  const youtube = d.purposes.includes('youtube');
  if (!video && !youtube) return null;
  const out: Record<string, unknown> = {};
  if (video) {
    if (d.folders.movies.trim()) out.movies_path = d.folders.movies.trim();
    if (d.folders.tv.trim()) out.tv_path = d.folders.tv.trim();
    if (d.video.client.url.trim())
      out.download_mode = d.video.client.kind === 'qbittorrent' ? 'torrent' : 'usenet';
  }
  if (youtube && d.folders.youtube.trim()) out.youtube_path = d.folders.youtube.trim();
  return Object.keys(out).length ? out : null;
}

/** POST /api/games/settings, or null when Games wasn't picked or nothing was filled */
export function buildGamesSetupPayload(d: Draft): Record<string, string> | null {
  if (!hasGames(d.purposes)) return null;
  const out: Record<string, string> = {};
  if (d.folders.games.trim()) out.library_folder = d.folders.games.trim();
  if (d.games.igdbClientId.trim()) out.igdb_client_id = d.games.igdbClientId.trim();
  if (d.games.igdbClientSecret.trim()) out.igdb_client_secret = d.games.igdbClientSecret.trim();
  if (d.games.screenscraperUser.trim()) out.screenscraper_user = d.games.screenscraperUser.trim();
  if (d.games.screenscraperPassword) out.screenscraper_password = d.games.screenscraperPassword;
  return Object.keys(out).length ? out : null;
}

export function formatBytes(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return '';
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v >= 10 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}
