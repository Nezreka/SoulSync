/**
 * System > General, API, Maintenance and Developer (settings-bic phase 6),
 * on the parts: each pill a hero sentence and its cards. Security is
 * system-security.tsx, Logs logs-tab.tsx, Server Activity
 * server-activity-settings.tsx; the page that puts them on pills is
 * system/system-page.tsx.
 *
 * Same ids, keys, endpoints and save model as the sections they replace:
 * the store for settings keys, the log level and the maintenance actions
 * through their own endpoints, at once. What changed: the folded sections
 * are cards, the browser's confirm before a compact is SoulSync's own dialog,
 * Clear quarantine moved here from the AcoustID sheet, and the actions that
 * lock the database or delete files sit in a danger zone.
 */

import { type ReactNode, useEffect, useState, useSyncExternalStore } from 'react';

import { wireSetupPreviewControls } from '@/features/onboarding/host';
import { dateLocale, t as i18nT, useTranslation } from '@/i18n';

import type { SettingsStore } from '../settings-store';

import { AUTOSAVE_DELAY_MS } from '../settings-store';
import {
  Btn,
  Card,
  CopyValue,
  FieldLine,
  FieldNote,
  Item,
  itemClass,
  Items,
  Note,
  NumberField,
  Pre,
  Row,
  Say,
  SecretField,
  Segmented,
  Select,
  StatusWords,
  Switch,
  Tag,
  TextField,
  type Tone,
  Value,
} from '../ui';
import s from '../ui/settings.module.css';
import { ExperimentalCard } from './connections-metadata';
import { secretNote, text } from './source-panels';
import { LOG_LEVEL_WORDS } from './system/words';

type Section_ = Record<string, unknown>;

type Shell = Window & {
  _settingsAutosaveOff?: boolean;
  showLoadingOverlay?: (message: string) => void;
  hideLoadingOverlay?: () => void;
};
const shell = () => window as Shell;
const toast = (message: string, type: string) => window.showToast?.(message, type);
const why = (error: unknown) => (error instanceof Error ? error.message : String(error));

export function useSettings(store: SettingsStore) {
  return useSyncExternalStore(store.subscribe, () => store.getState().settings);
}
export function useLoads(store: SettingsStore) {
  return useSyncExternalStore(store.subscribe, () => store.getState().loads);
}

type Said = { text: string; tone: Tone } | null;
/** what an action said, under it */
function SaidBox({ id, said }: { id?: string; said: Said }) {
  return (
    <div className={s.cardPad} hidden={!said}>
      <Say id={id} tone={said?.tone === 'busy' ? undefined : said?.tone}>
        {said?.text}
      </Say>
    </div>
  );
}

// ── General: saving, the database workers, logging ──

/** the level the server runs at: the saved one, then what the server says */
export function useLogLevel(store: SettingsStore) {
  const settings = useSettings(store);
  const loads = useLoads(store);
  const logging = (settings.logging || {}) as Section_;
  const [level, setLevel] = useState('INFO');
  useEffect(() => {
    if (!loads) return;
    setLevel(text(logging.level) || 'INFO');
    let live = true;
    void (async () => {
      try {
        const data = (await (await fetch('/api/settings/log-level')).json()) as {
          success?: boolean;
          level?: string;
        };
        if (live && data.success && data.level) setLevel(data.level);
      } catch (error) {
        console.error('Error loading log level:', error);
      }
    })();
    return () => {
      live = false;
    };
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps

  /** changeLogLevel: applies at once, not through the store */
  async function change(next: string) {
    setLevel(next);
    try {
      const response = await fetch('/api/settings/log-level', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ level: next }),
      });
      const data = (await response.json()) as { success?: boolean; error?: string };
      if (data.success) {
        toast(
          i18nT('settings.system.general.logLevelChanged', {
            level: next,
            defaultValue: 'Log level changed to {{level}}',
          }),
          'success',
        );
      } else {
        toast(
          i18nT('settings.system.general.logLevelFailedWhy', {
            error: data.error,
            defaultValue: 'Failed to change log level: {{error}}',
          }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error changing log level:', error);
      toast(
        i18nT('settings.system.general.logLevelFailed', {
          defaultValue: 'Failed to change log level',
        }),
        'error',
      );
    }
  }
  return {
    level,
    path: (loads && text(logging.path)) || 'logs/app.log',
    change,
  };
}

export function GeneralView({
  store,
  log,
}: {
  store: SettingsStore;
  /** the level, shared with the Logs pill (useLogLevel) */
  log: ReturnType<typeof useLogLevel>;
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const autosave = loads ? (settings.ui_appearance || {}).settings_autosave !== false : true;
  const workers = (loads && text((settings.database || {}).max_workers)) || '5';
  const words = LOG_LEVEL_WORDS[log.level];
  const levelShows =
    words?.shows ??
    t('settings.system.general.logging.levelUnknown', { defaultValue: 'what it is set to' });
  return (
    <>
      <div className={s.cards}>
        <Card title={t('settings.system.general.saving.title', { defaultValue: 'Saving' })}>
          <Row
            label={t('settings.system.general.saving.autosaveLabel', {
              defaultValue: 'Save settings as I change them',
            })}
            htmlFor="settings-autosave-enabled"
            help={t('settings.system.general.saving.autosaveHelp', {
              defaultValue:
                'Off: your changes wait for the save button at the top of the page, and leaving Settings drops them.',
            })}
            more={t('settings.system.general.saving.autosaveMore', {
              defaultValue:
                'Test and Connect buttons still save first, and video-only settings always save on change.',
            })}
          >
            <Switch
              id="settings-autosave-enabled"
              checked={autosave}
              onChange={(event) => {
                const checked = event.target.checked;
                // the flag flips at once, so the very next change follows it
                shell()._settingsAutosaveOff = !checked;
                store.set('ui_appearance', 'settings_autosave', checked);
                // the switch itself always saves, or turning autosave off would
                // need a click on the save button to stick
                if (!checked) setTimeout(() => void store.flush(), AUTOSAVE_DELAY_MS);
              }}
            />
          </Row>
        </Card>

        <Card
          title={t('settings.system.general.database.title', { defaultValue: 'Database updates' })}
        >
          <Row
            field
            label={t('settings.system.general.database.workersLabel', {
              defaultValue: 'Concurrent workers',
            })}
            htmlFor="max-workers"
            help={t('settings.system.general.database.workersHelp', {
              defaultValue:
                'Parallel threads for database updates. More is faster and puts more load on the server.',
            })}
          >
            <Select
              id="max-workers"
              value={workers}
              options={['3', '4', '5', '6', '7', '8', '9', '10'].map((n) => ({
                value: n,
                label: n,
              }))}
              onChange={(event) =>
                store.set('database', 'max_workers', parseInt(event.target.value, 10))
              }
            />
          </Row>
        </Card>

        <Card title={t('settings.system.general.logging.title', { defaultValue: 'Logging' })}>
          <Row
            field
            label={t('settings.system.general.logging.levelLabel', { defaultValue: 'Log level' })}
            help={t('settings.system.general.logging.levelHelp', {
              shows: levelShows,
              defaultValue: 'Writes {{shows}}. Applies at once, no restart.',
            })}
          >
            <Segmented
              id="log-level-select"
              label={t('settings.system.general.logging.levelLabel', { defaultValue: 'Log level' })}
              value={log.level}
              options={Object.entries(LOG_LEVEL_WORDS).map(([value, w]) => ({
                value,
                label: w.label,
              }))}
              onChange={(next) => void log.change(next)}
            />
          </Row>
          <Row
            label={t('settings.system.general.logging.fileLabel', { defaultValue: 'Log file' })}
            help={t('settings.system.general.logging.fileHelp', {
              defaultValue: 'Where the app log is written. The Logs pill shows it live.',
            })}
          >
            <Value id="log-path-display">{log.path}</Value>
          </Row>
        </Card>
      </div>
    </>
  );
}

// ── API: keys, the request endpoint, MCP, Lidarr, Seerr ──

type ApiKey = {
  id: string;
  label?: string;
  scope?: string;
  key_prefix?: string;
  created_at?: string;
  last_used_at?: string;
};

/** loadApiKeys: null until loaded, 'none' when the list could not be read */
function useApiKeys(store: SettingsStore) {
  const loads = useLoads(store);
  const [keys, setKeys] = useState<ApiKey[] | 'none' | null>(null);
  async function load() {
    try {
      const response = await fetch('/api/v1/api-keys-internal');
      if (!response.ok) return setKeys('none');
      const data = (await response.json()) as { data?: { keys?: ApiKey[] } };
      setKeys(data.data?.keys || []);
    } catch {
      setKeys('none');
    }
  }
  // the page loaded the list once the settings were in (init.js)
  useEffect(() => {
    if (loads) void load();
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps
  return { keys, load };
}

const SCOPE_HELP: Record<string, string> = {
  get read() {
    return i18nT('settings.system.api.scope.readHelp', {
      defaultValue:
        'Can fetch library and status data, for dashboards. It cannot change anything or read settings, keys or profiles.',
    });
  },
  get admin() {
    return i18nT('settings.system.api.scope.adminHelp', {
      defaultValue:
        'Can change settings and do everything else. The Lidarr and Seerr APIs need one.',
    });
  },
};

/** renderApiKeys, generateApiKey, copyApiKey, revokeApiKey */
function ApiKeysCards({ api }: { api: ReturnType<typeof useApiKeys> }) {
  const { t } = useTranslation();
  const { keys, load } = api;
  const [label, setLabel] = useState('');
  const [scope, setScope] = useState('read');
  const [generated, setGenerated] = useState<string | null>(null);

  async function generate() {
    try {
      const response = await fetch('/api/v1/api-keys-internal/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          label: label.trim() || 'Default',
          scope: scope === 'admin' ? 'admin' : 'read',
        }),
      });
      const data = (await response.json()) as {
        success?: boolean;
        data?: { key?: string };
        error?: { message?: string };
      };
      if (data.success && data.data?.key) {
        setGenerated(data.data.key);
        setLabel('');
        toast(
          i18nT('settings.system.api.keys.generated', {
            defaultValue: 'API key generated. Copy it now.',
          }),
          'success',
        );
        void load();
      } else {
        toast(
          data.error?.message ||
            i18nT('settings.system.api.keys.generateFailed', {
              defaultValue: 'Failed to generate API key',
            }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error generating API key:', error);
      toast(
        i18nT('settings.system.api.keys.generateFailed', {
          defaultValue: 'Failed to generate API key',
        }),
        'error',
      );
    }
  }

  async function revoke(key: ApiKey) {
    const name =
      key.label || i18nT('settings.system.api.keys.thisKey', { defaultValue: 'this key' });
    const ok = await window.showConfirmDialog?.({
      title: i18nT('settings.system.api.keys.revokeTitle', {
        name,
        defaultValue: 'Revoke {{name}}?',
      }),
      message: i18nT('settings.system.api.keys.revokeMessage', {
        defaultValue: 'Any app using this key stops working at once. This cannot be undone.',
      }),
      confirmText: i18nT('settings.system.api.keys.revoke', { defaultValue: 'Revoke' }),
      cancelText: i18nT('settings.system.api.keys.revokeCancel', { defaultValue: 'Keep it' }),
      destructive: true,
    });
    if (!ok) return;
    try {
      const response = await fetch(`/api/v1/api-keys-internal/revoke/${key.id}`, {
        method: 'DELETE',
      });
      const data = (await response.json()) as { success?: boolean; error?: { message?: string } };
      if (data.success) {
        toast(
          i18nT('settings.system.api.keys.revoked', { defaultValue: 'API key revoked' }),
          'success',
        );
        void load();
      } else {
        toast(
          data.error?.message ||
            i18nT('settings.system.api.keys.revokeFailed', {
              defaultValue: 'Failed to revoke key',
            }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error revoking API key:', error);
      toast(
        i18nT('settings.system.api.keys.revokeFailed', {
          defaultValue: 'Failed to revoke key',
        }),
        'error',
      );
    }
  }

  const day = (iso: string) => new Date(iso).toLocaleDateString(dateLocale());
  return (
    <>
      <Card
        title={t('settings.page.headings.apiKeys', { defaultValue: 'API keys' })}
        hint={
          <>
            {t('settings.system.api.keys.hintLead', { defaultValue: 'For the ' })}
            <code>/api/v1/</code>
            {t('settings.system.api.keys.hintRest', {
              defaultValue: ' endpoints. A key is shown once, when it is made.',
            })}
          </>
        }
      >
        <div className={s.cardPad} id="api-keys-list">
          {keys === null ? (
            <p className={s.listEmpty}>
              {t('settings.system.api.keys.loading', { defaultValue: 'Loading…' })}
            </p>
          ) : keys === 'none' ? (
            <p className={s.listEmpty}>
              {t('settings.system.api.keys.emptyNone', {
                defaultValue: 'No API keys configured.',
              })}
            </p>
          ) : keys.length === 0 ? (
            <p className={s.listEmpty}>
              {t('settings.system.api.keys.emptyYet', {
                defaultValue: 'No API keys yet. Make one below.',
              })}
            </p>
          ) : (
            <Items
              aria-label={t('settings.system.api.keys.ariaList', { defaultValue: 'API keys' })}
            >
              {keys.map((k) => {
                const keyName =
                  k.label || t('settings.system.api.keys.unnamed', { defaultValue: 'Unnamed' });
                return (
                  <Item key={k.id} data-api-key={k.id}>
                    <span className={s.keyText}>
                      <span className={s.keyName}>
                        {keyName}{' '}
                        <Tag accent={k.scope !== 'read'}>
                          {k.scope === 'read'
                            ? t('settings.system.api.keys.scopeRead', {
                                defaultValue: 'Read-only',
                              })
                            : t('settings.system.api.keys.scopeAdmin', {
                                defaultValue: 'Admin',
                              })}
                        </Tag>
                      </span>
                      <span className={itemClass.dim}>
                        <code>{k.key_prefix || 'sk_'}…</code> ·{' '}
                        {t('settings.system.api.keys.made', { defaultValue: 'made' })}{' '}
                        {k.created_at
                          ? day(k.created_at)
                          : t('settings.system.api.keys.unknownDate', {
                              defaultValue: 'on an unknown date',
                            })}
                        {k.last_used_at
                          ? t('settings.system.api.keys.lastUsed', {
                              date: day(k.last_used_at),
                              defaultValue: ' · last used {{date}}',
                            })
                          : t('settings.system.api.keys.neverUsed', {
                              defaultValue: ' · never used',
                            })}
                      </span>
                    </span>
                    <span className={itemClass.cells}>
                      <Btn
                        kind="danger"
                        small
                        className="revoke-api-key-btn"
                        data-key-id={k.id}
                        data-key-label={k.label || 'this key'}
                        aria-label={t('settings.system.api.keys.revokeAria', {
                          name: keyName,
                          defaultValue: 'Revoke {{name}}',
                        })}
                        onClick={(event) => {
                          event.preventDefault();
                          void revoke(k);
                        }}
                      >
                        {t('settings.system.api.keys.revoke', { defaultValue: 'Revoke' })}
                      </Btn>
                    </span>
                  </Item>
                );
              })}
            </Items>
          )}
        </div>
      </Card>

      <Card
        title={t('settings.system.api.newKey.title', { defaultValue: 'New API key' })}
        hint={t('settings.system.api.newKey.hint', {
          defaultValue: 'Name it after what will use it, so you know which one to revoke.',
        })}
        actions={
          <Btn small kind="primary" icon="plus" onClick={() => void generate()}>
            {t('settings.system.api.newKey.generate', { defaultValue: 'Generate key' })}
          </Btn>
        }
      >
        <Row
          field
          label={t('settings.system.api.newKey.label', { defaultValue: 'Label' })}
          htmlFor="api-key-label"
        >
          <TextField
            wide
            id="api-key-label"
            placeholder={t('settings.system.api.newKey.placeholder', {
              defaultValue: 'Like Discord bot or Home Assistant',
            })}
            value={label}
            onChange={(event) => setLabel(event.target.value)}
          />
        </Row>
        <Row
          field
          label={t('settings.system.api.newKey.access', { defaultValue: 'Access' })}
          help={SCOPE_HELP[scope]}
        >
          <Segmented
            id="api-key-scope"
            label={t('settings.system.api.newKey.access', { defaultValue: 'Access' })}
            value={scope}
            options={[
              {
                value: 'read',
                label: t('settings.system.api.keys.scopeRead', { defaultValue: 'Read-only' }),
              },
              {
                value: 'admin',
                label: t('settings.system.api.keys.scopeAdmin', { defaultValue: 'Admin' }),
              },
            ]}
            onChange={setScope}
          />
        </Row>
        <div className={s.cardPad} id="api-key-generated" hidden={!generated}>
          <Note>
            <strong>
              {t('settings.system.api.newKey.copyNow', { defaultValue: 'Copy this key now.' })}
            </strong>
            {t('settings.system.api.newKey.notShownAgain', {
              defaultValue: ' It is not shown again.',
            })}
          </Note>
          <CopyValue id="api-key-value" value={generated ?? ''} />
        </div>
      </Card>
    </>
  );
}

type Profile = { id: number | string; name?: string; can_download?: boolean };

/** the profile list of a compat api (loadLidarrCompatProfiles): Lidarr's and Seerr's */
function CompatProfile({
  store,
  section,
  id,
}: {
  store: SettingsStore;
  section: string;
  id: string;
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const saved = text((settings[section] || {}).profile_id ?? 1) || '1';
  const [profiles, setProfiles] = useState<Profile[] | null>(null);
  useEffect(() => {
    if (!loads) return;
    void (async () => {
      try {
        const data = (await (await fetch('/api/profiles')).json()) as { profiles?: Profile[] };
        if (data.profiles?.length) setProfiles(data.profiles);
      } catch (error) {
        console.debug(section + ' profile list failed', error);
      }
    })();
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps
  // a saved profile that is gone shows the first one, as the old list did
  const value =
    profiles && !profiles.some((p) => String(p.id) === String(parseInt(saved, 10) || 1))
      ? '1'
      : String(parseInt(saved, 10) || 1);
  return (
    <Select
      id={id}
      value={profiles ? value : '1'}
      onChange={(event) => store.set(section, 'profile_id', parseInt(event.target.value, 10) || 1)}
    >
      {profiles ? (
        profiles.map((p) => (
          <option key={String(p.id)} value={String(p.id)}>
            {(p.name ||
              t('settings.system.api.compat.profileFallback', {
                id: p.id,
                defaultValue: 'Profile {{id}}',
              })) +
              (p.can_download === false
                ? t('settings.system.api.compat.needsApproval', {
                    defaultValue: ' (needs approval)',
                  })
                : '')}
          </option>
        ))
      ) : (
        <option value="1">
          {t('settings.system.api.compat.loading', { defaultValue: 'Loading…' })}
        </option>
      )}
    </Select>
  );
}

const CURL = `curl -X POST http://<host>:8008/api/v1/request \\
  -H "Authorization: Bearer <your-api-key>" \\
  -H "Content-Type: application/json" \\
  -d '{"query": "Artist - Track Name"}'`;

export function ApiView({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const api = useApiKeys(store);
  const enabled = (section: string) => (loads ? (settings[section] || {}).enabled === true : false);
  // an install from before #2166 has no key and keeps today's fallback profile
  const refuseUnknown = Boolean(loads) && (settings['seerr_compat'] || {}).refuse_unknown === true;
  const toggle = (section: string) => ({
    checked: enabled(section),
    onChange: (event: { target: { checked: boolean } }) =>
      store.set(section, 'enabled', event.target.checked),
  });

  return (
    <>
      <div className={s.cards}>
        <ApiKeysCards api={api} />

        <Card
          title={t('settings.system.api.members.title', {
            defaultValue: 'Keys people make for themselves',
          })}
          hint={t('settings.system.api.members.hint', {
            defaultValue:
              'Anyone can have keys that act as their own profile, from My Account. Admins always can.',
          })}
        >
          <Row
            label={t('settings.system.api.members.label', {
              defaultValue: 'Let members make their own API keys',
            })}
            htmlFor="security-profile-api-keys"
            help={t('settings.system.api.members.help', {
              defaultValue:
                "A member's key acts as them and never does more than their profile can.",
            })}
            more={t('settings.system.api.members.more', {
              defaultValue:
                'Off by default. A key keeps working after someone signs out, until it or the profile is turned off, so only turn this on if your members should have one.',
            })}
          >
            <Switch
              id="security-profile-api-keys"
              checked={loads ? (settings['security'] || {}).profile_api_keys === true : false}
              onChange={(event) => store.set('security', 'profile_api_keys', event.target.checked)}
            />
          </Row>
        </Card>

        <Card
          title={t('settings.system.api.request.title', { defaultValue: 'Request endpoint' })}
          hint={t('settings.system.api.request.hint', {
            defaultValue:
              'Start a music download from another tool (a Discord bot, Home Assistant, curl) with any key above.',
          })}
        >
          <div className={s.cardPad}>
            <Pre>{CURL}</Pre>
            <FieldNote>
              {t('settings.system.api.request.noteLead', { defaultValue: 'It returns a ' })}
              <code>request_id</code>
              {t('settings.system.api.request.noteMid', { defaultValue: ' to poll. Add ' })}
              <code>notify_url</code>
              {t('settings.system.api.request.noteMid2', {
                defaultValue:
                  ' to get the result posted to a webhook when it is done. It also starts any',
              })}{' '}
              <strong>
                {t('settings.system.api.request.webhookStrong', {
                  defaultValue: 'Webhook Received',
                })}
              </strong>
              {t('settings.system.api.request.noteTail', { defaultValue: ' automations.' })}
            </FieldNote>
          </div>
        </Card>

        <Card title={t('settings.system.api.mcp.title', { defaultValue: 'MCP for AI clients' })}>
          <Row
            label={t('settings.system.api.mcp.label', {
              defaultValue: 'Answer MCP requests at /mcp',
            })}
            htmlFor="mcp-enabled"
            help={t('settings.system.api.mcp.help', {
              defaultValue:
                'Lets Claude and other AI apps search, download and look after your library through SoulSync.',
            })}
            more={
              <>
                {t('settings.system.api.mcp.moreLead', { defaultValue: 'Add ' })}
                <code>http://&lt;host&gt;:8008/mcp</code>
                {t('settings.system.api.mcp.moreMid', {
                  defaultValue:
                    ' as an MCP server and send an API key from above as a Bearer token. A read-only key can look but not change anything. An admin key can change settings too. Keys and passwords are never reachable.',
                })}
              </>
            }
          >
            <Switch id="mcp-enabled" {...toggle('mcp')} />
          </Row>
          <Row
            sub
            off={!enabled('mcp')}
            label={t('settings.system.api.mcp.deleteLabel', {
              defaultValue: 'Let them delete files',
            })}
            htmlFor="mcp-allow-delete"
            help={t('settings.system.api.mcp.deleteHelp', {
              defaultValue: 'Off, no MCP tool can remove a file from your library.',
            })}
            more={t('settings.system.api.mcp.deleteMore', {
              defaultValue:
                "On, an admin key can delete one wrong file at a time, and let fixes, jobs and automations remove files. The app is told to show you the file and ask first. Deleted files go to the deleted-files folder and can be put back. Only this page can change it, an AI can't.",
            })}
          >
            <Switch
              id="mcp-allow-delete"
              checked={loads ? (settings['mcp'] || {}).allow_delete === true : false}
              onChange={(event) => store.set('mcp', 'allow_delete', event.target.checked)}
            />
          </Row>
        </Card>

        <Card
          title={t('settings.system.api.lidarr.title', { defaultValue: 'Lidarr compatible API' })}
        >
          <Row
            label={t('settings.system.api.lidarr.label', {
              defaultValue: 'Answer as Lidarr at /lidarr',
            })}
            htmlFor="lidarr-compat-enabled"
            help={t('settings.system.api.lidarr.help', {
              defaultValue:
                'Lets request apps that only talk to Lidarr (Singarr, MusicSeerr 1.x) use SoulSync instead.',
            })}
            more={
              <>
                {t('settings.system.api.lidarr.moreLead', {
                  defaultValue: 'In the app, set the Lidarr URL to ',
                })}
                <code>http://&lt;host&gt;:8008/lidarr</code>
                {t('settings.system.api.lidarr.moreMid', { defaultValue: ' and paste an ' })}
                <strong>
                  {t('settings.system.api.lidarr.adminStrong', { defaultValue: 'Admin' })}
                </strong>
                {t('settings.system.api.lidarr.moreTail', {
                  defaultValue:
                    ' API key from above. Albums it asks for go on the wishlist of the profile below.',
                })}
              </>
            }
          >
            <Switch id="lidarr-compat-enabled" {...toggle('lidarr_compat')} />
          </Row>
          <Row
            sub
            field
            off={!enabled('lidarr_compat')}
            label={t('settings.system.api.lidarr.profileLabel', {
              defaultValue: 'Requests go to profile',
            })}
            htmlFor="lidarr-compat-profile"
            help={t('settings.system.api.lidarr.profileHelp', {
              defaultValue:
                'Pick a profile without download rights and every request waits for approval on the Requests page first.',
            })}
          >
            <CompatProfile store={store} section="lidarr_compat" id="lidarr-compat-profile" />
          </Row>
        </Card>

        <Card
          title={t('settings.system.api.seerr.title', { defaultValue: 'Seerr compatible API' })}
        >
          <Row
            label={t('settings.system.api.seerr.label', {
              defaultValue: 'Answer as Seerr at /seerr',
            })}
            htmlFor="seerr-compat-enabled"
            help={t('settings.system.api.seerr.help', {
              defaultValue:
                "Lets apps built for Seerr (Jellyseerr, Overseerr), like Litefin's Jellyfin plugin, find and request movies and shows through SoulSync's video side.",
            })}
            more={
              <>
                {t('settings.system.api.seerr.moreLead', {
                  defaultValue: 'In the app, set the Seerr URL to ',
                })}
                <code>http://&lt;host&gt;:8008/seerr</code>
                {t('settings.system.api.seerr.moreMid', { defaultValue: ' and paste an ' })}
                <strong>
                  {t('settings.system.api.seerr.adminStrong', { defaultValue: 'Admin' })}
                </strong>
                {t('settings.system.api.seerr.moreTail', {
                  defaultValue:
                    ' API key from above. Each Jellyfin user requests as the profile linked to their Jellyfin account, or the profile with the same name, and gets what that profile allows: movies and shows separately, Download right away or Ask first, its rating limit, request limit and quality.',
                })}
              </>
            }
          >
            <Switch id="seerr-compat-enabled" {...toggle('seerr_compat')} />
          </Row>
          <Row
            sub
            off={!enabled('seerr_compat')}
            label={t('settings.system.api.seerr.refuseLabel', {
              defaultValue: 'Refuse Jellyfin users with no profile',
            })}
            htmlFor="seerr-compat-refuse-unknown"
            help={
              refuseUnknown
                ? t('settings.system.api.seerr.refuseHelpOn', {
                    defaultValue:
                      "A Jellyfin user that isn't linked to a profile can't browse or request until you link their account or give a profile the same name.",
                  })
                : t('settings.system.api.seerr.refuseHelpOff', {
                    defaultValue:
                      'Off: anyone without a profile browses and requests as the profile below, with its permissions.',
                  })
            }
          >
            <Switch
              id="seerr-compat-refuse-unknown"
              checked={refuseUnknown}
              onChange={(event) =>
                store.set('seerr_compat', 'refuse_unknown', event.target.checked)
              }
            />
          </Row>
          {refuseUnknown ? null : (
            <Row
              sub
              field
              off={!enabled('seerr_compat')}
              label={t('settings.system.api.seerr.actAsLabel', {
                defaultValue: 'Jellyfin users with no profile act as',
              })}
              htmlFor="seerr-compat-profile"
            >
              <CompatProfile store={store} section="seerr_compat" id="seerr-compat-profile" />
            </Row>
          )}
          <SeerrServerRows store={store} off={!enabled('seerr_compat')} />
        </Card>
        <ReadMeABookCard store={store} />
      </div>
    </>
  );
}

interface RmabHandled {
  request_id: string;
  title: string | null;
  outcome: string;
}

interface RmabUser {
  rmab_user_id: string;
  name: string;
  mapped_profile_id: number | null;
  profile_id: number | null;
  matched_by: string;
  held: number;
  filed: number;
  /** filed under another profile than the one they're mapped to (#2633) */
  movable?: number;
  /** older requests whose asker isn't known yet; the move reads ReadMeABook for them */
  unattributed?: number;
}

interface RmabMove {
  request_id: string;
  title: string | null;
  outcome: string | null;
  note: string;
}

const RMAB_MATCHED: Record<string, string> = {
  get mapped() {
    return i18nT('settings.system.readmeabook.matchedMapped', { defaultValue: 'mapped by you' });
  },
  get plex() {
    return i18nT('settings.system.readmeabook.matchedPlex', {
      defaultValue: 'matched by Plex account',
    });
  },
  get name() {
    return i18nT('settings.system.readmeabook.matchedName', { defaultValue: 'matched by name' });
  },
};

const RMAB_OUTCOME: Record<string, string> = {
  get held() {
    return i18nT('settings.system.readmeabook.outcomeHeld', {
      defaultValue: 'held until you map who asked',
    });
  },
  get wishlisted() {
    return i18nT('settings.system.readmeabook.outcomeWishlisted', {
      defaultValue: 'on the wishlist',
    });
  },
  get requested() {
    return i18nT('settings.system.readmeabook.outcomeRequested', {
      defaultValue: 'asked for, waiting for an admin',
    });
  },
  get owned() {
    return i18nT('settings.system.readmeabook.outcomeOwned', {
      defaultValue: 'already in the library',
    });
  },
  get refused() {
    return i18nT('settings.system.readmeabook.outcomeRefused', {
      defaultValue: "that profile can't get audiobooks",
    });
  },
  get no_asin() {
    return i18nT('settings.system.readmeabook.outcomeNoAsin', {
      defaultValue: 'no Audible ASIN',
    });
  },
  get failed() {
    return i18nT('settings.system.readmeabook.outcomeFailed', {
      defaultValue: "couldn't be saved",
    });
  },
  get cancelled() {
    return i18nT('settings.system.readmeabook.outcomeCancelled', {
      defaultValue: 'cancelled in ReadMeABook',
    });
  },
};

/** ReadMeABook (#2592): audiobook requests made there, picked up and filled
 *  by SoulSync under the asker's profile and its rules. SoulSync only reads
 *  ReadMeABook; its own scan marks a request available once the book lands */
function ReadMeABookCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const rmab = (settings['readmeabook'] || {}) as Section_;
  const on = Boolean(loads) && rmab.enabled === true;
  const url = text(rmab.url);
  const token = text(rmab.api_token);
  const picked = parseInt(text(rmab.profile_id ?? 0), 10) || 0;
  const [profiles, setProfiles] = useState<Profile[] | null>(null);
  const [said, setSaid] = useState<{ tone: Tone; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [handled, setHandled] = useState<RmabHandled[]>([]);
  const [people, setPeople] = useState<RmabUser[]>([]);
  const unmatched = text(rmab.unmatched || 'hold') === 'profile' ? 'profile' : 'hold';
  const takeSearching = rmab.take_searching === true;

  async function loadPeople() {
    try {
      const data = (await (await fetch('/api/readmeabook/users')).json()) as {
        users?: RmabUser[];
      };
      setPeople(data.users || []);
    } catch (error) {
      console.debug('readmeabook users failed', error);
    }
  }

  async function mapPerson(person: RmabUser, value: string) {
    const pid = parseInt(value, 10) || null;
    try {
      const response = await fetch(
        `/api/readmeabook/users/${encodeURIComponent(person.rmab_user_id)}`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ profile_id: pid }),
        },
      );
      const data = (await response.json()) as { success?: boolean; error?: string };
      if (!data.success) {
        toast(
          data.error ||
            i18nT('settings.system.readmeabook.mapFailed', { defaultValue: "Couldn't map them" }),
          'error',
        );
        return;
      }
      if (pid) {
        const who =
          person.name || i18nT('settings.system.readmeabook.they', { defaultValue: 'They' });
        toast(
          i18nT('settings.system.readmeabook.mappedToast', {
            name: who,
            defaultValue:
              '{{name}} now ask as that profile. Held requests are filed on the next check.',
          }),
          'success',
        );
      } else {
        const who =
          person.name || i18nT('settings.system.readmeabook.their', { defaultValue: 'Their' });
        toast(
          i18nT('settings.system.readmeabook.unmappedToast', {
            name: who,
            defaultValue: '{{name}} mapping is off',
          }),
          'success',
        );
      }
    } catch (error) {
      toast(
        i18nT('settings.system.readmeabook.mapFailedWhy', {
          error: why(error),
          defaultValue: "Couldn't map them: {{error}}",
        }),
        'error',
      );
    }
    await loadPeople();
  }

  async function moveEarlier(person: RmabUser) {
    const url = `/api/readmeabook/users/${encodeURIComponent(person.rmab_user_id)}/reconcile`;
    const ask = async (apply: boolean) =>
      (await (
        await fetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ apply }),
        })
      ).json()) as { success?: boolean; error?: string; moves?: RmabMove[] };
    try {
      const plan = await ask(false);
      if (!plan.success) {
        toast(
          plan.error ||
            i18nT('settings.system.readmeabook.checkFailed', {
              defaultValue: "Couldn't check their requests",
            }),
          'error',
        );
        return;
      }
      const moves = plan.moves || [];
      const moving = moves.filter((m) => m.outcome);
      if (!moving.length) {
        toast(
          moves.length
            ? i18nT('settings.system.readmeabook.nothingToMove', {
                list: moves.map((m) => `${m.title || m.request_id} (${m.note})`).join(', '),
                defaultValue: 'Nothing to move: {{list}}',
              })
            : i18nT('settings.system.readmeabook.alreadyUnderProfile', {
                defaultValue: 'Their requests are already under their profile',
              }),
          'info',
        );
        return;
      }
      const lines = moves.map(
        (m) =>
          `${m.title || m.request_id}: ${
            m.outcome
              ? RMAB_OUTCOME[m.outcome] || m.outcome
              : i18nT('settings.system.readmeabook.leftAsIs', { defaultValue: 'left as it is' })
          }${m.note ? ` (${m.note})` : ''}`,
      );
      const whose =
        person.name || i18nT('settings.system.readmeabook.theirLower', { defaultValue: 'their' });
      const ok = await window.showConfirmDialog?.({
        title: i18nT('settings.system.readmeabook.moveTitle', {
          name: whose,
          defaultValue: 'Move {{name}} requests?',
        }),
        message: i18nT('settings.system.readmeabook.moveMessage', {
          lines: lines.join('. '),
          defaultValue: 'Filed again under their profile, by its own rules. {{lines}}.',
        }),
        confirmText: i18nT('settings.system.readmeabook.moveConfirm', {
          defaultValue: 'Move them',
        }),
        cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
      });
      if (!ok) return;
      const done = await ask(true);
      toast(
        done.success
          ? i18nT('settings.system.readmeabook.moved', { defaultValue: 'Moved to their profile' })
          : done.error ||
              i18nT('settings.system.readmeabook.moveFailed', {
                defaultValue: "Couldn't move them",
              }),
        done.success ? 'success' : 'error',
      );
    } catch (error) {
      toast(
        i18nT('settings.system.readmeabook.moveFailedWhy', {
          error: why(error),
          defaultValue: "Couldn't move them: {{error}}",
        }),
        'error',
      );
    }
    await loadPeople();
  }

  useEffect(() => {
    if (!loads) return;
    void (async () => {
      try {
        const data = (await (await fetch('/api/profiles')).json()) as { profiles?: Profile[] };
        if (data.profiles?.length) setProfiles(data.profiles);
      } catch (error) {
        console.debug('readmeabook profile list failed', error);
      }
      try {
        const st = (await (await fetch('/api/readmeabook/status')).json()) as {
          handled?: RmabHandled[];
        };
        setHandled(st.handled || []);
      } catch (error) {
        console.debug('readmeabook status failed', error);
      }
      await loadPeople();
    })();
  }, [loads]);

  async function test() {
    setBusy(true);
    try {
      if (shell()._settingsAutosaveOff !== true && store.hasPending()) await store.flush();
      const response = await fetch('/api/test-connection', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ service: 'readmeabook' }),
      });
      const data = (await response.json()) as {
        success?: boolean;
        message?: string;
        error?: string;
      };
      setSaid(
        data.success
          ? {
              tone: 'ok',
              text:
                data.message ||
                i18nT('settings.system.readmeabook.connected', {
                  defaultValue: 'Connected to ReadMeABook',
                }),
            }
          : {
              tone: 'bad',
              text:
                data.error ||
                data.message ||
                i18nT('settings.system.readmeabook.unreachable', {
                  defaultValue: 'Could not reach ReadMeABook',
                }),
            },
      );
      if (data.success) await loadPeople();
    } catch (error) {
      setSaid({
        tone: 'bad',
        text: i18nT('settings.system.readmeabook.testFailed', {
          error: why(error),
          defaultValue: 'Could not test it: {{error}}',
        }),
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="ReadMeABook">
      <Row
        label={t('settings.system.readmeabook.fillLabel', {
          defaultValue: 'Fill audiobook requests made in ReadMeABook',
        })}
        htmlFor="rmab-enabled"
        help={t('settings.system.readmeabook.fillHelp', {
          defaultValue:
            'People keep requesting audiobooks in ReadMeABook and SoulSync finds, downloads and imports them.',
        })}
        more={t('settings.system.readmeabook.fillMore', {
          defaultValue:
            "SoulSync reads ReadMeABook's requests every minute and files each one as the person's profile would ask here: on the wishlist when the profile gets books right away, as a request for you when it asks first. ReadMeABook marks the request available itself when its library scan finds the book. In ReadMeABook, remove its indexers and download client and turn off auto approve, or both apps download the book. SoulSync never approves anything in ReadMeABook.",
        })}
      >
        <Switch
          id="rmab-enabled"
          checked={on}
          onChange={(event) => store.set('readmeabook', 'enabled', event.target.checked)}
        />
      </Row>
      <Row
        sub
        field
        off={!on}
        label={t('settings.system.readmeabook.urlLabel', { defaultValue: 'ReadMeABook URL' })}
        htmlFor="rmab-url"
      >
        <TextField
          full
          id="rmab-url"
          placeholder="http://localhost:3030"
          value={url}
          onChange={(event) => store.set('readmeabook', 'url', event.target.value)}
        />
      </Row>
      <Row
        sub
        field
        off={!on}
        label={t('settings.system.readmeabook.tokenLabel', { defaultValue: 'API token' })}
        htmlFor="rmab-token"
        help={secretNote(
          token,
          i18nT('settings.system.readmeabook.tokenHelp', {
            defaultValue:
              "In ReadMeABook: Settings, API tokens. An admin's token, it starts with rmab_.",
          }),
        )}
      >
        <SecretField
          id="rmab-token"
          placeholder="rmab_..."
          value={token}
          onChange={(value) => store.set('readmeabook', 'api_token', value)}
        />
      </Row>
      <Row
        sub
        field
        off={!on}
        label={t('settings.system.readmeabook.unmatchedLabel', {
          defaultValue: "Someone SoulSync can't match",
        })}
        htmlFor="rmab-unmatched"
        help={t('settings.system.readmeabook.unmatchedHelp', {
          defaultValue:
            "Someone ReadMeABook names is matched by your mapping below, their Plex account, then their name when only one profile has it. Anyone else is held until you map them, or filed as a profile you pick, with that profile's permissions.",
        })}
      >
        <Select
          id="rmab-unmatched"
          value={unmatched}
          onChange={(event) => store.set('readmeabook', 'unmatched', event.target.value)}
        >
          <option value="hold">
            {t('settings.system.readmeabook.optHold', { defaultValue: 'Hold it until I map them' })}
          </option>
          <option value="profile">
            {t('settings.system.readmeabook.optProfile', {
              defaultValue: 'File it as a profile I pick',
            })}
          </option>
        </Select>
      </Row>
      {unmatched === 'profile' ? (
        <Row
          sub
          field
          off={!on}
          label={t('settings.system.readmeabook.fileAsLabel', { defaultValue: 'File them as' })}
          htmlFor="rmab-profile"
        >
          <Select
            id="rmab-profile"
            value={String(picked)}
            onChange={(event) =>
              store.set('readmeabook', 'profile_id', parseInt(event.target.value, 10) || 0)
            }
          >
            <option value="0">
              {t('settings.system.readmeabook.pickProfile', { defaultValue: 'Pick a profile' })}
            </option>
            {(profiles || []).map((p) => (
              <option key={String(p.id)} value={String(p.id)}>
                {(p.name ||
                  t('settings.system.readmeabook.profileFallback', {
                    id: p.id,
                    defaultValue: 'Profile {{id}}',
                  })) +
                  (p.can_download === false
                    ? t('settings.system.readmeabook.needsApproval', {
                        defaultValue: ' (needs approval)',
                      })
                    : '')}
              </option>
            ))}
          </Select>
        </Row>
      ) : null}
      <Row
        sub
        off={!on}
        label={t('settings.system.readmeabook.takeSearchingLabel', {
          defaultValue: 'Take requests stuck searching',
        })}
        htmlFor="rmab-take-searching"
        help={t('settings.system.readmeabook.takeSearchingHelp', {
          defaultValue:
            'Off: a request ReadMeABook is searching for is left to it. On: one that has sat searching a while is taken too, for when ReadMeABook has no indexers left.',
        })}
      >
        <Switch
          id="rmab-take-searching"
          checked={takeSearching}
          onChange={(event) => store.set('readmeabook', 'take_searching', event.target.checked)}
        />
      </Row>
      {takeSearching ? (
        <Row
          sub
          field
          off={!on}
          label={t('settings.system.readmeabook.staleDaysLabel', {
            defaultValue: 'Searching for at least (days)',
          })}
          htmlFor="rmab-stale-days"
        >
          <NumberField
            id="rmab-stale-days"
            min={1}
            value={text(rmab.searching_stale_days ?? 7)}
            onChange={(event) =>
              store.set(
                'readmeabook',
                'searching_stale_days',
                parseInt(event.target.value, 10) || 7,
              )
            }
          />
        </Row>
      ) : null}
      <Row
        sub
        field
        off={!on}
        label={t('settings.system.readmeabook.intervalLabel', {
          defaultValue: 'Check every (seconds)',
        })}
        htmlFor="rmab-interval"
      >
        <NumberField
          id="rmab-interval"
          min={30}
          value={text(rmab.interval_seconds ?? 60)}
          onChange={(event) =>
            store.set('readmeabook', 'interval_seconds', parseInt(event.target.value, 10) || 60)
          }
        />
      </Row>
      <Row
        sub
        off={!on}
        label={t('settings.system.readmeabook.checkLabel', {
          defaultValue: 'Check the connection',
        })}
        htmlFor="rmab-test-btn"
      >
        <Btn
          id="rmab-test-btn"
          small
          busy={busy}
          disabled={!url || !token}
          onClick={() => void test()}
        >
          {t('settings.system.readmeabook.testButton', { defaultValue: 'Test' })}
        </Btn>
      </Row>
      {said ? (
        // a long answer gets its own full-width line, never squeezed beside the button (#2632)
        <Row
          sub
          stack
          off={!on}
          label={t('settings.system.readmeabook.lastTestLabel', { defaultValue: 'Last test' })}
        >
          <StatusWords id="rmab-test-status" tone={said.tone} className={s.stWrap} live>
            {said.text}
          </StatusWords>
        </Row>
      ) : null}
      {on && people.length
        ? people.map((person) => {
            const autoProfile =
              person.profile_id && person.matched_by !== 'mapped'
                ? (profiles || []).find((p) => Number(p.id) === person.profile_id)?.name ||
                  t('settings.system.readmeabook.profileFallback', {
                    id: person.profile_id,
                    defaultValue: 'Profile {{id}}',
                  })
                : null;
            return (
              <Row
                key={person.rmab_user_id}
                sub
                field
                label={person.name || person.rmab_user_id}
                htmlFor={`rmab-user-${person.rmab_user_id}`}
                help={[
                  person.profile_id
                    ? RMAB_MATCHED[person.matched_by] || person.matched_by
                    : t('settings.system.readmeabook.notMatched', {
                        defaultValue: 'not matched to a profile',
                      }),
                  person.held
                    ? t('settings.system.readmeabook.held', {
                        count: person.held,
                        defaultValue: '{{count}} held',
                      })
                    : '',
                  person.mapped_profile_id && person.movable
                    ? t('settings.system.readmeabook.filedElsewhere', {
                        count: person.movable,
                        defaultValue: '{{count}} filed under another profile',
                      })
                    : '',
                ]
                  .filter(Boolean)
                  .join(', ')}
              >
                <Select
                  id={`rmab-user-${person.rmab_user_id}`}
                  value={String(person.mapped_profile_id || 0)}
                  onChange={(event) => void mapPerson(person, event.target.value)}
                >
                  <option value="0">
                    {autoProfile
                      ? t('settings.system.readmeabook.automatic', {
                          profile: autoProfile,
                          defaultValue: 'Automatic ({{profile}})',
                        })
                      : t('settings.system.readmeabook.notMapped', { defaultValue: 'Not mapped' })}
                  </option>
                  {(profiles || []).map((p) => (
                    <option key={String(p.id)} value={String(p.id)}>
                      {p.name ||
                        t('settings.system.readmeabook.profileFallback', {
                          id: p.id,
                          defaultValue: 'Profile {{id}}',
                        })}
                    </option>
                  ))}
                </Select>
                {person.mapped_profile_id && (person.movable || person.unattributed) ? (
                  <Btn small onClick={() => void moveEarlier(person)}>
                    {t('settings.system.readmeabook.moveEarlier', {
                      defaultValue: 'Move earlier requests',
                    })}
                  </Btn>
                ) : null}
              </Row>
            );
          })
        : null}
      {on && handled.length ? (
        <Note info>
          {t('settings.system.readmeabook.lately', { defaultValue: 'Lately:' })}{' '}
          {handled
            .slice(0, 5)
            .map((h) => `${h.title || h.request_id} (${RMAB_OUTCOME[h.outcome] || h.outcome})`)
            .join(', ')}
        </Note>
      ) : null}
    </Card>
  );
}

/** the real Seerr in front of SoulSync (#2324): its webhook's requests are
 *  read in full from it, and approvals and availability go back to it */
function SeerrServerRows({ store, off }: { store: SettingsStore; off: boolean }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const seerr = (settings['seerr_compat'] || {}) as Section_;
  const url = text(seerr.seerr_url);
  const key = text(seerr.seerr_api_key);
  const [said, setSaid] = useState<{ tone: Tone; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  async function test() {
    setBusy(true);
    try {
      if (shell()._settingsAutosaveOff !== true && store.hasPending()) await store.flush();
      const response = await fetch('/api/test-connection', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ service: 'seerr_compat' }),
      });
      const data = (await response.json()) as {
        success?: boolean;
        message?: string;
        error?: string;
      };
      setSaid(
        data.success
          ? {
              tone: 'ok',
              text:
                data.message ||
                i18nT('settings.system.seerr.connected', { defaultValue: 'Connected to Seerr' }),
            }
          : {
              tone: 'bad',
              text:
                data.error ||
                data.message ||
                i18nT('settings.system.seerr.unreachable', {
                  defaultValue: 'Could not reach Seerr',
                }),
            },
      );
    } catch (error) {
      setSaid({
        tone: 'bad',
        text: i18nT('settings.system.seerr.testFailed', {
          error: why(error),
          defaultValue: 'Could not test it: {{error}}',
        }),
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Row
        sub
        field
        off={off}
        label={t('settings.system.seerr.urlLabel', { defaultValue: 'Your Seerr URL' })}
        htmlFor="seerr-compat-seerr-url"
        help={t('settings.system.seerr.urlHelp', {
          defaultValue:
            'Optional. With Seerr in front and SoulSync in place of Radarr and Sonarr, SoulSync reads each request from Seerr and tells Seerr what happened.',
        })}
        more={
          <>
            {t('settings.system.seerr.urlMoreLead', {
              defaultValue:
                'In Seerr, add a webhook under Settings, Notifications, Webhook: the URL',
            })}{' '}
            <code>http://&lt;host&gt;:8008/seerr/api/v1/webhook</code>
            {t('settings.system.seerr.urlMoreMid', {
              defaultValue: ', the authorization header',
            })}{' '}
            <code>Bearer &lt;admin API key&gt;</code>
            {t('settings.system.seerr.urlMoreTail', {
              defaultValue:
                " and the request events. SoulSync files each request as the profile linked to the person's Plex or Jellyfin account, with that profile's permissions and quality, and a 4K request gets its 4K quality. With the URL and key here, SoulSync approves or declines the request in Seerr and marks it available when the files land. Seerr needs no Radarr or Sonarr.",
            })}
          </>
        }
      >
        <TextField
          full
          id="seerr-compat-seerr-url"
          placeholder="http://localhost:5055"
          value={url}
          onChange={(event) => store.set('seerr_compat', 'seerr_url', event.target.value)}
        />
      </Row>
      <Row
        sub
        field
        off={off}
        label={t('settings.system.seerr.keyLabel', { defaultValue: 'Seerr API key' })}
        htmlFor="seerr-compat-seerr-api-key"
        help={secretNote(
          key,
          i18nT('settings.system.seerr.keyHelp', {
            defaultValue: 'In Seerr: Settings, General, API Key.',
          }),
        )}
      >
        <SecretField
          id="seerr-compat-seerr-api-key"
          placeholder={t('settings.system.seerr.keyPlaceholder', {
            defaultValue: 'Your Seerr API key',
          })}
          value={key}
          onChange={(value) => store.set('seerr_compat', 'seerr_api_key', value)}
        />
      </Row>
      <Row
        sub
        off={off}
        label={t('settings.system.seerr.checkLabel', { defaultValue: 'Check the connection' })}
        htmlFor="seerr-compat-test-btn"
      >
        {said ? (
          <StatusWords id="seerr-compat-test-status" tone={said.tone} live>
            {said.text}
          </StatusWords>
        ) : null}
        <Btn
          id="seerr-compat-test-btn"
          small
          busy={busy}
          disabled={!url || !key}
          onClick={() => void test()}
        >
          {t('settings.system.seerr.testButton', { defaultValue: 'Test' })}
        </Btn>
      </Row>
    </>
  );
}

// ── Maintenance: the database, the artwork cache, quarantine ──

type DbInfo = {
  success?: boolean;
  total_size_display?: string;
  free_pages?: number;
  free_size_display?: string;
  auto_vacuum_label?: string;
  auto_vacuum?: number;
  wal_size_display?: string;
  vacuum_has_room?: boolean;
};
type TableRow = { name: string; bytes?: number; rows?: number };
type TablesInfo = {
  success?: boolean;
  estimates?: TableRow[];
  measure?: {
    state?: 'idle' | 'running' | 'done' | 'error';
    error?: string | null;
    result?: { method?: string; tables?: TableRow[] } | null;
  };
};
const mb = (bytes: number) =>
  bytes >= 1024 ** 3
    ? i18nT('settings.system.maintenance.db.sizeGb', {
        size: (bytes / 1024 ** 3).toFixed(1),
        defaultValue: '{{size}} GB',
      })
    : i18nT('settings.system.maintenance.db.sizeMb', {
        size: (bytes / 1024 / 1024).toFixed(1),
        defaultValue: '{{size}} MB',
      });

/** loadDbMaintenanceInfo */
function useDbInfo(shown: boolean, opened: number) {
  const [info, setInfo] = useState<DbInfo | null>(null);
  async function load() {
    try {
      const data = (await (await fetch('/api/database/maintenance/info')).json()) as DbInfo;
      if (data.success) setInfo(data);
    } catch (error) {
      console.error('Error loading DB maintenance info:', error);
    }
  }
  // each arrival on the pill, as each arrival on the tab did
  useEffect(() => {
    if (shown) void load();
  }, [shown, opened]); // eslint-disable-line react-hooks/exhaustive-deps
  return { info, load };
}

type CacheStatus = {
  success?: boolean;
  entries?: number;
  pending?: number;
  bytes?: number;
  max_bytes?: number;
  thumbnails?: boolean;
};

/** _imgCacheBytes */
export function cacheBytes(n: number | undefined) {
  if (!n) {
    return i18nT('settings.system.maintenance.cache.sizeMb', {
      size: '0',
      defaultValue: '{{size}} MB',
    });
  }
  const megs = n / (1024 * 1024);
  return megs >= 1024
    ? i18nT('settings.system.maintenance.cache.sizeGb', {
        size: (megs / 1024).toFixed(2),
        defaultValue: '{{size}} GB',
      })
    : i18nT('settings.system.maintenance.cache.sizeMb', {
        size: megs.toFixed(1),
        defaultValue: '{{size}} MB',
      });
}

/** loadImageCacheStatus */
function useCache(shown: boolean, opened: number) {
  const [cache, setCache] = useState<CacheStatus | null>(null);
  const [maxMb, setMaxMb] = useState('');
  const [thumbs, setThumbs] = useState(false);
  async function load() {
    try {
      const data = (await (await fetch('/api/image-cache/status')).json()) as CacheStatus;
      if (!data.success) return;
      setCache(data);
      // the saved values, without overwriting a number being typed
      if (document.activeElement?.id !== 'imgcache-max-mb')
        setMaxMb(String(Math.round((data.max_bytes || 0) / (1024 * 1024))));
      setThumbs(data.thumbnails === true);
    } catch (error) {
      console.error('image cache status failed', error);
    }
  }
  useEffect(() => {
    if (shown) void load();
  }, [shown, opened]); // eslint-disable-line react-hooks/exhaustive-deps
  return { cache, load, maxMb, setMaxMb, thumbs, setThumbs };
}

/** settings.js clearQuarantine (in the AcoustID sheet until phase 6) */
export async function clearQuarantine() {
  const w = shell();
  if (
    !(await window.showConfirmDialog?.({
      title: i18nT('settings.system.maintenance.danger.clearTitle', {
        defaultValue: 'Clear quarantine?',
      }),
      message: i18nT('settings.system.maintenance.danger.clearMessage', {
        defaultValue:
          'Every file in the quarantine folder is deleted: the downloads that failed their checks. This cannot be undone.',
      }),
      confirmText: i18nT('settings.system.maintenance.danger.clearConfirm', {
        defaultValue: 'Delete them',
      }),
      cancelText: i18nT('settings.system.maintenance.danger.clearCancel', {
        defaultValue: 'Keep them',
      }),
      destructive: true,
    }))
  )
    return;
  try {
    w.showLoadingOverlay?.(
      i18nT('settings.system.maintenance.toast.clearLoading', {
        defaultValue: 'Clearing quarantine folder...',
      }),
    );
    const response = await fetch('/api/quarantine/clear', { method: 'POST' });
    const result = (await response.json()) as {
      success?: boolean;
      message?: string;
      error?: string;
    };
    if (result.success)
      toast(
        result.message ||
          i18nT('settings.system.maintenance.toast.quarantineCleared', {
            defaultValue: 'Quarantine cleared',
          }),
        'success',
      );
    else
      toast(
        i18nT('settings.system.maintenance.error.clearWhy', {
          error: result.error,
          defaultValue: 'Failed to clear quarantine: {{error}}',
        }),
        'error',
      );
  } catch (error) {
    console.error('Error clearing quarantine:', error);
    toast(
      i18nT('settings.system.maintenance.error.clearFailed', {
        defaultValue: 'Failed to clear quarantine',
      }),
      'error',
    );
  } finally {
    w.hideLoadingOverlay?.();
  }
}

function DatabaseCard({ db }: { db: ReturnType<typeof useDbInfo> }) {
  const { t } = useTranslation();
  const { info, load } = db;
  const [busy, setBusy] = useState(false);
  const [tables, setTables] = useState<TablesInfo | null>(null);
  const [said, setSaid] = useState<Said>(null);

  async function loadTables(measure: boolean) {
    try {
      const data = (await (
        await fetch(`/api/database/maintenance/tables${measure ? '?measure=1' : ''}`)
      ).json()) as TablesInfo;
      if (data.success) setTables(data);
    } catch (error) {
      console.error('Error loading table sizes:', error);
    }
  }
  // a measure runs on the server's own thread; ask again until it lands
  const measuring = tables?.measure?.state === 'running';
  useEffect(() => {
    if (!measuring) return;
    const timer = window.setTimeout(() => void loadTables(false), 3000);
    return () => window.clearTimeout(timer);
  }, [measuring, tables]);

  async function optimize() {
    setBusy(true);
    setSaid({
      tone: 'busy',
      text: t('settings.system.maintenance.db.tidying', {
        defaultValue: 'Tidying up the database…',
      }),
    });
    try {
      const data = (await (
        await fetch('/api/database/maintenance/optimize', { method: 'POST' })
      ).json()) as {
        success?: boolean;
        error?: string;
        elapsed_seconds?: number;
        pruned?: Record<string, number>;
        wal_after?: number;
      };
      if (data.success) {
        const rows = Object.values(data.pruned || {}).reduce((a, b) => a + b, 0);
        const wal = mb(data.wal_after || 0);
        toast(
          t('settings.system.maintenance.toast.dbTidied', { defaultValue: 'Database tidied up' }),
          'success',
        );
        setSaid({
          tone: 'ok',
          text: t('settings.system.maintenance.db.doneText', {
            seconds: data.elapsed_seconds,
            rows: rows.toLocaleString(),
            wal,
            defaultValue:
              'Done in {{seconds}}s. {{rows}} old cache and log rows removed, search indexes merged, write-ahead log now {{wal}}.',
          }),
        });
        void load();
      } else {
        const error =
          data.error ||
          t('settings.system.maintenance.error.unknown', { defaultValue: 'Unknown error' });
        toast(
          t('settings.system.maintenance.error.tidyFailedWhy', {
            error,
            defaultValue: 'Tidy up failed: {{error}}',
          }),
          'error',
        );
        setSaid({
          tone: 'bad',
          text: t('settings.system.maintenance.error.failedWhy', {
            error,
            defaultValue: 'Failed: {{error}}',
          }),
        });
      }
    } catch (error) {
      toast(
        t('settings.system.maintenance.error.tidyFailedWhy', {
          error: why(error),
          defaultValue: 'Tidy up failed: {{error}}',
        }),
        'error',
      );
      setSaid({
        tone: 'bad',
        text: t('settings.system.maintenance.error.failedWhy', {
          error: why(error),
          defaultValue: 'Failed: {{error}}',
        }),
      });
    } finally {
      setBusy(false);
    }
  }

  const shownTables = tables
    ? (tables.measure?.result?.tables?.length
        ? tables.measure.result.tables
        : (tables.estimates ?? [])
      ).slice(0, 15)
    : [];
  const measured = !!tables?.measure?.result?.tables?.length;
  const reclaim = (info?.free_pages || 0) > 0;

  return (
    <Card
      title={t('settings.system.maintenance.db.title', { defaultValue: 'Database' })}
      hint={t('settings.system.maintenance.db.hint', {
        defaultValue: "SoulSync's own file: your library, history and settings.",
      })}
    >
      <div id="db-maintenance-info">
        <Row label={t('settings.system.maintenance.db.sizeLabel', { defaultValue: 'Size' })}>
          <Value id="db-size-display">
            {info
              ? info.total_size_display
              : t('settings.system.maintenance.note.loading', { defaultValue: 'Loading…' })}
          </Value>
        </Row>
        <Row
          label={t('settings.system.maintenance.db.freeLabel', {
            defaultValue: 'Free space inside it',
          })}
          help={t('settings.system.maintenance.db.freeHelp', {
            defaultValue: 'What a compact would give back to the disk.',
          })}
        >
          <Value id="db-freepages-display">
            {!info
              ? t('settings.system.maintenance.note.loading', { defaultValue: 'Loading…' })
              : reclaim
                ? t('settings.system.maintenance.db.freeValue', {
                    size: info.free_size_display,
                    count: info.free_pages || 0,
                    pages: (info.free_pages || 0).toLocaleString(),
                    defaultValue: '{{size}} ({{pages}} pages)',
                  })
                : t('settings.system.maintenance.db.freeNone', {
                    defaultValue: 'None, fully compacted',
                  })}
          </Value>
        </Row>
        <Row
          label={t('settings.system.maintenance.db.walLabel', { defaultValue: 'Write-ahead log' })}
          help={t('settings.system.maintenance.db.walHelp', {
            defaultValue:
              'Recent writes waiting to be folded into the file. Tidy up folds them in.',
          })}
        >
          <Value id="db-wal-display">
            {info
              ? (info.wal_size_display ??
                t('settings.system.maintenance.db.walUnknown', { defaultValue: 'Unknown' }))
              : t('settings.system.maintenance.note.loading', { defaultValue: 'Loading…' })}
          </Value>
        </Row>
        <Row
          label={t('settings.system.maintenance.db.autoVacuumLabel', {
            defaultValue: 'Auto-vacuum',
          })}
        >
          <Value id="db-autovacuum-display">
            {info
              ? info.auto_vacuum_label
              : t('settings.system.maintenance.note.loading', { defaultValue: 'Loading…' })}
          </Value>
        </Row>
      </div>
      <Row
        label={t('settings.system.maintenance.db.tidyLabel', { defaultValue: 'Tidy up' })}
        help={t('settings.system.maintenance.db.tidyHelp', {
          defaultValue:
            'Safe any time: drops old rows from caches and logs that keep their own retention (never listening history or library data), merges the search indexes and folds the write-ahead log back in.',
        })}
        more={t('settings.system.maintenance.db.tidyMore', {
          defaultValue: 'It also runs on its own with Cache Maintenance.',
        })}
      >
        <Btn id="db-optimize-btn" icon="refresh" busy={busy} onClick={() => void optimize()}>
          {busy
            ? t('settings.system.maintenance.db.tidyingButton', { defaultValue: 'Tidying up…' })
            : t('settings.system.maintenance.db.tidyLabel', { defaultValue: 'Tidy up' })}
        </Btn>
      </Row>
      <Row
        label={t('settings.system.maintenance.db.biggestLabel', {
          defaultValue: 'Biggest tables',
        })}
        help={t('settings.system.maintenance.db.biggestHelp', {
          defaultValue:
            'Estimated from row counts at once, then measured on the server, which reads the whole file.',
        })}
      >
        <Btn id="db-measure-btn" busy={measuring} onClick={() => void loadTables(true)}>
          {measuring
            ? t('settings.system.maintenance.db.measuringButton', { defaultValue: 'Measuring…' })
            : t('settings.system.maintenance.db.biggestButton', {
                defaultValue: 'Show biggest tables',
              })}
        </Btn>
      </Row>
      {tables ? (
        <div className={s.cardPad} id="db-tables">
          {tables.measure?.state === 'error' ? (
            <Say tone="bad">
              {t('settings.system.maintenance.db.measureFailed', {
                error: tables.measure.error,
                defaultValue: 'Measuring failed: {{error}}',
              })}
            </Say>
          ) : null}
          <Items
            aria-label={t('settings.system.maintenance.db.biggestLabel', {
              defaultValue: 'Biggest tables',
            })}
          >
            {shownTables.map((row) => (
              <Item key={row.name}>
                <span className={`${itemClass.main} ${itemClass.mono}`}>{row.name}</span>
                <span className={itemClass.dim}>
                  {row.bytes != null
                    ? mb(row.bytes)
                    : t('settings.system.maintenance.db.aboutRows', {
                        count: row.rows || 0,
                        rows: (row.rows || 0).toLocaleString(),
                        defaultValue: 'about {{rows}} rows',
                      })}
                </span>
              </Item>
            ))}
          </Items>
          <FieldNote>
            {measuring
              ? t('settings.system.maintenance.db.noteMeasuring', {
                  defaultValue: 'Measuring every table, this reads the whole file…',
                })
              : measured
                ? t('settings.system.maintenance.db.noteMeasured', {
                    defaultValue: 'Measured sizes, biggest first.',
                  })
                : t('settings.system.maintenance.db.noteEstimates', {
                    defaultValue: 'Estimates from row counts, biggest first.',
                  })}
          </FieldNote>
        </div>
      ) : null}
      <SaidBox id="db-optimize-status" said={said} />
    </Card>
  );
}

function ArtworkCacheCard({
  store,
  cache: c,
}: {
  store: SettingsStore;
  cache: ReturnType<typeof useCache>;
}) {
  const { t } = useTranslation();
  const { cache, load } = c;
  const [busy, setBusy] = useState<'prune' | 'clear' | null>(null);
  const [said, setSaid] = useState<Said>(null);

  async function act(kind: 'prune' | 'clear') {
    if (kind === 'clear') {
      const ok = await window.showConfirmDialog?.({
        title: t('settings.system.maintenance.cache.clearTitle', {
          defaultValue: 'Clear the artwork cache?',
        }),
        message: t('settings.system.maintenance.cache.clearMessage', {
          defaultValue:
            'Every cached cover and poster is removed. Nothing is lost for good: images download again as pages need them, so the only cost is a slower first load.',
        }),
        confirmText: t('settings.system.maintenance.cache.clearButton', {
          defaultValue: 'Clear cache',
        }),
        cancelText: t('common.action.cancel', { defaultValue: 'Cancel' }),
      });
      if (!ok) return;
    }
    setBusy(kind);
    try {
      const response = await fetch(`/api/image-cache/${kind}`, { method: 'POST' });
      const data = (await response.json()) as {
        success?: boolean;
        error?: string;
        expired?: number;
        evicted?: number;
        removed?: number;
      };
      if (data.success) {
        if (kind === 'prune') {
          const freed = (data.expired || 0) + (data.evicted || 0);
          setSaid({
            tone: 'ok',
            text: freed
              ? t('settings.system.maintenance.cache.pruneDone', {
                  count: freed,
                  defaultValue_one: 'Removed {{count}} cached image.',
                  defaultValue_other: 'Removed {{count}} cached images.',
                })
              : t('settings.system.maintenance.cache.pruneNothing', {
                  defaultValue: 'Nothing to reclaim: the cache is already within its limits.',
                }),
          });
        } else {
          setSaid({
            tone: 'ok',
            text: t('settings.system.maintenance.cache.clearDone', {
              count: data.removed || 0,
              defaultValue_one: 'Cleared {{count}} cached image.',
              defaultValue_other: 'Cleared {{count}} cached images.',
            }),
          });
        }
        void load();
      } else {
        setSaid({
          tone: 'bad',
          text:
            data.error ||
            (kind === 'prune'
              ? t('settings.system.maintenance.cache.reclaimFailed', {
                  defaultValue: 'Could not reclaim space.',
                })
              : t('settings.system.maintenance.cache.clearFailed', {
                  defaultValue: 'Could not clear the cache.',
                })),
        });
      }
    } catch (error) {
      setSaid({
        tone: 'bad',
        text:
          kind === 'prune'
            ? t('settings.system.maintenance.cache.reclaimFailedWhy', {
                error: why(error),
                defaultValue: 'Could not reclaim space: {{error}}',
              })
            : t('settings.system.maintenance.cache.clearFailedWhy', {
                error: why(error),
                defaultValue: 'Could not clear the cache: {{error}}',
              }),
      });
    } finally {
      setBusy(null);
    }
  }

  const pending = cache?.pending || 0;
  const used = cache ? cacheBytes(cache.bytes) : '';
  const total = cache?.max_bytes ? cacheBytes(cache.max_bytes) : '';
  const entries = !cache
    ? t('settings.system.maintenance.note.loading', { defaultValue: 'Loading…' })
    : pending
      ? t('settings.system.maintenance.cache.entriesWaiting', {
          count: pending,
          entries: (cache.entries || 0).toLocaleString(),
          waiting: pending.toLocaleString(),
          defaultValue: '{{entries}} ({{waiting}} waiting)',
        })
      : (cache.entries || 0).toLocaleString();
  const size = !cache
    ? t('settings.system.maintenance.note.loading', { defaultValue: 'Loading…' })
    : cache.max_bytes
      ? t('settings.system.maintenance.cache.sizeOf', {
          used,
          total,
          defaultValue: '{{used}} of {{total}}',
        })
      : t('settings.system.maintenance.cache.sizeNoLimit', {
          used,
          defaultValue: '{{used}} (no limit)',
        });

  return (
    <Card
      title={t('settings.page.headings.artworkCache', { defaultValue: 'Artwork cache' })}
      hint={t('settings.system.maintenance.cache.hint', {
        defaultValue:
          'Local copies of covers and posters. Nothing in it is irreplaceable: an image downloads again when a page needs it.',
      })}
    >
      <Row
        label={t('settings.system.maintenance.cache.entriesLabel', {
          defaultValue: 'Cached images',
        })}
      >
        <Value id="imgcache-entries">{entries}</Value>
      </Row>
      <Row label={t('settings.system.maintenance.cache.diskLabel', { defaultValue: 'Disk used' })}>
        <Value id="imgcache-size">{size}</Value>
      </Row>
      <Row
        field
        label={t('settings.system.maintenance.cache.limitLabel', { defaultValue: 'Size limit' })}
        htmlFor="imgcache-max-mb"
        help={t('settings.system.maintenance.cache.limitHelp', {
          defaultValue:
            'The art used longest ago goes once the cache passes this size. 0 means no limit.',
        })}
      >
        <NumberField
          id="imgcache-max-mb"
          min="0"
          step="128"
          unit={t('settings.system.maintenance.cache.unitMb', { defaultValue: 'MB' })}
          value={c.maxMb}
          onChange={(event) => {
            c.setMaxMb(event.target.value);
            const n = parseInt(event.target.value, 10);
            store.set('image_cache', 'max_cache_mb', Number.isFinite(n) ? n : 0);
          }}
        />
      </Row>
      <Row
        label={t('settings.system.maintenance.cache.thumbsLabel', {
          defaultValue: 'Serve resized thumbnails',
        })}
        htmlFor="imgcache-thumbnails"
        help={t('settings.system.maintenance.cache.thumbsHelp', {
          defaultValue:
            "Resizes art on the server so a grid of tiles doesn't pull full-size originals.",
        })}
        more={t('settings.system.maintenance.cache.thumbsMore', {
          defaultValue:
            'Off by default. The big win on large libraries, at the cost of some CPU the first time each image is seen. Everything else about the cache is unchanged.',
        })}
      >
        <Switch
          id="imgcache-thumbnails"
          checked={c.thumbs}
          onChange={(event) => {
            c.setThumbs(event.target.checked);
            store.set('image_cache', 'thumbnails', event.target.checked);
          }}
        />
      </Row>
      <Row
        label={t('settings.system.maintenance.cache.reclaimLabel', {
          defaultValue: 'Reclaim space now',
        })}
        help={t('settings.system.maintenance.cache.reclaimHelp', {
          defaultValue:
            'Removes expired art and anything over the size limit, as the regular cleanup does.',
        })}
      >
        <Btn id="imgcache-prune-btn" busy={busy === 'prune'} onClick={() => void act('prune')}>
          {busy === 'prune'
            ? t('settings.system.maintenance.cache.reclaiming', { defaultValue: 'Reclaiming…' })
            : t('settings.system.maintenance.cache.reclaimButton', {
                defaultValue: 'Reclaim space',
              })}
        </Btn>
      </Row>
      <Row
        label={t('settings.system.maintenance.cache.clearLabel', {
          defaultValue: 'Clear the cache',
        })}
        help={t('settings.system.maintenance.cache.clearHelp', {
          defaultValue: 'Every cached image goes. Pages are slower the first time they open again.',
        })}
      >
        <Btn id="imgcache-clear-btn" busy={busy === 'clear'} onClick={() => void act('clear')}>
          {busy === 'clear'
            ? t('settings.system.maintenance.cache.clearing', { defaultValue: 'Clearing…' })
            : t('settings.system.maintenance.cache.clearButton', { defaultValue: 'Clear cache' })}
        </Btn>
      </Row>
      <SaidBox id="imgcache-status" said={said} />
    </Card>
  );
}

/** the actions that lock the database or delete files: runDatabaseVacuum,
 *  enableIncrementalVacuum, clearQuarantine. Each asks first */
function DangerZone({ db }: { db: ReturnType<typeof useDbInfo> }) {
  const { t } = useTranslation();
  const { info, load } = db;
  const [busy, setBusy] = useState<'vacuum' | 'incremental' | null>(null);
  const [said, setSaid] = useState<Said>(null);
  const noRoom = info?.vacuum_has_room === false;

  async function run(kind: 'vacuum' | 'incremental') {
    const vacuum = kind === 'vacuum';
    const ok = await window.showConfirmDialog?.(
      vacuum
        ? {
            title: t('settings.system.maintenance.danger.compactTitle', {
              defaultValue: 'Compact the database?',
            }),
            message: noRoom
              ? t('settings.system.maintenance.danger.compactMessageNoRoom', {
                  defaultValue:
                    'It rewrites the whole file. Back up first. It needs up to twice the size of the database free next to it, and the database is locked while it runs, which on a very large library can be a long time. There is not enough free disk space next to the database right now, so it will likely fail.',
                })
              : t('settings.system.maintenance.danger.compactMessage', {
                  defaultValue:
                    'It rewrites the whole file. Back up first. It needs up to twice the size of the database free next to it, and the database is locked while it runs, which on a very large library can be a long time.',
                }),
            confirmText: t('settings.system.maintenance.danger.compactConfirm', {
              defaultValue: 'Compact',
            }),
            cancelText: t('settings.system.maintenance.danger.notNow', {
              defaultValue: 'Not now',
            }),
            destructive: true,
          }
        : {
            title: t('settings.system.maintenance.danger.incrementalTitle', {
              defaultValue: 'Turn on incremental vacuum?',
            }),
            message: t('settings.system.maintenance.danger.incrementalMessage', {
              defaultValue:
                'It needs one full compact to switch on, which locks the database and can take over a minute on a large one. After that, freed space goes back to the disk in small batches on its own.',
            }),
            confirmText: t('settings.system.maintenance.danger.incrementalConfirm', {
              defaultValue: 'Turn it on',
            }),
            cancelText: t('settings.system.maintenance.danger.notNow', {
              defaultValue: 'Not now',
            }),
            destructive: true,
          },
    );
    if (!ok) return;
    setBusy(kind);
    setSaid({
      tone: 'busy',
      text: vacuum
        ? t('settings.system.maintenance.danger.compacting', {
            defaultValue: 'Compacting the database: this may take a while…',
          })
        : t('settings.system.maintenance.danger.turningOn', {
            defaultValue: 'Turning on incremental vacuum: this may take a while…',
          }),
    });
    try {
      const response = await fetch(
        vacuum
          ? '/api/database/maintenance/vacuum'
          : '/api/database/maintenance/enable-incremental-vacuum',
        { method: 'POST' },
      );
      const data = (await response.json()) as {
        success?: boolean;
        error?: string;
        elapsed_seconds?: number;
        saved_display?: string;
        already_enabled?: boolean;
      };
      if (data.success) {
        const done = vacuum
          ? t('settings.system.maintenance.danger.compacted', {
              seconds: data.elapsed_seconds,
              saved: data.saved_display,
              defaultValue: 'Database compacted in {{seconds}}s, saved {{saved}}',
            })
          : data.already_enabled
            ? t('settings.system.maintenance.danger.alreadyOn', { defaultValue: 'Already on' })
            : t('settings.system.maintenance.danger.turnedOn', {
                seconds: data.elapsed_seconds,
                saved: data.saved_display,
                defaultValue: 'Turned on in {{seconds}}s, saved {{saved}}',
              });
        toast(done, 'success');
        setSaid({
          tone: 'ok',
          text: vacuum
            ? t('settings.system.maintenance.danger.doneSaved', {
                seconds: data.elapsed_seconds,
                saved: data.saved_display,
                defaultValue: 'Done in {{seconds}}s. Saved {{saved}}.',
              })
            : done,
        });
        void load();
      } else {
        const error =
          data.error ||
          t('settings.system.maintenance.error.unknown', { defaultValue: 'Unknown error' });
        toast(
          vacuum
            ? t('settings.system.maintenance.error.vacuumFailedWhy', {
                error,
                defaultValue: 'Vacuum failed: {{error}}',
              })
            : t('settings.system.maintenance.error.failedWhy', {
                error,
                defaultValue: 'Failed: {{error}}',
              }),
          'error',
        );
        setSaid({
          tone: 'bad',
          text: t('settings.system.maintenance.error.failedWhy', {
            error,
            defaultValue: 'Failed: {{error}}',
          }),
        });
      }
    } catch (error) {
      toast(
        vacuum
          ? t('settings.system.maintenance.error.vacuumFailedWhy', {
              error: why(error),
              defaultValue: 'Vacuum failed: {{error}}',
            })
          : t('settings.system.maintenance.error.failedWhy', {
              error: why(error),
              defaultValue: 'Failed: {{error}}',
            }),
        'error',
      );
      setSaid({
        tone: 'bad',
        text: t('settings.system.maintenance.error.failedWhy', {
          error: why(error),
          defaultValue: 'Failed: {{error}}',
        }),
      });
    } finally {
      setBusy(null);
    }
  }

  const incremental = info?.auto_vacuum === 2 && busy !== 'incremental';
  return (
    <Card
      danger
      title={t('settings.system.maintenance.danger.title', { defaultValue: 'Danger zone' })}
      hint={t('settings.system.maintenance.danger.hint', {
        defaultValue: 'These lock the database while they run, or delete files. Each asks first.',
      })}
    >
      <Row
        label={t('settings.system.maintenance.danger.compactLabel', {
          defaultValue: 'Compact the database',
        })}
        help={t('settings.system.maintenance.danger.compactHelp', {
          defaultValue:
            'Rewrites the whole file to give its free space back to the disk. Back up first: it needs up to twice the size of the database free next to it and locks it while it runs.',
        })}
      >
        <Btn
          kind="danger"
          id="db-vacuum-btn"
          busy={busy === 'vacuum'}
          onClick={() => void run('vacuum')}
        >
          {busy === 'vacuum'
            ? t('settings.system.maintenance.danger.compactingButton', {
                defaultValue: 'Compacting…',
              })
            : t('settings.system.maintenance.danger.compactButton', {
                defaultValue: 'Compact database',
              })}
        </Btn>
      </Row>
      {noRoom ? (
        <div className={s.cardPad} id="db-vacuum-room">
          <Note>
            {t('settings.system.maintenance.danger.noRoomNote', {
              defaultValue:
                'There is not enough free disk space next to the database to compact it right now.',
            })}
          </Note>
        </div>
      ) : null}
      <Row
        label={t('settings.system.maintenance.danger.incrementalLabel', {
          defaultValue: 'Incremental vacuum',
        })}
        help={
          incremental
            ? t('settings.system.maintenance.danger.incrementalOnHelp', {
                defaultValue: 'On: freed space goes back to the disk in small batches on its own.',
              })
            : t('settings.system.maintenance.danger.incrementalOffHelp', {
                defaultValue: 'From then on, freed space goes back to the disk in small batches.',
              })
        }
        more={t('settings.system.maintenance.danger.incrementalMore', {
          defaultValue:
            'Switching it on needs one full compact, which locks the database while it runs.',
        })}
      >
        {incremental ? (
          <StatusWords tone="ok">
            {t('settings.system.maintenance.danger.statusOn', { defaultValue: 'On' })}
          </StatusWords>
        ) : null}
        <Btn
          kind="danger"
          id="db-incvacuum-btn"
          hidden={incremental}
          busy={busy === 'incremental'}
          onClick={() => void run('incremental')}
        >
          {busy === 'incremental'
            ? t('settings.system.maintenance.danger.turningOnButton', {
                defaultValue: 'Turning on…',
              })
            : t('settings.system.maintenance.danger.turnOnButton', {
                defaultValue: 'Turn on',
              })}
        </Btn>
      </Row>
      <Row
        label={t('settings.system.maintenance.danger.clearQuarantineLabel', {
          defaultValue: 'Clear quarantine',
        })}
        help={t('settings.system.maintenance.danger.clearQuarantineHelp', {
          defaultValue:
            'Deletes every file in the quarantine folder: the downloads that failed AcoustID or another check. This cannot be undone.',
        })}
      >
        <Btn kind="danger" id="quarantine-clear-btn" onClick={() => void clearQuarantine()}>
          {t('settings.system.maintenance.danger.clearQuarantineLabel', {
            defaultValue: 'Clear quarantine',
          })}
        </Btn>
      </Row>
      <SaidBox id="db-vacuum-status" said={said} />
    </Card>
  );
}

export function MaintenanceView({
  store,
  shown,
  opened,
}: {
  store: SettingsStore;
  /** the pill is on screen: what it shows reloads on each arrival */
  shown: boolean;
  opened: number;
}) {
  const db = useDbInfo(shown, opened);
  const cache = useCache(shown, opened);
  return (
    <>
      <div className={s.cards}>
        <DatabaseCard db={db} />
        <ArtworkCacheCard store={store} cache={cache} />
        <DangerZone db={db} />
      </div>
    </>
  );
}

// ── Developer: dev mode, the preview tools, Experimental ──

/** dev mode follows ss:dev-mode, which every switch of it sends (the load
 *  check, Activate, Hydrabase's disconnect) */
function useDevMode() {
  const [active, setActive] = useState(false);
  useEffect(() => {
    const follow = (event: Event) =>
      setActive((event as CustomEvent<{ enabled?: boolean }>).detail?.enabled === true);
    window.addEventListener('ss:dev-mode', follow);
    return () => window.removeEventListener('ss:dev-mode', follow);
  }, []);
  return active;
}

/** activateDevMode */
function DevModeCard({ active }: { active: boolean }) {
  const { t } = useTranslation();
  const [password, setPassword] = useState('');
  async function activate() {
    try {
      const response = await fetch('/api/dev-mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password }),
      });
      const data = (await response.json()) as { success?: boolean };
      if (data.success) {
        // the dashboard's Hydrabase orb, and this status, follow the event
        window.dispatchEvent(new CustomEvent('ss:dev-mode', { detail: { enabled: true } }));
        const nav = document.getElementById('hydrabase-nav');
        if (nav) nav.style.display = '';
        setPassword('');
        toast(
          t('settings.system.developer.toast.activated', { defaultValue: 'Dev mode activated' }),
          'success',
        );
      } else {
        toast(
          t('settings.system.developer.error.invalidPassword', {
            defaultValue: 'Invalid password',
          }),
          'error',
        );
      }
    } catch {
      toast(
        t('settings.system.developer.error.activateFailed', {
          defaultValue: 'Failed to activate dev mode',
        }),
        'error',
      );
    }
  }
  return (
    <Card
      title={t('settings.page.headings.developerMode', { defaultValue: 'Developer mode' })}
      hint={t('settings.system.developer.mode.hint', {
        defaultValue:
          "For SoulSync's maintainers: the advanced log viewer and the Hydrabase tools.",
      })}
      actions={
        <StatusWords id="dev-mode-status" tone={active ? 'ok' : 'idle'}>
          {active
            ? t('settings.system.developer.mode.active', { defaultValue: 'Active' })
            : t('settings.system.developer.mode.inactive', { defaultValue: 'Inactive' })}
        </StatusWords>
      }
    >
      <Row
        field
        label={t('settings.system.developer.mode.passwordLabel', { defaultValue: 'Password' })}
        htmlFor="dev-mode-password"
      >
        <FieldLine wrap>
          <TextField
            type="password"
            id="dev-mode-password"
            placeholder={t('settings.system.developer.mode.passwordPlaceholder', {
              defaultValue: 'Developer password',
            })}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          <Btn small kind="primary" onClick={() => void activate()}>
            {t('settings.system.developer.mode.activateButton', { defaultValue: 'Activate' })}
          </Btn>
        </FieldLine>
      </Row>
    </Card>
  );
}

/** preview tools, nothing saved. The weather preview and the setup preview
 *  are wired by their own modules, by id; they run once the controls are on
 *  the page (both are safe to run again) */
function PreviewToolsCard() {
  const { t } = useTranslation();
  useEffect(() => {
    // the shell's own copy: it is a separate bundle, and only its weather
    // state knows the sidebar weather is on
    window.initWeatherPreviewSettings?.();
    wireSetupPreviewControls();
  }, []);
  return (
    <Card
      title={t('settings.system.developer.preview.title', { defaultValue: 'Preview tools' })}
      hint={t('settings.system.developer.preview.hint', {
        defaultValue:
          'See a screen as it would look another day, or on first run. Nothing here is saved.',
      })}
    >
      <Row
        stack
        label={t('settings.system.developer.preview.weatherLabel', {
          defaultValue: 'Weather preview',
        })}
        htmlFor="sw-preview-preset"
        help={t('settings.system.developer.preview.weatherHelp', {
          defaultValue:
            'Shows any sky or holiday in the sidebar so you can check how it looks. Only this browser tab sees it.',
        })}
        more={t('settings.system.developer.preview.weatherMore', {
          defaultValue:
            "The weather line reads Preview while it's on. The date pretends it's another day, which sets the season and the holiday.",
        })}
      >
        <FieldLine wrap>
          <Select id="sw-preview-preset" defaultValue="">
            <option value="">
              {t('settings.system.developer.preview.optLiveWeather', {
                defaultValue: 'Live weather',
              })}
            </option>
          </Select>
          <Select
            id="sw-preview-holiday"
            aria-label={t('settings.system.developer.preview.ariaHoliday', {
              defaultValue: 'Holiday',
            })}
            defaultValue=""
          >
            <option value="">
              {t('settings.system.developer.preview.optHolidayByDate', {
                defaultValue: 'Holiday by date',
              })}
            </option>
            <option value="none">
              {t('settings.system.developer.preview.optNoHoliday', { defaultValue: 'No holiday' })}
            </option>
          </Select>
          <TextField
            type="date"
            id="sw-preview-date"
            aria-label={t('settings.system.developer.preview.ariaPretendDate', {
              defaultValue: 'Pretend date',
            })}
          />
          <Btn small id="sw-preview-reset">
            {t('settings.system.developer.preview.resetButton', { defaultValue: 'Back to live' })}
          </Btn>
        </FieldLine>
        <FieldNote>
          <span id="sw-preview-status">
            {t('settings.system.developer.preview.optLiveWeather', {
              defaultValue: 'Live weather',
            })}
          </span>
        </FieldNote>
      </Row>
      <Row
        stack
        label={t('settings.system.developer.preview.setupLabel', {
          defaultValue: 'Setup preview',
        })}
        htmlFor="ob-preview-step"
        help={t('settings.system.developer.preview.setupHelp', {
          defaultValue:
            'Runs the real first-run setup over the app, and throws everything away when you close it.',
        })}
        more={t('settings.system.developer.preview.setupMore', {
          defaultValue:
            'Settings, the profile, follows and sign-ins stay in the preview. Connection checks still talk to the real services, read only. A Preview tag stays in the corner the whole time.',
        })}
      >
        <FieldLine wrap>
          <Select
            id="ob-preview-step"
            aria-label={t('settings.system.developer.preview.ariaStartAt', {
              defaultValue: 'Start at',
            })}
            defaultValue="welcome"
          >
            <option value="welcome">
              {t('settings.system.developer.preview.optStartWelcome', {
                defaultValue: 'Start at Welcome',
              })}
            </option>
            <option value="account">
              {t('settings.system.developer.preview.optAccount', { defaultValue: 'Your account' })}
            </option>
            <option value="purpose">
              {t('settings.system.developer.preview.optPurpose', { defaultValue: "What it's for" })}
            </option>
            <option value="server">
              {t('settings.system.developer.preview.optServer', { defaultValue: 'Media server' })}
            </option>
            <option value="folders">
              {t('settings.system.developer.preview.optFolders', { defaultValue: 'Folders' })}
            </option>
            <option value="sources">
              {t('settings.system.developer.preview.optSources', {
                defaultValue: 'Download sources',
              })}
            </option>
            <option value="metadata">
              {t('settings.system.developer.preview.optMetadata', {
                defaultValue: 'Metadata and accounts',
              })}
            </option>
            <option value="video">
              {t('settings.system.developer.preview.optVideo', { defaultValue: 'Movies and TV' })}
            </option>
            <option value="library">
              {t('settings.system.developer.preview.optLibrary', { defaultValue: 'Make it yours' })}
            </option>
            <option value="ready">
              {t('settings.system.developer.preview.optReady', { defaultValue: 'Ready' })}
            </option>
          </Select>
          <Select
            id="ob-preview-env"
            aria-label={t('settings.system.developer.preview.ariaPretendEnv', {
              defaultValue: 'Pretend environment',
            })}
            defaultValue="real"
          >
            <option value="real">
              {t('settings.system.developer.preview.optEnvReal', {
                defaultValue: 'Detect for real',
              })}
            </option>
            <option value="docker">
              {t('settings.system.developer.preview.optEnvDocker', {
                defaultValue: 'Pretend Docker',
              })}
            </option>
            <option value="bare">
              {t('settings.system.developer.preview.optEnvBare', {
                defaultValue: 'Pretend bare metal',
              })}
            </option>
            <option value="empty">
              {t('settings.system.developer.preview.optEnvEmpty', {
                defaultValue: 'Pretend nothing found',
              })}
            </option>
          </Select>
          <Btn small id="ob-preview-open">
            {t('settings.system.developer.preview.openButton', { defaultValue: 'Open preview' })}
          </Btn>
        </FieldLine>
      </Row>
    </Card>
  );
}

export function DeveloperView({ store }: { store: SettingsStore }): ReactNode {
  const active = useDevMode();
  return (
    <>
      <div className={s.cards}>
        <DevModeCard active={active} />
        <PreviewToolsCard />
        <ExperimentalCard store={store} />
      </div>
    </>
  );
}
