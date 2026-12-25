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
    version: '3.7.5',
    month: 'December 2026',
    headline:
      'Share links, friend servers, listening together, one radio everywhere and repairs to playlists, albums and IDs',
    summary:
      "SoulSync listens to how your library sounds now, and radio, mixes and suggestions all use it. You can share a film or an album with someone who has no account, link your server with a friend's, listen to music together and play your PC or PS5 on any screen. Playlists on Jellyfin change the way you asked, a song from any source lands on the one album it belongs to, one switch leaves only music, and the server needs far less memory. The first start checks your library once in the background: that takes a few minutes on a big one and never touches a file.",
    features: [
      'One-time share links for a film, show, season, episode, album or song, for people with no account: Play uses the link up, 24 hours to open it and 24 hours to watch, nothing is recorded, and an admin decides who can make them.',
      "Friend servers: link your SoulSync with a friend's by a code and visit each other's movies, shows and music on the web, Android and Roku, inside the age, speed and stream limits you each set. Nothing is shared until you tick it.",
      "Copies between friends, off until each admin turns it on: a title comes over about as fast as it plays, with daily limits and an upload cap, and the Wishlist can look at a friend's library.",
      'Listen together: one queue and one clock, everyone hears the same moment on their own device, and the host decides who adds songs.',
      "Sign in as an account in the player, with no list of everyone's profiles (#2846), and Watchlist sync with each person's own Plex, Jellyfin or Emby, with a preview first (#2845).",
      'Link a device with the short code on its screen, and a Devices page laid out for a house full of them: Paired, From outside, Apps and Friends, with a search and unpairing several at once.',
      "Your Discord status can show the song you're playing, and People here shows what someone else plays, only when they said so.",
      'One radio everywhere, from a song, album, artist or playlist: similar artists, sound, genre and what you play, in an order that flows. It starts within seconds and never ends.',
      'Sonic adventure shows the way from one song to another before it plays and saves as a playlist, Endless song repeats one without a seam, and the music keeps going when the queue runs out.',
      "Songs you don't have play too, in full when title, artist and length fit, else as a 30 second clip, with Get it beside them.",
      "Your other browsers show in the player: pause, skip, turn down or move the music here. Pick the speakers this browser uses, shuffle everything that matches, and play a download when it's ready.",
      'MilkDrop with 470 presets, band members and album credits, and skipping in a FLAC on an iPhone lands where you tapped.',
      'Songs played on a paired TV or phone reach your history, stats and scrobbles, and Last.fm and ListenBrainz get now playing from every player.',
      "Soul City has its motion back on the desktop, Android TV and Roku (#2924, #2929, #2938), and Toybox '98 replaces Sea and Voyage (#2945).",
      "Sounds of your library, mixes for right now, mixes you build with their songs shown first, and Don't learn my taste from this on a song, artist, playlist or mix (#2947).",
      'Search shows your own albums and songs first and finds umlauts, accents, symbols and titles in Japanese, Hindi and Thai. Cyrillic titles count as owned everywhere, thanks to @kytmanov (#2874 to #2882).',
      "A playlist changes on Jellyfin the way you asked, on every version from 10.8 to 12. Since 3.6.6 a changed playlist lost songs on 10.8, kept old ones on 10.9 and didn't change on 10.10.",
      'Renamed and moved files stay on their Jellyfin playlists, and your media server is asked for a scan once files have moved.',
      "A server that doesn't answer is no longer read as having no playlists, a namesake is never deleted, the playlist editor keeps the order, and your covers arrive on Jellyfin and Navidrome.",
      'One song under two names of its cut, like Sandstorm and Sandstorm (Radio Edit), counts as the same song when both are as long as each other. Live versions, remixes and extended mixes stay their own songs.',
      'Smart playlists fill themselves by your rules, several songs change at once with one Undo, playlists can be pinned and put in your own order, and suggestions by sound say why.',
      'Get another copy of a bad file from the playlist, delete a playlist with the songs it downloaded, import straight into My Playlists (#2921), and let Lidarr follow a playlist.',
      "A playlist that's deleted, private or signed out at its service says so on its card, and a refresh that only got half of it keeps your songs and their covers, thanks to @yolo-wuyou (#2871).",
      'One album gets one answer: album window, Deezer playlist, Spotify link, CSV, Wishlist retry, quarantine and media server all file a song on the same album, with the same credit, also while the source is down (#2974).',
      'Albums, songs and artists are matched by artist, title and length or year, not by title alone, and wrong IDs from before are put right once, at the first start.',
      'Releases split over everyone who sings on them go back under their own artist, thanks to @nick2000713 (#2972, #2975), and a song and its version with a guest stay two songs (#2946, #2949, #2950).',
      "Move the music here gives an alias' albums to the main artist (#2948), Artist merge review finds one artist under two names (#2868, #2923), and an album folder's name is never the artist (#2930).",
      'Other versions finds a release filed under the wrong artist, and plays, stars and ratings survive new tags and a new place on Navidrome (#2978).',
      'Files say their release group and kind of release, also without a MusicBrainz match (#2979, #2982), with twelve tag and match fixes thanks to @PfannkuchenWolf (#2951 to #2962) and Re-tag findings that close (#2853, #2890, #2935, #2965, thanks @chaitanya-y20).',
      "Every download is checked for damage in any format, a longer file AcoustID can't confirm tries the next one (#2870), and songs AcoustID has never heard of can skip Review (#2963, off by default).",
      'Force download really replaces the file, an upgrade has to be a real one (#2957), your own torrents are left alone, and WavPack and DSD are found and imported. An album downloads as one ZIP, and $date names a folder by the whole release date (#3001).',
      'Jackett beside Prowlarr (#2860), indexers ranked the way Prowlarr ranks them (#2858), yt-dlp that can keep itself up to date, and better Soulseek searches (#2885, #2958, #2971).',
      'The converter reads facts instead of guessing: burned-in subtitles, HDR to SDR, Dolby Vision, surround and bitrate limits (#2851, #2863, #2873). HEVC stays HEVC to the end of a film.',
      'Volume from 0 to 150% on a TV, a phone and a Roku, its own for video and for music. Dolby and DTS stay untouched at 100%. And with two copies of a film, you see the languages and subtitles of the one that plays.',
      "Season packs in another TMDB order (#2861), pack names and extras (#2857, #2862), files converted in place (#2864), and an episode whose import fails isn't downloaded again every hour (#2838).",
      "Collection Studio has groups, a list view, filters and the server's own order (#2912, #2913, #2942), shows progress while adopting (#2939) and reviews a Kometa setup from its config.yml (#2910, #2943).",
      'Make channels from exactly the shows, seasons, films and YouTube channels you pick, and holiday channels come and go by themselves.',
      'Remote play: pair a PC with Sunshine or Apollo, a PS5 or a PS4 and play it from the Games page, a TV or a phone (#2892 to #2894, #2909 to #2918).',
      'A PC streams in up to 4K with HDR and surround sound, a PS5 in HDR, both start quicker (#2995), and a PlayStation controller can be one on a PC, with its touchpad, motion and light (#2999). A DualSense rumbles in every game in Chrome on Windows too (#3000). Update the bridge in Settings > Library > Emulation & BIOS.',
      "Every game keeps its own save and memory card (#2977, #2986), backups hold the games and everyone's saves (#2983), and a restart or a shutdown keeps every player's place (#2984, #2985, #2988, #2989).",
      'Several versions of an emulator side by side with settings per game, co-op on one profile (#2981), and the whole games side reviewed: Super Nintendo games start again, PlayStation sticks and rumble work, and lists load faster (#2970, #2976).',
      'Music only is one switch in Customize, or SOULSYNC_MUSIC_ONLY=1: nothing of movies, audiobooks, podcasts and games runs or shows (#2973).',
      'A shorter menu with one place for each job and Undo on many of them, thanks to @LightD31 (#2933). Setup keeps passwords when you go back a step (#2859, #2872), and the library upgrade shows its progress in the bell.',
      'Admins by OIDC group when they sign in, thanks to @crossingdawn007 (#2903), and more pages in Russian thanks to @fenihx (#2919, #2920, #2934, #2967, #2969, #2990, #2992).',
      'Memory goes back to the system: 575 MB kept by a busy server became 51 (#2936), ext.to searches share one browser, and what a killed server left running is ended (#2980).',
      'Search stays quick while the library updates (76 s became 1.5 next to a busy server), and the video side keeps its database open, so clicking around takes about half as long (#2998).',
      'Big libraries: big reads next to busy threads went from 239 s to 0.8 s (#2816, #2649), a quality profile saves without locking the database (#2937), the duplicate review needs a fifth of the memory, thanks to @DCFrost (#2987), and @rogerr90 kept going on repairs, the Wishlist and MusicBrainz (#2895 to #2902, #2904 to #2908, #2926 to #2928, #2968).',
      "Music apps: songs start in every app again, thanks to @akshaytheflash (#2996), radio, links and search pages for artists you don't own (#2866, #2867, #2883, #2889), hearts under the artist's real name (#2868), missing pictures (#2887) and your own play counts.",
      'Fixes across #2838 to #3001: Wrong song no longer blocks the right copy (#2865), one wish no longer brings the whole album (#2782), Full cleanup leaves quarantine alone (#2848), Seerr declines take the wish back (#2922), New Release Found says which release (#2932), and Telegram sends the cover (#2941).',
    ],
    items: [
      {
        title: 'Share links',
        icon: 'external',
        desc: 'Send one film, show, album or song to someone with no account. Play uses the link up, and nothing they play is recorded.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Friend servers',
        icon: 'network',
        desc: "Link your server with a friend's and visit each other's libraries, inside the limits you set. Settings > Devices.",
        page: 'settings',
      },
      {
        title: 'Listen together',
        icon: 'user',
        desc: 'One queue and one clock: everyone hears the same moment, each on their own device.',
        anchor: 'shell.open-player',
      },
      {
        title: 'One radio everywhere',
        icon: 'wave',
        desc: 'Start it from a song, album, artist or playlist. It flows, starts within seconds and never ends.',
        page: 'library',
      },
      {
        title: 'Sounds of your library',
        icon: 'music',
        desc: "Your own songs sorted by how they sound, mixes for right now, and Don't learn my taste from this (#2947).",
        page: 'discover',
      },
      {
        title: 'Smart playlists',
        icon: 'sliders',
        desc: 'Rules that keep a playlist filled, several songs changed at once with Undo, pins and an order of your own.',
        page: 'sync',
      },
      {
        title: 'Playlists on your server',
        icon: 'refresh',
        desc: 'Jellyfin changes them the way you asked, on every version, renamed files keep their place, and covers arrive.',
        page: 'sync',
      },
      {
        title: 'One album, one answer',
        icon: 'folder',
        desc: 'Whichever way a song comes in, it lands on the album it belongs to (#2974). Wrong IDs from before are put right once.',
        page: 'library',
      },
      {
        title: 'Downloads you can trust',
        icon: 'shield',
        desc: 'Every file is checked for damage, a bad one tries the next, and your own torrents are left alone.',
        page: 'active-downloads',
      },
      {
        title: 'Your PC and PS5 on any screen',
        icon: 'play',
        desc: 'Pair a PC, a PS5 or a PS4 and play it from the Games page, a TV or a phone, a PC in up to 4K with HDR (#2995).',
        page: 'games-dashboard',
      },
      {
        title: 'Games keep your place',
        icon: 'check',
        desc: 'Every game has its own save and memory card, and a restart or shutdown saves first (#2985, #2986, #2989).',
        page: 'games-dashboard',
      },
      {
        title: 'Channels for the holidays',
        icon: 'calendar',
        desc: 'They come and go by themselves, and you can make your own from exactly what you pick.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Collection Studio',
        icon: 'film',
        desc: 'Groups, a list view and filters (#2942), and a Kometa review that starts from your config.yml (#2943).',
        page: 'video-tools',
      },
      {
        title: 'Music only',
        icon: 'gear',
        desc: 'One switch in Customize turns off movies, audiobooks, podcasts and games for the whole server (#2973).',
        page: 'settings',
      },
      {
        title: 'Lighter',
        icon: 'pulse',
        desc: 'Memory goes back to the system (#2936), big reads answer in under a second, and progress lives in the bell.',
        anchor: 'shell.notifications',
      },
      {
        title: 'Fixes',
        icon: 'wrench',
        desc: 'Thanks to @rogerr90, @kytmanov, @fenihx, @nick2000713, @LightD31, @DCFrost, @yolo-wuyou, @crossingdawn007, @chaitanya-y20 and @akshaytheflash, and to everyone who reported (#2838 to #3001).',
        page: 'tools',
      },
    ],
    earlier: {
      desc: '3.7.4 brought games that stream from your server, the Soul City screensaver, hero previews, HEVC up to 4K and a live TV guide built on the server.',
      version: '3.7.4',
      summary:
        'SoulSync got a third side: a games library with verified ROMs, and games that stream from your server to a browser or TV. The player learned hero previews, quality badges and HEVC up to 4K, the live TV guide moved to the server, a side you do not use stopped loading, and all your data moved into one folder.',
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
