/**
 * Flagship Game Title Page (/games/$system/$titleId).
 *
 * Parity with SoulSync's Movie/TV & Artist detail pages, tailored to retro games:
 *   - Full-bleed console-branded billboard hero with 1080p art backdrop, 3:4
 *     boxart with docked console badge, alternative/original title, rating pills,
 *     hero overview excerpt, clear Play / Wishlist / Watchlist (Follow Series) /
 *     Search Releases / Trailer actions, and multi-platform console switcher
 *   - Interactive Media Theater: 16:9 stage switching seamlessly between
 *     YouTube trailers, screenshots, and 1080p key artworks + filmstrip +
 *     keyboard-navigable fullscreen Lightbox
 *   - Two-column editorial & sidebar layout:
 *     * Main: Inline Release Radar (Prowlarr + Soulseek), Media Theater,
 *       About & Storyline + Keywords, Series/Franchise Collection Rail,
 *       Verified DAT ROMs with copyable hashes, SRAM Saves & Save States,
 *       and More Like This retro shelf
 *     * Side: Visual Rating Gauge (Critic vs Community meters), Play & Hardware
 *       Readiness (compatible libretro cores with 1-click Install, BIOS status,
 *       per-game Core/Run-Ahead/CRT Shader overrides), Game Details + Regional
 *       Launch Dates, and External Links
 */

import type { CSSProperties } from 'react';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { HTTPError } from 'ky';
import { useEffect, useMemo, useState } from 'react';

import { DialogFrame, DialogHeader } from '@/components/dialog';
import { Button } from '@/components/form/form';
import { PageFrame } from '@/components/page-header';
import { Badge, Notice, Skeleton } from '@/components/primitives';
import { stampText } from '@/lib/server-time';
import { copyText } from '@/platform/copy-text';
import { useMyPermissions, usePermMode } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';

import type { GamesFileSearchCandidate } from '../-games.types';

import {
  addGamesWatch,
  addGameToWishlist,
  backupGameSave,
  enrichGame,
  fetchGameSaves,
  fetchGameTitleDetail,
  gameGetMessage,
  grabGameFile,
  installGamesCore,
  redownloadGame,
  removeGameFromLibrary,
  removeGamesWishlistItem,
  restoreGameBackup,
  saveGameOverride,
  searchGamesFiles,
  startGameSession,
  wishlistGameTitle,
} from '../-games.api';
import {
  formatBytes,
  initialsFor,
  ownedLabel,
  ownedState,
  saveName,
  saveText,
  stateName,
} from '../-games.format';
import { GameAddons } from './addons';
import { CONSOLE_BRAND_RGB, ConsoleLogo } from './console-logos';
import { GameEmulator } from './core-manager';
import { CoverImg } from './cover-img';
import { GameGetModal, type GameGetTarget } from './game-get-modal';
import styles from './game-title.module.css';
import { MetadataFieldsPanel } from './metadata-fields-panel';

interface MediaItem {
  kind: 'video' | 'screenshot' | 'artwork';
  key: string;
  thumb: string;
  url: string;
  label: string;
  youtubeId?: string;
}

const CRT_SHADERS: Array<{ value: string; label: string }> = [
  { value: 'none', label: 'Sharp / None' },
  { value: 'crt-lottes', label: 'CRT Lottes' },
  { value: 'crt-easymode', label: 'CRT Easymode' },
  { value: 'crt-geom', label: 'CRT Geom' },
  { value: 'lcd-grid', label: 'Handheld LCD Grid' },
];

function resolveMediaUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  if (/^https?:\/\//i.test(url)) return url;
  return appURL(url);
}

function yearOf(dateStr: string | null | undefined): string | null {
  if (!dateStr) return null;
  const m = /^(\d{4})/.exec(dateStr);
  return m ? m[1] : null;
}

function scoreColor(score: number): string {
  if (score >= 80) return 'rgb(var(--success-rgb))';
  if (score >= 60) return 'rgb(var(--warning-rgb))';
  return 'rgb(var(--danger-rgb))';
}

function RatingGauge({ score }: { score: number }) {
  const clamped = Math.max(0, Math.min(100, Math.round(score)));
  const radius = 34;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference * (1 - clamped / 100);
  const stroke = scoreColor(clamped);

  return (
    <div className={styles.gaugeWrap} aria-label={`Overall rating ${clamped} out of 100`}>
      <svg className={styles.gaugeSvg} viewBox="0 0 84 84" aria-hidden="true">
        <circle className={styles.gaugeTrack} cx="42" cy="42" r={radius} />
        <circle
          className={styles.gaugeArc}
          cx="42"
          cy="42"
          r={radius}
          stroke={stroke}
          strokeDasharray={circumference}
          strokeDashoffset={offset}
        />
      </svg>
      <div className={styles.gaugeCenter}>
        <span className={styles.gaugeNum}>{clamped}</span>
        <span className={styles.gaugeSub}>/ 100</span>
      </div>
    </div>
  );
}

export function GameTitlePage({ system, titleId }: { system: string; titleId: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [activeMediaIdx, setActiveMediaIdx] = useState(0);
  const [playingVideoKey, setPlayingVideoKey] = useState<string | null>(null);
  const [lightboxIdx, setLightboxIdx] = useState<number | null>(null);
  const [filesOpen, setFilesOpen] = useState(false);
  const [sourceFilter, setSourceFilter] = useState<'all' | 'torrent' | 'usenet' | 'soulseek'>(
    'all',
  );
  const [grabbingRef, setGrabbingRef] = useState<string | null>(null);
  const [installingCoreId, setInstallingCoreId] = useState<string | null>(null);
  const [getModalTarget, setGetModalTarget] = useState<GameGetTarget | null>(null);

  // Reset stage state when switching games/consoles
  useEffect(() => {
    setActiveMediaIdx(0);
    setPlayingVideoKey(null);
    setLightboxIdx(null);
    setFilesOpen(false);
    setGetModalTarget(null); // back to another game: this one's window isn't its
  }, [system, titleId]);

  const detail = useQuery({
    queryKey: ['games', 'title', system, titleId],
    queryFn: () => fetchGameTitleDetail(system, titleId),
  });

  const data = detail.data;
  const catalogId = data?.catalog_game_id ?? null;

  const savesQuery = useQuery({
    queryKey: ['games', 'saves', catalogId],
    queryFn: () => fetchGameSaves(catalogId as number),
    enabled: catalogId != null && Boolean(data?.owned || (data?.roms_owned ?? 0) > 0),
    retry: false,
  });

  const playMut = useMutation({
    mutationFn: () =>
      startGameSession({
        game_id: catalogId as number,
        client_kind: 'desktop',
        instant_resume: true,
      }),
    onSuccess: (res) => {
      if (res.toast) window.showToast?.(res.toast, 'info');
      void navigate({ to: '/games/play/$sessionId', params: { sessionId: res.session.id } });
    },
    onError: (err) => {
      const msg = err instanceof Error ? err.message : 'Could not launch game.';
      window.showToast?.(msg, 'error');
    },
  });

  const addWishMut = useMutation({
    mutationFn: (searchNow: boolean) =>
      addGameToWishlist({ game_id: catalogId as number, search_now: searchNow }),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.search?.outcome === 'grabbed'
          ? 'Wishlisted and queued download.'
          : res.search?.outcome === 'not_found'
            ? res.search.reason || 'Added to Games Wishlist.'
            : 'Added to Games Wishlist.',
        'success',
      );
    },
    onError: (err) =>
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not add game to wishlist.',
        'error',
      ),
  });

  const removeWishMut = useMutation({
    mutationFn: (wishlistId: number) => removeGamesWishlistItem(wishlistId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('Removed from Games Wishlist.', 'info');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });

  const { isAdmin } = useMyPermissions();
  const picksReleases = usePermMode('games') === 'download';
  // an owned game: delete it (files and all) or get a fresh copy. saves stay
  const manageMut = useMutation({
    mutationFn: ({ action, gameId }: { action: 'delete' | 'redownload'; gameId: number }) =>
      (action === 'delete'
        ? removeGameFromLibrary(gameId, true)
        : redownloadGame(gameId)) as Promise<unknown>,
    onSuccess: (_res, { action }) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        action === 'delete'
          ? 'Deleted from the library. Saves are kept.'
          : 'Deleted, and searching for a fresh copy.',
        'success',
      );
    },
    onError: (err) => {
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error');
    },
  });
  const manage = async (action: 'delete' | 'redownload', gameId: number, name: string) => {
    const ok = await window.showConfirmDialog?.(
      action === 'delete'
        ? {
            title: 'Delete game',
            message: `Delete ${name} from the library and its files from disk? Every disc goes. Your saves and Instant Resume are kept.`,
            confirmText: 'Delete',
            destructive: true,
          }
        : {
            title: 'Redownload game',
            message: `Delete the files of ${name} and download a fresh verified copy? Your saves and Instant Resume are kept.`,
            confirmText: 'Redownload',
          },
    );
    if (ok) manageMut.mutate({ action, gameId });
  };

  const wishlistIgdbMut = useMutation({
    mutationFn: (searchNow: boolean) =>
      wishlistGameTitle({
        name: data?.name || '',
        system: data?.system || system,
        igdb_id: data?.igdb_id ?? null,
        search_now: searchNow,
      }),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      const msg = gameGetMessage(res, data?.name || 'this game');
      window.showToast?.(msg.text, msg.tone);
    },
    onError: (err) =>
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not add game to wishlist.',
        'error',
      ),
  });

  const watchlistSeriesMut = useMutation({
    mutationFn: (seriesName: string) =>
      addGamesWatch({
        kind: 'series',
        target: seriesName,
        auto_wishlist: true,
      }),
    onSuccess: (_res, seriesName) => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.(`Added “${seriesName}” series to your Watchlist.`, 'success');
    },
    onError: () => window.showToast?.('Could not add series to Watchlist.', 'error'),
  });

  const watchlistDeveloperMut = useMutation({
    mutationFn: (developerName: string) =>
      addGamesWatch({
        kind: 'developer',
        target: developerName,
        auto_wishlist: true,
      }),
    onSuccess: (_res, developerName) => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'watchlist'] });
      window.showToast?.(`Added developer “${developerName}” to your Watchlist.`, 'success');
    },
    onError: () => window.showToast?.('Could not add developer to Watchlist.', 'error'),
  });

  const grabMut = useMutation({
    mutationFn: (cand: GamesFileSearchCandidate) => {
      setGrabbingRef(cand.ref_key);
      return grabGameFile({
        ref_key: cand.ref_key,
        system: data?.system && data.system !== 'retro' ? data.system : 'snes',
        title: data?.name || cand.release_title,
        game_id: catalogId,
      });
    },
    onSuccess: (res) => {
      setGrabbingRef(null);
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.reason || (res.outcome === 'grabbed' ? 'Download started.' : 'Grab failed.'),
        res.outcome === 'grabbed' ? 'success' : 'error',
      );
    },
    onError: (err) => {
      setGrabbingRef(null);
      window.showToast?.(err instanceof Error ? err.message : 'Grab failed.', 'error');
    },
  });

  const enrichMut = useMutation({
    mutationFn: () => enrichGame(catalogId as number),
    onSuccess: (outcome) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        outcome.state === 'enriched'
          ? 'Metadata & artwork refreshed.'
          : `Enrichment finished as ${outcome.state}.`,
        outcome.state === 'failed' ? 'error' : 'success',
      );
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });

  const backupMut = useMutation({
    mutationFn: () => backupGameSave(catalogId as number),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'saves', catalogId] });
      window.showToast?.('Save backed up.', 'success');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });

  const restoreMut = useMutation({
    mutationFn: (backupId: number) => restoreGameBackup(backupId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'saves', catalogId] });
      window.showToast?.('Backup restored.', 'success');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });

  const installCoreMut = useMutation({
    mutationFn: (coreId: string) => {
      setInstallingCoreId(coreId);
      return installGamesCore(coreId);
    },
    onSuccess: (res) => {
      setInstallingCoreId(null);
      void queryClient.invalidateQueries({ queryKey: ['games', 'title', system, titleId] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'cores'] });
      window.showToast?.(`Installed ${res.core.display_name}.`, 'success');
    },
    onError: (err) => {
      setInstallingCoreId(null);
      window.showToast?.(err instanceof Error ? err.message : 'Core install failed.', 'error');
    },
  });

  const overrideMut = useMutation({
    mutationFn: (patch: {
      core_id?: string | null;
      run_ahead_frames?: number | null;
      crt_shader?: string;
    }) => saveGameOverride(catalogId as number, patch),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'title', system, titleId] });
      window.showToast?.('Play preferences saved for this game.', 'success');
    },
    onError: (err) => {
      window.showToast?.(err instanceof Error ? err.message : 'Could not save override.', 'error');
    },
  });

  const filesMut = useMutation({
    mutationFn: () =>
      searchGamesFiles({
        query: data?.name || '',
        system: data?.system && data.system !== 'retro' ? data.system : 'snes',
      }),
  });

  // Build unified Media Theater items (videos + screenshots + 1080p key artworks)
  const mediaItems: MediaItem[] = useMemo(() => {
    if (!data) return [];
    const out: MediaItem[] = [];
    const seen = new Set<string>();

    for (const v of data.videos || []) {
      const key = `yt-${v.youtube_id}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const ytThumb = `https://img.youtube.com/vi/${encodeURIComponent(v.youtube_id)}/hqdefault.jpg`;
      out.push({
        kind: 'video',
        key,
        thumb: ytThumb,
        url: ytThumb,
        label: v.name || 'Trailer',
        youtubeId: v.youtube_id,
      });
    }

    for (const art of data.art || []) {
      if (art.kind === 'boxart' || !art.url) continue;
      const resolved = resolveMediaUrl(art.url);
      if (resolved && !seen.has(resolved)) {
        seen.add(resolved);
        out.push({
          kind: 'screenshot',
          key: `art-${resolved}`,
          thumb: resolved,
          url: resolved,
          label: art.kind || 'Screenshot',
        });
      }
    }

    for (const shot of data.screenshots || []) {
      const full = resolveMediaUrl(shot.url);
      const thumb = resolveMediaUrl(shot.thumb_url || shot.url);
      if (full && thumb && !seen.has(full)) {
        seen.add(full);
        out.push({
          kind: 'screenshot',
          key: `shot-${full}`,
          thumb,
          url: full,
          label: 'Screenshot',
        });
      }
    }

    for (const artUrl of data.artworks || []) {
      const resolved = resolveMediaUrl(artUrl);
      if (resolved && !seen.has(resolved)) {
        seen.add(resolved);
        out.push({
          kind: 'artwork',
          key: `keyart-${resolved}`,
          thumb: resolved,
          url: resolved,
          label: 'Artwork',
        });
      }
    }

    return out;
  }, [data]);

  const imageOnlyItems = useMemo(() => mediaItems.filter((m) => m.kind !== 'video'), [mediaItems]);

  // Keyboard navigation for the fullscreen image Lightbox
  useEffect(() => {
    if (lightboxIdx == null || imageOnlyItems.length === 0) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'ArrowRight') {
        setLightboxIdx((p) => (p == null ? 0 : (p + 1) % imageOnlyItems.length));
      } else if (e.key === 'ArrowLeft') {
        setLightboxIdx((p) =>
          p == null ? 0 : (p - 1 + imageOnlyItems.length) % imageOnlyItems.length,
        );
      } else if (e.key === 'Escape') {
        setLightboxIdx(null);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [lightboxIdx, imageOnlyItems.length]);

  if (detail.isPending) {
    return (
      <PageFrame id="games-title-page">
        <div className={styles.page}>
          <Skeleton style={{ height: 340, borderRadius: 16 }} />
          <div className={styles.layout}>
            <Skeleton style={{ height: 360, borderRadius: 14 }} />
            <Skeleton style={{ height: 280, borderRadius: 14 }} />
          </div>
        </div>
      </PageFrame>
    );
  }

  if (!data) {
    return (
      <PageFrame id="games-title-page">
        <div className={styles.page}>
          <div className={styles.topBar}>
            <button
              type="button"
              className={styles.backBtn}
              onClick={() => {
                if (window.history.length > 1) window.history.back();
                else void navigate({ to: '/games/search' });
              }}
            >
              ← Back
            </button>
          </div>
          <Notice tone="warning">
            {detail.isError &&
            !(detail.error instanceof HTTPError && detail.error.response.status === 404)
              ? `This page could not be loaded: ${detail.error instanceof Error ? detail.error.message : 'no answer'}. `
              : 'Could not find that title. '}
            Try returning to <Link to="/games/search">Games Search</Link> or{' '}
            <Link to="/games/library">Games Library</Link>.
          </Notice>
        </div>
      </PageFrame>
    );
  }

  const brandRgb = CONSOLE_BRAND_RGB[data.system] ?? '139, 92, 246';
  const coverUrl = resolveMediaUrl(data.boxart_url || data.cover_url);
  const backdropUrl = resolveMediaUrl(data.backdrop_url || data.boxart_url || data.cover_url);
  const state =
    catalogId != null
      ? ownedState({ owned: data.owned, roms_owned: data.roms_owned, roms_total: data.roms_total })
      : null;

  const year = yearOf(data.release_date);
  const overallScore = data.total_rating ?? data.rating ?? data.critic_rating;
  const primaryFranchise = data.collection_name || data.franchises[0] || null;
  const altSubtitle = (data.alternative_names ?? []).find(
    (n) => n.toLowerCase() !== data.name.toLowerCase(),
  );

  const playerParts: string[] = [];
  if (data.max_players_offline && data.max_players_offline > 1) {
    playerParts.push(`Up to ${data.max_players_offline}P local`);
  } else if (data.max_players_offline === 1) {
    playerParts.push('1 player');
  }
  if (data.coop) playerParts.push('Co-op');
  if (data.splitscreen) playerParts.push('Split-screen');
  if (data.max_players_online && data.max_players_online > 1) {
    playerParts.push(`${data.max_players_online}P online`);
  }

  const hasSaveData = Boolean(savesQuery.data?.sram || (savesQuery.data?.states?.length ?? 0) > 0);
  const fileCandidates: GamesFileSearchCandidate[] = filesMut.data?.candidates ?? [];
  const activeMedia = mediaItems[activeMediaIdx] ?? mediaItems[0] ?? null;
  const cores = data.cores ?? [];
  const installedCores = cores.filter(
    (c) => c.status === 'installed' || c.status === 'update_available',
  );
  const recommendedCore = cores.find((c) => c.arch_supported) ?? cores[0] ?? null;
  const needsCore = cores.length > 0 && installedCores.length === 0;
  const needsBios = Boolean(data.bios && !data.bios.ready);

  const handlePlayTrailer = () => {
    const vidIdx = mediaItems.findIndex((m) => m.kind === 'video');
    if (vidIdx >= 0) {
      setActiveMediaIdx(vidIdx);
      setPlayingVideoKey(mediaItems[vidIdx].key);
      document
        .getElementById('game-media-theater')
        ?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  };

  const openCurrentInLightbox = () => {
    if (!activeMedia || activeMedia.kind === 'video') return;
    const idx = imageOnlyItems.findIndex((m) => m.key === activeMedia.key);
    setLightboxIdx(idx >= 0 ? idx : 0);
  };

  return (
    <PageFrame id="games-title-page">
      <div className={styles.page} style={{ '--console-rgb': brandRgb } as CSSProperties}>
        {/* ── Breadcrumb & quick nav ────────────────────────────────── */}
        <div className={styles.topBar}>
          <div className={styles.crumbRow}>
            <button
              type="button"
              className={styles.backBtn}
              onClick={() => {
                if (window.history.length > 1) window.history.back();
                else void navigate({ to: '/games/search' });
              }}
            >
              ← Back
            </button>
            <Link to="/games/$system" params={{ system: data.system }} className={styles.crumbLink}>
              {data.system_label}
            </Link>
            <span aria-hidden="true">/</span>
            <span className={styles.crumbCurrent}>{data.name}</span>
          </div>

          <div className={styles.topLinks}>
            <Link className={styles.backBtn} to="/games/search">
              Search
            </Link>
            <Link className={styles.backBtn} to="/games/library">
              Library
            </Link>
          </div>
        </div>

        {/* ── Cinematic Billboard Hero ──────────────────────────────── */}
        <section className={styles.hero}>
          {backdropUrl ? (
            <div
              className={styles.heroBackdrop}
              style={{ backgroundImage: `url('${backdropUrl}')` }}
              aria-hidden="true"
            />
          ) : null}
          <div className={styles.heroScrim} aria-hidden="true" />

          <div className={styles.heroInner}>
            <div className={styles.coverWrap}>
              <div className={styles.cover}>
                <CoverImg
                  src={coverUrl}
                  alt={data.name}
                  fallback={
                    <div className={styles.coverPh} aria-hidden="true">
                      <span>{initialsFor(data.name)}</span>
                    </div>
                  }
                />
                <Link
                  to="/games/$system"
                  params={{ system: data.system }}
                  className={styles.coverDock}
                >
                  <ConsoleLogo code={data.system} size={15} />
                  <span>{data.system_label}</span>
                </Link>
              </div>
            </div>

            <div className={styles.heroBody}>
              <div className={styles.eyebrow}>
                <Link
                  to="/games/$system"
                  params={{ system: data.system }}
                  className={styles.sysPill}
                >
                  <ConsoleLogo code={data.system} size={16} />
                  {data.system_label}
                </Link>
                {state ? (
                  <Badge
                    tone={
                      state === 'owned' ? 'success' : state === 'partial' ? 'warning' : 'neutral'
                    }
                  >
                    {ownedLabel({
                      owned: data.owned,
                      roms_owned: data.roms_owned,
                      roms_total: data.roms_total,
                      disc_count: data.disc_count,
                      discs_owned: data.discs_owned,
                    })}
                  </Badge>
                ) : (
                  <Badge tone="neutral">IGDB Catalog</Badge>
                )}
                {data.unchecked ? (
                  <span title="SoulSync kept this disc by matching its filename. Its contents could not be verified against the catalog.">
                    <Badge tone="warning">Not checked</Badge>
                  </span>
                ) : null}
                {data.wishlisted ? <Badge tone="warning">Wishlisted</Badge> : null}
                {data.age_rating ? <Badge tone="neutral">{data.age_rating}</Badge> : null}
                {data.region ? <Badge tone="neutral">{data.region}</Badge> : null}
                {data.revision ? <Badge tone="neutral">{data.revision}</Badge> : null}
              </div>

              <div className={styles.titleGroup}>
                <h1 className={styles.title}>{data.name}</h1>
                {altSubtitle ? <p className={styles.altTitle}>{altSubtitle}</p> : null}
              </div>

              <div className={styles.metaRibbon}>
                {year ? <span>{year}</span> : null}
                {data.developer ? (
                  <>
                    {year ? <span className={styles.metaDot}>·</span> : null}
                    <Link
                      to="/games/company/$name"
                      params={{ name: data.developer }}
                      className={styles.factLink}
                    >
                      {data.developer}
                    </Link>
                  </>
                ) : null}
                {data.publisher && data.publisher !== data.developer ? (
                  <>
                    <span className={styles.metaDot}>·</span>
                    <span>
                      Published by{' '}
                      <Link
                        to="/games/company/$name"
                        params={{ name: data.publisher }}
                        className={styles.factLink}
                      >
                        {data.publisher}
                      </Link>
                    </span>
                  </>
                ) : null}
                {playerParts.length > 0 ? (
                  <>
                    <span className={styles.metaDot}>·</span>
                    <span>{playerParts.join(' · ')}</span>
                  </>
                ) : null}
              </div>

              {overallScore != null || data.critic_rating != null || data.rating != null ? (
                <div className={styles.heroScores}>
                  {overallScore != null ? (
                    <span
                      className={`${styles.scoreBadge} ${
                        overallScore >= 80
                          ? styles.scoreHigh
                          : overallScore >= 60
                            ? styles.scoreMid
                            : ''
                      }`}
                    >
                      ★ {Math.round(overallScore)}
                      <span className={styles.scoreLabel}>
                        Overall{data.rating_count ? ` (${data.rating_count})` : ''}
                      </span>
                    </span>
                  ) : null}
                  {data.critic_rating != null ? (
                    <span className={styles.scoreBadge}>
                      {Math.round(data.critic_rating)}
                      <span className={styles.scoreLabel}>Critics</span>
                    </span>
                  ) : null}
                  {data.rating != null && data.rating !== overallScore ? (
                    <span className={styles.scoreBadge}>
                      {Math.round(data.rating)}
                      <span className={styles.scoreLabel}>Players</span>
                    </span>
                  ) : null}
                </div>
              ) : null}

              {data.summary ? <p className={styles.heroExcerpt}>{data.summary}</p> : null}

              {data.genres.length > 0 || data.themes.length > 0 ? (
                <div className={styles.tagsRow}>
                  {data.genres.map((g) => (
                    <span key={g} className={styles.tag}>
                      {g}
                    </span>
                  ))}
                  {data.themes.slice(0, 3).map((t) => (
                    <span key={t} className={styles.tag}>
                      {t}
                    </span>
                  ))}
                </div>
              ) : null}

              <div className={styles.actionRow}>
                {catalogId != null && (state === 'owned' || state === 'partial') ? (
                  <Button
                    variant="primary"
                    disabled={playMut.isPending}
                    onClick={() => playMut.mutate()}
                  >
                    {playMut.isPending ? 'Starting…' : hasSaveData ? '▶ Resume' : '▶ Play'}
                  </Button>
                ) : null}

                <Button
                  variant={
                    catalogId != null && (state === 'owned' || state === 'partial')
                      ? 'secondary'
                      : 'primary'
                  }
                  onClick={() =>
                    setGetModalTarget({
                      title: data.name,
                      system: data.system,
                      systemLabel: data.system_label,
                      titleId,
                      catalogGameId: catalogId,
                      igdbId: data.igdb_id ?? null,
                      coverUrl,
                      summary: data.summary,
                      releaseYear: year,
                      developer: data.developer,
                      genres: data.genres,
                      rating: overallScore,
                      owned: data.owned,
                      romsOwned: data.roms_owned,
                      romsTotal: data.roms_total,
                      wishlisted: data.wishlisted,
                      wishlistId: data.wishlist_id,
                      hideDetailsLink: true,
                    })
                  }
                >
                  ⤓ Get
                </Button>

                {catalogId != null && state !== 'owned' ? (
                  data.wishlisted && data.wishlist_id != null ? (
                    <Button
                      variant="secondary"
                      disabled={removeWishMut.isPending}
                      onClick={() => removeWishMut.mutate(data.wishlist_id as number)}
                    >
                      ✓ Wishlisted
                    </Button>
                  ) : (
                    <Button
                      variant="secondary"
                      disabled={addWishMut.isPending || wishlistIgdbMut.isPending}
                      // a member's goes by title: games.get decides (add, or ask)
                      onClick={() => (isAdmin ? addWishMut : wishlistIgdbMut).mutate(false)}
                    >
                      {addWishMut.isPending || wishlistIgdbMut.isPending ? 'Adding…' : '+ Wishlist'}
                    </Button>
                  )
                ) : catalogId == null ? (
                  <Button
                    variant="secondary"
                    disabled={wishlistIgdbMut.isPending}
                    onClick={() => wishlistIgdbMut.mutate(false)}
                  >
                    {wishlistIgdbMut.isPending ? 'Adding…' : '+ Wishlist'}
                  </Button>
                ) : null}

                {picksReleases ? (
                  <Button
                    variant="ghost"
                    onClick={() =>
                      setGetModalTarget({
                        title: data.name,
                        system: data.system,
                        systemLabel: data.system_label,
                        titleId,
                        catalogGameId: catalogId,
                        igdbId: data.igdb_id ?? null,
                        coverUrl,
                        summary: data.summary,
                        releaseYear: year,
                        developer: data.developer,
                        genres: data.genres,
                        rating: overallScore,
                        owned: data.owned,
                        romsOwned: data.roms_owned,
                        romsTotal: data.roms_total,
                        wishlisted: data.wishlisted,
                        wishlistId: data.wishlist_id,
                        startDownload: true,
                        hideDetailsLink: true,
                      })
                    }
                  >
                    Choose release
                  </Button>
                ) : null}

                {primaryFranchise ? (
                  <Button
                    variant="ghost"
                    disabled={watchlistSeriesMut.isPending}
                    onClick={() => watchlistSeriesMut.mutate(primaryFranchise)}
                    title={`Watch the ${primaryFranchise} series on your Watchlist`}
                  >
                    {watchlistSeriesMut.isPending ? 'Adding…' : `Watchlist ${primaryFranchise}`}
                  </Button>
                ) : null}

                {data.videos.length > 0 ? (
                  <Button variant="ghost" onClick={handlePlayTrailer}>
                    ▶ Trailer
                  </Button>
                ) : null}

                {catalogId != null ? (
                  <Button
                    variant="ghost"
                    disabled={enrichMut.isPending}
                    onClick={() => enrichMut.mutate()}
                  >
                    {enrichMut.isPending ? 'Enriching…' : 'Re-enrich'}
                  </Button>
                ) : null}

                {catalogId != null && (state === 'owned' || state === 'partial') ? (
                  <Button
                    variant="ghost"
                    onClick={() =>
                      window.SoulSyncIssueDomain?.openReportIssue({
                        entityType: 'game',
                        entityId: catalogId,
                        entityName: data.name,
                      })
                    }
                  >
                    Report a problem
                  </Button>
                ) : null}

                {isAdmin && catalogId != null && (state === 'owned' || state === 'partial') ? (
                  <>
                    <Button
                      variant="ghost"
                      disabled={manageMut.isPending}
                      onClick={() => void manage('redownload', catalogId, data.name)}
                    >
                      Redownload
                    </Button>
                    <Button
                      variant="ghost"
                      disabled={manageMut.isPending}
                      onClick={() => void manage('delete', catalogId, data.name)}
                    >
                      Delete
                    </Button>
                  </>
                ) : null}
              </div>

              {data.systems.length > 1 && data.igdb_id != null ? (
                <div className={styles.consoleSwitch}>
                  <span>Also on:</span>
                  {data.systems.map((s) => (
                    <Link
                      key={s.code}
                      to="/games/$system/$titleId"
                      params={{
                        system: s.code,
                        titleId: `igdb-${data.igdb_id}`,
                      }}
                      className={`${styles.consoleLink}${s.code === data.system ? ` ${styles.consoleLinkActive}` : ''}`}
                    >
                      <ConsoleLogo code={s.code} size={14} />
                      {s.label}
                    </Link>
                  ))}
                </div>
              ) : null}
            </div>
          </div>
        </section>

        {/* ── Play Requirements Banner (missing Core / BIOS) ────────── */}
        {catalogId ? (
          <GameAddons
            key={catalogId}
            gameId={catalogId}
            system={data.system || system}
            title={data.name}
          />
        ) : null}
        {needsCore || needsBios ? (
          <section className={styles.reqBanner} aria-label="Setup needed to play">
            {needsCore && recommendedCore ? (
              <div className={styles.reqRow}>
                <div className={styles.reqText}>
                  <Badge tone="warning">Core needed</Badge>
                  <span>
                    <strong>{data.system_label}</strong> needs an emulator core installed before you
                    can play ({recommendedCore.display_name}).
                  </span>
                </div>
                <div className={styles.reqActions}>
                  <Button
                    variant="primary"
                    disabled={
                      !recommendedCore.arch_supported ||
                      (installCoreMut.isPending && installingCoreId === recommendedCore.core_id)
                    }
                    onClick={() => installCoreMut.mutate(recommendedCore.core_id)}
                  >
                    {installCoreMut.isPending && installingCoreId === recommendedCore.core_id
                      ? 'Installing core…'
                      : recommendedCore.arch_supported
                        ? `Install ${recommendedCore.display_name}`
                        : `Requires ${recommendedCore.arch_floor}`}
                  </Button>
                </div>
              </div>
            ) : null}

            {needsBios && data.bios ? (
              <div className={styles.reqRow}>
                <div className={styles.reqText}>
                  <Badge tone={data.bios.status === 'present_but_wrong' ? 'danger' : 'warning'}>
                    {data.bios.status === 'present_but_wrong'
                      ? 'BIOS hash mismatch'
                      : 'BIOS needed'}
                  </Badge>
                  <span>
                    <strong>{data.system_label}</strong> requires your own self-dumped BIOS file
                    {data.bios.subfolder ? ` (BIOS/${data.bios.subfolder})` : ''}. SoulSync verifies
                    it by hash — never downloaded.
                  </span>
                </div>
                <div className={styles.reqActions}>
                  <Button variant="secondary" onClick={() => void navigate({ to: '/games/tools' })}>
                    Open BIOS Checklist
                  </Button>
                </div>
              </div>
            ) : null}
          </section>
        ) : null}

        {/* ── Inline Release Radar (Prowlarr + Soulseek) ────────────── */}
        {filesOpen ? (
          <section className={styles.section}>
            <div className={styles.sectionHead}>
              <h2 className={styles.sectionTitle}>
                Release Radar · Prowlarr &amp; Soulseek
                <span className={styles.sectionCount}>{data.system_label}</span>
              </h2>
              <div style={{ display: 'flex', gap: 8 }}>
                <Button
                  variant="secondary"
                  disabled={filesMut.isPending}
                  onClick={() => filesMut.mutate()}
                >
                  {filesMut.isPending ? 'Searching…' : 'Refresh'}
                </Button>
                <Button variant="ghost" onClick={() => setFilesOpen(false)}>
                  Hide
                </Button>
              </div>
            </div>

            {filesMut.isPending ? (
              <Skeleton style={{ height: 150, borderRadius: 12 }} />
            ) : filesMut.isError ? (
              <Notice tone="danger">
                {filesMut.error instanceof Error
                  ? filesMut.error.message
                  : 'Could not search release sources.'}
              </Notice>
            ) : fileCandidates.length === 0 ? (
              <Notice tone="info">
                No releases returned by Prowlarr or Soulseek for “{data.name}” on{' '}
                {data.system_label}. Check your indexers and source order in Settings → Downloads →
                Sources → Games.
              </Notice>
            ) : (
              <>
                <div className={styles.tagsRow}>
                  {(['all', 'torrent', 'usenet', 'soulseek'] as const).map((src) => {
                    const count =
                      src === 'all'
                        ? fileCandidates.length
                        : fileCandidates.filter((c) => c.source === src).length;
                    if (src !== 'all' && count === 0) return null;
                    return (
                      <button
                        key={src}
                        type="button"
                        className={`${styles.consoleLink}${sourceFilter === src ? ` ${styles.consoleLinkActive}` : ''}`}
                        onClick={() => setSourceFilter(src)}
                      >
                        {src === 'all'
                          ? `All (${count})`
                          : `${src === 'soulseek' ? 'Soulseek' : src === 'usenet' ? 'Usenet' : 'Torrent'} (${count})`}
                      </button>
                    );
                  })}
                </div>
                <div className={styles.listCard}>
                  {fileCandidates
                    .filter((c) => sourceFilter === 'all' || c.source === sourceFilter)
                    .map((cand) => (
                      <div key={`${cand.source}-${cand.ref_key}`} className={styles.listRow}>
                        <Badge tone={cand.accepted ? 'success' : 'danger'}>
                          {cand.source === 'soulseek'
                            ? 'Soulseek'
                            : cand.source === 'usenet'
                              ? 'Usenet'
                              : 'Torrent'}
                        </Badge>
                        <div className={styles.rowMain}>
                          <div className={styles.rowTitle} title={cand.release_title}>
                            {cand.release_title}
                          </div>
                          <div className={styles.rowSub}>
                            {cand.indexer_name ? <span>{cand.indexer_name}</span> : null}
                            {cand.username ? <span>Peer: {cand.username}</span> : null}
                            {cand.size_bytes > 0 ? (
                              <span>{formatBytes(cand.size_bytes)}</span>
                            ) : null}
                            {cand.seeders > 0 ? <span>{cand.seeders} seeders</span> : null}
                            {cand.region ? <span>{cand.region}</span> : null}
                            {cand.format_hint ? (
                              <span>{cand.format_hint.toUpperCase()}</span>
                            ) : null}
                            {cand.is_set_pack ? <span>Cartridge Set Pack</span> : null}
                            <span className={styles.mono}>score {cand.score}</span>
                            {!cand.accepted && cand.reject_reason ? (
                              <span>Rejected: {cand.reject_reason}</span>
                            ) : null}
                          </div>
                        </div>
                        <div className={styles.rowActions}>
                          {cand.accepted ? (
                            <Button
                              variant="primary"
                              disabled={grabMut.isPending && grabbingRef === cand.ref_key}
                              onClick={() => grabMut.mutate(cand)}
                            >
                              {grabMut.isPending && grabbingRef === cand.ref_key
                                ? 'Grabbing…'
                                : 'Grab'}
                            </Button>
                          ) : null}
                          <Button
                            variant="ghost"
                            onClick={() => {
                              copyText(cand.release_title, 'Release title copied');
                            }}
                          >
                            Copy
                          </Button>
                        </div>
                      </div>
                    ))}
                </div>
              </>
            )}
          </section>
        ) : null}

        {/* ── Two-Column Flagship Detail Layout ─────────────────────── */}
        <div className={styles.layout}>
          {/* ── MAIN COLUMN ─────────────────────────────────────────── */}
          <div className={styles.mainCol}>
            {/* Interactive Media Theater */}
            {activeMedia ? (
              <section id="game-media-theater" className={styles.section}>
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>
                    Media &amp; Trailers
                    <span className={styles.sectionCount}>
                      {activeMediaIdx + 1} / {mediaItems.length}
                    </span>
                  </h2>
                </div>

                <div className={styles.theater}>
                  <div className={styles.stage}>
                    {activeMedia.kind === 'video' && activeMedia.youtubeId ? (
                      playingVideoKey === activeMedia.key ? (
                        <iframe
                          className={styles.stageIframe}
                          title={`${data.name} — ${activeMedia.label}`}
                          src={`https://www.youtube-nocookie.com/embed/${encodeURIComponent(activeMedia.youtubeId)}?autoplay=1`}
                          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                          allowFullScreen
                        />
                      ) : (
                        <button
                          type="button"
                          className={styles.videoPosterBtn}
                          onClick={() => setPlayingVideoKey(activeMedia.key)}
                          aria-label={`Play ${activeMedia.label}`}
                        >
                          <img src={activeMedia.thumb} alt="" />
                          <span className={styles.videoPlayCircle} aria-hidden="true">
                            <svg width="26" height="26" viewBox="0 0 24 24" fill="currentColor">
                              <path d="M8 5v14l11-7z" />
                            </svg>
                          </span>
                          <span className={styles.videoCaption}>{activeMedia.label}</span>
                        </button>
                      )
                    ) : (
                      <>
                        <img
                          className={styles.stageImg}
                          src={activeMedia.url}
                          alt={`${data.name} — ${activeMedia.label}`}
                          onClick={openCurrentInLightbox}
                        />
                        <div className={styles.stageFooterBar}>
                          <span className={styles.stageChip}>{activeMedia.label}</span>
                          <button
                            type="button"
                            className={`${styles.stageChip} ${styles.stageZoomBtn}`}
                            onClick={openCurrentInLightbox}
                          >
                            Expand ⤢
                          </button>
                        </div>
                      </>
                    )}

                    {mediaItems.length > 1 && playingVideoKey !== activeMedia.key ? (
                      <>
                        <button
                          type="button"
                          className={`${styles.stageNav} ${styles.stagePrev}`}
                          aria-label="Previous media"
                          onClick={() => {
                            setPlayingVideoKey(null);
                            setActiveMediaIdx(
                              (prev) => (prev - 1 + mediaItems.length) % mediaItems.length,
                            );
                          }}
                        >
                          ‹
                        </button>
                        <button
                          type="button"
                          className={`${styles.stageNav} ${styles.stageNext}`}
                          aria-label="Next media"
                          onClick={() => {
                            setPlayingVideoKey(null);
                            setActiveMediaIdx((prev) => (prev + 1) % mediaItems.length);
                          }}
                        >
                          ›
                        </button>
                      </>
                    ) : null}
                  </div>

                  {mediaItems.length > 1 ? (
                    <div className={styles.filmstrip} role="tablist" aria-label="Media gallery">
                      {mediaItems.map((item, idx) => (
                        <button
                          key={item.key}
                          type="button"
                          role="tab"
                          aria-selected={idx === activeMediaIdx}
                          className={`${styles.thumbBtn} ${
                            idx === activeMediaIdx ? styles.thumbBtnActive : ''
                          }`}
                          onClick={() => {
                            setActiveMediaIdx(idx);
                            setPlayingVideoKey(null);
                          }}
                        >
                          <img src={item.thumb} alt="" loading="lazy" />
                          {item.kind === 'video' ? (
                            <span className={styles.thumbTag}>▶ Video</span>
                          ) : item.kind === 'artwork' ? (
                            <span className={styles.thumbTag}>Art</span>
                          ) : null}
                        </button>
                      ))}
                    </div>
                  ) : null}
                </div>
              </section>
            ) : null}

            {/* About & Storyline */}
            <section className={styles.section}>
              <h2 className={styles.sectionTitle}>About</h2>
              <div className={styles.editorialCard}>
                {data.summary ? (
                  <p className={styles.prose}>{data.summary}</p>
                ) : (
                  <p className={styles.prose}>
                    No overview available from IGDB for this title yet.
                  </p>
                )}

                {data.storyline ? (
                  <div className={styles.storylineBlock}>
                    <h3 className={styles.subHeading}>Storyline</h3>
                    <p className={styles.prose}>{data.storyline}</p>
                  </div>
                ) : null}

                {(data.keywords?.length ?? 0) > 0 ? (
                  <div className={styles.storylineBlock}>
                    <h3 className={styles.subHeading}>Tags &amp; Mechanics</h3>
                    <div className={styles.keywordWrap}>
                      {(data.keywords ?? []).map((kw) => (
                        <span key={kw} className={styles.keywordTag}>
                          {kw}
                        </span>
                      ))}
                    </div>
                  </div>
                ) : null}
              </div>
            </section>

            {/* Franchise / Series Collection Rail */}
            {(data.collection_games?.length ?? 0) > 1 ? (
              <section className={styles.section}>
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>
                    {data.collection_name || 'Series Collection'}
                    <span className={styles.sectionCount}>
                      {data.collection_games?.length} retro entries
                    </span>
                  </h2>
                  {primaryFranchise ? (
                    <Button
                      variant="ghost"
                      disabled={watchlistSeriesMut.isPending}
                      onClick={() => watchlistSeriesMut.mutate(primaryFranchise)}
                    >
                      + Watchlist series
                    </Button>
                  ) : null}
                </div>

                <div className={styles.posterRail}>
                  {(data.collection_games ?? []).map((entry) => {
                    const isCurrent = data.igdb_id != null && entry.igdb_id === data.igdb_id;
                    return (
                      <Link
                        key={entry.igdb_id}
                        to="/games/$system/$titleId"
                        params={{ system: entry.system, titleId: `igdb-${entry.igdb_id}` }}
                        className={`${styles.simCard} ${isCurrent ? styles.simCardCurrent : ''}`}
                      >
                        <div className={styles.simPoster}>
                          <CoverImg
                            src={entry.cover_url}
                            alt=""
                            loading="lazy"
                            fallback={
                              <span className={styles.coverPh} style={{ fontSize: 20 }}>
                                {initialsFor(entry.name)}
                              </span>
                            }
                          />
                          {isCurrent ? <span className={styles.simChipLeft}>Viewing</span> : null}
                          {entry.rating != null ? (
                            <span className={styles.simChip}>★ {Math.round(entry.rating)}</span>
                          ) : null}
                        </div>
                        <span className={styles.simTitle}>{entry.name}</span>
                        <span className={styles.simMeta}>
                          {[entry.system_label, yearOf(entry.release_date)]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                      </Link>
                    );
                  })}
                </div>
              </section>
            ) : null}

            {/* a multi-disc game is one game: its discs, each filed or still coming */}
            {(data.discs?.length ?? 0) > 1 ? (
              <section className={styles.section}>
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>
                    Discs
                    <span className={styles.sectionCount}>
                      {data.discs_owned ?? 0} of {data.disc_count ?? data.discs?.length} in the
                      library
                    </span>
                  </h2>
                </div>
                <div className={styles.tagsRow} aria-label="Discs">
                  {data.discs!.map((disc) => (
                    <Badge key={disc.game_id} tone={disc.owned ? 'success' : 'neutral'}>
                      Disc {disc.number} · {disc.owned ? 'In library' : 'Missing'}
                    </Badge>
                  ))}
                </div>
              </section>
            ) : null}

            {/* Verified DAT ROMs & Multi-Disc Inspector */}
            {data.roms.length > 0 ? (
              <section className={styles.section}>
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>
                    Verified DAT ROMs
                    <span className={styles.sectionCount}>
                      {data.roms_owned} / {data.roms_total} filed
                    </span>
                  </h2>
                </div>
                <div className={styles.listCard}>
                  {data.roms.map((rom) => (
                    <div key={rom.id} className={styles.listRow}>
                      <Badge tone={rom.owned ? 'success' : 'neutral'}>
                        {rom.owned ? 'Verified' : 'Missing'}
                      </Badge>
                      <div className={styles.rowMain}>
                        <div className={styles.rowTitle}>{rom.name}</div>
                        <div className={styles.rowSub}>
                          {rom.size ? <span>{formatBytes(rom.size)}</span> : null}
                          {rom.owned_file?.filename ? (
                            <span>Filed as {rom.owned_file.filename}</span>
                          ) : null}
                          {rom.sha1 ? (
                            <button
                              type="button"
                              className={styles.hashBtn}
                              title="Copy SHA-1"
                              onClick={() => {
                                copyText(rom.sha1 as string, 'SHA-1 copied');
                              }}
                            >
                              SHA1 {rom.sha1.slice(0, 12)}
                            </button>
                          ) : null}
                          {rom.crc32 ? (
                            <button
                              type="button"
                              className={styles.hashBtn}
                              title="Copy CRC32"
                              onClick={() => {
                                copyText(rom.crc32 as string, 'CRC32 copied');
                              }}
                            >
                              CRC {rom.crc32}
                            </button>
                          ) : null}
                        </div>
                      </div>
                      <div />
                    </div>
                  ))}
                </div>
              </section>
            ) : null}

            {/* where each field came from, and locks (#2780) */}
            {isAdmin && catalogId != null ? (
              <section className={styles.section}>
                <details className={styles.metaDetails}>
                  <summary>
                    <h2 className={styles.sectionTitle}>Metadata &amp; locks</h2>
                    <span className={styles.metaHint}>
                      Where each field came from, and which ones never change by themselves
                    </span>
                  </summary>
                  <MetadataFieldsPanel gameId={catalogId} />
                </details>
              </section>
            ) : null}

            {/* the game's own save, save states & backups */}
            {catalogId != null && savesQuery.data ? (
              <section className={styles.section}>
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>Saves &amp; Checkpoints</h2>
                  {savesQuery.data.sram ? (
                    <Button
                      variant="secondary"
                      disabled={backupMut.isPending}
                      onClick={() => backupMut.mutate()}
                    >
                      {backupMut.isPending ? 'Backing up…' : 'Back up save now'}
                    </Button>
                  ) : null}
                </div>

                <div className={styles.listCard}>
                  <div className={styles.listRow}>
                    <Badge tone={savesQuery.data.sram ? 'success' : 'neutral'}>In the game</Badge>
                    <div className={styles.rowMain}>
                      <div className={styles.rowTitle}>{saveName(savesQuery.data)}</div>
                      <div className={styles.rowSub}>
                        <span>{saveText(savesQuery.data)}</span>
                      </div>
                    </div>
                  </div>
                </div>

                {savesQuery.data.states.length > 0 ? (
                  <div className={styles.listCard}>
                    {savesQuery.data.states.map((st) => (
                      <div key={st.id} className={styles.listRow}>
                        <Badge tone={st.compatible ? 'success' : 'warning'}>
                          {st.kind === 'instant_resume'
                            ? 'Where you left off'
                            : st.kind === 'manual'
                              ? 'Save state'
                              : 'Checkpoint'}
                        </Badge>
                        <div className={styles.rowMain}>
                          <div className={styles.rowTitle}>{stateName(st)}</div>
                          <div className={styles.rowSub}>
                            <span>Core: {st.core_id}</span>
                            <span>{formatBytes(st.size)}</span>
                            <span>{stampText(st.created_at)}</span>
                          </div>
                        </div>
                        <Badge tone={st.compatible ? 'success' : 'danger'}>
                          {st.compatible ? 'Compatible' : 'Core changed'}
                        </Badge>
                      </div>
                    ))}
                  </div>
                ) : null}

                {savesQuery.data.backups.length === 0 ? (
                  savesQuery.data.sram ? (
                    <Notice tone="info">No backups of this game&apos;s save yet.</Notice>
                  ) : null
                ) : (
                  <div className={styles.listCard}>
                    {savesQuery.data.backups.map((b) => (
                      <div key={b.id} className={styles.listRow}>
                        <Badge tone="neutral">{b.reason}</Badge>
                        <div className={styles.rowMain}>
                          <div className={styles.rowTitle}>{stampText(b.created_at)}</div>
                          <div className={styles.rowSub}>
                            <span>{formatBytes(b.size)}</span>
                            {b.sha256 ? (
                              <span className={styles.mono}>{b.sha256.slice(0, 10)}</span>
                            ) : null}
                          </div>
                        </div>
                        <Button
                          variant="ghost"
                          disabled={restoreMut.isPending}
                          onClick={() => restoreMut.mutate(b.id)}
                        >
                          Restore
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            ) : null}

            {/* Similar Retro Games */}
            {data.similar_games.length > 0 ? (
              <section className={styles.section}>
                <div className={styles.sectionHead}>
                  <h2 className={styles.sectionTitle}>More Like This</h2>
                </div>
                <div className={styles.posterRail}>
                  {data.similar_games.map((sim) => (
                    <Link
                      key={sim.igdb_id}
                      to="/games/$system/$titleId"
                      params={{ system: sim.system, titleId: `igdb-${sim.igdb_id}` }}
                      className={styles.simCard}
                    >
                      <div className={styles.simPoster}>
                        <CoverImg
                          src={sim.cover_url}
                          alt=""
                          loading="lazy"
                          fallback={
                            <span className={styles.coverPh} style={{ fontSize: 20 }}>
                              {initialsFor(sim.name)}
                            </span>
                          }
                        />
                        {sim.rating != null ? (
                          <span className={styles.simChip}>★ {Math.round(sim.rating)}</span>
                        ) : null}
                      </div>
                      <span className={styles.simTitle}>{sim.name}</span>
                      <span className={styles.simMeta}>
                        {[sim.system_label, yearOf(sim.release_date)].filter(Boolean).join(' · ')}
                      </span>
                    </Link>
                  ))}
                </div>
              </section>
            ) : null}
          </div>

          {/* ── RIGHT SIDEBAR RAIL ──────────────────────────────────── */}
          <aside className={styles.sideCol} aria-label="Game specifications and readiness">
            {/* Ratings Breakdown Card */}
            {overallScore != null ? (
              <div className={styles.panel}>
                <div className={styles.panelHead}>
                  <h3 className={styles.panelTitle}>Ratings</h3>
                  {data.rating_count ? (
                    <span className={styles.sectionCount}>
                      {data.rating_count.toLocaleString()} ratings
                    </span>
                  ) : null}
                </div>
                <div className={styles.ratingPanelBody}>
                  <RatingGauge score={overallScore} />
                  <div className={styles.meterStack}>
                    {data.critic_rating != null ? (
                      <div className={styles.meterRow}>
                        <div className={styles.meterTop}>
                          <span>Critics</span>
                          <strong>{Math.round(data.critic_rating)} / 100</strong>
                        </div>
                        <div className={styles.meterTrack}>
                          <div
                            className={styles.meterFill}
                            style={{
                              width: `${Math.round(data.critic_rating)}%`,
                              background: scoreColor(data.critic_rating),
                            }}
                          />
                        </div>
                      </div>
                    ) : null}
                    {data.rating != null ? (
                      <div className={styles.meterRow}>
                        <div className={styles.meterTop}>
                          <span>Community</span>
                          <strong>{Math.round(data.rating)} / 100</strong>
                        </div>
                        <div className={styles.meterTrack}>
                          <div
                            className={styles.meterFill}
                            style={{
                              width: `${Math.round(data.rating)}%`,
                              background: scoreColor(data.rating),
                            }}
                          />
                        </div>
                      </div>
                    ) : null}
                  </div>
                </div>
              </div>
            ) : null}

            {/* Play & Hardware Readiness Card */}
            {cores.length > 0 || data.bios ? (
              <div className={styles.panel}>
                <div className={styles.panelHead}>
                  <h3 className={styles.panelTitle}>Play Readiness</h3>
                  {data.bios ? (
                    <Badge
                      tone={
                        data.bios.status === 'not_required' || data.bios.status === 'verified'
                          ? 'success'
                          : 'warning'
                      }
                    >
                      {data.bios.status === 'not_required'
                        ? 'No BIOS needed'
                        : data.bios.status === 'verified'
                          ? 'BIOS ready'
                          : 'BIOS missing'}
                    </Badge>
                  ) : null}
                </div>

                {cores.length > 0 ? (
                  <div className={styles.coreList}>
                    {cores.map((core) => {
                      const isInstalled =
                        core.status === 'installed' || core.status === 'update_available';
                      return (
                        <div key={core.core_id} className={styles.coreRow}>
                          <div className={styles.coreInfo}>
                            <span className={styles.coreName}>{core.display_name}</span>
                            <span className={styles.coreSub}>
                              {core.tier.toUpperCase()} · {core.license}
                            </span>
                          </div>
                          {isInstalled ? (
                            <Badge tone="success">Ready</Badge>
                          ) : (
                            <Button
                              variant="secondary"
                              disabled={
                                !core.arch_supported ||
                                (installCoreMut.isPending && installingCoreId === core.core_id)
                              }
                              onClick={() => installCoreMut.mutate(core.core_id)}
                            >
                              {installCoreMut.isPending && installingCoreId === core.core_id
                                ? 'Installing…'
                                : 'Install'}
                            </Button>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ) : null}

                {catalogId != null && cores.length > 0 ? (
                  <div className={styles.overrideBox}>
                    <span className={styles.subHeading}>Per-Game Play Overrides</span>
                    <div className={styles.overrideGrid}>
                      <label className={styles.fieldLabel}>
                        Core
                        <select
                          className={styles.fieldSelect}
                          value={data.play_override?.core_id || ''}
                          disabled={overrideMut.isPending}
                          onChange={(e) => overrideMut.mutate({ core_id: e.target.value || null })}
                        >
                          <option value="">
                            Default ({installedCores[0]?.core_id || cores[0]?.core_id})
                          </option>
                          {cores.map((c) => (
                            <option key={c.core_id} value={c.core_id}>
                              {c.display_name}
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className={styles.fieldLabel}>
                        Shader
                        <select
                          className={styles.fieldSelect}
                          value={data.play_override?.crt_shader || 'none'}
                          disabled={overrideMut.isPending}
                          onChange={(e) => overrideMut.mutate({ crt_shader: e.target.value })}
                        >
                          {CRT_SHADERS.map((sh) => (
                            <option key={sh.value} value={sh.value}>
                              {sh.label}
                            </option>
                          ))}
                        </select>
                      </label>
                    </div>
                    {isAdmin && installedCores.length > 0 ? (
                      <GameEmulator
                        gameId={catalogId}
                        coreId={data.play_override?.core_id || installedCores[0].core_id}
                        version={data.play_override?.core_version_hash ?? null}
                        settings={data.play_override?.core_settings ?? {}}
                      />
                    ) : null}
                  </div>
                ) : null}
              </div>
            ) : null}

            {/* Details & Specs Card */}
            <div className={styles.panel}>
              <h3 className={styles.panelTitle}>Details</h3>
              <div className={styles.factList}>
                <div className={styles.factRow}>
                  <span className={styles.factLabel}>Console</span>
                  <span className={styles.factValue}>
                    <Link
                      to="/games/$system"
                      params={{ system: data.system }}
                      className={styles.factLink}
                    >
                      {data.system_label}
                    </Link>
                  </span>
                </div>
                {data.release_date ? (
                  <div className={styles.factRow}>
                    <span className={styles.factLabel}>Released</span>
                    <span className={styles.factValue}>{data.release_date}</span>
                  </div>
                ) : null}
                {data.developer ? (
                  <div className={styles.factRow}>
                    <span className={styles.factLabel}>Developer</span>
                    <span className={styles.factValue}>
                      <Link
                        to="/games/company/$name"
                        params={{ name: data.developer }}
                        className={styles.factLink}
                      >
                        {data.developer}
                      </Link>
                      <button
                        type="button"
                        className={styles.inlineWatchBtn}
                        disabled={watchlistDeveloperMut.isPending}
                        onClick={() => watchlistDeveloperMut.mutate(data.developer as string)}
                        title={`Add ${data.developer} to your Watchlist`}
                      >
                        + Watchlist
                      </button>
                    </span>
                  </div>
                ) : null}
                {data.publisher ? (
                  <div className={styles.factRow}>
                    <span className={styles.factLabel}>Publisher</span>
                    <span className={styles.factValue}>
                      <Link
                        to="/games/company/$name"
                        params={{ name: data.publisher }}
                        className={styles.factLink}
                      >
                        {data.publisher}
                      </Link>
                    </span>
                  </div>
                ) : null}
                {data.franchises.length > 0 ? (
                  <div className={styles.factRow}>
                    <span className={styles.factLabel}>Series</span>
                    <span className={styles.factValue}>{data.franchises.join(', ')}</span>
                  </div>
                ) : null}
                {(data.perspectives?.length ?? 0) > 0 ? (
                  <div className={styles.factRow}>
                    <span className={styles.factLabel}>Perspective</span>
                    <span className={styles.factValue}>{(data.perspectives ?? []).join(', ')}</span>
                  </div>
                ) : null}
                {data.game_modes.length > 0 ? (
                  <div className={styles.factRow}>
                    <span className={styles.factLabel}>Modes</span>
                    <span className={styles.factValue}>{data.game_modes.join(', ')}</span>
                  </div>
                ) : null}
                {(data.engines?.length ?? 0) > 0 ? (
                  <div className={styles.factRow}>
                    <span className={styles.factLabel}>Engine</span>
                    <span className={styles.factValue}>{(data.engines ?? []).join(', ')}</span>
                  </div>
                ) : null}
                {playerParts.length > 0 ? (
                  <div className={styles.factRow}>
                    <span className={styles.factLabel}>Players</span>
                    <span className={styles.factValue}>{playerParts.join(' · ')}</span>
                  </div>
                ) : null}
                <div className={styles.factRow}>
                  <span className={styles.factLabel}>DAT catalog</span>
                  <span className={styles.factValue}>
                    {catalogId != null
                      ? ownedLabel({
                          owned: data.owned,
                          roms_owned: data.roms_owned,
                          roms_total: data.roms_total,
                        })
                      : `${data.dat_source === 'redump' ? 'Redump' : 'No-Intro'} (not loaded)`}
                  </span>
                </div>
                {(data.extensions?.length ?? 0) > 0 ? (
                  <div className={styles.factRow}>
                    <span className={styles.factLabel}>Formats</span>
                    <span className={styles.factValue}>
                      <span className={styles.mono}>{(data.extensions ?? []).join(' ')}</span>
                    </span>
                  </div>
                ) : null}
              </div>

              {(data.regional_releases?.length ?? 0) > 0 ? (
                <div className={styles.overrideBox}>
                  <span className={styles.subHeading}>Regional Releases</span>
                  <div className={styles.regionalList}>
                    {(data.regional_releases ?? []).map((rd) => (
                      <div key={`${rd.region}-${rd.date}`} className={styles.regionalItem}>
                        <span>{rd.region}</span>
                        <strong>{rd.date}</strong>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>

            {/* External Links */}
            {(data.websites?.length ?? 0) > 0 ? (
              <div className={styles.panel}>
                <h3 className={styles.panelTitle}>Links</h3>
                <div className={styles.linkChips}>
                  {(data.websites ?? []).map((site) => (
                    <a
                      key={site.url}
                      href={site.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={styles.extLink}
                    >
                      {site.label} ↗
                    </a>
                  ))}
                </div>
              </div>
            ) : null}
          </aside>
        </div>

        {/* ── Fullscreen Screenshot / Artwork Lightbox ──────────────── */}
        {lightboxIdx != null && imageOnlyItems[lightboxIdx] ? (
          <DialogFrame
            open
            onOpenChange={(open) => {
              if (!open) setLightboxIdx(null);
            }}
            aria-label={`Image ${lightboxIdx + 1} of ${data.name}`}
          >
            <DialogHeader title={`${data.name} (${lightboxIdx + 1} / ${imageOnlyItems.length})`} />
            <div style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
              <img
                className={styles.lightboxImg}
                src={imageOnlyItems[lightboxIdx].url}
                alt={data.name}
              />
              {imageOnlyItems.length > 1 ? (
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <Button
                    variant="secondary"
                    onClick={() =>
                      setLightboxIdx((prev) =>
                        prev == null
                          ? 0
                          : (prev - 1 + imageOnlyItems.length) % imageOnlyItems.length,
                      )
                    }
                  >
                    ← Previous
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() =>
                      setLightboxIdx((prev) =>
                        prev == null ? 0 : (prev + 1) % imageOnlyItems.length,
                      )
                    }
                  >
                    Next →
                  </Button>
                </div>
              ) : null}
            </div>
          </DialogFrame>
        ) : null}
        <GameGetModal target={getModalTarget} onClose={() => setGetModalTarget(null)} />
      </div>
    </PageFrame>
  );
}
