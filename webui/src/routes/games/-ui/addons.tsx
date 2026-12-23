import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

import type { GamesFileSearchResponse } from '../-games.types';

import { grabGameFile } from '../-games.api';
import { formatBytes } from '../-games.format';
import styles from './games.module.css';

type Addons = {
  can_manage: boolean;
  title_id: string | null;
  update_version: string | null;
  dlc_count: number;
  items: {
    id: number;
    name: string;
    kind: 'update' | 'dlc';
    version: string;
    installed: boolean;
    size: number;
    error: string | null;
  }[];
};

export function GameAddons({
  gameId,
  system,
  title,
}: {
  gameId: number;
  system: string;
  title: string;
}) {
  const client = useQueryClient();
  const url = `games/${gameId}/addons`;
  const queryKey = ['games', 'addons', gameId];
  const query = useQuery({
    queryKey,
    enabled: system === 'ps3' || system === 'xbox360',
    queryFn: () => readJson<Addons>(apiClient.get(url)),
  });
  const change = useMutation({
    mutationFn: ({ id, remove }: { id: number; remove: boolean }) =>
      remove
        ? readJson(apiClient.delete(`${url}/${id}`, { timeout: 320_000 }))
        : readJson(apiClient.post(`${url}/install`, { json: { addon_id: id }, timeout: 320_000 })),
    onSettled: () => client.invalidateQueries({ queryKey }),
  });
  const search = useMutation({
    mutationFn: () =>
      readJson<GamesFileSearchResponse>(apiClient.post(`${url}/search`, { timeout: 60_000 })),
  });
  const grab = useMutation({
    mutationFn: (ref: string) => grabGameFile({ ref_key: ref, system, title, game_id: gameId }),
  });
  if (system === 'xbox') return <p className={styles.facts}>Xbox games don’t use updates here.</p>;
  if (system !== 'ps3' && system !== 'xbox360') return null;
  const data = query.data;
  const matches = search.data?.candidates.filter((c) => c.accepted) ?? [];
  const error = query.error ?? change.error ?? search.error ?? grab.error;
  return (
    <section aria-label="Updates and DLC">
      <h2 className={styles.sectionTitle}>Updates &amp; DLC</h2>
      {error ? <p role="alert">{error.message}</p> : null}
      {query.isPending ? <p>Checking packages…</p> : null}
      {data ? (
        <>
          <p className={styles.facts}>
            <span>
              {data.update_version
                ? `Installed update v${data.update_version}`
                : 'No update installed'}
            </span>
            <span>{data.dlc_count} DLC</span>
            <span>{data.title_id ?? 'Scan the base game to identify its title ID.'}</span>
            {data.can_manage && data.title_id ? (
              <button
                type="button"
                className={styles.buttonPlain}
                disabled={search.isPending}
                onClick={() => search.mutate()}
              >
                {search.isPending ? 'Searching…' : 'Find updates / DLC'}
              </button>
            ) : null}
          </p>
          {data.items.map((a) => (
            <div key={a.id}>
              <p className={styles.facts}>
                <b>
                  {a.kind === 'update' ? 'Update' : 'DLC'} · {a.name} · v{a.version}
                </b>
                <span>{formatBytes(a.size)}</span>
                <span>{a.installed ? 'Installed' : 'In library'}</span>
                {data.can_manage ? (
                  <button
                    className={styles.buttonPlain}
                    type="button"
                    disabled={change.isPending}
                    onClick={() => change.mutate({ id: a.id, remove: a.installed })}
                  >
                    {a.installed ? 'Remove' : 'Install'}
                  </button>
                ) : null}
              </p>
              {a.error ? <p role="alert">{a.error}</p> : null}
            </div>
          ))}
          {data.items.length ? (
            <p className={styles.facts}>
              Changes apply to all profiles on the next launch. Removing a package keeps the library
              file.
            </p>
          ) : null}
          {search.isSuccess && !matches.length ? (
            <p>{search.data.errors?.join(' ') || 'No matching add-ons found.'}</p>
          ) : null}
          {matches.map((c) => (
            <p key={c.ref_key} className={styles.facts}>
              <span>
                {c.release_title} · {formatBytes(c.size_bytes)}
              </span>
              <button
                type="button"
                className={styles.buttonPlain}
                disabled={grab.isPending}
                onClick={() => grab.mutate(c.ref_key)}
              >
                Download
              </button>
            </p>
          ))}
          {grab.data ? <p role="status">{grab.data.reason}</p> : null}
        </>
      ) : null}
    </section>
  );
}
