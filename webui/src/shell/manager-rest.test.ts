import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  installManagerRest,
  MANAGER_COVERED_EVENT,
  managerCovered,
  whenManagerIsBack,
} from './manager-rest';

const html = document.documentElement;
const tick = () => new Promise((r) => setTimeout(r, 0));
const file = (name: string) =>
  readFileSync(resolve(process.cwd(), name), 'utf8').replaceAll('\r\n', '\n');

let stop: () => void = () => {};
beforeEach(() => {
  html.className = '';
  stop = installManagerRest();
});
afterEach(() => {
  stop();
  html.className = '';
  delete (window as { managerCovered?: unknown }).managerCovered;
  vi.unstubAllGlobals();
});

describe('the player over the manager', () => {
  it('is told once when it opens and once when it closes', async () => {
    const heard: boolean[] = [];
    const listen = (e: Event) => heard.push((e as CustomEvent<boolean>).detail);
    window.addEventListener(MANAGER_COVERED_EVENT, listen);
    html.classList.add('ss-player-boot');
    await tick();
    // any other class on <html> says nothing about it
    html.classList.add('ss-something-else');
    await tick();
    expect(managerCovered()).toBe(true);
    html.classList.remove('ss-player-boot');
    await tick();
    expect(heard).toEqual([true, false]);
    window.removeEventListener(MANAGER_COVERED_EVENT, listen);
  });

  it('lets the manager catch up when it is back, not when it goes', async () => {
    const catchUp = vi.fn();
    const off = whenManagerIsBack(catchUp);
    html.classList.add('ss-player-boot');
    await tick();
    expect(catchUp).not.toHaveBeenCalled();
    html.classList.remove('ss-player-boot');
    await tick();
    expect(catchUp).toHaveBeenCalledTimes(1);
    off();
  });
});

/** one function out of a classic script, with what it needs handed in */
function lift(script: string, name: string, given: Record<string, unknown>) {
  const src = file(`static/${script}`);
  const at = src.indexOf(`async function ${name}(`);
  const code = src.slice(at, src.indexOf('\n}\n', at) + 2);
  return new Function(...Object.keys(given), `${code}; return ${name};`)(
    ...Object.values(given),
  ) as (now?: boolean) => Promise<void>;
}

describe("the manager's own polls", () => {
  const POLLS: [string, string][] = [
    ['shared-helpers.js', 'fetchAndUpdateServiceStatus'],
    ['api-monitor.js', 'updateWatchlistButtonCount'],
    ['wishlist-tools.js', 'updateWishlistCount'],
    ['enrichment.js', 'updateRepairStatus'],
  ];
  const asked = vi.fn(async () => ({ ok: false, json: async () => ({}) }));
  beforeEach(() => {
    asked.mockClear();
    vi.stubGlobal('fetch', asked);
  });

  it.each(POLLS)('%s: %s asks nothing while the player is on top', async (script, name) => {
    let covered = true;
    window.managerCovered = () => covered;
    const poll = lift(script, name, { socketConnected: false });
    await poll();
    await poll(true);
    expect(asked).not.toHaveBeenCalled();
    covered = false;
    await poll();
    expect(asked).toHaveBeenCalledTimes(1);
  });

  it.each(POLLS.slice(0, 3))(
    '%s: %s asks once more when the manager is back, socket or not',
    async (script, name) => {
      window.managerCovered = () => false;
      const poll = lift(script, name, { socketConnected: true });
      await poll();
      expect(asked).not.toHaveBeenCalled();
      await poll(true);
      expect(asked).toHaveBeenCalledTimes(1);
    },
  );

  it('tells the server, and catches up once when the player closes', () => {
    const src = file('static/core.js');
    const at = src.indexOf("window.addEventListener('ss:manager-covered'");
    const code = src.slice(at, src.indexOf('\n});\n', at) + 4);
    const emit = vi.fn();
    const calls = {
      fetchAndUpdateServiceStatus: vi.fn(),
      updateWatchlistButtonCount: vi.fn(),
      updateWishlistCount: vi.fn(),
      updateRepairStatus: vi.fn(),
      refreshMusicRequestsBadge: vi.fn(),
    };
    const target = new EventTarget();
    new Function('window', 'socket', 'socketConnected', ...Object.keys(calls), code)(
      target,
      { emit },
      true,
      ...Object.values(calls),
    );
    target.dispatchEvent(new CustomEvent('ss:manager-covered', { detail: true }));
    expect(emit).toHaveBeenLastCalledWith('manager:rest', { on: true });
    for (const f of Object.values(calls)) expect(f).not.toHaveBeenCalled();
    target.dispatchEvent(new CustomEvent('ss:manager-covered', { detail: false }));
    expect(emit).toHaveBeenLastCalledWith('manager:rest', { on: false });
    for (const f of Object.values(calls)) expect(f).toHaveBeenCalledTimes(1);
    expect(calls.updateWatchlistButtonCount).toHaveBeenCalledWith(true);
  });

  it('says so again after the socket was gone', () => {
    const src = file('static/core.js');
    const at = src.indexOf("socket.on('connect', ");
    expect(src.slice(at, src.indexOf("socket.on('disconnect'", at))).toContain(
      "if (window.managerCovered?.()) socket.emit('manager:rest', { on: true });",
    );
  });
});

describe('what lies under the player', () => {
  it('is not laid out, painted or animated, and the wait is over once it is open', () => {
    const page = file('index.html');
    const rule = /html\.ss-player-boot body > \*[^{]*\{([^}]*)\}/.exec(page)?.[1];
    expect(rule).toContain('content-visibility: hidden');
    // what comes before the player, or asks over it, still shows
    const hidden = /html\.ss-player-boot body > \*([^{]*)\{/.exec(page)?.[1];
    for (const id of ['soulsync-onboarding-root', 'proxy-link-overlay', 'login-overlay'])
      expect(hidden).toContain(`:not(#${id})`);
    expect(file('src/features/onboarding/host.tsx')).toContain("'soulsync-onboarding-root'");
    expect(file('src/shell/proxy-link.ts')).toContain("'proxy-link-overlay'");
    expect(page).toMatch(
      /body\[data-player-open\]::before,\s*html\.ss-player-boot body\[data-player-open\]::after \{ display: none; \}/,
    );
  });
});
