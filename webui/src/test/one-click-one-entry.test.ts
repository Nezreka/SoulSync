import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * One click on the sidebar is one history entry. A mouse opens a page on the
 * press already, and the click of the same press opened it a second time. The
 * router drops a second visit to the same address, but Settings had written
 * its tab into its address by then, so it became an entry of its own and Back
 * had to be pressed twice. The games menu did the same with its own handler
 * after the shell's.
 *
 * These run the real shell-bridge.js and the real navigateToPage against a
 * router that keeps a history, and a page that writes its state into it.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8').replace(/\r\n/g, '\n');
const INIT = read('static/init.js');
const BRIDGE = read('static/shell-bridge.js');
const SIDE = read('static/video/video-side.js');

/** the addresses this tab has been to, the newest last */
let entries: string[] = [];
let undo: (() => void)[] = [];

// what the pages write into their own address once they are open
const WRITTEN: Record<string, string> = {
  '/settings': '/settings?tab=connections',
  '/settings?media=games': '/settings?media=games&tab=connections',
};

const go = vi.fn((href: string) => {
  // the router's rule: the address you are on is not visited again
  if (entries[entries.length - 1] !== href) entries.push(href);
  window.history.replaceState(null, '', href);
  if (WRITTEN[href]) {
    entries[entries.length - 1] = WRITTEN[href];
    window.history.replaceState(null, '', WRITTEN[href]);
  }
  return Promise.resolve(true);
});

const PAGES = ['dashboard', 'library', 'settings', 'search', 'games', 'active-downloads'];
const router = {
  routeManifest: PAGES.map((pageId) => ({ pageId, path: `/${pageId}`, kind: 'react' })),
  resolvePageId: (path: string) => PAGES.find((p) => path.split('/')[1] === p) ?? null,
  navigateToPage: (pageId: string, options?: { query?: Record<string, string> }) =>
    go(`/${pageId}${options?.query ? `?${new URLSearchParams(options.query)}` : ''}`),
  navigateToHref: (href: string) => go(href),
};

function start(at: string) {
  entries = [at];
  window.history.replaceState(null, '', at);
  (window as { SoulSyncWebRouter?: unknown }).SoulSyncWebRouter = router;
  // every listener goes away with the test, or the next click is answered by
  // each shell started before it
  for (const target of [document, window]) {
    const add = target.addEventListener.bind(target);
    const spy = vi.spyOn(target, 'addEventListener').mockImplementation(((
      type: string,
      fn: EventListener,
      opts?: boolean,
    ) => {
      add(type, fn, opts);
      undo.push(() => target.removeEventListener(type, fn, opts));
    }) as never);
    undo.push(() => spy.mockRestore());
  }
  const names = ['_navTargetPath', '_navGuardPath', '_normalizeNavPath', '_noteNavTarget'];
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(`
    let currentPage = null, navigationEpoch = 0, _lastNavTarget = null, _lastNavAt = 0;
    const currentProfile = { id: 1, is_admin: true };
    const requestAnimationFrame = () => 0;
    const isPageAllowed = () => true, isPageAccessAllowed = () => true;
    const notifyPageWillChange = () => {};
    ${/^const _NAV_ECHO_WINDOW_MS = .*;/m.exec(INIT)![0]}
    ${[...names, '_isNavEcho', 'navigateToPage'].map((n) => extractFunction(n, INIT)).join('\n')}
    window.navigateToPage = navigateToPage;
    ${BRIDGE}
  `)();
}

function mouse(el: Element, type: string, detail: number) {
  const e = new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, detail });
  Object.defineProperty(e, 'pointerType', { value: 'mouse' });
  el.dispatchEvent(e);
}
/** a real click: press, release, click */
function click(el: Element) {
  mouse(el, 'pointerdown', 1);
  mouse(el, 'click', 1);
}
const music = (page: string) => document.querySelector(`[data-page="${page}"]`)!;

beforeEach(() => {
  go.mockClear();
  localStorage.clear();
  document.body.innerHTML = `
    <div id="webui-react-root"></div>
    <nav class="sidebar-nav">
      <a class="nav-button" data-page="library" href="/library">Library</a>
      <a class="nav-button" data-page="search" href="/search">Search</a>
      <a class="nav-button" data-page="settings" href="/settings">Settings</a>
    </nav>
    <nav class="sidebar-nav games-nav">
      <a class="nav-button" data-games-path="/games/library" href="/games/library">Library</a>
      <a class="nav-button" data-games-path="/settings?media=games" href="/settings?media=games">Settings</a>
    </nav>`;
});

afterEach(() => {
  for (const fn of undo.reverse()) fn();
  undo = [];
  delete (window as { SoulSyncWebRouter?: unknown }).SoulSyncWebRouter;
  delete window.navigateToPage;
  delete (window as { SoulSyncWebShellBridge?: unknown }).SoulSyncWebShellBridge;
  delete (window as { SoulSyncWorkflowActions?: unknown }).SoulSyncWorkflowActions;
});

describe('one click on the sidebar is one history entry', () => {
  it('a mouse click on Settings', () => {
    start('/search');
    click(music('settings'));
    expect(entries).toEqual(['/search', '/settings?tab=connections']);
    expect(go).toHaveBeenCalledTimes(1);
  });

  it('a press that is held down for long is still one', () => {
    vi.useFakeTimers();
    start('/search');
    mouse(music('settings'), 'pointerdown', 1);
    vi.advanceTimersByTime(5000);
    mouse(music('settings'), 'click', 1);
    vi.useRealTimers();
    expect(entries).toEqual(['/search', '/settings?tab=connections']);
  });

  it('the keyboard has no press before it and opens the page', () => {
    start('/search');
    mouse(music('settings'), 'click', 0);
    expect(entries).toEqual(['/search', '/settings?tab=connections']);
  });

  it('a press let go elsewhere does not swallow the next click', () => {
    start('/search');
    mouse(music('settings'), 'pointerdown', 1); // opened by the press
    go('/search');
    go.mockClear();
    mouse(music('settings'), 'click', 0); // Enter on it, later
    expect(go).toHaveBeenCalledWith('/settings');
    mouse(document.body, 'pointerdown', 1);
    mouse(document.body, 'click', 1);
    go('/search');
    go.mockClear();
    mouse(music('settings'), 'click', 1); // a click whose press was not on it
    expect(go).toHaveBeenCalledWith('/settings');
  });

  it("inside the library the sidebar's Library still goes back to all of it (iss29-B01)", () => {
    start('/library?artist=42');
    click(music('library'));
    expect(entries).toEqual(['/library?artist=42', '/library']);
  });

  it('one click after the other opens both', () => {
    start('/search');
    click(music('settings'));
    click(music('library'));
    click(music('settings'));
    expect(entries).toEqual([
      '/search',
      '/settings?tab=connections',
      '/library',
      '/settings?tab=connections',
    ]);
  });
});

describe('a link to one list of a page', () => {
  it('opens that list, also when the page is open already', () => {
    start('/active-downloads');
    void window.navigateToPage?.('active-downloads');
    expect(go).not.toHaveBeenCalled(); // the page itself: nothing to do
    void window.navigateToPage?.('active-downloads', { query: { open: 'review' } });
    expect(entries).toEqual(['/active-downloads', '/active-downloads?open=review']);
  });
});

describe('the games menu', () => {
  const games = (path: string) => document.querySelector(`[data-games-path="${path}"]`)!;
  const side = () => {
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    new Function(SIDE)();
  };

  it('Settings is one entry, and the menu and the side follow', () => {
    start('/games/library');
    side();
    click(games('/settings?media=games'));
    expect(entries).toEqual(['/games/library', '/settings?media=games&tab=connections']);
    expect(go).toHaveBeenCalledTimes(1);
    expect(games('/settings?media=games').classList.contains('active')).toBe(true);
    expect(document.body.getAttribute('data-side')).toBe('games');
    expect(localStorage.getItem('soulsync_side')).toBe('games');
  });

  it('a page still opens when nobody else took the click', () => {
    start('/games');
    // the shell's handler is not there (it leaves a page alone it doesn't know)
    for (const fn of undo.reverse()) fn();
    undo = [];
    side();
    click(games('/games/library'));
    expect(entries).toEqual(['/games', '/games/library']);
  });
});
