/**
 * Playlist Explorer — the pure core (pages-extra.js:1-1134).
 *
 * Everything here is derivation the vanilla did inline inside a template
 * literal or a DOM walk: badge precedence, the 50% thin-discovery signal, the
 * tree's row shape, the bezier geometry, the zoom clamp. Extracted so the port
 * can be proven against the original without a DOM.
 *
 * Line references are to the pre-port `webui/static/pages-extra.js`.
 */

import { t as i18nT } from '@/i18n';

import type {
  ExplorerAlbum,
  ExplorerArtist,
  ExplorerArtistSection,
  MirroredPlaylist,
} from './-explorer.types';

// ── Picker cards ──────────────────────────────────────────────────────────

/** _explorerLoadPlaylists (:74) — the tab labels; anything unlisted is Title-cased. */
const SOURCE_NAMES: Record<string, () => string> = {
  spotify: () => 'Spotify',
  tidal: () => 'Tidal',
  deezer: () => 'Deezer',
  youtube: () => 'YouTube',
  beatport: () => 'Beatport',
  file: () => i18nT('sync.explorer.sourceFile', { defaultValue: 'File' }),
  other: () => i18nT('sync.explorer.sourceOther', { defaultValue: 'Other' }),
  // the tabs showed raw ids like Spotify_public and Soulsync_discovery (#1909)
  spotify_public: () => i18nT('sync.explorer.sourceSpotifyLink', { defaultValue: 'Spotify Link' }),
  itunes_link: () => i18nT('sync.explorer.sourceItunesLink', { defaultValue: 'iTunes Link' }),
  listenbrainz: () => 'ListenBrainz',
  lastfm: () => 'Last.fm',
  qobuz: () => 'Qobuz',
  metasync: () => 'MetaSync',
  soulsync: () => 'SoulSync',
  soulsync_discovery: () => 'SoulSync Discovery',
  soulsync_smart: () =>
    i18nT('sync.explorer.sourceSmartPlaylists', { defaultValue: 'Smart playlists' }),
  soulsync_mix: () => i18nT('sync.explorer.sourceYourMixes', { defaultValue: 'Your mixes' }),
};

export function explorerSourceKey(playlist: MirroredPlaylist): string {
  return (playlist.source || 'other').toLowerCase();
}

export function explorerSourceLabel(source: string): string {
  if (SOURCE_NAMES[source]) return SOURCE_NAMES[source]();
  return source
    .split('_')
    .map((w) => (w ? w.charAt(0).toUpperCase() + w.slice(1) : w))
    .join(' ');
}

export interface ExplorerSourceGroup {
  source: string;
  label: string;
  count: number;
  playlists: MirroredPlaylist[];
}

/**
 * _explorerLoadPlaylists (:50) — group by lowercased source, first-seen order. The tab strip hides
 * itself at one source, and the active source falls back to the first group.
 */
export function groupPlaylistsBySource(
  playlists: MirroredPlaylist[],
  activeSource?: string | null,
): { groups: ExplorerSourceGroup[]; showTabs: boolean; activeSource: string | null } {
  const groups: ExplorerSourceGroup[] = [];
  const byKey = new Map<string, ExplorerSourceGroup>();
  for (const playlist of playlists) {
    const source = explorerSourceKey(playlist);
    let group = byKey.get(source);
    if (!group) {
      group = { source, label: explorerSourceLabel(source), count: 0, playlists: [] };
      byKey.set(source, group);
      groups.push(group);
    }
    group.playlists.push(playlist);
    group.count += 1;
  }
  const active =
    activeSource && byKey.has(activeSource) ? activeSource : (groups[0]?.source ?? null);
  return { groups, showTabs: groups.length > 1, activeSource: active };
}

export type ExplorerBadgeKind =
  | 'downloaded'
  | 'explored'
  | 'wishlisted'
  | 'ready'
  | 'needs-discovery';

export interface ExplorerBadge {
  kind: ExplorerBadgeKind;
  title: string;
  /** The glyph or the percentage the vanilla printed inside the pill. */
  text: string;
}

export interface ExplorerCardView {
  total: number;
  discovered: number;
  pct: number;
  /** Below 50% the card warns (needs-discovery badge, Discover button) but still
   * opens — the old click gate is gone (#1289). */
  isReady: boolean;
  isFullyDiscovered: boolean;
  wasExplored: boolean;
  wishlisted: number;
  inLibrary: number;
  badge: ExplorerBadge | null;
  /** The meta line's tail and the class the vanilla wrapped it in (explorerRenderPickerCards :134). */
  metaText: string;
  metaClass: 'explorer-picker-discovered' | 'explorer-picker-not-ready' | null;
  /** The second meta row, empty when neither counter applies (explorerRenderPickerCards :146). */
  statusParts: { className: string; text: string }[];
  showDiscoverButton: boolean;
}

/**
 * explorerRenderPickerCards (:102) — the whole card derivation. The badge ladder is a precedence
 * chain, not a set of independent flags: an explored playlist never shows its
 * wishlist heart, and a mostly-owned one never shows either.
 */
export function explorerCardView(playlist: MirroredPlaylist): ExplorerCardView {
  const total = playlist.total_count || playlist.track_count || 0;
  const discovered = playlist.discovered_count || 0;
  const pct = total > 0 ? Math.round((discovered / total) * 100) : 0;
  const isReady = pct >= 50;
  const isFullyDiscovered = pct === 100;
  const wasExplored = !!(playlist.explored_at || playlist.explored);
  const wishlisted = playlist.wishlisted_count || 0;
  const inLibrary = playlist.in_library_count || 0;

  let badge: ExplorerBadge | null = null;
  if (inLibrary > 0 && inLibrary >= total * 0.8) {
    badge = {
      kind: 'downloaded',
      title: i18nT('sync.explorer.badgeMostInLibrary', { defaultValue: 'Most tracks in library' }),
      text: '✓',
    };
  } else if (wasExplored) {
    badge = {
      kind: 'explored',
      title: i18nT('sync.explorer.badgeAlreadyExplored', { defaultValue: 'Already explored' }),
      text: '✓',
    };
  } else if (wishlisted > 0) {
    badge = {
      kind: 'wishlisted',
      title: i18nT('sync.explorer.badgeTracksWishlisted', { defaultValue: 'Tracks wishlisted' }),
      text: '♥',
    };
  } else if (isFullyDiscovered) {
    badge = {
      kind: 'ready',
      title: i18nT('sync.explorer.badgeReadyToExplore', { defaultValue: 'Ready to explore' }),
      text: '★',
    };
  } else if (!isReady) {
    badge = {
      kind: 'needs-discovery',
      title: i18nT('sync.explorer.badgeNeedsDiscovery', {
        defaultValue: 'Needs discovery ({{pct}}%)',
        pct,
      }),
      text: `${pct}%`,
    };
  }

  let metaText: string;
  let metaClass: ExplorerCardView['metaClass'];
  if (isFullyDiscovered) {
    metaText = i18nT('sync.explorer.fullyDiscovered', { defaultValue: 'Fully discovered' });
    metaClass = 'explorer-picker-discovered';
  } else if (isReady) {
    metaText = i18nT('sync.explorer.pctDiscovered', {
      defaultValue: '{{pct}}% discovered',
      pct,
    });
    metaClass = null;
  } else {
    metaText = i18nT('sync.explorer.pctDiscovered', {
      defaultValue: '{{pct}}% discovered',
      pct,
    });
    metaClass = 'explorer-picker-not-ready';
  }

  const statusParts: { className: string; text: string }[] = [];
  if (inLibrary > 0) {
    statusParts.push({
      className: 'explorer-picker-in-library',
      text: i18nT('sync.explorer.inLibraryCount', {
        defaultValue: '{{count}} in library',
        count: inLibrary,
      }),
    });
  }
  if (wishlisted > 0) {
    statusParts.push({
      className: 'explorer-picker-wishlisted',
      text: i18nT('sync.explorer.wishlistedCount', {
        defaultValue: '{{count}} wishlisted',
        count: wishlisted,
      }),
    });
  }

  return {
    total,
    discovered,
    pct,
    isReady,
    isFullyDiscovered,
    wasExplored,
    wishlisted,
    inLibrary,
    badge,
    metaText,
    metaClass,
    statusParts,
    showDiscoverButton: !isReady,
  };
}

// ── Tree shape ────────────────────────────────────────────────────────────

/**
 * _explorerRenderArtistNode (:428) — the branch/node id stem. Collision-prone by construction (every
 * non-alphanumeric collapses to `_`, so "AC/DC" and "AC-DC" share a key), but
 * the selection set and the album fallback ids are both built from it, so it
 * is kept verbatim.
 */
export function explorerArtistKey(name: string | null | undefined): string {
  return (name || '').replace(/[^a-zA-Z0-9]/g, '_');
}

/** _explorerGetOrCreateRow (:407) — row N holds N+2 artists, which is what gives the tree its taper. */
export function explorerRowCapacity(rowIndex: number): number {
  return rowIndex + 2;
}

/**
 * _explorerGetOrCreateRow (:402) — the streamed rows, resolved up front. Artists arrive one NDJSON
 * line at a time and land in the last row until it fills, so the sizes run
 * 2, 3, 4, 5… with the final row possibly short.
 */
export function planArtistRows(artistCount: number): number[] {
  const rows: number[] = [];
  let remaining = artistCount;
  let rowIndex = 0;
  while (remaining > 0) {
    const take = Math.min(remaining, explorerRowCapacity(rowIndex));
    rows.push(take);
    remaining -= take;
    rowIndex += 1;
  }
  return rows;
}

/** planArtistRows applied to the artists themselves — the rendered rows. */
export function chunkArtistRows<T>(items: T[]): T[][] {
  const rows: T[][] = [];
  let offset = 0;
  for (const size of planArtistRows(items.length)) {
    rows.push(items.slice(offset, offset + size));
    offset += size;
  }
  return rows;
}

/** explorerToggleArtist (:470) — real Spotify id when there is one, else a positional stand-in. */
export function explorerAlbumNodeId(
  album: ExplorerAlbum,
  artistKey: string,
  index: number,
): string {
  return album.spotify_id || `${artistKey}_${index}`;
}

/**
 * explorerToggleAlbum (:561) — the tracklist fetch only fires for real ids. The vanilla's test is
 * "does it contain an underscore", which works because the fallback key is the
 * only id that can and Spotify's base62 ids never do.
 */
export function isRealAlbumId(id: string): boolean {
  return !id.includes('_');
}

/** explorerToggleArtist (:475), explorerAddToWishlist (:667) — the type pill. */
export function explorerAlbumTypeLabel(albumType: string | null | undefined): string {
  if (albumType === 'single') {
    return i18nT('sync.explorer.albumTypeSingle', { defaultValue: 'Single' });
  }
  if (albumType === 'ep') return i18nT('sync.explorer.albumTypeEp', { defaultValue: 'EP' });
  return i18nT('sync.explorer.albumTypeAlbum', { defaultValue: 'Album' });
}

/** _formatDuration (:542) — blank rather than "0:00" when the API omits the duration. */
export function explorerFormatDuration(ms: number | null | undefined): string {
  if (!ms) return '';
  const minutes = Math.floor(ms / 60000);
  const seconds = Math.floor((ms % 60000) / 1000);
  return `${minutes}:${seconds.toString().padStart(2, '0')}`;
}

/**
 * explorerBuildTree (:320) — the build progress bar and its caption.
 *
 * One deliberate divergence: the vanilla divided by the streamed total with no
 * guard, so a playlist reporting 0 artists wrote `width: NaN%` into the bar.
 * Zero here instead.
 */
export function explorerBuildProgress(
  artistCount: number,
  totalArtists: number,
): { pct: number; text: string } {
  const pct = totalArtists > 0 ? Math.round((artistCount / totalArtists) * 100) : 0;
  return {
    pct,
    text: i18nT('sync.explorer.discoveringArtists', {
      defaultValue: 'Discovering artists... {{count}} of {{total}}',
      count: artistCount,
      total: totalArtists,
    }),
  };
}

// ── Selection ─────────────────────────────────────────────────────────────

/** _explorerUpdateCount (:621) — "0 albums selected". */
export function explorerSelectionLabel(count: number): string {
  return i18nT('sync.explorer.selectionLabel', {
    count,
    defaultValue_one: '{{count}} album selected',
    defaultValue_other: '{{count}} albums selected',
  });
}

/**
 * explorerSelectAll (:592) — Select All takes only real ids and skips what is already owned,
 * so the count never includes an album the button can't act on.
 */
export function explorerSelectableAlbumIds(artists: ExplorerArtist[]): string[] {
  const ids: string[] = [];
  for (const artist of artists) {
    for (const album of artist.albums || []) {
      if (album.spotify_id && !album.owned) ids.push(album.spotify_id);
    }
  }
  return ids;
}

/** _explorerRefreshArtistIndicators (:632) — the `.has-selection` ring on a collapsed artist node. */
export function artistHasSelection(artist: ExplorerArtist, selected: ReadonlySet<string>): boolean {
  return (artist.albums || []).some((a) => !!a.spotify_id && selected.has(a.spotify_id));
}

/**
 * explorerAddToWishlist (:643) — the wishlist modal's grouping. Artists with nothing selected drop
 * out entirely, and the id falls back to spotify_id because the build-tree
 * stream fills whichever the source gave it.
 */
export function groupSelectionByArtist(
  artists: ExplorerArtist[],
  selected: ReadonlySet<string>,
): ExplorerArtistSection[] {
  const sections: ExplorerArtistSection[] = [];
  for (const artist of artists) {
    if (!artist.albums) continue;
    const albums = artist.albums.filter((a) => !!a.spotify_id && selected.has(a.spotify_id));
    if (albums.length === 0) continue;
    sections.push({
      artistId: artist.artist_id || artist.spotify_id || null,
      name: artist.name || '',
      image: artist.image_url || null,
      albums,
    });
  }
  return sections;
}

/** explorerAddToWishlist (:659) — the modal's hero subtitle counters. */
export function explorerSelectionTotals(sections: ExplorerArtistSection[]): {
  artists: number;
  albums: number;
  tracks: number;
} {
  return {
    artists: sections.length,
    albums: sections.reduce((sum, s) => sum + s.albums.length, 0),
    tracks: sections.reduce(
      (sum, s) => sum + s.albums.reduce((t, a) => t + (a.track_count || 0), 0),
      0,
    ),
  };
}

// ── SVG geometry ──────────────────────────────────────────────────────────

/** _explorerDrawCurve (:991) — the cubic that links a parent's bottom to a child's top. */
export function explorerCurvePath(x1: number, y1: number, x2: number, y2: number): string {
  const midY = y1 + (y2 - y1) * 0.45;
  return `M ${x1} ${y1} C ${x1} ${midY}, ${x2} ${midY}, ${x2} ${y2}`;
}

export type ExplorerCurveType = 'root' | 'album' | 'track';

/** _explorerDrawCurve (:989) — each tier gets its own gradient and weight. */
export function explorerCurveStroke(type: ExplorerCurveType): {
  stroke: string;
  strokeWidth: string;
} {
  if (type === 'root') return { stroke: 'url(#explorer-grad-root)', strokeWidth: '1.5' };
  if (type === 'album') return { stroke: 'url(#explorer-grad-album)', strokeWidth: '1' };
  return { stroke: 'rgba(255,255,255,0.05)', strokeWidth: '0.8' };
}

/** _explorerSizeSvg (:961) — the SVG is sized in unscaled tree space, plus 40px of slack. */
export function explorerSvgSize(
  scrollWidth: number,
  offsetWidth: number,
  scrollHeight: number,
  offsetHeight: number,
): { width: number; height: number } {
  return {
    width: Math.max(scrollWidth, offsetWidth) + 40,
    height: Math.max(scrollHeight, offsetHeight) + 40,
  };
}

export interface ExplorerRectLike {
  left: number;
  top: number;
  bottom: number;
  width: number;
}

/**
 * _explorerGetPos (:974) — getBoundingClientRect reports SCALED pixels, but the SVG lives
 * inside the transformed tree and draws in unscaled coordinates. Dividing by
 * the zoom is what keeps the lines glued to the nodes.
 */
export function explorerNodePosition(
  node: ExplorerRectLike,
  tree: { left: number; top: number },
  zoom: number,
): { cx: number; top: number; bottom: number } {
  const scale = zoom || 1;
  return {
    cx: (node.left + node.width / 2 - tree.left) / scale,
    top: (node.top - tree.top) / scale,
    bottom: (node.bottom - tree.top) / scale,
  };
}

// ── Zoom ──────────────────────────────────────────────────────────────────

export const EXPLORER_MIN_ZOOM = 0.2;
export const EXPLORER_MAX_ZOOM = 3;

/** explorerZoom (:1039) */
export function clampExplorerZoom(zoom: number): number {
  return Math.max(EXPLORER_MIN_ZOOM, Math.min(EXPLORER_MAX_ZOOM, zoom));
}

/**
 * the wheel step, inverted so scrolling up zooms in. a mouse notch (~100px)
 * still moves 0.08 like the vanilla did, but a trackpad fires dozens of tiny
 * deltas per swipe, so the step scales with the delta or pinch flies to max
 * zoom (#1409). deltaMode 1 is lines, roughly 33px each.
 */
export function explorerWheelStep(deltaY: number, deltaMode = 0): number {
  const px = deltaMode === 1 ? deltaY * 33 : deltaY;
  if (!px) return 0;
  const step = Math.min(0.08, Math.abs(px) * 0.002);
  return px > 0 ? -step : step;
}

/**
 * google maps rule (#1409): a plain wheel or two-finger swipe scrolls the
 * tree, ctrl/cmd + wheel zooms. a trackpad pinch arrives as ctrl + wheel, so
 * pinch zooms for free. the lock flips it back to wheel-always-zooms.
 */
export function explorerWheelZooms(
  event: { ctrlKey: boolean; metaKey: boolean },
  wheelZoomLocked: boolean,
): boolean {
  return wheelZoomLocked || event.ctrlKey || event.metaKey;
}

/**
 * explorerFitToView (:1043) — leaves 20px of margin on each side and refuses
 * to zoom past 1.5, so a two-node tree doesn't balloon.
 *
 * Takes the tree's UNSCALED size. The vanilla reset the transform to scale(1)
 * before measuring; that was redundant, because scrollWidth/scrollHeight are
 * layout values a CSS transform does not affect — see the caller in
 * -explorer.interactions.ts, which measures without touching the DOM.
 */
export function explorerFitZoom(
  treeWidth: number,
  treeHeight: number,
  viewportWidth: number,
  viewportHeight: number,
): number {
  const vpW = viewportWidth - 40;
  const vpH = viewportHeight - 40;
  if (treeWidth <= 0 || treeHeight <= 0) return 1;
  return clampExplorerZoom(Math.min(vpW / treeWidth, vpH / treeHeight, 1.5));
}

/** explorerFitToView (:1065) — centre the scaled tree horizontally after a fit. */
export function explorerFitScrollLeft(
  treeScrollWidth: number,
  zoom: number,
  viewportWidth: number,
): number {
  const vpW = viewportWidth - 40;
  return Math.max(0, (treeScrollWidth * zoom - vpW) / 2);
}
