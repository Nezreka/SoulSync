/**
 * Games settings panels embedded inside SoulSync's shared /settings tabs
 * (Connections > Games, Downloads > Games, Quality > Games, and Library >
 * Folders / Naming / Import > Games).
 *
 * Uses a lightweight external store (no QueryClientProvider dependency,
 * mirroring video-downloads.ts / video-server.ts) so every shared Settings
 * tab and its unit tests mount cleanly, and fetches `/api/games/*` lazily
 * only when a Games settings view is actually open.
 */

import type { CSSProperties } from 'react';

import { Suspense, lazy, useEffect, useRef, useState, useSyncExternalStore } from 'react';

import type {
  GamesBiosChecklist,
  GamesBiosSystem,
  GamesBiosUploadResult,
  GamesChdmanStatus,
  GamesCoreItem,
  GamesSetup,
} from '@/routes/games/-games.types';

import { t as i18nT, useTranslation } from '@/i18n';
import { appURL } from '@/platform/url-base';
import { type GameHostStatus, fetchGameHost, installGameHost } from '@/routes/games/-games.api';
import { formatBytes } from '@/routes/games/-games.format';
import { CONSOLE_BRAND_RGB, ConsoleWordmark } from '@/routes/games/-ui/console-logos';
import biosStyles from '@/routes/games/-ui/cores-bios.module.css';

import type { SettingsStore } from '../settings-store';

import { nav } from '../nav';
import {
  Btn,
  Card,
  Note,
  NumberField,
  PathField,
  Row,
  SectionLabel,
  Select,
  Switch,
  Tag,
  TemplateField,
  TextField,
} from '../ui';
import s from '../ui/settings.module.css';
import { LibPath, checkAttrs, folderChecks, refreshChecks, useSettings } from './library-card';
import { text } from './source-panels';

const CoreManager = lazy(() => import('@/routes/games/-ui/core-manager'));

interface GamesSettingsSnapshot {
  loaded: boolean;
  loading: boolean;
  saving: boolean;
  uploadingBios: boolean;
  organizingBios: boolean;
  installingChdman: boolean;
  error: string | null;
  chdmanError: string | null;
  setup: GamesSetup | null;
  cores: GamesCoreItem[];
  bios: GamesBiosSystem[];
  biosChecklist: GamesBiosChecklist | null;
  biosFolder: string | null;
  chdman: GamesChdmanStatus | null;
  installingCore: string | null;
  /** a bulk install / update, one row per core (#2746) */
  coreBulk:
    | { id: string; status: 'waiting' | 'installing' | 'done' | 'failed'; error?: string }[]
    | null;
  lastBiosUpload: GamesBiosUploadResult | null;
}

const initial: GamesSettingsSnapshot = {
  loaded: false,
  loading: false,
  saving: false,
  uploadingBios: false,
  organizingBios: false,
  installingChdman: false,
  error: null,
  chdmanError: null,
  setup: null,
  cores: [],
  bios: [],
  biosChecklist: null,
  biosFolder: null,
  chdman: null,
  installingCore: null,
  coreBulk: null,
  lastBiosUpload: null,
};

function createGamesSettingsStore() {
  let state: GamesSettingsSnapshot = initial;
  const listeners = new Set<() => void>();
  const emit = () => {
    for (const l of listeners) l();
  };
  const set = (patch: Partial<GamesSettingsSnapshot>) => {
    state = { ...state, ...patch };
    emit();
  };

  async function load(force = false): Promise<void> {
    if (state.loading || (state.loaded && !force)) return;
    set({ loading: true, error: null });
    try {
      const [setupRes, coresRes, biosRes, chdmanRes] = await Promise.all([
        fetch(appURL('/api/games/setup'), { credentials: 'same-origin' }),
        fetch(appURL('/api/games/cores'), { credentials: 'same-origin' }),
        fetch(appURL('/api/games/bios'), { credentials: 'same-origin' }),
        fetch(appURL('/api/games/tools/chdman'), { credentials: 'same-origin' }),
      ]);
      const setup = setupRes.ok ? ((await setupRes.json()) as GamesSetup) : null;
      const coresJson = coresRes.ok
        ? ((await coresRes.json()) as { cores?: GamesCoreItem[] })
        : { cores: [] };
      const biosJson = biosRes.ok
        ? ((await biosRes.json()) as GamesBiosChecklist & { bios_folder?: string | null })
        : null;
      const chdmanJson = chdmanRes.ok ? ((await chdmanRes.json()) as GamesChdmanStatus) : null;
      set({
        loaded: true,
        loading: false,
        setup,
        cores: coresJson.cores ?? [],
        bios: biosJson?.systems ?? [],
        biosChecklist: biosJson,
        biosFolder: setup?.folders?.bios_folder ?? biosJson?.bios_folder ?? null,
        chdman: chdmanJson,
        chdmanError: chdmanRes.ok
          ? null
          : i18nT('settings.common.games.chdmanUnreachable', {
              defaultValue:
                'Could not reach /api/games/tools/chdman (restart SoulSync if you just updated).',
            }),
      });
    } catch (err) {
      set({
        loaded: true,
        loading: false,
        error:
          err instanceof Error
            ? err.message
            : i18nT('settings.common.games.loadError', {
                defaultValue: 'Could not load Games settings.',
              }),
      });
    }
  }

  async function save(payload: Record<string, unknown>): Promise<boolean> {
    set({ saving: true, error: null });
    try {
      const res = await fetch(appURL('/api/games/settings'), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { error?: string };
        throw new Error(
          errBody.error ||
            i18nT('settings.common.games.saveFailed', {
              status: res.status,
              defaultValue: 'Save failed ({{status}})',
            }),
        );
      }
      const nextSetup = (await res.json()) as GamesSetup;
      set({ saving: false, setup: nextSetup });
      window.showToast?.(
        i18nT('settings.common.games.savedToast', { defaultValue: 'Games settings saved.' }),
        'success',
      );
      if ('bios_folder' in payload || 'cores_folder' in payload) {
        void load(true);
      }
      return true;
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : i18nT('settings.common.games.saveError', {
              defaultValue: 'Could not save Games settings.',
            });
      set({ saving: false, error: msg });
      window.showToast?.(msg, 'error');
      return false;
    }
  }

  async function installOne(coreId: string): Promise<void> {
    const res = await fetch(appURL(`/api/games/cores/${encodeURIComponent(coreId)}/install`), {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    if (!res.ok) {
      const errBody = (await res.json().catch(() => ({}))) as { error?: string };
      throw new Error(
        errBody.error ||
          i18nT('settings.common.games.coreDownloadFailed', {
            defaultValue: 'Core download failed.',
          }),
      );
    }
  }

  /** several cores, one after another: each keeps its own result, a failure
   * never undoes or stops the others (#2746) */
  async function installCores(ids: string[]): Promise<void> {
    if (ids.length === 0 || state.coreBulk?.some((r) => r.status === 'installing')) return;
    let rows: NonNullable<GamesSettingsSnapshot['coreBulk']> = ids.map((id) => ({
      id,
      status: 'waiting',
    }));
    set({ coreBulk: rows });
    for (const id of ids) {
      rows = rows.map((r) => (r.id === id ? { ...r, status: 'installing' } : r));
      set({ coreBulk: rows, installingCore: id });
      try {
        await installOne(id);
        rows = rows.map((r) => (r.id === id ? { ...r, status: 'done' } : r));
      } catch (err) {
        rows = rows.map((r) =>
          r.id === id
            ? {
                ...r,
                status: 'failed',
                error:
                  err instanceof Error
                    ? err.message
                    : i18nT('settings.common.games.coreRowFailed', { defaultValue: 'failed' }),
              }
            : r,
        );
      }
      set({ coreBulk: rows });
    }
    set({ installingCore: null });
    const failed = rows.filter((r) => r.status === 'failed').length;
    window.showToast?.(
      failed
        ? i18nT('settings.common.games.coresInstalledFailed', {
            installed: rows.length - failed,
            failed,
            total: rows.length,
            defaultValue: '{{installed}} of {{total}} cores installed, {{failed}} failed.',
          })
        : i18nT('settings.common.games.coresInstalled', {
            count: rows.length,
            defaultValue: '{{count}} cores installed.',
          }),
      failed ? 'error' : 'success',
    );
    await load(true);
  }

  async function installCore(coreId: string): Promise<void> {
    set({ installingCore: coreId });
    try {
      await installOne(coreId);
      window.showToast?.(
        i18nT('settings.common.games.coreInstalled', {
          core: coreId,
          defaultValue: 'Installed core {{core}}.',
        }),
        'success',
      );
      await load(true);
    } catch (err) {
      window.showToast?.(
        err instanceof Error
          ? err.message
          : i18nT('settings.common.games.coreDownloadFailed', {
              defaultValue: 'Core download failed.',
            }),
        'error',
      );
    } finally {
      set({ installingCore: null });
    }
  }

  async function uploadBios(files: File[]): Promise<void> {
    if (files.length === 0) return;
    set({ uploadingBios: true });
    try {
      const form = new FormData();
      for (const file of files) form.append('files', file);
      const res = await fetch(appURL('/api/games/bios/upload'), {
        method: 'POST',
        credentials: 'same-origin',
        body: form,
      });
      const body = (await res.json().catch(() => ({}))) as GamesBiosUploadResult & {
        error?: string;
      };
      if (!res.ok)
        throw new Error(
          body.error ||
            i18nT('settings.common.games.biosUploadFailed', {
              defaultValue: 'BIOS upload failed.',
            }),
        );
      set({
        lastBiosUpload: body,
        biosChecklist: body.checklist,
        bios: body.checklist?.systems ?? state.bios,
      });
      if (body.accepted.length > 0) {
        window.showToast?.(
          i18nT('settings.common.games.biosVerifiedFiled', {
            count: body.accepted.length,
            defaultValue_one: 'Verified and filed {{count}} BIOS file.',
            defaultValue_other: 'Verified and filed {{count}} BIOS files.',
          }),
          'success',
        );
      } else {
        window.showToast?.(
          i18nT('settings.common.games.biosNoMatch', {
            defaultValue: 'No uploaded files matched a supported console BIOS.',
          }),
          'warning',
        );
      }
    } catch (err) {
      window.showToast?.(
        err instanceof Error
          ? err.message
          : i18nT('settings.common.games.biosUploadFailed', {
              defaultValue: 'BIOS upload failed.',
            }),
        'error',
      );
    } finally {
      set({ uploadingBios: false });
    }
  }

  async function organizeBios(): Promise<void> {
    set({ organizingBios: true });
    try {
      const res = await fetch(appURL('/api/games/bios/organize'), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
      const body = (await res.json().catch(() => ({}))) as {
        count?: number;
        checklist?: GamesBiosChecklist;
        error?: string;
      };
      if (!res.ok)
        throw new Error(
          body.error ||
            i18nT('settings.common.games.biosOrganizeError', {
              defaultValue: 'Could not organize BIOS folder.',
            }),
        );
      if (body.checklist) {
        set({ biosChecklist: body.checklist, bios: body.checklist.systems ?? state.bios });
      }
      window.showToast?.(
        body.count
          ? i18nT('settings.common.games.biosOrganized', {
              count: body.count,
              defaultValue_one: 'Organized {{count}} verified BIOS file.',
              defaultValue_other: 'Organized {{count}} verified BIOS files.',
            })
          : i18nT('settings.common.games.biosAlreadyOrganized', {
              defaultValue: 'Verified BIOS files are already organized.',
            }),
        'success',
      );
    } catch (err) {
      window.showToast?.(
        err instanceof Error
          ? err.message
          : i18nT('settings.common.games.biosOrganizeFailed', {
              defaultValue: 'BIOS organize failed.',
            }),
        'error',
      );
    } finally {
      set({ organizingBios: false });
    }
  }

  async function removeCore(coreId: string): Promise<void> {
    set({ installingCore: coreId });
    try {
      const res = await fetch(appURL(`/api/games/cores/${encodeURIComponent(coreId)}`), {
        method: 'DELETE',
        credentials: 'same-origin',
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { error?: string };
        throw new Error(
          errBody.error ||
            i18nT('settings.common.games.coreRemoveError', {
              defaultValue: 'Could not remove core.',
            }),
        );
      }
      window.showToast?.(
        i18nT('settings.common.games.coreRemoved', {
          core: coreId,
          defaultValue: 'Removed core {{core}}.',
        }),
        'info',
      );
      await load(true);
    } catch (err) {
      window.showToast?.(
        err instanceof Error
          ? err.message
          : i18nT('settings.common.games.coreRemoveError', {
              defaultValue: 'Could not remove core.',
            }),
        'error',
      );
    } finally {
      set({ installingCore: null });
    }
  }

  async function installChdman(): Promise<void> {
    set({ installingChdman: true, chdmanError: null });
    try {
      const res = await fetch(appURL('/api/games/tools/chdman/install'), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
      const body = (await res.json().catch(() => ({}))) as GamesChdmanStatus & { error?: string };
      if (!res.ok || body.ok === false) {
        throw new Error(
          body.error ||
            i18nT('settings.common.games.chdmanDownloadError', {
              defaultValue: 'Could not download chdman.',
            }),
        );
      }
      set({ chdman: body, chdmanError: null });
      window.showToast?.(
        body.version
          ? i18nT('settings.common.games.chdmanInstalled', {
              version: body.version,
              defaultValue: 'Installed chdman v{{version}}.',
            })
          : i18nT('settings.common.games.chdmanInstalledPlain', {
              defaultValue: 'Installed chdman.',
            }),
        'success',
      );
    } catch (err) {
      const msg =
        err instanceof Error
          ? err.message
          : i18nT('settings.common.games.chdmanDownloadError', {
              defaultValue: 'Could not download chdman.',
            });
      set({ chdmanError: msg });
      window.showToast?.(msg, 'error');
    } finally {
      set({ installingChdman: false });
    }
  }

  return {
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    get: () => state,
    load,
    save,
    installCore,
    installCores,
    removeCore,
    uploadBios,
    organizeBios,
    installChdman,
    reset: () => {
      state = initial;
      emit();
    },
  };
}

export const gamesSettingsStore = createGamesSettingsStore();

function useGamesSettings(open: boolean): GamesSettingsSnapshot {
  const snap = useSyncExternalStore(
    gamesSettingsStore.subscribe,
    gamesSettingsStore.get,
    gamesSettingsStore.get,
  );
  useEffect(() => {
    if (open && !snap.loaded && !snap.loading) void gamesSettingsStore.load();
  }, [open, snap.loaded, snap.loading]);
  return snap;
}

/** why Save is off: the stored settings couldn't be read */
function NotRead({ snap }: { snap: GamesSettingsSnapshot }) {
  const { t } = useTranslation();
  if (!snap.loaded || snap.setup) return null;
  return (
    <Note>
      {t('settings.common.games.loadError', { defaultValue: 'Could not load Games settings.' })}
    </Note>
  );
}

/* ── Connections > Games ─────────────────────────────────────────────────── */

export function GamesConnectionsView({ open }: { open: boolean }) {
  const { t } = useTranslation();
  const snap = useGamesSettings(open);
  const setup = snap.setup;
  const creds = setup?.credentials;

  const [igdbId, setIgdbId] = useState('');
  const [igdbSecret, setIgdbSecret] = useState('');
  const [ssUser, setSsUser] = useState('');
  const [ssPassword, setSsPassword] = useState('');
  const [ssDevId, setSsDevId] = useState('');
  const [ssDevPass, setSsDevPass] = useState('');
  const [turnUrl, setTurnUrl] = useState('');
  const [turnUser, setTurnUser] = useState('');
  const [turnCred, setTurnCred] = useState('');
  const [turnSecret, setTurnSecret] = useState('');
  const [udpPorts, setUdpPorts] = useState('');
  const [streamAddress, setStreamAddress] = useState('');
  const [cleared, setCleared] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (setup?.play) {
      setTurnUrl(setup.play.turn_url ?? '');
      setTurnUser(setup.play.turn_username ?? '');
      setUdpPorts(setup.play.stream_udp_ports ?? '');
      setStreamAddress(setup.play.stream_advertise_address ?? '');
    }
  }, [
    setup?.play?.turn_url,
    setup?.play?.turn_username,
    setup?.play?.stream_udp_ports,
    setup?.play?.stream_advertise_address,
  ]);

  if (!open) return null;

  const markClear = (key: string) => setCleared((prev) => ({ ...prev, [key]: !prev[key] }));
  const clearFlag = (key: string) => {
    if (cleared[key]) setCleared((prev) => ({ ...prev, [key]: false }));
  };

  const onSave = async () => {
    // these four show what is stored, so not before it was read: they would
    // clear it (#3173). the credentials below go only when typed
    const payload: Record<string, unknown> = setup?.play
      ? {
          turn_url: turnUrl.trim(),
          turn_username: turnUser.trim(),
          stream_udp_ports: udpPorts.trim(),
          stream_advertise_address: streamAddress.trim(),
        }
      : {};
    const entries: Array<[string, string]> = [
      ['igdb_client_id', igdbId],
      ['igdb_client_secret', igdbSecret],
      ['screenscraper_user', ssUser],
      ['screenscraper_password', ssPassword],
      ['screenscraper_dev_id', ssDevId],
      ['screenscraper_dev_password', ssDevPass],
      ['turn_credential', turnCred],
      ['turn_secret', turnSecret],
    ];
    for (const [k, v] of entries) {
      if (v) payload[k] = v;
      else if (cleared[k]) payload[k] = '';
    }
    const ok = await gamesSettingsStore.save(payload);
    if (ok) {
      setIgdbId('');
      setIgdbSecret('');
      setSsUser('');
      setSsPassword('');
      setSsDevId('');
      setSsDevPass('');
      setTurnCred('');
      setTurnSecret('');
      setCleared({});
    }
  };

  return (
    <div className={s.cards} data-games-settings="connections">
      {setup && !setup.ready ? (
        <Note>
          <strong>
            {t('settings.common.games.setupIncompleteTitle', { defaultValue: 'Setup incomplete:' })}
          </strong>{' '}
          {t('settings.common.games.setupIncompleteBody', {
            missing: setup.missing.join(', '),
            defaultValue:
              'Games stays in finish-setup mode until IGDB (Twitch) and ScreenScraper credentials are saved ({{missing}}).',
          })}
        </Note>
      ) : null}

      <Card
        title="IGDB (Twitch)"
        hint={t('settings.common.games.igdbHint', {
          defaultValue:
            'Required metadata source for titles, descriptions, release dates, genres and co-op player counts. When creating your Twitch app, pick Confidential and set OAuth Redirect URLs to https://localhost (SoulSync uses client-credentials auth and never redirects).',
        })}
        actions={
          <Tag accent={Boolean(setup?.configured.igdb)}>
            {setup?.configured.igdb
              ? t('settings.common.games.connected', { defaultValue: 'Connected' })
              : t('settings.common.games.required', { defaultValue: 'Required' })}
          </Tag>
        }
      >
        <Row
          label={t('settings.common.games.igdbClientIdLabel', { defaultValue: 'Client ID' })}
          htmlFor="games-igdb-client-id"
          help={
            cleared.igdb_client_id
              ? t('settings.common.games.clearOnSave', { defaultValue: 'Will be cleared on save' })
              : creds?.igdb_client_id
                ? t('settings.common.games.storedOnServer', {
                    defaultValue: 'Stored on server — enter a new value to replace.',
                  })
                : t('settings.common.games.fromTwitchConsole', {
                    defaultValue: 'From dev.twitch.tv/console.',
                  })
          }
          field
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <TextField
              id="games-igdb-client-id"
              value={igdbId}
              onChange={(e) => {
                clearFlag('igdb_client_id');
                setIgdbId(e.target.value);
              }}
              placeholder={
                creds?.igdb_client_id
                  ? t('settings.common.games.savedKeep', {
                      defaultValue: 'Saved — leave blank to keep',
                    })
                  : t('settings.common.games.twitchClientIdPlaceholder', {
                      defaultValue: 'Twitch app client ID',
                    })
              }
            />
            {creds?.igdb_client_id ? (
              <Btn
                small
                aria-label={t('settings.common.games.clearIgdbIdAria', {
                  defaultValue: 'Clear saved Client ID',
                })}
                onClick={() => markClear('igdb_client_id')}
              >
                {cleared.igdb_client_id
                  ? t('settings.common.games.keep', { defaultValue: 'Keep' })
                  : t('settings.common.games.clearBtn', { defaultValue: 'Clear' })}
              </Btn>
            ) : null}
          </div>
        </Row>
        <Row
          label={t('settings.common.games.igdbClientSecretLabel', {
            defaultValue: 'Client secret',
          })}
          htmlFor="games-igdb-client-secret"
          help={
            cleared.igdb_client_secret
              ? t('settings.common.games.clearOnSave', { defaultValue: 'Will be cleared on save' })
              : creds?.igdb_client_secret
                ? t('settings.common.games.storedWriteOnly', {
                    defaultValue: 'Stored write-only — never sent back to the browser.',
                  })
                : t('settings.common.games.generatedOnTwitchApp', {
                    defaultValue: 'Generated on your Twitch app.',
                  })
          }
          field
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <TextField
              id="games-igdb-client-secret"
              type="password"
              value={igdbSecret}
              onChange={(e) => {
                clearFlag('igdb_client_secret');
                setIgdbSecret(e.target.value);
              }}
              placeholder={
                creds?.igdb_client_secret
                  ? t('settings.common.games.savedKeep', {
                      defaultValue: 'Saved — leave blank to keep',
                    })
                  : t('settings.common.games.twitchClientSecretPlaceholder', {
                      defaultValue: 'Twitch app client secret',
                    })
              }
            />
            {creds?.igdb_client_secret ? (
              <Btn
                small
                aria-label={t('settings.common.games.clearIgdbSecretAria', {
                  defaultValue: 'Clear saved Client secret',
                })}
                onClick={() => markClear('igdb_client_secret')}
              >
                {cleared.igdb_client_secret
                  ? t('settings.common.games.keep', { defaultValue: 'Keep' })
                  : t('settings.common.games.clearBtn', { defaultValue: 'Clear' })}
              </Btn>
            ) : null}
          </div>
        </Row>
      </Card>

      <Card
        title="ScreenScraper"
        hint={t('settings.common.games.screenscraperHint', {
          defaultValue:
            'Required box art and screenshot source (libretro thumbnail packs act as fallback).',
        })}
        actions={
          <Tag accent={Boolean(setup?.configured.screenscraper)}>
            {setup?.configured.screenscraper
              ? t('settings.common.games.connected', { defaultValue: 'Connected' })
              : t('settings.common.games.required', { defaultValue: 'Required' })}
          </Tag>
        }
      >
        <Row
          label={t('settings.common.games.usernameLabel', { defaultValue: 'Username' })}
          htmlFor="games-ss-user"
          field
        >
          <TextField
            id="games-ss-user"
            value={ssUser}
            onChange={(e) => setSsUser(e.target.value)}
            placeholder={
              creds?.screenscraper_user
                ? t('settings.common.games.savedKeep', {
                    defaultValue: 'Saved — leave blank to keep',
                  })
                : t('settings.common.games.ssUserPlaceholder', {
                    defaultValue: 'ScreenScraper username',
                  })
            }
          />
        </Row>
        <Row
          label={t('settings.common.games.passwordLabel', { defaultValue: 'Password' })}
          htmlFor="games-ss-password"
          field
        >
          <TextField
            id="games-ss-password"
            type="password"
            value={ssPassword}
            onChange={(e) => setSsPassword(e.target.value)}
            placeholder={
              creds?.screenscraper_password
                ? t('settings.common.games.savedKeep', {
                    defaultValue: 'Saved — leave blank to keep',
                  })
                : t('settings.common.games.ssPasswordPlaceholder', {
                    defaultValue: 'ScreenScraper password',
                  })
            }
          />
        </Row>
        <Row
          label={t('settings.common.games.ssDevIdLabel', {
            defaultValue: 'Developer ID (optional)',
          })}
          htmlFor="games-ss-dev-id"
          field
        >
          <TextField
            id="games-ss-dev-id"
            value={ssDevId}
            onChange={(e) => setSsDevId(e.target.value)}
            placeholder={
              creds?.screenscraper_dev_id
                ? t('settings.common.games.saved', { defaultValue: 'Saved' })
                : t('settings.common.games.optional', { defaultValue: 'Optional' })
            }
          />
        </Row>
        <Row
          label={t('settings.common.games.ssDevPassLabel', {
            defaultValue: 'Developer password (optional)',
          })}
          htmlFor="games-ss-dev-pass"
          field
        >
          <TextField
            id="games-ss-dev-pass"
            type="password"
            value={ssDevPass}
            onChange={(e) => setSsDevPass(e.target.value)}
            placeholder={
              creds?.screenscraper_dev_password
                ? t('settings.common.games.saved', { defaultValue: 'Saved' })
                : t('settings.common.games.optional', { defaultValue: 'Optional' })
            }
          />
        </Row>
      </Card>

      <Card
        title={t('settings.common.games.turnTitle', {
          defaultValue: 'Remote play relay (optional TURN)',
        })}
        hint={t('settings.common.games.turnHint', {
          defaultValue:
            'Direct peer-to-peer WebRTC is default; add your own coturn server only for strict symmetric NATs.',
        })}
      >
        <Row
          label={t('settings.common.games.turnUrlLabel', { defaultValue: 'TURN URL' })}
          htmlFor="games-turn-url"
          field
        >
          <TextField
            id="games-turn-url"
            value={turnUrl}
            onChange={(e) => setTurnUrl(e.target.value)}
            placeholder="turn:coturn.example.com:3478"
          />
        </Row>
        <Row
          label={t('settings.common.games.turnUserLabel', { defaultValue: 'TURN username' })}
          htmlFor="games-turn-user"
          field
        >
          <TextField
            id="games-turn-user"
            value={turnUser}
            onChange={(e) => setTurnUser(e.target.value)}
            placeholder={t('settings.common.games.optional', { defaultValue: 'Optional' })}
          />
        </Row>
        <Row
          label={t('settings.common.games.turnCredLabel', { defaultValue: 'TURN credential' })}
          htmlFor="games-turn-cred"
          field
        >
          <TextField
            id="games-turn-cred"
            type="password"
            value={turnCred}
            onChange={(e) => setTurnCred(e.target.value)}
            placeholder={
              setup?.play?.turn_credential_configured
                ? t('settings.common.games.savedKeep', {
                    defaultValue: 'Saved — leave blank to keep',
                  })
                : t('settings.common.games.optional', { defaultValue: 'Optional' })
            }
          />
        </Row>
        <Row
          label={t('settings.common.games.turnSecretLabel', {
            defaultValue: 'TURN shared secret',
          })}
          htmlFor="games-turn-secret"
          field
        >
          <TextField
            id="games-turn-secret"
            type="password"
            value={turnSecret}
            onChange={(e) => setTurnSecret(e.target.value)}
            placeholder={
              setup?.play?.turn_secret_configured
                ? t('settings.common.games.turnSecretSaved', {
                    defaultValue: 'Saved — leave blank to keep (coturn REST secret)',
                  })
                : t('settings.common.games.turnSecretOptional', {
                    defaultValue: 'Optional (coturn ephemeral credentials)',
                  })
            }
          />
        </Row>
      </Card>

      <Card
        title={t('settings.common.games.dockerTitle', { defaultValue: 'Streaming from Docker' })}
        hint={t('settings.common.games.dockerHint', {
          defaultValue:
            "In Docker's bridge network a game streams from UDP ports your devices can't reach. Publish a range on the container (-p 50000-50019:50000-50019/udp) and enter it here, or run with host networking and leave this blank.",
        })}
      >
        <Row
          label={t('settings.common.games.streamUdpPortsLabel', {
            defaultValue: 'Stream UDP ports',
          })}
          htmlFor="games-udp-ports"
          field
        >
          <TextField
            id="games-udp-ports"
            value={udpPorts}
            onChange={(e) => setUdpPorts(e.target.value)}
            placeholder={setup?.play?.stream_udp_ports_effective || '50000-50019'}
          />
        </Row>
        <Row
          label={t('settings.common.games.streamAddressLabel', {
            defaultValue: 'Stream address',
          })}
          htmlFor="games-stream-address"
          field
        >
          <TextField
            id="games-stream-address"
            value={streamAddress}
            onChange={(e) => setStreamAddress(e.target.value)}
            placeholder={
              setup?.play?.stream_advertise_address_effective ||
              t('settings.common.games.streamAddressPlaceholder', {
                defaultValue: 'Blank: the address you open SoulSync at',
              })
            }
          />
        </Row>
      </Card>

      <div className={s.saveRow}>
        <Btn kind="primary" busy={snap.saving} onClick={() => void onSave()}>
          {t('settings.common.games.saveConnections', {
            defaultValue: 'Save Games connections',
          })}
        </Btn>
      </div>
    </div>
  );
}

/* ── Downloads > Games ───────────────────────────────────────────────────── */

export function GamesDownloadPolicies({ open }: { open: boolean }) {
  const { t } = useTranslation();
  const snap = useGamesSettings(open);
  const acq = snap.setup?.acquisition;

  const [seedRatio, setSeedRatio] = useState(0);
  const [seedHours, setSeedHours] = useState(0);
  const [seedRemoveData, setSeedRemoveData] = useState(true);
  const [autoClearSets, setAutoClearSets] = useState(true);
  const [stallMeta, setStallMeta] = useState(20);
  const [stallDead, setStallDead] = useState(45);
  const [stallKbps, setStallKbps] = useState(1);
  const [stallEtaDays, setStallEtaDays] = useState(0);
  const [stallAttempts, setStallAttempts] = useState(5);

  useEffect(() => {
    if (acq) {
      setSeedRatio(Number(acq.seed_ratio_goal ?? 0));
      setSeedHours(Number(acq.seed_time_goal_hours ?? 0));
      setSeedRemoveData(acq.seed_remove_data !== false);
      setAutoClearSets(acq.auto_clear_extracted_sets !== false);
      setStallMeta(Number(acq.stall_metadata_minutes ?? 20));
      setStallDead(Number(acq.stall_dead_minutes ?? 45));
      setStallKbps(Number(acq.stall_min_kbps ?? 1));
      setStallEtaDays(Number(acq.stall_max_eta_days ?? 0));
      setStallAttempts(Number(acq.stall_max_attempts ?? 5));
    }
  }, [
    acq?.seed_ratio_goal,
    acq?.seed_time_goal_hours,
    acq?.seed_remove_data,
    acq?.auto_clear_extracted_sets,
    acq?.stall_metadata_minutes,
    acq?.stall_dead_minutes,
    acq?.stall_min_kbps,
    acq?.stall_max_eta_days,
    acq?.stall_max_attempts,
  ]);

  if (!open) return null;

  return (
    <div className={s.cards} data-games-settings="policies">
      <Card
        title={t('settings.common.games.policiesTitle', {
          defaultValue: 'Games torrent seeding and cartridge-set cleanup',
        })}
        hint={t('settings.common.games.policiesHint', {
          defaultValue:
            'Controls when completed ROM and full-set torrents are released from your client (verified library copies are never touched).',
        })}
      >
        <div className={s.cardPad}>
          <Note info>
            <strong>
              {t('settings.common.games.privateTrackerTitle', {
                defaultValue: 'Private tracker friendly:',
              })}
            </strong>{' '}
            {t('settings.common.games.privateTrackerLead', {
              defaultValue: 'Leaving ratio and hours at',
            })}{' '}
            <strong>0</strong>{' '}
            {t('settings.common.games.privateTrackerRest', {
              defaultValue:
                "keeps game torrents seeding indefinitely so private trackers' ratio and hit-and-run rules are always respected.",
            })}
          </Note>
        </div>
        <Row
          label={t('settings.common.games.seedRatioLabel', { defaultValue: 'Seed ratio goal' })}
          htmlFor="games-seed-ratio"
          help={t('settings.common.games.seedRatioHelp', {
            defaultValue:
              'Release the torrent once it reaches this upload ratio. 0 = seed forever.',
          })}
          field
        >
          <NumberField
            id="games-seed-ratio"
            min={0}
            step={0.1}
            value={seedRatio}
            onChange={(e) => setSeedRatio(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label={t('settings.common.games.seedHoursLabel', {
            defaultValue: 'Seed time goal (hours)',
          })}
          htmlFor="games-seed-hours"
          help={t('settings.common.games.seedHoursHelp', {
            defaultValue:
              'Release the torrent after seeding for this many hours. 0 = no time limit.',
          })}
          field
        >
          <NumberField
            id="games-seed-hours"
            min={0}
            step={1}
            value={seedHours}
            onChange={(e) => setSeedHours(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label={t('settings.common.games.seedRemoveDataLabel', {
            defaultValue: 'Remove torrent data on release',
          })}
          htmlFor="games-seed-remove-data"
          help={t('settings.common.games.seedRemoveDataHelp', {
            defaultValue:
              "Delete the client's staging copy once seeding goals are met (your verified ROM in the Games library folder is preserved).",
          })}
        >
          <Switch
            id="games-seed-remove-data"
            checked={seedRemoveData}
            onChange={(e) => setSeedRemoveData(e.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.common.games.autoClearSetsLabel', {
            defaultValue: 'Auto-clear extracted cartridge sets',
          })}
          htmlFor="games-auto-clear-sets"
          help={t('settings.common.games.autoClearSetsHelp', {
            defaultValue:
              'After extracting only the wanted title(s) from a No-Intro cartridge full set, clean up unwanted files once seeding rules allow.',
          })}
        >
          <Switch
            id="games-auto-clear-sets"
            checked={autoClearSets}
            onChange={(e) => setAutoClearSets(e.target.checked)}
          />
        </Row>
      </Card>

      <Card
        title={t('settings.common.games.stuckTitle', { defaultValue: 'Stuck downloads' })}
        hint={t('settings.common.games.stuckHint', {
          defaultValue:
            "A torrent that stops moving is removed from the client, that release is never grabbed again for the game, and the next one is tried. Its data goes too only when it was dead, not just slow, and nothing else uses it. Time SoulSync isn't running never counts. 0 turns a rule off.",
        })}
      >
        <Row
          label={t('settings.common.games.stallMetaLabel', {
            defaultValue: 'No metadata after (minutes)',
          })}
          htmlFor="games-stall-meta"
          help={t('settings.common.games.stallMetaHelp', {
            defaultValue: "A magnet that hasn't found its torrent's metadata by then is dead.",
          })}
          field
        >
          <NumberField
            id="games-stall-meta"
            min={0}
            step={5}
            value={stallMeta}
            onChange={(e) => setStallMeta(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label={t('settings.common.games.stallDeadLabel', {
            defaultValue: 'Dead or too slow after (minutes)',
          })}
          htmlFor="games-stall-dead"
          help={t('settings.common.games.stallDeadHelp', {
            defaultValue:
              'No seeds or peers, or too slow on average, for this long. A torrent with peers and data coming in is never given up on.',
          })}
          field
        >
          <NumberField
            id="games-stall-dead"
            min={0}
            step={5}
            value={stallDead}
            onChange={(e) => setStallDead(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label={t('settings.common.games.stallKbpsLabel', {
            defaultValue: 'Too slow under (KB/s)',
          })}
          htmlFor="games-stall-kbps"
          help={t('settings.common.games.stallKbpsHelp', {
            defaultValue:
              "Averaged over the whole stretch, so a trickle doesn't keep a dead torrent alive.",
          })}
          field
        >
          <NumberField
            id="games-stall-kbps"
            min={0}
            step={1}
            value={stallKbps}
            onChange={(e) => setStallKbps(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label={t('settings.common.games.stallEtaLabel', {
            defaultValue: 'Too slow if it would take over (days)',
          })}
          htmlFor="games-stall-eta"
          help={t('settings.common.games.stallEtaHelp', {
            defaultValue:
              'At its average speed, with no peers to count on. 0 = off (the default); never for a full set.',
          })}
          field
        >
          <NumberField
            id="games-stall-eta"
            min={0}
            step={1}
            value={stallEtaDays}
            onChange={(e) => setStallEtaDays(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
        <Row
          label={t('settings.common.games.stallAttemptsLabel', {
            defaultValue: 'Releases to try per search',
          })}
          htmlFor="games-stall-attempts"
          help={t('settings.common.games.stallAttemptsHelp', {
            defaultValue:
              'After this many stuck releases the game goes back to the wishlist, waiting for a new release. The next scheduled search tries again.',
          })}
          field
        >
          <NumberField
            id="games-stall-attempts"
            min={0}
            max={50}
            step={1}
            value={stallAttempts}
            onChange={(e) => setStallAttempts(Math.max(0, Number(e.target.value) || 0))}
          />
        </Row>
      </Card>

      <Card
        title={t('settings.common.games.datTitle', {
          defaultValue: 'DAT verification & acquisition invariants',
        })}
        hint={t('settings.common.games.datHint', {
          defaultValue: 'Enforced automatically on every wishlist grab and manual release grab.',
        })}
      >
        <Row
          label={t('settings.common.games.datGateLabel', {
            defaultValue: 'DAT hash verification gate',
          })}
          help={t('settings.common.games.datGateHelp', {
            defaultValue:
              'Every acquired ROM is hashed against No-Intro / Redump before filing. Failed hashes auto-retry the next source in your Download Hierarchy.',
          })}
        >
          <Tag accent>{t('settings.common.games.alwaysOn', { defaultValue: 'Always on' })}</Tag>
        </Row>
        <Row
          label={t('settings.common.games.cartVsDiscLabel', {
            defaultValue: 'Cartridge sets vs disc systems',
          })}
          help={t('settings.common.games.cartVsDiscHelp', {
            defaultValue:
              'Cartridge systems extract only wanted titles from full sets; disc systems (PS1 / PS2 / GameCube) search single titles only.',
          })}
        >
          <Tag>{t('settings.common.games.bySystem', { defaultValue: 'Automatic by system' })}</Tag>
        </Row>
        <Row
          label={t('settings.common.games.sourceOrderLabel', {
            defaultValue: 'Download source order',
          })}
          help={t('settings.common.games.sourceOrderHelp', {
            defaultValue:
              'Priority across Torrent, Usenet and Soulseek is configured in Downloads → Sources → Games.',
          })}
        >
          <Btn small kind="ghost" onClick={() => nav.go('downloads', 'sources', { kind: 'games' })}>
            {t('settings.common.games.openSources', { defaultValue: 'Open Sources' })}
          </Btn>
        </Row>
      </Card>

      <NotRead snap={snap} />
      <div className={s.saveRow}>
        <Btn
          kind="primary"
          busy={snap.saving}
          // the whole card is sent, so not before it was read (#3173)
          disabled={!snap.setup}
          onClick={() =>
            void gamesSettingsStore.save({
              seed_ratio_goal: seedRatio,
              seed_time_goal_hours: seedHours,
              seed_remove_data: seedRemoveData,
              auto_clear_extracted_sets: autoClearSets,
              stall_metadata_minutes: stallMeta,
              stall_dead_minutes: stallDead,
              stall_min_kbps: stallKbps,
              stall_max_eta_days: stallEtaDays,
              stall_max_attempts: stallAttempts,
            })
          }
        >
          {t('settings.common.games.savePolicies', { defaultValue: 'Save Games policies' })}
        </Btn>
      </div>
    </div>
  );
}

/* ── Quality > Games ─────────────────────────────────────────────────────── */

export function GamesQualityView({ open }: { open: boolean }) {
  const { t } = useTranslation();
  const snap = useGamesSettings(open);
  const play = snap.setup?.play;
  const acq = snap.setup?.acquisition;

  const [regionOrder, setRegionOrder] = useState('USA,World,Europe,Japan');
  const [discFormat, setDiscFormat] = useState('chd');
  const [maxSessions, setMaxSessions] = useState(2);
  const [runAhead, setRunAhead] = useState(true);
  const [streamRes, setStreamRes] = useState('1080');
  const [remotePlayQuality, setRemotePlayQuality] = useState<'auto' | 'standard' | 'high' | 'max'>(
    'auto',
  );
  const [remotePlayFps, setRemotePlayFps] = useState('60');
  const [remotePlayRes, setRemotePlayRes] = useState('0');
  const [remotePlayHdr, setRemotePlayHdr] = useState(true);
  const [remotePlaySurround, setRemotePlaySurround] = useState(true);
  const [highQuality, setHighQuality] = useState(false);
  const [enhanced, setEnhanced] = useState(true);
  const [intro, setIntro] = useState(true);

  useEffect(() => {
    if (acq) {
      setRegionOrder(acq.region_preference_order || 'USA,World,Europe,Japan');
      setDiscFormat(acq.disc_format_preference || 'chd');
    }
    if (play) {
      setMaxSessions(play.max_concurrent_sessions ?? 2);
      setRunAhead(play.default_run_ahead_tier1 ?? true);
      setStreamRes(String(play.stream_resolution ?? 1080));
      setRemotePlayQuality(play.remote_play_quality ?? 'auto');
      setRemotePlayFps(String(play.remote_play_fps ?? 60));
      setRemotePlayRes(String(play.remote_play_resolution ?? 0));
      setRemotePlayHdr(play.remote_play_hdr ?? true);
      setRemotePlaySurround(play.remote_play_surround ?? true);
      setHighQuality(play.high_quality_stream ?? false);
      setEnhanced(play.enhanced_graphics ?? true);
      setIntro(play.console_intro ?? true);
    }
  }, [
    acq?.region_preference_order,
    acq?.disc_format_preference,
    play?.max_concurrent_sessions,
    play?.default_run_ahead_tier1,
    play?.stream_resolution,
    play?.remote_play_quality,
    play?.remote_play_fps,
    play?.remote_play_resolution,
    play?.remote_play_hdr,
    play?.remote_play_surround,
    play?.high_quality_stream,
    play?.enhanced_graphics,
    play?.console_intro,
  ]);

  if (!open) return null;

  return (
    <div className={s.cards} data-games-settings="quality">
      <Card
        title={t('settings.common.games.releasePrefTitle', {
          defaultValue: 'Release preference & upgrades',
        })}
        hint={t('settings.common.games.releasePrefHint', {
          defaultValue:
            'Controls which region dumps and disc image formats SoulSync prefers when ranking candidates and upgrading.',
        })}
      >
        <Row
          label={t('settings.common.games.regionOrderLabel', {
            defaultValue: 'Region preference order',
          })}
          htmlFor="games-region-order"
          help={t('settings.common.games.regionOrderHelp', {
            defaultValue:
              'Comma-separated priority used for wishlist ranking and 1G1R deduplication (e.g. USA,World,Europe,Japan).',
          })}
          field
        >
          <TextField
            id="games-region-order"
            value={regionOrder}
            onChange={(e) => setRegionOrder(e.target.value)}
            placeholder="USA,World,Europe,Japan"
          />
        </Row>
        <Row
          label={t('settings.common.games.discFormatLabel', {
            defaultValue: 'Preferred disc format',
          })}
          htmlFor="games-disc-format"
          help={t('settings.common.games.discFormatHelp', {
            defaultValue:
              'CHD is lossless compressed (~40–60% smaller than ISO/BIN-CUE) and triggers automatic upgrade checks on monitored disc titles.',
          })}
          field
        >
          <Select
            id="games-disc-format"
            value={discFormat}
            onChange={(e) => setDiscFormat(e.target.value)}
            options={[
              {
                value: 'chd',
                label: t('settings.common.games.optChd', {
                  defaultValue: 'CHD (lossless compressed — recommended)',
                }),
              },
              {
                value: 'iso',
                label: t('settings.common.games.optIso', {
                  defaultValue: 'ISO / BIN-CUE (uncompressed)',
                }),
              },
            ]}
          />
        </Row>
      </Card>

      <Card
        title={t('settings.common.games.playLatencyTitle', {
          defaultValue: 'Server-hosted play & latency',
        })}
        hint={t('settings.common.games.playLatencyHint', {
          defaultValue: 'Controls live server CPU budget and Tier 1 latency compensation.',
        })}
      >
        <Row
          label={t('settings.common.games.maxSessionsLabel', {
            defaultValue: 'Max concurrent play sessions',
          })}
          htmlFor="games-max-sessions"
          help={t('settings.common.games.maxSessionsHelp', {
            defaultValue:
              'Server CPU is the bottleneck. New sessions refuse cleanly when the cap is reached.',
          })}
          field
        >
          <NumberField
            id="games-max-sessions"
            min={1}
            max={16}
            value={maxSessions}
            onChange={(e) => setMaxSessions(Math.max(1, Number(e.target.value) || 1))}
          />
        </Row>
        <Row
          label={t('settings.common.games.runAheadLabel', {
            defaultValue: 'Tier 1 Run-Ahead default',
          })}
          htmlFor="games-run-ahead"
          help={t('settings.common.games.runAheadHelp', {
            defaultValue:
              'Runs 1–2 frames ahead on cartridge systems to cancel internal lag. Automatically disabled whenever more than one controller slot is bound.',
          })}
        >
          <Switch
            id="games-run-ahead"
            checked={runAhead}
            onChange={(e) => setRunAhead(e.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.common.games.streamQualityLabel', {
            defaultValue: 'Stream quality',
          })}
          htmlFor="games-stream-res"
          help={t('settings.common.games.streamQualityHelp', {
            defaultValue:
              'The picture a game streams at, and the bandwidth it takes. 1080p suits most screens and connections; 720p for a slow connection or a phone.',
          })}
          field
        >
          <Select
            id="games-stream-res"
            value={streamRes}
            onChange={(e) => setStreamRes(e.target.value)}
            options={[
              {
                value: '720',
                label: highQuality
                  ? t('settings.common.games.res720High', { defaultValue: '720p · 16 Mbps' })
                  : t('settings.common.games.res720', { defaultValue: '720p · 8 Mbps' }),
              },
              {
                value: '1080',
                label: highQuality
                  ? t('settings.common.games.res1080High', { defaultValue: '1080p · 35 Mbps' })
                  : t('settings.common.games.res1080', {
                      defaultValue: '1080p · 15 Mbps (recommended)',
                    }),
              },
              {
                value: '1440',
                label: highQuality
                  ? t('settings.common.games.res1440High', { defaultValue: '1440p · 55 Mbps' })
                  : t('settings.common.games.res1440', { defaultValue: '1440p · 25 Mbps' }),
              },
            ]}
          />
        </Row>
        <Row
          label={t('settings.common.games.highQualityLabel', {
            defaultValue: 'Wired LAN max quality',
          })}
          htmlFor="games-high-quality"
          help={t('settings.common.games.highQualityHelp', {
            defaultValue:
              'Recommended for wired Ethernet only — raises 3D ceilings to 35–55 Mbps and 2D retro to 16–22 Mbps (larger frames can add delivery delay on Wi-Fi).',
          })}
        >
          <Switch
            id="games-high-quality"
            checked={highQuality}
            onChange={(e) => setHighQuality(e.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.common.games.remotePlayQualityLabel', {
            defaultValue: 'Remote Play quality (LAN)',
          })}
          htmlFor="games-remote-play-quality"
          help={t('settings.common.games.remotePlayQualityHelp', {
            defaultValue:
              'Bitrate for PS5/PS4 and PC Remote Play on your local network, at 1080p. A 4K picture takes 2.4 times as much. Auto uses High (30 Mbps) when HEVC is negotiated and Standard (15 Mbps) otherwise. Remote (WAN) connections always stay within remote bandwidth caps.',
          })}
          field
        >
          <Select
            id="games-remote-play-quality"
            value={remotePlayQuality}
            onChange={(e) =>
              setRemotePlayQuality(e.target.value as 'auto' | 'standard' | 'high' | 'max')
            }
            options={[
              {
                value: 'auto',
                label: t('settings.common.games.rpAuto', {
                  defaultValue: 'Auto · 30 Mbps HEVC / 15 Mbps H.264 (1080p60)',
                }),
              },
              {
                value: 'standard',
                label: t('settings.common.games.rpStandard', {
                  defaultValue: 'Standard · 15 Mbps (1080p60)',
                }),
              },
              {
                value: 'high',
                label: t('settings.common.games.rpHigh', {
                  defaultValue: 'High · 30 Mbps (1080p60)',
                }),
              },
              {
                value: 'max',
                label: t('settings.common.games.rpMax', {
                  defaultValue: 'Max · 50 Mbps (1080p60, wired LAN)',
                }),
              },
            ]}
          />
        </Row>
        <Row
          label={t('settings.common.games.pcResLabel', {
            defaultValue: 'PC streaming picture',
          })}
          htmlFor="games-remote-play-res"
          help={t('settings.common.games.pcResHelp', {
            defaultValue:
              "The largest picture a gaming PC sends. Automatic matches the screen that's playing, up to 4K at home and 1080p over the internet. Pick a smaller one for an older graphics card or slow Wi-Fi. A PlayStation sends up to 1080p.",
          })}
          field
        >
          <Select
            id="games-remote-play-res"
            value={remotePlayRes}
            onChange={(e) => setRemotePlayRes(e.target.value)}
            options={[
              {
                value: '0',
                label: t('settings.common.games.pcResAuto', {
                  defaultValue: 'Automatic · matches the screen (recommended)',
                }),
              },
              {
                value: '2160',
                label: t('settings.common.games.pcRes4k', { defaultValue: 'Up to 4K' }),
              },
              {
                value: '1440',
                label: t('settings.common.games.pcRes1440', { defaultValue: 'Up to 1440p' }),
              },
              {
                value: '1080',
                label: t('settings.common.games.pcRes1080', { defaultValue: 'Up to 1080p' }),
              },
              {
                value: '720',
                label: t('settings.common.games.pcRes720', { defaultValue: 'Up to 720p' }),
              },
            ]}
          />
        </Row>
        <Row
          label={t('settings.common.games.pcFpsLabel', {
            defaultValue: 'PC streaming frame rate',
          })}
          htmlFor="games-remote-play-fps"
          help={t('settings.common.games.pcFpsHelp', {
            defaultValue:
              'The most frames a second a gaming PC sends. A screen that shows fewer gets fewer, and a PlayStation always sends 60. Above 60 the PC and the network both have more to do.',
          })}
          field
        >
          <Select
            id="games-remote-play-fps"
            value={remotePlayFps}
            onChange={(e) => setRemotePlayFps(e.target.value)}
            options={[
              {
                value: '60',
                label: t('settings.common.games.pcFps60', {
                  defaultValue: '60 frames a second (recommended)',
                }),
              },
              {
                value: '90',
                label: t('settings.common.games.pcFps90', { defaultValue: 'Up to 90' }),
              },
              {
                value: '120',
                label: t('settings.common.games.pcFps120', {
                  defaultValue: 'Up to 120 (fast screen, wired PC)',
                }),
              },
            ]}
          />
        </Row>
        <Row
          label={t('settings.common.games.hdrLabel', {
            defaultValue: 'HDR in PC and PS5 streaming',
          })}
          htmlFor="games-remote-play-hdr"
          help={t('settings.common.games.hdrHelp', {
            defaultValue:
              'Brighter lights and deeper colors in games that have HDR, on screens that show it. Any other screen gets the normal picture. While a PC streams in HDR, its own monitor switches to HDR too.',
          })}
        >
          <Switch
            id="games-remote-play-hdr"
            checked={remotePlayHdr}
            onChange={(e) => setRemotePlayHdr(e.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.common.games.surroundLabel', {
            defaultValue: 'Surround sound from a PC',
          })}
          htmlFor="games-remote-play-surround"
          help={t('settings.common.games.surroundHelp', {
            defaultValue:
              "5.1 or 7.1 sound where the player is connected to a receiver or a soundbar. Everywhere else it's stereo.",
          })}
        >
          <Switch
            id="games-remote-play-surround"
            checked={remotePlaySurround}
            onChange={(e) => setRemotePlaySurround(e.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.common.games.enhancedLabel', {
            defaultValue: 'Enhanced 3D graphics',
          })}
          htmlFor="games-enhanced"
          help={t('settings.common.games.enhancedHelp', {
            defaultValue:
              "3D games (PlayStation, N64, PS2, Dreamcast, GameCube, PSP) draw sharper than the console did, matched to the stream quality, and PlayStation polygons stop wobbling. Off draws them at the console's own resolution.",
          })}
        >
          <Switch
            id="games-enhanced"
            checked={enhanced}
            onChange={(e) => setEnhanced(e.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.common.games.introLabel', {
            defaultValue: 'Console start-up intro',
          })}
          htmlFor="games-intro"
          help={t('settings.common.games.introHelp', {
            defaultValue:
              "Play the console's own start-up (the PlayStation logo, the PS2 towers) before the game, as the real console does. Off goes straight to the game.",
          })}
        >
          <Switch id="games-intro" checked={intro} onChange={(e) => setIntro(e.target.checked)} />
        </Row>
        <Row
          label={t('settings.common.games.encodeLabel', {
            defaultValue: 'Stream encode profile',
          })}
          help={t('settings.common.games.encodeHelp', {
            defaultValue:
              'H.264 with no B-frames, encoded on the GPU where there is one (NVIDIA, AMD, Intel), 10 ms Opus audio for players, and AAC for watchers.',
          })}
        >
          <Tag accent>
            {t('settings.common.games.encodeTag', { defaultValue: 'H.264 · 0 B-frames' })}
          </Tag>
        </Row>
      </Card>

      <NotRead snap={snap} />
      <div className={s.saveRow}>
        <Btn
          kind="primary"
          busy={snap.saving}
          // the whole card is sent, so not before it was read (#3173)
          disabled={!snap.setup}
          onClick={() =>
            void gamesSettingsStore.save({
              region_preference_order: regionOrder.trim() || 'USA,World,Europe,Japan',
              disc_format_preference: discFormat,
              max_concurrent_sessions: maxSessions,
              default_run_ahead_tier1: runAhead,
              stream_resolution: Number(streamRes) || 1080,
              remote_play_quality: remotePlayQuality,
              remote_play_fps: Number(remotePlayFps) || 60,
              remote_play_resolution: Number(remotePlayRes) || 0,
              remote_play_hdr: remotePlayHdr,
              remote_play_surround: remotePlaySurround,
              high_quality_stream: highQuality,
              enhanced_graphics: enhanced,
              console_intro: intro,
            })
          }
        >
          {t('settings.common.games.saveQuality', {
            defaultValue: 'Save Games quality settings',
          })}
        </Btn>
      </div>
    </div>
  );
}

/* ── Library > Folders / Naming / Import > Games ─────────────────────────── */

function GamesPathField({
  id,
  value,
  savedValue,
  onChange,
  onCommit,
  placeholder,
  label,
  role,
  warn,
}: {
  id: string;
  value: string;
  savedValue: string;
  onChange: (next: string) => void;
  onCommit: (next: string) => void;
  placeholder: string;
  label: string;
  role?: 'input' | 'existing';
  warn?: string | null;
}) {
  const [locked, setLocked] = useState(true);
  const inputRef = useRef<HTMLInputElement | null>(null);

  return (
    <PathField
      id={id}
      value={value}
      onChange={onChange}
      placeholder={placeholder}
      locked={locked}
      onLock={(next) => {
        setLocked(next);
        if (!next) setTimeout(() => inputRef.current?.focus(), 0);
      }}
      check={warn ? { tone: 'warn', text: warn } : undefined}
      onCheck={(answer) => folderChecks.set(id, answer)}
      inputProps={{
        ...checkAttrs('games', label, role),
        ref: inputRef,
        onBlur: (event) => {
          const trimmed = event.currentTarget.value.trim();
          if (trimmed !== savedValue) {
            onCommit(trimmed);
          }
        },
      }}
    />
  );
}

function SharedDownloadFolderRow({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const download = text(settings.soulseek?.download_path) || './downloads';
  return (
    <Row
      wide
      label={t('settings.common.games.lib.sharedDownloadLabel', {
        defaultValue: 'Download folder, shared with Music',
      })}
      htmlFor="games-download-path"
      help={t('settings.common.games.lib.sharedDownloadHelp', {
        defaultValue: 'Point this at the same folder as your slskd, torrent and usenet clients.',
      })}
      more={t('settings.common.games.lib.sharedDownloadMore', {
        defaultValue:
          'It is the same setting as the Music and Video download folder, so it is locked here too: change it and Music/Video change with it. Each folder gets a live check under it: whether SoulSync can write there and how much room is left.',
      })}
    >
      <LibPath
        store={store}
        id="games-download-path"
        check={checkAttrs(
          'games',
          t('settings.common.games.lib.downloadFolderCheck', { defaultValue: 'Download folder' }),
          'input',
        )}
        placeholder="./downloads"
        value={download}
        onChange={(v) => store.set('soulseek', 'download_path', v)}
      />
    </Row>
  );
}

export function GamesLibraryFolders({
  store,
  open = false,
}: {
  store?: SettingsStore;
  open?: boolean;
}) {
  const { t } = useTranslation();
  const snap = useGamesSettings(open);
  const folders = snap.setup?.folders;
  const play = snap.setup?.play;

  const [libDir, setLibDir] = useState('');
  const [importDir, setImportDir] = useState('');
  const [biosDir, setBiosDir] = useState('');
  const [coresDir, setCoresDir] = useState('');
  const [savesDir, setSavesDir] = useState('');
  const [datDir, setDatDir] = useState('');

  useEffect(() => {
    if (folders) {
      setLibDir(folders.library_folder ?? '');
      setImportDir(folders.import_folder ?? '');
      setBiosDir(folders.bios_folder ?? '');
      setDatDir(folders.dat_folder ?? '');
    }
    if (play) {
      setCoresDir(play.cores_folder ?? '');
      setSavesDir(play.saves_folder ?? '');
    }
    if (open && snap.loaded) {
      refreshChecks('games');
    }
  }, [
    open,
    snap.loaded,
    folders?.library_folder,
    folders?.import_folder,
    folders?.bios_folder,
    folders?.dat_folder,
    play?.cores_folder,
    play?.saves_folder,
  ]);

  if (!open) return null;

  const commitField = (field: string, value: string) => {
    void gamesSettingsStore.save({ [field]: value }).then((ok) => {
      if (ok) refreshChecks('games');
    });
  };

  const looksSwapped =
    /(?:^|[/\\])bios[/\\]?$/i.test(libDir.trim()) ||
    /(?:^|[/\\])roms?[/\\]?$/i.test(biosDir.trim());
  const biosWithFiles = (snap.biosChecklist?.systems ?? snap.bios).filter(
    (b) => b.files.length > 0,
  );
  const biosReadyCount = biosWithFiles.filter((b) => b.ready).length;

  const swapFolders = () => {
    const prevLib = libDir;
    const prevBios = biosDir;
    setLibDir(prevBios);
    setBiosDir(prevLib);
    void gamesSettingsStore
      .save({ library_folder: prevBios.trim(), bios_folder: prevLib.trim() })
      .then((ok) => {
        if (ok) refreshChecks('games');
      });
  };

  return (
    <div className={s.cards} data-games-settings="library-folders">
      {looksSwapped ? (
        <Note
          action={
            <Btn small kind="primary" onClick={swapFolders}>
              {t('settings.common.games.lib.swapFoldersBtn', {
                defaultValue: 'Swap Library & BIOS folders',
              })}
            </Btn>
          }
        >
          <strong>
            {t('settings.common.games.lib.swapNoteStrong', {
              defaultValue: 'Double-check your folder paths:',
            })}
          </strong>{' '}
          {t('settings.common.games.lib.swapNoteBody', {
            defaultValue:
              'Your Games library folder looks like a BIOS folder (or your BIOS folder looks like a ROMs folder). Click Swap to fix them.',
          })}
        </Note>
      ) : null}

      <SectionLabel
        title={t('settings.common.games.lib.arriveTitle', {
          defaultValue: 'Where downloads arrive',
        })}
        hint={t('settings.common.games.lib.arriveHint', {
          defaultValue:
            'Files land here first, then are DAT hash-verified and filed into your Games library below',
        })}
      />
      <Card>
        {store ? <SharedDownloadFolderRow store={store} /> : null}
        <Row
          wide
          label={t('settings.common.games.lib.importFolderLabel', {
            defaultValue: 'Import folder',
          })}
          htmlFor="games-import-folder-setting"
          help={t('settings.common.games.lib.importFolderHelp', {
            defaultValue:
              'Optional. ROMs or disc images dropped here show on the Games Import page.',
          })}
          more={t('settings.common.games.lib.importFolderMore', {
            defaultValue:
              "They're hash-verified against No-Intro & Redump DAT catalogs and filed into your Games library with your naming template, exactly like a download. Keep it apart from the download folder.",
          })}
        >
          <GamesPathField
            id="games-import-folder-setting"
            label={t('settings.common.games.lib.importFolderLabel', {
              defaultValue: 'Import folder',
            })}
            role="input"
            value={importDir}
            savedValue={(folders?.import_folder ?? '').trim()}
            onChange={setImportDir}
            onCommit={(val) => commitField('import_folder', val)}
            placeholder="/app/games/import"
          />
        </Row>
      </Card>

      <SectionLabel
        title={t('settings.common.games.lib.librariesTitle', { defaultValue: 'Libraries' })}
        hint={t('settings.common.games.lib.librariesHint', {
          defaultValue:
            'Where verified ROMs, BIOS files, downloaded cores, and per-profile saves live',
        })}
      />
      <Card
        actions={
          biosWithFiles.length > 0 ? (
            <Btn small kind="ghost" onClick={() => nav.go('library', 'emulation')}>
              {t('settings.common.games.lib.openEmulationReady', {
                ready: biosReadyCount,
                total: biosWithFiles.length,
                defaultValue: 'Open Emulation & BIOS ({{ready}}/{{total}} ready)',
              })}
            </Btn>
          ) : undefined
        }
      >
        <Row
          wide
          label={t('settings.common.games.lib.gamesFolderLabel', {
            defaultValue: 'Games library folder (ROMs)',
          })}
          htmlFor="games-lib-folder"
          help={t('settings.common.games.lib.gamesFolderHelp', {
            defaultValue:
              'Where SoulSync stores verified ROMs and disc images organized by console.',
          })}
          warn={
            snap.loaded && !libDir.trim()
              ? t('settings.common.games.lib.gamesFolderWarn', {
                  defaultValue: 'No Games library folder is set yet.',
                })
              : undefined
          }
        >
          <GamesPathField
            id="games-lib-folder"
            label={t('settings.common.games.lib.gamesFolderField', {
              defaultValue: 'Games library folder',
            })}
            value={libDir}
            savedValue={(folders?.library_folder ?? '').trim()}
            onChange={setLibDir}
            onCommit={(val) => commitField('library_folder', val)}
            placeholder="/app/games/roms"
          />
        </Row>
        <Row
          wide
          label={t('settings.common.games.lib.biosRootLabel', {
            defaultValue: 'BIOS root folder',
          })}
          htmlFor="games-bios-folder"
          help={
            snap.biosChecklist
              ? snap.biosChecklist.folder_reachable
                ? t('settings.common.games.lib.biosHelpReachable', {
                    ready: biosReadyCount,
                    total: biosWithFiles.length,
                    defaultValue:
                      'Reachable · {{ready}} of {{total}} BIOS consoles verified. Put BIOS dumps directly in this folder, per-system subfolders, or .zips.',
                  })
                : snap.biosChecklist.configured
                  ? t('settings.common.games.lib.biosHelpUnreachable', {
                      defaultValue:
                        'Configured path is not reachable from the SoulSync server — check mounts/permissions.',
                    })
                  : t('settings.common.games.lib.biosHelpPlace', {
                      defaultValue:
                        'Place self-dumped BIOS files here (root, per-system subfolder, or .zip). SoulSync verifies by hash and never downloads BIOS files.',
                    })
              : t('settings.common.games.lib.biosHelpPlace', {
                  defaultValue:
                    'Place self-dumped BIOS files here (root, per-system subfolder, or .zip). SoulSync verifies by hash and never downloads BIOS files.',
                })
          }
        >
          <GamesPathField
            id="games-bios-folder"
            label={t('settings.common.games.lib.biosRootLabel', {
              defaultValue: 'BIOS root folder',
            })}
            role="existing"
            value={biosDir}
            savedValue={(folders?.bios_folder ?? '').trim()}
            onChange={setBiosDir}
            onCommit={(val) => commitField('bios_folder', val)}
            placeholder="/app/games/bios"
          />
        </Row>
        <Row
          wide
          label={t('settings.common.games.lib.coresFolderLabel', {
            defaultValue: 'Cores folder',
          })}
          htmlFor="games-cores-folder"
          help={t('settings.common.games.lib.coresFolderHelp', {
            defaultValue:
              'Optional — SoulSync stores downloaded cores in config/games_cores automatically unless you override it here.',
          })}
        >
          <GamesPathField
            id="games-cores-folder"
            label={t('settings.common.games.lib.coresFolderLabel', {
              defaultValue: 'Cores folder',
            })}
            value={coresDir}
            savedValue={(play?.cores_folder ?? '').trim()}
            onChange={setCoresDir}
            onCommit={(val) => commitField('cores_folder', val)}
            placeholder={t('settings.common.games.lib.coresPlaceholder', {
              defaultValue: 'Automatic (config/games_cores)',
            })}
          />
        </Row>
        <Row
          wide
          label={t('settings.common.games.lib.savesLabel', {
            defaultValue: 'Saves & states folder',
          })}
          htmlFor="games-saves-folder"
          help={t('settings.common.games.lib.savesHelp', {
            defaultValue:
              'Optional. In-game saves and save states go into games_saves in the data folder, unless you pick another one here.',
          })}
        >
          <GamesPathField
            id="games-saves-folder"
            label={t('settings.common.games.lib.savesField', { defaultValue: 'Saves folder' })}
            value={savesDir}
            savedValue={(play?.saves_folder ?? '').trim()}
            onChange={setSavesDir}
            onCommit={(val) => commitField('saves_folder', val)}
            placeholder={t('settings.common.games.lib.savesPlaceholder', {
              defaultValue: 'Automatic (games_saves in the data folder)',
            })}
          />
        </Row>
        <Row
          wide
          label={t('settings.common.games.lib.customDatLabel', {
            defaultValue: 'Custom DAT folder (optional)',
          })}
          htmlFor="games-dat-folder"
          help={t('settings.common.games.lib.customDatHelp', {
            defaultValue:
              'Standard DAT catalogs ship with SoulSync; point here only to ingest extra DATs.',
          })}
        >
          <GamesPathField
            id="games-dat-folder"
            label={t('settings.common.games.lib.customDatField', {
              defaultValue: 'Custom DAT folder',
            })}
            role="existing"
            value={datDir}
            savedValue={(folders?.dat_folder ?? '').trim()}
            onChange={setDatDir}
            onCommit={(val) => commitField('dat_folder', val)}
            placeholder={t('settings.common.games.lib.optionalPlaceholder', {
              defaultValue: 'Optional',
            })}
          />
        </Row>
      </Card>
    </div>
  );
}

const GAME_TEMPLATE_PH = '$system/$rom';

function applyGameColonRule(text: string, rule: string): string {
  switch (rule) {
    case 'space':
      return text.replace(/:\s*/g, ' ');
    case 'dash':
      return text.replace(/:\s*/g, '- ');
    case 'space_dash':
      return text.replace(/:\s*/g, ' - ');
    case 'underscore':
      return text.replace(/:\s*/g, '_');
    default:
      return text.replace(/:/g, '');
  }
}

function renderGameTemplatePreview(
  tpl: string,
  colonRule: string,
  sample: {
    system: string;
    system_name: string;
    game: string;
    title: string;
    region: string;
    revision: string;
    rom: string;
  },
): { folders: string[]; file: string } {
  const raw = (tpl || '').trim() || GAME_TEMPLATE_PH;
  const vars: Record<string, string> = {
    $system_name: applyGameColonRule(sample.system_name, colonRule),
    $system: sample.system,
    $game: applyGameColonRule(sample.game, colonRule),
    $title: applyGameColonRule(sample.title, colonRule),
    $region: sample.region,
    $revision: sample.revision,
    $rom: applyGameColonRule(sample.rom, colonRule),
  };
  let out = raw;
  for (const [k, v] of Object.entries(vars)) {
    out = out.split(k).join(v);
  }
  const parts = out
    .replace(/\\/g, '/')
    .split('/')
    .map((p) => p.trim())
    .filter(Boolean);
  if (parts.length === 0) return { folders: [sample.system], file: vars.$rom };
  return { folders: parts.slice(0, -1), file: parts[parts.length - 1] };
}

export function GamesLibraryNaming({ open = false }: { open?: boolean }) {
  const { t } = useTranslation();
  const snap = useGamesSettings(open);
  const acq = snap.setup?.acquisition;

  const [template, setTemplate] = useState(GAME_TEMPLATE_PH);
  const [colonRule, setColonRule] = useState('delete');

  useEffect(() => {
    if (acq) {
      setTemplate(acq.organization_template || GAME_TEMPLATE_PH);
      setColonRule(acq.colon_replacement || 'delete');
    }
  }, [acq?.organization_template, acq?.colon_replacement]);

  if (!open) return null;

  const commitTemplate = () => {
    const next = template.trim() || GAME_TEMPLATE_PH;
    if (next !== template) setTemplate(next);
    if (next !== (acq?.organization_template || GAME_TEMPLATE_PH)) {
      void gamesSettingsStore.save({ organization_template: next });
    }
  };

  const changeColon = (next: string) => {
    setColonRule(next);
    void gamesSettingsStore.save({ colon_replacement: next });
  };

  const resetDefaults = () => {
    setTemplate(GAME_TEMPLATE_PH);
    setColonRule('delete');
    void gamesSettingsStore.save({
      organization_template: GAME_TEMPLATE_PH,
      colon_replacement: 'delete',
    });
  };

  const romPreview = renderGameTemplatePreview(template, colonRule, {
    system: 'snes',
    system_name: 'Super Nintendo',
    game: 'Legend of Zelda: A Link to the Past (USA)',
    title: 'Legend of Zelda: A Link to the Past',
    region: 'USA',
    revision: 'Rev 1',
    rom: 'Legend of Zelda: A Link to the Past (USA).sfc',
  });

  const discPreview = renderGameTemplatePreview(template, colonRule, {
    system: 'psx',
    system_name: 'Sony PlayStation',
    game: 'Final Fantasy VII (USA)',
    title: 'Final Fantasy VII',
    region: 'USA',
    revision: 'Disc 1',
    rom: 'Final Fantasy VII (USA) (Disc 1).chd',
  });

  return (
    <div className={s.cards} data-games-settings="library-naming">
      <SectionLabel
        title={t('settings.common.games.lib.templatesTitle', { defaultValue: 'Path templates' })}
        hint={t('settings.common.games.lib.templatesHint', {
          defaultValue: 'Folders split on /, the last part is the file name',
        })}
        action={
          <Btn kind="ghost" small icon="undo" onClick={resetDefaults}>
            {t('settings.common.games.lib.resetDefaults', { defaultValue: 'Reset to defaults' })}
          </Btn>
        }
      />
      <Card>
        <Row
          stack
          label={t('settings.common.games.lib.romTemplateLabel', {
            defaultValue: 'Game ROM path template',
          })}
          htmlFor="games-org-template"
          help={t('settings.common.games.lib.romTemplateHelp', {
            defaultValue:
              'Filled in with Legend of Zelda: A Link to the Past (USA) as the example.',
          })}
          more={t('settings.common.games.lib.romTemplateMore', {
            defaultValue:
              'Variables: $system (snes), $system_name (Super Nintendo), $game, $title, $region (USA), $revision (Rev 1), $rom (canonical DAT filename with extension).',
          })}
        >
          <div onBlur={commitTemplate}>
            <TemplateField
              id="games-org-template"
              value={template}
              onChange={setTemplate}
              placeholder={GAME_TEMPLATE_PH}
              preview={romPreview}
            />
          </div>
        </Row>

        <Row
          label={t('settings.common.games.lib.colonsLabel', { defaultValue: 'Colons in titles' })}
          htmlFor="games-colon-rule"
          help={t('settings.common.games.lib.colonsHelp', {
            defaultValue:
              "File systems don't allow a colon, so it is replaced in game titles and folder names.",
          })}
        >
          <Select
            id="games-colon-rule"
            value={colonRule}
            onChange={(e) => changeColon(e.target.value)}
            options={[
              {
                value: 'delete',
                label: t('settings.common.games.lib.colonDelete', {
                  defaultValue: 'Delete (Legend of Zelda A Link to the Past)',
                }),
              },
              {
                value: 'space',
                label: t('settings.common.games.lib.colonSpace', {
                  defaultValue: 'Space (Legend of Zelda A Link to the Past)',
                }),
              },
              {
                value: 'space_dash',
                label: t('settings.common.games.lib.colonSpaceDash', {
                  defaultValue: 'Space dash space (Legend of Zelda - A Link to the Past)',
                }),
              },
              {
                value: 'dash',
                label: t('settings.common.games.lib.colonDash', {
                  defaultValue: 'Dash (Legend of Zelda- A Link to the Past)',
                }),
              },
              {
                value: 'underscore',
                label: t('settings.common.games.lib.colonUnderscore', {
                  defaultValue: 'Underscore (Legend of Zelda_A Link to the Past)',
                }),
              },
            ]}
          />
        </Row>

        <Row
          label={t('settings.common.games.lib.discLayoutLabel', {
            defaultValue: 'Disc & multi-disc layout',
          })}
          help={t('settings.common.games.lib.discLayoutHelp', {
            example: `${discPreview.folders.join('/')}/${discPreview.file}`,
            defaultValue:
              'Multi-disc games (e.g. {{example}}) automatically get a unified .m3u playlist alongside their discs so memory-card saves stay shared.',
          })}
        >
          <Tag accent>
            {t('settings.common.games.lib.autoM3u', { defaultValue: 'Automatic .m3u' })}
          </Tag>
        </Row>

        <Row
          label={t('settings.common.games.lib.canonicalLabel', {
            defaultValue: 'Verified-only canonical DAT names',
          })}
          help={t('settings.common.games.lib.canonicalHelp', {
            defaultValue:
              'Unverified dumps, hacks, bad dumps and fan translations are classified separately and never filed under canonical DAT names.',
          })}
        >
          <Tag accent>{t('settings.common.games.lib.enforced', { defaultValue: 'Enforced' })}</Tag>
        </Row>
      </Card>
    </div>
  );
}

export function GamesLibraryArtwork({ open = false }: { open?: boolean }) {
  const { t } = useTranslation();
  const snap = useGamesSettings(open);
  const cfg = snap.setup?.configured;
  if (!open) return null;
  return (
    <div className={s.cards} data-games-settings="library-tags">
      <Card
        title={t('settings.common.games.lib.metaTitle', {
          defaultValue: 'Games metadata & artwork waterfall',
        })}
        hint={t('settings.common.games.lib.metaHint', {
          defaultValue:
            'Every verified catalog title is enriched automatically in priority order and cached locally.',
        })}
      >
        <Row
          label={t('settings.common.games.lib.metaProviderLabel', {
            defaultValue: 'Metadata provider (IGDB)',
          })}
          help={t('settings.common.games.lib.metaProviderHelp', {
            defaultValue:
              'Provides summaries, storylines, genres, ratings, ESRB/PEGI age ratings, screenshots, trailers and co-op player counts.',
          })}
        >
          <Tag accent={Boolean(cfg?.igdb)}>
            {cfg?.igdb
              ? t('settings.common.games.lib.connected', { defaultValue: 'Connected' })
              : t('settings.common.games.lib.required', { defaultValue: 'Required' })}
          </Tag>
        </Row>
        <Row
          label={t('settings.common.games.lib.artworkLabel', {
            defaultValue: 'Primary artwork (ScreenScraper)',
          })}
          help={t('settings.common.games.lib.artworkHelp', {
            defaultValue:
              'Matched by exact ROM SHA-1/MD5/CRC32 hash for boxart, 3D covers, wheels, screenshots and title screens.',
          })}
        >
          <Tag accent={Boolean(cfg?.screenscraper)}>
            {cfg?.screenscraper
              ? t('settings.common.games.lib.connected', { defaultValue: 'Connected' })
              : t('settings.common.games.lib.required', { defaultValue: 'Required' })}
          </Tag>
        </Row>
        <Row
          label={t('settings.common.games.lib.fallbacksLabel', {
            defaultValue: 'Artwork fallbacks',
          })}
          help={t('settings.common.games.lib.fallbacksHelp', {
            defaultValue:
              'Falls back to Libretro thumbnail packs and IGDB covers automatically whenever ScreenScraper has no asset.',
          })}
        >
          <Tag>ScreenScraper → Libretro → IGDB</Tag>
        </Row>
        <Row
          label={t('settings.common.games.lib.manageCredsLabel', {
            defaultValue: 'Manage credentials',
          })}
          help={t('settings.common.games.lib.manageCredsHelp', {
            defaultValue: 'Update Twitch IGDB or ScreenScraper credentials in Connections → Games.',
          })}
        >
          <Btn small kind="ghost" onClick={() => nav.go('connections', 'games')}>
            {t('settings.common.games.lib.openConnections', { defaultValue: 'Open Connections' })}
          </Btn>
        </Row>
      </Card>
    </div>
  );
}

export function GamesLibraryImport({ open = false }: { open?: boolean }) {
  const { t } = useTranslation();
  const snap = useGamesSettings(open);
  const savedSkip = snap.setup?.acquisition?.scan_exclusions ?? '';
  const [skip, setSkip] = useState(savedSkip);
  useEffect(() => setSkip(savedSkip), [savedSkip]);
  if (!open) return null;
  const commitSkip = () => {
    if (skip.trim() !== savedSkip.trim())
      void gamesSettingsStore.save({ scan_exclusions: skip.trim() });
  };
  const datSystems = snap.setup?.dat?.systems ?? [];
  return (
    <div className={s.cards} data-games-settings="library-import">
      <Card
        title={t('settings.common.games.lib.datImportTitle', {
          defaultValue: 'DAT verification & ROM import',
        })}
        hint={t('settings.common.games.lib.datImportHint', {
          defaultValue:
            'Every imported or downloaded ROM is hashed (SHA-1 / MD5 / CRC32) against shipped No-Intro and Redump DAT catalogs before filing.',
        })}
      >
        <Row
          label={t('settings.common.games.lib.shippedDatLabel', {
            defaultValue: 'Shipped DAT catalogs',
          })}
          help={t('settings.common.games.lib.shippedDatHelp', {
            defaultValue:
              'Included automatically with SoulSync — no external DAT accounts required.',
          })}
        >
          <Tag accent={datSystems.length > 0}>
            {datSystems.length > 0
              ? t('settings.common.games.lib.datSystemsLoaded', {
                  count: datSystems.length,
                  defaultValue: '{{count}} systems loaded',
                })
              : t('settings.common.games.lib.ready', { defaultValue: 'Ready' })}
          </Tag>
        </Row>
        <Row
          label={t('settings.common.games.lib.strictHashLabel', {
            defaultValue: 'Strict hash verification',
          })}
          help={t('settings.common.games.lib.strictHashHelp', {
            defaultValue:
              'Bad dumps, hacks, trained ROMs and fan translations are classified separately and never filed as verified retail dumps.',
          })}
        >
          <Tag accent>{t('settings.common.games.lib.enforced', { defaultValue: 'Enforced' })}</Tag>
        </Row>
        <Row
          stack
          label={t('settings.common.games.lib.skipLabel', { defaultValue: 'Skip during scans' })}
          htmlFor="games-scan-exclusions"
          help={t('settings.common.games.lib.skipHelp', {
            defaultValue:
              'Artwork, video, manual and NAS folders (images, videos, manuals, @eaDir, #recycle) and picture, video and document files are always skipped. Add your own here, separated by commas.',
          })}
          more={t('settings.common.games.lib.skipMore', {
            defaultValue:
              'A folder name (extras), a path pattern from the scanned folder (snes/media/*), or an extension (.lnk). Skipped files are never opened, moved or counted.',
          })}
        >
          <TextField
            id="games-scan-exclusions"
            full
            value={skip}
            onChange={(e) => setSkip(e.target.value)}
            onBlur={commitSkip}
            placeholder="extras, snes/beta, .lnk"
          />
        </Row>
        <Row
          label={t('settings.common.games.lib.coresBiosLabel', {
            defaultValue: 'Emulator cores & BIOS files',
          })}
          help={t('settings.common.games.lib.coresBiosHelp', {
            defaultValue:
              'Download libretro cores and verify or upload your own console BIOS dumps.',
          })}
        >
          <Btn small kind="ghost" onClick={() => nav.go('library', 'emulation')}>
            {t('settings.common.games.lib.openEmulation', {
              defaultValue: 'Open Emulation & BIOS',
            })}
          </Btn>
        </Row>
      </Card>
    </div>
  );
}

function biosStatusLabel(status: string): string {
  switch (status) {
    case 'verified':
      return i18nT('settings.common.games.emu.biosVerified', { defaultValue: 'Verified' });
    case 'not_required':
      return i18nT('settings.common.games.emu.biosOptional', { defaultValue: 'Optional' });
    case 'present_but_wrong':
      return i18nT('settings.common.games.emu.biosWrongHash', { defaultValue: 'Wrong hash' });
    case 'folder_unreachable':
      return i18nT('settings.common.games.emu.biosFolderUnset', { defaultValue: 'Folder unset' });
    default:
      return i18nT('settings.common.games.emu.biosMissing', { defaultValue: 'Missing' });
  }
}

/**
 * The game host: the program that runs a game and streams it (play is
 * server-hosted). The Docker image has it built in; a Windows server installs
 * the build made for its own version here, in one click.
 */
function GameHostCard() {
  const { t } = useTranslation();
  const [host, setHost] = useState<GameHostStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = () => {
    fetchGameHost()
      .then((h) => {
        setHost(h);
        setError(null);
      })
      .catch((e: unknown) =>
        setError(
          e instanceof Error
            ? e.message
            : t('settings.common.games.emu.hostCheckError', {
                defaultValue: "Couldn't check the game host.",
              }),
        ),
      );
  };
  useEffect(load, []);
  const install = () => {
    setBusy(true);
    setError(null);
    installGameHost()
      .then(setHost)
      .catch((e: unknown) =>
        setError(
          e instanceof Error
            ? e.message
            : t('settings.common.games.emu.hostInstallError', {
                defaultValue: 'The install failed.',
              }),
        ),
      )
      .finally(() => setBusy(false));
  };
  const ready = Boolean(host?.installed) && !host?.outdated;
  return (
    <Card
      title={t('settings.common.games.emu.hostTitle', { defaultValue: 'Game host' })}
      hint={t('settings.common.games.emu.hostHint', {
        defaultValue: 'Runs each game on this server and streams it to your screen. Play needs it.',
      })}
      actions={
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <Tag accent={ready}>
            {!host
              ? t('settings.common.games.emu.checking', { defaultValue: 'Checking…' })
              : !host.installed
                ? t('settings.common.games.emu.notInstalled', { defaultValue: 'Not installed' })
                : host.outdated
                  ? t('settings.common.games.emu.updateReady', { defaultValue: 'Update ready' })
                  : t('settings.common.games.emu.ready', { defaultValue: 'Ready' })}
          </Tag>
          {host?.can_install && (!host.installed || host.outdated) ? (
            <Btn small kind="primary" busy={busy} onClick={install}>
              {busy
                ? t('settings.common.games.emu.installing', { defaultValue: 'Installing…' })
                : host.installed
                  ? t('settings.common.games.emu.updateHost', {
                      defaultValue: 'Update game host',
                    })
                  : t('settings.common.games.emu.installHost', {
                      defaultValue: 'Install game host',
                    })}
            </Btn>
          ) : null}
          <Btn small onClick={load}>
            {t('settings.common.games.emu.recheck', { defaultValue: 'Recheck' })}
          </Btn>
        </div>
      }
    >
      <div
        style={{
          padding: '12px 16px 16px',
          fontSize: 12.5,
          color: 'var(--text-secondary)',
          lineHeight: 1.5,
        }}
      >
        {error ? (
          <span role="alert" style={{ color: 'var(--danger)' }}>
            {error}
          </span>
        ) : !host ? (
          t('settings.common.games.emu.hostChecking', {
            defaultValue: 'Checking for the game host…',
          })
        ) : ready ? (
          host.vulkan === false ? (
            t('settings.common.games.emu.hostReadyNoVulkan', {
              defaultValue:
                "Ready: games play on this server. It has no Vulkan, so Xbox 360 games can't start and PS3 and Xbox games draw through OpenGL.",
            })
          ) : (
            t('settings.common.games.emu.hostReady', {
              defaultValue: 'Ready: games play on this server.',
            })
          )
        ) : host.installed && host.outdated ? (
          host.installed_fingerprint ? (
            t('settings.common.games.emu.hostOutdated', {
              defaultValue:
                'This game host was built for another version of SoulSync. Update it so the two match.',
            })
          ) : (
            t('settings.common.games.emu.hostVersionUnknown', {
              defaultValue:
                "This game host's version can't be checked (it was built by hand or before versions were stamped). Update it to the one made for this SoulSync.",
            })
          )
        ) : host.can_install ? (
          t('settings.common.games.emu.hostInstallInfo', {
            defaultValue:
              'Install downloads the game host built for this version of SoulSync (about 60 MB) and checks it before putting it in place.',
          })
        ) : (
          t('settings.common.games.emu.hostManualInstall', {
            defaultValue:
              "This server can't install it in one click. The Docker image has it built in; on Linux, build it with make in services/emu_host.",
          })
        )}
      </div>
    </Card>
  );
}

const RemoteBridgeCard = lazy(() => import('./remote-bridge-card'));

export function GamesEmulationAndBios({ open = false }: { open?: boolean }) {
  const { t } = useTranslation();
  const snap = useGamesSettings(open);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [coreFilter, setCoreFilter] = useState<'all' | 'installed' | 'missing'>('all');
  const [managing, setManaging] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(() => new Set());

  if (!open) return null;

  const checklist = snap.biosChecklist;
  const biosSystems = (checklist?.systems ?? snap.bios).filter((b) => b.files.length > 0);
  const readyCount = biosSystems.filter((b) => b.ready).length;
  const unrecognized = checklist?.unrecognized_files ?? [];
  const biosConfigured = Boolean(checklist?.configured ?? snap.setup?.folders?.bios_folder);
  const biosReachable = Boolean(checklist?.folder_reachable);

  const handleFiles = (list: FileList | null) => {
    if (!list || list.length === 0) return;
    void gamesSettingsStore.uploadBios(Array.from(list));
  };

  const chdman = snap.chdman;

  return (
    <div className={s.cards} data-games-settings="library-emulation">
      <GameHostCard />
      <Suspense fallback={null}>
        <RemoteBridgeCard />
      </Suspense>
      <Card
        title={t('settings.common.games.emu.chdmanTitle', { defaultValue: 'Disc tools (chdman)' })}
        hint={t('settings.common.games.emu.chdmanHint', {
          defaultValue:
            'Verifies compressed .chd disc images (PlayStation, PS2, Dreamcast, Saturn, Sega CD, PSP) against Redump DATs and converts loose ISO/BIN discs into lossless CHD.',
        })}
        actions={
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <Tag accent={Boolean(chdman?.installed)}>
              {chdman
                ? chdman.installed
                  ? chdman.version
                    ? t('settings.common.games.emu.chdmanReadyVersion', {
                        version: chdman.version,
                        defaultValue: 'Ready · v{{version}}',
                      })
                    : t('settings.common.games.emu.ready', { defaultValue: 'Ready' })
                  : t('settings.common.games.emu.notInstalled', { defaultValue: 'Not installed' })
                : snap.loading
                  ? t('settings.common.games.emu.checking', { defaultValue: 'Checking…' })
                  : t('settings.common.games.emu.unavailable', { defaultValue: 'Unavailable' })}
            </Tag>
            {chdman?.installed && chdman.source ? (
              <Tag>
                {chdman.source === 'managed'
                  ? t('settings.common.games.emu.sourceManaged', {
                      defaultValue: 'SoulSync managed',
                    })
                  : t('settings.common.games.emu.sourcePath', { defaultValue: 'System PATH' })}
              </Tag>
            ) : null}
            {chdman && !chdman.installed && chdman.can_install ? (
              <Btn
                small
                kind="primary"
                busy={snap.installingChdman}
                onClick={() => void gamesSettingsStore.installChdman()}
              >
                {snap.installingChdman
                  ? t('settings.common.games.emu.downloadingChdman', {
                      defaultValue: 'Downloading chdman…',
                    })
                  : t('settings.common.games.emu.downloadChdman', {
                      defaultValue: 'Download chdman',
                    })}
              </Btn>
            ) : null}
            <Btn small busy={snap.loading} onClick={() => void gamesSettingsStore.load(true)}>
              {t('settings.common.games.emu.recheck', { defaultValue: 'Recheck' })}
            </Btn>
          </div>
        }
      >
        <div
          style={{ padding: '12px 16px 16px', display: 'flex', flexDirection: 'column', gap: 10 }}
        >
          <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', lineHeight: 1.5 }}>
            {chdman?.installed
              ? t('settings.common.games.emu.chdmanReadyText', {
                  defaultValue:
                    'chdman is ready — Redump .chd disc verification and ISO/BIN → CHD conversion are enabled automatically.',
                })
              : chdman?.can_install
                ? t('settings.common.games.emu.chdmanCanInstallText', {
                    defaultValue:
                      'Click Download chdman above to fetch the official MAME release and extract only chdman.exe into config/tools/. Docker installs include mame-tools automatically.',
                  })
                : chdman?.install_hint
                  ? t('settings.common.games.emu.chdmanInstallHint', {
                      defaultValue: 'Install mame-tools on this host to enable .chd verification: ',
                    })
                  : t('settings.common.games.emu.chdmanChecking', {
                      defaultValue: 'Checking whether chdman is available on this server…',
                    })}
            {chdman && !chdman.installed && !chdman.can_install && chdman.install_hint ? (
              <code>{chdman.install_hint}</code>
            ) : null}
          </div>
          {snap.chdmanError ? <Note>{snap.chdmanError}</Note> : null}
        </div>
      </Card>

      <Card
        title={t('settings.common.games.emu.biosTitle', { defaultValue: 'BIOS verification' })}
        hint={t('settings.common.games.emu.biosHint', {
          defaultValue:
            'SoulSync never downloads or links to BIOS files. Drop your self-dumped BIOS files anywhere inside your BIOS folder (root, system subfolder, or .zip) — or upload them directly below.',
        })}
        actions={
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <Tag accent={biosReachable}>
              {biosReachable
                ? t('settings.common.games.emu.biosReadyCount', {
                    ready: readyCount,
                    total: biosSystems.length,
                    defaultValue: '{{ready}} / {{total}} ready',
                  })
                : biosConfigured && !checklist
                  ? t('settings.common.games.emu.checkingBios', { defaultValue: 'Checking BIOS…' })
                  : biosConfigured
                    ? t('settings.common.games.emu.folderUnreachable', {
                        defaultValue: 'Folder unreachable',
                      })
                    : t('settings.common.games.emu.folderNotSet', {
                        defaultValue: 'Folder not set',
                      })}
            </Tag>
            {checklist?.needs_organize ? (
              <Btn
                small
                busy={snap.organizingBios}
                onClick={() => void gamesSettingsStore.organizeBios()}
              >
                {t('settings.common.games.emu.organizeBtn', {
                  defaultValue: 'Organize into subfolders',
                })}
              </Btn>
            ) : null}
            <Btn small busy={snap.loading} onClick={() => void gamesSettingsStore.load(true)}>
              {t('settings.common.games.emu.rescanBtn', { defaultValue: 'Rescan folder' })}
            </Btn>
            <Btn small kind="ghost" onClick={() => nav.go('library', 'folders')}>
              {t('settings.common.games.emu.changeFolderBtn', { defaultValue: 'Change folder' })}
            </Btn>
          </div>
        }
      >
        <div
          style={{ padding: '12px 16px 16px', display: 'flex', flexDirection: 'column', gap: 14 }}
        >
          {snap.setup?.folders?.bios_folder ? (
            <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
              {t('settings.common.games.emu.scanning', { defaultValue: 'Scanning:' })}{' '}
              <code>{snap.setup.folders.bios_folder}</code>
            </div>
          ) : null}
          <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', lineHeight: 1.5 }}>
            {t('settings.common.games.emu.biosNotePs3Needs', {
              defaultValue: 'PS3 (RPCS3) needs',
            })}{' '}
            <code>PS3UPDAT.PUP</code>
            {t('settings.common.games.emu.biosNoteXboxNeeds', {
              defaultValue: ', the PS3 system software update file. Original Xbox (xemu) needs',
            })}{' '}
            <code>mcpx_1.0.bin</code>
            {t('settings.common.games.emu.biosNoteBytesAnd', {
              defaultValue: ' (512 bytes) and',
            })}{' '}
            <code>Complex_4627v1.03.bin</code>
            {t('settings.common.games.emu.biosNoteMibAn', {
              defaultValue: ' (256 KiB or 1 MiB); an',
            })}{' '}
            <code>xbox_hdd.qcow2</code>
            {t('settings.common.games.emu.biosNoteRest', {
              defaultValue:
                ' is optional. These are checked by name, size and header, not by hash, so they show no MD5. Xbox 360 (Xenia Edge) needs no BIOS.',
            })}
          </div>

          <div
            className={`${biosStyles.dropzone} ${dragging ? biosStyles.dropzoneActive : ''} ${
              !biosConfigured ? biosStyles.dropzoneDisabled : ''
            }`}
            role="button"
            tabIndex={biosConfigured ? 0 : -1}
            aria-label={t('settings.common.games.emu.uploadAria', {
              defaultValue: 'Upload your own BIOS files',
            })}
            onClick={() => {
              if (biosConfigured) fileInputRef.current?.click();
            }}
            onKeyDown={(e) => {
              if (!biosConfigured) return;
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            onDragOver={(e) => {
              if (!biosConfigured) return;
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              if (biosConfigured) handleFiles(e.dataTransfer.files);
            }}
          >
            <input
              ref={fileInputRef}
              className={biosStyles.dropInput}
              type="file"
              multiple
              accept=".bin,.rom,.pce,.zip"
              onChange={(e) => {
                handleFiles(e.target.files);
                e.target.value = '';
              }}
            />
            <span className={biosStyles.dropTitle}>
              {snap.uploadingBios
                ? t('settings.common.games.emu.verifyingBios', {
                    defaultValue: 'Verifying uploaded BIOS files…',
                  })
                : biosConfigured
                  ? t('settings.common.games.emu.dropHint', {
                      defaultValue: 'Drop your BIOS files or .zip here — or click to browse',
                    })
                  : t('settings.common.games.emu.dropDisabled', {
                      defaultValue:
                        'Set your BIOS root folder under Library → Folders → Games first',
                    })}
            </span>
            <span className={biosStyles.dropHint}>
              {t('settings.common.games.emu.dropSubhint', {
                defaultValue:
                  'Verified PS1, PS2, PS3, Xbox, Dreamcast, Saturn, Sega CD, DS, GBA & PC Engine dumps are filed automatically into the right subfolder.',
              })}
            </span>
          </div>

          {snap.lastBiosUpload ? (
            <div className={biosStyles.uploadReport}>
              {snap.lastBiosUpload.accepted.map((a) => (
                <div key={`${a.saved_as}-${a.md5}`} className={biosStyles.reportRow}>
                  <span>
                    <Tag accent>
                      {t('settings.common.games.emu.biosVerified', { defaultValue: 'Verified' })}
                    </Tag>{' '}
                    <strong>{a.uploaded_name}</strong> → <code>{a.saved_as}</code> ({a.note})
                  </span>
                  <span className={biosStyles.mono}>MD5 {a.md5}</span>
                </div>
              ))}
              {snap.lastBiosUpload.rejected.map((r, i) => (
                <div key={`${r.filename}-${i}`} className={biosStyles.reportRow}>
                  <span>
                    <Tag danger>
                      {t('settings.common.games.emu.rejected', { defaultValue: 'Rejected' })}
                    </Tag>{' '}
                    <strong>{r.filename}</strong> — {r.reason}
                  </span>
                  {r.md5 ? <span className={biosStyles.mono}>MD5 {r.md5}</span> : null}
                </div>
              ))}
            </div>
          ) : null}

          <div className={biosStyles.biosGrid}>
            {biosSystems.map((entry) => {
              const rgb = CONSOLE_BRAND_RGB[entry.system] ?? '139, 92, 246';
              return (
                <div
                  key={entry.system}
                  className={`${biosStyles.biosCard} ${
                    entry.ready
                      ? biosStyles.biosCardReady
                      : entry.status === 'present_but_wrong'
                        ? biosStyles.biosCardWrong
                        : ''
                  }`}
                  style={{ '--console-rgb': rgb } as CSSProperties}
                >
                  <div className={biosStyles.cardBanner}>
                    <ConsoleWordmark code={entry.system} className={biosStyles.brandLogo} />
                    <div className={biosStyles.bannerRight}>
                      <Tag accent={entry.ready} danger={entry.status === 'present_but_wrong'}>
                        {biosStatusLabel(entry.status)}
                      </Tag>
                    </div>
                  </div>

                  <div className={biosStyles.cardBody}>
                    <div className={biosStyles.biosMetaBar}>
                      <span className={biosStyles.biosName}>
                        {entry.system_name || entry.system.toUpperCase()}
                      </span>
                      {entry.subfolder ? (
                        <span className={biosStyles.biosSubfolder}>BIOS/{entry.subfolder}</span>
                      ) : null}
                    </div>

                    <div className={biosStyles.biosFileList}>
                      {entry.files.map((f) => (
                        <div key={f.filename} className={biosStyles.biosFile}>
                          <div className={biosStyles.biosFileTop}>
                            <span className={biosStyles.biosFileName}>
                              {f.filename}{' '}
                              {!f.required
                                ? t('settings.common.games.emu.optionalFile', {
                                    defaultValue: '(optional)',
                                  })
                                : ''}
                            </span>
                            <Tag
                              accent={f.status === 'verified'}
                              danger={f.status === 'present_but_wrong'}
                            >
                              {biosStatusLabel(f.status)}
                            </Tag>
                          </div>
                          <span className={biosStyles.biosFileDesc}>{f.description}</span>
                          {f.status === 'verified' && f.matched_location ? (
                            <span className={biosStyles.biosFileMatch}>
                              {t('settings.common.games.emu.matchedLabel', {
                                defaultValue: 'Matched',
                              })}{' '}
                              <code>{f.matched_location}</code>
                            </span>
                          ) : f.status === 'present_but_wrong' && f.actual_md5 ? (
                            <span className={biosStyles.biosFileMatch}>
                              {t('settings.common.games.emu.foundLabel', {
                                defaultValue: 'Found',
                              })}{' '}
                              <code>{f.matched_location}</code>{' '}
                              {t('settings.common.games.emu.md5Prefix', { defaultValue: '(MD5' })}{' '}
                              <code>{f.actual_md5}</code>)
                            </span>
                          ) : null}
                          {f.expected_md5 ? (
                            <div className={biosStyles.hashRow}>
                              <button
                                type="button"
                                className={biosStyles.hashBtn}
                                onClick={() => {
                                  void navigator.clipboard?.writeText(f.expected_md5);
                                  window.showToast?.(
                                    t('settings.common.games.emu.expectedMd5Copied', {
                                      defaultValue: 'Expected MD5 copied',
                                    }),
                                    'success',
                                  );
                                }}
                              >
                                MD5 {f.expected_md5}
                              </button>
                            </div>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {unrecognized.length > 0 ? (
            <div className={biosStyles.diagBox}>
              <h4 className={biosStyles.diagTitle}>
                {t('settings.common.games.emu.unrecognizedTitle', {
                  count: unrecognized.length,
                  defaultValue: 'Unrecognized files in your BIOS folder ({{count}})',
                })}
              </h4>
              <div className={biosStyles.diagList}>
                {unrecognized.map((u) => (
                  <div key={`${u.location}-${u.md5}`} className={biosStyles.diagRow}>
                    <span>
                      <strong>{u.location}</strong> ({formatBytes(u.size)})
                    </span>
                    <span className={biosStyles.mono}>MD5 {u.md5}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      </Card>

      <Card
        title={t('settings.common.games.emu.coresTitle', { defaultValue: 'Emulator cores' })}
        hint={t('settings.common.games.emu.coresHint', {
          defaultValue:
            'Zero cores are bundled with SoulSync. Download libretro cores on demand into your persistent cores folder. Updating keeps the version before it: open Versions & settings to go back, or to change what the emulator does.',
        })}
        actions={
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <Tag accent={snap.cores.some((c) => c.status !== 'missing')}>
              {t('settings.common.games.emu.coresInstalled', {
                installed: snap.cores.filter((c) => c.status !== 'missing').length,
                total: snap.cores.length,
                defaultValue: '{{installed}} / {{total}} installed',
              })}
            </Tag>
            <div
              className={biosStyles.filterRow}
              role="group"
              aria-label={t('settings.common.games.emu.filterAria', {
                defaultValue: 'Filter emulator cores',
              })}
            >
              {(
                [
                  [
                    'all',
                    t('settings.common.games.emu.filterAll', {
                      count: snap.cores.length,
                      defaultValue: 'All ({{count}})',
                    }),
                  ],
                  [
                    'installed',
                    t('settings.common.games.emu.filterInstalled', {
                      count: snap.cores.filter((c) => c.status !== 'missing').length,
                      defaultValue: 'Installed ({{count}})',
                    }),
                  ],
                  [
                    'missing',
                    t('settings.common.games.emu.filterAvailable', {
                      count: snap.cores.filter((c) => c.status === 'missing').length,
                      defaultValue: 'Available ({{count}})',
                    }),
                  ],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  className={biosStyles.filterPill}
                  aria-pressed={coreFilter === key}
                  onClick={() => setCoreFilter(key)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        }
      >
        <div style={{ padding: '12px 16px 16px' }}>
          {snap.cores.length > 0
            ? (() => {
                // several at once (#2746): install skips what's installed,
                // update only touches what is
                const compatible = snap.cores.filter((c) => c.arch_supported);
                const toInstall = compatible.filter(
                  (c) => picked.has(c.core_id) && c.status === 'missing',
                );
                const toUpdate = compatible.filter(
                  (c) => picked.has(c.core_id) && c.status !== 'missing',
                );
                const bulk = snap.coreBulk;
                const running = Boolean(bulk?.some((r) => r.status === 'installing'));
                const failed = bulk?.filter((r) => r.status === 'failed') ?? [];
                const done = bulk?.filter((r) => r.status === 'done').length ?? 0;
                return (
                  <div
                    style={{
                      display: 'flex',
                      flexWrap: 'wrap',
                      alignItems: 'center',
                      gap: 8,
                      marginBottom: 12,
                    }}
                  >
                    <Btn
                      small
                      kind="ghost"
                      disabled={running}
                      onClick={() =>
                        setPicked(
                          picked.size === compatible.length
                            ? new Set()
                            : new Set(compatible.map((c) => c.core_id)),
                        )
                      }
                    >
                      {picked.size === compatible.length
                        ? t('settings.common.games.emu.clearSelection', {
                            defaultValue: 'Clear selection',
                          })
                        : t('settings.common.games.emu.selectAllCompatible', {
                            defaultValue: 'Select all compatible',
                          })}
                    </Btn>
                    <Btn
                      small
                      kind="primary"
                      disabled={running || toInstall.length === 0}
                      onClick={() =>
                        void gamesSettingsStore.installCores(toInstall.map((c) => c.core_id))
                      }
                    >
                      {t('settings.common.games.emu.installSelected', {
                        count: toInstall.length,
                        defaultValue: 'Install selected ({{count}})',
                      })}
                    </Btn>
                    <Btn
                      small
                      disabled={running || toUpdate.length === 0}
                      title={t('settings.common.games.emu.updateSelectedTitle', {
                        defaultValue:
                          'Battery saves are kept. An Instant Resume state from the old version may not load in the new one.',
                      })}
                      onClick={() =>
                        void gamesSettingsStore.installCores(toUpdate.map((c) => c.core_id))
                      }
                    >
                      {t('settings.common.games.emu.updateSelected', {
                        count: toUpdate.length,
                        defaultValue: 'Update selected ({{count}})',
                      })}
                    </Btn>
                    {bulk ? (
                      <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                        {running
                          ? t('settings.common.games.emu.bulkInstalling', {
                              current: done + failed.length + 1,
                              total: bulk.length,
                              defaultValue: 'Installing {{current}} of {{total}}…',
                            })
                          : `${t('settings.common.games.emu.bulkDone', {
                              done,
                              total: bulk.length,
                              defaultValue: '{{done}} of {{total}} done',
                            })}${failed.length ? t('settings.common.games.emu.bulkFailedSuffix', { count: failed.length, list: failed.map((f) => `${f.id} (${f.error})`).join(', '), defaultValue: ', {{count}} failed: {{list}}' }) : ''}`}
                      </span>
                    ) : null}
                    {!running && failed.length ? (
                      <Btn
                        small
                        kind="ghost"
                        onClick={() =>
                          void gamesSettingsStore.installCores(failed.map((f) => f.id))
                        }
                      >
                        {t('settings.common.games.emu.retryFailed', {
                          defaultValue: 'Retry failed',
                        })}
                      </Btn>
                    ) : null}
                  </div>
                );
              })()
            : null}
          {snap.cores.length === 0 ? (
            <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
              {t('settings.common.games.emu.fetchingCores', {
                defaultValue: 'Fetching available libretro cores from this server…',
              })}
            </div>
          ) : (
            <div className={biosStyles.coreGrid}>
              {snap.cores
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
                      className={`${biosStyles.coreCard} ${
                        isInstalled ? biosStyles.coreCardInstalled : ''
                      }`}
                      style={{ '--console-rgb': rgb } as CSSProperties}
                    >
                      <div className={biosStyles.cardBanner}>
                        <ConsoleWordmark code={primarySys} className={biosStyles.brandLogo} />
                        <div className={biosStyles.bannerRight}>
                          <Tag accent={core.status === 'installed'}>
                            {core.status === 'installed'
                              ? t('settings.common.games.emu.coreInstalled', {
                                  defaultValue: 'Installed',
                                })
                              : core.status === 'update_available'
                                ? t('settings.common.games.emu.coreUpdate', {
                                    defaultValue: 'Update',
                                  })
                                : t('settings.common.games.emu.coreAvailable', {
                                    defaultValue: 'Available',
                                  })}
                          </Tag>
                        </div>
                      </div>

                      <div className={biosStyles.cardBody}>
                        <div className={biosStyles.coreTitleBlock}>
                          <h4 className={biosStyles.coreName}>{core.display_name}</h4>
                          <div className={biosStyles.coreSystemsRow}>
                            {core.systems.map((sys) => (
                              <span key={sys} className={biosStyles.sysTag}>
                                {sys.toUpperCase()}
                              </span>
                            ))}
                          </div>
                        </div>

                        <div className={biosStyles.coreSpecs}>
                          <span>
                            {core.tier === 'tier1'
                              ? t('settings.common.games.emu.tier1', { defaultValue: 'Tier 1' })
                              : t('settings.common.games.emu.tier2', { defaultValue: 'Tier 2' })}
                          </span>
                          <span className={biosStyles.specDot}>·</span>
                          <span>{core.license}</span>
                          {core.supports_run_ahead ? (
                            <>
                              <span className={biosStyles.specDot}>·</span>
                              <span>
                                {t('settings.common.games.emu.runAhead', {
                                  frames: core.default_run_ahead_frames,
                                  defaultValue: 'Run-Ahead ({{frames}}f)',
                                })}
                              </span>
                            </>
                          ) : null}
                          {core.arch_floor !== 'any' ? (
                            <>
                              <span className={biosStyles.specDot}>·</span>
                              <span>
                                {t('settings.common.games.emu.archOnly', {
                                  arch: core.arch_floor,
                                  defaultValue: '{{arch}} only',
                                })}
                              </span>
                            </>
                          ) : null}
                        </div>

                        {core.notes ? <p className={biosStyles.coreNote}>{core.notes}</p> : null}
                        {core.vulkan && core.host_vulkan === false ? (
                          <p className={biosStyles.coreNote} role="note">
                            {core.vulkan === 'required'
                              ? t('settings.common.games.emu.vulkanRequiredNote', {
                                  defaultValue:
                                    "This server's game host has no Vulkan, so this core can't start yet. Install or update the game host above on a server with a Vulkan GPU driver.",
                                })
                              : t('settings.common.games.emu.vulkanOptionalNote', {
                                  defaultValue:
                                    "This server's game host has no Vulkan, so this core draws through OpenGL. Vulkan is faster.",
                                })}
                          </p>
                        ) : null}

                        <div className={biosStyles.coreFooter}>
                          {core.version_hash ? (
                            <span className={biosStyles.mono}>
                              sha256 {core.version_hash.slice(0, 10)}
                              {core.size_bytes ? ` · ${formatBytes(core.size_bytes)}` : ''}
                            </span>
                          ) : (
                            <span className={biosStyles.mono}>libretro buildbot</span>
                          )}
                          <div className={biosStyles.coreActions}>
                            {core.arch_supported ? (
                              <label
                                style={{
                                  display: 'inline-flex',
                                  alignItems: 'center',
                                  gap: 4,
                                  fontSize: 12,
                                }}
                              >
                                <input
                                  type="checkbox"
                                  checked={picked.has(core.core_id)}
                                  onChange={(e) => {
                                    const next = new Set(picked);
                                    if (e.target.checked) next.add(core.core_id);
                                    else next.delete(core.core_id);
                                    setPicked(next);
                                  }}
                                  aria-label={t('settings.common.games.emu.selectCoreAria', {
                                    name: core.display_name,
                                    defaultValue: 'Select {{name}}',
                                  })}
                                />
                                {t('settings.common.games.emu.selectLabel', {
                                  defaultValue: 'Select',
                                })}
                              </label>
                            ) : null}
                            <Btn
                              small
                              kind={isInstalled ? undefined : 'primary'}
                              disabled={!core.arch_supported}
                              busy={snap.installingCore === core.core_id}
                              onClick={() => void gamesSettingsStore.installCore(core.core_id)}
                            >
                              {isInstalled
                                ? t('settings.common.games.emu.updateBtn', {
                                    defaultValue: 'Update',
                                  })
                                : t('settings.common.games.emu.downloadBtn', {
                                    defaultValue: 'Download',
                                  })}
                            </Btn>
                            {isInstalled ? (
                              <Btn small kind="ghost" onClick={() => setManaging(core.core_id)}>
                                {t('settings.common.games.emu.versionsSettings', {
                                  defaultValue: 'Versions & settings',
                                })}
                              </Btn>
                            ) : null}
                            {isInstalled ? (
                              <Btn
                                small
                                kind="ghost"
                                disabled={snap.installingCore === core.core_id}
                                onClick={() => void gamesSettingsStore.removeCore(core.core_id)}
                              >
                                {t('settings.common.games.emu.removeBtn', {
                                  defaultValue: 'Remove',
                                })}
                              </Btn>
                            ) : null}
                          </div>
                        </div>
                      </div>
                    </div>
                  );
                })}
            </div>
          )}
        </div>
      </Card>
      {managing ? (
        <Suspense fallback={null}>
          <CoreManager
            key={managing}
            coreId={managing}
            onClose={() => {
              setManaging(null);
              void gamesSettingsStore.load(true);
            }}
          />
        </Suspense>
      ) : null}
    </div>
  );
}

export const GamesLibraryImportAndRuntime = GamesEmulationAndBios;
