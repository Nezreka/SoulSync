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
    version: '3.7.4',
    month: 'December 2026',
    headline:
      'Games from your server, a Soul City screensaver, hero previews and a smarter converter',
    summary:
      'SoulSync gets a third side: a games library with verified ROMs, search and downloads, and games that stream from your server to a browser or TV with a controller, co-op, handoff and spectating, while game mode moves background work out of the way. The player gets a screensaver city that follows the seasons and holidays, previews that play when you rest on a title, quality badges and HEVC up to 4K. The live TV guide is built on the server, a side you do not use no longer loads, every running job shows in one Activity view, chat is rebuilt and translations arrive.',
    features: [
      'Games: a library, search, downloads, wishlist, watchlist, requests, issues, automations and settings, with ROMs verified against No-Intro and Redump DATs, IGDB and ScreenScraper art, multi-disc games as one game and studio pages.',
      'Games stream from the server through libretro cores over WebRTC, with USB or Bluetooth controllers, quick chat, co-op, handoff and Instant Resume. 3D cores like PS2, N64, Dreamcast and GameCube render on the GPU, and the Windows game host installs in one click.',
      'PS3, Xbox and Xbox 360, experimental: RPCS3, xemu and Xenia Edge run on Vulkan, firmware and BIOS are checked, and every games page knows the three consoles, with their own logos.',
      'Anyone can watch a live game from Watching now on any device, within their age rating.',
      'Game mode pauses heavy and medium background work while a game streams, and live games show in Server Activity, where Stop game saves Instant Resume and the memory card before it ends.',
      'Batocera and RomM collections are indexed in place, read only (#2738 to #2742), and gamelist.xml or RomM metadata comes in with source priority and field locks (#2776 to #2781). Saves and the games database ride along with backups.',
      'The Soul City screensaver for the player and TV apps, with city, sea and voyage scenes. The city follows the season, and holidays run two weeks around the day: Christmas Dec 18 to 28, New Year fireworks Dec 29 to Jan 4, plus Halloween and Thanksgiving.',
      'Hero previews on the TV home: the 30 seconds before your resume point, Previously from the episode you watched last, or the trailer. Downloaded YouTube videos get one too, and a continue watching clip that cannot play as it is gets a light 720p conversion.',
      'Mark watched or unwatched at every level, from an episode to a whole show or podcast, and both reset the resume point, on Plex too.',
      'Quality badges with the player controls: resolution, HDR, sound and direct or converted.',
      'The converter sends HEVC to devices that decode it, up to 4K with HDR10 and HLG kept, adds a 2160p auto quality rung, and steps a 4K conversion that cannot keep up down to 1080p next time.',
      'The live TV guide is built on the server for every app, with logos, marks, category colours, filters, group access, a resizable column, playback settings and stats, and a Favorite channels row (#2664, #2665, #2667, #2672 to #2674, #2691 to #2701, #2709 to #2714, #2727 to #2729).',
      "A side you don't use doesn't load at all: its workers never start, its rows leave every home, and turning it back on needs no restart (#2783).",
      'One Activity view of running jobs and recent history from every job system, from any page (#2769).',
      'Chat is rebuilt in React, rooms, DMs, the Arcade, the jukebox and Watch Together included.',
      'Translations with i18next and drop-in language packs, a language picker in Appearance, and Russian to start. Thanks @fenihx (#2386).',
      'A personal library on the shared pool, so a profile can see only its own music (#2652), and Best copy plays the better file of a recording you own twice (#2679).',
      'Server Comparison puts SoulSync next to your media server (#2722, #2723), every finding type has a Fix automatically switch with Fix all safe taking only what fixes itself (#2789), and a maintenance job can apply its safe fixes after its scan (#2761).',
      'Misfiled song repair moves a song into the album it belongs to, previewed and approved one at a time. Thanks @waddlesmcsqueezy (#2562).',
      "Artist IDs stay with the right artist, with a new Provider ID Check job (#2762, #2784, #2786), and album tracks with no MusicBrainz release ID take their album's so Navidrome stops splitting albums.",
      "Collections show the server's own poster, with an art source per collection and Refresh artwork from server (#2790, #2791, #2792).",
      'An automatic sync that would wishlist more than 200 new songs asks first, and a playlist can take back what its syncs put on your Wishlist in one go.',
      'One interactive search wherever it opens (#2751), and a failed task retries inside its batch. Thanks @nick2000713 (#2704, #2788).',
      'Video libraries each get their own view and scans (#2655), renames with a preview and moving one copy (#2656, #2660), and the Wishlist says which library a title goes to (#2657).',
      'Whole video packs match or place at once (#2755), and pack naming, ranking and anime numbering are fixed (#2747 to #2750, #2763, #2764).',
      "ReadMeABook requests say so, approved books are searched right away, cancels are taken back, and admins see every profile's wanted books (#2632 to #2637, #2640, #2641, #2648). An imported M4B carries its Audible ASIN (#2647).",
      'Big libraries keep up: repair jobs, Library Re-tag, shorter write locks, streaming downloads that finish and a Wishlist that favours never-tried tracks. Thanks @rogerr90 (#2638, #2639, #2680 to #2683, #2702, #2800 to #2803).',
      'Naming fixes thanks to @DCFrost (#2798), Fix all in the right library thanks to @FlorisWarmenhoven (#2796), Cyrillic titles in Daily Mix thanks to @kytmanov (#2787), and the movie Get panel in sync with the Wishlist thanks to @KumarPriyam123 (#2724).',
      'Game downloads stop when they should: each wish gets 8 tries and never grabs the same release twice, a verified game closes its wish, PC releases are never taken for a console, failed downloads clean up after themselves, and an emergency stop pauses grabs if 30 start in 10 minutes. Wish attempts shows why a wish stopped.',
      'PS3 and Xbox 360 updates and DLC are kept once and linked into each profile, saves untouched (#2812).',
      'A cleaner games home: owned systems as compact rows, Recently imported one card per game, art on every card, counts on the games sidebar and a Downloads list that pages.',
      "Cards in the player show the picture made for their shape: the episode's own still in Continue Watching, the episode on now in Live TV, and a poster shown whole when it's the only picture (#2819).",
      'The player starts fast on big libraries, and login and status always answer while heavy pages build (#2816).',
      "The player's styles always load (#2817), sidebar counts read clearly in every colour scheme (#2822), and requests that need you turn amber (#2821).",
      'Files renamed outside SoulSync are found again, dead records fold into their live twin, Song analysis only rests when a folder is gone, and Re-tag and File Tags Differ no longer undo each other.',
      'A music folder you removed on purpose can be written off after a preview, from Settings or Tools (#2827), and the Wishlist page loads at once on a big wishlist (#2649).',
      "More edition patterns group (#2809), $media names each disc's format (#2810, thanks @DCFrost), movie editions survive renames (#2811, thanks @musaaak) and ListenBrainz takes plays again (#2818, thanks @fuzzcrash).",
      'Video fixes: anime [Group] tags (#2823), torrents whose folder differs from their name (#2824), seeding torrents removed at their goal (#2825, #2828, thanks @inanitynoupcase) and full movie titles in $title (#2826).',
      'One data folder for everything: the video and audiobook databases, the encryption key, the player cache, profile pictures, playlist covers, game saves and every backup now live beside the music database, and files an older version left in the app folder are moved there at start, checked and never overwritten. A native install whose update replaced the app folder no longer comes back empty.',
      'Fixes across #2642 to #2830: one file is one movie card (#2642, #2661), wishes at cutoff come off (#2644), a big Wishlist loads (#2689, #2690, #2705 to #2707), each scan kind keeps when it last finished (#2721), an empty playlist suggests from what you play (#2726), hearts on unowned songs (#2753, #2754), and the server playlist compare scroll (#2806).',
    ],
    items: [
      {
        title: 'Games',
        icon: 'play',
        desc: 'A third side with a library, search, downloads, wishlist and requests. ROMs are verified against No-Intro and Redump, and art comes from IGDB and ScreenScraper.',
        page: 'games-dashboard',
      },
      {
        title: 'Play from your server',
        icon: 'bolt',
        desc: 'Games stream from the server to a browser or TV with a controller, co-op, handoff and Instant Resume, PS2 and GameCube included, plus PS3, Xbox and Xbox 360 to try. Anyone can watch a live game.',
        page: 'games-dashboard',
      },
      {
        title: 'Game mode',
        icon: 'pulse',
        desc: 'Background work steps aside while a game streams, and live games show in Server Activity with Stop game that saves first.',
        anchor: 'shell.activity',
      },
      {
        title: 'Your collection where it sits',
        icon: 'folder',
        desc: 'Index a Batocera or RomM collection in place, read only, and bring in its gamelist or RomM metadata with locks (#2738 to #2742, #2776 to #2781).',
        page: 'games-dashboard',
      },
      {
        title: 'Soul City',
        icon: 'star',
        desc: 'A screensaver for the player and TV apps. The city follows the seasons, and holidays run two weeks around the day.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Hero previews',
        icon: 'film',
        desc: 'Rest on a title on the TV home and it plays: where you stopped, Previously, or the trailer.',
      },
      {
        title: 'Watched, everywhere',
        icon: 'check',
        desc: 'Mark a film, episode, season, show, audiobook, YouTube video or podcast watched or unwatched, and the resume point follows.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Quality badges and HEVC',
        icon: 'sliders',
        desc: 'Badges with the controls say resolution, HDR, sound and direct or converted, and the converter sends HEVC up to 4K with HDR kept.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Live TV guide',
        icon: 'calendar',
        desc: 'Built on the server for every app, with logos, marks, filters, group access, stream stats and a Favorite channels row.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Sides that stay off',
        icon: 'shield',
        desc: "A side you don't use doesn't load at all, and comes back without a restart (#2783).",
        page: 'settings',
      },
      {
        title: 'One Activity view',
        icon: 'list',
        desc: 'Running jobs and recent history from every job system, from any page (#2769).',
        anchor: 'shell.activity',
      },
      {
        title: 'Chat, rebuilt',
        icon: 'chat',
        desc: 'Rooms, DMs, the Arcade, the jukebox and Watch Together, all on the new page.',
        page: 'chat',
      },
      {
        title: 'Translations',
        icon: 'globe',
        desc: 'Language packs and a picker in Appearance, with Russian to start. Thanks @fenihx (#2386).',
        page: 'settings',
      },
      {
        title: 'A library of your own',
        icon: 'user',
        desc: 'A profile can see only its own music on the shared pool (#2652), and Best copy plays the better file you own (#2679).',
        page: 'library',
      },
      {
        title: 'Repairs you choose',
        icon: 'wrench',
        desc: 'Fix automatically per finding type (#2789), Server Comparison (#2722), Provider ID Check (#2786) and misfiled song repair thanks to @waddlesmcsqueezy (#2562).',
        page: 'tools',
      },
      {
        title: 'Video libraries and packs',
        icon: 'film',
        desc: 'Each library its own view, scans and renames (#2655, #2656, #2660), and whole packs matched at once (#2755).',
        page: 'video-library',
      },
      {
        title: 'Fixes',
        icon: 'check',
        desc: 'Big library work thanks to @rogerr90 (#2800 to #2803), PRs from @nick2000713, @DCFrost, @FlorisWarmenhoven, @kytmanov and @KumarPriyam123, and fixes across #2632 to #2806.',
        page: 'library',
      },
    ],
    earlier: {
      desc: '3.7.3 brought Tagging v2, karaoke lyrics, AutoMix, paste a music link, a 10-band EQ, a new Year in Listening and Leaving Soon.',
      version: '3.7.3',
      summary:
        'Your files gained the full Picard field set with locks, previews and undo, the music player learned karaoke lyrics, AutoMix and a 10-band EQ, any music link became playable, and video gained Leaving Soon and a movie in two libraries.',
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
