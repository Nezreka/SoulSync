import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * #2769: the bell's side of the Activity view, run from the real functions
 * in downloads.js. the bell counts every running job the server lists for
 * this profile, glows while any runs, pins a card only for the jobs it has
 * no card of its own for (games, the backup, the library upgrade), and its
 * button and "See all" open the React drawer. a socket nudge reads again.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/downloads.js'), 'utf8');
const CORE = readFileSync(resolve(process.cwd(), 'static/core.js'), 'utf8');

function lift<T>(names: string[], returns: string, scope: Record<string, unknown> = {}): T {
  const keys = Object.keys(scope);
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const fn = new Function(
    ...keys,
    `${names.map((n) => extractFunction(n, JS)).join('\n')}\nreturn ${returns};`,
  );
  return fn(...keys.map((k) => scope[k])) as T;
}

const esc = (s: unknown) => String(s);
const card = (title: string, pct: number | null, line: string) =>
  `<div data-pct="${pct ?? ''}">${title}|${line}</div>`;

function job(source: string, title: string, over: Record<string, unknown> = {}) {
  return {
    source,
    title,
    type: source,
    state: 'running',
    phase: '',
    scope: null,
    progress: null,
    ...over,
  };
}

describe('the pinned cards', () => {
  const html = (jobs: unknown[]) =>
    lift<() => string>(['_activityActiveHTML'], '_activityActiveHTML', {
      _activityJobs: { running: jobs.length, jobs },
      _ACTIVITY_PINNED: ['games', 'backup', 'library-upgrade'],
      _taskCardHTML: card,
      _escToast: esc,
    })();

  it('pins the jobs the bell had no card for, and only those', () => {
    const out = html([
      job('games', 'Index Batocera', {
        phase: 'Hashing PSX',
        scope: 'Batocera',
        progress: { done: 40, total: 100, unit: 'files' },
      }),
      job('automations', 'Nightly mix'),
      job('backup', 'Preparing the backup download'),
      job('video', 'Collection sync'),
    ]);
    expect(out).toContain('Index Batocera|Hashing PSX · Batocera · 40 / 100 files');
    expect(out).toContain('data-pct="40"');
    expect(out).toContain('Preparing the backup download');
    // the bell's own cards already show these
    expect(out).not.toContain('Nightly mix');
    expect(out).not.toContain('Collection sync');
  });

  it('a job that cannot say how far along it is gets no percentage', () => {
    expect(html([job('library-upgrade', 'Moving')])).toContain('data-pct=""');
  });
});

describe('the count', () => {
  it('lights the bell while anything runs, and says how many', () => {
    const bell = document.createElement('button');
    bell.id = 'notif-bell-btn';
    document.body.appendChild(bell);
    let glow = 0;
    try {
      const seen = lift<{ saw: (p: unknown) => void; now: () => { running: number } }>(
        ['_activitySaw', '_activityButtonTitle', '_activityTasksActive'],
        '{ saw: _activitySaw, now: () => _activityJobs }',
        {
          _activityJobs: { running: 0, jobs: [] },
          _updateOverlayBell: () => {
            glow += 1;
          },
          _patchOverlayActive: () => {},
        },
      );
      seen.saw({ running: 2, active: [job('games', 'a'), job('downloads', 'b')] });
      expect(seen.now().running).toBe(2);
      expect(bell.title).toBe('Notifications · 2 jobs running');
      expect(glow).toBe(1);
      seen.saw({ running: 0, active: [] });
      expect(bell.title).toBe('Notifications');
    } finally {
      bell.remove();
    }
  });

  it('the bell glows and keeps polling while an Activity job runs', () => {
    expect(extractFunction('_updateOverlayBell', JS)).toContain('_activityTasksActive()');
    expect(extractFunction('_ensureTaskPolling', JS)).toContain('_activityTasksActive()');
  });
});

describe('the way in', () => {
  it('the header button and See all open the drawer', () => {
    const open = extractFunction('_openNotifPanel', JS);
    expect(open).toContain('onclick="_openJobsActivity()"');
    expect(extractFunction('_renderActiveHost', JS)).toContain('_openJobsActivity()');
    const calls: string[] = [];
    lift<(tab?: string) => void>(['_openJobsActivity'], '_openJobsActivity', {
      _closeNotifPanel: () => calls.push('close'),
      window: { SoulSyncJobs: { open: (tab?: string) => calls.push(`open:${tab ?? ''}`) } },
    })('recent');
    expect(calls).toEqual(['close', 'open:recent']);
  });

  it('the server nudge reads the list again', () => {
    expect(CORE).toMatch(/socket\.on\('jobs:changed'[^\n]*ss:jobs-changed/);
    expect(JS).toContain("window.addEventListener('ss:jobs-changed', _seedActivityJobs)");
  });
});
