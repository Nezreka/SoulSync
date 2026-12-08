/**
 * The release notes, in one place (plan 4.7). Two readers:
 *
 *   - What's new in the help sheet (whats-new.tsx): `items`, newest first,
 *     each with Show me when it has a page or an anchor.
 *   - The release modal behind the sidebar's version button
 *     (release-modal.tsx, opened by downloads.js showVersionInfo): the
 *     headline, summary, items as highlights, every feature line, earlier.
 *
 * The vanilla side can read them from window.SoulSyncReleaseNotes, which
 * installReleaseNotes() publishes (and announces with ss:release-notes-ready).
 * mountHelpHost() calls it as the bundle starts.
 *
 * At release time, edit only this file:
 *   1. Replace RELEASES[0] with the new version: its month, headline,
 *      summary and features (the modal), and its items (What's new, one per
 *      shipped thing, from pr.md).
 *   2. Fold the previous release into `earlier` (one line in What's new,
 *      one "Earlier in X.Y.Z" section in the modal). Keep the current
 *      release only, never a growing backlog.
 * A release whose version is above the running build stays hidden until the
 * build catches up, so notes can land before the version bump.
 *
 * No em or en dashes in the copy.
 */

import type { IconName } from './icons';

export interface ReleaseItem {
  title: string;
  desc: string;
  /** the release modal's glyph for it (icons.tsx); a spark when left out */
  icon?: IconName;
  /** a page id (help/page.ts), e.g. 'library', 'video-discover': Show me opens it */
  page?: string;
  /** a data-tour anchor (tours/anchors.ts): Show me spotlights it */
  anchor?: string;
}

export interface Release {
  version: string;
  /** "November 2026" */
  month: string;
  /** one line, sentence case: the What's new header and the modal's title */
  headline: string;
  /** the modal's paragraph under the headline */
  summary: string;
  /** the modal's full list, behind Every change */
  features: string[];
  usage_note?: string;
  /** What's new, one per shipped thing */
  items: ReleaseItem[];
  /** the releases before this one, in a line each place */
  earlier?: {
    /** What's new's last row */
    desc: string;
    /** the modal's last row, "Earlier in 3.6.6" */
    version: string;
    summary: string;
  };
}

export const RELEASES: Release[] = [
  {
    version: '3.7.2',
    month: 'December 2026',
    headline: 'Ratings and reviews, music news, charts, concerts near you and Resume or Start over',
    summary:
      'Everyone on your server can rate and review what they watch and listen to. Discover gets one row up top for Discover, Charts and News, plus concerts near you. The player learns Resume or Start over, YouTube progress and autoplay, richer person pages, and collections as their own Home and Guide rows. Servers behind CGNAT get a guided way in through Tailscale or a Cloudflare Tunnel, and the whole server backs up and restores from one file.',
    features: [
      'Light, dim, dark, OLED and twelve more themes on every page and in the player, per profile, with dark as the default.',
      'Smart background work: song analysis, loudness and preview thumbnails run when the server is quiet and step aside while you watch.',
      'Auto quality picks the copy and quality for the screen and connection, and the admin decides whether 4K is converted.',
      'One Downloads page: sources, clients, indexers, library downloads, policies and filtering (#2415).',
      'Ratings and reviews: half stars and reviews on anything the player plays, the server score on title pages, Rate beside Watchlist, and a quick "how was it?" at the credits that fades after 30 seconds.',
      'Resume or Start over on title pages, in the player and in menus, with an optional ask every time.',
      "YouTube: watched bars, marking videos and channels watched, and autoplay into the channel's next video.",
      'Person pages with up next from their work, every photo, the filmography by department, who they work with and Follow.',
      'Collections can show on Home and in the Guide, and Report issue sits on every title page.',
      "Discover, Charts and News in one row: your country's charts with how each moved, music news matched to your artists, concerts near you, Further out, blocked genres, smarter mix recipes and a release calendar.",
      "Remote access behind CGNAT: Settings > Devices says why the outside can't reach you, with guided Tailscale and Cloudflare Tunnel setup. The app works remotely without waiting on Let's Encrypt.",
      'The whole server in one backup file with a checked restore, a Tasks view of every background worker, outside services that pause cleanly when they go down, and Problems in Help.',
      "Security: confirm it's you for sensitive changes, your own API keys per profile, auth proxy profiles and OIDC sign-out.",
      'Shared playlists, coming from Lidarr, read-only library folders, one music queue across your devices, and no more rescans every time something reads a file.',
      'Use a file I have: link a file you already own to a wanted song, checked by its fingerprint first. Switching an album to another edition can retag its files, with a preview and undo.',
      "ALAC, AIFF, WMA and other songs a browser can't decode now play, converted once and kept, and bilingual lyrics show the translation under each line.",
      "A fuller Requests page: who asked, who approved, quality profile, library, seasons, source, sorting, filters and each request's history (#2416).",
      'Watched bars and checks on movie, episode and YouTube cards across Home.',
      "Fixes across #2387 to #2453, one writer for your music files (#2449), EPs and compilations that keep their album (#2451), season packs with a site in the title tag (#2450), the Update yt-dlp button on installs built with uv (#2452), torrent and usenet clients whose type was never saved (#2453), episodes wished from the player with their show poster and the player showing what is already wanted, a Top 10 and top rated rows weighed by votes, playlist covers in the app, a show your media server split in two counted as one, no explicit album art on mix covers for kids, Whisper lyrics (#2427), unowned songs in music apps (#2422 to #2425), release dates players can read (#2426), including download clients per library (#2336), AcoustID keys (#2390, #2404, #2411), Feishin's jukebox error (#2412), WAV and AIFF in the browser (#2417), Deezer export (#2419), whole Tidal albums (#2443), a fairer lossless check (#2444), Whisper lyrics that hear singing and use the GPU (#2442, #2448), mirrored playlists that refresh daily (#2308), last played, faster first loads, shorter database locks, the music app play queue (#2421), Deezer placeholder artists (#2420) and one decision for artist credits (#2153, #2372).",
    ],
    items: [
      {
        title: 'Light mode and themes',
        icon: 'spark',
        desc: 'Light, dim, dark, OLED and twelve more, from Nord and Catppuccin to Synthwave and Game Boy, on every page and in the player, picked per profile. Dark stays the default and looks exactly as it did.',
        page: 'dashboard',
      },
      {
        title: 'Smart background work',
        icon: 'pulse',
        desc: 'Song analysis, loudness, intros and credits, and preview thumbnails run when the server is quiet and step aside while someone watches. Settings shows what runs, live.',
        page: 'settings',
      },
      {
        title: 'Auto quality',
        icon: 'film',
        desc: 'The player picks the copy and quality for your screen and connection and steps down when it stalls. You decide whether 4K is ever converted.',
        anchor: 'shell.open-player',
      },
      {
        title: 'One place for downloads',
        icon: 'sliders',
        desc: 'Downloads settings are Sources, Clients, Indexers, Library Downloads, Policies and Filtering, with a client and folder per library. Nothing was lost, it moved (#2415).',
        page: 'settings',
      },
      {
        title: 'Ratings and reviews',
        icon: 'star',
        desc: 'Half stars and reviews on movies, shows, episodes, albums, songs and audiobooks, shared with your server. Rate sits beside Watchlist, title pages show the server score and how the stars fall, and your ratings shape your music taste.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Resume or Start over',
        icon: 'refresh',
        desc: 'A title you are partway through offers Resume and Start over side by side. Start over keeps your old spot until you have really moved on, and a profile setting can ask every time.',
        anchor: 'shell.open-player',
      },
      {
        title: 'YouTube that plays on',
        icon: 'play',
        desc: "YouTube cards show how far you got, videos and whole channels can be marked watched, and a finished video plays on into the channel's next one.",
      },
      {
        title: 'Person pages, collections and Report issue',
        icon: 'user',
        desc: 'Person pages show everything about someone, each collection can be its own Home row or Guide channel, and any title page can report an issue with the copy it is about.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Discover, Charts and News',
        icon: 'chart',
        desc: "One row up top: your country's most played with how each moved, music news matched to your artists, and concerts near you by artists you watch, own or play.",
        page: 'discover',
      },
      {
        title: 'Further out, blocked genres and mix recipes',
        icon: 'compass',
        desc: 'Artists one step past your recommendations, genres you never want recommended, and mix recipes with deep cuts, new releases, charts and a set day and hour.',
        page: 'discover',
      },
      {
        title: 'Remote access behind CGNAT',
        icon: 'globe',
        desc: "A redesigned Settings > Devices says in one line whether your devices can reach this server from outside, and if not why and what to do, with guided Tailscale and Cloudflare Tunnel setup. The app now works remotely without waiting on Let's Encrypt.",
        page: 'settings',
      },
      {
        title: 'One-file backups, Tasks and Problems',
        icon: 'archive',
        desc: 'Back up the whole server to one file and restore it with every file checked, see every background worker in Settings > System > Tasks, and find grouped warnings in Help > Problems.',
        page: 'settings',
      },
      {
        title: "Confirm it's you and your own API keys",
        icon: 'shield',
        desc: 'Sensitive changes ask for your password or PIN once every 15 minutes, each profile can make its own API keys, and auth proxy and OIDC sign-in grow up.',
        page: 'settings',
      },
      {
        title: 'Shared playlists and library tools',
        icon: 'list',
        desc: 'Share a playlist with other profiles, skip counting plays from a sleep playlist, bring in a Lidarr setup, keep folders read-only, and revert a cover to its original.',
        page: 'library',
      },
      {
        title: 'Use a file I have, and edition retags',
        icon: 'tag',
        desc: 'Link a file you already have to a wanted or missing song, checked by its fingerprint before anything moves. Switching an album to another edition shows the tag changes per file, writes them, and can be undone.',
        page: 'library',
      },
      {
        title: 'Sonic Adventure and radio from any song',
        icon: 'music',
        desc: 'Pick where to end and the player app plays the way there, song by song, from the sound of your music. A song the analysis has not reached yet is analysed on the spot, so a radio or a journey starts from any song.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Tags where every player reads them',
        icon: 'sliders',
        desc: 'Composer, grouping, key, compilation and the other credits go into the standard tags, and repair jobs fix the library while Re-tag writes the files, so hand-tagged files and locked albums are respected (#2449). Lyrics from Whisper can transcribe just the vocals.',
        page: 'library',
      },
      {
        title: 'Every song plays in the browser',
        icon: 'music',
        desc: "ALAC, AIFF, WMA and other files a browser can't decode are converted once and kept, so seeking works and the next play starts at once. Bilingual lyrics show the translation under each line.",
        anchor: 'shell.open-player',
      },
      {
        title: 'Download pacing per source',
        icon: 'pulse',
        desc: 'Give Qobuz, Tidal, Deezer or another streaming source a cooldown between song starts (off by default). In hybrid mode the next source takes over while one cools, and a song only that source has waits in line and starts by itself.',
        page: 'settings',
      },
      {
        title: 'A fuller Requests page',
        icon: 'inbox',
        desc: 'Each request shows who asked and when, who approved or last changed it, its quality profile, library, seasons and source, with sorting, filters and a history of what happened to it (#2416).',
        page: 'requests',
      },
      {
        title: 'Watched bars on Home',
        icon: 'film',
        desc: 'Movie, episode and YouTube cards on Home and every row show how far you got, and a check once watched. A rewatch shows the bar.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Fixes',
        icon: 'wrench',
        desc: "Download clients per library (#2336), AcoustID keys (#2390, #2404, #2411), Feishin's jukebox error (#2412), WAV and AIFF in the browser (#2417), season buttons on phones (#2418), Deezer playlist export (#2419), the music app play queue (#2421), Deezer placeholder artists (#2420), artist credits that get one decision (#2372), last played that stays put, faster first loads, shorter database locks, private torrents downloaded whole, Whisper lyrics that hear singing (#2448), whole Tidal albums (#2443), a fairer lossless check (#2444), manual wishlist runs that check your library (#2445), and settings cleanups across #2387 to #2448.",
        page: 'library',
      },
    ],
    earlier: {
      desc: '3.7.1 brought Live TV and DVR, GPU transcoding, AI subtitles, Sonic Radio, reactions and Send to, Plex-style title pages and the Player App 0.6.2.',
      version: '3.7.1',
      summary:
        'SoulSync tuned Live TV with DVR rules, transcoded on your GPU with HLS quality switching, wrote AI subtitles, analyzed music for Sonic Radio, and gained reactions, Send to, Plex-style title pages and the Player App 0.6.2.',
    },
  },
];

// ── versions ────────────────────────────────────────────────────────────

/** "3.6.7" vs "3.6.10" vs "3.6.7+abc": negative when a is older. Missing parts are 0. */
export function compareVersions(
  a: string | null | undefined,
  b: string | null | undefined,
): number {
  const parse = (s: string | null | undefined) =>
    String(s || '0')
      .replace(/^v/i, '')
      .split('+')[0]
      .split('.')
      .map((n) => parseInt(n, 10) || 0);
  const pa = parse(a);
  const pb = parse(b);
  for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
    const diff = (pa[i] || 0) - (pb[i] || 0);
    if (diff !== 0) return diff;
  }
  return 0;
}

/** newest first, without any release still above the running build */
export function releasedNotes(build?: string | null): Release[] {
  const sorted = [...RELEASES].sort((a, b) => compareVersions(b.version, a.version));
  if (!build) return sorted;
  return sorted.filter((r) => compareVersions(r.version, build) <= 0);
}

/** the release the running build should talk about; null only with an empty file */
export function currentRelease(build?: string | null): Release | null {
  return releasedNotes(build)[0] ?? RELEASES[0] ?? null;
}

/** the version the sidebar's button shows, "v3.6.7" → "3.6.7" */
export function buildVersionFromPage(): string | null {
  if (typeof document === 'undefined') return null;
  const text = document.querySelector('.version-button')?.textContent?.trim() ?? '';
  return /^v?\d/.test(text) ? text.replace(/^v/i, '') : null;
}

// ── the window bridge ───────────────────────────────────────────────────

export const RELEASE_NOTES_READY = 'ss:release-notes-ready';

export interface ReleaseNotesBridge {
  releases: Release[];
  /** the newest release at or below the build (the button's version when omitted) */
  latestVersion: (build?: string | null) => string | null;
}

declare global {
  interface Window {
    SoulSyncReleaseNotes?: ReleaseNotesBridge;
  }
}

export function installReleaseNotes(): void {
  if (typeof window === 'undefined') return;
  const build = (b?: string | null) => b ?? buildVersionFromPage();
  window.SoulSyncReleaseNotes = {
    releases: RELEASES,
    latestVersion: (b) => currentRelease(build(b))?.version ?? null,
  };
  window.dispatchEvent(new CustomEvent(RELEASE_NOTES_READY));
}
