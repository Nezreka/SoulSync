/**
 * Emulator Cores Manager (§12 — yt-dlp pattern, zero bundled cores) and
 * Best-in-Class BIOS Verification Manager (§9 — checklist-only by hash,
 * never downloads or links to BIOS files; supports recursive folder scan,
 * drag-and-drop upload of user's own dumps, and unrecognized-file diagnostics).
 */

import type { CSSProperties } from 'react';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';

import { Button } from '@/components/form/form';
import { Badge, Notice } from '@/components/primitives';

import type { GamesBiosUploadResult } from '../-games.types';

import {
  fetchGamesBios,
  fetchGamesChdmanStatus,
  fetchGamesCores,
  installGamesChdman,
  installGamesCore,
  organizeGamesBios,
  removeGamesCore,
  uploadGamesBiosFiles,
} from '../-games.api';
import { formatBytes } from '../-games.format';
import { CONSOLE_BRAND_RGB, ConsoleWordmark } from './console-logos';
import { CoreManagerDialog } from './core-manager';
import styles from './cores-bios.module.css';

function biosTone(status: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (status === 'verified') return 'success';
  if (status === 'not_required') return 'neutral';
  if (status === 'present_but_wrong') return 'danger';
  return 'warning';
}

function biosLabel(status: string): string {
  switch (status) {
    case 'verified':
      return 'Verified';
    case 'not_required':
      return 'Optional';
    case 'present_but_wrong':
      return 'Wrong hash';
    case 'folder_unreachable':
      return 'Folder unset';
    default:
      return 'Missing';
  }
}

export function GamesCoresAndBiosPanels() {
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [installingId, setInstallingId] = useState<string | null>(null);
  const [coreFilter, setCoreFilter] = useState<'all' | 'installed' | 'missing'>('all');
  const [managing, setManaging] = useState<string | null>(null);
  const [lastUpload, setLastUpload] = useState<GamesBiosUploadResult | null>(null);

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
  const chdmanQuery = useQuery({
    queryKey: ['games', 'chdman'],
    queryFn: fetchGamesChdmanStatus,
    retry: false,
  });

  const chdmanInstallMut = useMutation({
    mutationFn: installGamesChdman,
    onSuccess: (res) => {
      queryClient.setQueryData(['games', 'chdman'], res);
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.version ? `Installed chdman ${res.version}.` : 'Installed chdman.',
        'success',
      );
    },
    onError: (err) => {
      window.showToast?.(err instanceof Error ? err.message : 'Could not install chdman.', 'error');
    },
  });

  const installMut = useMutation({
    mutationFn: (coreId: string) => {
      setInstallingId(coreId);
      return installGamesCore(coreId);
    },
    onSuccess: (res) => {
      setInstallingId(null);
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(`Installed ${res.core.display_name}.`, 'success');
    },
    onError: (err) => {
      setInstallingId(null);
      window.showToast?.(err instanceof Error ? err.message : 'Core download failed.', 'error');
    },
  });

  const removeMut = useMutation({
    mutationFn: (coreId: string) => removeGamesCore(coreId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('Core removed.', 'info');
    },
  });

  const uploadMut = useMutation({
    mutationFn: (files: File[]) => uploadGamesBiosFiles(files),
    onSuccess: (res) => {
      setLastUpload(res);
      queryClient.setQueryData(['games', 'bios'], res.checklist);
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      if (res.accepted.length > 0) {
        window.showToast?.(
          `Verified and filed ${res.accepted.length} BIOS file${res.accepted.length === 1 ? '' : 's'}.`,
          'success',
        );
      } else {
        window.showToast?.('No uploaded files matched a supported console BIOS hash.', 'warning');
      }
    },
    onError: (err) => {
      window.showToast?.(err instanceof Error ? err.message : 'BIOS upload failed.', 'error');
    },
  });

  const organizeMut = useMutation({
    mutationFn: organizeGamesBios,
    onSuccess: (res) => {
      queryClient.setQueryData(['games', 'bios'], res.checklist);
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.count > 0
          ? `Organized ${res.count} verified BIOS file${res.count === 1 ? '' : 's'} into system subfolders.`
          : 'All verified BIOS files are already organized.',
        'success',
      );
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Could not organize BIOS folder.',
        'error',
      );
    },
  });

  const handleFilesSelected = (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    uploadMut.mutate(Array.from(fileList));
  };

  const cores = coresQuery.data?.cores ?? [];
  const bios = biosQuery.data;
  const biosSystems = (bios?.systems ?? []).filter((s) => s.files.length > 0);
  const readyCount = biosSystems.filter((s) => s.ready).length;
  const unrecognized = bios?.unrecognized_files ?? [];

  const chdman = chdmanQuery.data;

  return (
    <div className={styles.stack}>
      {/* ── Disc Verification & Compression (chdman) ──────────────────── */}
      {chdman ? (
        <section className={styles.section} id="chdman-tools">
          <div className={styles.sectionHead}>
            <div className={styles.headLeft}>
              <h3 className={styles.title}>Disc Tools (chdman)</h3>
              <Badge tone={chdman.installed ? 'success' : 'warning'}>
                {chdman.installed ? 'Ready' : 'Not installed'}
              </Badge>
              {chdman.installed && chdman.version ? (
                <Badge tone="neutral">v{chdman.version}</Badge>
              ) : null}
              {chdman.installed && chdman.source ? (
                <Badge tone="neutral">
                  {chdman.source === 'managed' ? 'SoulSync managed' : 'System PATH'}
                </Badge>
              ) : null}
            </div>
            <div className={styles.headActions}>
              {!chdman.installed && chdman.can_install ? (
                <Button
                  variant="primary"
                  disabled={chdmanInstallMut.isPending}
                  onClick={() => chdmanInstallMut.mutate()}
                >
                  {chdmanInstallMut.isPending ? 'Downloading chdman…' : 'Download chdman'}
                </Button>
              ) : null}
              <Button
                variant="secondary"
                disabled={chdmanQuery.isFetching}
                onClick={() => void chdmanQuery.refetch()}
              >
                {chdmanQuery.isFetching ? 'Checking…' : 'Recheck'}
              </Button>
            </div>
          </div>

          <p className={styles.sub}>
            Required to verify compressed <code>.chd</code> disc images (PlayStation, PS2,
            Dreamcast, Saturn, Sega CD, PSP) against Redump DATs and to convert loose ISO/BIN discs
            into lossless CHD. Docker installs include <code>chdman</code> automatically; bare-metal
            Windows installs can download it on demand into <code>config/tools/</code>.
          </p>

          {!chdman.installed && !chdman.can_install && chdman.install_hint ? (
            <Notice tone="info">
              Install on {chdman.platform}: <code>{chdman.install_hint}</code>
            </Notice>
          ) : null}
          {chdmanInstallMut.isError ? (
            <Notice tone="danger">
              {chdmanInstallMut.error instanceof Error
                ? chdmanInstallMut.error.message
                : 'Could not download chdman.'}
            </Notice>
          ) : null}
        </section>
      ) : null}

      {/* ── BIOS Verification Manager ─────────────────────────────────── */}
      {bios ? (
        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <div className={styles.headLeft}>
              <h3 className={styles.title}>BIOS Verification</h3>
              <Badge tone={bios.folder_reachable ? 'success' : 'warning'}>
                {bios.folder_reachable
                  ? 'BIOS folder reachable'
                  : bios.configured
                    ? 'BIOS folder unreachable'
                    : 'BIOS folder not configured'}
              </Badge>
              <Badge tone={readyCount === biosSystems.length ? 'success' : 'neutral'}>
                {readyCount} / {biosSystems.length} ready
              </Badge>
            </div>
            <div className={styles.headActions}>
              {bios.needs_organize ? (
                <Button
                  variant="secondary"
                  disabled={organizeMut.isPending}
                  onClick={() => organizeMut.mutate()}
                >
                  {organizeMut.isPending ? 'Organizing…' : 'Organize into subfolders'}
                </Button>
              ) : null}
              <Button
                variant="secondary"
                disabled={biosQuery.isFetching}
                onClick={() => void biosQuery.refetch()}
              >
                {biosQuery.isFetching ? 'Scanning…' : 'Rescan BIOS folder'}
              </Button>
            </div>
          </div>

          <p className={styles.sub}>
            SoulSync never downloads or links to BIOS files. Drop your own self-dumped BIOS files
            anywhere in your BIOS folder (root, per-system subfolder, or <code>.zip</code>) — or
            upload them directly below. SoulSync matches by MD5 hash and authentic PS1/PS2 ROM
            header automatically.
          </p>
          <p className={styles.sub}>
            PS3 uses <code>PS3UPDAT.PUP</code>. Xbox uses <code>mcpx_1.0.bin</code> (512 bytes) and{' '}
            <code>Complex_4627v1.03.bin</code> (256 KiB or 1 MiB). Place an optional
            <code> xbox_hdd.qcow2</code> directly in the BIOS folder before first launch. These
            files are checked by name, size and applicable headers, without hash authentication.
            Xbox 360 needs no BIOS.
          </p>

          {/* Drag-and-drop / File Picker Upload Zone */}
          <div
            className={`${styles.dropzone} ${dragging ? styles.dropzoneActive : ''} ${
              !bios.configured ? styles.dropzoneDisabled : ''
            }`}
            role="button"
            tabIndex={bios.configured ? 0 : -1}
            aria-label="Upload your own BIOS files"
            onClick={() => {
              if (bios.configured) fileInputRef.current?.click();
            }}
            onKeyDown={(e) => {
              if (!bios.configured) return;
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            onDragOver={(e) => {
              if (!bios.configured) return;
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              if (!bios.configured) return;
              handleFilesSelected(e.dataTransfer.files);
            }}
          >
            <input
              ref={fileInputRef}
              className={styles.dropInput}
              type="file"
              multiple
              accept=".bin,.rom,.pce,.zip"
              onChange={(e) => {
                handleFilesSelected(e.target.files);
                e.target.value = '';
              }}
            />
            <span className={styles.dropTitle}>
              {uploadMut.isPending
                ? 'Verifying uploaded BIOS files…'
                : bios.configured
                  ? 'Drop your BIOS files or .zip here — or click to browse'
                  : 'Set your BIOS folder in Settings → Library → Folders → Games first'}
            </span>
            <span className={styles.dropHint}>
              Verified dumps are saved automatically into the right subfolder under their canonical
              core filename. Unrecognized or corrupt files are rejected with their actual MD5.
            </span>
          </div>

          {lastUpload ? (
            <div className={styles.uploadReport}>
              {lastUpload.accepted.map((a) => (
                <div key={`${a.saved_as}-${a.md5}`} className={styles.reportRow}>
                  <span>
                    <Badge tone="success">Verified</Badge> <strong>{a.uploaded_name}</strong> →{' '}
                    <code>{a.saved_as}</code> ({a.note})
                  </span>
                  <span className={styles.mono}>MD5 {a.md5}</span>
                </div>
              ))}
              {lastUpload.rejected.map((r, i) => (
                <div key={`${r.filename}-${i}`} className={styles.reportRow}>
                  <span>
                    <Badge tone="danger">Rejected</Badge> <strong>{r.filename}</strong> — {r.reason}
                  </span>
                  {r.md5 ? <span className={styles.mono}>MD5 {r.md5}</span> : null}
                </div>
              ))}
            </div>
          ) : null}

          <div className={styles.biosGrid}>
            {biosSystems.map((sys) => {
              const rgb = CONSOLE_BRAND_RGB[sys.system] ?? '139, 92, 246';
              return (
                <div
                  key={sys.system}
                  className={`${styles.biosCard} ${
                    sys.ready
                      ? styles.biosCardReady
                      : sys.status === 'present_but_wrong'
                        ? styles.biosCardWrong
                        : ''
                  }`}
                  style={{ '--console-rgb': rgb } as CSSProperties}
                >
                  <div className={styles.cardBanner}>
                    <ConsoleWordmark code={sys.system} className={styles.brandLogo} />
                    <div className={styles.bannerRight}>
                      <Badge tone={biosTone(sys.status)}>{biosLabel(sys.status)}</Badge>
                    </div>
                  </div>

                  <div className={styles.cardBody}>
                    <div className={styles.biosMetaBar}>
                      <span className={styles.biosName}>{sys.system_name}</span>
                      {sys.subfolder ? (
                        <span className={styles.biosSubfolder}>BIOS/{sys.subfolder}</span>
                      ) : null}
                    </div>

                    <div className={styles.biosFileList}>
                      {sys.files.map((f) => (
                        <div key={f.filename} className={styles.biosFile}>
                          <div className={styles.biosFileTop}>
                            <span className={styles.biosFileName}>
                              {f.filename} {!f.required ? '(optional)' : ''}
                            </span>
                            <Badge tone={biosTone(f.status)}>{biosLabel(f.status)}</Badge>
                          </div>
                          <span className={styles.biosFileDesc}>{f.description}</span>

                          {f.status === 'verified' && f.matched_location ? (
                            <span className={styles.biosFileMatch}>
                              Matched <code>{f.matched_location}</code>
                              {f.matched_by === 'rom_signature'
                                ? ' (authentic retail ROM verified)'
                                : f.matched_by === 'firmware_header'
                                  ? ' (a real DS firmware dump: each console has its own)'
                                  : ' (MD5 verified)'}
                            </span>
                          ) : f.status === 'present_but_wrong' && f.actual_md5 ? (
                            <span className={styles.biosFileMatch}>
                              Found <code>{f.matched_location}</code> with MD5{' '}
                              <code>{f.actual_md5}</code> (did not match)
                            </span>
                          ) : null}

                          <div className={styles.hashRow}>
                            <button
                              type="button"
                              className={styles.hashBtn}
                              title="Copy expected MD5"
                              onClick={() => {
                                void navigator.clipboard?.writeText(f.expected_md5);
                                window.showToast?.('Expected MD5 copied', 'success');
                              }}
                            >
                              MD5 {f.expected_md5}
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {unrecognized.length > 0 ? (
            <div className={styles.diagBox}>
              <h4 className={styles.diagTitle}>
                Unrecognized files found in your BIOS folder ({unrecognized.length})
              </h4>
              <div className={styles.diagList}>
                {unrecognized.map((u) => (
                  <div key={`${u.location}-${u.md5}`} className={styles.diagRow}>
                    <span>
                      <strong>{u.location}</strong> ({formatBytes(u.size)})
                    </span>
                    <span className={styles.mono}>MD5 {u.md5}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : bios.configured && !bios.folder_reachable ? (
            <Notice tone="warning">
              The configured BIOS folder does not exist on disk yet. Create it or upload your first
              BIOS file above to initialize it.
            </Notice>
          ) : null}
        </section>
      ) : null}

      {/* ── Emulator Cores Manager ────────────────────────────────────── */}
      {cores.length > 0 ? (
        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <div className={styles.headLeft}>
              <h3 className={styles.title}>Emulator Cores</h3>
              <Badge tone={cores.some((c) => c.status !== 'missing') ? 'success' : 'neutral'}>
                {cores.filter((c) => c.status !== 'missing').length} / {cores.length} installed
              </Badge>
            </div>
            <div className={styles.filterRow} role="group" aria-label="Filter emulator cores">
              {(
                [
                  ['all', `All (${cores.length})`],
                  [
                    'installed',
                    `Installed (${cores.filter((c) => c.status !== 'missing').length})`,
                  ],
                  ['missing', `Available (${cores.filter((c) => c.status === 'missing').length})`],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  className={styles.filterPill}
                  aria-pressed={coreFilter === key}
                  onClick={() => setCoreFilter(key)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          <p className={styles.sub}>
            SoulSync bundles zero emulator cores. Click Download to fetch any core from the libretro
            buildbot into your persistent cores volume. Updating keeps the version before it: open
            Versions & settings to go back, or hold one game to the version it runs best on. Save
            states only load on the version that made them; battery saves work on all of them.
          </p>
          <div className={styles.coreGrid}>
            {cores
              .filter((c) =>
                coreFilter === 'all'
                  ? true
                  : coreFilter === 'installed'
                    ? c.status !== 'missing'
                    : c.status === 'missing',
              )
              .map((core) => {
                const isInstalled = core.status !== 'missing';
                const primarySys = core.systems[0] || 'snes';
                const rgb = CONSOLE_BRAND_RGB[primarySys] ?? '139, 92, 246';
                return (
                  <div
                    key={core.core_id}
                    className={`${styles.coreCard} ${isInstalled ? styles.coreCardInstalled : ''}`}
                    style={{ '--console-rgb': rgb } as CSSProperties}
                  >
                    <div className={styles.cardBanner}>
                      <ConsoleWordmark code={primarySys} className={styles.brandLogo} />
                      <div className={styles.bannerRight}>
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
                              ? 'Update'
                              : 'Available'}
                        </Badge>
                      </div>
                    </div>

                    <div className={styles.cardBody}>
                      <div className={styles.coreTitleBlock}>
                        <h4 className={styles.coreName}>{core.display_name}</h4>
                        <div className={styles.coreSystemsRow}>
                          {core.systems.map((sys) => (
                            <span key={sys} className={styles.sysTag}>
                              {sys.toUpperCase()}
                            </span>
                          ))}
                        </div>
                      </div>

                      <div className={styles.coreSpecs}>
                        <span>{core.tier === 'tier1' ? 'Tier 1' : 'Tier 2'}</span>
                        <span className={styles.specDot}>·</span>
                        <span>{core.license}</span>
                        {core.supports_run_ahead ? (
                          <>
                            <span className={styles.specDot}>·</span>
                            <span>Run-Ahead ({core.default_run_ahead_frames}f)</span>
                          </>
                        ) : null}
                        {core.arch_floor !== 'any' ? (
                          <>
                            <span className={styles.specDot}>·</span>
                            <span>{core.arch_floor} only</span>
                          </>
                        ) : null}
                      </div>

                      {core.notes ? <p className={styles.coreNote}>{core.notes}</p> : null}

                      <div className={styles.coreFooter}>
                        {core.version_hash ? (
                          <span className={styles.mono}>
                            sha256 {core.version_hash.slice(0, 10)}
                          </span>
                        ) : (
                          <span className={styles.mono}>libretro buildbot</span>
                        )}
                        <div className={styles.coreActions}>
                          <Button
                            variant={isInstalled ? 'secondary' : 'primary'}
                            disabled={
                              !core.arch_supported ||
                              (installMut.isPending && installingId === core.core_id)
                            }
                            onClick={() => installMut.mutate(core.core_id)}
                          >
                            {installMut.isPending && installingId === core.core_id
                              ? 'Downloading…'
                              : isInstalled
                                ? 'Update'
                                : 'Download'}
                          </Button>
                          {isInstalled ? (
                            <Button variant="ghost" onClick={() => setManaging(core.core_id)}>
                              Versions & settings
                            </Button>
                          ) : null}
                          {isInstalled ? (
                            <Button
                              variant="ghost"
                              disabled={removeMut.isPending}
                              onClick={() => removeMut.mutate(core.core_id)}
                            >
                              Remove
                            </Button>
                          ) : null}
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })}
          </div>
        </section>
      ) : null}
      {managing ? (
        <CoreManagerDialog key={managing} coreId={managing} onClose={() => setManaging(null)} />
      ) : null}
    </div>
  );
}
