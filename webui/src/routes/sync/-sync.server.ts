/**
 * The Server Manager tab's pure core + wire calls (pages-extra.js, whole file).
 *
 * This tab has NO engine coupling: it never touches downloads.js,
 * spotifyPlaylists or the discovery machinery, so unlike the account tabs it
 * needs no window bridge. `_serverEditorState` is script-scoped but only this
 * one file reads it, so it becomes ordinary React state.
 */

import { t as i18nT } from '@/i18n';

export interface ServerPlaylist {
  id: string;
  name: string;
  track_count?: number;
  /** the server user it belongs to, where the server says (navidrome) */
  owner?: string | null;
  /** the server won't let you edit it: a smart playlist, or someone else's */
  readonly?: boolean;
  /** Set by the split below, not by the backend. */
  _synced?: boolean;
}

/** someone else's playlists, for the admin (#1414) */
export interface ServerPlaylistGroup {
  /** the server user */
  owner: string;
  /** the SoulSync profile linked to that user, null when none is */
  profile: string | null;
  playlists: ServerPlaylist[];
}

/**
 * who the list was made for (#1414): the admin sees everything, a profile with
 * its own server user sees theirs, and a profile on the shared account sees
 * only what its own mirrors made.
 */
export type ServerPlaylistScope = 'admin' | 'own' | 'shared';

export interface ServerPlaylistsResponse {
  success?: boolean;
  error?: string;
  /** the media server doesn't answer: what to do is in Settings, Connections */
  not_connected?: boolean;
  server_type?: string;
  playlists?: ServerPlaylist[];
  /** #1542: playlists owned by other server admins (navidrome only) */
  server_admin?: ServerPlaylistGroup[];
  others?: ServerPlaylistGroup[];
  scope?: ServerPlaylistScope;
  acting_as?: string | null;
}

/**
 * Split the server's playlists into SYNCED and Other (59-73).
 *
 * A playlist counts as synced when its name appears in the mirrored list OR in
 * the sync history, matched trimmed and lower-cased. The returned order is
 * synced-then-unsynced, which is also the order `_serverPlaylists` keeps (75).
 */
export function splitServerPlaylists(
  playlists: readonly ServerPlaylist[],
  mirroredNames: readonly string[],
  historyNames: readonly string[],
): { synced: ServerPlaylist[]; unsynced: ServerPlaylist[] } {
  const key = (s: string) => s.trim().toLowerCase();
  const mirrored = new Set(mirroredNames.map(key));
  const history = new Set(historyNames.map(key));
  const synced: ServerPlaylist[] = [];
  const unsynced: ServerPlaylist[] = [];
  for (const pl of playlists) {
    const k = key(pl.name);
    if (mirrored.has(k) || history.has(k)) synced.push({ ...pl, _synced: true });
    else unsynced.push({ ...pl, _synced: false });
  }
  return { synced, unsynced };
}

/** 'Server Playlists (Plex)' — the server type, first letter upper (76-78).
 *  Without one (still loading, or not connected) no empty brackets. */
export function serverTabTitle(serverType: string | null | undefined): string {
  if (!serverType) return i18nT('sync.tabs.serverPlaylists', { defaultValue: 'Server Playlists' });
  return i18nT('sync.server.tabTitle', {
    defaultValue: 'Server Playlists ({{server}})',
    server: serverType.charAt(0).toUpperCase() + serverType.slice(1),
  });
}

/**
 * The card's hue, cycled per index (94). Cards continue the sequence across the
 * two sections — the Other section starts at synced.length (145), so the two
 * grids never repeat a colour side by side.
 */
export function serverCardHue(index: number): number {
  return (index * 37 + 200) % 360;
}

/**
 * ms → m:ss, or '' for nothing (_formatDurationMs, 484).
 *
 * ROUNDS to the nearest second — not floor. 1500ms reads '0:02' here where the
 * page's other duration helpers would say '0:01'. Transcribed, not unified.
 */
export function formatDurationMs(ms: number | null | undefined): string {
  if (!ms) return '';
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/* ── Wire calls ───────────────────────────────────────────────────────────── */

/**
 * The three PARALLEL loads (41-52). The mirrored and history responses are
 * each tolerated independently: the vanilla wraps both in try/catch and falls
 * back to [], so one failing endpoint still renders the list — it just cannot
 * mark anything synced.
 */
export async function fetchServerPlaylistData(): Promise<{
  data: ServerPlaylistsResponse;
  mirroredNames: string[];
  historyNames: string[];
}> {
  const [serverRes, mirroredRes, historyRes] = await Promise.all([
    fetch('/api/server/playlists'),
    fetch('/api/mirrored-playlists'),
    fetch('/api/sync/history/names'),
  ]);
  const data = (await serverRes.json()) as ServerPlaylistsResponse;

  let mirroredNames: string[] = [];
  try {
    const mirrored = await mirroredRes.json();
    if (Array.isArray(mirrored)) {
      // every name a mirror can sit on the server under (#1907): the sync
      // name it was written as, its alias, and the upstream name
      mirroredNames = (mirrored as Partial<MirroredMatch>[]).flatMap((p) =>
        [p.sync_name, p.display_name, p.name].filter((n): n is string => Boolean(n)),
      );
    }
  } catch {
    // 48: a failed mirrored fetch must not sink the list.
  }

  let historyNames: string[] = [];
  try {
    const history = await historyRes.json();
    if (Array.isArray(history)) historyNames = history as string[];
  } catch {
    // 51: same tolerance for the history names.
  }

  return { data, mirroredNames, historyNames };
}

/** The mirrored rows a server playlist's NAME matches (openServerPlaylistEditor, 158). */
export interface MirroredMatch {
  id: number;
  /** The UPSTREAM name. A rename never touches it (#1219). */
  name: string;
  /** The alias when the user has renamed this mirror, else the upstream name.
      The endpoint sends both; showing this is what makes a rename useful. */
  display_name?: string;
  /** The name sync writes the server playlist under: the alias, with a
      profile or source suffix when two mirrors would land on one name
      (core/playlists/sync_names). */
  sync_name?: string;
  /** The server playlist this mirror was last opened against, once linked. */
  server_playlist_id?: string | null;
  /** which server that id belongs to; an id from another server means nothing here */
  server_type?: string | null;
  source?: string;
  source_ref?: string;
  owner?: string;
  track_count?: number;
  updated_at?: string;
  mirrored_at?: string;
}

/**
 * The mirrors a server playlist belongs to (#1907). Tried strongest first, the
 * first tier with any match wins:
 *
 * 1. the server playlist id the mirror was linked to when last opened here
 * 2. its sync name, the exact name sync wrote the server playlist under
 * 3. its alias, then its upstream name (older syncs, or no sync name sent)
 *
 * Matching the upstream name alone missed every renamed mirror, and every one
 * sync had to give a suffix, so the page said no mirror existed. Names compare
 * trimmed and case-insensitive.
 *
 * A failed lookup is SWALLOWED (168-170): the vanilla logs and carries on with
 * an empty list, which lands the user in the server-only view rather than an
 * error.
 */
export async function fetchMirroredMatches(
  playlistName: string,
  serverPlaylistId?: string,
): Promise<MirroredMatch[]> {
  try {
    const response = await fetch('/api/mirrored-playlists');
    const rows = await response.json();
    if (!Array.isArray(rows)) return [];
    const mirrors = rows as MirroredMatch[];
    const key = playlistName.trim().toLowerCase();
    const same = (value: string | null | undefined) =>
      Boolean(value) && String(value).trim().toLowerCase() === key;
    const tiers: Array<(p: MirroredMatch) => boolean> = [
      (p) => Boolean(serverPlaylistId) && String(p.server_playlist_id ?? '') === serverPlaylistId,
      (p) => same(p.sync_name),
      (p) => same(p.display_name),
      (p) => same(p.name),
    ];
    for (const tier of tiers) {
      const hits = mirrors.filter(tier);
      if (hits.length) return hits;
    }
    return [];
  } catch {
    return [];
  }
}

/**
 * selectDisambigPlaylist re-fetches the FULL mirrored playlist by id before
 * opening the compare view (237-239) — the disambiguation list rows are only
 * list entries, and the compare view needs the whole object.
 */
export async function fetchMirroredPlaylistById(mirroredId: number): Promise<MirroredMatch> {
  const response = await fetch(`/api/mirrored-playlists/${mirroredId}`);
  return (await response.json()) as MirroredMatch;
}

/**
 * A mirror's copy on the server, the other way round from fetchMirroredMatches:
 * the playlist the mirror links to when that link is for this server, else the
 * one named what sync writes it as, else its alias, else its upstream name.
 * Names compare trimmed and case-insensitive. Only the profile's own playlists
 * count, which is where sync writes.
 */
export function findMirrorServerPlaylist(
  mirror: MirroredMatch,
  playlists: readonly ServerPlaylist[],
  serverType: string | undefined,
): ServerPlaylist | null {
  const linked = mirror.server_playlist_id ? String(mirror.server_playlist_id) : '';
  if (linked && (!mirror.server_type || mirror.server_type === serverType)) {
    const hit = playlists.find((p) => p.id === linked);
    if (hit) return hit;
  }
  const norm = (value: string | null | undefined) => (value ?? '').trim().toLowerCase();
  for (const name of [mirror.sync_name, mirror.display_name, mirror.name]) {
    const key = norm(name);
    if (!key) continue;
    const hit = playlists.find((p) => norm(p.name) === key);
    if (hit) return hit;
  }
  return null;
}

export type MirrorServerLookup =
  | { status: 'found'; playlist: ServerPlaylist; mirror: MirroredMatch; serverType?: string }
  | { status: 'not-synced'; mirror: MirroredMatch | null; serverType?: string }
  | { status: 'error'; message: string };

/** Where a mirror sits on the server, for opening the server editor from it. */
export async function locateMirrorOnServer(mirrorId: number): Promise<MirrorServerLookup> {
  try {
    const [serverRes, mirroredRes] = await Promise.all([
      fetch('/api/server/playlists'),
      fetch('/api/mirrored-playlists'),
    ]);
    const data = (await serverRes.json()) as ServerPlaylistsResponse;
    if (!data.success || !data.playlists) {
      return {
        status: 'error',
        message:
          data.error ||
          i18nT('sync.server.couldNotReachServer', {
            defaultValue: 'Could not reach your media server',
          }),
      };
    }
    const rows = (await mirroredRes.json()) as unknown;
    const mirror = Array.isArray(rows)
      ? ((rows as MirroredMatch[]).find((r) => r.id === mirrorId) ?? null)
      : null;
    if (!mirror) return { status: 'not-synced', mirror: null, serverType: data.server_type };
    const playlist = findMirrorServerPlaylist(mirror, data.playlists, data.server_type);
    return playlist
      ? { status: 'found', playlist, mirror, serverType: data.server_type }
      : { status: 'not-synced', mirror, serverType: data.server_type };
  } catch (error) {
    return {
      status: 'error',
      message:
        error instanceof Error
          ? error.message
          : i18nT('sync.server.couldNotReachServer', {
              defaultValue: 'Could not reach your media server',
            }),
    };
  }
}

/* ── The compare editor (247-354, 356-383, 490-583) ───────────────────────── */

export interface CompareTrack {
  /**
   * 'matched' | 'missing' | 'extra' in practice, but typed as a string: the
   * value is echoed into a CSS class and a data-status attribute (508), and the
   * filter compares against it directly, so an unrecognised status must flow
   * through rather than be narrowed away.
   */
  match_status: string;
  confidence?: number | null;
  /**
   * A durable manual match exists for this source track but could NOT be applied,
   * because the library track it points at isn't in this playlist yet (#1128).
   * Without this the row is a plain "missing" — identical to a track that was
   * never matched — so users re-match the same track every sync and nothing
   * tells them it already took. The real sync DOES honour the match.
   */
  has_manual_match?: boolean;
  source_track?: {
    position?: number;
    name?: string;
    artist?: string;
    image_url?: string;
    duration_ms?: number;
    /**
     * Read by the Find & Add body (924, 929) and by unmatch — nothing renders
     * them. They carry the durable manual match (#787) back to the backend.
     */
    source_track_id?: string;
    source?: string;
  } | null;
  server_track?: {
    id?: string;
    title?: string;
    artist?: string;
    thumb?: string;
    duration?: number;
    /**
     * Written by the in-place patch (953) and never rendered by this tab. Kept
     * because the patched object is the same shape a later full load returns.
     */
    album?: string;
  } | null;
  /** Set by the in-place patch only (959); no renderer reads it. */
  override?: boolean;
}

export interface CompareResponse {
  success?: boolean;
  error?: string;
  server_type?: string;
  server_track_count?: number;
  source_track_count?: number;
  order_status?: { out_of_order?: boolean } | null;
  server_order?: unknown[];
  tracks?: CompareTrack[];
  /** this profile may add a plex mood to the playlist's songs (admin, plex) */
  can_tag?: boolean;
}

/**
 * The source-column icons (313) — the SAME six as the disambiguation modal
 * (193), deliberately kept as one table because they are one table in the
 * vanilla too. Distinct from the SERVER icons below and from the mirrored tab's.
 */
export const COMPARE_SOURCE_ICONS: Readonly<Record<string, string>> = {
  spotify: '🟢',
  tidal: '🌊',
  youtube: '▶️',
  beatport: '🎛️',
  deezer: '🟣',
  file: '📄',
  newpipe: '▶️',
  setlistfm: '🎤',
  road_trip: '🚗',
  soundcloud: '☁️',
};

/** The server-column icons (314) — a third, smaller table. */
export const COMPARE_SERVER_ICONS: Readonly<Record<string, string>> = {
  plex: '🟠',
  jellyfin: '🟣',
  navidrome: '🔵',
};

/** 323: no mirrored playlist at all also falls back to the clipboard. */
export function compareSourceIcon(source: string | null | undefined): string {
  return COMPARE_SOURCE_ICONS[source ?? ''] ?? '📋';
}

/** 326: an unknown server type gets the laptop, not the Plex mark. */
export function compareServerIcon(serverType: string | null | undefined): string {
  return COMPARE_SERVER_ICONS[serverType ?? ''] ?? '💻';
}

/** 298 / 312 — 'Server' and 'Source' are the fallbacks, not empty strings. */
export function compareServerLabel(serverType: string | null | undefined): string {
  return serverType
    ? serverType.charAt(0).toUpperCase() + serverType.slice(1)
    : i18nT('sync.server.serverFallback', { defaultValue: 'Server' });
}

export function compareSourceLabel(
  source: string | null | undefined,
  hasMirrored: boolean,
): string {
  if (!hasMirrored) return i18nT('sync.server.sourceFallback', { defaultValue: 'Source' });
  if (source === 'newpipe') return 'NewPipe';
  if (source === 'setlistfm') return 'setlist.fm';
  if (source === 'road_trip') return 'Road trip';
  if (source === 'plugin') return 'Plugin';
  if (source === 'soundcloud') return 'SoundCloud';
  if (!source) return i18nT('sync.server.sourceFallback', { defaultValue: 'Source' });
  return source.charAt(0).toUpperCase() + source.slice(1);
}

export interface CompareStats {
  matched: number;
  missing: number;
  extra: number;
  total: number;
}

/** The three counts every label in the editor is derived from (356-359). */
export function compareStats(tracks: readonly CompareTrack[]): CompareStats {
  return {
    matched: tracks.filter((t) => t.match_status === 'matched').length,
    missing: tracks.filter((t) => t.match_status === 'missing').length,
    extra: tracks.filter((t) => t.match_status === 'extra').length,
    total: tracks.length,
  };
}

/**
 * The footer line (382). The denominator is matched+missing — NOT the total —
 * so extra server tracks never dilute the ratio; they get their own clause.
 */
export function compareFooterText(stats: CompareStats): string {
  const total = stats.matched + stats.missing;
  if (stats.extra > 0) {
    return i18nT('sync.server.footerWithExtra', {
      defaultValue: '{{matched}}/{{total}} matched · {{extra}} extra on server',
      matched: stats.matched,
      total,
      extra: stats.extra,
    });
  }
  return i18nT('sync.server.footerMatched', {
    defaultValue: '{{matched}}/{{total}} matched',
    matched: stats.matched,
    total,
  });
}

/** The four pill labels (373-378). */
export function compareFilterLabel(filter: string, stats: CompareStats): string {
  if (filter === 'all') {
    return i18nT('sync.server.filterAll', {
      count: stats.total,
      defaultValue: 'All ({{count}})',
    });
  }
  if (filter === 'matched') {
    return i18nT('sync.server.filterMatched', {
      count: stats.matched,
      defaultValue: 'Matched ({{count}})',
    });
  }
  if (filter === 'missing') {
    return i18nT('sync.server.filterMissing', {
      count: stats.missing,
      defaultValue: 'Missing ({{count}})',
    });
  }
  if (filter === 'extra') {
    return i18nT('sync.server.filterExtra', {
      count: stats.extra,
      defaultValue: 'Extra ({{count}})',
    });
  }
  return filter;
}

/**
 * Source rows that are one song on the server (#2059): row index -> the source
 * numbers of the other rows matched to the same server track.
 *
 * A playlist can carry a song twice (the album cut and the single, or simply
 * the same entry again) and both match the one copy in the library. The
 * server holds that track once, so 55 source tracks read as 54 on the server
 * with nothing missing and nothing extra, and nothing said which two.
 */
export function sharedServerRows(tracks: readonly CompareTrack[]): Map<number, number[]> {
  const rowsByServerId = new Map<string, number[]>();
  tracks.forEach((track, index) => {
    const id = track.server_track?.id;
    if (track.match_status !== 'matched' || id == null || id === '') return;
    const rows = rowsByServerId.get(String(id));
    if (rows) rows.push(index);
    else rowsByServerId.set(String(id), [index]);
  });
  const number = (index: number) => tracks[index].source_track?.position ?? index + 1;
  const shared = new Map<number, number[]>();
  for (const rows of rowsByServerId.values()) {
    if (rows.length < 2) continue;
    for (const row of rows) shared.set(row, rows.filter((other) => other !== row).map(number));
  }
  return shared;
}

/** The pill that shows only those rows. */
export function compareSharedLabel(sharedRows: number): string {
  return i18nT('sync.server.sharedLabel', {
    count: sharedRows,
    defaultValue: 'Same song ({{count}})',
  });
}

/** The mark on a shared row: which other source tracks it stands for. */
export function compareSharedMark(others: readonly number[]): string {
  return i18nT('sync.server.sharedMark', {
    defaultValue: 'Same song as {{refs}}',
    refs: others.map((n) => `#${n}`).join(', '),
  });
}

/** Why the two columns' counts differ, for the footer. */
export function compareSharedText(shared: ReadonlyMap<number, readonly number[]>): string {
  if (shared.size === 0) return '';
  let songs = 0;
  for (const others of shared.values()) songs += 1 / (others.length + 1);
  const onServer = Math.round(songs);
  if (onServer === 1) {
    return i18nT('sync.server.sharedTextOneSong', {
      count: shared.size,
      defaultValue:
        '{{count}} source tracks are one song on the server, so it holds {{fewer}} fewer',
      fewer: shared.size - onServer,
    });
  }
  return i18nT('sync.server.sharedTextSongs', {
    count: shared.size,
    defaultValue:
      '{{count}} source tracks are {{songs}} songs on the server, so it holds {{fewer}} fewer',
    songs: onServer,
    fewer: shared.size - onServer,
  });
}

/** The header meta line (301). */
export function compareMetaText(data: CompareResponse): string {
  return i18nT('sync.server.metaText', {
    defaultValue: '{{server}} · {{serverTracks}} server tracks · {{sourceTracks}} source tracks',
    server: compareServerLabel(data.server_type),
    serverTracks: data.server_track_count || 0,
    sourceTracks: data.source_track_count || 0,
  });
}

/**
 * The confidence badge (534-540). It renders ONLY for a matched row that
 * carries a confidence — null is different from 0 here, which is why the
 * vanilla tests `!= null` rather than truthiness.
 */
export function compareConfidenceBadge(
  track: CompareTrack,
): { percent: number; className: string } | null {
  if (track.match_status !== 'matched') return null;
  if (track.confidence == null) return null;
  const percent = Math.round(track.confidence * 100);
  const className = percent >= 100 ? 'exact' : percent >= 90 ? 'high' : 'fuzzy';
  return { percent, className };
}

/** The 'Find & add' hint under a missing row (566). */
export function compareMissingHint(track: CompareTrack): string {
  const src = track.source_track;
  return src ? `${src.artist || ''} — ${src.name}` : '';
}

/** GET the compare payload (276-283). */
export async function fetchComparePlaylist(
  playlistId: string,
  playlistName: string,
  mirroredId?: number,
): Promise<CompareResponse> {
  let url = `/api/server/playlist/${playlistId}/tracks?name=${encodeURIComponent(playlistName)}`;
  if (mirroredId) url += `&mirrored_playlist_id=${mirroredId}`;
  return (await (await fetch(url)).json()) as CompareResponse;
}

/* ── The pre-sync match editor (#1958) ────────────────────────────────────── */

/**
 * A mirrored playlist that has not synced has no server playlist to compare
 * with. What it has is the library track each song will sync as, so the editor
 * shows that and lets the user change it before the first sync. Same row shape
 * as the compare editor so the rows render the same.
 */
export interface PresyncTrack extends CompareTrack {
  mirror_track_id: number;
}

export interface PresyncResponse {
  success?: boolean;
  error?: string;
  server_type?: string;
  source_track_count?: number;
  server_track_count?: number;
  /** songs the background library check has not reached yet */
  unchecked?: number;
  tracks?: PresyncTrack[];
}

export async function fetchPresyncMatches(mirrorId: number): Promise<PresyncResponse> {
  return (await (
    await fetch(`/api/mirrored-playlists/${mirrorId}/presync`)
  ).json()) as PresyncResponse;
}

/** One slice of the background library check, so the editor opens checked. */
export async function checkMirrorLibrarySlice(
  mirrorId: number,
): Promise<{ success?: boolean; remaining?: number; error?: string }> {
  const response = await fetch(`/api/mirrored-playlists/${mirrorId}/check-library`, {
    method: 'POST',
  });
  return (await response.json()) as { success?: boolean; remaining?: number; error?: string };
}

export async function setPresyncMatch(
  mirrorId: number,
  mirrorTrackId: number,
  trackId: string,
  trackTitle: string,
): Promise<ServerMutationResponse> {
  const response = await fetch(`/api/mirrored-playlists/${mirrorId}/presync/match`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      mirror_track_id: mirrorTrackId,
      track_id: trackId,
      track_title: trackTitle,
    }),
  });
  return (await response.json()) as ServerMutationResponse;
}

export async function presyncUnmatch(
  mirrorId: number,
  mirrorTrackId: number,
  trackId: string,
): Promise<ServerMutationResponse> {
  const response = await fetch(`/api/mirrored-playlists/${mirrorId}/presync/unmatch`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mirror_track_id: mirrorTrackId, track_id: trackId }),
  });
  return (await response.json()) as ServerMutationResponse;
}

/* ── Search / Replace / Remove (746-1020) ─────────────────────────────────── */

export type ServerSearchMode = 'replace' | 'add';

/** A /api/library/search-tracks row (web_server.py 22459-22470). */
export interface LibrarySearchTrack {
  /** A database row id — a NUMBER over the wire, which is why every comparison
   *  and every request body coerces it with String() (863, 947). */
  id: string | number;
  title?: string;
  artist_name?: string;
  album_title?: string;
  album_thumb_url?: string;
  file_path?: string;
  bitrate?: number;
  duration?: number;
  /** false: the media server has no id for it yet, so it can't go on a
   *  server playlist (#2235). absent on older servers: treat as on it */
  on_server?: boolean;
}

export interface LibrarySearchResponse {
  success?: boolean;
  error?: string;
  tracks?: LibrarySearchTrack[];
}

/** The three write endpoints all answer in this shape (web_server.py 22099/22290/22383). */
export interface ServerMutationResponse {
  success?: boolean;
  message?: string;
  error?: string;
  /** Plex DELETES AND RECREATES the playlist, so the id can change under us (939). */
  new_playlist_id?: string;
}

/** 771: the same overlay serves both entry points, titled by mode. */
export function searchModalTitle(mode: ServerSearchMode): string {
  return mode === 'replace'
    ? i18nT('sync.server.searchTitleSwap', { defaultValue: 'Swap Track' })
    : i18nT('sync.server.searchTitleAdd', { defaultValue: 'Add Track to Server' });
}

export interface SearchSeed {
  query: string;
  contextArtist: string;
  contextName: string;
}

/**
 * What the overlay opens with (750-759).
 *
 * The query is the track NAME ALONE — deliberately, per the comment at 752: an
 * "artist title" blob searches worse than a title. The artist is kept
 * separately and sent as a relevance HINT (the backend ranks with it, it does
 * not filter — web_server.py 22424-22426), which is what stops "bad guy" by
 * Billie Eilish being buried under same-title tracks by other artists.
 *
 * The source side wins on every field, with the server side as the fallback;
 * note the query falls back on an EMPTY src.name, not merely a missing one.
 */
export function searchSeed(track: CompareTrack): SearchSeed {
  const src = track.source_track ?? {};
  const svr = track.server_track ?? {};
  return {
    query: src.name ? src.name.trim() : (svr.title || '').trim(),
    contextArtist: src.artist || svr.artist || '',
    contextName: src.name || svr.title || '',
  };
}

/** 859: only these seven extensions get a badge, and M4A is shown as AAC. */
const SEARCH_FORMATS = ['FLAC', 'MP3', 'OPUS', 'OGG', 'M4A', 'AAC', 'WAV'];

export function searchFormatBadge(filePath: string | null | undefined): string {
  const ext = (filePath || '').split('.').pop()?.toUpperCase() ?? '';
  if (!SEARCH_FORMATS.includes(ext)) return '';
  return ext === 'M4A' ? 'AAC' : ext;
}

/** 861. */
export function searchBitrateText(bitrate: number | null | undefined): string {
  return bitrate ? `${bitrate}k` : '';
}

/** 855 — pluralised, and 1 result really does read '1 result'. */
export function searchResultsHeaderText(count: number): string {
  return i18nT('sync.server.resultCount', {
    count,
    defaultValue_one: '{{count}} result',
    defaultValue_other: '{{count}} results',
  });
}

/**
 * Where a Find & Add lands on the server (908-911).
 *
 * The compare columns are in SOURCE order and missing rows occupy a slot on the
 * left with nothing on the right, so the server-side index is NOT the row
 * index: it is the count of rows before this one that actually have a server
 * track.
 */
export function addTrackPosition(tracks: readonly CompareTrack[], trackIndex: number): number {
  let position = 0;
  for (let k = 0; k < trackIndex; k++) {
    if (tracks[k]?.server_track) position++;
  }
  return position;
}

/**
 * The in-place patch after a successful swap/add (946-967).
 *
 * #1005: one Find & Add used to re-fetch and re-match the whole playlist,
 * throwing a 2,000-track compare back to 'Loading comparison...'. The write
 * already succeeded and the picked library track IS the server track (same id
 * space), so the pair is patched instead. Order status and the header counts
 * deliberately go stale until the next full open.
 *
 * The link case at the end is the subtle one: the picked track may ALREADY sit
 * in the list as an 'extra' row, because the backend links rather than
 * duplicating. That row is dropped, or the track shows twice.
 *
 * Declared divergence: the vanilla mutates the row objects and the array in
 * place; this returns new ones because React re-renders off identity. The
 * resulting list is the same either way.
 */
export function applyPickedTrack(
  tracks: readonly CompareTrack[],
  trackIndex: number,
  newTrackId: string,
  picked: LibrarySearchTrack,
): CompareTrack[] {
  const track = tracks[trackIndex];
  if (!track) return tracks.slice();
  const next = tracks.slice();
  next[trackIndex] = {
    ...track,
    server_track: {
      id: String(newTrackId),
      title: picked.title || '',
      artist: picked.artist_name || '',
      album: picked.album_title || '',
      duration: picked.duration || 0,
      thumb: picked.album_thumb_url || '',
    },
    match_status: 'matched',
    confidence: 1.0,
    override: true,
  };
  const dupIndex = next.findIndex(
    (row, index) =>
      index !== trackIndex &&
      !row.source_track &&
      row.server_track &&
      String(row.server_track.id) === String(newTrackId),
  );
  if (dupIndex >= 0) next.splice(dupIndex, 1);
  return next;
}

/**
 * The in-place patch after a successful remove (1006-1012).
 *
 * A matched pair keeps its source side and becomes 'missing' — the row stays,
 * so the two columns stay paired. An extra row has no source side to keep, so
 * it goes entirely.
 */
export function applyRemovedTrack(
  tracks: readonly CompareTrack[],
  trackIndex: number,
): CompareTrack[] {
  const track = tracks[trackIndex];
  // The vanilla's splice() on an out-of-range index removes nothing, so an
  // unchanged list is the same outcome.
  if (!track) return tracks.slice();
  const next = tracks.slice();
  if (track.source_track) {
    next[trackIndex] = { ...track, server_track: null, match_status: 'missing', confidence: 0.0 };
  } else {
    next.splice(trackIndex, 1);
  }
  return next;
}

/**
 * Unmatch a wrong pairing: the source row goes back to missing, and the
 * server track stays in the playlist, so it reappears as an extra at the end,
 * where the backend files every unclaimed server track.
 */
export function applyUnmatchedTrack(
  tracks: readonly CompareTrack[],
  trackIndex: number,
): CompareTrack[] {
  const track = tracks[trackIndex];
  if (!track?.source_track || !track.server_track) return tracks.slice();
  const next = tracks.slice();
  next[trackIndex] = {
    ...track,
    server_track: null,
    match_status: 'missing',
    confidence: 0.0,
    has_manual_match: false,
  };
  next.push({ source_track: null, server_track: track.server_track, match_status: 'extra' });
  return next;
}

/** only a pairing with ids on both sides can be filed as rejected. */
export function canUnmatch(track: CompareTrack): boolean {
  return (
    track.match_status === 'matched' &&
    Boolean(track.source_track?.source_track_id) &&
    Boolean(track.server_track?.id)
  );
}

export async function unmatchServerTrack(
  playlistId: string,
  playlistName: string,
  sourceTrackId: string,
  serverTrackId: string,
): Promise<ServerMutationResponse> {
  const response = await fetch(`/api/server/playlist/${playlistId}/unmatch-track`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      playlist_name: playlistName,
      source_track_id: sourceTrackId,
      server_track_id: serverTrackId,
    }),
  });
  return (await response.json()) as ServerMutationResponse;
}

/** 837-838: limit is fixed at 20; the artist hint is omitted when empty. */
export async function searchLibraryTracks(
  query: string,
  artistHint: string,
): Promise<LibrarySearchResponse> {
  const url =
    `/api/library/search-tracks?q=${encodeURIComponent(query)}&limit=20` +
    (artistHint ? `&artist=${encodeURIComponent(artistHint)}` : '');
  return (await (await fetch(url)).json()) as LibrarySearchResponse;
}

/**
 * 896-904, plus the source_* fields Find & Add always sent (#1159). Without
 * them the backend had nothing to persist, so fixing a bad match was only a
 * playlist edit: the sync's cached auto-match survived, the next compare
 * re-pinned the wrong track, and the hand-picked one landed in Extras. Same
 * payload shape as addServerTrack — the confidence-1.0 write this enables also
 * overwrites the bad cached row.
 */
export async function replaceServerTrack(
  playlistId: string,
  playlistName: string,
  oldTrackId: string | undefined,
  newTrackId: string,
  sourceTrack: NonNullable<CompareTrack['source_track']> | null | undefined,
  mirroredSource: string | null | undefined,
): Promise<ServerMutationResponse> {
  const src = sourceTrack ?? {};
  const response = await fetch(`/api/server/playlist/${playlistId}/replace-track`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      old_track_id: oldTrackId,
      new_track_id: newTrackId,
      playlist_name: playlistName,
      source_track_id: src.source_track_id || '',
      source_title: src.name || '',
      source_artist: src.artist || '',
      source: src.source || mirroredSource || '',
    }),
  });
  return (await response.json()) as ServerMutationResponse;
}

/**
 * 917-931. The four source_* fields are what make the pick DURABLE: the
 * backend stores them as a manual match override (#787) so later syncs pair the
 * two automatically. `source` falls back to the mirrored playlist's provider
 * because a source track only carries its own when the compare came from a
 * mirrored playlist.
 */
export async function addServerTrack(
  playlistId: string,
  playlistName: string,
  newTrackId: string,
  position: number,
  sourceTrack: NonNullable<CompareTrack['source_track']> | null | undefined,
  mirroredSource: string | null | undefined,
): Promise<ServerMutationResponse> {
  const src = sourceTrack ?? {};
  const response = await fetch(`/api/server/playlist/${playlistId}/add-track`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      track_id: newTrackId,
      playlist_name: playlistName,
      position,
      source_track_id: src.source_track_id || '',
      source_title: src.name || '',
      source_artist: src.artist || '',
      source: src.source || mirroredSource || '',
    }),
  });
  return (await response.json()) as ServerMutationResponse;
}

/** 991-998. */
export async function removeServerTrack(
  playlistId: string,
  playlistName: string,
  trackId: string,
): Promise<ServerMutationResponse> {
  const response = await fetch(`/api/server/playlist/${playlistId}/remove-track`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ track_id: trackId, playlist_name: playlistName }),
  });
  return (await response.json()) as ServerMutationResponse;
}

/**
 * Delete the whole server playlist — SoulSync-made or not. The name rides
 * along because the id the page holds can be stale (Plex deletes and makes a
 * playlist again on edit); the backend re-resolves by name when it is.
 */
export async function deleteServerPlaylist(
  playlistId: string,
  playlistName: string,
): Promise<ServerMutationResponse> {
  const response = await fetch(`/api/server/playlist/${playlistId}/delete`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ playlist_name: playlistName }),
  });
  return (await response.json()) as ServerMutationResponse;
}

export interface AdoptResponse {
  success?: boolean;
  error?: string;
  id?: number;
  name?: string;
  track_count?: number;
  skipped?: number;
}

/** a server playlist soulsync didn't make becomes a My Playlist under the
 *  same name, each track pinned to its server track */
export async function adoptServerPlaylist(
  playlistId: string,
  playlistName: string,
): Promise<AdoptResponse> {
  const response = await fetch(`/api/server/playlist/${playlistId}/adopt`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: playlistName }),
  });
  return (await response.json()) as AdoptResponse;
}

export interface TagMoodResponse {
  success: boolean;
  error?: string;
  tag?: string;
  total?: number;
}

/** add a mood tag to every song on a plex playlist (admin, plex only), so a
 *  plex smart playlist can start from "mood is <tag>". runs in the background */
export async function tagServerPlaylistMood(
  playlistId: string,
  playlistName: string,
  tag: string,
): Promise<TagMoodResponse> {
  const response = await fetch(`/api/server/playlist/${playlistId}/tag-mood`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: playlistName, tag }),
  });
  return (await response.json()) as TagMoodResponse;
}

/* ── M3U export (632-696) ─────────────────────────────────────────────────── */

export interface M3uTrack {
  name?: string;
  artist: string;
  duration_ms: number;
}

/**
 * The tracks the export sends (645-651): the ones physically ON the server,
 * which is matched + extra. A missing row has no server track and no file to
 * point at, so it is not in the file.
 */
export function serverM3uTracks(tracks: readonly CompareTrack[]): M3uTrack[] {
  return tracks
    .filter((t) => t.server_track)
    .map((t) => ({
      name: t.server_track?.title,
      artist: t.server_track?.artist || '',
      duration_ms: t.server_track?.duration || 0,
    }));
}

/** 676: the characters a filesystem will not take, flattened to a dash. */
export function m3uFileName(playlistName: string | null | undefined): string {
  return `${(playlistName || 'Playlist').replace(/[/\\?%*:|"<>]/g, '-')}.m3u`;
}

/**
 * 688-689. `found` counts the server tracks the backend could resolve to a real
 * library file path; anything SoulSync does not own is skipped, because there is
 * no path to write for it. The note only calls that out when some were lost.
 */
export function m3uExportNote(found: number, total: number): string {
  return found < total
    ? i18nT('sync.server.m3uNoteLibrary', {
        defaultValue: ' ({{found}}/{{total}} in library)',
        found,
        total,
      })
    : i18nT('sync.server.m3uNoteTracks', {
        defaultValue: ' ({{found}} tracks)',
        found,
      });
}

export interface M3uResponse {
  success?: boolean;
  error?: string;
  m3u_content?: string;
  stats?: { found?: number } | null;
}

/**
 * 659-673. force:true bypasses the auto-save `m3u_export.enabled` gate — this
 * is a manual, on-demand export — and save_to_disk:true also writes it
 * server-side so a media server can read it.
 *
 * Throws on failure, which is how the vanilla routes both arms into one catch.
 * Note the check is `success === false`, so a response that omits `success`
 * entirely is treated as a SUCCESS.
 */
export async function exportServerM3u(
  playlistName: string | null | undefined,
  tracks: readonly M3uTrack[],
): Promise<M3uResponse> {
  const response = await fetch('/api/generate-playlist-m3u', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      playlist_name: playlistName || 'Playlist',
      tracks,
      context_type: 'playlist',
      save_to_disk: true,
      force: true,
    }),
  });
  const data = (await response.json()) as M3uResponse;
  if (!response.ok || data.success === false) {
    throw new Error(
      data.error || i18nT('sync.server.exportFailed', { defaultValue: 'Export failed' }),
    );
  }
  return data;
}

/**
 * The browser-side download (677-685).
 *
 * Deliberately NOT routed through routes/library's downloadExport: that one
 * names the file its own way, picks its own mime, toasts on its own and revokes
 * the object URL a second later. This is a transcription of a different
 * function, so it stays a separate one.
 */
export function downloadM3u(content: string, fileName: string): void {
  const blob = new Blob([content || ''], { type: 'audio/x-mpegurl;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

/* ── The order view + align (385-482) ─────────────────────────────────────── */

/** A row of `server_order` — the server's ACTUAL sequence (295, 394-406). */
export interface ServerOrderTrack {
  title?: string;
  artist?: string;
  thumb?: string;
}

/**
 * 412: the three servers whose clients implement a reorder primitive. The
 * backend gates on the SAME three (web_server.py 22014) — checked, not assumed;
 * its docstring still says "Navidrome only for now" and is simply stale.
 */
export const ALIGNABLE_SERVERS: readonly string[] = ['navidrome', 'plex', 'jellyfin'];

export function canAlignServer(serverType: string | null | undefined): boolean {
  return ALIGNABLE_SERVERS.includes(serverType ?? '');
}

/**
 * 390-391: the heading's label. The vanilla defaults the TYPE to 'server' and
 * then capitalises, where compareServerLabel defaults the LABEL to 'Server';
 * both land on 'Server', so this reuses that one rather than carrying a second
 * copy of the same output.
 */
export function orderModalTitle(serverType: string | null | undefined): string {
  return i18nT('sync.server.orderTitle', {
    defaultValue: '{{server}} playlist order',
    server: compareServerLabel(serverType),
  });
}

/**
 * The ids the align POST carries (454-456).
 *
 * MATCHED rows only, in SOURCE order — which is the whole point: the backend
 * rewrites the playlist into exactly this sequence. Missing rows have no server
 * track to name and extras are governed by keep_extras instead, so neither
 * belongs here. `id != null` keeps an id of 0 or '', which `id &&` would drop.
 */
export function alignMatchedIds(tracks: readonly CompareTrack[]): string[] {
  return tracks
    .filter((t) => t.match_status === 'matched' && t.server_track && t.server_track.id != null)
    .map((t) => String(t.server_track?.id));
}

export interface AlignResponse {
  success?: boolean;
  error?: string;
  track_count?: number;
  kept_extras?: boolean;
}

/** 462-470. */
export async function alignServerPlaylist(
  playlistId: string,
  playlistName: string,
  matchedIds: readonly string[],
  keepExtras: boolean,
): Promise<AlignResponse> {
  const response = await fetch(`/api/server/playlist/${playlistId}/align`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      playlist_name: playlistName || '',
      matched_ids: matchedIds,
      keep_extras: !!keepExtras,
    }),
  });
  return (await response.json()) as AlignResponse;
}

/** 988: the confirm copy, verbatim, with the server track's own title. */
export function removeConfirmOptions(track: CompareTrack | undefined): {
  title: string;
  message: string;
  confirmText: string;
  destructive: boolean;
} {
  return {
    title: i18nT('sync.server.removeConfirmTitle', { defaultValue: 'Remove Track' }),
    message: i18nT('sync.server.removeConfirmMessage', {
      defaultValue: 'Remove "{{title}}" from this playlist?',
      title:
        track?.server_track?.title ||
        i18nT('sync.server.removeConfirmThisTrack', { defaultValue: 'this track' }),
    }),
    confirmText: i18nT('sync.server.removeConfirmButton', { defaultValue: 'Remove' }),
    destructive: true,
  };
}
