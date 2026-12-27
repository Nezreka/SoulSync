import type { TFunction } from 'i18next';

import { useEffect, useMemo, useState } from 'react';

import { AudiobookRouteBadge } from '@/features/audiobook-routes/audiobook-route-badge';
import { useRoutedArtists } from '@/features/audiobook-routes/audiobook-routes.queries';
import { useTranslation } from '@/i18n';

import type {
  ParsedWishlistTrack,
  WishlistArtistGroup,
  WishlistBulkAction,
  WishlistBulkResponse,
} from '../-wishlist.types';

import {
  describeTrouble,
  shortStamp,
  upgradeTitle,
  wishlistZones,
  type WishlistZone,
} from '../-wishlist.helpers';
import { openWishlistSearch } from '../../library/-ui/interactive-search-host';
import { mayUseFile, openWishlistUseFile } from '../../library/-ui/use-file-host';
import { NebulaZoneHead } from './nebula-parts';
import { WishlistCover } from './wishlist-cover';

/**
 * The dense LIST view — the nebula's operational twin (Boulder: "alternative
 * ways to display the wishlist? no functional change").
 *
 * Display-only by contract: every action here is one the nebula already has,
 * invoked through the SAME seams — remove via the page's mutations,
 * manual search via the candidate inspector (the orb fan's button does the
 * same), artist navigation via
 * window._navigateToArtistFromWishlist. Sorting is a local lens over the
 * groups the page already filtered; it fetches nothing and mutates nothing.
 */
export type WishlistListSort = 'failing' | 'name' | 'size';

function sortOptions(t: TFunction): { key: WishlistListSort; label: string; title: string }[] {
  return [
    {
      key: 'failing',
      label: t('wishlist.common.failingFirst', { defaultValue: 'Failing first' }),
      title: t('wishlist.list.sortFailingTitle', { defaultValue: 'Most stuck artists at the top' }),
    },
    {
      key: 'size',
      label: t('wishlist.common.mostWanted', { defaultValue: 'Most wanted' }),
      title: t('wishlist.list.sortSizeTitle', { defaultValue: 'Largest artist groups first' }),
    },
    {
      key: 'name',
      label: t('wishlist.common.sortAZ', { defaultValue: 'A–Z' }),
      title: t('wishlist.list.sortNameTitle', { defaultValue: 'Alphabetical by artist' }),
    },
  ];
}

function sortGroups(groups: WishlistArtistGroup[], sort: WishlistListSort): WishlistArtistGroup[] {
  const copy = [...groups];
  if (sort === 'name') return copy.sort((a, b) => a.name.localeCompare(b.name));
  if (sort === 'size')
    return copy.sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
  // failing: stuck counts first, then size, then name — the triage order.
  return copy.sort(
    (a, b) => b.failingCount - a.failingCount || b.total - a.total || a.name.localeCompare(b.name),
  );
}

function TrackRow({
  track,
  onRemoveTrack,
  onRemoveAlbum,
  selection,
  outcome,
}: {
  track: ParsedWishlistTrack;
  onRemoveTrack: (trackId: string) => void;
  /** Present only on album rows — the ✕ on the album cell removes the set. */
  onRemoveAlbum?: (albumName: string, artistName: string) => void;
  /** When present, renders the bulk-selection checkbox column. The boolean is
      shiftKey: shift-click selects the whole visible range, like every mail
      client and file manager. */
  selection?: { checked: boolean; onToggle: (range: boolean) => void } | null;
  /** Per-item outcome of the last bulk action — rendered in the status cell. */
  outcome?: { ok: boolean; message: string } | null;
}) {
  const { t } = useTranslation();
  const statusTitle =
    outcome?.message ??
    (track.failReason
      ? t('wishlist.list.lastError', {
          defaultValue: 'Last error: {{reason}}',
          reason: track.failReason,
        })
      : undefined);
  const statusClass = outcome
    ? `wl-list-tries${outcome.ok ? ' wl-list-tries--ok' : ' wl-list-tries--fail'}`
    : `wl-list-tries${track.failing ? ' wl-list-tries--failing' : ''}`;
  return (
    <div
      className={`wl-list-track${track.failing ? ' wl-list-track--failing' : ''}${
        selection ? ' wl-list-track--select' : ''
      }`}
    >
      {selection ? (
        <input
          type="checkbox"
          className="wl-list-check"
          checked={selection.checked}
          // Click carries shiftKey for range-select; change is a noop because
          // the controlled `checked` flips in the click handler, which fires
          // first. Keyboard (Space) also fires click, with shiftKey false.
          onClick={(event) => selection.onToggle(event.shiftKey)}
          onChange={() => {}}
          aria-label={t('wishlist.list.selectTrackAria', {
            defaultValue: 'Select {{track}} by {{artist}}',
            track: track.track,
            artist: track.artist,
          })}
          data-testid={`wl-select-${track.id}`}
        />
      ) : null}
      <WishlistCover
        className="wl-list-cover"
        src={track.image}
        fallback={track.imageFallback}
        placeholder={<div className="wl-list-cover wl-list-cover--ph">♪</div>}
      />
      {/* Title with the album stacked beneath — ONE flexible cell, so wide
          screens read as left cluster + right cluster instead of columns
          adrift in a void (Boulder's image 8). */}
      <span className="wl-list-track-main">
        <span className="wl-list-track-name" title={track.track}>
          {track.track}
        </span>
        <span className="wl-list-track-album" title={track.album}>
          {/* Upgrades are neither missing tracks nor duplicates. Saying so on
              the row is the difference between "my wishlist is broken" and
              "my quality profile is doing its job". */}
          {track.upgrade ? (
            <span className="wl-list-upgrade" title={upgradeTitle(track)}>
              {track.currentQuality
                ? t('wishlist.list.upgradeBadgeQuality', {
                    defaultValue: '⬆ upgrade · {{quality}}',
                    quality: track.currentQuality,
                  })
                : t('wishlist.list.upgradeBadge', { defaultValue: '⬆ upgrade' })}
            </span>
          ) : null}
          {track.type === 'single'
            ? t('wishlist.list.single', { defaultValue: 'Single' })
            : track.album}
          {track.type !== 'single' && onRemoveAlbum ? (
            <button
              type="button"
              className="wl-list-album-x"
              title={t('wishlist.list.removeAlbumTitle', {
                defaultValue: 'Remove all tracks from "{{album}}"',
                album: track.album,
              })}
              onClick={() => onRemoveAlbum(track.album, track.albumArtist || track.artist)}
            >
              ✕
            </button>
          ) : null}
        </span>
      </span>
      <span className={statusClass} title={statusTitle}>
        {outcome
          ? `${outcome.ok ? '✓ ' : '✗ '}${outcome.message}`
          : track.retry > 0
            ? track.failing
              ? t('wishlist.list.tries', { count: track.retry, defaultValue: '⚠ {{count}} tries' })
              : t('wishlist.list.triesPlain', {
                  count: track.retry,
                  defaultValue: '{{count}} tries',
                })
            : t('wishlist.list.waiting', { defaultValue: 'waiting' })}
      </span>
      {/* why it's stuck, then when it was last tried. the raw reason and
          stamp stay on hover for anyone chasing a bug. */}
      <span
        className="wl-list-last"
        title={[track.failReason, track.lastTried].filter(Boolean).join('\n') || undefined}
      >
        {track.failing ? (
          <span className="wl-list-why">{describeTrouble(track).headline}</span>
        ) : null}
        <span className="wl-list-when">{shortStamp(track.lastTried) || '—'}</span>
      </span>
      <span className="wl-list-track-actions">
        <button
          type="button"
          className="wl-list-btn"
          title={t('wishlist.list.interactiveSearch', { defaultValue: 'Interactive Search' })}
          onClick={() => void openWishlistSearch(track)}
        >
          🔍
        </button>
        {/* upgrades already have a file; a missing track can take one you have */}
        {!track.upgrade && mayUseFile() ? (
          <button
            type="button"
            className="wl-list-btn"
            title={t('wishlist.list.useAFile', { defaultValue: 'Use a file I have' })}
            aria-label={t('wishlist.list.useAFileForTrack', {
              defaultValue: 'Use a file I have for {{track}}',
              track: track.track,
            })}
            onClick={() => void openWishlistUseFile(track)}
          >
            📂
          </button>
        ) : null}
        <button
          type="button"
          className="wl-list-btn wl-list-btn--x"
          title={t('wishlist.common.removeFromWishlist', { defaultValue: 'Remove from wishlist' })}
          onClick={() => onRemoveTrack(track.id)}
        >
          ✕
        </button>
      </span>
    </div>
  );
}

export function WishlistList({
  groups,
  artistImages,
  onRemoveAlbum,
  onRemoveTrack,
  filterActive = false,
  onBulkAction,
  bulkBusy = false,
  lidarrWholeAlbum,
  onLidarrWholeAlbumChange,
  onGrabArtist,
  zoned = false,
  onRetryIds,
  failingTotal,
}: {
  /** Keyed by LOWERCASED artist name — buildArtistImageMap's contract. */
  artistImages: Map<string, string>;
  groups: WishlistArtistGroup[];
  onRemoveAlbum: (albumName: string, artistName: string) => void;
  onRemoveTrack: (trackId: string) => void;
  /** A live text filter auto-expands matches — collapsed search hits confuse. */
  filterActive?: boolean;
  /** When present, enables the checkbox column + bulk selection bar. */
  onBulkAction?: (action: WishlistBulkAction, trackIds: string[]) => Promise<WishlistBulkResponse>;
  /** True while a bulk action is in flight — disables the bulk buttons. */
  bulkBusy?: boolean;
  /** "Whole album via Lidarr" for every grab on the page; undefined hides it. */
  lidarrWholeAlbum?: boolean;
  onLidarrWholeAlbumChange?: (on: boolean) => void;
  /** Queue every wanted track by the artist, right now. */
  onGrabArtist?: (group: WishlistArtistGroup) => void;
  /** split the artists into the nebula's trouble zones, sort applying inside each. */
  zoned?: boolean;
  /** a zone's retry button: search for its stuck tracks again. */
  onRetryIds?: (ids: string[]) => void;
  /** every stuck track on the page. a zone holding them all has no button of
   *  its own, the banner's does the same */
  failingTotal?: number;
}) {
  const { t } = useTranslation();
  const [sort, setSort] = useState<WishlistListSort>('failing');
  const zones = useMemo<WishlistZone[] | null>(
    () => (zoned ? wishlistZones(sortGroups(groups, sort)) : null),
    [zoned, groups, sort],
  );
  // render order. zoned, the zones decide it; the sort orders inside each.
  const sorted = useMemo(
    () => (zones ? zones.flatMap((zone) => zone.groups) : sortGroups(groups, sort)),
    [zones, groups, sort],
  );
  const zoneStarts = useMemo(
    () => new Map((zones ?? []).map((zone) => [zone.groups[0]?.name, zone])),
    [zones],
  );
  // Artists whose downloads are filed as audiobooks; one lookup for the whole list.
  const audiobookArtists = useRoutedArtists(groups.map((group) => group.name));
  // Collapsed by default: the page opens as a compact artist INDEX (name,
  // count, failing badge) instead of a hundred-row scroll. null = the
  // explicit all-expanded state.
  const [openArtists, setOpenArtists] = useState<Set<string> | null>(new Set());
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [lastCheckedId, setLastCheckedId] = useState<string | null>(null);
  const [outcomes, setOutcomes] = useState<Record<string, { ok: boolean; message: string }>>({});
  const allOpen = openArtists === null;
  const isOpen = (name: string) => filterActive || allOpen || openArtists.has(name);
  const toggleArtist = (name: string) =>
    setOpenArtists((current) => {
      const next = new Set(current ?? sorted.map((g) => g.name));
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });

  const allIds = useMemo(() => {
    const ids = new Set<string>();
    for (const g of groups) {
      for (const album of g.albums) for (const t of album.tracks) ids.add(t.id);
      for (const t of g.singles) ids.add(t.id);
    }
    return ids;
  }, [groups]);

  // A refresh may have removed tracks (skip) or changed rows — prune the
  // selection and stale outcomes to ids that are still on the page.
  useEffect(() => {
    setSelected((prev) => {
      if (prev.size === 0) return prev;
      const next = new Set([...prev].filter((id) => allIds.has(id)));
      return next.size === prev.size ? prev : next;
    });
    setOutcomes((prev) => {
      const keys = Object.keys(prev).filter((id) => allIds.has(id));
      if (keys.length === Object.keys(prev).length) return prev;
      return Object.fromEntries(keys.map((id) => [id, prev[id]]));
    });
  }, [allIds]);

  const toggleSelected = (id: string, range: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (range && lastCheckedId && lastCheckedId !== id) {
        // Shift-click: select the whole visible span between the last
        // clicked row and this one, in rendered order.
        const a = visibleIds.indexOf(lastCheckedId);
        const b = visibleIds.indexOf(id);
        if (a !== -1 && b !== -1) {
          const [from, to] = a < b ? [a, b] : [b, a];
          for (let i = from; i <= to; i++) next.add(visibleIds[i]);
          return next;
        }
      }
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    setLastCheckedId(id);
  };

  // Flat id order of the rows actually on screen — the shift-click range
  // walks this, so collapsed artists contribute nothing.
  const visibleIds = useMemo(() => {
    const ids: string[] = [];
    for (const g of sorted) {
      if (!(filterActive || allOpen || openArtists?.has(g.name))) continue;
      for (const album of g.albums) for (const t of album.tracks) ids.push(t.id);
      for (const t of g.singles) ids.push(t.id);
    }
    return ids;
  }, [sorted, filterActive, allOpen, openArtists]);

  const runBulk = async (action: WishlistBulkAction) => {
    if (!onBulkAction || selected.size === 0 || bulkBusy) return;
    const ids = [...selected];
    try {
      const response = await onBulkAction(action, ids);
      const next: Record<string, { ok: boolean; message: string }> = {};
      for (const r of response.results ?? []) next[r.id] = { ok: r.ok, message: r.message };
      setOutcomes(next);
    } catch {
      // Transport error — the page's mutation already toasted it.
    }
  };

  const selectionProps = (id: string) =>
    onBulkAction
      ? { checked: selected.has(id), onToggle: (range: boolean) => toggleSelected(id, range) }
      : null;

  return (
    <div className="wl-list" data-testid="wishlist-list">
      <div className="wl-list-sortbar">
        <div
          role="tablist"
          aria-label={t('wishlist.common.sortWishlist', { defaultValue: 'Sort wishlist' })}
          className="wl-list-sorts"
        >
          {sortOptions(t).map((s) => (
            <button
              key={s.key}
              type="button"
              role="tab"
              aria-selected={sort === s.key}
              className={`wl-chip${sort === s.key ? ' active' : ''}`}
              title={s.title}
              onClick={() => setSort(s.key)}
            >
              {s.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          className="wl-chip wl-list-expand-all"
          onClick={() => setOpenArtists(allOpen ? new Set() : null)}
        >
          {allOpen
            ? t('wishlist.list.collapseAll', { defaultValue: 'Collapse all' })
            : t('wishlist.list.expandAll', { defaultValue: 'Expand all' })}
        </button>
      </div>

      {onBulkAction ? (
        <div
          className={`wl-bulkbar${selected.size > 0 ? ' has-selection' : ''}`}
          data-testid="wl-bulkbar"
        >
          <span className="wl-bulkbar-count" data-testid="wl-bulkbar-count">
            {t('wishlist.list.selectedCount', {
              count: selected.size,
              defaultValue: '{{count}} selected',
            })}
          </span>
          <button
            type="button"
            className="wl-chip"
            disabled={selected.size === 0 || bulkBusy}
            title={t('wishlist.list.grabTitle', {
              defaultValue: 'Queue the selected tracks for download',
            })}
            onClick={() => void runBulk('grab')}
          >
            {t('wishlist.common.grab', { defaultValue: 'Grab' })}
          </button>
          <button
            type="button"
            className="wl-chip"
            disabled={selected.size === 0 || bulkBusy}
            title={t('wishlist.list.skipTitle', {
              defaultValue: 'Remove the selected tracks and skip them until the ignore expires',
            })}
            onClick={() => void runBulk('skip')}
          >
            {t('wishlist.list.skip', { defaultValue: 'Skip' })}
          </button>
          <button
            type="button"
            className="wl-chip"
            disabled={selected.size === 0 || bulkBusy}
            title={t('wishlist.list.clearSelectionTitle', { defaultValue: 'Clear the selection' })}
            onClick={() => setSelected(new Set())}
          >
            {t('wishlist.list.clear', { defaultValue: 'Clear' })}
          </button>
          {lidarrWholeAlbum !== undefined ? (
            <label
              className="wl-chip wl-bulkbar-lidarr"
              title={t('wishlist.list.lidarrWholeAlbumTitle', {
                defaultValue:
                  'On: grabs go to Lidarr, which downloads whole albums. Off: they go to the next download source (e.g. Soulseek).',
              })}
            >
              <input
                type="checkbox"
                data-testid="wl-lidarr-whole-album"
                checked={lidarrWholeAlbum}
                onChange={(event) => onLidarrWholeAlbumChange?.(event.target.checked)}
              />{' '}
              {t('wishlist.common.wholeAlbumLidarr', { defaultValue: 'Whole album via Lidarr' })}
            </label>
          ) : null}
        </div>
      ) : null}

      {/* ONE flat table. Artist grouping is a slim separator row, never a
          box — at 100 tracks nested cards read as an outline document, not a
          track list (Boulder: 'looks wack'). Album context lives IN each row;
          removing a whole album is the ✕ on its album cell. */}
      {sorted.map((group) => (
        <div className="wl-list-section" key={group.name}>
          {zoneStarts.has(group.name) ? (
            <ListZoneHead
              zone={zoneStarts.get(group.name)!}
              onRetryIds={onRetryIds}
              failingTotal={failingTotal}
              busy={bulkBusy}
            />
          ) : null}
          <div
            className="wl-list-sep"
            role="button"
            tabIndex={0}
            aria-expanded={isOpen(group.name)}
            title={
              isOpen(group.name)
                ? t('wishlist.list.collapse', { defaultValue: 'Collapse' })
                : t('wishlist.list.expand', { defaultValue: 'Expand' })
            }
            onClick={() => toggleArtist(group.name)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                toggleArtist(group.name);
              }
            }}
          >
            <span className={`wl-list-chevron${isOpen(group.name) ? ' open' : ''}`}>▸</span>
            {artistImages.get(group.name.toLowerCase()) ? (
              <img
                className="wl-list-avatar"
                src={artistImages.get(group.name.toLowerCase())}
                alt=""
                loading="lazy"
              />
            ) : (
              <div className="wl-list-avatar wl-list-avatar--ph">♪</div>
            )}
            <button
              type="button"
              className="wl-list-artist-name"
              title={t('wishlist.common.openArtist', { defaultValue: 'Open artist' })}
              onClick={(event) => {
                event.stopPropagation();
                window._navigateToArtistFromWishlist?.(group.name);
              }}
            >
              {group.name}
            </button>
            {audiobookArtists.has(group.name) ? <AudiobookRouteBadge /> : null}
            <span className="wl-list-artist-meta">
              {t('wishlist.list.trackCount', {
                count: group.total,
                defaultValue_one: '{{count}} track',
                defaultValue_other: '{{count}} tracks',
              })}
            </span>
            {group.failingCount > 0 && (
              <span className="wl-list-failing-badge">
                {t('wishlist.list.failingBadge', {
                  count: group.failingCount,
                  defaultValue: '⚠ {{count}} failing',
                })}
              </span>
            )}
            {onGrabArtist ? (
              <button
                type="button"
                className="wlp-sec-grab"
                title={t('wishlist.list.downloadAllTitle', {
                  count: group.total,
                  artist: group.name,
                  defaultValue_one: 'Download all {{count}} track by {{artist}} now',
                  defaultValue_other: 'Download all {{count}} tracks by {{artist}} now',
                })}
                aria-label={t('wishlist.list.downloadAllTracksAria', {
                  defaultValue: 'Download all tracks by {{artist}} now',
                  artist: group.name,
                })}
                onClick={(event) => {
                  event.stopPropagation();
                  onGrabArtist(group);
                }}
              >
                <span aria-hidden="true">⬇ </span>
                {t('wishlist.list.grabAll', { defaultValue: 'Grab all' })}
              </button>
            ) : null}
          </div>

          {isOpen(group.name) &&
            group.albums.flatMap((album) =>
              album.tracks.map((track) => (
                <TrackRow
                  key={track.id}
                  track={track}
                  onRemoveTrack={onRemoveTrack}
                  onRemoveAlbum={onRemoveAlbum}
                  selection={selectionProps(track.id)}
                  outcome={outcomes[track.id] ?? null}
                />
              )),
            )}
          {isOpen(group.name) &&
            group.singles.map((track) => (
              <TrackRow
                key={track.id}
                track={track}
                onRemoveTrack={onRemoveTrack}
                selection={selectionProps(track.id)}
                outcome={outcomes[track.id] ?? null}
              />
            ))}
        </div>
      ))}
    </div>
  );
}

function ListZoneHead({
  zone,
  onRetryIds,
  failingTotal,
  busy,
}: {
  zone: WishlistZone;
  onRetryIds?: (ids: string[]) => void;
  failingTotal?: number;
  busy: boolean;
}) {
  const { t } = useTranslation();
  return (
    <NebulaZoneHead
      kind={zone.kind}
      title={zone.title}
      sub={zone.sub}
      className="wl-list-zone"
      action={
        onRetryIds && zone.stuckIds.length > 0 && zone.stuckIds.length !== failingTotal
          ? {
              label:
                zone.stuckIds.length === 1
                  ? t('wishlist.common.retryNow', { defaultValue: 'Retry now' })
                  : t('wishlist.list.retryAll', {
                      count: zone.stuckIds.length,
                      defaultValue: 'Retry all {{count}}',
                    }),
              title: t('wishlist.common.searchAgainNow', {
                defaultValue: 'Search for these again now',
              }),
              disabled: busy,
              onClick: () => onRetryIds(zone.stuckIds),
            }
          : null
      }
    />
  );
}
