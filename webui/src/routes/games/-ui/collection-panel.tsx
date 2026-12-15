/**
 * Use a collection where it sits (#2738 #2739 #2740 #2742).
 *
 * A Batocera / RomM / EmulationStation collection: detect which console each
 * platform folder is (change or skip any, the choice is kept for later),
 * sync the DAT catalogs for those consoles (or all of them), then index it
 * in place. Indexing records each verified game where it already is,
 * read-only: SoulSync never writes, renames, moves or deletes anything in it.
 */
import { useState } from 'react';

import { Button } from '@/components/form/form';
import { Badge, Notice } from '@/components/primitives';

import {
  type GamesDatSyncJob,
  type GamesIndexResult,
  type GamesPlatformFolder,
  type GamesScanJob,
  detectGamesPlatforms,
  indexGamesInPlace,
  saveGamesSettings,
  syncGamesDats,
} from '../-games.api';
import styles from './games-import.module.css';

const CONSOLES = [
  'nes',
  'snes',
  'n64',
  'gb',
  'gbc',
  'gba',
  'nds',
  'sms',
  'genesis',
  'gg',
  'pce',
  'atari2600',
  'psx',
  'ps2',
  'gc',
  'dc',
  'saturn',
  'segacd',
  'psp',
];

const STATE_LABEL: Record<GamesPlatformFolder['state'], string> = {
  mapped: 'Mapped',
  ambiguous: 'Pick one',
  unsupported: 'Not supported',
  unknown: 'Unknown',
  skipped: 'Skipped',
};

export function CollectionPanel({
  defaultRoot,
  savedMap,
}: {
  defaultRoot: string;
  savedMap: Record<string, string>;
}) {
  const [root, setRoot] = useState(defaultRoot);
  const [folders, setFolders] = useState<GamesPlatformFolder[] | null>(null);
  const [map, setMap] = useState<Record<string, string>>(savedMap);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<'detect' | 'sync' | 'index' | null>(null);
  const [sync, setSync] = useState<GamesDatSyncJob | null>(null);
  const [indexJob, setIndexJob] = useState<GamesScanJob | null>(null);
  const [indexed, setIndexed] = useState<GamesIndexResult | null>(null);
  const [abort, setAbort] = useState<AbortController | null>(null);

  const run = async (what: typeof busy, fn: () => Promise<void>) => {
    setBusy(what);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'That didn’t work.');
    } finally {
      setBusy(null);
    }
  };

  const detect = () =>
    run('detect', async () => {
      const res = await detectGamesPlatforms(root.trim());
      setFolders(res.folders);
    });

  const choose = (folder: string, code: string) => {
    const next = { ...map, [folder]: code };
    setMap(next);
    setFolders(
      (prev) =>
        prev?.map((f) =>
          f.folder === folder
            ? { ...f, system: code || null, chosen: true, state: code ? 'mapped' : 'skipped' }
            : f,
        ) ?? prev,
    );
    void saveGamesSettings({ platform_folder_map: next });
  };

  const mapped = [...new Set((folders ?? []).map((f) => f.system).filter(Boolean))] as string[];

  return (
    <section className={styles.stack} aria-label="Use a collection in place">
      <h2 style={{ margin: 0, fontSize: 16 }}>Use a collection where it sits</h2>
      <p style={{ margin: 0, fontSize: 13, color: 'var(--text-3)' }}>
        For a Batocera, RomM or EmulationStation collection kept by other apps. SoulSync records
        each verified game where it already is and plays it from there. It only reads: nothing in
        the collection is ever written, renamed, moved or deleted, so a read-only mount is fine.
      </p>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <input
          className={styles.input}
          style={{ flex: '1 1 320px' }}
          value={root}
          onChange={(e) => setRoot(e.target.value)}
          placeholder="/roms or /batocera (the folder holding snes, psx, …)"
          aria-label="Collection folder"
        />
        <Button
          type="button"
          variant="secondary"
          disabled={!root.trim() || busy !== null}
          onClick={detect}
        >
          {busy === 'detect' ? 'Looking…' : 'Detect consoles'}
        </Button>
        <Button
          type="button"
          variant="secondary"
          disabled={busy !== null}
          onClick={() => run('sync', async () => void (await syncGamesDats('all', setSync)))}
        >
          Sync all catalogs
        </Button>
      </div>

      {error ? <Notice tone="danger">{error}</Notice> : null}

      {folders ? (
        <div className={styles.stack}>
          {folders.length === 0 ? (
            <Notice tone="info">No platform folders found there.</Notice>
          ) : (
            <table style={{ width: '100%', fontSize: 13, borderCollapse: 'collapse' }}>
              <thead>
                <tr style={{ textAlign: 'left', color: 'var(--text-3)' }}>
                  <th>Folder</th>
                  <th>Console</th>
                  <th>State</th>
                </tr>
              </thead>
              <tbody>
                {folders.map((f) => (
                  <tr key={f.folder}>
                    <td>
                      <code>{f.folder}</code>
                    </td>
                    <td>
                      <select
                        value={f.system ?? ''}
                        onChange={(e) => choose(f.folder, e.target.value)}
                        aria-label={`Console for ${f.folder}`}
                      >
                        <option value="">Skip this folder</option>
                        {(f.options.length > 1 ? f.options : CONSOLES).map((c) => (
                          <option key={c} value={c}>
                            {c.toUpperCase()}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <Badge
                        tone={
                          f.state === 'mapped'
                            ? 'success'
                            : f.state === 'ambiguous'
                              ? 'warning'
                              : 'neutral'
                        }
                      >
                        {f.chosen && f.state === 'mapped' ? 'Your choice' : STATE_LABEL[f.state]}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <Button
              type="button"
              variant="secondary"
              disabled={busy !== null || mapped.length === 0}
              onClick={() => run('sync', async () => void (await syncGamesDats(mapped, setSync)))}
            >
              {busy === 'sync' ? 'Syncing catalogs…' : `Sync catalogs for these (${mapped.length})`}
            </Button>
            <Button
              type="button"
              variant="primary"
              disabled={busy !== null || mapped.length === 0}
              onClick={() =>
                run('index', async () => {
                  const ctl = new AbortController();
                  setAbort(ctl);
                  setIndexed(null);
                  try {
                    setIndexed(
                      await indexGamesInPlace(root.trim(), {
                        onProgress: setIndexJob,
                        signal: ctl.signal,
                      }),
                    );
                  } finally {
                    setAbort(null);
                    setIndexJob(null);
                  }
                })
              }
            >
              {busy === 'index' ? 'Indexing…' : 'Index in place'}
            </Button>
            {abort ? (
              <Button type="button" variant="secondary" onClick={() => abort.abort()}>
                Cancel
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}

      {indexJob ? (
        <Notice tone="info">
          {indexJob.phase}
          {indexJob.total ? `: ${indexJob.processed} of ${indexJob.total} files` : ''} ·{' '}
          {Math.round(indexJob.elapsed_s)}s
        </Notice>
      ) : null}

      {sync ? (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
          {sync.systems.map((s) => (
            <Badge
              key={s.system}
              tone={s.status === 'done' ? 'success' : s.status === 'failed' ? 'danger' : 'neutral'}
            >
              {s.system.toUpperCase()}{' '}
              {s.status === 'done'
                ? `${(s.games ?? 0).toLocaleString()} titles`
                : s.status === 'failed'
                  ? `failed: ${s.error}`
                  : s.status === 'syncing'
                    ? 'syncing…'
                    : 'waiting'}
            </Badge>
          ))}
          {sync.status === 'done' && sync.systems.some((s) => s.status === 'failed') ? (
            <Button
              type="button"
              variant="secondary"
              disabled={busy !== null}
              onClick={() =>
                run(
                  'sync',
                  async () =>
                    void (await syncGamesDats(
                      sync.systems.filter((s) => s.status === 'failed').map((s) => s.system),
                      setSync,
                    )),
                )
              }
            >
              Retry failed
            </Button>
          ) : null}
        </div>
      ) : null}

      {indexed ? (
        <Notice tone="success">
          Indexed {indexed.indexed.toLocaleString()} game file(s) in place
          {indexed.forgotten ? `, forgot ${indexed.forgotten} that are gone` : ''}.{' '}
          {indexed.systems
            .map(
              (s) =>
                `${s.folder}: ${s.indexed}${s.unverified ? ` (${s.unverified} not verified)` : ''}${s.error ? ` (${s.error})` : ''}`,
            )
            .join(' · ')}
        </Notice>
      ) : null}
    </section>
  );
}
