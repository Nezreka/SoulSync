/**
 * Shared Games "Get" Modal — exact functional and interaction parity with
 * SoulSync's Video Get Modal (video-get-modal.js + video-download-view.js).
 *
 * Opens from any "Get" action (Game Title page, Search results, Console Hub,
 * Developer/Publisher Studio page):
 *   1. Overview & Wishlist Plan view — boxart hero, console badge, owned
 *      verdict, Region Preference + Upgrade Policy selectors, plus footer
 *      actions: "Details →", "Choose release", and "+ Add to Wishlist".
 *   2. In-place Release Picker view ("Choose release") — Quality/DAT target
 *      chips, live active download banner, and per-source rows in the user's
 *      Download Hierarchy order (Torrent, Usenet, Soulseek) with MANUAL,
 *      per-source AUTO, and cross-source AUTO best-pick + 1-click Grab.
 */

import type { CSSProperties } from 'react';

import { Dialog } from '@base-ui/react/dialog';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { DialogFrame } from '@/components/dialog';
import { Button } from '@/components/form/form';
import { Badge } from '@/components/primitives';
import { useMyPermissions, usePermMode } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';

import type { GamesFileSearchCandidate } from '../-games.types';

import {
  addGameToWishlist,
  fetchGamesDownloads,
  fetchGamesSetup,
  gameGetMessage,
  grabGameFile,
  removeGamesWishlistItem,
  searchGamesFiles,
  wishlistGameTitle,
} from '../-games.api';
import { formatBytes, initialsFor, ownedLabel } from '../-games.format';
import { CONSOLE_BRAND_RGB, ConsoleLogo } from './console-logos';
import { CoverImg } from './cover-img';
import styles from './game-get-modal.module.css';

export interface GameGetTarget {
  title: string;
  system: string;
  systemLabel?: string | null;
  titleId?: string | null;
  catalogGameId?: number | null;
  igdbId?: number | null;
  coverUrl?: string | null;
  summary?: string | null;
  releaseYear?: string | null;
  developer?: string | null;
  genres?: string[];
  rating?: number | null;
  owned?: boolean;
  romsOwned?: number;
  romsTotal?: number;
  wishlisted?: boolean;
  wishlistId?: number | null;
  startDownload?: boolean;
  hideDetailsLink?: boolean;
}

const DISC_SYSTEMS = new Set([
  'psx',
  'ps2',
  'ps3',
  'psp',
  'xbox',
  'xbox360',
  'x360',
  'gamecube',
  'gc',
  'dreamcast',
  'dc',
  'saturn',
  'segacd',
]);

const SOURCE_META: Record<string, { label: string; icon: string }> = {
  torrent: { label: 'Torrent (Prowlarr)', icon: '🧲' },
  usenet: { label: 'Usenet (Prowlarr)', icon: '📰' },
  soulseek: { label: 'Soulseek (slskd)', icon: '🎵' },
};

const REGION_PRESETS: Array<{ value: string; label: string }> = [
  { value: '', label: 'Use Games default order' },
  { value: 'USA, World, Europe, Japan', label: 'USA → World → Europe → Japan' },
  { value: 'Europe, World, USA, Japan', label: 'Europe → World → USA → Japan' },
  { value: 'Japan, World, USA, Europe', label: 'Japan → World → USA → Europe' },
  { value: 'USA', label: 'USA only' },
  { value: 'Europe', label: 'Europe only' },
  { value: 'Japan', label: 'Japan only' },
];

const UPGRADE_POLICIES: Array<{ value: string; label: string }> = [
  { value: 'verified_and_chd', label: 'Verified DAT dump + CHD (Recommended)' },
  { value: 'verified_only', label: 'Verified DAT dump only' },
  { value: 'none', label: 'Do not upgrade existing copies' },
];

interface SourceSearchState {
  status: 'idle' | 'searching' | 'done' | 'error';
  candidates: GamesFileSearchCandidate[];
  errors?: string[];
  error?: string;
}

function resolveCover(url: string | null | undefined): string | null {
  if (!url) return null;
  if (/^https?:\/\//i.test(url)) return url;
  return appURL(url);
}

export function GameGetModal({
  target,
  onClose,
}: {
  target: GameGetTarget | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [picking, setDownloadMode] = useState(false);
  // who has to ask for a game doesn't pick its release: the server says no
  const picksReleases = usePermMode('games') === 'download';
  const downloadMode = picking && picksReleases;
  const [regionPref, setRegionPref] = useState('');
  const [upgradePolicy, setUpgradePolicy] = useState('verified_and_chd');
  const [sourceStates, setSourceStates] = useState<Record<string, SourceSearchState>>({});
  const [searchQuery, setSearchQuery] = useState('');
  const [resultFilter, setResultFilter] = useState('');
  const [resultSort, setResultSort] = useState<'rank' | 'seeders' | 'size' | 'title'>('rank');
  const [resultDir, setResultDir] = useState<'desc' | 'asc'>('desc');
  const [showRejected, setShowRejected] = useState<Record<string, boolean>>({});
  const [autoPickedRef, setAutoPickedRef] = useState<string | null>(null);
  const [grabbingRef, setGrabbingRef] = useState<string | null>(null);
  const [grabbedRefs, setGrabbedRefs] = useState<Set<string>>(() => new Set());
  const [autoAllBusy, setAutoAllBusy] = useState(false);

  // Reset modal state whenever a new target opens.
  useEffect(() => {
    if (!target) return;
    setDownloadMode(Boolean(target.startDownload));
    setRegionPref('');
    setUpgradePolicy('verified_and_chd');
    setSearchQuery(target.title);
    setResultFilter('');
    setResultSort('rank');
    setResultDir('desc');
    setShowRejected({});
    setAutoPickedRef(null);
    setSourceStates({});
    setGrabbingRef(null);
    setGrabbedRefs(new Set());
    setAutoAllBusy(false);
  }, [target]);

  // a search can take a minute. what it finds is for the game it was asked for:
  // it showed up under the next one opened, and Auto downloaded after a close
  const openFor = useRef<GameGetTarget | null>(null);
  useEffect(() => {
    openFor.current = target;
    return () => {
      openFor.current = null;
    };
  }, [target]);

  const setupQuery = useQuery({
    queryKey: ['games', 'setup'],
    queryFn: fetchGamesSetup,
    enabled: target !== null,
    staleTime: 60_000,
  });

  const downloadsQuery = useQuery({
    queryKey: ['games', 'downloads', 'active-modal'],
    queryFn: () => fetchGamesDownloads({ status: 'active' }),
    enabled: target !== null && downloadMode,
    refetchInterval: downloadMode ? 4000 : false,
  });

  const sysCode = (target?.system || 'snes').toLowerCase();
  const brandRgb = CONSOLE_BRAND_RGB[sysCode] ?? '139, 92, 246';
  const isDisc = DISC_SYSTEMS.has(sysCode);
  const coverUrl = resolveCover(target?.coverUrl);

  const orderedSources = useMemo(() => {
    const configured = setupQuery.data?.acquisition?.acquisition_sources;
    if (Array.isArray(configured) && configured.length > 0) {
      return configured.filter((s) => s in SOURCE_META);
    }
    return ['torrent', 'usenet', 'soulseek'];
  }, [setupQuery.data]);

  const activeDownload = useMemo(() => {
    if (!target) return null;
    const list = downloadsQuery.data?.downloads ?? [];
    const lowTitle = target.title.trim().toLowerCase();
    return (
      list.find(
        (d) =>
          (target.catalogGameId != null && d.game_id === target.catalogGameId) ||
          (d.game_name && d.game_name.trim().toLowerCase() === lowTitle && d.system === sysCode),
      ) ?? null
    );
  }, [downloadsQuery.data, target, sysCode]);

  const invalidateGames = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['games'] });
  }, [queryClient]);

  const { isAdmin } = useMyPermissions();
  const wishlistMut = useMutation({
    mutationFn: async () => {
      if (!target) throw new Error('No game selected');
      if (target.wishlisted && target.wishlistId != null) {
        await removeGamesWishlistItem(target.wishlistId);
        return { removed: true };
      }
      // a member's Get goes by title: games.get decides (add, or a request)
      if (target.catalogGameId != null && isAdmin) {
        const res = await addGameToWishlist({
          game_id: target.catalogGameId,
          region_preference: regionPref || undefined,
          upgrade_policy: upgradePolicy,
          monitored: true,
        });
        return { removed: false, item: res.item };
      }
      const res = await wishlistGameTitle({
        name: target.title,
        system: sysCode,
        igdb_id: target.igdbId ?? null,
        cover_url: target.coverUrl ?? null,
        region_preference: regionPref || undefined,
        upgrade_policy: upgradePolicy,
      });
      return { removed: false, item: res.item, requested: res.requested, already: res.already };
    },
    onSuccess: (res) => {
      invalidateGames();
      if ('requested' in res && res.requested) {
        const msg = gameGetMessage(res, target?.title ?? 'this game');
        window.showToast?.(msg.text, msg.tone);
      } else if (res.removed) {
        window.showToast?.(`Removed ${target?.title ?? 'game'} from Games Wishlist`, 'info');
      } else {
        window.showToast?.(
          target?.owned
            ? `Queued ${target.title} for upgrade check`
            : `Added ${target?.title ?? 'game'} to Games Wishlist`,
          'success',
        );
      }
      onClose();
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not update Games Wishlist',
        'error',
      );
    },
  });

  const grabCandidate = useCallback(
    async (cand: GamesFileSearchCandidate) => {
      if (!target) return false;
      setGrabbingRef(cand.ref_key);
      try {
        const res = await grabGameFile({
          ref_key: cand.ref_key,
          system: sysCode,
          title: target.title,
          game_id: target.catalogGameId ?? null,
          igdb_id: target.igdbId ?? null,
          cover_url: target.coverUrl ?? null,
          release_year: target.releaseYear ?? null,
          developer: target.developer ?? null,
          summary: target.summary ?? null,
          rating: target.rating ?? null,
          genres: target.genres ?? null,
        });
        if (res.outcome === 'grabbed') {
          if (openFor.current === target) setGrabbedRefs((prev) => new Set(prev).add(cand.ref_key));
          invalidateGames();
          window.showToast?.(`Sent "${cand.release_title}" to Games Downloads`, 'success');
          return true;
        }
        window.showToast?.(res.reason || 'Could not start download', 'error');
        return false;
      } catch (err) {
        window.showToast?.(err instanceof Error ? err.message : 'Grab failed', 'error');
        return false;
      } finally {
        if (openFor.current === target) setGrabbingRef(null);
      }
    },
    [invalidateGames, sysCode, target],
  );

  const searchSource = useCallback(
    async (source: string, autoGrab = false): Promise<GamesFileSearchCandidate[]> => {
      if (!target) return [];
      setSourceStates((prev) => ({
        ...prev,
        [source]: { status: 'searching', candidates: prev[source]?.candidates ?? [] },
      }));
      try {
        const effectiveQuery = searchQuery.trim() || target.title;
        const res = await searchGamesFiles({
          query: effectiveQuery,
          system: sysCode,
          sources: [source],
          game_id: target.catalogGameId ?? null,
        });
        if (openFor.current !== target) return [];
        const list = res.candidates ?? [];
        const errs = res.errors ?? [];
        setSourceStates((prev) => ({
          ...prev,
          [source]: { status: 'done', candidates: list, errors: errs },
        }));
        if (autoGrab) {
          const best = list.find((c) => c.accepted);
          if (best) {
            setAutoPickedRef(best.ref_key);
            await grabCandidate(best);
          } else {
            window.showToast?.(
              errs[0] || `No accepted release found on ${SOURCE_META[source]?.label ?? source}`,
              'info',
            );
          }
        }
        return list;
      } catch (err) {
        if (openFor.current !== target) return [];
        const msg = err instanceof Error ? err.message : 'Search failed';
        setSourceStates((prev) => ({
          ...prev,
          [source]: { status: 'error', candidates: [], error: msg },
        }));
        return [];
      }
    },
    [grabCandidate, searchQuery, sysCode, target],
  );

  const runAutoBestAcrossSources = useCallback(async () => {
    if (!target || orderedSources.length === 0) return;
    setAutoAllBusy(true);
    setAutoPickedRef(null);
    try {
      // Video Get Modal parity: search every configured source in parallel, compare
      // every accepted release by global server rank + Download Hierarchy priority,
      // highlight the winning card, and grab the single best release.
      const results = await Promise.all(orderedSources.map((src) => searchSource(src, false)));
      if (openFor.current !== target) return;
      let winner: GamesFileSearchCandidate | null = null;
      let winnerRank = -Infinity;
      results.forEach((list, srcIdx) => {
        const hierarchyBonus = (orderedSources.length - srcIdx) * 18;
        for (const cand of list) {
          if (!cand.accepted) continue;
          const composite = (cand.score || 0) + hierarchyBonus;
          if (!winner || composite > winnerRank) {
            winner = cand;
            winnerRank = composite;
          }
        }
      });
      if (!winner) {
        window.showToast?.(
          'Auto: no accepted release matched your Games settings across configured sources',
          'error',
        );
        return;
      }
      const picked = winner as GamesFileSearchCandidate;
      setAutoPickedRef(picked.ref_key);
      window.showToast?.(`Auto-picked best release: ${picked.release_title}`, 'info');
      await grabCandidate(picked);
    } finally {
      if (openFor.current === target) setAutoAllBusy(false);
    }
  }, [grabCandidate, orderedSources, searchSource, target]);

  if (!target) return null;

  const isPartial = !target.owned && (target.romsOwned ?? 0) > 0;
  const defaultRegions =
    setupQuery.data?.acquisition?.region_preference_order || 'USA, World, Europe, Japan';
  const discFormat = (setupQuery.data?.acquisition?.disc_format_preference || 'chd').toUpperCase();
  const detailsTitleId =
    target.titleId ||
    (target.catalogGameId != null
      ? String(target.catalogGameId)
      : target.igdbId != null
        ? `igdb-${target.igdbId}`
        : null);

  return (
    <DialogFrame
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      className={`${styles.popup} ${downloadMode ? styles.popupDownload : ''}`}
    >
      <div className={styles.hero} style={{ '--brand-rgb': brandRgb } as CSSProperties}>
        <Dialog.Close className={styles.closeBtn} aria-label="Close">
          ×
        </Dialog.Close>

        <div className={styles.posterWrap}>
          <CoverImg
            src={coverUrl}
            alt=""
            className={styles.posterImg}
            fallback={<span className={styles.posterFallback}>{initialsFor(target.title)}</span>}
          />
        </div>

        <div className={styles.heroContent}>
          <div className={styles.eyebrow}>
            <ConsoleLogo code={sysCode} size={18} />
            {target.owned ? (
              <Badge tone="success">Owned</Badge>
            ) : isPartial ? (
              <Badge tone="warning">
                {ownedLabel({
                  owned: false,
                  roms_owned: target.romsOwned ?? 0,
                  roms_total: target.romsTotal ?? 0,
                })}
              </Badge>
            ) : target.wishlisted ? (
              <Badge tone="warning">Wishlisted</Badge>
            ) : null}
          </div>
          <Dialog.Title className={styles.title}>{target.title}</Dialog.Title>
          <div className={styles.meta}>
            {target.releaseYear ? <span>{target.releaseYear}</span> : null}
            {target.developer ? (
              <>
                {target.releaseYear ? <span className={styles.metaDot}>·</span> : null}
                <span>{target.developer}</span>
              </>
            ) : null}
            {typeof target.rating === 'number' && target.rating > 0 ? (
              <>
                <span className={styles.metaDot}>·</span>
                <span>★ {Math.round(target.rating)}/100</span>
              </>
            ) : null}
          </div>
          {target.genres && target.genres.length > 0 ? (
            <div className={styles.genres}>
              {target.genres.slice(0, 4).map((g) => (
                <span key={g} className={styles.genreChip}>
                  {g}
                </span>
              ))}
            </div>
          ) : null}
        </div>
      </div>

      <div className={styles.body}>
        {!downloadMode ? (
          <>
            {target.summary ? <p className={styles.overview}>{target.summary}</p> : null}

            {target.owned || isPartial ? (
              <div className={`${styles.ownedBox} ${isPartial ? styles.ownedPartial : ''}`}>
                <div>
                  <strong>
                    {target.owned
                      ? 'Already in your Games library'
                      : `Partial set (${target.romsOwned ?? 0} of ${target.romsTotal ?? 0} ROMs filed)`}
                  </strong>
                  <div className={styles.ownedSub}>
                    {target.owned
                      ? 'You can still choose a different release or queue an upgrade check (e.g. verified DAT dump or CHD).'
                      : 'Wishlisting or grabbing will fill in the remaining verified ROMs/discs.'}
                  </div>
                </div>
              </div>
            ) : null}

            <div className={styles.planGrid}>
              <label className={styles.field}>
                <span className={styles.fieldLabel}>Region preference</span>
                <select
                  className={styles.select}
                  value={regionPref}
                  onChange={(e) => setRegionPref(e.target.value)}
                >
                  {REGION_PRESETS.map((opt) => (
                    <option key={opt.value || 'default'} value={opt.value}>
                      {opt.value === '' ? `Default (${defaultRegions})` : opt.label}
                    </option>
                  ))}
                </select>
              </label>

              <label className={styles.field}>
                <span className={styles.fieldLabel}>Upgrade policy</span>
                <select
                  className={styles.select}
                  value={upgradePolicy}
                  onChange={(e) => setUpgradePolicy(e.target.value)}
                >
                  {UPGRADE_POLICIES.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>

              <div className={styles.planHint}>
                Every grabbed file is hash-verified against the{' '}
                {target.systemLabel || sysCode.toUpperCase()} DAT before filing.{' '}
                {isDisc
                  ? 'Disc systems search for single-title releases only (no full-set grabs).'
                  : 'Cartridge systems can extract only this game from a full-set pack and clear the pack per your seeding rules.'}
              </div>
            </div>
          </>
        ) : (
          <>
            <button type="button" className={styles.backBtn} onClick={() => setDownloadMode(false)}>
              ← Back to details
            </button>

            {activeDownload ? (
              <div className={styles.activeBanner}>
                <div>
                  <div className={styles.activeTitle}>
                    Download in progress ({activeDownload.status})
                  </div>
                  <div className={styles.activeSub}>
                    {activeDownload.release_title || target.title} ·{' '}
                    {Math.round(activeDownload.progress)}%
                  </div>
                </div>
                <Link
                  to="/active-downloads"
                  search={{ media: 'games' } as never}
                  className={styles.trackLink}
                  onClick={onClose}
                >
                  Track on Downloads →
                </Link>
              </div>
            ) : null}

            {target.owned ? (
              <div className={styles.ownedBanner}>
                <span>
                  <strong>✓ In your library</strong> ·{' '}
                  {ownedLabel({
                    owned: Boolean(target.owned),
                    roms_owned: target.romsOwned ?? 0,
                    roms_total: target.romsTotal ?? 0,
                  })}
                </span>
                <Badge tone="success">DAT Verified</Badge>
              </div>
            ) : null}

            <div className={styles.sec}>
              <div className={styles.secLabel}>Acquisition target</div>
              <div className={styles.targetChips}>
                <span className={styles.targetChip}>
                  {target.systemLabel || sysCode.toUpperCase()}
                </span>
                <span className={styles.targetChip}>Regions: {regionPref || defaultRegions}</span>
                <span className={styles.targetChip}>
                  {isDisc ? `Single-title · ${discFormat}` : 'Single or Set-pack extract'}
                </span>
                <span className={`${styles.targetChip} ${styles.targetChipAccent}`}>
                  DAT Hash Verified
                </span>
              </div>
            </div>

            <div className={styles.sec}>
              <div className={styles.secLabel}>Search query</div>
              <form
                className={styles.queryBar}
                onSubmit={(e) => {
                  e.preventDefault();
                  void Promise.all(orderedSources.map((src) => searchSource(src, false)));
                }}
              >
                <input
                  type="text"
                  className={styles.queryInput}
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Title or serial (e.g. Twisted Metal, SLUS-00062)"
                  aria-label="Release search query"
                />
                <Button size="sm" variant="secondary" type="submit" disabled={autoAllBusy}>
                  Search all
                </Button>
              </form>
            </div>

            <div className={styles.sec}>
              <div className={styles.secHead}>
                <div className={styles.secLabel}>Sources (Download Hierarchy)</div>
                <button
                  type="button"
                  className={`${styles.pillBtn} ${styles.pillBtnAuto}`}
                  disabled={autoAllBusy}
                  onClick={() => void runAutoBestAcrossSources()}
                  title="Search every source in hierarchy order and grab the single best accepted release"
                >
                  {autoAllBusy ? 'SEARCHING…' : 'AUTO'}
                </button>
              </div>

              <div className={styles.sources}>
                {orderedSources.map((src, idx) => {
                  const meta = SOURCE_META[src] ?? { label: src, icon: '📦' };
                  const st = sourceStates[src] ?? { status: 'idle', candidates: [] };
                  const acceptedList = st.candidates.filter((c) => c.accepted);
                  const rejectedList = st.candidates.filter((c) => !c.accepted);
                  const acceptedCount = acceptedList.length;
                  const showingRejected = Boolean(showRejected[src]);
                  const baseList = showingRejected
                    ? [...acceptedList, ...rejectedList]
                    : acceptedList.length > 0
                      ? acceptedList
                      : rejectedList;
                  const rfNeedle = resultFilter.trim().toLowerCase();
                  const filteredList = rfNeedle
                    ? baseList.filter((c) =>
                        [
                          c.release_title,
                          c.indexer_name ?? '',
                          c.username ?? '',
                          c.region ?? '',
                          c.format_hint ?? '',
                        ]
                          .join(' ')
                          .toLowerCase()
                          .includes(rfNeedle),
                      )
                    : baseList;
                  const dirSign = resultDir === 'asc' ? 1 : -1;
                  const visibleList = [...filteredList].sort((a, b) => {
                    if (a.accepted !== b.accepted) return a.accepted ? -1 : 1;
                    if (resultSort === 'seeders')
                      return ((a.seeders || 0) - (b.seeders || 0)) * dirSign;
                    if (resultSort === 'size')
                      return ((a.size_bytes || 0) - (b.size_bytes || 0)) * dirSign;
                    if (resultSort === 'title')
                      return a.release_title.localeCompare(b.release_title) * dirSign;
                    return ((a.score || 0) - (b.score || 0)) * dirSign;
                  });
                  const firstErr = st.errors?.[0];
                  const statusText =
                    st.status === 'searching'
                      ? 'Searching…'
                      : st.status === 'error'
                        ? st.error || 'Search failed'
                        : st.status === 'done'
                          ? st.candidates.length === 0
                            ? firstErr || 'No releases found'
                            : `${acceptedCount} accepted of ${st.candidates.length} release${st.candidates.length === 1 ? '' : 's'}`
                          : 'Ready';

                  return (
                    <div key={src} className={styles.sourceBlock}>
                      <div className={styles.sourceRow}>
                        <span className={styles.sourceIcon} aria-hidden="true">
                          {meta.icon}
                        </span>
                        <div className={styles.sourceMain}>
                          <div className={styles.sourceName}>
                            <span>{meta.label}</span>
                            <span className={styles.priorityTag}>#{idx + 1}</span>
                          </div>
                          <div className={styles.sourceStatus}>{statusText}</div>
                        </div>
                        <div className={styles.sourceActions}>
                          <button
                            type="button"
                            className={styles.pillBtn}
                            disabled={st.status === 'searching' || autoAllBusy}
                            onClick={() => void searchSource(src, false)}
                            title="Search and pick a release yourself"
                          >
                            MANUAL
                          </button>
                          <button
                            type="button"
                            className={`${styles.pillBtn} ${styles.pillBtnAuto}`}
                            disabled={st.status === 'searching' || autoAllBusy}
                            onClick={() => void searchSource(src, true)}
                            title="Search this source and auto-grab the best accepted release"
                          >
                            AUTO
                          </button>
                        </div>
                      </div>

                      {st.status === 'done' ? (
                        <div className={styles.resultsPanel}>
                          {firstErr && st.candidates.length === 0 ? (
                            <div className={styles.errorNote}>{firstErr}</div>
                          ) : null}
                          {st.candidates.length === 0 ? (
                            <div className={styles.resultEmpty}>
                              No matching releases returned by {meta.label}. Try editing the search
                              query above or checking your indexers / slskd connection.
                            </div>
                          ) : (
                            <>
                              <div className={styles.rfBar}>
                                <input
                                  type="search"
                                  className={styles.rfInput}
                                  value={resultFilter}
                                  onChange={(e) => setResultFilter(e.target.value)}
                                  placeholder="Filter by title, indexer, @user, region…"
                                  aria-label={`Filter ${meta.label} releases`}
                                />
                                <select
                                  className={styles.rfSelect}
                                  value={resultSort}
                                  aria-label={`Sort ${meta.label} releases`}
                                  onChange={(e) =>
                                    setResultSort(
                                      e.target.value as 'rank' | 'seeders' | 'size' | 'title',
                                    )
                                  }
                                >
                                  <option value="rank">Sort: Best match</option>
                                  <option value="seeders">Sort: Seeders</option>
                                  <option value="size">Sort: Size</option>
                                  <option value="title">Sort: Title</option>
                                </select>
                                <button
                                  type="button"
                                  className={styles.rfDirBtn}
                                  aria-label="Reverse sort order"
                                  title={resultDir === 'desc' ? 'Highest first' : 'Lowest first'}
                                  onClick={() =>
                                    setResultDir((d) => (d === 'desc' ? 'asc' : 'desc'))
                                  }
                                >
                                  {resultDir === 'desc' ? '↓' : '↑'}
                                </button>
                              </div>
                              {visibleList.length === 0 ? (
                                <div className={styles.resultEmpty}>
                                  No releases match "{resultFilter}".
                                </div>
                              ) : null}
                              {visibleList.slice(0, 20).map((cand) => {
                                const isGrabbed = grabbedRefs.has(cand.ref_key);
                                const isAutoWin = autoPickedRef === cand.ref_key;
                                const isBusy = grabbingRef === cand.ref_key;
                                const liveDl =
                                  isGrabbed &&
                                  activeDownload &&
                                  activeDownload.release_title === cand.release_title
                                    ? activeDownload
                                    : null;
                                return (
                                  <div
                                    key={cand.ref_key}
                                    className={`${styles.resultCard} ${!cand.accepted ? styles.resultCardRejected : ''} ${isGrabbed ? styles.resultCardGrabbed : ''} ${isAutoWin ? styles.resultCardAuto : ''}`}
                                  >
                                    <div className={styles.resultMain}>
                                      <div
                                        className={styles.resultTitle}
                                        title={cand.release_title}
                                      >
                                        {cand.release_title}
                                      </div>
                                      <div className={styles.resultBadges}>
                                        {cand.accepted && cand.score > 0 ? (
                                          <span className={styles.scorePill}>
                                            Score {Math.round(cand.score)}
                                          </span>
                                        ) : null}
                                        {cand.indexer_name ? (
                                          <span>{cand.indexer_name}</span>
                                        ) : null}
                                        {cand.username ? <span>@{cand.username}</span> : null}
                                        {cand.size_bytes > 0 ? (
                                          <span>{formatBytes(cand.size_bytes)}</span>
                                        ) : null}
                                        {cand.seeders > 0 ? (
                                          <span>{cand.seeders} seeders</span>
                                        ) : null}
                                        {cand.region ? (
                                          <Badge tone="neutral">{cand.region}</Badge>
                                        ) : null}
                                        {cand.format_hint ? (
                                          <Badge tone="neutral">
                                            {cand.format_hint.replace(/^\./, '').toUpperCase()}
                                          </Badge>
                                        ) : null}
                                        {cand.is_set_pack ? (
                                          <Badge tone="warning">Pack</Badge>
                                        ) : null}
                                        {!cand.accepted && cand.reject_reason ? (
                                          <Badge tone="danger">{cand.reject_reason}</Badge>
                                        ) : null}
                                      </div>
                                    </div>
                                    <div>
                                      {isGrabbed ? (
                                        <div className={styles.inlineTrack}>
                                          {liveDl ? (
                                            <>
                                              <span className={styles.sourceStatus}>
                                                {liveDl.status} · {Math.round(liveDl.progress)}%
                                              </span>
                                              <div className={styles.inlineTrackBar}>
                                                <div
                                                  className={styles.inlineTrackFill}
                                                  style={{
                                                    width: `${Math.min(100, Math.round(liveDl.progress))}%`,
                                                  }}
                                                />
                                              </div>
                                            </>
                                          ) : null}
                                          <Link
                                            to="/active-downloads"
                                            search={{ media: 'games' } as never}
                                            className={styles.trackLink}
                                            onClick={onClose}
                                          >
                                            Track on Downloads ↗
                                          </Link>
                                        </div>
                                      ) : (
                                        <Button
                                          size="sm"
                                          variant={cand.accepted ? 'primary' : 'ghost'}
                                          disabled={!cand.accepted || isBusy}
                                          onClick={() => void grabCandidate(cand)}
                                        >
                                          {isBusy
                                            ? 'Grabbing…'
                                            : cand.accepted
                                              ? 'Grab'
                                              : 'Rejected'}
                                        </Button>
                                      )}
                                    </div>
                                  </div>
                                );
                              })}
                              {acceptedList.length > 0 && rejectedList.length > 0 ? (
                                <button
                                  type="button"
                                  className={styles.rejectedToggle}
                                  onClick={() =>
                                    setShowRejected((prev) => ({
                                      ...prev,
                                      [src]: !prev[src],
                                    }))
                                  }
                                >
                                  {showingRejected
                                    ? 'Hide rejected releases'
                                    : `Show ${rejectedList.length} rejected release${rejectedList.length === 1 ? '' : 's'}`}
                                </button>
                              ) : null}
                            </>
                          )}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            </div>
          </>
        )}
      </div>

      {!downloadMode ? (
        <div className={styles.footer}>
          <span className={styles.footerSpacer}>
            {target.wishlisted
              ? 'Monitored on Games Wishlist'
              : 'Verified acquisition via DAT hash'}
          </span>
          {!target.hideDetailsLink && detailsTitleId ? (
            <Link
              to="/games/$system/$titleId"
              params={{ system: sysCode, titleId: detailsTitleId }}
              onClick={onClose}
              style={{ textDecoration: 'none' }}
            >
              <Button variant="ghost">Details →</Button>
            </Link>
          ) : null}
          {picksReleases ? (
            <Button variant="secondary" onClick={() => setDownloadMode(true)}>
              ⤓ Choose release
            </Button>
          ) : null}
          <Button
            variant="primary"
            disabled={wishlistMut.isPending}
            onClick={() => wishlistMut.mutate()}
          >
            {wishlistMut.isPending
              ? 'Saving…'
              : target.wishlisted
                ? 'Remove from Wishlist'
                : target.owned
                  ? 'Queue Upgrade'
                  : '+ Add to Wishlist'}
          </Button>
        </div>
      ) : null}
    </DialogFrame>
  );
}
