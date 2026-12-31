/**
 * Connections > MetaSync: pairing SoulSync with the MetaSync companion (or a
 * pasted local key), the pool key handed over to it, its live status, and
 * disconnect. Every call goes to SoulSync's own /api/metasync endpoints, so
 * the browser never has to reach MetaSync. Its fields are not settings keys:
 * they save through PUT /api/metasync/settings, and a stored secret never
 * comes back here (an empty field means unchanged).
 *
 * It loads each time the Connections tab opens, as settings.js
 * loadMetaSyncSettings did from the tab switch. On the parts since
 * settings-bic phase 7: a hero, then one card per step, the status, and
 * Disconnect in a danger zone.
 */

import { Fragment, type ReactNode, useEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsTabProps } from '../host';

import { browserHref } from '../../onboarding/checklist-card';
import {
  Btn,
  Card,
  DangerRow,
  FieldNote,
  More,
  Note,
  Row,
  StatusWords,
  Switch,
  TextField,
} from '../ui';
import s from '../ui/settings.module.css';
import { text } from './source-panels';

type Shell = Window & {
  showToast?: (message: string, type?: string) => void;
  showConfirmDialog?: (o: {
    title: string;
    message: string;
    confirmText?: string;
    cancelText?: string;
    destructive?: boolean;
  }) => Promise<boolean>;
};
const shell = () => window as Shell;
const toast = (message: string, type: string) => shell().showToast?.(message, type);
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

type Answer = Record<string, unknown>;
async function msApi(method: string, path: string, body?: unknown): Promise<Answer> {
  const resp = await fetch(`/api/metasync${path}`, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return (await resp.json()) as Answer;
}

// the node's binding words, in plain language
const BINDING_TEXT: Record<string, string> = {
  get bound() {
    return i18nT('settings.connections.metasync.bindingBound', {
      defaultValue: 'Bound to the pool',
    });
  },
  get pending_approval() {
    return i18nT('settings.connections.metasync.bindingPending', {
      defaultValue: 'Waiting for approval in the portal',
    });
  },
  get auth_failed() {
    return i18nT('settings.connections.metasync.bindingAuthFailed', {
      defaultValue: 'Pool authentication failed',
    });
  },
  get unbound() {
    return i18nT('settings.connections.metasync.bindingUnbound', {
      defaultValue: 'Not bound yet',
    });
  },
  get not_checked() {
    return i18nT('settings.connections.metasync.bindingNotChecked', {
      defaultValue: 'Not checked yet',
    });
  },
  get not_connected() {
    return i18nT('settings.connections.metasync.bindingNotConnected', {
      defaultValue: 'No pool key on MetaSync',
    });
  },
  get not_applicable() {
    return i18nT('settings.connections.metasync.bindingDirect', {
      defaultValue: 'Direct key (no binding)',
    });
  },
};

interface Pool {
  name?: string;
  id?: string;
  url?: string;
  binding_status?: string;
  last_exchange_error?: string;
}

/** settings.js refreshMetaSyncStatus: the readout and its lines */
function statusLines(s: Answer, nodeUrl: string): ReactNode[] {
  const lines: ReactNode[] = [];
  if (s.node_fingerprint)
    lines.push(
      i18nT('settings.connections.metasync.statusId', {
        id: text(s.node_fingerprint),
        defaultValue: 'MetaSync ID: {{id}} (the same ID MetaSync shows in its dashboard)',
      }),
    );
  const pools = (Array.isArray(s.pools) ? s.pools : []) as Pool[];
  if (!pools.length)
    lines.push(
      i18nT('settings.connections.metasync.step2NoPool', {
        defaultValue: 'Step 2: no pool joined yet. Send your pool key above to join one.',
      }),
    );
  for (const p of pools) {
    const binding =
      BINDING_TEXT[p.binding_status || ''] ||
      p.binding_status ||
      i18nT('settings.connections.metasync.bindingUnknown', { defaultValue: 'Unknown' });
    const poolName =
      p.name ||
      p.id ||
      i18nT('settings.connections.metasync.poolFallback', { defaultValue: 'Pool' });
    let line = i18nT('settings.connections.metasync.poolLine', {
      name: poolName,
      url: p.url || '',
      binding,
      defaultValue: 'Pool {{name}} ({{url}}): {{binding}}',
    });
    if (p.last_exchange_error)
      line += i18nT('settings.connections.metasync.poolLastError', {
        error: p.last_exchange_error,
        defaultValue: '. Last error: {{error}}',
      });
    lines.push(line);
  }
  // step 3: is this install counted? a node starts in dry run and sends
  // nothing; an older node does not report dry_run at all
  const open = /^https?:\/\//i.test(nodeUrl) ? (
    <>
      {' '}
      <a href={browserHref(nodeUrl)} target="_blank" rel="noopener noreferrer">
        {i18nT('settings.connections.metasync.openMetaSync', { defaultValue: 'Open MetaSync' })}
      </a>
    </>
  ) : null;
  if (s.dry_run === true && pools.length) {
    const u = s.unsent_report as { week?: string; signal_count?: number } | undefined;
    lines.push(
      u && u.week ? (
        <>
          {i18nT('settings.connections.metasync.dryRunReady', {
            week: u.week,
            signals: text(u.signal_count),
            defaultValue:
              "Step 3: dry run is on. Your report for {{week}} is ready ({{signals}} anonymous album signals) and nothing was sent, so this install isn't counted yet. Check it and press Start sending in MetaSync.",
          })}
          {open}
        </>
      ) : (
        <>
          {i18nT('settings.connections.metasync.dryRunOn', {
            defaultValue:
              'Step 3: dry run is on, so MetaSync builds your weekly report but sends nothing yet.',
          })}
          {open}
        </>
      ),
    );
  } else if (s.dry_run === false && pools.length) {
    lines.push(
      i18nT('settings.connections.metasync.sendingOn', {
        defaultValue: 'Step 3: sending. One anonymous report a week, nothing else.',
      }),
    );
  }
  const net = s.network as
    | { installs?: number; publish_threshold?: number; week?: string }
    | undefined;
  if (net && Number.isInteger(net.installs) && Number.isInteger(net.publish_threshold)) {
    const installs = net.installs as number;
    const threshold = net.publish_threshold as number;
    const week =
      net.week || i18nT('settings.connections.metasync.lastWeek', { defaultValue: 'last week' });
    const reported = i18nT('settings.connections.metasync.networkInstalls', {
      count: installs,
      week,
      defaultValue_one: 'The network: {{count}} install reported {{week}}.',
      defaultValue_other: 'The network: {{count}} installs reported {{week}}.',
    });
    const charts =
      installs < threshold
        ? i18nT('settings.connections.metasync.chartsStart', {
            count: threshold,
            defaultValue:
              'Charts from the network start at {{count}} installs per album; until then they fill from ListenBrainz.',
          })
        : i18nT('settings.connections.metasync.chartsThreshold', {
            count: threshold,
            defaultValue: 'An album charts once {{count}} installs report it in a week.',
          });
    lines.push(`${reported} ${charts}`);
  }
  if (s.pairing_status === 'pending')
    lines.push(
      i18nT('settings.connections.metasync.pairingPending', {
        defaultValue: 'A pairing request is waiting for approval in the MetaSync dashboard.',
      }),
    );
  return lines;
}

interface HearView {
  compute_enabled: boolean;
  /** nobody chose yet, and the library is too big to just start */
  asks_first: boolean;
  network_ask_enabled: boolean;
  answering_enabled: boolean | null;
  node_configured: boolean;
  node_error: 'too_old' | 'not_there' | null;
  estimated_bytes: number | null;
  library_tracks: number | null;
  node_status: { tracks?: number; bytes_used?: number; data_dir?: string } | null;
}

const hearSize = (bytes: number) => {
  const gb = bytes / 1024 ** 3;
  if (gb >= 1) return `${gb >= 10 ? Math.round(gb) : gb.toFixed(1)} GB`;
  return `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;
};

/** where the fingerprints stand, in a sentence or two */
export function hearLines(hear: HearView | null): string[] {
  if (!hear)
    return [
      i18nT('settings.connections.metasync.hearChecking', {
        defaultValue: 'Checking with MetaSync.',
      }),
    ];
  if (!hear.node_configured)
    return [
      i18nT('settings.connections.metasync.hearConnectFirst', {
        defaultValue: 'Connect MetaSync first, it keeps the fingerprints.',
      }),
    ];
  const lines: string[] = [];
  const songs = hear.library_tracks;
  const all =
    songs != null && hear.estimated_bytes != null
      ? i18nT('settings.connections.metasync.hearSongsNeed', {
          count: songs,
          formatted: songs.toLocaleString(),
          size: hearSize(hear.estimated_bytes),
          defaultValue: '{{formatted}} songs need about {{size}}',
        })
      : '';
  if (hear.node_error === 'too_old')
    lines.push(
      i18nT('settings.connections.metasync.hearNodeTooOld', {
        defaultValue: 'Your MetaSync needs an update before it can do this.',
      }),
    );
  else if (hear.node_error)
    lines.push(
      i18nT('settings.connections.metasync.hearNotAnswering', {
        defaultValue: "MetaSync isn't answering right now.",
      }),
    );
  else if (hear.node_status?.tracks) {
    const { tracks, bytes_used, data_dir } = hear.node_status;
    const formatted = tracks.toLocaleString();
    const size = bytes_used == null ? '' : hearSize(bytes_used);
    const dir = data_dir || '';
    if (size && dir)
      lines.push(
        i18nT('settings.connections.metasync.hearSongsSizeDir', {
          count: tracks,
          formatted,
          size,
          dir,
          defaultValue: '{{formatted}} songs are in, {{size}} in {{dir}}.',
        }),
      );
    else if (size)
      lines.push(
        i18nT('settings.connections.metasync.hearSongsSize', {
          count: tracks,
          formatted,
          size,
          defaultValue: '{{formatted}} songs are in, {{size}}.',
        }),
      );
    else if (dir)
      lines.push(
        i18nT('settings.connections.metasync.hearSongsDir', {
          count: tracks,
          formatted,
          dir,
          defaultValue: '{{formatted}} songs are in in {{dir}}.',
        }),
      );
    else
      lines.push(
        i18nT('settings.connections.metasync.hearSongsPlain', {
          count: tracks,
          formatted,
          defaultValue: '{{formatted}} songs are in.',
        }),
      );
  }
  if (hear.asks_first && all)
    lines.push(
      i18nT('settings.connections.metasync.hearBigLibrary', {
        all,
        defaultValue:
          "Your library is a big one: {{all}} on MetaSync's computer, and days to work out. It starts when you switch it on.",
      }),
    );
  else if (all)
    lines.push(
      i18nT('settings.connections.metasync.hearAll', {
        all,
        defaultValue: "All {{all}} on MetaSync's computer.",
      }),
    );
  return lines;
}

/** _msAutoDetectTried: one auto-detect a page load, not one a Settings visit
 *  (the page unmounts when it is left; SETTINGS_PORT.md step V4c) */
export const detectTried = { done: false };

export function MetaSyncSection({ opened }: Pick<SettingsTabProps, 'opened'>) {
  const { t } = useTranslation();
  const [nodeUrl, setNodeUrl] = useState('');
  const [poolUrl, setPoolUrl] = useState('');
  const [poolKey, setPoolKey] = useState('');
  const [localKey, setLocalKey] = useState('');
  const [poolKeySet, setPoolKeySet] = useState(false);
  const [connected, setConnected] = useState<{ on: boolean; id: string }>({ on: false, id: '' });
  const [pair, setPair] = useState<{ code: string; fingerprint: string } | null>(null);
  const [hear, setHear] = useState<HearView | null>(null);
  const [status, setStatus] = useState(() =>
    t('settings.connections.metasync.loading', { defaultValue: 'Loading...' }),
  );
  const [statusTone, setStatusTone] = useState<'idle' | 'ok' | 'warn'>('idle');
  const [detail, setDetail] = useState<ReactNode[]>([]);
  const nodeField = useRef<HTMLInputElement>(null);
  const poolField = useRef<HTMLInputElement>(null);
  // what the status line reads for the Open MetaSync link: the field as it is
  const nodeNow = useRef('');
  nodeNow.current = nodeUrl;

  /** find the node in the usual places; fills the field on a find */
  async function detect() {
    try {
      const data = await msApi('POST', '/detect');
      if (data?.success && data.found && data.node_url) {
        setNodeUrl(text(data.node_url));
        nodeNow.current = text(data.node_url);
        return text(data.node_url);
      }
    } catch (error) {
      console.error('metasync detect failed', error);
    }
    return '';
  }

  async function refreshStatus() {
    try {
      const data = await msApi('GET', '/status');
      if (!data || data.success !== true) {
        setStatus(
          text(data?.error) ||
            t('settings.connections.metasync.statusUnavailable', {
              defaultValue: 'MetaSync status unavailable',
            }),
        );
        setStatusTone('warn');
        setDetail([]);
        return;
      }
      const s = (data.status || {}) as Answer;
      setStatus(
        s.soulsync_connected
          ? t('settings.connections.metasync.step1Connected', {
              version: text(s.version),
              defaultValue:
                'Step 1: connected to MetaSync {{version}}, which is reading this SoulSync',
            })
          : t('settings.connections.metasync.step1Pending', {
              version: text(s.version),
              defaultValue:
                'Step 1: connected to MetaSync {{version}}, which is not reading this SoulSync yet',
            }),
      );
      setStatusTone(s.soulsync_connected ? 'ok' : 'warn');
      setDetail(statusLines(s, nodeNow.current.trim()));
    } catch {
      setStatus(
        t('settings.connections.metasync.statusUnavailable', {
          defaultValue: 'MetaSync status unavailable',
        }),
      );
      setStatusTone('warn');
      setDetail([]);
    }
  }

  async function load() {
    try {
      const data = await msApi('GET', '');
      if (!data || data.success !== true) {
        setStatus(
          t('settings.connections.metasync.loadFailed', {
            defaultValue: 'Could not load MetaSync settings',
          }),
        );
        setStatusTone('warn');
        return;
      }
      // a field being typed in is left alone
      if (document.activeElement !== nodeField.current) {
        setNodeUrl(text(data.node_url));
        nodeNow.current = text(data.node_url);
      }
      if (document.activeElement !== poolField.current) setPoolUrl(text(data.pool_url));
      setPoolKeySet(!!data.pool_key_set);
      setConnected(
        data.local_key_set
          ? { on: true, id: data.node_fingerprint ? text(data.node_fingerprint) : '' }
          : { on: false, id: '' },
      );
      await refreshStatus();
      // auto-detect once a page load, only while there is nothing to lose
      if (!detectTried.done && !data.local_key_set && !nodeNow.current.trim()) {
        detectTried.done = true;
        const found = await detect();
        if (found) {
          setStatus(
            t('settings.connections.metasync.foundNode', {
              url: found,
              defaultValue:
                'Found MetaSync on this machine at {{url}}. Press Connect to pair with it.',
            }),
          );
          setStatusTone('idle');
        }
      }
    } catch (error) {
      console.error('metasync settings load failed', error);
      setStatus(
        t('settings.connections.metasync.loadFailed', {
          defaultValue: 'Could not load MetaSync settings',
        }),
      );
      setStatusTone('warn');
    }
  }

  async function loadHear() {
    try {
      const data = await msApi('GET', '/hear');
      if (data?.success) setHear(data as unknown as HearView);
    } catch {
      // the rest of the page stands without it
    }
  }

  async function saveHear(body: Record<string, unknown>) {
    try {
      const data = await msApi('PUT', '/hear', body);
      if (data?.success) {
        setHear(data as unknown as HearView);
        toast(t('settings.connections.metasync.saved', { defaultValue: 'Saved' }), 'success');
      } else {
        toast(
          text(data?.error) ||
            t('settings.connections.metasync.saveThatFailed', {
              defaultValue: "Couldn't save that",
            }),
          'error',
        );
        void loadHear();
      }
    } catch (error) {
      toast(
        t('settings.connections.metasync.saveThatFailedWith', {
          error: errText(error),
          defaultValue: "Couldn't save that: {{error}}",
        }),
        'error',
      );
      void loadHear();
    }
  }

  useEffect(() => {
    if (opened > 0) {
      void load();
      void loadHear();
    }
  }, [opened]); // eslint-disable-line react-hooks/exhaustive-deps

  async function save() {
    const body: Answer = { node_url: nodeUrl.trim(), pool_url: poolUrl.trim() };
    if (poolKey.trim()) body.pool_key = poolKey.trim();
    if (localKey.trim()) body.local_api_key = localKey.trim();
    try {
      const data = await msApi('PUT', '/settings', body);
      if (data.success) {
        toast(
          t('settings.connections.metasync.settingsSaved', {
            defaultValue: 'MetaSync settings saved',
          }),
          'success',
        );
        setPoolKey('');
        setLocalKey('');
        void load();
      } else {
        toast(
          text(data.error) ||
            t('settings.connections.metasync.saveSettingsFailed', {
              defaultValue: 'Could not save MetaSync settings',
            }),
          'error',
        );
      }
    } catch (error) {
      toast(
        t('settings.connections.metasync.saveSettingsFailedWith', {
          error: errText(error),
          defaultValue: 'Could not save MetaSync settings: {{error}}',
        }),
        'error',
      );
    }
  }

  async function pairRequest() {
    // the node URL goes with the request, so claim and handoff use the same one
    let url = nodeUrl.trim();
    if (!url) url = await detect();
    if (!url) {
      toast(
        t('settings.connections.metasync.enterUrl', {
          defaultValue: 'Enter the MetaSync URL first',
        }),
        'error',
      );
      return;
    }
    try {
      const data = await msApi('POST', '/pair/request', { node_url: url });
      if (!data.success) {
        toast(
          text(data.error) ||
            t('settings.connections.metasync.pairFailed', {
              defaultValue: 'Pairing request failed',
            }),
          'error',
        );
        return;
      }
      setPair({ code: text(data.pairing_code), fingerprint: text(data.node_fingerprint) });
      toast(
        t('settings.connections.metasync.approvePairing', {
          defaultValue: 'Approve the pairing in the MetaSync dashboard',
        }),
        'success',
      );
    } catch (error) {
      toast(
        t('settings.connections.metasync.pairFailedWith', {
          error: errText(error),
          defaultValue: 'Pairing request failed: {{error}}',
        }),
        'error',
      );
    }
  }

  async function pairClaim() {
    try {
      const data = await msApi('POST', '/pair/claim');
      if (data.success) {
        toast(
          t('settings.connections.metasync.metaSyncConnected', {
            defaultValue: 'MetaSync connected',
          }),
          'success',
        );
        setPair(null);
        void load();
      } else {
        toast(
          text(data.error) ||
            t('settings.connections.metasync.connectFinishFailed', {
              defaultValue: 'Could not finish connecting',
            }),
          'error',
        );
      }
    } catch (error) {
      toast(
        t('settings.connections.metasync.connectFinishFailedWith', {
          error: errText(error),
          defaultValue: 'Could not finish connecting: {{error}}',
        }),
        'error',
      );
    }
  }

  async function handoff() {
    // unsaved field values ride along; the server keeps what it used
    const body: Answer = { pool_url: poolUrl.trim() };
    if (poolKey.trim()) body.pool_key = poolKey.trim();
    try {
      const data = await msApi('POST', '/handoff', body);
      if (!data.success) {
        toast(
          text(data.error) ||
            t('settings.connections.metasync.handoffFailed', { defaultValue: 'Handoff failed' }),
          'error',
        );
        return;
      }
      if (data.exchange_status === 'bound')
        toast(
          t('settings.connections.metasync.handoffBound', {
            defaultValue: 'Pool key handed over. MetaSync is bound to the pool',
          }),
          'success',
        );
      else if (data.exchange_status === 'binding_pending')
        toast(
          t('settings.connections.metasync.handoffPending', {
            defaultValue: 'Pool key handed over, waiting for approval in the portal',
          }),
          'warning',
        );
      else if (data.exchange_status === 'error') {
        const reason =
          text(data.exchange_error) ||
          t('settings.connections.metasync.unknownError', { defaultValue: 'unknown error' });
        toast(
          t('settings.connections.metasync.handoffExchangeFailed', {
            error: reason,
            defaultValue: 'Pool key handed over, but the pool exchange failed: {{error}}',
          }),
          'error',
        );
      } else
        toast(
          t('settings.connections.metasync.handoffDone', {
            defaultValue: 'Pool key handed over to MetaSync',
          }),
          'success',
        );
      void load();
    } catch (error) {
      toast(
        t('settings.connections.metasync.handoffFailedWith', {
          error: errText(error),
          defaultValue: 'Handoff failed: {{error}}',
        }),
        'error',
      );
    }
  }

  async function disconnect() {
    const ok = await shell().showConfirmDialog?.({
      title: t('settings.connections.metasync.disconnectTitle', {
        defaultValue: 'Disconnect MetaSync?',
      }),
      message: t('settings.connections.metasync.disconnectMessage', {
        defaultValue:
          'The pool key on MetaSync is cleared and the SoulSync key it holds is revoked. Your pool key stays saved here.',
      }),
      confirmText: t('settings.connections.metasync.disconnect', { defaultValue: 'Disconnect' }),
      cancelText: t('common.action.cancel', { defaultValue: 'Cancel' }),
      destructive: true,
    });
    if (!ok) return;
    try {
      const data = await msApi('POST', '/disconnect');
      if (data.success) {
        toast(
          data.node_notified
            ? t('settings.connections.metasync.disconnected', {
                defaultValue: 'MetaSync disconnected',
              })
            : t('settings.connections.metasync.disconnectedOffline', {
                defaultValue:
                  'Disconnected here. MetaSync could not be reached, so clear its pool key from its dashboard too',
              }),
          'success',
        );
        setPair(null);
        void load();
      } else {
        toast(
          text(data.error) ||
            t('settings.connections.metasync.disconnectFailed', {
              defaultValue: 'Disconnect failed',
            }),
          'error',
        );
      }
    } catch (error) {
      toast(
        t('settings.connections.metasync.disconnectFailedWith', {
          error: errText(error),
          defaultValue: 'Disconnect failed: {{error}}',
        }),
        'error',
      );
    }
  }

  const linked = connected.on;
  const connectedText = connected.on
    ? connected.id
      ? t('settings.connections.metasync.connectedWithId', {
          id: connected.id,
          defaultValue: 'Connected, MetaSync ID {{id}}',
        })
      : t('settings.connections.metasync.connected', { defaultValue: 'Connected' })
    : t('settings.connections.metasync.notConnected', { defaultValue: 'Not connected' });

  return (
    <div data-metasync="">
      <div className={s.cards}>
        <div className={s.stack}>
          <Note info>
            {t('settings.connections.metasync.introNote', {
              defaultValue:
                'MetaSync is a small companion program that runs next to SoulSync and joins pools for you. The first pool is SIN, the signal network. Step 1 connects the two programs on this machine; step 2 joins a pool, and MetaSync does the joining: SoulSync never talks to a pool itself, it only hands MetaSync your pool key. Installing MetaSync joins nothing by itself.',
            })}
          </Note>
        </div>

        <Card
          title={t('settings.connections.metasync.step1Title', {
            defaultValue: 'Step 1: connect SoulSync and MetaSync',
          })}
          hint={t('settings.connections.metasync.step1Hint', {
            defaultValue: 'On this machine. Nothing is shared yet.',
          })}
          actions={
            <Btn kind={linked ? undefined : 'primary'} onClick={() => void pairRequest()}>
              {t('settings.connections.metasync.connect', { defaultValue: 'Connect' })}
            </Btn>
          }
        >
          <Row
            field
            label={t('settings.connections.metasync.connectionLabel', {
              defaultValue: 'Connection',
            })}
            help={t('settings.connections.metasync.connectionHelp', {
              defaultValue:
                "Connect shows a code here and in MetaSync's dashboard. Approve it there and the two programs swap keys on their own.",
            })}
            more={t('settings.connections.metasync.connectionMore', {
              defaultValue:
                'MetaSync gets a key to read this SoulSync, SoulSync gets a key to talk to MetaSync. You never type or see either key.',
            })}
          >
            <StatusWords id="metasync-connect-state" tone={linked ? 'ok' : 'idle'}>
              {connectedText}
            </StatusWords>
          </Row>
          <div
            id="metasync-pair-box"
            className={s.cardPad}
            style={{ display: pair ? undefined : 'none' }}
          >
            <Note
              info
              action={
                <Btn kind="primary" onClick={() => void pairClaim()}>
                  {t('settings.connections.metasync.pairApproved', {
                    defaultValue: 'I approved it, finish connecting',
                  })}
                </Btn>
              }
            >
              {t('settings.connections.metasync.pairNoteLead', {
                defaultValue: 'MetaSync is showing a pairing request. Code',
              })}{' '}
              <strong id="metasync-pair-code" className={s.keyName}>
                {pair?.code || ''}
              </strong>
              {t('settings.connections.metasync.pairNoteMid', {
                defaultValue: ", MetaSync's ID",
              })}{' '}
              <code id="metasync-pair-fingerprint">{pair?.fingerprint || ''}</code>
              {t('settings.connections.metasync.pairNoteTail', {
                defaultValue:
                  '. Check both match its dashboard and approve it there, then finish here. Codes last 10 minutes, and the code on its own connects nothing.',
              })}
            </Note>
          </div>
          <Row
            field
            label={t('settings.connections.metasync.nodeUrlLabel', {
              defaultValue: 'MetaSync URL',
            })}
            htmlFor="metasync-node-url"
            help={t('settings.connections.metasync.nodeUrlHelp', {
              defaultValue:
                'Where the MetaSync program answers. On this same machine SoulSync finds it on its own (port 8790): type an address only if MetaSync lives somewhere else.',
            })}
          >
            <TextField
              wide
              mono
              id="metasync-node-url"
              placeholder="http://localhost:8790"
              ref={nodeField}
              value={nodeUrl}
              onChange={(event) => setNodeUrl(event.target.value)}
            />
          </Row>
          <More
            label={t('settings.connections.metasync.moreManual', {
              defaultValue: 'Connect with a key instead',
            })}
            names={t('settings.connections.metasync.moreManualNames', {
              defaultValue: 'paste a local API key',
            })}
          >
            <Row
              field
              label={t('settings.connections.metasync.localKeyLabel', {
                defaultValue: 'MetaSync local API key',
              })}
              htmlFor="metasync-local-key"
              help={t('settings.connections.metasync.localKeyHelp', {
                defaultValue:
                  "Pairing does this for you. The manual way: create a local API key in MetaSync's dashboard, paste it here, then Save below.",
              })}
            >
              <TextField
                wide
                mono
                type="password"
                id="metasync-local-key"
                placeholder={t('settings.connections.metasync.localKeyPlaceholder', {
                  defaultValue: 'Paste to connect manually',
                })}
                autoComplete="off"
                value={localKey}
                onChange={(event) => setLocalKey(event.target.value)}
              />
            </Row>
          </More>
        </Card>

        <Card
          title={t('settings.connections.metasync.step2Title', {
            defaultValue: 'Step 2: join a pool',
          })}
          hint={t('settings.connections.metasync.step2Hint', {
            defaultValue: 'Optional. MetaSync joins and does all the talking.',
          })}
          actions={
            <Btn kind={linked ? 'primary' : undefined} onClick={() => void handoff()}>
              {t('settings.connections.metasync.sendPoolKey', {
                defaultValue: 'Send pool key to MetaSync',
              })}
            </Btn>
          }
        >
          <Row
            label={t('settings.connections.metasync.whatPoolLabel', {
              defaultValue: 'What a pool is',
            })}
            help={t('settings.connections.metasync.whatPoolHelp', {
              defaultValue:
                'SIN, the SoulSync Intelligence Network, collects anonymous taste signals from SoulSync installs and turns them into shared playlists like Trending and Most Wanted.',
            })}
            more={
              <>
                {t('settings.connections.metasync.poolMoreLead', {
                  defaultValue:
                    'Bulk counts of what people watchlist and wishlist, never your personal data. MetaSync swaps your key for short-lived access tokens, so the key itself stays between you and MetaSync. Nothing is joined until you send the key. No key yet?',
                })}{' '}
                <a href="https://metasync.ssync.net" target="_blank" rel="noopener">
                  {t('settings.connections.metasync.sinFrontDesk', {
                    defaultValue: 'Get one at the SIN front desk',
                  })}
                </a>
                {t('settings.connections.metasync.poolMoreTail', {
                  defaultValue: ': sign in there, create a key, then put it below.',
                })}
              </>
            }
          />
          <Row
            field
            label={t('settings.connections.metasync.poolUrlLabel', { defaultValue: 'Pool URL' })}
            htmlFor="metasync-pool-url"
            help={t('settings.connections.metasync.poolUrlHelp', {
              defaultValue: 'From your pool account.',
            })}
          >
            <TextField
              wide
              mono
              id="metasync-pool-url"
              placeholder={t('settings.connections.metasync.poolUrlPlaceholder', {
                defaultValue: 'Pool URL from your pool account',
              })}
              ref={poolField}
              value={poolUrl}
              onChange={(event) => setPoolUrl(event.target.value)}
            />
          </Row>
          <Row
            field
            label={t('settings.connections.metasync.poolKeyLabel', { defaultValue: 'Pool key' })}
            htmlFor="metasync-pool-key"
            help={t('settings.connections.metasync.poolKeyHelp', {
              defaultValue:
                'Your own key for the pool. SoulSync keeps it only to hand it to MetaSync when you press Send, and never uses it itself.',
            })}
          >
            <TextField
              wide
              mono
              type="password"
              id="metasync-pool-key"
              autoComplete="off"
              placeholder={
                poolKeySet
                  ? t('settings.connections.metasync.poolKeyPlaceholderSaved', {
                      defaultValue: 'Saved, type a new key only to replace it',
                    })
                  : t('settings.connections.metasync.poolKeyPlaceholder', {
                      defaultValue: 'Your pool account key',
                    })
              }
              value={poolKey}
              onChange={(event) => setPoolKey(event.target.value)}
            />
          </Row>
          <Row
            label={t('settings.connections.metasync.keepLabel', {
              defaultValue: 'Keep these for later',
            })}
            help={t('settings.connections.metasync.keepHelp', {
              defaultValue:
                'Save stores the URLs and keys you typed without sending anything. Send pool key is what joins the pool.',
            })}
          >
            <Btn onClick={() => void save()}>
              {t('common.action.save', { defaultValue: 'Save' })}
            </Btn>
          </Row>
        </Card>

        <Card
          title={t('settings.connections.metasync.statusTitle', { defaultValue: 'Status' })}
          hint={t('settings.connections.metasync.statusHint', {
            defaultValue: 'What MetaSync says now',
          })}
          actions={
            <Btn icon="refresh" onClick={() => void refreshStatus()}>
              {t('settings.connections.metasync.refreshStatus', { defaultValue: 'Refresh status' })}
            </Btn>
          }
        >
          <Row label="MetaSync" stack>
            <StatusWords id="metasync-status" tone={statusTone} className={s.stWrap}>
              {status}
            </StatusWords>
            <FieldNote id="metasync-status-detail">
              {detail.map((line, i) => (
                <Fragment key={i}>
                  {i ? <br /> : null}
                  {line}
                </Fragment>
              ))}
            </FieldNote>
          </Row>
        </Card>

        <Card
          title={t('settings.connections.metasync.hearTitle', { defaultValue: 'Hear' })}
          hint={t('settings.connections.metasync.hearHint', {
            defaultValue: 'Hold your phone up to a song and your own library says what it is',
          })}
        >
          <Row
            label={t('settings.connections.metasync.fingerprintLabel', {
              defaultValue: 'Fingerprint my library',
            })}
            htmlFor="hear-compute"
            help={t('settings.connections.metasync.fingerprintHelp', {
              defaultValue:
                'Every song gets a small fingerprint, in the background, so it can be recognised by its sound. MetaSync keeps them. It makes room for whoever is playing something.',
            })}
          >
            <Switch
              id="hear-compute"
              checked={!!hear?.compute_enabled}
              disabled={!hear?.node_configured}
              onChange={(event) => void saveHear({ compute_enabled: event.target.checked })}
            />
          </Row>
          <Row
            label={t('settings.connections.metasync.soFarLabel', { defaultValue: 'So far' })}
            stack
          >
            <FieldNote>{hearLines(hear).join(' ')}</FieldNote>
          </Row>
          <Row
            label={t('settings.connections.metasync.askServersLabel', {
              defaultValue: 'Ask other servers too',
            })}
            htmlFor="hear-network-ask"
            help={t('settings.connections.metasync.askServersHelp', {
              defaultValue:
                "For a song you don't have, the other SoulSyncs on the network are asked. They get the fingerprint of a few seconds, never the sound, and see that somebody is hearing that song now.",
            })}
          >
            <Switch
              id="hear-network-ask"
              checked={!!hear?.network_ask_enabled}
              disabled={!hear?.node_configured}
              onChange={(event) => void saveHear({ network_ask_enabled: event.target.checked })}
            />
          </Row>
          <Row
            label={t('settings.connections.metasync.answerServersLabel', {
              defaultValue: 'Answer other servers',
            })}
            htmlFor="hear-answering"
            help={t('settings.connections.metasync.answerServersHelp', {
              defaultValue:
                'When somebody else asks and the song is in your library, MetaSync tells them its name. They can tell that a server here has it.',
            })}
          >
            <Switch
              id="hear-answering"
              checked={!!hear?.answering_enabled}
              disabled={!hear || hear.answering_enabled === null}
              onChange={(event) => void saveHear({ answering_enabled: event.target.checked })}
            />
          </Row>
        </Card>

        <Card
          title={t('settings.connections.metasync.dangerZone', { defaultValue: 'Danger zone' })}
          danger
        >
          <DangerRow
            label={t('settings.connections.metasync.disconnectLabel', {
              defaultValue: 'Disconnect MetaSync',
            })}
            help={t('settings.connections.metasync.disconnectHelp', {
              defaultValue:
                "Undoes step 1 and step 2: MetaSync leaves the pool, the key it reads this SoulSync with is revoked, and SoulSync forgets MetaSync's key. Your pool key stays saved above.",
            })}
            action={t('settings.connections.metasync.disconnect', { defaultValue: 'Disconnect' })}
            onAction={() => void disconnect()}
          />
        </Card>
      </div>
    </div>
  );
}
