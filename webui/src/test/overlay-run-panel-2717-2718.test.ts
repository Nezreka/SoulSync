import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * #2718: an overlay run shows on the Overlays page itself, while it runs and
 * after: what it's on, how far, the counts, a confirmed cancel, and the last
 * run's outcome with its failures to retry.
 * #2717: the Apply dialog's switches keep their colour, and say On / Off.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/video/video-overlay-editor.js'), 'utf8');
const CSS = readFileSync(resolve(process.cwd(), 'static/video/video-overlay-editor.css'), 'utf8');

type Panel = (host: HTMLElement, s: Record<string, unknown>) => void;

function panel() {
  const calls = { api: [] as unknown[][], confirm: [] as unknown[][], details: 0 };
  const names = ['esc', 'runGoing', '_num', '_when', '_left', '_counts', '_modeVerb', 'renderRun'];
  const body = names.map((n) => extractFunction(n, JS)).join('\n');
  const make = new Function(
    'api',
    'toast',
    'confirmDialog',
    'openApplyDialog',
    'tickRun',
    `var runFailuresOpen = false;\n${body}\nreturn renderRun;`,
  );
  const render = make(
    (...a: unknown[]) => {
      calls.api.push(a);
      return Promise.resolve({ ok: true });
    },
    () => {},
    (...a: unknown[]) => calls.confirm.push(a),
    () => calls.details++,
    () => {},
  ) as Panel;
  const host = document.createElement('div');
  document.body.appendChild(host);
  return { render, host, calls };
}

describe('the run on the page (#2718)', () => {
  it('shows a run going: how far, what it is on, the counts and the time left', () => {
    const { render, host } = panel();
    render(host, {
      running: true,
      phase: 'running',
      mode: 'apply',
      done: 39,
      total: 5948,
      applied: 30,
      skipped: 8,
      failed: 1,
      title: 'Dance Moms',
      started_at: Date.now() / 1000 - 60,
    });
    expect(host.hidden).toBe(false);
    expect(host.textContent).toContain('Applying overlays');
    expect(host.textContent).toContain('39 of 5,948 · 1%');
    expect(host.textContent).toContain('Dance Moms');
    expect(host.textContent).toContain('30 applied · 8 unchanged · 1 failed');
    expect(host.textContent).toMatch(/about \d+ h \d+ min left|about \d+ min left/);
  });

  it('says it is preparing before the total is known', () => {
    const { render, host } = panel();
    render(host, { running: true, phase: 'starting', mode: 'apply', done: 0, total: 0 });
    expect(host.textContent).toContain('Preparing');
  });

  it('cancels only once confirmed', () => {
    const { render, host, calls } = panel();
    render(host, { running: true, phase: 'running', mode: 'apply', done: 1, total: 9 });
    (host.querySelector('[data-run-cancel]') as HTMLButtonElement).click();
    expect(calls.api).toEqual([]);
    expect(calls.confirm.length).toBe(1);
    (calls.confirm[0][3] as () => void)();
    expect(calls.api[0]).toEqual(['POST', '/api/video/overlays/apply/cancel']);
    // and details open the dialog
    (host.querySelector('[data-run-details]') as HTMLButtonElement).click();
    expect(calls.details).toBe(1);
  });

  it('keeps the last run: its outcome, finish time and failures to retry', () => {
    const { render, host, calls } = panel();
    render(host, {
      running: false,
      phase: 'done',
      mode: 'apply',
      done: 3,
      total: 3,
      applied: 1,
      skipped: 0,
      failed: 2,
      finished_at: Date.now() / 1000,
      failures: [
        { kind: 'movie', item_id: 7, title: 'Heat', reason: 'push refused' },
        { kind: 'show', item_id: 9, title: 'Dance Moms', reason: 'no poster' },
      ],
    });
    expect(host.textContent).toContain('Last run · Overlays applied');
    expect(host.textContent).toContain('finished');
    (host.querySelector('[data-run-fails]') as HTMLButtonElement).click();
    expect(host.textContent).toContain('push refused');
    (host.querySelector('[data-run-retry="1"]') as HTMLButtonElement).click();
    expect(calls.api[0]).toEqual([
      'POST',
      '/api/video/overlays/apply',
      { items: [{ kind: 'show', item_id: 9 }] },
    ]);
    (host.querySelector('[data-run-retry-all]') as HTMLButtonElement).click();
    expect((calls.api[1][2] as { items: unknown[] }).items).toHaveLength(2);
  });

  it('hides when there has never been a run', () => {
    const { render, host } = panel();
    render(host, { running: false, phase: 'idle' });
    expect(host.hidden).toBe(true);
  });

  it('a stopped run says where it stopped', () => {
    const { render, host } = panel();
    render(host, { running: false, phase: 'cancelled', mode: 'apply', done: 39, total: 5948 });
    expect(host.textContent).toContain('Last run stopped at 39 of 5,948');
  });

  it('is on the page, and a dialog run shows there too', () => {
    expect(JS).toContain('data-voe-run');
    expect(JS).toContain('watchRun();');
    expect(JS).toContain('tickRun();   // and on the page behind it');
  });

  it('the run ends with word even when the dialog is closed', () => {
    const tick = extractFunction('tickRun', JS);
    expect(tick).toContain("document.querySelector('.voe-apply-modal')");
    expect(tick).toContain('toast(');
  });
});

describe('the Apply dialog switches (#2717)', () => {
  it('the dialog has the accent its switches are drawn with', () => {
    const rule = CSS.slice(
      CSS.indexOf('.voe-confirm-back {'),
      CSS.indexOf('.voe-confirm-back--on'),
    );
    expect(rule).toContain('--a: var(--accent-rgb)');
    expect(CSS).toContain('.voe-toggle--on { background: rgb(var(--a)); }');
  });

  it('says On or Off, not only by colour', () => {
    const card = extractFunction('scopeCard', JS);
    expect(card).toContain("(on ? 'On' : 'Off')");
    expect(card).toContain('role="switch"');
    const wire = extractFunction('wireAssign', JS);
    expect(wire).toContain("state.textContent = on ? 'On' : 'Off'");
  });
});
