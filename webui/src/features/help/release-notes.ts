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
    version: '3.7.3',
    month: 'December 2026',
    headline: 'Tagging v2, karaoke lyrics, AutoMix, paste a music link and a new Year in Listening',
    summary:
      'Your files now carry the full Picard field set, lyrics and the best cover, with per-field locks, a preview before every write and one-click undo, plus Tag Health and Make it perfect. The music player learns word-by-word lyrics with translation, AutoMix, song radio, a quality chip and a 10-band EQ, and a pasted Spotify, Tidal or YouTube link plays, wishes or downloads. Year in Listening is a whole new story. On the video side a movie can live in two libraries, Leaving Soon clears what nobody watches, and owned titles get Play buttons.',
    features: [
      'Tagging v2: every Picard field in MP3, FLAC, OGG, Opus, M4A and AIFF, lyrics in the file (plain, synced and word-by-word .lrc), the best cover with no upscales, classical work and movement, and a preferred script.',
      'Per-field locks and where each tag came from, a preview of every change before Re-tag writes, and one-click undo of recent batches.',
      'Tag Health scores each album 0 to 100, and Make it perfect fills missing fields, IDs, lyrics and art in the background, pausing for playback.',
      'Edits made in the album, artist and track forms can write to the files (off by default), and a Managed library preset turns on the recommended defaults.',
      'Karaoke lyrics: word-by-word fill, duets, translation under each line, romanisation, an offset editor that saves to the file, and opt-in online sources and AI translation.',
      'AutoMix: gapless albums, Smart Fades, DJ mode that matches tempo and key, the next mix point on the waveform, and Flow order for mixes and radio.',
      'Paste a Spotify, Apple Music, Tidal, Qobuz, Deezer, YouTube, SoundCloud, Bandcamp, MusicBrainz, Discogs or song.link URL into any search box to play, wish or download it.',
      'Now Playing has a quality chip, a 10-band EQ with per-device profiles and AutoEQ presets, a Play on menu, share links and an optional moving background. Albums get Featured on your playlists and You might also like.',
      'Song radio and Sonic Adventure on the web, like the app.',
      'Year in Listening is a new beat-synced story with music videos behind your top artist and song, trading cards, a quiz, a receipt and a keepsake card studio, and its soundtrack plays on iPhones (#2483).',
      'Kids profiles never reach an explicit or over-cap song, album or artist by any URL, checked over every media route.',
      'Admins can share the household weather with profiles that have no town, and the app shows it too.',
      'Finish together in a watch party starts where you left off, podcast episodes play in the apps, and audiobooks get a page in the players.',
      'Torrent and usenet releases grabbed from search are imported, with album grabs matched track by track.',
      'Search downloads import with no page open (#2518), files finish in a hidden staging folder so no half-done file reaches the library, and one shared status read per torrent client keeps the downloads page true (#2513, #2527).',
      'Mirrored playlists you can arrange yourself (#2506), and a playlist keeps its last sort and filter (#2511).',
      'More libraries after the secondary one, each with its own folder and rules: a genre (with the genre tree), words, music no metadata source knows, or holiday. Preview and Move file what you already have, and a move across drives never deletes an original until its copy is checked.',
      'The Library scrolls instead of paging (#2548), the top chart previews songs you do not own with add to playlist, wishlist and download on every song (#2545), and the whole number column plays in Search (#2547).',
      'A movie in two libraries (#2501), Leaving Soon (#2503), download cleanup with malware refusal and an ignore list (#2502), Play buttons on owned titles (#2525) and a hidden recycle bin (#2526).',
      'Video requests search on approval and say what they are doing (#2467, #2468, #2516, #2517), naming per library and resolution labels (#2466), a sort menu everywhere (#2469), page layouts per profile (#2498), overlay fixes and a rendered preview (#2490 to #2495), and music-only installs leave video alone (#2523).',
      "Music apps can show artists and albums you do not own (#2564) and an album's missing tracks (#2563), both on the fly, get On Repeat, blends, moods and Because You Listen To as playlists (#2566), and your own playlists can keep songs added or removed in Navidrome, Plex or Jellyfin apps (#2561).",
      'Suggested songs in Add songs on your playlists (#2550), a playlist popup that downloads or wishlists its songs (#2554), Discover playlists that open before they mirror (#2555), and ReplayGain that can wait for the night (#2553).',
      'Stream folders for .strm files and stream links (#2565), an opt-in audio language fallback with subtitles and a check after download (#2556), search from the video wishlist (#2560), and full screen that fits a 4:3 show (#2567).',
      'Backups get a folder of their own on another drive or a NAS and one number of copies kept for manual and scheduled backups (#2587, #2588), Download everything finishes on a busy library and can be cancelled (#2585, #2589), database backups run while a side is paused (#2586), and the Docker image carries SQLite 3.54.1 with the WAL reset fix (#2584).',
      "Artist cards say only what you still want, so a song you left out on purpose is not a gap, and Clean up the tracklist drops songs left from earlier matches beside an album's release.",
      "Keep only the songs you like: Stop wanting the missing songs in an album's menu takes the songs you don't have off your Wishlist for good, and they read not wanted in the tracklist (#2594).",
      "Audiobook requests made in ReadMeABook can be picked up and filled by SoulSync for the asker's profile, and ReadMeABook marks them available once its scan finds the book (#2592).",
      "Torrents you add to the download client yourself, in SoulSync's video category or a library's own, can be picked up, tracked on Downloads and imported like a grab (#2570).",
      "Sign in with Plex shows everyone in your Plex Home, asks for their PIN when they have one, and signs each person in to their own profile, never with the home admin's rights (#2612).",
      'Big installs stay quick: the Wishlist reads once and shares it, Discover warms the people using SoulSync and waits out the library upgrade, and startup backfills stop rescanning on every boot (#2613, #2614, #2615).',
      'ReadMeABook users map to profiles by their id, unmatched requests are held, stuck searching requests can be taken over, and the connection test counts what would import (#2602, #2604, #2605, #2606).',
      'Big libraries keep up: repair jobs read a chunk of albums at a time and resume after a restart, Navidrome updates stop re-reading the whole catalogue every hour, write locks are held for less time, and the Wishlist keeps moving. Thanks @rogerr90 (#2617 to #2623).',
      'No more hour-long hangs: the Wishlist cleanup checks a bounded batch per run, Give back saves before it fingerprints, a write left by a thread that ended is freed, the lock report goes to its own file, and a paused background ffmpeg ends after 15 minutes instead of staying frozen (#2625 to #2628, #2630).',
      'Fix All stops retrying the same findings forever: Re-identify findings count as skipped, findings for a file or album that moved on retire, and a dead cover link no longer comes back right after it was cleared (#2624).',
      "Fixes across #2454 to #2631: a crashed FlareSolverr session for Beatport gets a fresh one (#2629), Amazon enrichment needs a self-hosted T2Tunes to resume (#2631), the wrong-song check waits for your pick instead of retagging (#2609, #2610, #2611), a blocked Beatport points at FlareSolverr (#2608), a reopened setup keeps your saved secrets (#2607), the Requests button stays while anything is on the way (#2593), re-tag keeps a version word like (Instrumental) the library title leaves out (#2549), a preferred genre source (#2487), Deezer credits (#2486), a highest sample rate per quality target (#2481), 96 and 192 kHz fake lossless (#2482), the lossy copy for lossy downloads (#2496), quarantine deletes that settle the song (#2519), a slow slskd that isn't empty (#2500), Navidrome libraries and covers (#2480, #2520), unowned songs and guest artists in music apps (#2512, #2514, #2515), Lidarr-style names (#2454), no automatic disc folders (#2509), Plex's scan check (#2507), Cache health's Clean up now (#2478), Windows Plex paths on a Linux server (#2571), custom format scores per profile (#2455), conversion slots a paused player held (#2575), unowned music in apps (#2574), Re-tag switched off (#2576), a deleted song not downloaded again (#2591), deleted ListenBrainz playlists staying deleted (#2590), setup on a fresh install (#2578), lock contention on big libraries (#2579 to #2583), phone layouts (#2569) and a faster bell.",
    ],
    items: [
      {
        title: 'Tagging v2',
        icon: 'tag',
        desc: 'Every Picard field in every format, lyrics in the file, the best cover with no upscales, classical work and movement, and a preferred script for names.',
        page: 'library',
      },
      {
        title: 'Locks, preview and undo',
        icon: 'shield',
        desc: 'See which sources agreed on each tag and lock any field. Re-tag shows every change before it writes, and recent batches undo in one click.',
        page: 'library',
      },
      {
        title: 'Tag Health and Make it perfect',
        icon: 'check',
        desc: 'Each album gets a 0 to 100 score. Make it perfect fills missing fields, IDs, lyrics and art in the background, and a Managed library preset turns on the recommended defaults.',
        page: 'settings',
      },
      {
        title: 'Karaoke lyrics',
        icon: 'mic',
        desc: 'Word-by-word lyrics with duets, the translation under each line, romanisation and an offset editor that saves to the file. Online sources beyond LRCLIB and AI translation are opt-in.',
        anchor: 'shell.open-player',
      },
      {
        title: 'AutoMix',
        icon: 'wave',
        desc: 'Gapless albums, Smart Fades that trim dead air, and DJ mode that matches tempo and key. The waveform shows where the next song mixes in.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Paste a music link',
        icon: 'external',
        desc: 'Drop a Spotify, Tidal, Qobuz, YouTube, Bandcamp or other link into a search box. It says whether you own it and offers Play now, Add to wishlist or Download.',
        page: 'search',
      },
      {
        title: 'Quality chip and a 10-band EQ',
        icon: 'sliders',
        desc: 'Now Playing shows the format, bit depth and sample rate, and the EQ has per-device profiles and AutoEQ headphone presets. Albums get Featured on your playlists and You might also like.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Song radio on the web',
        icon: 'music',
        desc: 'Start radio on any song, or pick a song to end on and let Sonic Adventure play the way there, like the app.',
        anchor: 'shell.open-player',
      },
      {
        title: 'A new Year in Listening',
        icon: 'star',
        desc: 'A beat-synced story with music videos behind your top artist and song, trading cards, a quiz, a receipt and a keepsake card studio. The soundtrack plays on iPhones now (#2483).',
        page: 'stats',
      },
      {
        title: 'Kids profiles, locked down',
        icon: 'user',
        desc: 'A kids profile never reaches an explicit or over-cap song, album or artist by any URL, and every media route is checked so a new one is covered too.',
      },
      {
        title: 'Share the household weather',
        icon: 'globe',
        desc: 'Admins can give profiles with no town of their own the install sky and holidays. The app shows it too, and a member keeps their own town.',
        page: 'settings',
      },
      {
        title: 'Search grabs that import',
        icon: 'inbox',
        desc: 'Torrent and usenet releases picked in search are imported, album grabs file by file, and search downloads finish with no page open (#2518).',
        page: 'active-downloads',
      },
      {
        title: 'Cleaner, steadier downloads',
        icon: 'pulse',
        desc: 'Files finish in a hidden staging folder so nothing half done reaches the library, and one shared status read per torrent client keeps the downloads page true (#2513, #2527).',
        page: 'active-downloads',
      },
      {
        title: 'Arrange a mirrored playlist',
        icon: 'list',
        desc: 'Add songs or placeholders and drag them anywhere. Your songs and order survive every refresh while new source songs slot in (#2506).',
        page: 'sync',
      },
      {
        title: 'A movie in two libraries',
        icon: 'film',
        desc: 'A 1080p in Movies and a 4K in Movies 4K is in both, and each file answers for its own library (#2501).',
        page: 'video-library',
      },
      {
        title: 'Leaving Soon',
        icon: 'calendar',
        desc: 'Rules put titles on a dated list. Watching, requesting or Keep takes them off, and at the date they go to the recycle bin with undo. Off by default (#2503).',
        page: 'video-tools',
      },
      {
        title: 'Download cleanup',
        icon: 'shield',
        desc: 'Torrents holding a program are refused, slow downloads can move on, and orphaned downloads no client claims can be recycled (#2502).',
        page: 'video-downloads',
      },
      {
        title: 'Play buttons on owned titles',
        icon: 'play',
        desc: 'Owned movies, shows, seasons and episodes get Play or Resume on cards, title pages and the library grid (#2525).',
        page: 'video-library',
      },
      {
        title: 'Video requests that move',
        icon: 'flag',
        desc: 'An approval searches right away, a request says what it is doing and when it is searched next, and approved stays wanted (#2467, #2468, #2516, #2517).',
        page: 'video-requests',
      },
      {
        title: 'Music apps go further',
        icon: 'music',
        desc: "Artists and albums you don't own (#2564), an album's missing tracks (#2563), more Discover lists as playlists (#2566), and app edits kept on your playlists (#2561).",
        page: 'settings',
      },
      {
        title: 'Suggested songs',
        icon: 'compass',
        desc: 'Add songs on your playlist suggests songs by its artists and the ones like them, in your library and out of it (#2550).',
        page: 'sync',
      },
      {
        title: 'Stream folders',
        icon: 'film',
        desc: 'Point SoulSync at your .strm files and stream links: titles show Stream, and play from it when the file is out of reach (#2565).',
        page: 'settings',
      },
      {
        title: 'Audio language fallback',
        icon: 'flag',
        desc: 'Take the original audio with your subtitles when your language is not out, and check the file after download. All opt in (#2556).',
        page: 'settings',
      },
      {
        title: 'Backups of your own',
        icon: 'archive',
        desc: 'A backup folder on another drive, how many to keep, an export you can cancel, and SQLite 3.54.1 in Docker (#2584 to #2589).',
        page: 'settings',
      },
      {
        title: 'Plex Home sign in',
        icon: 'user',
        desc: 'Sign in with Plex shows everyone in your Plex Home and signs each person in to their own profile, with their PIN when they have one (#2612).',
        page: 'settings',
      },
      {
        title: 'Big libraries',
        icon: 'pulse',
        desc: 'Repair jobs, Navidrome updates, write locks and the Wishlist keep up on a library of a million files. Thanks @rogerr90 (#2617 to #2623).',
        page: 'library',
      },
      {
        title: 'Fixes',
        icon: 'wrench',
        desc: 'A preferred genre source (#2487), Deezer credits (#2486), sample rate caps (#2481), fake lossless at 96 and 192 kHz (#2482), the lossy copy (#2496), quarantine (#2519), a slow slskd (#2500), Navidrome folders and covers (#2480, #2520), music apps (#2512, #2514, #2515), a hidden recycle bin (#2526), the wishlist heart (#2551), genre findings (#2552), wishlist duplicates (#2557), video wishlist cards (#2559), Windows Plex paths (#2571), a deleted song not coming back (#2591), the Requests button (#2593), the wrong-song check waiting for your pick (#2609), Beatport and FlareSolverr (#2608), faster big installs (#2613 to #2615), Fix All that converges (#2624), no more hour-long hangs (#2625 to #2630), Amazon needing a self-hosted T2Tunes (#2631) and more across #2454 to #2631.',
        page: 'library',
      },
    ],
    earlier: {
      desc: '3.7.2 brought ratings and reviews, light mode and themes, music news, charts and concerts near you, Resume or Start over, remote access behind CGNAT and one-file backups.',
      version: '3.7.2',
      summary:
        'SoulSync gained ratings and reviews, light mode and sixteen themes, Discover, Charts and News, Resume or Start over, guided Tailscale and Cloudflare Tunnel setup, one-file backups and a fuller Requests page.',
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
