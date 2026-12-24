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
 * the upgrade's card says what waits for it, and a failed one marks the bell.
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
const card = (title: string, pct: number | null, line: string, cls = '', action = '', note = '') =>
  `<div class="${cls}" data-pct="${pct ?? ''}">${title}|${line}${action}|${note}</div>`;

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

const scope = (jobs: unknown[], admin = true) => ({
  _activityJobs: { running: jobs.length, jobs },
  _ACTIVITY_PINNED: ['games', 'backup', 'library-upgrade'],
  _ACTIVITY_WAITING: ['paused', 'interrupted'],
  _taskCardHTML: card,
  _escToast: esc,
  _escAttr: esc,
  _notifViewerIsAdmin: () => admin,
});
const CARDS = ['_activityRan', '_activityCardHTML', '_upgradeCardHTML'];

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

describe('the library upgrade', () => {
  const html = (over: Record<string, unknown>, admin = true) => {
    const jobs = [job('library-upgrade', 'Upgrading your library', over)];
    const cards = lift<() => string>(
      [...CARDS, '_activityActiveHTML', '_activityWaitingHTML'],
      '() => _activityActiveHTML() + _activityWaitingHTML()',
      scope(jobs, admin),
    );
    return cards();
  };
  const failed = {
    title: 'The library upgrade failed',
    state: 'interrupted',
    phase: 'Downloads wait.',
    error: 'disk full',
  };

  it('says where it is, how far along, and what waits for it', () => {
    const out = html({
      phase: 'Wanted tracks',
      progress: { done: 1234, total: 5000, unit: '' },
      summary: 'Downloads resume when it finishes.',
    });
    expect(out).toContain('data-pct="24.68"');
    expect(out).toContain('>Wanted tracks · 1,234 of 5,000</span>');
    expect(out).toContain('|Downloads resume when it finishes.</div>');
    expect(out).toContain('Open Activity');
  });

  it('a failed one gives its reason, and Retry now to an admin only', () => {
    const out = html(failed);
    expect(out).toContain('class="error"');
    expect(out).toContain('>disk full</span>');
    expect(out).toContain('onclick="_retryLibraryUpgrade(this)">Retry now</button>');
    expect(out).toContain('|Downloads wait.</div>');
    expect(out).not.toContain('Stopped by a restart');
    const member = html(failed, false);
    expect(member).not.toContain('<button');
    expect(member).toContain('|Downloads wait. Ask an admin to retry it.</div>');
  });

  it('a failed one marks the bell while it stands, and is said once', () => {
    document.body.innerHTML = '<span id="notif-bell-badge" style="display:none">0</span>';
    const said: unknown[][] = [];
    const state = { panelOpen: false, unreadCount: 0 };
    let opened = 0;
    try {
      const bell = lift<{ look: () => void; now: (jobs: unknown[]) => void }>(
        ['_upgradeFailed', '_sayUpgradeFailed', '_updateNotifBadge'],
        '{ look: _sayUpgradeFailed, now: (jobs) => { _activityJobs.jobs = jobs; } }',
        {
          _activityJobs: { jobs: [] },
          _notifState: state,
          _upgradeFailureSaid: false,
          showToast: (...a: unknown[]) => said.push(a),
          _openNotifPanel: () => {
            opened += 1;
          },
        },
      );
      const badge = document.getElementById('notif-bell-badge')!;
      bell.look();
      expect(badge.style.display).toBe('none');
      bell.now([job('library-upgrade', 'x', failed)]);
      bell.look();
      bell.look();
      expect([badge.style.display, badge.textContent]).toEqual(['', '!']);
      expect(said).toHaveLength(1);
      (said[0][3] as { action: { run: () => void } }).action.run();
      expect(opened).toBe(1);
      // notes to read count as ever
      state.unreadCount = 3;
      bell.look();
      expect(badge.textContent).toBe('3');
      state.unreadCount = 0;
      bell.now([job('library-upgrade', 'x')]);
      bell.look();
      expect(badge.style.display).toBe('none');
    } finally {
      document.body.innerHTML = '';
    }
  });

  it('Retry now asks once and says why when it is refused', async () => {
    const said: unknown[][] = [];
    const asked: unknown[][] = [];
    let read = 0;
    const answers = [{ success: false, error: 'Import already running' }, { success: true }];
    const retry = lift<(b: HTMLButtonElement) => void>(
      ['_retryLibraryUpgrade'],
      '_retryLibraryUpgrade',
      {
        showToast: (...a: unknown[]) => said.push(a),
        fetch: async (...a: unknown[]) => {
          asked.push(a);
          return { json: async () => answers.shift() };
        },
        _seedActivityJobs: () => {
          read += 1;
        },
      },
    );
    const button = document.createElement('button');
    retry(button);
    expect([button.disabled, button.textContent]).toEqual([true, 'Retrying…']);
    await expect.poll(() => read).toBe(1);
    expect(asked).toEqual([['/api/library/v2/import', { method: 'POST' }]]);
    expect(said).toEqual([['Import already running', 'error']]);
    retry(button);
    await expect.poll(() => read).toBe(2);
    expect(said).toHaveLength(1);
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
          _sayUpgradeFailed: () => {},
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
    // so does a page that lost the server for a while. socket.io says so on the
    // manager: the socket itself never hears it
    expect(CORE).toMatch(
      /socket\.io\.on\('reconnect',[\s\S]{0,300}new CustomEvent\('ss:jobs-changed'\)/,
    );
    expect(CORE).not.toContain("socket.on('reconnect'");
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
