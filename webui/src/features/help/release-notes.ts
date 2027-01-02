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
    headline:
      'People in Settings open again, a DJ picks what plays next, and a TV pairs with a short code',
    summary:
      'In 3.8.0 a click on a person in Settings, People did nothing, so nobody could change what someone is allowed to do. That works again. A DJ in the player picks what plays next by how your songs sound. A TV or phone pairs with the short code it shows, from Settings or from a phone you already paired. SoundCloud playlists can be mirrored by their link, downloads pick the wrong version less often, and a quality profile can have its own sizes for anime. Music apps download songs with names in any alphabet, and SoulSync starts in the language of your browser.',
    features: [
      'Settings, People: a click on a person opens their settings again, on a computer and on a phone. In 3.8.0 nothing happened (#3198).',
      'A DJ in the player picks what plays next from your own library, by how the songs sound: Bridge, Sound-alikes, Two in a row, Same mood, Same artist, Same years or Surprise me. Its songs are marked in the queue and yours stay. The phone, TV and Roku apps get it with their next update (#3194).',
      "AutoMix's old DJ mode is called Beat mix now.",
      'In a light theme the buttons, the time and the subtitles on a film can be read, and the big music player no longer fades to black.',
      "On a phone the small film window doesn't cover the play button anymore.",
      'SoundCloud playlists: paste the link under Playlists, Add playlist, or in the player under Add by link. It is mirrored and refreshed like the others, private share links too, and a remix no catalog knows is fetched as that exact upload when SoundCloud is a download source (#3207).',
      "A page you share of a playlist doesn't show the link it was made from anymore.",
      "A retry no longer brings the slowed, sped up or instrumental version from the last uploader's folder, and the rest of the album still comes from there until a second song fails (#3208, #3228).",
      "A Soulseek file that was the wrong length or the wrong song isn't downloaded again from another user who shares it. Approving one lets its copies back in (#3210).",
      'A Japanese album keeps its iTunes match, cover and genre when the store has its titles in English (#3209).',
      'iTunes gives albums their genre, and the preferred genre source counts for the enrichment workers too (#3211).',
      'A song by two or more artists that no Soulseek search brings up is searched once more by its artists alone (#3212).',
      'The AcoustID Scanner can download a song again by itself when the file is clearly another song by the same artist, at most 25 a day. It is off by default, and the wrong file goes to the deleted-files folder. If the new copy is heard as the same other song again, your old file comes back. A scan that a restart cut off goes on where it was, thanks to @rogerr90 (#3219, #3227).',
      "When MusicBrainz or another source is down, songs aren't marked as not found anymore. They are asked again once it is back, and so are the ones MusicBrainz never answered for in the last month (#3213).",
      'MusicBrainz finds the right one of several artists with the same name by the album or the song (#3216).',
      'A blank ISRC and blank source IDs in a file fill themselves like the other tags, and Undo takes them out again (#3218).',
      "Library Re-tag doesn't file a genre or year difference when those two are switched off, and what it finds after a file was right again is filed at once. A finding stays until all of its rows are right, a BPM or an original date too (#3214, #3215, #3229).",
      'Jellyfin comes back by itself when it was away for a moment. It stayed on offline until a restart (#3221).',
      "Less waiting for the database after a start, and artists nobody has a photo of aren't searched again on every pass, thanks to @rogerr90 (#3220).",
      'A quality profile can have separate sizes for anime, for an episode and for a season pack, thanks to @PapaBearDoes (#3205).',
      "With Plex and Jellyfin both connected, a show left under the other one doesn't decide what's anime anymore, and the main TV library has its own Anime switch, thanks to @PapaBearDoes (#3204).",
      "An episode file whose own title is the episode's name is imported, and so is one that's only called S05E01 (#3206).",
      'Grab whole show looks for one pack first for anime and for shows with one season too, and a batch that names its episodes, like 001-148, counts as the whole show (#3225).',
      'Packs numbered by another order land on the right episodes when your library has the seasons of TVDB. Every file goes by the day its episode aired, and an order that moves no file says so (#3224).',
      'A show can be kept in another season order, like its DVDs or one of TVDB: pick it under Season order in its Manage window. You see every new file name first, then the files, the library and Plex or Jellyfin follow. Pick the usual order and it all goes back (#3224).',
      "A Processync machine asking for work doesn't make SoulSync go over the whole library again. On a big one that was most of a CPU core all day (#3223).",
      'After one busy moment the intros and credits job waited until the server was almost idle, and some servers never are. Five calm minutes are enough now. Services you have no login for are gone from the background work list (#3223).',
      'A song can be asked for as an MP3, and a rhythm game can ask for its beats. TimeSync uses both, and never gets explicit songs (#3226). Drums, bass, vocals and lead have their own notes there now (#3230), and better ones on the second play when Sample Studio has its song splitter (#3232).',
      'Channel logos show in the guide on an https page too.',
      "Pair a device with the short code it shows: type it in Settings, Devices, see who is asking and let it in or not. A phone you already paired can do it too, under Link a device in the app's settings, and asks for your PIN or password each time.",
      'Right beside it is the switch that lets everyone pair their own devices.',
      'A paired phone can delete the social page it made.',
      'Music apps that speak Subsonic can download songs with Japanese, Cyrillic or other letters in the file name, and ones with a curly apostrophe. Streaming them always worked. A playlist export named like that downloads too, thanks to @Claniel (#3200).',
      "A friend's server opens whatever your own name is. With a name in Cyrillic, Japanese or other letters it always said they weren't answering, and their songs didn't play, thanks to @Claniel (#3202).",
      'A language pack you download and upload again keeps all of its Settings texts, thanks to @fenihx (#3231).',
      'The setup asks for your language on its first page, and until somebody picks one, SoulSync uses the one their browser asks for. Yours is in Settings, Appearance.',
      'The setup, Released, the label page, Server Activity, the Activity drawer, Customize and Active Sources are in Russian too, and so are My Account, the track details, the sign-in windows, the shared pages and Tag health, thanks to @fenihx (#3199, #3203).',
      'The setup scrolls properly on a phone.',
      'Goes with the Android app 1.0.36 and newer, where a TV opens with its short code.',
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
        title: 'A DJ in the player',
        icon: 'wave',
        desc: 'One button picks what plays next by how your songs sound: a bridge between two songs, sound-alikes, the same mood, artist or years. Switch while you listen (#3194).',
      },
      {
        title: 'SoundCloud playlists',
        icon: 'music',
        desc: 'Paste a playlist link under Playlists, Add playlist. It is mirrored and refreshed like the others (#3207).',
        page: 'sync',
      },
      {
        title: 'Fewer wrong downloads',
        icon: 'search',
        desc: "No more slowed or instrumental versions on a retry, and the same bad file isn't downloaded again from somebody else (#3208, #3210).",
      },
      {
        title: 'Tags fill themselves further',
        icon: 'tag',
        desc: 'A blank ISRC and blank source IDs are filled from your library too. Filled Tags on the Tools page lists it, with Undo (#3218).',
        page: 'tools',
      },
      {
        title: 'One genre per album',
        icon: 'music',
        desc: 'New downloads get the same genre in SoulSync and in the files. For the music you have, One Genre per Album on the Tools page shows both and a new one, off by default and with Undo (#3217).',
        page: 'tools',
      },
      {
        title: 'Outages are waited out',
        icon: 'refresh',
        desc: 'Jellyfin comes back by itself, and a song asked while MusicBrainz was down is asked again (#3213, #3221).',
        page: 'dashboard',
      },
      {
        title: 'Sizes for anime',
        icon: 'film',
        desc: 'A quality profile can have its own episode and season pack sizes for anime, thanks to @PapaBearDoes (#3205).',
        page: 'settings',
      },
      {
        title: 'A show in another season order',
        icon: 'list',
        desc: 'Keep a show the way its DVDs or TVDB cut it. The files are renamed, Plex or Jellyfin is set to the same order, and it goes back whenever you want (#3224).',
      },
      {
        title: 'Whole shows as one pack',
        icon: 'archive',
        desc: 'Grab whole show looks for a full pack for anime and one-season shows too, and packs in another order land on the right episodes (#3224, #3225).',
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
        desc: 'The setup, Released, Server Activity, My Account, the track details and more, thanks to @fenihx (#3199, #3203).',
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
