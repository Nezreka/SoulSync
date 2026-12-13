/**
 * Dedicated Game Title Page (/games/$system/$titleId).
 *
 * Mirrors SoulSync's Movie/TV & Artist detail pages:
 *   - Full-bleed cinematic hero billboard with backdrop art & elevated 3:4 cover
 *   - Console switcher pills for multi-platform retro releases
 *   - Primary CTAs: Play / Wishlist & Grab / Search Files (Prowlarr & Soulseek) /
 *     Follow on Watchlist / Re-enrich
 *   - Overview & Storyline + structured metadata facts card
 *   - Interactive Screenshots gallery with click-to-zoom lightbox
 *   - Inline Release Search panel (Prowlarr Torrent/Usenet & Soulseek)
 *   - Verified DAT ROMs & SRAM Saves sections when in the local catalog
 *   - Similar Retro Games shelf linking directly to their own title pages
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useState } from 'react';

import { DialogFrame, DialogHeader } from '@/components/dialog';
import { Button } from '@/components/form/form';
import { PageFrame } from '@/components/page-header';
import { Badge, Notice, Skeleton } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import type { GamesFileSearchCandidate } from '../-games.types';

import {
  addGameToWishlist,
  backupGameSave,
  enrichGame,
  fetchGameSaves,
  fetchGameTitleDetail,
  grabGameFile,
  removeGamesWishlistItem,
  restoreGameBackup,
  searchGamesFiles,
  searchGamesWishlistItem,
  startGameSession,
  wishlistGameTitle,
} from '../-games.api';
import { formatBytes, initialsFor, ownedLabel, ownedState } from '../-games.format';
import { ConsoleLogo } from './console-logos';
import styles from './game-title.module.css';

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

export function GameTitlePage({ system, titleId }: { system: string; titleId: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [lightboxIdx, setLightboxIdx] = useState<number | null>(null);
  const [trailerId, setTrailerId] = useState<string | null>(null);
  const [filesOpen, setFilesOpen] = useState(false);
  const [sourceFilter, setSourceFilter] = useState<'all' | 'torrent' | 'usenet' | 'soulseek'>(
    'all',
  );
  const [grabbingRef, setGrabbingRef] = useState<string | null>(null);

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
    mutationFn: () => startGameSession({ game_id: catalogId as number, client_kind: 'desktop' }),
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
            ? res.search.reason || 'Wishlisted — not found yet.'
            : 'Added to Games Wishlist.',
        'success',
      );
    },
    onError: () => window.showToast?.('Could not add game to wishlist.', 'error'),
  });

  const removeWishMut = useMutation({
    mutationFn: (wishlistId: number) => removeGamesWishlistItem(wishlistId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('Removed from Games Wishlist.', 'info');
    },
  });

  const searchWishMut = useMutation({
    mutationFn: (wishlistId: number) => searchGamesWishlistItem(wishlistId),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.outcome === 'grabbed'
          ? 'Queued download.'
          : res.reason || `Search finished as ${res.outcome}.`,
        res.outcome === 'grabbed' ? 'success' : 'info',
      );
    },
  });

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
      if (res.mode === 'watchlist') {
        window.showToast?.(
          'Added to Games Watchlist — will auto-wishlist once this console DAT matches.',
          'success',
        );
      } else {
        window.showToast?.(
          res.search?.outcome === 'grabbed'
            ? 'Wishlisted and queued download.'
            : 'Added to Games Wishlist.',
          'success',
        );
      }
    },
    onError: () => window.showToast?.('Could not wishlist this title.', 'error'),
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
          ? 'Enrichment updated.'
          : `Enrichment finished as ${outcome.state}.`,
        outcome.state === 'failed' ? 'error' : 'success',
      );
    },
  });

  const backupMut = useMutation({
    mutationFn: () => backupGameSave(catalogId as number),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'saves', catalogId] });
      window.showToast?.('SRAM save backed up.', 'success');
    },
  });

  const restoreMut = useMutation({
    mutationFn: (backupId: number) => restoreGameBackup(backupId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'saves', catalogId] });
      window.showToast?.('SRAM backup restored.', 'success');
    },
  });

  const filesMut = useMutation({
    mutationFn: () =>
      searchGamesFiles({
        query: data?.name || '',
        system: data?.system && data.system !== 'retro' ? data.system : 'snes',
      }),
  });

  if (detail.isPending) {
    return (
      <PageFrame id="games-title-page">
        <div className={styles.page}>
          <Skeleton style={{ height: 320, borderRadius: 16 }} />
          <Skeleton style={{ height: 180, borderRadius: 14 }} />
        </div>
      </PageFrame>
    );
  }

  if (!data) {
    return (
      <PageFrame id="games-title-page">
        <div className={styles.page}>
          <div className={styles.backBar}>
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
            Could not find that title. Try returning to <Link to="/games/search">Games Search</Link>{' '}
            or <Link to="/games/library">Games Library</Link>.
          </Notice>
        </div>
      </PageFrame>
    );
  }

  const coverUrl = resolveMediaUrl(data.boxart_url || data.cover_url);
  const backdropUrl = resolveMediaUrl(data.backdrop_url || data.boxart_url || data.cover_url);
  const state =
    catalogId != null
      ? ownedState({ owned: data.owned, roms_owned: data.roms_owned, roms_total: data.roms_total })
      : null;

  const year = yearOf(data.release_date);
  const score = data.total_rating ?? data.rating ?? data.critic_rating;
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

  // Merge local cached screenshots + IGDB screenshots
  const galleryShots: Array<{ url: string; thumb: string }> = [];
  const seenShot = new Set<string>();
  for (const art of data.art) {
    if (art.kind === 'boxart' || !art.url) continue;
    const resolved = resolveMediaUrl(art.url);
    if (resolved && !seenShot.has(resolved)) {
      seenShot.add(resolved);
      galleryShots.push({ url: resolved, thumb: resolved });
    }
  }
  for (const shot of data.screenshots) {
    const full = resolveMediaUrl(shot.url);
    const thumb = resolveMediaUrl(shot.thumb_url || shot.url);
    if (full && thumb && !seenShot.has(full)) {
      seenShot.add(full);
      galleryShots.push({ url: full, thumb });
    }
  }

  const fileCandidates: GamesFileSearchCandidate[] = filesMut.data?.candidates ?? [];

  const handleOpenFilesSearch = () => {
    setFilesOpen(true);
    if (!filesMut.data && !filesMut.isPending) {
      filesMut.mutate();
    }
  };

  return (
    <PageFrame id="games-title-page">
      <div className={styles.page}>
        <div className={styles.backBar}>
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
          <div style={{ display: 'flex', gap: 8 }}>
            <Link className={styles.backBtn} to="/games/search">
              Search
            </Link>
            <Link className={styles.backBtn} to="/games/library">
              Library
            </Link>
          </div>
        </div>

        {/* Cinematic Billboard Hero */}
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
            <div className={styles.cover}>
              {coverUrl ? (
                <img src={coverUrl} alt={data.name} />
              ) : (
                <div className={styles.coverPh} aria-hidden="true">
                  <span>{initialsFor(data.name)}</span>
                </div>
              )}
            </div>

            <div className={styles.heroBody}>
              <div className={styles.eyebrow}>
                <Link
                  to="/games/$system"
                  params={{ system: data.system }}
                  className={styles.sysPill}
                  style={{ gap: 6, textDecoration: 'none' }}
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
                    })}
                  </Badge>
                ) : (
                  <Badge tone="neutral">IGDB Catalog</Badge>
                )}
                {data.wishlisted ? <Badge tone="warning">Wishlisted</Badge> : null}
                {data.age_rating ? <Badge tone="neutral">{data.age_rating}</Badge> : null}
                {data.region ? <Badge tone="neutral">{data.region}</Badge> : null}
                {data.revision ? <Badge tone="neutral">{data.revision}</Badge> : null}
              </div>

              <h1 className={styles.title}>{data.name}</h1>

              <div className={styles.metaRibbon}>
                {year ? <span>{year}</span> : null}
                {data.developer ? <span>{data.developer}</span> : null}
                {data.publisher && data.publisher !== data.developer ? (
                  <span>Published by {data.publisher}</span>
                ) : null}
                {score != null ? (
                  <span className={styles.scorePill} title="IGDB rating">
                    ★ {Math.round(score)}
                    {data.rating_count ? ` (${data.rating_count})` : ''}
                  </span>
                ) : null}
                {playerParts.length > 0 ? <span>{playerParts.join(' · ')}</span> : null}
              </div>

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
                    {playMut.isPending ? 'Starting…' : '▶ Play'}
                  </Button>
                ) : null}

                {catalogId != null && state !== 'owned' ? (
                  data.wishlisted && data.wishlist_id != null ? (
                    <>
                      <Button
                        variant="primary"
                        disabled={searchWishMut.isPending}
                        onClick={() => searchWishMut.mutate(data.wishlist_id as number)}
                      >
                        {searchWishMut.isPending ? 'Searching…' : 'Search & Grab'}
                      </Button>
                      <Button
                        variant="secondary"
                        disabled={removeWishMut.isPending}
                        onClick={() => removeWishMut.mutate(data.wishlist_id as number)}
                      >
                        Remove from wishlist
                      </Button>
                    </>
                  ) : (
                    <>
                      <Button
                        variant="primary"
                        disabled={addWishMut.isPending}
                        onClick={() => addWishMut.mutate(true)}
                      >
                        {addWishMut.isPending ? 'Adding…' : '+ Wishlist & Grab'}
                      </Button>
                      <Button
                        variant="secondary"
                        disabled={addWishMut.isPending}
                        onClick={() => addWishMut.mutate(false)}
                      >
                        Add to wishlist
                      </Button>
                    </>
                  )
                ) : null}

                <Button
                  variant={catalogId == null ? 'primary' : 'secondary'}
                  disabled={filesMut.isPending}
                  onClick={handleOpenFilesSearch}
                >
                  {filesMut.isPending ? 'Searching releases…' : 'Search & Grab Files'}
                </Button>

                {catalogId == null ? (
                  <Button
                    variant="secondary"
                    disabled={wishlistIgdbMut.isPending}
                    onClick={() => wishlistIgdbMut.mutate(false)}
                  >
                    {wishlistIgdbMut.isPending ? 'Adding…' : '+ Wishlist / Follow'}
                  </Button>
                ) : (
                  <Button
                    variant="ghost"
                    disabled={enrichMut.isPending}
                    onClick={() => enrichMut.mutate()}
                  >
                    {enrichMut.isPending ? 'Enriching…' : 'Re-enrich'}
                  </Button>
                )}

                {data.videos.length > 0 ? (
                  <Button variant="ghost" onClick={() => setTrailerId(data.videos[0].youtube_id)}>
                    ▶ Watch trailer
                  </Button>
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
                      {s.label}
                    </Link>
                  ))}
                </div>
              ) : null}
            </div>
          </div>
        </section>

        {/* Inline Prowlarr + Soulseek Release Search */}
        {filesOpen ? (
          <section className={styles.section}>
            <div className={styles.sectionHead}>
              <h2 className={styles.sectionTitle}>
                Available releases · Prowlarr &amp; Soulseek ({data.system_label})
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
              <Skeleton style={{ height: 140, borderRadius: 12 }} />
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
                            {!cand.accepted && cand.reject_reason ? (
                              <span>Rejected: {cand.reject_reason}</span>
                            ) : null}
                          </div>
                        </div>
                        <div style={{ display: 'flex', gap: 6 }}>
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
                              void navigator.clipboard?.writeText(cand.release_title);
                              window.showToast?.('Release title copied', 'success');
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

        {/* Overview & Details */}
        <section className={styles.overviewGrid}>
          <div className={styles.section}>
            <h2 className={styles.sectionTitle}>Overview</h2>
            {data.summary ? (
              <p className={styles.prose}>{data.summary}</p>
            ) : (
              <p className={styles.prose}>No overview available from IGDB for this title yet.</p>
            )}
            {data.storyline ? (
              <>
                <h3 className={styles.sectionTitle} style={{ fontSize: 14.5, marginTop: 8 }}>
                  Storyline
                </h3>
                <p className={styles.prose}>{data.storyline}</p>
              </>
            ) : null}
          </div>

          <aside className={styles.factsCard} aria-label="Game details">
            <div className={styles.factRow}>
              <span className={styles.factLabel}>Console</span>
              <span className={styles.factValue}>{data.system_label}</span>
            </div>
            {data.release_date ? (
              <div className={styles.factRow}>
                <span className={styles.factLabel}>Release date</span>
                <span className={styles.factValue}>{data.release_date}</span>
              </div>
            ) : null}
            {data.developer ? (
              <div className={styles.factRow}>
                <span className={styles.factLabel}>Developer</span>
                <span className={styles.factValue}>{data.developer}</span>
              </div>
            ) : null}
            {data.publisher ? (
              <div className={styles.factRow}>
                <span className={styles.factLabel}>Publisher</span>
                <span className={styles.factValue}>{data.publisher}</span>
              </div>
            ) : null}
            {data.franchises.length > 0 ? (
              <div className={styles.factRow}>
                <span className={styles.factLabel}>Series</span>
                <span className={styles.factValue}>{data.franchises.join(', ')}</span>
              </div>
            ) : null}
            {data.game_modes.length > 0 ? (
              <div className={styles.factRow}>
                <span className={styles.factLabel}>Modes</span>
                <span className={styles.factValue}>{data.game_modes.join(', ')}</span>
              </div>
            ) : null}
            {playerParts.length > 0 ? (
              <div className={styles.factRow}>
                <span className={styles.factLabel}>Players</span>
                <span className={styles.factValue}>{playerParts.join(' · ')}</span>
              </div>
            ) : null}
            {data.critic_rating != null ? (
              <div className={styles.factRow}>
                <span className={styles.factLabel}>Critic score</span>
                <span className={styles.factValue}>{Math.round(data.critic_rating)} / 100</span>
              </div>
            ) : null}
            <div className={styles.factRow}>
              <span className={styles.factLabel}>DAT status</span>
              <span className={styles.factValue}>
                {catalogId != null
                  ? ownedLabel({
                      owned: data.owned,
                      roms_owned: data.roms_owned,
                      roms_total: data.roms_total,
                    })
                  : 'Not in loaded DAT catalog'}
              </span>
            </div>
          </aside>
        </section>

        {/* Screenshots & Media */}
        {galleryShots.length > 0 ? (
          <section className={styles.section}>
            <h2 className={styles.sectionTitle}>Screenshots &amp; Media</h2>
            <div className={styles.shotGrid}>
              {galleryShots.map((shot, idx) => (
                <button
                  key={shot.url}
                  type="button"
                  className={styles.shotBtn}
                  onClick={() => setLightboxIdx(idx)}
                  aria-label={`View screenshot ${idx + 1} of ${data.name}`}
                >
                  <img src={shot.thumb} alt="" loading="lazy" />
                </button>
              ))}
            </div>
          </section>
        ) : null}

        {/* Verified ROMs (catalog games) */}
        {data.roms.length > 0 ? (
          <section className={styles.section}>
            <h2 className={styles.sectionTitle}>
              Catalog ROMs ({data.roms_owned} of {data.roms_total} verified)
            </h2>
            <div className={styles.listCard}>
              {data.roms.map((rom) => (
                <div key={rom.id} className={styles.listRow}>
                  <Badge tone={rom.owned ? 'success' : 'neutral'}>
                    {rom.owned ? 'Owned' : 'Missing'}
                  </Badge>
                  <div className={styles.rowMain}>
                    <div className={styles.rowTitle}>{rom.name}</div>
                    <div className={styles.rowSub}>
                      {rom.size ? <span>{formatBytes(rom.size)}</span> : null}
                      {rom.owned_file?.filename ? (
                        <span>Filed as {rom.owned_file.filename}</span>
                      ) : null}
                      {rom.sha1 ? (
                        <span className={styles.mono}>SHA1 {rom.sha1.slice(0, 12)}</span>
                      ) : null}
                    </div>
                  </div>
                  <div />
                </div>
              ))}
            </div>
          </section>
        ) : null}

        {/* SRAM Saves & Backups */}
        {catalogId != null && savesQuery.data ? (
          <section className={styles.section}>
            <div className={styles.sectionHead}>
              <h2 className={styles.sectionTitle}>SRAM Saves &amp; Backups</h2>
              <Button
                variant="secondary"
                disabled={backupMut.isPending}
                onClick={() => backupMut.mutate()}
              >
                {backupMut.isPending ? 'Backing up…' : 'Back up save now'}
              </Button>
            </div>
            {savesQuery.data.backups.length === 0 ? (
              <Notice tone="info">No SRAM backups recorded for this game yet.</Notice>
            ) : (
              <div className={styles.listCard}>
                {savesQuery.data.backups.map((b) => (
                  <div key={b.id} className={styles.listRow}>
                    <Badge tone="neutral">{b.reason}</Badge>
                    <div className={styles.rowMain}>
                      <div className={styles.rowTitle}>{b.created_at}</div>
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
            <h2 className={styles.sectionTitle}>Similar Retro Games</h2>
            <div className={styles.similarGrid}>
              {data.similar_games.map((sim) => (
                <Link
                  key={sim.igdb_id}
                  to="/games/$system/$titleId"
                  params={{ system: sim.system, titleId: `igdb-${sim.igdb_id}` }}
                  className={styles.simCard}
                >
                  <div className={styles.simPoster}>
                    {sim.cover_url ? (
                      <img src={sim.cover_url} alt="" loading="lazy" />
                    ) : (
                      <span className={styles.coverPh} style={{ fontSize: 20 }}>
                        {initialsFor(sim.name)}
                      </span>
                    )}
                  </div>
                  <span className={styles.simTitle}>{sim.name}</span>
                  <span className={styles.simMeta}>
                    {[
                      sim.system_label,
                      yearOf(sim.release_date),
                      sim.rating != null ? `★ ${Math.round(sim.rating)}` : null,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                </Link>
              ))}
            </div>
          </section>
        ) : null}

        {/* Screenshot Lightbox with Prev/Next */}
        {lightboxIdx != null && galleryShots[lightboxIdx] ? (
          <DialogFrame
            open
            onOpenChange={(open) => {
              if (!open) setLightboxIdx(null);
            }}
            aria-label={`Screenshot ${lightboxIdx + 1} of ${data.name}`}
          >
            <DialogHeader title={`${data.name} (${lightboxIdx + 1} / ${galleryShots.length})`} />
            <div style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
              <img
                className={styles.lightboxImg}
                src={galleryShots[lightboxIdx].url}
                alt={data.name}
              />
              {galleryShots.length > 1 ? (
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <Button
                    variant="secondary"
                    onClick={() =>
                      setLightboxIdx((prev) =>
                        prev == null ? 0 : (prev - 1 + galleryShots.length) % galleryShots.length,
                      )
                    }
                  >
                    ← Previous
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() =>
                      setLightboxIdx((prev) =>
                        prev == null ? 0 : (prev + 1) % galleryShots.length,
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

        {/* Trailer Modal */}
        {trailerId ? (
          <DialogFrame
            open
            onOpenChange={(open) => {
              if (!open) setTrailerId(null);
            }}
            aria-label={`Trailer for ${data.name}`}
          >
            <DialogHeader title={`${data.name} — Trailer`} />
            <div style={{ padding: 16 }}>
              <div style={{ position: 'relative', paddingBottom: '56.25%', height: 0 }}>
                <iframe
                  title={`${data.name} trailer`}
                  src={`https://www.youtube-nocookie.com/embed/${encodeURIComponent(trailerId)}?autoplay=1`}
                  style={{
                    position: 'absolute',
                    inset: 0,
                    width: '100%',
                    height: '100%',
                    border: 0,
                    borderRadius: 10,
                  }}
                  allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                  allowFullScreen
                />
              </div>
            </div>
          </DialogFrame>
        ) : null}
      </div>
    </PageFrame>
  );
}
