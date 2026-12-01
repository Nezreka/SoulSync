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
    version: '3.7.1',
    month: 'December 2026',
    headline: 'Live TV, transcoding, AI subtitles, reactions and Player App 0.6.0',
    summary:
      'SoulSync now tunes Live TV with DVR rules, transcodes on your actual GPU with HLS quality switching, writes AI subtitles, and analyzes your music for Sonic Radio. The player gains Plex-style title pages, Play version, a Guest profile, reactions while you watch and Send to, and your phone can drive the TV. The Android and Shield TV app 0.6.0 ships alongside with picture in picture, widgets and Android Auto.',
    features: [
      'Live TV and DVR: HDHomeRun tuners, M3U/IPTV playlists and XMLTV guides with a shared HLS relay, timeshift pause/rewind and DVR rules.',
      'Hardware GPU transcoding with CPU fallback, HLS quality switching (Original down to 360p), HDR tonemapping, Trickplay previews, and skip intro, recap and credits.',
      'AI subtitles: a local Whisper queue, ffsubsync auto-sync with preview, and translation.',
      'Music analysis: waveforms, BPM, Camelot key, Sweet Fades, Sonic Radio and ReplayGain levelling, plus holiday music in season (#2332) and genres that roll up to their parent (#2373).',
      'Reactions and Send to: react at a moment with animated emoji, see the busy moments on the seek bar, send anyone a title or one moment with a note, and reply to comments.',
      'The player: Plex-style title pages, Play version, the panel under the picture, a Guest profile, Play on (your phone drives the TV), two-way Plex and Jellyfin Continue Watching, and auto-play next.',
      'The SoulSync Player app 0.6.0 for Android phones, tablets and Shield TV: picture in picture, home screen widgets, Android Auto, Play on, skip intro, voice search, reactions and Send to. Get it at github.com/Nezreka/soulsync-mobile-app/releases/latest.',
      'Playlists: your order reaches the server (#2374), rotating personalized playlists (#2351), Apple Music ID matching (#2377), mirrors for another profile (#2379) and pipelines for every profile (#2378).',
      'Downloads: multiple download clients per library (#2336), whole-album upgrades, hybrid priority (#2330), Subsonic streaming (#2341) and MusicBrainz give-back (#2335).',
      'Video: grab season tries a pack and wishlists the rest (#2368, #2369), language checks (#2366), and titles by the name your countries know (#2367).',
      'Setup: a gated remote access port, pairing on the home network without connect.ssync.net, folder checks that name file owners, and an Umbrel package.',
      'Fixes across #2327 to #2383, including re-tag findings that close (#2381, #2383), the cleaner keeping hand-picked songs (#2382), and big-library speedups.',
    ],
    items: [
      {
        title: 'Live TV and DVR',
        desc: 'Discover HDHomeRun tuners or connect M3U/IPTV playlists and XMLTV guides. Streams share one tuner over HLS with a timeshift buffer, and DVR rules record straight into your TV or movie library.',
        anchor: 'shell.open-player',
      },
      {
        title: 'GPU transcoding, Trickplay and skip intro',
        desc: 'Transcodes on the GPU you actually have with CPU fallback, switches HLS quality on the fly with HDR tonemapping, shows Trickplay previews while you scrub, and skips intros, recaps and credits your way.',
      },
      {
        title: 'AI subtitles, auto-sync and translation',
        desc: 'Generate missing subtitles locally with Whisper, auto-align drifted .srt files with a preview first, and translate subtitle tracks into another language.',
      },
      {
        title: 'Sonic Radio, Sweet Fades and ReplayGain',
        desc: 'Tracks analyze waveforms, BPM, Camelot key and transitions for Sonic Radio and Sonic Adventure, with ReplayGain levelling everywhere. Holiday music waits for its season (#2332).',
      },
      {
        title: 'Reactions while you watch',
        desc: "React at a moment with 18 animated emoji. Other people's reactions float up when you reach their moment, and the busy moments show as a ridge on the seek bar. Everyone's, only yours, or off.",
        anchor: 'shell.open-player',
      },
      {
        title: 'Send to',
        desc: 'Send anyone on the server a title, or one moment in it, with a note and a reaction. It lands in their notifications and on Home under Sent to you, opens at the moment, and they can answer back.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Plex-style title pages and Play version',
        desc: 'Movie and show pages with scores, reviews and extras, missing episodes told from unaired ones, every copy of a title to pick from, and the panel under the picture while a video plays.',
        anchor: 'shell.open-player',
      },
      {
        title: 'A Guest profile and Play on',
        desc: 'A built-in Guest watches and listens and keeps nothing. Play on lets your phone drive the TV app: play, pause, seek, add to up next, or bring it back to the phone.',
        page: 'settings',
      },
      {
        title: 'SoulSync Player App 0.6.0',
        desc: 'Picture in picture, now playing and continue watching widgets, Android Auto, Play on, skip intro, a sleep timer, voice search, reactions and Send to, on Android and Shield TV. Download at github.com/Nezreka/soulsync-mobile-app/releases/latest.',
        page: 'settings',
      },
      {
        title: 'Playlists that keep their order',
        desc: 'Your order reaches the media server (#2374), personalized playlists can rotate (#2351), Apple Music mirrors match by ID (#2377), and an admin can run the pipeline for every profile (#2378).',
        page: 'library',
      },
      {
        title: 'Multiple download clients and smarter grabs',
        desc: 'Several qBittorrent, SABnzbd, NZBGet, Transmission or Deluge instances routed per library (#2336), whole-album upgrades, hybrid priority (#2330), and grab season that tries a pack (#2368).',
        page: 'settings',
      },
      {
        title: 'Setup and fixes',
        desc: 'A gated remote access port, pairing without connect.ssync.net, folder checks that name file owners, re-tag findings that close (#2381, #2383), the cleaner keeping hand-picked songs (#2382), and big-library speedups.',
        page: 'library',
      },
    ],
    earlier: {
      desc: '3.7.0 brought the built-in player, player setup, custom libraries, per-profile rows, SoulSync Standalone, Backups repair, Note Sonar and the Android/TV app.',
      version: '3.7.0',
      summary:
        'SoulSync got its built-in player, custom libraries, per-profile row layouts, watch parties, SoulSync Standalone video scanning, database repair and the Android/TV companion app.',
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
