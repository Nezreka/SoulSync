/**
 * One game's page: box art and screenshots, the IGDB metadata
 * (developer, release, genres, player counts incl. co-op), the rom
 * list with each rom's owned status, and the enrichment state with a
 * re-enrich action.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';
import { useMyPermissions } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';

import {
  addGameToWishlist,
  backupGameSave,
  enrichGame,
  fetchGameDetail,
  fetchGameSaves,
  gameGetMessage,
  removeGamesWishlistItem,
  restoreGameBackup,
  searchGamesWishlistItem,
  startGameSession,
  wishlistGameTitle,
} from '../-games.api';
import {
  formatBytes,
  initialsFor,
  ownedLabel,
  ownedState,
  parseGenres,
  playersLabel,
} from '../-games.format';
import { GameAddons } from './addons';
import { CoverImg } from './cover-img';
import styles from './games.module.css';

export function GameDetailPage({ gameId }: { gameId: number }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const detail = useQuery({
    queryKey: ['games', 'detail', gameId],
    queryFn: () => fetchGameDetail(gameId),
    // an owned game nothing has looked up yet is being looked up now (opening
    // the page asks): check back for a minute so its art shows without a refresh
    refetchInterval: (q) =>
      q.state.data?.owned &&
      (q.state.data.enrichment_state || 'pending') === 'pending' &&
      q.state.dataUpdateCount < 15
        ? 4000
        : false,
  });
  const savesQuery = useQuery({
    queryKey: ['games', 'saves', gameId],
    queryFn: () => fetchGameSaves(gameId),
    retry: false,
  });
  const data = detail.data;

  const playMut = useMutation({
    mutationFn: () => startGameSession({ game_id: gameId, client_kind: 'desktop' }),
    onSuccess: (res) => {
      if (res.toast) window.showToast?.(res.toast, 'info');
      void navigate({ to: '/games/play/$sessionId', params: { sessionId: res.session.id } });
    },
    onError: (err) => {
      const msg = err instanceof Error ? err.message : 'Could not launch game.';
      window.showToast?.(msg, 'error');
      if (msg.toLowerCase().includes('settings')) {
        void navigate({ to: '/games/settings' });
      }
    },
  });

  const backupMut = useMutation({
    mutationFn: () => backupGameSave(gameId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'saves', gameId] });
      window.showToast?.('SRAM save backed up.', 'success');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });

  const restoreMut = useMutation({
    mutationFn: (backupId: number) => restoreGameBackup(backupId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'saves', gameId] });
      window.showToast?.('SRAM backup restored.', 'success');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });

  const enrich = useMutation({
    mutationFn: () => enrichGame(gameId),
    onSuccess: (outcome) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        outcome.state === 'enriched'
          ? 'Enrichment updated.'
          : `Enrichment finished as ${outcome.state}.`,
        outcome.state === 'failed' ? 'error' : 'success',
      );
    },
    onError: () => {
      window.showToast?.('Enrichment could not run.', 'error');
    },
  });

  const { isAdmin } = useMyPermissions();
  const addWish = useMutation({
    // a member's goes by title: games.get decides (add, or a request)
    mutationFn: async (searchNow: boolean) =>
      isAdmin || !data
        ? {
            ...(await addGameToWishlist({ game_id: gameId, search_now: searchNow })),
            byTitle: null,
          }
        : {
            search: null,
            byTitle: await wishlistGameTitle({
              name: data.name,
              system: data.system,
              igdb_id: data.metadata?.igdb_id ?? null,
              search_now: searchNow,
            }),
          },
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      if (res.byTitle) {
        const msg = gameGetMessage(res.byTitle, data?.name ?? 'this game');
        window.showToast?.(msg.text, msg.tone);
      } else if (res.search?.outcome === 'grabbed') {
        window.showToast?.('Wishlisted and queued download.', 'success');
      } else if (res.search?.outcome === 'not_found') {
        window.showToast?.(res.search.reason || 'Wishlisted — not found yet.', 'info');
      } else {
        window.showToast?.('Added to games wishlist.', 'success');
      }
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not add game to wishlist.',
        'error',
      );
    },
  });

  const removeWish = useMutation({
    mutationFn: (wishlistId: number) => removeGamesWishlistItem(wishlistId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('Removed from games wishlist.', 'success');
    },
    onError: () => {
      window.showToast?.('Could not remove from wishlist.', 'error');
    },
  });

  const searchWish = useMutation({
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
    onError: () => {
      window.showToast?.('Search could not run.', 'error');
    },
  });

  if (detail.isPending) {
    return (
      <PageFrame>
        <Skeleton style={{ height: 320, borderRadius: 14 }} />
      </PageFrame>
    );
  }

  if (!data) {
    return (
      <PageFrame>
        <PageHeader title="Game not found" />
        <p className={styles.empty}>
          That game is not in the catalog. <Link to="/games/library">Back to the library</Link>
        </p>
      </PageFrame>
    );
  }

  const state = ownedState(data);
  const metadata = data.metadata;
  const genres = parseGenres(metadata?.genres);
  const players = playersLabel(metadata);
  const shots = data.art.filter((entry) => entry.kind !== 'boxart' && entry.url);

  return (
    <PageFrame>
      <Link className={styles.recentMeta} to="/games/library">
        ← Library
      </Link>
      <div className={styles.page}>
        <div className={styles.detailHead}>
          <div className={styles.detailArt}>
            <CoverImg
              src={data.boxart_url ? appURL(data.boxart_url) : null}
              alt=""
              fallback={<div className={styles.cardPlaceholder}>{initialsFor(data.name)}</div>}
            />
          </div>
          <div className={styles.detailMain}>
            <PageHeader
              title={data.name}
              subtitle={`${data.system.toUpperCase()}${data.region ? ` · ${data.region}` : ''}${data.revision ? ` · ${data.revision}` : ''}`}
              actions={
                <div className={styles.actionRow}>
                  <Badge
                    tone={
                      state === 'owned' ? 'success' : state === 'partial' ? 'warning' : 'neutral'
                    }
                  >
                    {ownedLabel(data)}
                  </Badge>
                  {state === 'owned' || state === 'partial' ? (
                    <button
                      className={styles.button}
                      type="button"
                      disabled={playMut.isPending}
                      onClick={() => playMut.mutate()}
                    >
                      {playMut.isPending ? 'Launching…' : 'Play'}
                    </button>
                  ) : null}
                  {data.upgrade_reason === 'iso_to_chd' ? (
                    <Badge tone="warning">CHD upgrade available</Badge>
                  ) : data.upgrade_reason === 'loose_to_verified' ? (
                    <Badge tone="warning">Verified dump upgrade</Badge>
                  ) : null}
                  {data.wishlisted && data.wishlist_id ? (
                    <>
                      <button
                        className={styles.button}
                        type="button"
                        disabled={searchWish.isPending}
                        onClick={() => searchWish.mutate(data.wishlist_id as number)}
                      >
                        {searchWish.isPending ? 'Searching…' : 'Search now'}
                      </button>
                      <button
                        className={styles.buttonPlain}
                        type="button"
                        disabled={removeWish.isPending}
                        onClick={() => removeWish.mutate(data.wishlist_id as number)}
                      >
                        Wishlisted
                      </button>
                    </>
                  ) : state !== 'owned' || data.upgrade_reason ? (
                    <button
                      className={styles.button}
                      type="button"
                      disabled={addWish.isPending}
                      onClick={() => addWish.mutate(false)}
                    >
                      {addWish.isPending
                        ? 'Adding…'
                        : data.upgrade_reason
                          ? 'Wishlist upgrade'
                          : 'Add to wishlist'}
                    </button>
                  ) : null}
                </div>
              }
            />
            {metadata?.summary ? <p className={styles.summary}>{metadata.summary}</p> : null}
            <p className={styles.facts}>
              {metadata?.developer ? (
                <span>
                  Developer <b>{metadata.developer}</b>
                </span>
              ) : null}
              {metadata?.publisher ? (
                <span>
                  Publisher <b>{metadata.publisher}</b>
                </span>
              ) : null}
              {metadata?.release_date ? (
                <span>
                  Released <b>{metadata.release_date}</b>
                </span>
              ) : null}
              {players ? (
                <span>
                  Players <b>{players}</b>
                </span>
              ) : null}
              {metadata?.rating ? (
                <span>
                  IGDB rating <b>{metadata.rating.toFixed(0)}</b>
                </span>
              ) : null}
            </p>
            {genres.length ? (
              <div className={styles.chips}>
                {genres.map((genre) => (
                  <span key={genre} className={styles.chip}>
                    {genre}
                  </span>
                ))}
              </div>
            ) : null}
            <p className={styles.facts}>
              <span>
                Enrichment <b>{metadata ? metadata.enrichment_state : data.enrichment_state}</b>
              </span>
              {metadata?.enrichment_error ? <span>{metadata.enrichment_error}</span> : null}
              <button
                className={styles.buttonPlain}
                type="button"
                disabled={enrich.isPending}
                onClick={() => enrich.mutate()}
              >
                {enrich.isPending ? 'Enriching…' : 'Re-enrich'}
              </button>
            </p>
          </div>
        </div>

        <GameAddons key={gameId} gameId={gameId} system={data.system} title={data.name} />
        {shots.length ? (
          <>
            <h2 className={styles.sectionTitle}>Screenshots</h2>
            <div className={styles.shots}>
              {shots.map((entry) => (
                <img key={entry.id} src={appURL(entry.url as string)} alt="" loading="lazy" />
              ))}
            </div>
          </>
        ) : null}

        <h2 className={styles.sectionTitle}>Roms</h2>
        <table className={styles.romTable}>
          <thead>
            <tr>
              <th scope="col">Rom</th>
              <th scope="col">Size</th>
              <th scope="col">Status</th>
              <th scope="col">Filed as</th>
            </tr>
          </thead>
          <tbody>
            {data.roms.map((rom) => (
              <tr key={rom.id}>
                <td>{rom.name}</td>
                <td>{formatBytes(rom.size)}</td>
                <td>
                  <Badge tone={rom.owned ? 'success' : 'neutral'}>
                    {rom.owned ? 'Owned' : 'Missing'}
                  </Badge>
                </td>
                <td className={styles.recentMeta}>{rom.owned_file?.filename ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>

        {savesQuery.data ? (
          <>
            <h2 className={styles.sectionTitle}>Saves &amp; states</h2>
            <section className={styles.fieldGroup}>
              <p className={styles.fieldGroupSub}>{savesQuery.data.note}</p>
              <div className={styles.actionRow}>
                <span className={styles.recentMeta}>
                  Battery save (SRAM):{' '}
                  {savesQuery.data.sram
                    ? `${formatBytes(savesQuery.data.sram.size)} · updated ${savesQuery.data.sram.updated_at}`
                    : 'None yet'}
                </span>
                {savesQuery.data.sram ? (
                  <button
                    className={styles.buttonPlain}
                    type="button"
                    onClick={() => backupMut.mutate()}
                  >
                    Back up SRAM
                  </button>
                ) : null}
              </div>
              {savesQuery.data.states.length > 0 ? (
                <ul className={styles.recentList}>
                  {savesQuery.data.states.map((st) => (
                    <li key={st.id} className={styles.recentRow}>
                      <span>
                        {st.label || `${st.kind} slot ${st.slot}`} · {st.core_id}
                      </span>
                      <Badge tone={st.compatible ? 'success' : 'warning'}>
                        {st.compatible ? 'Compatible' : 'Core updated (SRAM fallback)'}
                      </Badge>
                    </li>
                  ))}
                </ul>
              ) : null}
              {savesQuery.data.backups.length > 0 ? (
                <ul className={styles.recentList}>
                  {savesQuery.data.backups.map((b) => (
                    <li key={b.id} className={styles.recentRow}>
                      <span className={styles.recentMeta}>
                        Backup ({b.reason}) · {formatBytes(b.size)} · {b.created_at}
                      </span>
                      <button
                        className={styles.buttonPlain}
                        type="button"
                        onClick={() => restoreMut.mutate(b.id)}
                      >
                        Restore
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
            </section>
          </>
        ) : null}
      </div>
    </PageFrame>
  );
}
