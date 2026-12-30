/**
 * An emulator's versions and its own settings, for admins.
 *
 * A core is rebuilt almost daily and a new build can break a game the one
 * before played fine. So versions sit side by side: one is the default, and a
 * game can be held to another. The settings are the core's own list, for every
 * game on it or for one game.
 */

import {
  QueryClient,
  QueryClientProvider,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { useRef, useState } from 'react';

import { DialogBody, DialogFrame, DialogHeader } from '@/components/dialog';
import { Button } from '@/components/form/form';
import { Badge, Notice } from '@/components/primitives';
import { t as i18nT, useTranslation } from '@/i18n';

import type { CoreSetting, CoreVersion } from '../-games.types';

import {
  addCoreRelease,
  fetchCoreReleases,
  fetchCoreSettings,
  fetchCoreVersions,
  removeCoreVersion,
  saveCoreSettings,
  saveGameOverride,
  setDefaultCoreVersion,
  uploadCoreVersion,
} from '../-games.api';
import { formatBytes } from '../-games.format';
import s from './core-manager.module.css';

const words = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

const versionsKey = (coreId: string) => ['games', 'cores', coreId, 'versions'];

/** "pcsx2_ee_cycle_rate" with no label of its own: "ee cycle rate" */
export function settingName(setting: CoreSetting) {
  return setting.label || setting.key.replace(/^[^_-]+[_-]/, '').replace(/[_-]+/g, ' ');
}

/** the ones worth showing: changed first when nothing is typed, else what matches */
export function pickSettings(all: CoreSetting[], changed: Record<string, string>, query: string) {
  const usable = all.filter((o) => o.values.length > 1);
  const q = query.trim().toLowerCase();
  if (!q) return [...usable].sort((a, b) => Number(b.key in changed) - Number(a.key in changed));
  return usable.filter((o) => `${settingName(o)} ${o.key}`.toLowerCase().includes(q));
}

/** the core's settings, each with what it is when left alone */
export function SettingsEditor({
  coreId,
  version,
  value,
  inherited,
  busy,
  onChange,
}: {
  coreId: string;
  version?: string | null;
  value: Record<string, string>;
  /** a game: the emulator's own settings show as what it follows */
  inherited?: boolean;
  busy?: boolean;
  onChange: (next: Record<string, string>) => void;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const list = useQuery({
    queryKey: ['games', 'cores', coreId, 'settings', version ?? ''],
    queryFn: () => fetchCoreSettings(coreId, version),
    retry: false,
    // Settings changes these with a client of its own: never trust a kept answer
    refetchOnMount: 'always',
  });
  if (list.isLoading)
    return (
      <p className={s.dim}>
        {t('settings.common.coreManager.reading', {
          defaultValue: "Reading the emulator's settings…",
        })}
      </p>
    );
  if (list.isError || !list.data?.settings)
    return (
      <Notice tone="warning">
        {words(
          list.error,
          i18nT('settings.common.coreManager.readError', {
            defaultValue: 'Couldn’t read the settings.',
          }),
        )}
      </Notice>
    );

  const { settings, auto = {}, saved = {} } = list.data;
  const shown = pickSettings(settings, value, query);
  const changed = Object.keys(value).length;
  const left = (o: CoreSetting) => (inherited && saved[o.key]) || auto[o.key] || o.default;

  return (
    <div className={s.settings}>
      <div className={s.settingsHead}>
        <input
          className={s.search}
          type="search"
          aria-label={t('settings.common.coreManager.searchAria', {
            defaultValue: 'Find a setting',
          })}
          placeholder={t('settings.common.coreManager.searchPlaceholder', {
            count: settings.length,
            defaultValue: 'Find one of {{count}} settings',
          })}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {changed ? (
          <Button variant="ghost" disabled={busy} onClick={() => onChange({})}>
            {t('settings.common.coreManager.resetChanged', {
              count: changed,
              defaultValue: 'Reset {{count}} changed',
            })}
          </Button>
        ) : null}
      </div>
      <ul className={s.settingList}>
        {shown.map((o) => (
          <li key={o.key} className={s.setting} data-changed={o.key in value || undefined}>
            <label htmlFor={`set-${o.key}`}>{settingName(o)}</label>
            <select
              id={`set-${o.key}`}
              className={s.select}
              disabled={busy}
              value={value[o.key] ?? ''}
              onChange={(e) => {
                const next = { ...value };
                if (e.target.value) next[o.key] = e.target.value;
                else delete next[o.key];
                onChange(next);
              }}
            >
              <option value="">
                {t('settings.common.coreManager.defaultOption', {
                  value: left(o),
                  defaultValue: 'Default ({{value}})',
                })}
              </option>
              {o.values.map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>
          </li>
        ))}
      </ul>
      {!shown.length ? (
        <p className={s.dim}>
          {t('settings.common.coreManager.noMatch', { defaultValue: 'No setting matches that.' })}
        </p>
      ) : null}
    </div>
  );
}

function VersionRow({
  v,
  only,
  busy,
  onDefault,
  onRemove,
}: {
  v: CoreVersion;
  only: boolean;
  busy: boolean;
  onDefault: () => void;
  onRemove: () => void;
}) {
  const { t } = useTranslation();
  return (
    <li className={s.version}>
      <div className={s.versionInfo}>
        <span className={s.versionName}>
          {v.label}{' '}
          {v.is_default ? (
            <Badge tone="success">
              {t('settings.common.coreManager.defaultLabel', { defaultValue: 'Default' })}
            </Badge>
          ) : null}
        </span>
        <span className={s.dim}>
          {formatBytes(v.size_bytes)}
          {v.games.length
            ? t('settings.common.coreManager.heldFor', {
                games: v.games.map((g) => g.name).join(', '),
                defaultValue: ' · held for {{games}}',
              })
            : ''}
        </span>
      </div>
      {v.is_default ? null : (
        <Button variant="secondary" disabled={busy} onClick={onDefault}>
          {t('settings.common.coreManager.makeDefault', { defaultValue: 'Make default' })}
        </Button>
      )}
      <Button variant="ghost" disabled={busy || only || v.games.length > 0} onClick={onRemove}>
        {t('settings.common.coreManager.remove', { defaultValue: 'Remove' })}
      </Button>
    </li>
  );
}

export function CoreManagerDialog({ coreId, onClose }: { coreId: string; onClose: () => void }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const file = useRef<HTMLInputElement | null>(null);
  const [release, setRelease] = useState('');
  const versions = useQuery({
    queryKey: versionsKey(coreId),
    queryFn: () => fetchCoreVersions(coreId),
    retry: false,
    // a release is a big download: look again while it runs
    refetchInterval: (q) => (q.state.data?.job?.state === 'running' ? 1500 : false),
  });
  const releases = useQuery({
    queryKey: ['games', 'cores', coreId, 'releases'],
    queryFn: () => fetchCoreReleases(coreId),
    retry: false,
    staleTime: 3_600_000,
  });
  const settings = useQuery({
    queryKey: ['games', 'cores', coreId, 'settings', ''],
    queryFn: () => fetchCoreSettings(coreId),
    retry: false,
  });

  const act = useMutation({
    mutationFn: (run: () => Promise<unknown>) => run(),
    // until the new settings are here: a second change is made from them, and
    // from the old ones it took the first back
    onSuccess: () => client.invalidateQueries({ queryKey: ['games'] }),
    onError: (e) =>
      window.showToast?.(
        words(
          e,
          i18nT('settings.common.coreManager.actionFailed', { defaultValue: 'That didn’t work.' }),
        ),
        'error',
      ),
  });

  const list = versions.data?.versions ?? [];
  const job = versions.data?.job;
  const fetching = job?.state === 'running';

  return (
    <DialogFrame open onOpenChange={(o) => !o && onClose()} className={s.popup}>
      <DialogHeader
        title={
          versions.data?.display_name ??
          t('settings.common.coreManager.emulator', { defaultValue: 'Emulator' })
        }
      />
      <DialogBody>
        <div className={s.body}>
          <section
            className={s.block}
            aria-label={t('settings.common.coreManager.versionsTitle', {
              defaultValue: 'Versions',
            })}
          >
            <h4 className={s.heading}>
              {t('settings.common.coreManager.versionsTitle', { defaultValue: 'Versions' })}
            </h4>
            <p className={s.dim}>
              {t('settings.common.coreManager.versionsHint', {
                defaultValue:
                  "Every game uses the default. To run one game on another version, open the game's page. Save states only load on the version that made them.",
              })}
            </p>
            <ul className={s.versions}>
              {list.map((v) => (
                <VersionRow
                  key={v.hash}
                  v={v}
                  only={list.length === 1}
                  busy={act.isPending}
                  onDefault={() => act.mutate(() => setDefaultCoreVersion(coreId, v.hash))}
                  onRemove={() => act.mutate(() => removeCoreVersion(coreId, v.hash))}
                />
              ))}
            </ul>
            <div className={s.add}>
              <select
                className={s.select}
                aria-label={t('settings.common.coreManager.olderReleaseAria', {
                  defaultValue: 'An older release',
                })}
                value={release}
                disabled={fetching || !releases.data}
                onChange={(e) => setRelease(e.target.value)}
              >
                <option value="">
                  {releases.isError
                    ? t('settings.common.coreManager.releasesError', {
                        defaultValue: 'Releases can’t be read right now',
                      })
                    : t('settings.common.coreManager.olderRelease', {
                        defaultValue: 'An older release…',
                      })}
                </option>
                {(releases.data?.releases ?? []).map((r) => (
                  <option key={r} value={r}>
                    {t('settings.common.coreManager.retroArchRelease', {
                      release: r,
                      defaultValue: 'RetroArch {{release}}',
                    })}
                  </option>
                ))}
              </select>
              <Button
                variant="secondary"
                disabled={!release || fetching || act.isPending}
                onClick={() => act.mutate(() => addCoreRelease(coreId, release))}
              >
                {fetching
                  ? t('settings.common.coreManager.getting', {
                      percent: Math.round((job?.progress ?? 0) * 100),
                      defaultValue: 'Getting it… {{percent}}%',
                    })
                  : t('settings.common.coreManager.getIt', { defaultValue: 'Get it' })}
              </Button>
              <Button
                variant="ghost"
                disabled={act.isPending}
                onClick={() => file.current?.click()}
              >
                {t('settings.common.coreManager.useFile', { defaultValue: 'Use a file' })}
              </Button>
              <input
                ref={file}
                type="file"
                hidden
                accept=".dll,.so,.dylib,.zip"
                aria-label={t('settings.common.coreManager.coreFileAria', {
                  defaultValue: 'A core file',
                })}
                onChange={(e) => {
                  const picked = e.target.files?.[0];
                  e.target.value = '';
                  if (picked) act.mutate(() => uploadCoreVersion(coreId, picked));
                }}
              />
            </div>
            <p className={s.dim}>
              {t('settings.common.coreManager.releaseNote', {
                defaultValue:
                  "A release comes in one big set of every core, a few hundred MB. Only this one is kept. A file you add runs with this server's rights, so only use one you trust.",
              })}
            </p>
            {job?.state === 'failed' && job.error ? (
              <Notice tone="danger">{job.error}</Notice>
            ) : null}
          </section>

          <section
            className={s.block}
            aria-label={t('settings.common.coreManager.settingsAria', { defaultValue: 'Settings' })}
          >
            <h4 className={s.heading}>
              {t('settings.common.coreManager.settingsHeading', {
                defaultValue: 'Settings for every game on it',
              })}
            </h4>
            <SettingsEditor
              coreId={coreId}
              value={settings.data?.saved ?? {}}
              busy={act.isPending}
              onChange={(next) => act.mutate(() => saveCoreSettings(coreId, next))}
            />
          </section>
        </div>
      </DialogBody>
    </DialogFrame>
  );
}

/** for Settings, which has no query client of its own */
export default function CoreManager(props: { coreId: string; onClose: () => void }) {
  const [client] = useState(() => new QueryClient());
  return (
    <QueryClientProvider client={client}>
      <CoreManagerDialog {...props} />
    </QueryClientProvider>
  );
}

/** on a game's page: the version it's held to, and settings of its own */
export function GameEmulator({
  gameId,
  coreId,
  version,
  settings,
}: {
  gameId: number;
  coreId: string;
  version: string | null;
  settings: Record<string, string>;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const versions = useQuery({
    queryKey: versionsKey(coreId),
    queryFn: () => fetchCoreVersions(coreId),
    retry: false,
    refetchOnMount: 'always',
  });
  const save = useMutation({
    mutationFn: (body: Parameters<typeof saveGameOverride>[1]) => saveGameOverride(gameId, body),
    // until the new settings are here: a second change is made from them, and
    // from the old ones it took the first back
    onSuccess: () => client.invalidateQueries({ queryKey: ['games'] }),
    onError: (e) =>
      window.showToast?.(
        words(
          e,
          i18nT('settings.common.coreManager.saveFailed', { defaultValue: 'That didn’t save.' }),
        ),
        'error',
      ),
  });
  const list = versions.data?.versions ?? [];
  const changed = Object.keys(settings).length;
  const current = list.find((v) => v.is_default);

  return (
    <div className={s.game}>
      <label className={s.field}>
        {t('settings.common.coreManager.emulatorVersion', { defaultValue: 'Emulator version' })}
        <select
          className={s.select}
          value={version ?? ''}
          disabled={save.isPending || !list.length}
          onChange={(e) => save.mutate({ core_version_hash: e.target.value || null })}
        >
          <option value="">
            {current
              ? t('settings.common.coreManager.defaultWithName', {
                  name: current.label,
                  defaultValue: 'Default ({{name}})',
                })
              : t('settings.common.coreManager.defaultLabel', { defaultValue: 'Default' })}
          </option>
          {list.map((v) => (
            <option key={v.hash} value={v.hash}>
              {v.label}
            </option>
          ))}
        </select>
      </label>
      <p className={s.dim}>
        {t('settings.common.coreManager.gameVersionHint', {
          defaultValue:
            "For everyone who plays this game. Save states made on another version won't load on this one; memory cards and battery saves will.",
        })}
      </p>
      <Button variant="ghost" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {open
          ? changed
            ? t('settings.common.coreManager.toggleHideChanged', {
                count: changed,
                defaultValue: 'Hide emulator settings for this game ({{count}} changed)',
              })
            : t('settings.common.coreManager.toggleHide', {
                defaultValue: 'Hide emulator settings for this game',
              })
          : changed
            ? t('settings.common.coreManager.toggleShowChanged', {
                count: changed,
                defaultValue: 'Show emulator settings for this game ({{count}} changed)',
              })
            : t('settings.common.coreManager.toggleShow', {
                defaultValue: 'Show emulator settings for this game',
              })}
      </Button>
      {open ? (
        <SettingsEditor
          coreId={coreId}
          version={version}
          value={settings}
          inherited
          busy={save.isPending}
          onChange={(next) => save.mutate({ core_settings: next })}
        />
      ) : null}
    </div>
  );
}
