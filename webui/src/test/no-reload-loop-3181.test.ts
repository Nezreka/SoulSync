import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * #3181 (SeadogsBooty): /dashboard?media=video loaded itself again about once
 * a second, for good. The app's router came later than the video side asked
 * for it, so the side let the browser go to its page instead: the address it
 * was at already.
 *
 * These run the real video-side.js with no router at all. The browser's going
 * somewhere opens the page there, as it would.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8').replace(/\r\n/g, '\n');
const SIDE = read('static/video/video-side.js');
const MAIN = read('src/app/main.tsx');

const SHELL = `
  <nav class="sidebar-nav video-nav">
    <a class="nav-button" data-video-page="video-dashboard"></a>
    <a class="nav-button" data-video-page="video-library"></a>
  </nav>
  <div id="video-page-host"></div>
  <div id="video-placeholder-slot"></div>`;

type Went = { how: 'assign' | 'replace'; to: string };

/** the page at `address`, and where it sends the browser by itself */
function load(address: string): Went[] {
  const went: Went[] = [];
  window.history.replaceState(null, '', address);
  document.body.innerHTML = SHELL;
  document.body.removeAttribute('data-side');
  document.body.removeAttribute('data-video-page');
  const location = {
    get pathname() {
      return globalThis.location.pathname;
    },
    get search() {
      return globalThis.location.search;
    },
    assign: (to: string) => went.push({ how: 'assign', to }),
    replace: (to: string) => went.push({ how: 'replace', to }),
  };
  const page = new Proxy(window, {
    get: (real, key) => {
      if (key === 'location') return location;
      const value = Reflect.get(real, key) as unknown;
      return typeof value === 'function' ? (value.bind(real) as unknown) : value;
    },
    set: (real, key, value) => Reflect.set(real, key, value),
  });
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function('window', SIDE)(page);
  vi.advanceTimersByTime(20);
  return went;
}

/** follows the page wherever it sends the browser */
function visit(address: string): string[] {
  const been = [address];
  while (been.length < 10) {
    const next = load(been[been.length - 1]).at(-1);
    if (!next) break;
    been.push(next.to);
  }
  return been;
}

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  Object.assign(window, {
    SOULSYNC_BOOT_PROFILE: { id: 1, is_admin: true, allowed_pages: null },
    whenPageReady: (start: () => void) => start(),
  });
});

afterEach(() => {
  vi.useRealTimers();
  for (const name of ['SOULSYNC_BOOT_PROFILE', 'whenPageReady', 'SoulSyncVideo', 'SoulSyncURL'])
    delete (window as unknown as Record<string, unknown>)[name];
});

describe('a video page without the app', () => {
  it.each(['/dashboard?media=video', '/tools?media=video', '/wishlist?media=tv'])(
    '%s is loaded once',
    (address) => {
      expect(visit(address)).toEqual([address]);
    },
  );

  it('the bare address goes to the dashboard, and stays there', () => {
    localStorage.setItem('soulsync_side', 'video');
    expect(visit('/')).toEqual(['/', '/dashboard?media=video']);
  });

  it('nor when the shell wrote another address over it meanwhile', () => {
    // init.js without a router writes the dashboard's own address
    Object.assign(window, {
      whenPageReady: (start: () => void) => {
        window.history.replaceState(null, '', '/');
        start();
      },
    });
    expect(visit('/dashboard?media=video')).toEqual(['/dashboard?media=video']);
  });

  it('knows its own address in a folder too', () => {
    const base = '/soulsync';
    Object.assign(window, {
      SoulSyncURL: {
        strip: (p: string) => (p.startsWith(`${base}/`) ? p.slice(base.length) : p),
        resolve: (p: string) => (p.startsWith(`${base}/`) ? p : base + p),
      },
    });
    localStorage.setItem('soulsync_side', 'video');
    expect(visit('/soulsync/dashboard?media=video')).toEqual(['/soulsync/dashboard?media=video']);
    expect(visit('/soulsync/')).toEqual(['/soulsync/', '/soulsync/dashboard?media=video']);
  });
});

it('the router is there before anything is waited for', () => {
  const start = MAIN.slice(MAIN.indexOf('export async function bootstrapApp'));
  const bound = start.indexOf('bindWindowWebRouter(');
  expect(bound).toBeGreaterThan(0);
  expect(start.slice(0, bound)).not.toMatch(/\bawait\b/);
});
