/**
 * Processync workers, in Settings > Devices: the idle machines in the
 * house that take heavy work off this server: song analysis, loudness,
 * intros and credits, preview thumbnails, Hear fingerprints. A worker pairs with
 * its own key, shows its owner a short code, and does nothing until it
 * is approved here; approving leaves it switched off, and the switch
 * beside it is what turns it on. Workers hold nothing of the library:
 * they borrow one file at a time and hand back what they made of it.
 */

import { useCallback, useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import { Btn, Card, Item, itemClass, Items, Note, Row, StatusWords, Switch } from '../../ui';
import css from './devices.module.css';
import { groupFingerprint } from './server-fingerprint';
import {
  approveWorkerClaim,
  denyWorkerClaim,
  getWorkerClaims,
  getWorkers,
  revokeWorker,
  setWorkerEnabled,
  setWorkersJobType,
  setWorkersMaster,
  type Worker,
  type WorkerClaim,
  type WorkerJobTypeField,
  type Workers,
} from './workers.api';

const JOB_TYPE_ROWS: { field: WorkerJobTypeField; label: string; help: string }[] = [
  {
    field: 'loudness_enabled',
    get label() {
      return i18nT('settings.devices.workers.list.loudnessLabel', {
        defaultValue: 'Measure loudness',
      });
    },
    get help() {
      return i18nT('settings.devices.workers.list.loudnessHelp', {
        defaultValue:
          'Workers measure the loudness of songs whose files carry no ReplayGain, so they can be levelled.',
      });
    },
  },
  {
    field: 'markers_enabled',
    get label() {
      return i18nT('settings.devices.workers.list.markersLabel', {
        defaultValue: 'Find intros and credits',
      });
    },
    get help() {
      return i18nT('settings.devices.workers.list.markersHelp', {
        defaultValue:
          'Workers fingerprint episodes and movies and scan their credits, so intros and credits can be skipped.',
      });
    },
  },
  {
    field: 'thumbnails_enabled',
    get label() {
      return i18nT('settings.devices.workers.list.thumbnailsLabel', {
        defaultValue: 'Make preview thumbnails',
      });
    },
    get help() {
      return i18nT('settings.devices.workers.list.thumbnailsHelp', {
        defaultValue:
          'Workers make the little pictures above the seek bar for videos that do not have them yet.',
      });
    },
  },
  {
    field: 'hear_enabled',
    get label() {
      return i18nT('settings.devices.workers.list.hearLabel', {
        defaultValue: 'Fingerprint songs for Hear',
      });
    },
    get help() {
      return i18nT('settings.devices.workers.list.hearHelp', {
        defaultValue:
          'Workers make the fingerprints Hear recognises a playing song by, several songs at once. They go to your MetaSync.',
      });
    },
  },
];

type Shell = Window & {
  showToast?: (message: string, type?: string) => void;
  showConfirmDialog?: (options: Record<string, unknown>) => Promise<boolean>;
};

const toast = (message: string, type = 'info') => (window as Shell).showToast?.(message, type);

function since(unixSeconds: number, now: number) {
  const minutes = Math.floor((now / 1000 - unixSeconds) / 60);
  if (minutes < 1)
    return i18nT('settings.devices.workers.row.sinceJustNow', { defaultValue: 'just now' });
  if (minutes < 60)
    return i18nT('settings.devices.workers.row.sinceMinutes', {
      count: minutes,
      defaultValue: '{{count}} min ago',
    });
  const hours = Math.floor(minutes / 60);
  if (hours < 48)
    return i18nT('settings.devices.workers.row.sinceHours', {
      count: hours,
      defaultValue_one: '{{count}} hour ago',
      defaultValue_other: '{{count}} hours ago',
    });
  return i18nT('settings.devices.workers.row.sinceDays', {
    count: Math.floor(hours / 24),
    defaultValue: '{{count}} days ago',
  });
}

/** the one line under a worker's name */
export function workerLine(w: Worker, now = Date.now()) {
  if (w.revoked)
    return i18nT('settings.devices.workers.row.revoked', {
      defaultValue: 'Revoked. Its key opens nothing here anymore.',
    });
  const jobs = i18nT('settings.devices.workers.row.jobsDone', {
    count: w.jobs_completed,
    defaultValue_one: '{{count}} job done',
    defaultValue_other: '{{count}} jobs done',
  });
  if (w.flagged) {
    const reason =
      w.flagged_reason ??
      i18nT('settings.devices.workers.row.flagFallback', {
        defaultValue: 'its work was not checking out',
      });
    return i18nT('settings.devices.workers.row.flagged', {
      reason,
      jobs,
      defaultValue:
        'Held by the server: {{reason}}. It gets no new jobs until the hold passes. {{jobs}}.',
    });
  }
  if (!w.enabled)
    return i18nT('settings.devices.workers.row.switchedOff', {
      jobs,
      defaultValue: 'Switched off. {{jobs}}.',
    });
  return w.last_seen_at
    ? i18nT('settings.devices.workers.row.onLastSeen', {
        when: since(w.last_seen_at, now),
        jobs,
        defaultValue: 'On. Last seen {{when}}. {{jobs}}.',
      })
    : i18nT('settings.devices.workers.row.onNotSeen', {
        jobs,
        defaultValue: 'On, not seen yet. {{jobs}}.',
      });
}

export function WorkersSection({ opened, active }: { opened: number; active: boolean }) {
  const { t } = useTranslation();
  const [data, setData] = useState<Workers | null>(null);
  const [claims, setClaims] = useState<WorkerClaim[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    const [w, c] = await Promise.all([getWorkers(), getWorkerClaims()]);
    if (w.ok && Array.isArray(w.data.workers)) setData(w.data);
    else if (!w.ok && w.status !== 0) setError(w.message);
    if (c.ok && Array.isArray(c.data.claims)) setClaims(c.data.claims);
  }, []);

  useEffect(() => {
    if (opened > 0) void reload();
  }, [reload, opened]);

  // pairing asks live for ten minutes; while this view is open, keep an
  // eye out for new ones and for ones expiring away
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => void reload(), 15000);
    return () => window.clearInterval(timer);
  }, [active, reload]);

  const act = async (run: () => Promise<{ ok: boolean; message?: string }>, done?: string) => {
    if (busy) return;
    setBusy(true);
    const r = await run();
    setBusy(false);
    if (!r.ok)
      toast(
        r.message ??
          t('settings.devices.workers.error.generic', { defaultValue: "That didn't work." }),
        'error',
      );
    else {
      if (done) toast(done);
      void reload();
    }
  };

  const onRevoke = async (w: Worker) => {
    const yes = await (window as Shell).showConfirmDialog?.({
      title: t('settings.devices.workers.row.revokeTitle', {
        name: w.name,
        defaultValue: 'Revoke {{name}}?',
      }),
      message: t('settings.devices.workers.row.revokeMessage', {
        defaultValue:
          'Its key stops working here at once, and whatever it is in the middle of goes back in the pile. Pair it again from the machine itself if that was a mistake.',
      }),
      confirmText: t('settings.devices.workers.row.revoke', { defaultValue: 'Revoke' }),
      danger: true,
    });
    if (yes)
      void act(
        () => revokeWorker(w.id),
        t('settings.devices.workers.toast.revoked', {
          name: w.name,
          defaultValue: '{{name}} revoked.',
        }),
      );
  };

  const live = (data?.workers ?? []).filter((w) => !w.revoked);
  const gone = (data?.workers ?? []).filter((w) => w.revoked);

  return (
    <>
      {error ? <Note>{error}</Note> : null}

      <Card
        title={t('settings.devices.workers.list.workersTitle', { defaultValue: 'Workers' })}
        hint={t('settings.devices.workers.list.workersHint', {
          defaultValue:
            'Idle computers in the house, put to work for this server: analyzing songs, measuring loudness, finding intros and credits, making preview thumbnails and Hear fingerprints. They keep going while somebody is watching. A worker keeps nothing of your library: it borrows one file at a time and hands back what it made of it.',
        })}
      >
        <Row
          label={t('settings.devices.workers.list.masterLabel', {
            defaultValue: 'Let workers take jobs',
          })}
          htmlFor="workers-enabled"
          help={t('settings.devices.workers.list.masterHelp', {
            defaultValue:
              'The master switch. Off, and no worker is offered anything; their heartbeats still answer so they can see they are off.',
          })}
        >
          <Switch
            id="workers-enabled"
            checked={data?.enabled ?? true}
            disabled={!data || busy}
            onChange={(e) => void act(() => setWorkersMaster(e.target.checked))}
          />
        </Row>
        {JOB_TYPE_ROWS.map((row) => (
          <Row key={row.field} label={row.label} htmlFor={`workers-${row.field}`} help={row.help}>
            <Switch
              id={`workers-${row.field}`}
              checked={data?.[row.field] ?? true}
              disabled={!data || busy}
              onChange={(e) => void act(() => setWorkersJobType(row.field, e.target.checked))}
            />
          </Row>
        ))}
        <div className={css.pad}>
          {data?.analysis_on === false ? (
            <Note>
              {t('settings.devices.workers.note.analysisOff', {
                defaultValue:
                  'Song analysis is switched off on this server, so workers leave it alone too. Settings > System, Background work turns it on.',
              })}
            </Note>
          ) : null}
          <Note info>
            {t('settings.devices.workers.note.setup', {
              defaultValue:
                "On the other machine: run Processync (the Docker image, or the Python package), point it at this server, and it will show a short code. The ask appears below; approve it, check the fingerprint matches the one on that machine's screen, then switch the worker on.",
            })}
          </Note>
        </div>
      </Card>

      {claims.length ? (
        <Card
          title={t('settings.devices.workers.claim.title', { defaultValue: 'Asking to pair' })}
          hint={t('settings.devices.workers.claim.hint', {
            defaultValue:
              'Each ask lives for ten minutes. Only approve a machine you recognize: the name and platform are its, and the fingerprint on its screen should match.',
          })}
        >
          <Items className={css.pad}>
            {claims.map((c) => (
              <Item key={c.claim_id} data-testid="worker-claim">
                <div className={`${itemClass.main} ${css.deviceMain}`}>
                  <div>
                    {c.hostname ||
                      t('settings.devices.workers.claim.unnamed', {
                        defaultValue: 'Unnamed machine',
                      })}{' '}
                    <span className={itemClass.dim}>
                      {c.platform}
                      {c.worker_version ? ` · Processync ${c.worker_version}` : ''}
                    </span>
                  </div>
                  <div className={itemClass.dim}>
                    {t('settings.devices.workers.claim.codeKey', {
                      code: c.code_hint,
                      key: groupFingerprint(c.fingerprint),
                      defaultValue: 'Code {{code}} · key {{key}}',
                    })}
                  </div>
                </div>
                <div className={itemClass.cells}>
                  <Btn
                    small
                    kind="primary"
                    busy={busy}
                    onClick={() =>
                      void act(
                        () => approveWorkerClaim(c.claim_id),
                        t('settings.devices.workers.approve.paired', {
                          defaultValue: 'Paired, and switched off.',
                        }),
                      )
                    }
                  >
                    {t('settings.devices.workers.approve.button', { defaultValue: 'Approve' })}
                  </Btn>
                  <Btn
                    small
                    busy={busy}
                    onClick={() => void act(() => denyWorkerClaim(c.claim_id))}
                  >
                    {t('settings.devices.workers.deny.button', { defaultValue: 'Deny' })}
                  </Btn>
                </div>
              </Item>
            ))}
          </Items>
        </Card>
      ) : null}

      <Card
        title={t('settings.devices.workers.list.pairedTitle', { defaultValue: 'Paired workers' })}
      >
        <Items className={css.pad}>
          {data && live.length === 0 && gone.length === 0 ? (
            <div className={css.empty}>
              <b>
                {t('settings.devices.workers.empty.title', {
                  defaultValue: 'No workers paired yet.',
                })}
              </b>{' '}
              {t('settings.devices.workers.empty.body', {
                defaultValue: 'Pairing never switches a worker on by itself.',
              })}
            </div>
          ) : null}
          {live.map((w) => (
            <Item key={w.id} data-testid="worker-row">
              <div className={`${itemClass.main} ${css.deviceMain}`}>
                <div>
                  {w.name}{' '}
                  <span className={itemClass.dim}>
                    {w.platform}
                    {w.worker_version ? ` · ${w.worker_version}` : ''}
                  </span>
                </div>
                <div className={itemClass.dim}>
                  {groupFingerprint(w.fingerprint)} · {workerLine(w)}
                </div>
              </div>
              <div className={itemClass.cells}>
                <StatusWords tone={w.enabled ? 'ok' : 'idle'}>
                  {w.enabled
                    ? t('settings.devices.workers.row.on', { defaultValue: 'On' })
                    : t('settings.devices.workers.row.off', { defaultValue: 'Off' })}
                </StatusWords>
                <Switch
                  aria-label={t('settings.devices.workers.row.letWorkAria', {
                    name: w.name,
                    defaultValue: 'Let {{name}} take jobs',
                  })}
                  checked={w.enabled}
                  disabled={busy}
                  onChange={(e) => void act(() => setWorkerEnabled(w.id, e.target.checked))}
                />
                <Btn small kind="danger" busy={busy} onClick={() => void onRevoke(w)}>
                  {t('settings.devices.workers.row.revoke', { defaultValue: 'Revoke' })}
                </Btn>
              </div>
            </Item>
          ))}
          {gone.map((w) => (
            <Item key={w.id} off data-testid="worker-row">
              <div className={`${itemClass.main} ${css.deviceMain}`}>
                <div>
                  {w.name} <span className={itemClass.dim}>{w.platform}</span>
                </div>
                <div className={itemClass.dim}>
                  {groupFingerprint(w.fingerprint)} · {workerLine(w)}
                </div>
              </div>
            </Item>
          ))}
        </Items>
      </Card>
    </>
  );
}
