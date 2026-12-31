import type { UserPlaylistTrack } from '@/features/playlists/user-playlists';

import { dateLocale, t as i18nT } from '@/i18n';

import type { EnhancedAlbum, EnhancedTrack } from './-artist-detail.enhanced';

import { extractFormat, formatDurationMs } from './-artist-detail.enhanced';
import { filterJiosaavnEntries } from './-artist-detail.enrichment';

/**
 * The expanded album header, ported from renderExpandedAlbumHeader,
 * _getEnhancedAlbumTrackRows, _trackSlotKey, _normalizeExpectedMissingTrack,
 * getServiceUrl and makeClickableBadge (library.js:3783-4012, 5917).
 */

/**
 * Discogs tags an album id's type into the id itself ('m12345' master /
 * 'r12345' release, see core/discogs_client.py._tag_discogs_album_id) because
 * release N and master N are different albums sharing one numeric namespace.
 * A bare (untagged, pre-existing) id has nothing to strip and defaults to
 * 'release' -- matching _discogs_album_endpoints()'s own legacy fallback.
 */
function untagDiscogsAlbumId(id: string): { id: string; kind: 'master' | 'release' } {
  const match = /^([mr])(\d+)$/.exec(id);
  if (!match) return { id, kind: 'release' };
  return { id: match[2], kind: match[1] === 'm' ? 'master' : 'release' };
}

const SERVICE_URL_PREFIXES: Readonly<Record<string, Readonly<Record<string, string>>>> = {
  spotify: {
    artist: 'https://open.spotify.com/artist/',
    album: 'https://open.spotify.com/album/',
    track: 'https://open.spotify.com/track/',
  },
  musicbrainz: {
    artist: 'https://musicbrainz.org/artist/',
    album: 'https://musicbrainz.org/release/',
    track: 'https://musicbrainz.org/recording/',
  },
  deezer: {
    artist: 'https://www.deezer.com/artist/',
    album: 'https://www.deezer.com/album/',
    track: 'https://www.deezer.com/track/',
  },
  audiodb: {
    artist: 'https://www.theaudiodb.com/artist/',
    album: 'https://www.theaudiodb.com/album/',
    track: 'https://www.theaudiodb.com/track/',
  },
  itunes: {
    artist: 'https://music.apple.com/artist/',
    album: 'https://music.apple.com/album/',
    track: 'https://music.apple.com/song/',
  },
  // These services store complete URLs, so no prefix is needed.
  lastfm: { artist: '', album: '', track: '' },
  genius: { artist: '', track: '' },
  tidal: {
    artist: 'https://tidal.com/browse/artist/',
    album: 'https://tidal.com/browse/album/',
    track: 'https://tidal.com/browse/track/',
  },
  qobuz: {
    artist: 'https://www.qobuz.com/artist/',
    album: 'https://www.qobuz.com/album/',
    track: 'https://www.qobuz.com/track/',
  },
  // Discogs album links require master/release handling below.
  discogs: { artist: 'https://www.discogs.com/artist/' },
  amazon: { album: 'https://music.amazon.com/albums/', track: 'https://music.amazon.com/tracks/' },
  bandcamp: { artist: '', album: '', track: '' },
};

/** External links per service and entity type; null when the service has none. */
export function getServiceUrl(service: string, entityType: string, id: unknown): string | null {
  if (!id) return null;
  if (service === 'discogs' && entityType === 'album') {
    const { id: bareId, kind } = untagDiscogsAlbumId(String(id));
    return `https://www.discogs.com/${kind}/${bareId}`;
  }
  const prefix = SERVICE_URL_PREFIXES[service]?.[entityType];
  return prefix === undefined ? null : `${prefix}${String(id)}` || null;
}

/** MusicBrainz's badge class is abbreviated; everything else uses its own name. */
export function serviceBadgeClass(service: string): string {
  return service === 'musicbrainz' ? 'mb' : service;
}

export interface AlbumIdBadge {
  service: string;
  label: string;
  id: string;
  url: string | null;
  className: string;
  title: string;
}

const ALBUM_ID_FIELDS = [
  { key: 'spotify_album_id', label: 'Spotify', svc: 'spotify' },
  { key: 'musicbrainz_release_id', label: 'MusicBrainz', svc: 'musicbrainz' },
  { key: 'deezer_id', label: 'Deezer', svc: 'deezer' },
  { key: 'jiosaavn_id', label: 'JioSaavn', svc: 'jiosaavn' },
  { key: 'audiodb_id', label: 'AudioDB', svc: 'audiodb' },
  { key: 'discogs_id', label: 'Discogs', svc: 'discogs' },
  { key: 'itunes_album_id', label: 'iTunes', svc: 'itunes' },
  { key: 'lastfm_url', label: 'Last.fm', svc: 'lastfm' },
  { key: 'bandcamp_url', label: 'Bandcamp', svc: 'bandcamp' },
];

/** One badge per id the album actually has; a service with no id is skipped. */
export function albumIdBadges(album: EnhancedAlbum): AlbumIdBadge[] {
  return filterJiosaavnEntries(ALBUM_ID_FIELDS, 'svc')
    .filter((field) => album[field.key])
    .map((field) => {
      const rawId = String(album[field.key]);
      const url = getServiceUrl(field.svc, 'album', rawId);
      // The Discogs id may carry its internal master/release tag (see
      // untagDiscogsAlbumId above) -- getServiceUrl needs that to route the
      // link, but the badge itself should only ever display the bare id.
      const id = field.svc === 'discogs' ? untagDiscogsAlbumId(rawId).id : rawId;
      return {
        service: field.svc,
        label: field.label,
        id,
        url,
        className: `enhanced-id-badge ${serviceBadgeClass(field.svc)}`,
        // A badge with no link says so by omitting the "click to open" hint.
        title: url
          ? i18nT('artist.enhancedAlbum.badgeOpenTitle', {
              defaultValue: '{{label}}: {{id}} (click to open)',
              label: field.label,
              id,
            })
          : i18nT('artist.enhancedAlbum.badgeTitle', {
              defaultValue: '{{label}}: {{id}}',
              label: field.label,
              id,
            }),
      };
    });
}

export interface AlbumMatchChip {
  service: string;
  label: string;
  status: string;
  className: string;
  title: string;
}

const ALBUM_MATCH_SERVICES = [
  {
    key: 'spotify_match_status',
    label: 'Spotify',
    attempted: 'spotify_last_attempted',
    svc: 'spotify',
  },
  {
    key: 'musicbrainz_match_status',
    label: 'MB',
    attempted: 'musicbrainz_last_attempted',
    svc: 'musicbrainz',
  },
  {
    key: 'deezer_match_status',
    label: 'Deezer',
    attempted: 'deezer_last_attempted',
    svc: 'deezer',
  },
  {
    key: 'jiosaavn_match_status',
    label: 'JioSaavn',
    attempted: 'jiosaavn_last_attempted',
    svc: 'jiosaavn',
  },
  {
    key: 'audiodb_match_status',
    label: 'AudioDB',
    attempted: 'audiodb_last_attempted',
    svc: 'audiodb',
  },
  {
    key: 'discogs_match_status',
    label: 'Discogs',
    attempted: 'discogs_last_attempted',
    svc: 'discogs',
  },
  {
    key: 'itunes_match_status',
    label: 'iTunes',
    attempted: 'itunes_last_attempted',
    svc: 'itunes',
  },
  {
    key: 'lastfm_match_status',
    label: 'Last.fm',
    attempted: 'lastfm_last_attempted',
    svc: 'lastfm',
  },
  {
    key: 'amazon_match_status',
    label: 'Amazon',
    attempted: 'amazon_last_attempted',
    svc: 'amazon',
  },
  {
    key: 'bandcamp_match_status',
    label: 'Bandcamp',
    attempted: 'bandcamp_last_attempted',
    svc: 'bandcamp',
  },
];

/**
 * A chip per service, ALWAYS — an unmatched service shows an em dash rather
 * than disappearing, because "we never matched this" is the information.
 */
export function albumMatchChips(album: EnhancedAlbum): AlbumMatchChip[] {
  return filterJiosaavnEntries(ALBUM_MATCH_SERVICES, 'svc').map((service) => {
    const status = album[service.key] as string | undefined;
    const attempted = album[service.attempted];
    const state =
      status === 'matched' ? 'matched' : status === 'not_found' ? 'not-found' : 'pending';
    const tip: string[] = [];
    if (attempted)
      tip.push(
        i18nT('artist.meta.chipLast', {
          defaultValue: 'Last: {{when}}',
          when: new Date(String(attempted)).toLocaleString(dateLocale()),
        }),
      );
    tip.push(i18nT('artist.meta.chipRematch', { defaultValue: 'Click to rematch' }));
    return {
      service: service.svc,
      label: service.label,
      status: status || '—',
      className: `enhanced-match-chip clickable ${state}`,
      title: tip.join(' · '),
    };
  });
}

export const ALBUM_ENRICH_SERVICES = [
  { id: 'spotify', label: 'Spotify', icon: '🟢' },
  { id: 'musicbrainz', label: 'MusicBrainz', icon: '🟠' },
  { id: 'deezer', label: 'Deezer', icon: '🟣' },
  { id: 'jiosaavn', label: 'JioSaavn', icon: '🎵' },
  { id: 'discogs', label: 'Discogs', icon: '🟤' },
  { id: 'audiodb', label: 'AudioDB', icon: '🔵' },
  { id: 'itunes', label: 'iTunes', icon: '🔴' },
  { id: 'lastfm', label: 'Last.fm', icon: '⚪' },
  { id: 'genius', label: 'Genius', icon: '🟡' },
  { id: 'bandcamp', label: 'Bandcamp', icon: '🔹' },
];

export function albumEnrichServices() {
  return filterJiosaavnEntries(ALBUM_ENRICH_SERVICES, 'id');
}

/**
 * The disc:track slot a row occupies.
 *
 * Used ONLY to decide whether an expected-missing track is already owned —
 * never as a render key. See getAlbumTrackRows.
 */
export function trackSlotKey(track: Record<string, unknown>): string {
  const disc = Number(track.disc_number || track.expected_disc_number || 1);
  const num = Number(track.track_number || track.expected_track_number || 0);
  return `${disc}:${num}`;
}

export interface MissingTrackRow extends EnhancedTrack {
  _hasActionableContext: boolean;
  _missingExpected: true;
  _sourceTrack: Record<string, unknown>;
}

/**
 * An expected-but-missing track, flattened into the shape a track row expects.
 *
 * `_hasActionableContext` is the gate: without a title, a track number and SOME
 * source id there is nothing the row's actions could act on, so the row is
 * dropped rather than rendered as an inert placeholder.
 */
export function normalizeExpectedMissingTrack(
  source: Record<string, unknown>,
  album: EnhancedAlbum,
): MissingTrackRow {
  const title = (source.title || source.name || `Track ${source.track_number || '?'}`) as string;
  const sourceTrackId = (source.track_id || source.id || source.source_track_id || '') as string;
  const hasActionableContext = Boolean(
    title &&
    source.track_number &&
    (sourceTrackId ||
      source.spotify_track_id ||
      source.deezer_id ||
      source.itunes_track_id ||
      source.musicbrainz_recording_id),
  );
  return {
    id: `missing-${album.id}-${source.disc_number || 1}-${source.track_number || ''}`,
    title,
    track_number: (source.track_number || source.position || '') as string,
    disc_number: (source.disc_number || 1) as number,
    duration: (source.duration || source.duration_ms || 0) as number,
    spotify_track_id: source.spotify_track_id || (source.source === 'spotify' ? sourceTrackId : ''),
    deezer_id: source.deezer_id || (source.source === 'deezer' ? sourceTrackId : ''),
    itunes_track_id: source.itunes_track_id || (source.source === 'itunes' ? sourceTrackId : ''),
    musicbrainz_recording_id:
      source.musicbrainz_recording_id || (source.source === 'musicbrainz' ? sourceTrackId : ''),
    source: (source.source || source.metadata_source || '') as string,
    track_id: sourceTrackId,
    album_id: (source.album_id || source.source_album_id || '') as string,
    artists: (source.artists || source.artist_names || []) as unknown,
    _hasActionableContext: hasActionableContext,
    _missingExpected: true,
    _sourceTrack: source,
  };
}

/**
 * Owned tracks merged with expected-missing ones, sorted disc then track.
 *
 * Owned rows are keyed by track ID, NEVER by disc:track slot (#1051). Multi-disc
 * albums whose tags all claim disc 1 make disc1-trackN and disc2-trackN share a
 * slot; keying the map by slot silently overwrote one with the other and tracks
 * vanished from the table. The slot set is still what decides whether an
 * expected-missing row is already owned.
 */
export function getAlbumTrackRows(album: EnhancedAlbum): EnhancedTrack[] {
  const owned = Array.isArray(album.tracks) ? album.tracks : [];
  const rows = new Map<string, EnhancedTrack>();
  const ownedSlots = new Set<string>();

  for (const track of owned) {
    rows.set(`owned:${track.id}`, track);
    ownedSlots.add(trackSlotKey(track));
  }

  const explicitMissing = Array.isArray(album.missing_tracks) ? album.missing_tracks : [];
  for (const missing of explicitMissing) {
    const row = normalizeExpectedMissingTrack(missing as Record<string, unknown>, album);
    const key = trackSlotKey(row as Record<string, unknown>);
    if (row._hasActionableContext && !ownedSlots.has(key) && !rows.has(`missing:${key}`)) {
      rows.set(`missing:${key}`, row);
    }
  }

  return [...rows.values()].sort((a, b) => {
    const discDelta = Number(a.disc_number || 1) - Number(b.disc_number || 1);
    if (discDelta !== 0) return discDelta;
    const trackDelta = Number(a.track_number || 0) - Number(b.track_number || 0);
    if (trackDelta !== 0) return trackDelta;
    return String(a.title || '').localeCompare(String(b.title || ''));
  });
}

/**
 * The header's meta line.
 *
 * The track count reads "owned/expected" only when the album is INCOMPLETE;
 * a complete album shows a plain count rather than "12/12 tracks". Expected is
 * the largest of what we own, what we can show, and what the source claims — so
 * a source under-reporting its own tracklist cannot make a complete album look
 * over-full.
 */
export function expandedHeaderDetails(album: EnhancedAlbum, rows: EnhancedTrack[]): string {
  const details: string[] = [];
  if (album.year) details.push(String(album.year));

  const ownedCount = album.tracks ? album.tracks.length : 0;
  const expectedCount = Math.max(
    ownedCount,
    rows.length,
    Number(album.api_track_count || album.track_count || 0),
  );
  const missingCount = rows.filter((row) => (row as MissingTrackRow)._missingExpected).length;

  if (album._canonicalTracksLoading)
    details.push(
      i18nT('artist.enhancedAlbum.checkingTracklist', { defaultValue: 'checking tracklist' }),
    );
  if (expectedCount > ownedCount)
    details.push(
      i18nT('artist.enhancedAlbum.ownedOfExpected', {
        defaultValue: '{{owned}}/{{expected}} tracks',
        owned: ownedCount,
        expected: expectedCount,
      }),
    );
  else
    details.push(
      i18nT('artist.enhancedAlbum.trackCount', {
        count: ownedCount,
        defaultValue_one: '{{count}} track',
        defaultValue_other: '{{count}} tracks',
      }),
    );
  if (missingCount > 0)
    details.push(
      i18nT('artist.enhancedAlbum.missingCount', {
        count: missingCount,
        defaultValue_one: '{{count}} missing',
        defaultValue_other: '{{count}} missing',
      }),
    );

  let durationMs = 0;
  for (const track of album.tracks ?? []) durationMs += track.duration || 0;
  if (durationMs > 0) details.push(formatDurationMs(durationMs));

  if (album.label) details.push(String(album.label));
  // the release type used to trail here in caps; the header shows it as an
  // eyebrow above the title now, so it no longer repeats in the line

  return details.join(' · ');
}

export interface AlbumMetaField {
  key: string;
  label: string;
  value: string;
  type?: string;
  placeholder?: string;
}

/**
 * The editable album metadata fields, in the vanilla's order.
 *
 * `genres` is a comma-joined string in the form and an ARRAY on the record;
 * `explicit` is the string '1'/'0' rather than a checkbox.
 */
export function albumMetaFields(album: EnhancedAlbum): AlbumMetaField[] {
  return [
    {
      key: 'title',
      label: i18nT('artist.enhancedAlbum.fieldTitle', { defaultValue: 'Title' }),
      value: String(album.title || ''),
    },
    {
      key: 'year',
      label: i18nT('artist.enhancedAlbum.fieldYear', { defaultValue: 'Year' }),
      value: String(album.year || ''),
      type: 'number',
    },
    {
      key: 'release_date',
      label: i18nT('artist.enhancedAlbum.fieldReleaseDate', { defaultValue: 'Release Date' }),
      value: String(album.release_date || ''),
      placeholder: 'YYYY-MM-DD',
    },
    {
      key: 'genres',
      label: i18nT('artist.enhancedAlbum.fieldGenres', { defaultValue: 'Genres' }),
      value: Array.isArray(album.genres) ? album.genres.join(', ') : String(album.genres || ''),
    },
    {
      key: 'label',
      label: i18nT('artist.enhancedAlbum.fieldLabel', { defaultValue: 'Label' }),
      value: String(album.label || ''),
    },
    {
      key: 'style',
      label: i18nT('artist.enhancedAlbum.fieldStyle', { defaultValue: 'Style' }),
      value: String(album.style || ''),
    },
    {
      key: 'mood',
      label: i18nT('artist.enhancedAlbum.fieldMood', { defaultValue: 'Mood' }),
      value: String(album.mood || ''),
    },
    {
      key: 'record_type',
      label: i18nT('artist.enhancedAlbum.fieldType', { defaultValue: 'Type' }),
      value: String(album.record_type || 'album'),
    },
    {
      key: 'explicit',
      label: i18nT('artist.enhancedAlbum.fieldExplicit', { defaultValue: 'Explicit' }),
      value: album.explicit ? '1' : '0',
    },
  ];
}

/** #824: a release date may be just the year, year-month, or the full date. */
export const RELEASE_DATE_PATTERN = /^\d{4}(-\d{2}(-\d{2})?)?$/;

export interface AlbumMetaDiff {
  updates: Record<string, unknown>;
  /** True when a non-empty release date does not parse; nothing is saved. */
  invalidDate: boolean;
}

/**
 * Only what CHANGED, per field type.
 *
 * The diff matters: sending every field would overwrite columns another process
 * touched between load and save, and the empty-vs-null distinction is what
 * lets a user clear a field rather than merely blank the input.
 */
export function albumMetaUpdates(
  album: EnhancedAlbum,
  values: Record<string, string>,
): AlbumMetaDiff {
  const updates: Record<string, unknown> = {};
  let invalidDate = false;

  for (const [field, raw] of Object.entries(values)) {
    const value = String(raw ?? '').trim();

    if (field === 'genres') {
      const next = value
        ? value
            .split(',')
            .map((g) => g.trim())
            .filter(Boolean)
        : [];
      const original = Array.isArray(album.genres) ? album.genres : [];
      if (JSON.stringify(next) !== JSON.stringify(original)) updates[field] = next;
    } else if (field === 'year' || field === 'explicit' || field === 'track_count') {
      const numeric = value !== '' ? parseInt(value, 10) : null;
      // `|| null` treats a stored 0 (or an absent field) as null, so a
      // non-explicit album ALWAYS reports explicit:0 as a change. Verbatim
      // vanilla: it means a save on such an album is never a no-op, and the
      // "no changes" branch is only reachable for an explicit album. Fixing it
      // would change what gets written on every save.
      if (numeric !== (album[field] || null)) updates[field] = numeric;
    } else if (field === 'release_date') {
      if (value && !RELEASE_DATE_PATTERN.test(value)) {
        invalidDate = true;
        continue;
      }
      if ((value || '') !== (album.release_date || '')) updates[field] = value || null;
    } else if ((value || '') !== (album[field] || '')) {
      updates[field] = value || null;
    }
  }

  return { updates, invalidDate };
}

/**
 * Loose title key for owned-to-canonical matching.
 *
 * Mirrors core.library_reorganize._normalize_title: drop only the featured
 * credit, then treat every OTHER separator as whitespace. Keeping bracket
 * CONTENT rather than deleting it is what makes "X (Main Theme)" and
 * "X - Main Theme" line up.
 */
export function normTitleForMatch(value: unknown): string {
  return String(value || '')
    .toLowerCase()
    .replace(/[([]\s*(?:feat|ft|featuring)\b[^)\]]*[)\]]/g, ' ')
    .replace(/\s+(?:feat|ft|featuring)\b\.?\s.*$/g, ' ')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

/** Which source's tracklist counts as canonical, in priority order. */
export function getAlbumCanonicalSource(
  album: EnhancedAlbum,
): { source: string; id: string } | null {
  // Prefer the explicitly pinned canonical release when available.
  const pinnedSource = String(album.canonical_source || '')
    .trim()
    .toLowerCase();
  const pinnedId = String(album.canonical_album_id || '').trim();

  if (pinnedSource && pinnedId) {
    return { source: pinnedSource, id: pinnedId };
  }

  const priority: [string, string][] = [
    ['spotify', 'spotify_album_id'],
    ['deezer', 'deezer_id'],
    ['itunes', 'itunes_album_id'],
    ['musicbrainz', 'musicbrainz_release_id'],
    ['discogs', 'discogs_id'],
    ['tidal', 'tidal_id'],
    ['qobuz', 'qobuz_id'],
  ];
  for (const [source, key] of priority) {
    if (album[key]) return { source, id: String(album[key]) };
  }
  return null;
}

/**
 * Which canonical tracks we do not own.
 *
 * #916: multi-disc albums store disc_number = 1 for EVERY track (the scanner
 * does not split discs), so a strict slot match flags every canonical disc-2+
 * track as missing. Each canonical track matches by SLOT first, then falls back
 * to a normalised TITLE against any unused owned track — consuming each owned
 * track once, so genuine missings and duplicate titles still count correctly.
 */
export function deriveMissingTracks(
  album: EnhancedAlbum,
  canonicalTracks: Record<string, unknown>[],
): Record<string, unknown>[] {
  const owned = (album.tracks ?? []).map((track) => ({
    slot: trackSlotKey(track as Record<string, unknown>),
    title: normTitleForMatch(track.title || track.name),
    used: false,
  }));

  // '1:0' is the "no slot at all" key; indexing it would match everything.
  const slotIndex = new Map<string, number>();
  owned.forEach((entry, index) => {
    if (entry.slot !== '1:0' && !slotIndex.has(entry.slot)) slotIndex.set(entry.slot, index);
  });

  const missing: Record<string, unknown>[] = [];
  for (const track of canonicalTracks ?? []) {
    // Indexing the slotless '1:0' key above is dead defensively — a canonical
    // track with that key is skipped below, so the entry could never be looked
    // up. Kept because the vanilla wrote it.
    const key = trackSlotKey(track);
    const normalized = normalizeExpectedMissingTrack(track, album);
    if (key === '1:0' || !normalized._hasActionableContext) continue;

    const slotMatch = slotIndex.get(key);
    if (slotMatch != null && !owned[slotMatch].used) {
      owned[slotMatch].used = true;
      continue;
    }

    const title = normTitleForMatch(track.name || track.title);
    if (title) {
      const match = owned.find((entry) => !entry.used && entry.title === title);
      if (match) {
        match.used = true;
        continue;
      }
    }

    missing.push({
      ...track,
      name: track.name || track.title,
      duration_ms: track.duration_ms || track.duration || 0,
    });
  }
  return missing;
}

/** Flatten an /api/album/<id>/tracks payload into canonical track rows. */
export function normalizeCanonicalTracks(
  tracks: Record<string, unknown>[],
  source: string,
  albumSourceId: string,
  payloadSource?: string,
): Record<string, unknown>[] {
  return (tracks ?? []).map((track, index) => ({
    ...track,
    title: track.title || track.name || `Track ${track.track_number || index + 1}`,
    name: track.name || track.title || `Track ${track.track_number || index + 1}`,
    track_number: track.track_number || index + 1,
    disc_number: track.disc_number || 1,
    duration: track.duration || track.duration_ms || 0,
    source: payloadSource || source,
    track_id: track.id || track.track_id || '',
    // A source with no per-track id still needs a stable key, so one is
    // synthesised from the album and the slot.
    id:
      track.id ||
      track.track_id ||
      `${source}:${albumSourceId}:${track.disc_number || 1}:${track.track_number || index + 1}`,
  }));
}

/**
 * The canonical tracklist load (ensureEnhancedAlbumCanonicalTracks,
 * library.js:4122): fetch the source's tracklist for the album, diff it
 * against what we own, and hand back the patch the row folds into its album.
 *
 * This is the step the React port dropped. Every piece below it came across
 * (the diff, the missing-row normaliser, the Manage modal with "I Have This")
 * and nothing called it, so no album ever grew a missing row and the whole
 * flow sat unreachable behind green tests.
 *
 * Returns a patch rather than mutating: the row holds its album in state, and
 * a refetched album arrives without these fields, which is exactly when the
 * diff should run again.
 */
export async function loadCanonicalTracks(
  album: EnhancedAlbum,
  artistName: string,
): Promise<Partial<EnhancedAlbum>> {
  const canonical = getAlbumCanonicalSource(album);
  if (!canonical) return { _canonicalTracksLoaded: true };

  try {
    const params = new URLSearchParams({
      name: String(album.title || ''),
      artist: artistName,
      source: canonical.source,
    });
    const response = await fetch(`/api/album/${encodeURIComponent(canonical.id)}/tracks?${params}`);
    const data = await response.json();
    if (!response.ok || !data.success) {
      throw new Error(
        data.error ||
          i18nT('artist.enhancedAlbum.canonicalLoadFailed', {
            defaultValue: 'Failed to load canonical tracklist',
          }),
      );
    }
    const canonicalTracks = normalizeCanonicalTracks(
      Array.isArray(data.tracks) ? data.tracks : [],
      canonical.source,
      canonical.id,
      data.source,
    );
    return {
      canonical_tracks: canonicalTracks,
      api_track_count: Math.max(Number(album.api_track_count || 0), canonicalTracks.length),
      missing_tracks: deriveMissingTracks(album, canonicalTracks),
      _canonicalTracksLoaded: true,
    };
  } catch (error) {
    return {
      _canonicalTracksLoaded: true,
      _canonicalTracksError: error instanceof Error ? error.message : String(error),
    };
  }
}

export interface TrackMatchChip {
  service: string;
  label: string;
  matched: boolean;
  className: string;
  title: string;
}

const TRACK_MATCH_SERVICES = [
  { svc: 'spotify', col: 'spotify_track_id', label: 'SP' },
  { svc: 'musicbrainz', col: 'musicbrainz_recording_id', label: 'MB' },
  { svc: 'deezer', col: 'deezer_id', label: 'Dz' },
  { svc: 'jiosaavn', col: 'jiosaavn_id', label: 'JS' },
  { svc: 'audiodb', col: 'audiodb_id', label: 'ADB' },
  { svc: 'itunes', col: 'itunes_track_id', label: 'iT' },
  { svc: 'lastfm', col: 'lastfm_url', label: 'LFM' },
  { svc: 'genius', col: 'genius_id', label: 'Gen' },
  { svc: 'bandcamp', col: 'bandcamp_url', label: 'BC' },
];

/** A chip per service, matched or not — the gaps are the point. */
export function trackMatchChips(track: EnhancedTrack): TrackMatchChip[] {
  return filterJiosaavnEntries(TRACK_MATCH_SERVICES, 'svc').map((service) => {
    const id = track[service.col];
    const matched = Boolean(id);
    return {
      service: service.svc,
      label: service.label,
      matched,
      className: `enhanced-track-match-chip ${matched ? 'matched' : 'not-found'}`,
      title: matched
        ? `${service.svc}: ${id}`
        : i18nT('artist.enhancedAlbum.trackChipNoMatch', {
            defaultValue: '{{service}}: no match',
            service: service.svc,
          }),
    };
  });
}

export interface TrackColumn {
  label: string;
  cls: string;
  sortField?: string;
}

/**
 * The track table's columns.
 *
 * An admin gets a leading select-all cell (not in this list) and an actions
 * column that holds the per-track menu; everyone else gets a report column
 * instead. the write-tag column is gone: its buttons live in the row menu now.
 *
 * The header's admin `col-delete` does NOT match the body's
 * `col-track-actions` — verbatim from the vanilla, where the two drifted.
 */
export function trackColumns(admin: boolean): TrackColumn[] {
  return [
    { label: '', cls: 'col-play' },
    { label: '#', cls: 'col-num', sortField: 'track_number' },
    {
      label: i18nT('artist.enhancedAlbum.columnDisc', { defaultValue: 'Disc' }),
      cls: 'col-disc',
      sortField: 'disc_number',
    },
    {
      label: i18nT('artist.enhancedAlbum.columnTitle', { defaultValue: 'Title' }),
      cls: 'col-title',
      sortField: 'title',
    },
    {
      label: i18nT('artist.enhancedAlbum.columnTime', { defaultValue: 'Time' }),
      cls: 'col-duration',
      sortField: 'duration',
    },
    {
      label: i18nT('artist.enhancedAlbum.columnFormat', { defaultValue: 'Format' }),
      cls: 'col-format',
      sortField: 'format',
    },
    {
      label: i18nT('artist.enhancedAlbum.columnBitrate', { defaultValue: 'Bitrate' }),
      cls: 'col-bitrate',
      sortField: 'bitrate',
    },
    { label: 'BPM', cls: 'col-bpm', sortField: 'bpm' },
    {
      label: i18nT('artist.enhancedAlbum.columnFile', { defaultValue: 'File' }),
      cls: 'col-path',
    },
    {
      label: i18nT('artist.enhancedAlbum.columnSources', { defaultValue: 'Sources' }),
      cls: 'col-match',
    },
    { label: '', cls: 'col-queue' },
    admin ? { label: '', cls: 'col-delete' } : { label: '', cls: 'col-report' },
    { label: '', cls: 'col-mobile-actions' },
  ];
}

export interface TrackSort {
  field: string;
  ascending: boolean;
}

/** The sort arrow appended to a sorted column's label. */
export function sortIndicator(column: TrackColumn, sort: TrackSort | undefined): string {
  if (!sort || sort.field !== column.sortField) return column.label;
  return `${column.label}${sort.ascending ? ' ▲' : ' ▼'}`;
}

const NUMERIC_SORT_FIELDS = ['track_number', 'disc_number', 'bpm', 'bitrate', 'duration'];

/**
 * Sort tracks by a column, as sortEnhancedTracks did.
 *
 * A null always sinks, whichever direction the sort runs — the vanilla's rule,
 * and the reason an unset BPM never floats to the top of an ascending sort.
 */
export function sortTracks(
  tracks: EnhancedTrack[],
  field: string,
  ascending: boolean,
): EnhancedTrack[] {
  return [...tracks].sort((a, b) => {
    let valueA: unknown = field === 'format' ? extractFormat(a.file_path) : a[field];
    let valueB: unknown = field === 'format' ? extractFormat(b.file_path) : b[field];

    // A null always sinks, whichever direction the sort runs.
    if (valueA == null) return 1;
    if (valueB == null) return -1;

    if (NUMERIC_SORT_FIELDS.includes(field)) {
      return ascending ? Number(valueA) - Number(valueB) : Number(valueB) - Number(valueA);
    }
    valueA = String(valueA).toLowerCase();
    valueB = String(valueB).toLowerCase();
    return ascending
      ? (valueA as string).localeCompare(valueB as string)
      : (valueB as string).localeCompare(valueA as string);
  });
}

/** 320+ is high, 192+ medium, anything else low. */
export function bitrateClass(bitrate: unknown): string {
  const value = Number(bitrate) || 0;
  return value >= 320 ? 'high' : value >= 192 ? 'medium' : 'low';
}

const VBR_FORMATS = new Set(['OPUS', 'OGG', 'AAC', 'WMA']);

type BitrateTrack = {
  bitrate?: unknown;
  file_path?: unknown;
  bitrate_vbr?: unknown;
};

/** Opus/Vorbis are always VBR; AAC/WMA store an average; MP3 only when flagged. */
export function trackIsVbr(track: BitrateTrack): boolean {
  if (track.bitrate_vbr === true || track.bitrate_vbr === 1) return true;
  return VBR_FORMATS.has(extractFormat(track.file_path));
}

/** Library bitrate cell. VBR rows show a size/header average, not a CBR constant. */
export function formatTrackBitrate(track: BitrateTrack): string {
  const value = Number(track.bitrate) || 0;
  if (value <= 0) return '-';
  if (trackIsVbr(track)) return `~${value} kbps`;
  return `${value} kbps`;
}

export function trackBitrateTitle(track: BitrateTrack): string | undefined {
  const value = Number(track.bitrate) || 0;
  if (value <= 0) return undefined;
  if (trackIsVbr(track))
    return i18nT('artist.enhancedAlbum.averageBitrate', { defaultValue: 'Average bitrate (VBR)' });
  return undefined;
}

/** The base name of the file, or a "missing" note for an unowned row. */
export function trackFileName(track: EnhancedTrack): string {
  const path = track.file_path || '-';
  if ((track as { _missingExpected?: boolean })._missingExpected)
    return i18nT('artist.enhancedAlbum.missingFromLibrary', {
      defaultValue: 'Missing from library',
    });
  return path !== '-' ? String(path).split(/[\\/]/).pop() || '-' : '-';
}

/**
 * The queue payload for a library track.
 *
 * `is_library: true` is what tells the player this is a local file rather than
 * something to stream, and the art falls back to the ARTIST thumbnail so a
 * queued track from an album with no cover still shows something.
 */
/** what the add-to-playlist button adds: the row's title and artist, plus
 *  album and length to help identify pick the right version. */
export function playlistTrackPayload(
  track: EnhancedTrack,
  album: EnhancedAlbum,
  artist: Record<string, unknown> | undefined,
): UserPlaylistTrack | null {
  const text = (value: unknown) => (typeof value === 'string' ? value.trim() : '');
  const title = text(track.title);
  // a compilation row carries its own artist; the page's artist is the fallback
  const by = text(track.artist_name) || text(track.artist) || text(artist?.name);
  if (!title || !by) return null;
  return {
    track_name: title,
    artist_name: by,
    album_name: text(album.title),
    duration_ms: typeof track.duration === 'number' ? track.duration : 0,
    image_url: text(album.thumb_url) || null,
  };
}

export function queueTrackPayload(
  track: EnhancedTrack,
  album: EnhancedAlbum,
  artist: Record<string, unknown> | undefined,
) {
  const sourceTrack =
    ((track as unknown as { _sourceTrack?: Record<string, unknown> })._sourceTrack as
      | Record<string, unknown>
      | undefined) || {};
  const filePath = track.file_path || '';
  return {
    ...sourceTrack,
    title: track.title || 'Unknown Track',
    name: track.title || 'Unknown Track',
    artist: String(artist?.name || '') || 'Unknown Artist',
    artists: track.artists || sourceTrack.artists || [{ name: String(artist?.name || '') }],
    album: album.title || 'Unknown Album',
    file_path: filePath,
    filename: filePath,
    is_library: Boolean(filePath),
    playback_status: filePath ? 'ready' : 'missing',
    image_url: album.thumb_url || artist?.thumb_url || null,
    id: track.id,
    artist_id: artist?.id ?? null,
    album_id: album.id,
    bitrate: track.bitrate,
    sample_rate: track.sample_rate,
  };
}

/**
 * The default search text when re-matching a TRACK.
 *
 * Bandcamp alone gets the album name alongside the title: it searches release
 * pages, and a bare track title is ambiguous across compilations, remixes and
 * covers. Every other service takes an id directly and searched better with the
 * bare title.
 */
export function trackMatchQuery(
  service: string,
  track: EnhancedTrack,
  album: EnhancedAlbum,
): string {
  if (service === 'bandcamp') {
    return [album.title, track.title].filter(Boolean).join(' ');
  }
  return String(track.title || '');
}

const NUMERIC_EDIT_FIELDS = ['track_number', 'disc_number', 'bpm'];

export interface InlineEditInput {
  type: 'number' | 'text';
  className: string;
  step?: string;
  min?: string;
}

/** The input an inline-edited cell puts up, per field. */
export function inlineEditInput(field: string): InlineEditInput {
  const numeric = NUMERIC_EDIT_FIELDS.includes(field);
  return {
    type: numeric ? 'number' : 'text',
    className: `enhanced-inline-input${numeric ? ' num' : ''}`,
    // BPM is fractional; track and disc numbers are whole and start at 1.
    step: field === 'bpm' ? '0.1' : numeric ? '1' : undefined,
    min: field === 'track_number' || field === 'disc_number' ? '1' : undefined,
  };
}

/**
 * The value an inline edit sends.
 *
 * An unparseable number becomes NULL rather than NaN — which is how a user
 * clears a field — except `explicit`, which floors to 0 because the column is
 * a flag with no "unknown" state.
 */
export function inlineEditValue(field: string, raw: string): string | number | null {
  if (field === 'track_number' || field === 'disc_number') return parseInt(raw, 10) || null;
  if (field === 'bpm') return parseFloat(raw) || null;
  if (field === 'explicit') return parseInt(raw, 10) || 0;
  return raw;
}

/** What the cell shows once saved; an empty value reads as a dash. */
export function inlineEditDisplay(value: string | number | null): string {
  return value !== null && value !== '' ? String(value) : '-';
}

/** Track edits hit the track endpoint, album edits the album one. */
export function inlineEditUrl(type: 'track' | 'album', id: unknown): string {
  return type === 'track' ? `/api/library/track/${id}` : `/api/library/album/${id}`;
}

/**
 * The rows a sorted table renders.
 *
 * Missing rows always sink, in BOTH directions, and keep their own disc/track
 * order among themselves. They are not data for these columns — a row you do
 * not own has no bitrate, no format and no file — so interleaving them with
 * real tracks would sort on absence. Sinking them matches how sortTracks
 * already treats a null.
 *
 * With no active sort this is exactly getAlbumTrackRows: disc, then track,
 * then title. An untouched table looks the way it always has.
 */
export function sortedTrackRows(
  rows: EnhancedTrack[],
  sort: TrackSort | undefined,
): EnhancedTrack[] {
  if (!sort) return rows;

  const owned: EnhancedTrack[] = [];
  const missing: EnhancedTrack[] = [];
  for (const row of rows) {
    ((row as { _missingExpected?: boolean })._missingExpected ? missing : owned).push(row);
  }
  return [...sortTracks(owned, sort.field, sort.ascending), ...missing];
}
