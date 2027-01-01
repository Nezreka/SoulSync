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
 * rest.ts calls it, with the first thing asked of help.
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
    version: '3.8.1',
    month: 'January 2027',
    headline: 'A click on a person in Settings opens them again, and a TV pairs with a short code',
    summary:
      'In 3.8.0 a click on a person in Settings, People did nothing, so nobody could change what someone is allowed to do. That works again. A TV or phone pairs with the short code it shows, from Settings or from a phone you already paired. Music apps download songs with names in any alphabet, and SoulSync starts in the language of your browser.',
    features: [
      'Settings, People: a click on a person opens their settings again, on a computer and on a phone. In 3.8.0 nothing happened (#3198).',
      "Pair a device with the short code it shows: type it in Settings, Devices, see who is asking and let it in or not. A phone you already paired can do it too, under Link a device in the app's settings, and asks for your PIN or password each time.",
      'Right beside it is the switch that lets everyone pair their own devices.',
      'A paired phone can delete the social page it made.',
      'Music apps that speak Subsonic can download songs with Japanese, Cyrillic or other letters in the file name, and ones with a curly apostrophe. Streaming them always worked. A playlist export named like that downloads too, thanks to @Claniel (#3200).',
      "A friend's server opens whatever your own name is. With a name in Cyrillic, Japanese or other letters it always said they weren't answering, and their songs didn't play, thanks to @Claniel (#3202).",
      'The setup asks for your language on its first page, and until somebody picks one, SoulSync uses the one their browser asks for. Yours is in Settings, Appearance.',
      'The setup, Released, the label page, Server Activity, the Activity drawer, Customize and Active Sources are in Russian too, thanks to @fenihx (#3199).',
      'The setup scrolls properly on a phone.',
      'Goes with the Android app 1.0.36, where a TV opens with its short code.',
    ],
    items: [
      {
        title: 'People open again',
        icon: 'user',
        desc: 'A click on a person in Settings, People did nothing in 3.8.0. Now it shows what they may do again (#3198).',
        page: 'settings',
      },
      {
        title: 'Pair with a short code',
        icon: 'key',
        desc: 'Type the code a TV or phone shows in Settings, Devices, or on a phone you already paired.',
        page: 'settings',
      },
      {
        title: 'Names in any alphabet',
        icon: 'down',
        desc: "Music apps download songs with Japanese, Cyrillic or other letters in their name, and a friend's server opens when your own name has them, thanks to @Claniel (#3200, #3202).",
      },
      {
        title: 'Your language from the start',
        icon: 'globe',
        desc: 'The setup has a language picker, and SoulSync starts in the language of your browser.',
        page: 'settings',
      },
      {
        title: 'More in Russian',
        icon: 'chat',
        desc: 'The setup, Released, the label page, Server Activity and Customize, thanks to @fenihx (#3199).',
        page: 'dashboard',
      },
    ],
    earlier: {
      desc: '3.8.0 brought skins for Now Playing, a jukebox, playlists you can share, films in your language, anime as its own library and a way back for every metadata change.',
      version: '3.8.0',
      summary:
        "Now Playing got 47 looks, one device could be the jukebox while everybody picks, and playlists could be shared, followed and found in a catalog. Friends on other servers got pages and sealed messages, and Hear named the song around you. Films and shows started in your language, and anime became a library of its own. Every change to your library's metadata was written down and could be taken back. A desktop app and plugins came along, and the first page got a third of its size.",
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
