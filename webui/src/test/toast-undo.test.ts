import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * The toast's side of src/platform/undo.ts, run from the real script: it says
 * when it is on screen, and reports closing once whatever closed it. The
 * removal behind an Undo waits for exactly that.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/downloads.js'), 'utf8').replace(
  /\r\n/g,
  '\n',
);

type Show = (message: string, type?: string, help?: null, opts?: unknown) => boolean;
let show: Show;

beforeEach(() => {
  document.body.innerHTML = '<div id="toast-container"></div>';
  const names = ['showToast', '_dismissToast', '_runNotifAction'];
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  show = new Function(
    `const _TOAST_MAX = 3; const _TOAST_MS = {};
     const _recentToastKeys = new Map(); const _notifIcons = { success: '' };
     const _notifState = { history: [], unreadCount: 0 };
     const _updateNotifBadge = () => {}; const _queueNotifJournal = () => {};
     const _notifMessageHTML = (m) => m;
     ${names.map((n) => extractFunction(n, JS)).join('\n')}
     return showToast;`,
  )() as Show;
});

const toasts = () => [...document.querySelectorAll<HTMLElement>('.toast-compact:not(.toast-exit)')];

describe('a toast somebody waits on', () => {
  it('says it is shown, and Undo runs before the close', () => {
    const order: string[] = [];
    const shown = show('Removed a', 'success', null, {
      action: { label: 'Undo', run: () => order.push('undo') },
      onClose: () => order.push('close'),
    });
    expect(shown).toBe(true);
    document.querySelector<HTMLElement>('.toast-compact-link')!.click();
    expect(order).toEqual(['undo', 'close']);
  });

  it('closes once, by a click or a fourth toast', () => {
    const onClose = vi.fn();
    show('Removed a', 'success', null, { onClose });
    const [toast] = toasts();
    toast.click();
    toast.click();
    expect(onClose).toHaveBeenCalledTimes(1);

    const pushed = vi.fn();
    show('Removed b', 'success', null, { onClose: pushed });
    ['1', '2', '3'].forEach((m) => show(m));
    expect(pushed).toHaveBeenCalledTimes(1);
  });

  it('is never dropped as a repeat, a plain one still is', () => {
    expect(show('same')).toBe(true);
    expect(show('same')).toBe(false);
    expect(show('same', 'success', null, { onClose: vi.fn() })).toBe(true);
  });

  it('says so when there is nowhere to show it', () => {
    document.body.innerHTML = '';
    expect(show('Removed a', 'success', null, { onClose: vi.fn() })).toBe(false);
  });
});
