/**
 * Settings > System > Tasks: everything SoulSync runs in the background, in
 * one place (core/tasks.py), and the outside services it calls with their
 * outage pauses (core/outage.py).
 *
 * Each worker says what it is doing, what it's on, when it last finished
 * something, and whether it looks stuck. The buttons are the endpoints each
 * worker already has: pause and resume, stop a run, clear a stuck flag. A
 * worker with no control of its own gets none here.
 *
 * Reads while the pill is open, every few seconds.
 */

import clsx from 'clsx';
import { useCallback, useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { useSidesOff } from '@/platform/features';

import {
  Btn,
  Card,
  Hero,
  Item,
  Items,
  itemClass,
  Note,
  Segmented,
  StatusWords,
  type Tone,
} from '../../ui';
import s from '../../ui/settings.module.css';
import css from './tasks-view.module.css';

export interface TaskControl {
  label: string;
  method: string;
  url: string;
}

export interface TaskRow {
  id: string;
  label: string;
  side: 'music' | 'video';
  group: string;
  state: 'running' | 'idle' | 'paused' | 'failed';
  detail: string;
  started_at: number | null;
  running_for?: number;
  last_run: number | null;
  normal_seconds: number | null;
  stuck: boolean;
  stuck_why: string;
  waiting_on: ServiceRow | null;
  controls: TaskControl[];
  memory_bytes: number | null;
}

export interface ServiceRow {
  service: string;
  label: string;
  state: 'ok' | 'paused' | 'probing';
  paused: boolean;
  paused_until: number | null;
  seconds_left: number;
  reason: string;
  failures_in_a_row: number;
}

export interface TasksPayload {
  success?: boolean;
  error?: string;
  now?: number;
  tasks?: TaskRow[];
  services?: ServiceRow[];
  held_for?: string[];
}

const POLL_MS = 4000;
// Downloads: a streaming source's download cooldown (#2414), when one is set
const GROUPS = ['Downloads', 'Enrichment', 'Maintenance', 'Automations', 'Library', 'Processes'];

// the server groups rows by these English words (ids); the card title is the
// same word in the reader's language
function groupTitle(group: string): string {
  switch (group) {
    case 'Downloads':
      return i18nT('settings.system.tasks.groups.downloads', { defaultValue: 'Downloads' });
    case 'Enrichment':
      return i18nT('settings.system.tasks.groups.enrichment', { defaultValue: 'Enrichment' });
    case 'Maintenance':
      return i18nT('settings.system.tasks.groups.maintenance', { defaultValue: 'Maintenance' });
    case 'Automations':
      return i18nT('settings.system.tasks.groups.automations', { defaultValue: 'Automations' });
    case 'Library':
      return i18nT('settings.system.tasks.groups.library', { defaultValue: 'Library' });
    case 'Processes':
      return i18nT('settings.system.tasks.groups.processes', { defaultValue: 'Processes' });
    default:
      return group;
  }
}

const toast = (message: string, type = 'info') => window.showToast?.(message, type);

/** "3 min", "2 h 5 min", "40 s" */
export function span(seconds: number): string {
  const sec = Math.max(0, Math.round(seconds));
  if (sec < 60)
    return i18nT('settings.system.tasks.row.seconds', { count: sec, defaultValue: '{{count}} s' });
  const mins = Math.floor(sec / 60);
  if (mins < 60)
    return i18nT('settings.system.tasks.row.minutes', {
      count: mins,
      defaultValue: '{{count}} min',
    });
  const hours = Math.floor(mins / 60);
  const rest = mins % 60;
  if (hours < 48)
    return rest
      ? i18nT('settings.system.tasks.row.hoursMinutes', {
          hours,
          rest,
          defaultValue: '{{hours}} h {{rest}} min',
        })
      : i18nT('settings.system.tasks.row.hours', { count: hours, defaultValue: '{{count}} h' });
  return i18nT('settings.system.tasks.row.days', {
    count: Math.round(hours / 24),
    defaultValue: '{{count}} days',
  });
}

export function clock(epoch: number): string {
  return new Date(epoch * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

/** the words beside a task: what state, said once */
export function stateWords(task: TaskRow): { tone: Tone; words: string } {
  if (task.stuck)
    return {
      tone: 'bad',
      words: i18nT('settings.system.tasks.state.stuck', { defaultValue: 'Stuck' }),
    };
  if (task.state === 'failed')
    return {
      tone: 'bad',
      words: i18nT('settings.system.tasks.state.failed', { defaultValue: 'Failed' }),
    };
  if (task.state === 'paused')
    return {
      tone: 'warn',
      words: task.waiting_on
        ? i18nT('settings.system.tasks.state.waiting', { defaultValue: 'Waiting' })
        : i18nT('settings.system.tasks.state.paused', { defaultValue: 'Paused' }),
    };
  if (task.state === 'running')
    return {
      tone: 'busy',
      words: i18nT('settings.system.tasks.state.running', { defaultValue: 'Running' }),
    };
  return {
    tone: 'idle',
    words: i18nT('settings.system.tasks.state.idle', { defaultValue: 'Idle' }),
  };
}

/** the dim line under a task's name */
export function taskLine(task: TaskRow, now: number): string {
  const parts: string[] = [];
  if (task.detail) parts.push(task.detail);
  if (task.waiting_on?.paused_until)
    parts.push(
      i18nT('settings.system.tasks.row.until', {
        time: clock(task.waiting_on.paused_until),
        defaultValue: 'until {{time}}',
      }),
    );
  if (task.running_for != null) {
    let run = i18nT('settings.system.tasks.row.for', {
      span: span(task.running_for),
      defaultValue: 'for {{span}}',
    });
    if (task.normal_seconds)
      run += i18nT('settings.system.tasks.row.usually', {
        span: span(task.normal_seconds),
        defaultValue: ', usually {{span}}',
      });
    parts.push(run);
  } else if (task.last_run) {
    parts.push(
      i18nT('settings.system.tasks.row.lastFinished', {
        span: span(now - task.last_run),
        defaultValue: 'last finished {{span}} ago',
      }),
    );
  }
  if (task.memory_bytes)
    parts.push(
      i18nT('settings.system.tasks.row.mb', {
        size: Math.round(task.memory_bytes / 1024 ** 2),
        defaultValue: '{{size}} MB',
      }),
    );
  if (task.stuck && task.stuck_why) parts.push(task.stuck_why);
  return parts.join(' · ');
}

export function serviceLine(svc: ServiceRow): string {
  if (svc.state === 'probing')
    return i18nT('settings.system.tasks.row.serviceProbing', {
      reason: svc.reason,
      defaultValue: "Checking if it's back ({{reason}})",
    });
  if (svc.paused && svc.paused_until)
    return i18nT('settings.system.tasks.row.servicePaused', {
      time: clock(svc.paused_until),
      reason: svc.reason,
      defaultValue: 'Paused until {{time}} after failing too many times in a row ({{reason}})',
    });
  return i18nT('settings.system.tasks.row.serviceAnswering', { defaultValue: 'Answering' });
}

async function send(control: TaskControl): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await fetch(control.url, { method: control.method });
    let data: { error?: string; success?: boolean } = {};
    try {
      data = (await res.json()) as typeof data;
    } catch {
      data = {};
    }
    if (!res.ok || data.success === false)
      return { ok: false, error: data.error || `HTTP ${res.status}` };
    return { ok: true };
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : String(error) };
  }
}

export function TasksView({ shown }: { shown: boolean }) {
  const { t } = useTranslation();
  const [data, setData] = useState<TasksPayload | null>(null);
  const [denied, setDenied] = useState(false);
  const [side, setSide] = useState('all');
  const [busy, setBusy] = useState<string | null>(null);
  const off = useSidesOff();

  const read = useCallback(async () => {
    try {
      const res = await fetch('/api/system/tasks');
      if (res.status === 401 || res.status === 403) {
        setDenied(true);
        return;
      }
      const body = (await res.json()) as TasksPayload;
      setData(body);
    } catch {
      setData(
        (prev) =>
          prev ?? {
            success: false,
            error: t('settings.system.tasks.error.unreachable', {
              defaultValue: "Couldn't reach the server",
            }),
          },
      );
    }
  }, [t]);

  useEffect(() => {
    if (!shown) return;
    void read();
    const timer = window.setInterval(() => void read(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [shown, read]);

  const stopLabel = t('settings.server.tasks.controls.stop', { defaultValue: 'Stop' });
  const stuckLabel = t('settings.server.tasks.controls.clearStuck', {
    defaultValue: 'Clear stuck',
  });

  const act = async (key: string, control: TaskControl, what: string) => {
    if (control.label === stopLabel) {
      const yes =
        (await window.showConfirmDialog?.({
          title: t('settings.system.tasks.controls.stopTitle', {
            what,
            defaultValue: 'Stop {{what}}',
          }),
          message: t('settings.system.tasks.controls.stopMessage', {
            what,
            defaultValue: 'Stop {{what}} now? It picks up from where it was on its next run.',
          }),
          confirmText: t('settings.system.tasks.controls.stop', { defaultValue: 'Stop' }),
        })) ?? false;
      if (!yes) return;
    }
    setBusy(key);
    const answer = await send(control);
    setBusy(null);
    if (answer.ok)
      toast(
        t('settings.system.tasks.toast.actionSent', {
          what,
          action: control.label.toLowerCase(),
          defaultValue: '{{what}}: {{action}} sent',
        }),
        'success',
      );
    else
      toast(
        t('settings.system.tasks.toast.actionFailed', {
          what,
          error: answer.error,
          defaultValue: '{{what}}: {{error}}',
        }),
        'error',
      );
    await read();
  };

  if (denied)
    return (
      <Note info>
        {t('settings.system.tasks.error.onlyAdmin', {
          defaultValue: 'Only an admin can see the background tasks.',
        })}
      </Note>
    );
  if (!data)
    return (
      <p className={s.hero}>
        {t('settings.system.tasks.empty.loading', {
          defaultValue: 'Reading what runs in the background…',
        })}
      </p>
    );
  if (data.success === false)
    return (
      <Note>
        {data.error ||
          t('settings.system.tasks.error.readFailed', { defaultValue: "Couldn't read the tasks." })}
      </Note>
    );

  const now = data.now ?? Date.now() / 1000;
  const tasks = (data.tasks ?? []).filter((task) => side === 'all' || task.side === side);
  const services = data.services ?? [];
  const paused = services.filter((svc) => svc.paused);
  const running = tasks.filter((task) => task.state === 'running').length;
  const stuck = tasks.filter((task) => task.stuck || task.state === 'failed').length;

  return (
    <div className={s.cards}>
      <Hero>
        {running
          ? t('settings.system.tasks.list.runningCount', {
              count: running,
              defaultValue: '{{count}} running',
            })
          : t('settings.system.tasks.list.nothingRunning', { defaultValue: 'Nothing running' })}
        {stuck
          ? t('settings.system.tasks.list.needLook', {
              count: stuck,
              defaultValue_one: ', {{count}} needs a look',
              defaultValue_other: ', {{count}} need a look',
            })
          : ''}
        {paused.length
          ? t('settings.system.tasks.list.servicesPaused', {
              count: paused.length,
              defaultValue_one: ', {{count}} service paused',
              defaultValue_other: ', {{count}} services paused',
            })
          : t('settings.system.tasks.list.allAnswering', {
              defaultValue: ', every outside service answering',
            })}
        .
      </Hero>

      {data.held_for?.length ? (
        <Note info>
          {t('settings.system.tasks.list.heldFor', {
            what: data.held_for.join(', '),
            defaultValue:
              'Background workers are paused while this runs: {{what}}. They pick up again when it ends.',
          })}
        </Note>
      ) : null}

      <Card
        title={t('settings.page.headings.outsideServices', { defaultValue: 'Outside services' })}
        hint={t('settings.system.tasks.list.outsideHint', {
          defaultValue:
            'A service that keeps failing is paused for a while, so nothing waits on it. One call goes through when the pause ends, and it unpauses when that works.',
        })}
      >
        <Items className={css.list}>
          {(paused.length ? paused : services).map((svc) => (
            <Item key={svc.service} data-service={svc.service}>
              <div className={clsx(itemClass.main, css.main)}>
                <span className={css.name}>{svc.label}</span>
                <span className={itemClass.dim}>{serviceLine(svc)}</span>
              </div>
              <div className={itemClass.cells}>
                <StatusWords tone={svc.paused ? 'warn' : 'ok'}>
                  {svc.paused
                    ? t('settings.system.tasks.state.paused', { defaultValue: 'Paused' })
                    : t('settings.system.tasks.state.ok', { defaultValue: 'OK' })}
                </StatusWords>
                {svc.paused ? (
                  <Btn
                    small
                    busy={busy === `svc:${svc.service}`}
                    onClick={() =>
                      void act(
                        `svc:${svc.service}`,
                        {
                          label: t('settings.system.tasks.controls.resume', {
                            defaultValue: 'Resume',
                          }),
                          method: 'POST',
                          url: `/api/rate-monitor/outages/${encodeURIComponent(svc.service)}/resume`,
                        },
                        svc.label,
                      )
                    }
                  >
                    {t('settings.system.tasks.controls.resume', { defaultValue: 'Resume' })}
                  </Btn>
                ) : null}
              </div>
            </Item>
          ))}
        </Items>
      </Card>

      {/* music and video: with the video side off, everything is music */}
      {off.includes('video') && side === 'all' ? null : (
        <div className={css.filter}>
          <Segmented
            label={t('settings.system.tasks.side.show', { defaultValue: 'Show' })}
            value={side}
            onChange={setSide}
            options={[
              {
                value: 'all',
                label: t('settings.system.tasks.side.everything', { defaultValue: 'Everything' }),
              },
              {
                value: 'music',
                label: t('settings.system.tasks.side.music', { defaultValue: 'Music' }),
              },
              {
                value: 'video',
                label: t('settings.system.tasks.side.video', { defaultValue: 'Video' }),
              },
            ]}
          />
        </div>
      )}

      {GROUPS.map((group) => {
        const rows = tasks.filter((task) => task.group === group);
        if (!rows.length) return null;
        return (
          <Card key={group} title={groupTitle(group)}>
            <Items className={css.list}>
              {rows.map((task) => {
                const words = stateWords(task);
                return (
                  <Item
                    key={task.id}
                    data-task={task.id}
                    className={task.stuck ? css.stuck : undefined}
                  >
                    <div className={clsx(itemClass.main, css.main)}>
                      <span className={css.name}>
                        {task.label}
                        {side === 'all' && task.side === 'video' ? (
                          <span className={css.side}>
                            {t('settings.system.tasks.side.video', { defaultValue: 'Video' })}
                          </span>
                        ) : null}
                      </span>
                      <span className={itemClass.dim}>{taskLine(task, now)}</span>
                    </div>
                    <div className={itemClass.cells}>
                      <StatusWords tone={words.tone}>{words.words}</StatusWords>
                      {task.controls.map((control) => (
                        <Btn
                          key={control.url}
                          small
                          kind={
                            control.label === stopLabel || control.label === stuckLabel
                              ? 'danger'
                              : 'ghost'
                          }
                          busy={busy === `${task.id}:${control.url}`}
                          onClick={() => void act(`${task.id}:${control.url}`, control, task.label)}
                        >
                          {control.label}
                        </Btn>
                      ))}
                    </div>
                  </Item>
                );
              })}
            </Items>
          </Card>
        );
      })}
    </div>
  );
}
