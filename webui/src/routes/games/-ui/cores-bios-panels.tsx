/**
 * Emulator Cores Manager (§12 — yt-dlp pattern, zero bundled cores) and
 * BIOS Hash Checklist (§9 — checklist-only by hash, never downloads BIOS).
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { Badge } from '@/components/primitives';

import { fetchGamesBios, fetchGamesCores, installGamesCore, removeGamesCore } from '../-games.api';
import styles from './games.module.css';

function biosTone(status: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (status === 'verified') return 'success';
  if (status === 'not_required') return 'neutral';
  if (status === 'present_but_wrong') return 'danger';
  return 'warning';
}

export function GamesCoresAndBiosPanels() {
  const queryClient = useQueryClient();
  const coresQuery = useQuery({
    queryKey: ['games', 'cores'],
    queryFn: fetchGamesCores,
    retry: false,
  });
  const biosQuery = useQuery({
    queryKey: ['games', 'bios'],
    queryFn: fetchGamesBios,
    retry: false,
  });

  const installMut = useMutation({
    mutationFn: (coreId: string) => installGamesCore(coreId),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'cores'] });
      window.showToast?.(`Installed ${res.core.display_name}.`, 'success');
    },
    onError: (err) => {
      window.showToast?.(err instanceof Error ? err.message : 'Core download failed.', 'error');
    },
  });

  const removeMut = useMutation({
    mutationFn: (coreId: string) => removeGamesCore(coreId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'cores'] });
      window.showToast?.('Core removed.', 'info');
    },
  });

  const cores = coresQuery.data?.cores ?? [];
  const bios = biosQuery.data;

  return (
    <div className={styles.page}>
      {cores.length > 0 ? (
        <section className={styles.fieldGroup}>
          <h3 className={styles.fieldGroupTitle}>Emulator cores</h3>
          <p className={styles.fieldGroupSub}>
            SoulSync bundles zero emulator cores. Click Download to fetch any core from the libretro
            buildbot into your persistent cores volume; updating a core retires old save states
            cleanly while keeping battery saves (SRAM) intact.
          </p>
          <ul className={styles.wishlistList}>
            {cores.map((core) => (
              <li key={core.core_id} className={styles.wishlistRow}>
                <div className={styles.wishlistBody}>
                  <div className={styles.wishlistTitleRow}>
                    <span className={styles.recentGame}>{core.display_name}</span>
                    <Badge
                      tone={
                        core.status === 'installed'
                          ? 'success'
                          : core.status === 'update_available'
                            ? 'warning'
                            : 'neutral'
                      }
                    >
                      {core.status === 'installed'
                        ? 'Installed'
                        : core.status === 'update_available'
                          ? 'Update available'
                          : 'Missing'}
                    </Badge>
                    <Badge tone="neutral">{core.tier.toUpperCase()}</Badge>
                    <Badge tone={core.osi_approved ? 'neutral' : 'warning'}>{core.license}</Badge>
                  </div>
                  <p className={styles.wishlistMeta}>
                    Systems: {core.systems.map((s) => s.toUpperCase()).join(', ')}
                    {core.arch_floor !== 'any' ? ` · Requires ${core.arch_floor}` : ''}
                    {core.supports_run_ahead ? ' · Run-Ahead supported' : ''}
                    {core.version_hash ? ` · sha256 ${core.version_hash.slice(0, 12)}` : ''}
                  </p>
                  {core.notes ? <p className={styles.wishlistResult}>{core.notes}</p> : null}
                </div>
                <div className={styles.wishlistActions}>
                  <button
                    className={styles.button}
                    type="button"
                    disabled={!core.arch_supported || installMut.isPending}
                    onClick={() => installMut.mutate(core.core_id)}
                  >
                    {core.status === 'missing' ? 'Download' : 'Update'}
                  </button>
                  {core.status !== 'missing' ? (
                    <button
                      className={styles.buttonPlain}
                      type="button"
                      disabled={removeMut.isPending}
                      onClick={() => removeMut.mutate(core.core_id)}
                    >
                      Remove
                    </button>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {bios ? (
        <section className={styles.fieldGroup}>
          <div className={styles.wishlistTitleRow}>
            <h3 className={styles.fieldGroupTitle}>BIOS checklist</h3>
            <Badge tone={bios.folder_reachable ? 'success' : 'warning'}>
              {bios.folder_reachable
                ? 'BIOS folder reachable'
                : bios.configured
                  ? 'BIOS folder unreachable'
                  : 'BIOS folder not configured'}
            </Badge>
          </div>
          <p className={styles.fieldGroupSub}>
            SoulSync never downloads or links to BIOS files. Place your own self-dumped BIOS files
            under one subfolder per system (BIOS/PSX, BIOS/PS2, …); SoulSync verifies each file by
            hash and stages verified copies for cores.
          </p>
          <ul className={styles.wishlistList}>
            {bios.systems
              .filter((s) => s.files.length > 0)
              .map((sys) => (
                <li key={sys.system} className={styles.wishlistRow}>
                  <div className={styles.wishlistBody}>
                    <div className={styles.wishlistTitleRow}>
                      <span className={styles.recentGame}>{sys.system_name}</span>
                      <Badge tone={biosTone(sys.status)}>{sys.status}</Badge>
                      {sys.subfolder ? (
                        <span className={styles.recentMeta}>BIOS/{sys.subfolder}</span>
                      ) : null}
                    </div>
                    {sys.files.map((f) => (
                      <p key={f.filename} className={styles.wishlistMeta}>
                        <b>{f.filename}</b> ({f.required ? 'required' : 'optional'}) — {f.status} ·
                        expected MD5 <code>{f.expected_md5}</code>
                      </p>
                    ))}
                  </div>
                </li>
              ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
