/**
 * YouTube Music history from a Google Takeout export, read in the browser.
 *
 * Takeout (YouTube and YouTube Music, history, JSON) writes
 * `watch-history.json`: every video and song watched, as
 * `{ header, title: 'Watched <title>', titleUrl, subtitles: [{ name: <channel> }], time }`.
 * Only the YouTube Music plays leave the device: plain YouTube videos,
 * removed videos (no channel) and everything else stay here.
 */

import { dateLocale, t as i18nT } from '@/i18n';

import { isZip, readZipEntries } from './-spotify-history';

export type YoutubePlayRow = {
  time: string;
  title: string;
  channel: string;
  header: 'YouTube Music';
  url?: string;
};

export type YoutubeTally = {
  files: number;
  kept: number;
  /** plain youtube: videos, not music */
  videos: number;
  /** videos since removed: no channel to match */
  removed: number;
  unreadable: number;
};

export function emptyYoutubeTally(): YoutubeTally {
  return { files: 0, kept: 0, videos: 0, removed: 0, unreadable: 0 };
}

type JsonRecord = Record<string, unknown>;

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

/** One takeout entry as a row to send, or null (counted in the tally). */
export function parseTakeoutEntry(entry: unknown, tally: YoutubeTally): YoutubePlayRow | null {
  if (!entry || typeof entry !== 'object') return null;
  const e = entry as JsonRecord;
  if (text(e.header) !== 'YouTube Music') {
    tally.videos += 1;
    return null;
  }
  const title = text(e.title);
  const subtitles = Array.isArray(e.subtitles) ? (e.subtitles as JsonRecord[]) : [];
  const channel = text(subtitles[0]?.name);
  const time = text(e.time);
  if (!title.startsWith('Watched ') || !channel || !time) {
    tally.removed += 1;
    return null;
  }
  tally.kept += 1;
  const url = text(e.titleUrl);
  return { time, title, channel, header: 'YouTube Music', ...(url ? { url } : {}) };
}

export function parseTakeoutJson(data: unknown, tally: YoutubeTally): YoutubePlayRow[] {
  if (!Array.isArray(data)) {
    tally.unreadable += 1;
    return [];
  }
  const out: YoutubePlayRow[] = [];
  for (const entry of data) {
    const row = parseTakeoutEntry(entry, tally);
    if (row) out.push(row);
  }
  return out;
}

/** watch-history.json, wherever it sits in the takeout (any language's folder names) */
export function isWatchHistory(name: string): boolean {
  return /(^|\/)watch-history\.json$/i.test(name);
}

/** Every YouTube Music play in what the user picked (the takeout zip or watch-history.json), oldest first. */
export async function readYoutubeTakeout(
  files: Iterable<File>,
): Promise<{ rows: YoutubePlayRow[]; tally: YoutubeTally }> {
  const tally = emptyYoutubeTally();
  const rows: YoutubePlayRow[] = [];
  const addJson = (raw: string) => {
    let data: unknown;
    try {
      data = JSON.parse(raw);
    } catch {
      tally.unreadable += 1;
      return;
    }
    tally.files += 1;
    for (const row of parseTakeoutJson(data, tally)) rows.push(row);
  };
  for (const file of files) {
    const buffer = await file.arrayBuffer();
    if (isZip(new Uint8Array(buffer, 0, Math.min(4, buffer.byteLength)))) {
      const entries = await readZipEntries(buffer, isWatchHistory);
      if (!entries.length) tally.unreadable += 1;
      for (const entry of entries) addJson(entry.text);
    } else {
      addJson(new TextDecoder('utf-8').decode(buffer));
    }
  }
  rows.sort((a, b) => Date.parse(a.time) - Date.parse(b.time));
  return { rows, tally };
}

/** What stayed on the device, in words, or '' when nothing did. */
export function youtubeLeftOutLine(tally: YoutubeTally): string {
  const parts: string[] = [];
  if (tally.videos)
    parts.push(
      i18nT('stats.import.youtube.leftVideos', {
        count: tally.videos,
        formatted: tally.videos.toLocaleString(dateLocale()),
        defaultValue_one: '{{formatted}} YouTube video',
        defaultValue_other: '{{formatted}} YouTube videos',
      }),
    );
  if (tally.removed)
    parts.push(
      i18nT('stats.import.youtube.leftRemoved', {
        count: tally.removed,
        formatted: tally.removed.toLocaleString(dateLocale()),
        defaultValue_one: '{{formatted}} removed video',
        defaultValue_other: '{{formatted}} removed videos',
      }),
    );
  if (!parts.length) return '';
  return i18nT('stats.import.youtube.leftOut', {
    parts: parts.join(', '),
    defaultValue: 'Left out: {{parts}}.',
  });
}
