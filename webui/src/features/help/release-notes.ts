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
    month: 'November 2026',
    headline: 'Live TV, hardware transcoding, AI subtitles and Player App 0.5.5',
    summary:
      'SoulSync now tunes Live TV from HDHomeRun and M3U/IPTV with a shared HLS relay, timeshift buffer and DVR rules. Video transcoding probes your actual GPU with segmented HLS VOD quality switching and HDR tonemapping, AI subtitles can generate, auto-sync and translate tracks, and music gets waveforms, sonic similarity and ReplayGain volume levelling. The Android and Shield TV app 0.5.5 ships alongside this release.',
    features: [
      'Live TV and DVR: connect HDHomeRun tuners, M3U/IPTV playlists and XMLTV guides with a shared HLS relay, timeshift pause/rewind and scheduled DVR rules.',
      'Hardware GPU transcoding (NVENC, VAAPI, QSV, VideoToolbox) with clean CPU fallback, segmented HLS VOD quality switching (Original down to 360p) and automatic HDR-to-SDR tonemapping.',
      'Trickplay seek thumbnail sprites for movies and episodes, chapter pictures, and skip intro, recap, credits and commercial markers.',
      'AI subtitles: local Whisper generation queue with VAD guards, ffsubsync auto-sync with preview, and subtitle translation.',
      'Music analysis and loudness: waveforms, BPM, Camelot key, Sweet Fades, Sonic Radio, Sonic Adventure and ReplayGain volume levelling everywhere.',
      'Player upgrades: auto-play next episode or collection movie, Video Playlists, in-app trailers via server stream proxy, and Live Channels and Playlists in main search.',
      'The SoulSync Player app 0.5.5 for Android phones, tablets and Shield TV: HLS VOD quality picker, Trickplay scrub previews, real Live TV in the Guide, in-app trailers, Video Playlists, AI subtitles, watched offline auto-delete (#2340), Music Playlists hub overhaul and TV Back-focus restoration. Get it at github.com/Nezreka/soulsync-mobile-app/releases/tag/v0.5.5.',
      'Multiple download client instances with per-library routing (#2336), whole-album quality upgrades, and hybrid priority mode (#2330).',
      'Holiday music (#2332) plays in season and can route to a secondary folder, Subsonic streams unowned tracks on the fly and promotes them to wishlist (#2341), and opt-in give back to MusicBrainz and AcoustID (#2335).',
      'Native rating logo badges in Overlay Studio (#2327) and inline failure reasons on collapsed video download history rows.',
      'Big-library speedups: six new covering/partial SQLite indexes, stats TTL caches, background-warmed Discover playlists (~120-250ms), and multi-MBID sanitization (#2344).',
      'Fixes across #2328 to #2344: non-Latin script matching (#2329), playlist album matching (#2331), Jellyfin playlist guard (#2334), bulk delete artist files (#2333) and songs (#2339), failed video download removal (#2337), profile menu scroll/search (#2338), FLAC artist.nfo (#2343), mode 000 imports and writable Docker yt-dlp overlay.',
    ],
    items: [
      {
        title: 'Live TV and DVR',
        desc: 'Discover HDHomeRun tuners or connect M3U/IPTV playlists and XMLTV guides. Streams share one tuner over HLS with a timeshift buffer, and DVR rules record straight into your TV or movie library.',
        anchor: 'shell.open-player',
      },
      {
        title: 'GPU transcoding and HLS quality picker',
        desc: 'Probes the GPU you actually have (NVENC, VAAPI, QSV, VideoToolbox) with CPU fallback, segmented HLS VOD quality switching (Original down to 360p) and automatic HDR tonemapping.',
      },
      {
        title: 'Trickplay thumbnails and chapter markers',
        desc: 'Scrubbing movies and episodes shows Jellyfin-compatible Trickplay frame previews alongside chapter thumbnails and skip intro, recap, credits and commercial buttons.',
      },
      {
        title: 'AI subtitles, auto-sync and translation',
        desc: 'Generate missing subtitles locally with Whisper, auto-align drifted .srt files with ffsubsync preview/apply, and translate subtitle tracks into another language.',
      },
      {
        title: 'Music waveforms, Sonic Radio and ReplayGain',
        desc: 'Tracks analyze waveforms, BPM, Camelot key and Sweet Fades transitions for Sonic Radio and Sonic Adventure, with ReplayGain volume levelling written into files and applied everywhere.',
      },
      {
        title: 'Auto-play next, Video Playlists and in-app trailers',
        desc: 'Episodes and collection movies auto-advance to what is next, you can curate custom Video Playlists, and trailers play straight inside the player without broken embeds.',
        anchor: 'shell.open-player',
      },
      {
        title: 'SoulSync Player App 0.5.5',
        desc: 'Brings the HLS VOD quality picker, Trickplay scrub previews, real Live TV in the Guide, in-app trailers, Video Playlists, AI subtitles, watched offline auto-delete (#2340), Music Playlists hub overhaul and TV D-pad focus restoration. Pair from Settings > Devices; download at github.com/Nezreka/soulsync-mobile-app/releases/tag/v0.5.5.',
        page: 'settings',
      },
      {
        title: 'Multiple download clients and per-library routing',
        desc: 'Configure multiple qBittorrent, SABnzbd, NZBGet, Transmission or Deluge instances and route downloads per library (#2336), with optional whole-album quality upgrades and hybrid priority mode (#2330).',
        page: 'settings',
      },
      {
        title: 'Holiday music and secondary folder routing',
        desc: 'Christmas and holiday songs stay out of everyday mixes until they are in season, and holiday or rule-matched albums can file into a secondary library folder (#2332).',
        page: 'library',
      },
      {
        title: 'Subsonic on-the-fly streaming and MusicBrainz give-back',
        desc: 'Subsonic apps can stream unowned tracks on the fly and promote them to your wishlist (#2341), and you can opt in to share verified fingerprints and metadata back to AcoustID and MusicBrainz (#2335).',
        page: 'settings',
      },
      {
        title: 'Big-library speed and fixes',
        desc: 'Six new SQLite indexes, stats caches, ~120-250ms Discover playlists, multi-MBID sanitization (#2344), inline failure reasons in video download history, non-Latin matching (#2329), Jellyfin playlist guard (#2334), bulk deletes (#2333, #2339) and Docker yt-dlp overlay.',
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
