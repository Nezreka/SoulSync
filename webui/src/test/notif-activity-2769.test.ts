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

const scope = (jobs: unknown[]) => ({
  _activityJobs: { running: jobs.length, jobs },
  _ACTIVITY_PINNED: ['games', 'backup', 'library-upgrade'],
  _ACTIVITY_WAITING: ['paused', 'interrupted'],
  _taskCardHTML: card,
  _escToast: esc,
});
const CARDS = ['_activityRan', '_activityCardHTML'];

describe('the pinned cards', () => {
  const html = (jobs: unknown[]) =>
    lift<() => string>([...CARDS, '_activityActiveHTML'], '_activityActiveHTML', scope(jobs))();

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
    expect(out).toContain(
      'Index Batocera|<span class="notif-active-line">Hashing PSX · Batocera · 40 / 100 files',
    );
    expect(out).toContain('data-pct="40"');
    expect(out).toContain('Preparing the backup download');
    // the bell's own cards already show these
    expect(out).not.toContain('Nightly mix');
    expect(out).not.toContain('Collection sync');
  });

  it('a job that cannot say how far along it is gets no percentage', () => {
    expect(html([job('library-upgrade', 'Moving')])).toContain('data-pct=""');
  });

  it('a paused job is not a running card', () => {
    expect(html([job('games', 'Index Retro', { state: 'paused' })])).toBe('');
  });
});

describe('Needs you', () => {
  const html = (jobs: unknown[]) =>
    lift<() => string>([...CARDS, '_activityWaitingHTML'], '_activityWaitingHTML', scope(jobs))();

  it('lists every paused or interrupted job, any source, with how long it ran', () => {
    const out = html([
      job('games', 'Index Retro', { state: 'interrupted', elapsed_s: 2700 }),
      job('automations', 'Nightly mix', { state: 'paused', elapsed_s: 30 }),
      job('games', 'Index Batocera'),
    ]);
    expect(out).toContain(
      'Index Retro|<span class="notif-active-line">Stopped by a restart · ran 45m',
    );
    expect(out).toContain('Nightly mix|<span class="notif-active-line">Paused · ran 30s');
    expect(out).not.toContain('running');
    expect(out).not.toContain('Index Batocera');
  });

  it('sits under its own heading in the bell', () => {
    const host = extractFunction('_renderActiveHost', JS);
    expect(host).toContain('<span>Needs you</span>');
    expect(host).toContain('_activityWaitingHTML()');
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
      // a paused job is listed, but nothing runs: no glow, no poll
      seen.saw({ running: 0, waiting: 1, active: [job('games', 'a', { state: 'paused' })] });
      expect(seen.now().running).toBe(0);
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

describe('the layers', () => {
  const STYLE = readFileSync(resolve(process.cwd(), 'static/style.css'), 'utf8');
  const DRAWER = readFileSync(
    resolve(process.cwd(), 'src/features/server-activity/drawer.module.css'),
    'utf8',
  );
  const over = (rule: string) => {
    const at = STYLE.indexOf(`${rule} {`);
    expect(at, `${rule} is gone`).toBeGreaterThan(-1);
    const z = /z-index:\s*calc\(var\(--z-float\) \+ (\d+)\)/.exec(STYLE.slice(at, at + 400));
    expect(z, `${rule} is no longer on the floating layer`).not.toBeNull();
    return Number(z![1]);
  };

  it('the cancel confirm sits over the drawer, and the PIN lock over both', () => {
    expect(DRAWER).toContain('z-index: var(--z-float);');
    const confirm = over('#confirm-modal-overlay');
    const lock = over('.launch-pin-overlay');
    expect(confirm).toBeGreaterThan(0);
    expect(lock).toBeGreaterThan(confirm);
  });
});
