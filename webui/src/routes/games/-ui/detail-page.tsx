/**
 * One game's page: box art and screenshots, the IGDB metadata
 * (developer, release, genres, player counts incl. co-op), the rom
 * list with each rom's owned status, and the enrichment state with a
 * re-enrich action.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import { enrichGame, fetchGameDetail } from '../-games.api';
import {
  formatBytes,
  initialsFor,
  ownedLabel,
  ownedState,
  parseGenres,
  playersLabel,
} from '../-games.format';
import styles from './games.module.css';

export function GameDetailPage({ gameId }: { gameId: number }) {
  const queryClient = useQueryClient();
  const detail = useQuery({
    queryKey: ['games', 'detail', gameId],
    queryFn: () => fetchGameDetail(gameId),
  });
  const data = detail.data;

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
            {data.boxart_url ? (
              <img src={appURL(data.boxart_url)} alt="" />
            ) : (
              <div className={styles.cardPlaceholder}>{initialsFor(data.name)}</div>
            )}
          </div>
          <div className={styles.detailMain}>
            <PageHeader
              title={data.name}
              subtitle={`${data.system.toUpperCase()}${data.region ? ` · ${data.region}` : ''}${data.revision ? ` · ${data.revision}` : ''}`}
              actions={
                <Badge
                  tone={state === 'owned' ? 'success' : state === 'partial' ? 'warning' : 'neutral'}
                >
                  {ownedLabel(data)}
                </Badge>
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
      </div>
    </PageFrame>
  );
}
