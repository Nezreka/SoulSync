/**
 * Album reassign — the client half.
 *
 * TheHomeGuy: "Is there any way to re assign an album to a different artist?
 * ... i have had this happen when a featured artist is taken as the album
 * artist."
 *
 * The flow is artist → album → preview → apply, and the order is the safety
 * property: you pick a real artist and then one of THAT artist's releases, so
 * the identity handed to the import pipeline is one the source can answer
 * for. A typed-in name would produce an artist with no ids, no images and
 * nothing to resolve against.
 *
 * Nothing here writes tags or moves files. Apply stages a copy of each track
 * with a hint naming the chosen release; the import pipeline re-files them,
 * exactly as a single-track re-identify does (#889).
 */

import { t as i18nT } from '@/i18n';

export interface ReassignArtist {
  id: string;
  name: string;
  image_url?: string | null;
}

export interface ReassignAlbum {
  id: string;
  name: string;
  year?: string | number | null;
  album_type?: string | null;
  total_tracks?: number | null;
  image_url?: string | null;
}

export interface ReassignPairing {
  local_id: unknown;
  local_title: string;
  local_track_number: number | null;
  target_title: string;
  target_track_number: number | null;
  /** 'track_number' | 'title' | null — shown so the user can see WHY. */
  matched_by: string | null;
  mapped: boolean;
}

export interface ReassignPreview {
  success: boolean;
  error?: string;
  pairings?: ReassignPairing[];
  mapped_count?: number;
  unmapped_count?: number;
}

export interface ReassignResult {
  success: boolean;
  error?: string;
  /** Present when the mapping is incomplete and the user must confirm. */
  needs_confirmation?: boolean;
  mapped_count?: number;
  unmapped_count?: number;
  staged?: { title: string; target_title: string }[];
  failed?: { title: string; error: string }[];
  skipped?: { title: string; reason: string }[];
}

async function getJson<T>(url: string): Promise<T> {
  const response = await fetch(url);
  return (await response.json()) as T;
}

export async function searchReassignArtists(
  source: string,
  query: string,
): Promise<ReassignArtist[]> {
  const url = `/api/reassign/artists?source=${encodeURIComponent(source)}&q=${encodeURIComponent(query)}`;
  const data = await getJson<{ success: boolean; artists?: ReassignArtist[] }>(url);
  return data.success ? (data.artists ?? []) : [];
}

export async function fetchReassignAlbums(
  source: string,
  artistId: string,
): Promise<ReassignAlbum[]> {
  const url = `/api/reassign/albums?source=${encodeURIComponent(source)}&artist_id=${encodeURIComponent(artistId)}`;
  const data = await getJson<{ success: boolean; albums?: ReassignAlbum[] }>(url);
  return data.success ? (data.albums ?? []) : [];
}

export async function previewReassign(body: {
  source: string;
  local_album_id: unknown;
  album_id: string;
}): Promise<ReassignPreview> {
  const response = await fetch('/api/reassign/preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return (await response.json()) as ReassignPreview;
}

export async function applyReassign(body: {
  source: string;
  local_album_id: unknown;
  album_id: string;
  album_name: string;
  artist_id: string | null;
  artist_name: string;
  album_type?: string | null;
  replace: boolean;
  allow_partial: boolean;
}): Promise<ReassignResult> {
  const response = await fetch('/api/reassign/apply', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return (await response.json()) as ReassignResult;
}

/** "12 of 12 tracks line up" / "9 of 12 tracks line up, 3 will stay put". */
export function describeMapping(preview: ReassignPreview): string {
  const mapped = preview.mapped_count ?? 0;
  const unmapped = preview.unmapped_count ?? 0;
  const total = mapped + unmapped;
  if (!total)
    return i18nT('artist.reassign.nothingToLineUp', { defaultValue: 'Nothing to line up' });
  if (!unmapped)
    return i18nT('artist.reassign.allLineUp', {
      count: total,
      defaultValue_one: 'All {{count}} tracks line up',
      defaultValue_other: 'All {{count}} tracks line up',
    });
  return i18nT('artist.reassign.partialLineUp', {
    count: mapped,
    mapped,
    total,
    unmapped,
    defaultValue_one:
      '{{mapped}} of {{total}} tracks line up — {{unmapped}} would stay with the current artist',
    defaultValue_other:
      '{{mapped}} of {{total}} tracks line up — {{unmapped}} would stay with the current artist',
  });
}

/** Why a pairing was proposed, in words. Blank when it was not matched. */
export function describeMatch(pairing: ReassignPairing): string {
  if (!pairing.mapped) return i18nT('artist.reassign.matchNone', { defaultValue: 'no match' });
  if (pairing.matched_by === 'track_number')
    return i18nT('artist.reassign.matchByNumber', { defaultValue: 'by track number' });
  if (pairing.matched_by === 'title')
    return i18nT('artist.reassign.matchByTitle', { defaultValue: 'by title' });
  return i18nT('artist.reassign.matched', { defaultValue: 'matched' });
}

/** The album row's subtitle: "2019 · album · 12 tracks", skipping blanks. */
export function albumBits(album: ReassignAlbum): string {
  return [
    album.year ? String(album.year).slice(0, 4) : '',
    album.album_type || '',
    album.total_tracks
      ? i18nT('artist.reassign.trackCount', {
          count: album.total_tracks,
          defaultValue_one: '{{count}} track',
          defaultValue_other: '{{count}} tracks',
        })
      : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

/** A provider image URL is third-party data interpolated into a CSS
 *  `url('...')` string: a quote or a backslash in it would end the literal
 *  early and the rest would be read as CSS. `CSS.escape` is the wrong tool,
 *  it escapes identifiers, not URL strings. */
export function cssUrl(url: string): string {
  return `url('${url
    .replace(/\\/g, '\\\\')
    .replace(/'/g, "\\'")
    .replace(/[\n\r]/g, '')}')`;
}
