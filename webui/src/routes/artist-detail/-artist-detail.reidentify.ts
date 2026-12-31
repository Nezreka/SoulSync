/**
 * Re-identify (#889 — library.js:7517-7703): re-file an imported track under a
 * different release via staging + a single-use hint the auto-import worker
 * picks up. Requests + the pure ranking; the modal UI lives in
 * -ui/reidentify-modal.tsx.
 */

import { t as i18nT } from '@/i18n';

export interface ReidentifySource {
  source: string;
  label?: string;
  active?: boolean;
}

export interface ReidentifyResult {
  source?: string;
  track_id?: unknown;
  track_title?: string;
  album_name?: string;
  artist_name?: string;
  album_type?: string;
  year?: number | string;
  total_tracks?: number;
  image_url?: string;
  isrc?: string;
}

export async function fetchReidentifySources(): Promise<ReidentifySource[]> {
  try {
    const response = await fetch('/api/reidentify/sources');
    const data = await response.json();
    return (data && data.sources) || [];
  } catch {
    return [];
  }
}

export async function reidentifySearchRequest(
  source: string,
  query: string,
  track?: { title: string; artist: string },
): Promise<ReidentifyResult[]> {
  // the track's own title/artist let the server use the source's song search
  // instead of free text, which buried the original on deezer (#1565)
  const trackParams = track?.title
    ? `&title=${encodeURIComponent(track.title)}&artist=${encodeURIComponent(track.artist)}`
    : '';
  const url = `/api/reidentify/search?source=${encodeURIComponent(source)}&q=${encodeURIComponent(query)}${trackParams}`;
  const response = await fetch(url);
  const data = await response.json();
  return (data && data.results) || [];
}

/**
 * ISRC-bearing rows first — an ISRC match is provably the same recording
 * (7618-7621). The sort is stable, so each group keeps the source's order.
 */
export function rankReidentifyResults(rows: ReidentifyResult[]): ReidentifyResult[] {
  return rows
    .map((r, i) => ({ r, i }))
    .sort((a, b) => (b.r.isrc ? 1 : 0) - (a.r.isrc ? 1 : 0) || a.i - b.i)
    .map(({ r }) => r);
}

/** The "1992 · 13 tracks" detail line (7626-7628). */
export function reidentifyResultBits(result: ReidentifyResult): string {
  const bits: string[] = [];
  if (result.year) bits.push(String(result.year));
  if (result.total_tracks) {
    bits.push(
      i18nT('artist.reidentify.trackCount', {
        count: result.total_tracks,
        defaultValue_one: '{{count}} track',
        defaultValue_other: '{{count}} tracks',
      }),
    );
  }
  return bits.join(' · ');
}

/** Stage the re-file; resolves to the vanilla's success toast line (7696). */
export async function applyReidentifyRequest(
  libraryTrackId: unknown,
  selected: ReidentifyResult,
  replace: boolean,
): Promise<string> {
  const response = await fetch('/api/reidentify/apply', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      library_track_id: libraryTrackId,
      source: selected.source,
      track_id: selected.track_id,
      replace,
    }),
  });
  const data = await response.json();
  if (!response.ok || !data.success)
    throw new Error(
      data.error || i18nT('artist.reidentify.failed', { defaultValue: 'Re-identify failed' }),
    );
  return i18nT('artist.reidentify.refiling', {
    defaultValue: "Re-filing under “{{album}}” — it'll update after the next import pass.",
    album:
      data.album_name ||
      i18nT('artist.reidentify.chosenRelease', { defaultValue: 'the chosen release' }),
  });
}

const REPLACE_KEY = 'reidentify_replace_original';

/**
 * #2114: the "move the file" choice is remembered per browser, so someone
 * who always keeps the original copy doesn't untick it every time. On until
 * someone turns it off.
 */
export function reidentifyReplaceDefault(): boolean {
  try {
    return localStorage.getItem(REPLACE_KEY) !== '0';
  } catch {
    return true;
  }
}

export function rememberReidentifyReplace(on: boolean): void {
  try {
    localStorage.setItem(REPLACE_KEY, on ? '1' : '0');
  } catch {
    // storage blocked: the box still works for this modal, it just won't stick
  }
}
