/**
 * The release notes, in one place (plan 4.7). Two readers:
 *
 *   - What's new in the help sheet (whats-new.tsx): `items`, newest first,
 *     each with Show me when it has a page or an anchor.
 *   - The version modal behind the sidebar's version button (downloads.js
 *     showVersionInfo): the highlight sections built by modalSections().
 *
 * The vanilla side reads them from window.SoulSyncReleaseNotes, which
 * installReleaseNotes() publishes (and announces with ss:release-notes-ready).
 * mountHelpHost() calls it as the bundle starts, so the version button can be
 * clicked before anyone opens the help sheet.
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

export interface ReleaseItem {
  title: string;
  desc: string;
  /** a page id (help/page.ts), e.g. 'library', 'video-discover': Show me opens it */
  page?: string;
  /** a data-tour anchor (tours/anchors.ts): Show me spotlights it */
  anchor?: string;
}

export interface ModalSection {
  title: string;
  description: string;
  features: string[];
  usage_note?: string;
}

export interface Release {
  version: string;
  /** "November 2026" */
  month: string;
  /** one line, sentence case: the What's new header and the modal's first title */
  headline: string;
  /** the modal's paragraph under the headline */
  summary: string;
  /** the modal's bullets */
  features: string[];
  usage_note?: string;
  /** What's new, one per shipped thing */
  items: ReleaseItem[];
  /** the releases before this one, in a line each place */
  earlier?: {
    /** What's new's last row */
    desc: string;
    /** the modal's last section, "Earlier in 3.6.6" */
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
      "Fixes across #2387 to #2412, including download clients per library (#2336), AcoustID keys (#2390, #2404, #2411), Feishin's jukebox error (#2412) and wrong movie matches.",
    ],
    items: [
      {
        title: 'Ratings and reviews',
        desc: 'Half stars and reviews on movies, shows, episodes, albums, songs and audiobooks, shared with your server. Rate sits beside Watchlist, title pages show the server score and how the stars fall, and your ratings shape your music taste.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Resume or Start over',
        desc: 'A title you are partway through offers Resume and Start over side by side. Start over keeps your old spot until you have really moved on, and a profile setting can ask every time.',
        anchor: 'shell.open-player',
      },
      {
        title: 'YouTube that plays on',
        desc: "YouTube cards show how far you got, videos and whole channels can be marked watched, and a finished video plays on into the channel's next one.",
      },
      {
        title: 'Person pages, collections and Report issue',
        desc: 'Person pages show everything about someone, each collection can be its own Home row or Guide channel, and any title page can report an issue with the copy it is about.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Discover, Charts and News',
        desc: "One row up top: your country's most played with how each moved, music news matched to your artists, and concerts near you by artists you watch, own or play.",
        page: 'discover',
      },
      {
        title: 'Further out, blocked genres and mix recipes',
        desc: 'Artists one step past your recommendations, genres you never want recommended, and mix recipes with deep cuts, new releases, charts and a set day and hour.',
        page: 'discover',
      },
      {
        title: 'Remote access behind CGNAT',
        desc: "A redesigned Settings > Devices says in one line whether your devices can reach this server from outside, and if not why and what to do, with guided Tailscale and Cloudflare Tunnel setup. The app now works remotely without waiting on Let's Encrypt.",
        page: 'settings',
      },
      {
        title: 'One-file backups, Tasks and Problems',
        desc: 'Back up the whole server to one file and restore it with every file checked, see every background worker in Settings > System > Tasks, and find grouped warnings in Help > Problems.',
        page: 'settings',
      },
      {
        title: "Confirm it's you and your own API keys",
        desc: 'Sensitive changes ask for your password or PIN once every 15 minutes, each profile can make its own API keys, and auth proxy and OIDC sign-in grow up.',
        page: 'settings',
      },
      {
        title: 'Shared playlists and library tools',
        desc: 'Share a playlist with other profiles, skip counting plays from a sleep playlist, bring in a Lidarr setup, keep folders read-only, and revert a cover to its original.',
        page: 'library',
      },
      {
        title: 'Use a file I have, and edition retags',
        desc: 'Link a file you already have to a wanted or missing song, checked by its fingerprint before anything moves. Switching an album to another edition shows the tag changes per file, writes them, and can be undone.',
        page: 'library',
      },
      {
        title: 'Every song plays in the browser',
        desc: "ALAC, AIFF, WMA and other files a browser can't decode are converted once and kept, so seeking works and the next play starts at once. Bilingual lyrics show the translation under each line.",
        anchor: 'shell.open-player',
      },
      {
        title: 'Download pacing per source',
        desc: 'Give Qobuz, Tidal, Deezer or another streaming source a cooldown between song starts (off by default). In hybrid mode the next source takes over while one cools, and a song only that source has waits in line and starts by itself.',
        page: 'settings',
      },
      {
        title: 'Fixes',
        desc: "Download clients per library (#2336), AcoustID keys (#2390, #2404, #2411), Feishin's jukebox error (#2412), private torrents downloaded whole, wrong movie matches, rescans on every file read, and settings cleanups across #2387 to #2414.",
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

// ── the version modal's sections ────────────────────────────────────────

/** "Settings in React, ..." → "3.6.7: settings in React, ..." (the modal's style) */
export function modalTitle(release: Release): string {
  const h = release.headline;
  return `${release.version}: ${h.charAt(0).toLowerCase()}${h.slice(1)}`;
}

export function modalSections(build?: string | null): ModalSection[] {
  const release = currentRelease(build);
  if (!release) return [];
  const sections: ModalSection[] = [
    {
      title: modalTitle(release),
      description: release.summary,
      features: [...release.features],
      ...(release.usage_note ? { usage_note: release.usage_note } : {}),
    },
  ];
  if (release.earlier) {
    sections.push({
      title: `Earlier in ${release.earlier.version}`,
      description: release.earlier.summary,
      features: [],
    });
  }
  return sections;
}

// ── the window bridge ───────────────────────────────────────────────────

export const RELEASE_NOTES_READY = 'ss:release-notes-ready';

export interface ReleaseNotesBridge {
  releases: Release[];
  /** the newest release at or below the build (the button's version when omitted) */
  latestVersion: (build?: string | null) => string | null;
  /** the version modal's sections */
  modalSections: (build?: string | null) => ModalSection[];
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
    modalSections: (b) => modalSections(build(b)),
  };
  window.dispatchEvent(new CustomEvent(RELEASE_NOTES_READY));
}
