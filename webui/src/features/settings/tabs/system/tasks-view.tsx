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
import t from './tasks-view.module.css';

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

const toast = (message: string, type = 'info') => window.showToast?.(message, type);

/** "3 min", "2 h 5 min", "40 s" */
export function span(seconds: number): string {
  const sec = Math.max(0, Math.round(seconds));
  if (sec < 60) return `${sec} s`;
  const mins = Math.floor(sec / 60);
  if (mins < 60) return `${mins} min`;
  const hours = Math.floor(mins / 60);
  const rest = mins % 60;
  if (hours < 48) return rest ? `${hours} h ${rest} min` : `${hours} h`;
  return `${Math.round(hours / 24)} days`;
}

export function clock(epoch: number): string {
  return new Date(epoch * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

/** the words beside a task: what state, said once */
export function stateWords(task: TaskRow): { tone: Tone; words: string } {
  if (task.stuck) return { tone: 'bad', words: 'Stuck' };
  if (task.state === 'failed') return { tone: 'bad', words: 'Failed' };
  if (task.state === 'paused')
    return { tone: 'warn', words: task.waiting_on ? 'Waiting' : 'Paused' };
  if (task.state === 'running') return { tone: 'busy', words: 'Running' };
  return { tone: 'idle', words: 'Idle' };
}

/** the dim line under a task's name */
export function taskLine(task: TaskRow, now: number): string {
  const parts: string[] = [];
  if (task.detail) parts.push(task.detail);
  if (task.waiting_on?.paused_until) parts.push(`until ${clock(task.waiting_on.paused_until)}`);
  if (task.running_for != null) {
    let run = `for ${span(task.running_for)}`;
    if (task.normal_seconds) run += `, usually ${span(task.normal_seconds)}`;
    parts.push(run);
  } else if (task.last_run) {
    parts.push(`last finished ${span(now - task.last_run)} ago`);
  }
  if (task.memory_bytes) parts.push(`${Math.round(task.memory_bytes / 1024 ** 2)} MB`);
  if (task.stuck && task.stuck_why) parts.push(task.stuck_why);
  return parts.join(' · ');
}

export function serviceLine(svc: ServiceRow): string {
  if (svc.state === 'probing') return `Checking if it's back (${svc.reason})`;
  if (svc.paused && svc.paused_until)
    return `Paused until ${clock(svc.paused_until)} after failing too many times in a row (${svc.reason})`;
  return 'Answering';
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
      setData((prev) => prev ?? { success: false, error: "Couldn't reach the server" });
    }
  }, []);

  useEffect(() => {
    if (!shown) return;
    void read();
    const timer = window.setInterval(() => void read(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [shown, read]);

  const act = async (key: string, control: TaskControl, what: string) => {
    if (control.label === 'Stop') {
      const yes =
        (await window.showConfirmDialog?.({
          title: `Stop ${what}`,
          message: `Stop ${what} now? It picks up from where it was on its next run.`,
          confirmText: 'Stop',
        })) ?? false;
      if (!yes) return;
    }
    setBusy(key);
    const answer = await send(control);
    setBusy(null);
    if (answer.ok) toast(`${what}: ${control.label.toLowerCase()} sent`, 'success');
    else toast(`${what}: ${answer.error}`, 'error');
    await read();
  };

  if (denied) return <Note info>Only an admin can see the background tasks.</Note>;
  if (!data) return <p className={s.hero}>Reading what runs in the background…</p>;
  if (data.success === false) return <Note>{data.error || "Couldn't read the tasks."}</Note>;

  const now = data.now ?? Date.now() / 1000;
  const tasks = (data.tasks ?? []).filter((task) => side === 'all' || task.side === side);
  const services = data.services ?? [];
  const paused = services.filter((svc) => svc.paused);
  const running = tasks.filter((task) => task.state === 'running').length;
  const stuck = tasks.filter((task) => task.stuck || task.state === 'failed').length;

  return (
    <div className={s.cards}>
      <Hero>
        {running ? `${running} running` : 'Nothing running'}
        {stuck ? `, ${stuck} need${stuck === 1 ? 's' : ''} a look` : ''}
        {paused.length
          ? `, ${paused.length} service${paused.length === 1 ? '' : 's'} paused`
          : ', every outside service answering'}
        .
      </Hero>

      {data.held_for?.length ? (
        <Note info>
          Background workers are paused while this runs: {data.held_for.join(', ')}. They pick up
          again when it ends.
        </Note>
      ) : null}

      <Card
        title="Outside services"
        hint="A service that keeps failing is paused for a while, so nothing waits on it. One call goes through when the pause ends, and it unpauses when that works."
      >
        <Items className={t.list}>
          {(paused.length ? paused : services).map((svc) => (
            <Item key={svc.service} data-service={svc.service}>
              <div className={clsx(itemClass.main, t.main)}>
                <span className={t.name}>{svc.label}</span>
                <span className={itemClass.dim}>{serviceLine(svc)}</span>
              </div>
              <div className={itemClass.cells}>
                <StatusWords tone={svc.paused ? 'warn' : 'ok'}>
                  {svc.paused ? 'Paused' : 'OK'}
                </StatusWords>
                {svc.paused ? (
                  <Btn
                    small
                    busy={busy === `svc:${svc.service}`}
                    onClick={() =>
                      void act(
                        `svc:${svc.service}`,
                        {
                          label: 'Resume',
                          method: 'POST',
                          url: `/api/rate-monitor/outages/${encodeURIComponent(svc.service)}/resume`,
                        },
                        svc.label,
                      )
                    }
                  >
                    Resume
                  </Btn>
                ) : null}
              </div>
            </Item>
          ))}
        </Items>
      </Card>

      {/* music and video: with the video side off, everything is music */}
      {off.includes('video') && side === 'all' ? null : (
        <div className={t.filter}>
          <Segmented
            label="Show"
            value={side}
            onChange={setSide}
            options={[
              { value: 'all', label: 'Everything' },
              { value: 'music', label: 'Music' },
              { value: 'video', label: 'Video' },
            ]}
          />
        </div>
      )}

      {GROUPS.map((group) => {
        const rows = tasks.filter((task) => task.group === group);
        if (!rows.length) return null;
        return (
          <Card key={group} title={group}>
            <Items className={t.list}>
              {rows.map((task) => {
                const words = stateWords(task);
                return (
                  <Item
                    key={task.id}
                    data-task={task.id}
                    className={task.stuck ? t.stuck : undefined}
                  >
                    <div className={clsx(itemClass.main, t.main)}>
                      <span className={t.name}>
                        {task.label}
                        {side === 'all' && task.side === 'video' ? (
                          <span className={t.side}>Video</span>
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
                            control.label === 'Stop' || control.label === 'Clear stuck'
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
