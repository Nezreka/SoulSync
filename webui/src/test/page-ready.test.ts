import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * a page that opens on the player holds the manager's scripts back
 * (static/page-ready.js): thirty files sat in the browser's six connections
 * while the covers waited. runs the real file; jsdom loads no scripts, so the
 * tests say when one has come.
 */

const read = (file: string) => readFileSync(resolve(process.cwd(), file), 'utf8');
const SOURCE = read('static/page-ready.js');

let state: DocumentReadyState;
const scripts = () => window.SoulSyncManagerScripts!;
const ready = (start: () => void) => window.whenPageReady!(start);
const coming = () =>
  Array.from(document.querySelectorAll<HTMLScriptElement>('script')).filter((el) =>
    el.hasAttribute('src'),
  );
const come = (el: HTMLScriptElement) => el.onload?.(new Event('load'));

function parsed() {
  state = 'interactive';
  document.dispatchEvent(new Event('DOMContentLoaded'));
}

function open(playerFirst: boolean) {
  window.SOULSYNC_PLAYER_FIRST = playerFirst;
  // eslint-disable-next-line no-eval
  (0, eval)(SOURCE);
}

beforeEach(() => {
  vi.useFakeTimers();
  state = 'loading';
  vi.spyOn(document, 'readyState', 'get').mockImplementation(() => state);
  vi.spyOn(performance, 'getEntriesByType').mockReturnValue([]);
  document.body.innerHTML = `
    <div data-player-root></div>
    <script type="text/manager" data-src="/a.js"></script>
    <script type="text/manager" data-src="/b.js"></script>`;
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  delete window.SOULSYNC_PLAYER_FIRST;
  delete window.SoulSyncEarlyData;
  document.body.innerHTML = '';
  // the plain one, as the setup gave it
  // eslint-disable-next-line no-eval
  (0, eval)(SOURCE);
});

describe('any page but the player', () => {
  it('starts everything once the page is read, as it always did', async () => {
    open(false);
    const said: string[] = [];
    ready(() => said.push('one'));
    scripts().before(() => said.push('two'));
    expect(scripts().held()).toBe(false);
    expect(said).toEqual([]);
    parsed();
    expect(said).toEqual(['one', 'two']);
    ready(() => said.push('late'));
    expect(said).toEqual(['one', 'two', 'late']);
    await scripts().here();
    await scripts().now();
    expect(coming()).toEqual([]);
  });
});

describe('a page that opens on the player', () => {
  it('leaves the scripts alone until the player has what it shows', () => {
    open(true);
    parsed();
    expect(scripts().held()).toBe(true);
    expect(coming()).toEqual([]);
    vi.advanceTimersByTime(150);
    expect(coming()).toEqual([]);
    vi.advanceTimersByTime(150);
    expect(coming().map((el) => el.getAttribute('src'))).toEqual(['/a.js', '/b.js']);
    // in their place and one after the other
    expect(coming().every((el) => el.async === false)).toBe(true);
    expect(document.querySelectorAll('script[type="text/manager"]')).toHaveLength(0);
  });

  it('waits while something still loads, and for a cover in sight, but not for ever', () => {
    let files = 0;
    let now = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    vi.spyOn(performance, 'getEntriesByType').mockImplementation(
      () => Array.from({ length: files }) as never,
    );
    open(true);
    parsed();
    for (; files < 5; files++) vi.advanceTimersByTime(150);
    expect(coming()).toEqual([]);

    const cover = document.createElement('img');
    Object.defineProperty(cover, 'complete', { get: () => false });
    const at = { width: 100, top: 10, left: 10, bottom: 110, right: 110 };
    cover.getBoundingClientRect = () => at as DOMRect;
    document.querySelector('[data-player-root]')!.append(cover);
    vi.advanceTimersByTime(600);
    expect(coming()).toEqual([]);
    // the hung one below the fold holds nobody up
    Object.assign(at, { top: 5000, bottom: 5100 });
    vi.advanceTimersByTime(300);
    expect(coming()).toHaveLength(2);
  });

  it('five seconds is the longest anybody waits', () => {
    let files = 0;
    let now = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    vi.spyOn(performance, 'getEntriesByType').mockImplementation(
      () => Array.from({ length: files++ }) as never,
    );
    open(true);
    parsed();
    now = 4900;
    vi.advanceTimersByTime(300);
    expect(coming()).toEqual([]);
    now = 5000;
    vi.advanceTimersByTime(150);
    expect(coming()).toHaveLength(2);
  });

  it("starts nothing before the last one is there, the app's own part first", async () => {
    open(true);
    const said: string[] = [];
    ready(() => said.push('init'));
    ready(() => said.push('downloads'));
    scripts().before(() => said.push('app'));
    void scripts()
      .here()
      .then(() => said.push('here'));
    parsed();
    void scripts().now();
    const [a, b] = coming();
    come(a);
    await vi.advanceTimersByTimeAsync(0);
    expect(said).toEqual([]);
    come(b);
    expect(said).toEqual(['app', 'init', 'downloads']);
    expect(scripts().held()).toBe(false);
    await vi.advanceTimersByTimeAsync(0);
    expect(said).toEqual(['app', 'init', 'downloads', 'here']);
    // from here on it's a page like any other
    ready(() => said.push('late'));
    expect(said.at(-1)).toBe('late');
  });

  it('one that never comes, or breaks as it starts, takes nobody with it', () => {
    const report = vi.fn();
    vi.stubGlobal('reportError', report);
    open(true);
    const said: string[] = [];
    ready(() => {
      throw new Error('broken');
    });
    ready(() => said.push('next'));
    parsed();
    void scripts().now();
    const [a, b] = coming();
    (a.onerror as (e: Event) => void)(new Event('error'));
    come(b);
    expect(said).toEqual(['next']);
    expect(report).toHaveBeenCalledTimes(1);
    vi.unstubAllGlobals();
  });

  it('wanted while the page is still read: they come right after, and only once', () => {
    const startLater = vi.fn();
    window.SoulSyncEarlyData = { startLater } as never;
    open(true);
    void scripts().now();
    void scripts().now();
    expect(startLater).toHaveBeenCalledTimes(1);
    expect(coming()).toEqual([]);
    parsed();
    expect(coming()).toHaveLength(2);
    vi.advanceTimersByTime(6000);
    expect(coming()).toHaveLength(2);
    expect(startLater).toHaveBeenCalledTimes(1);
  });
});

describe("the manager's scripts", () => {
  // the browser's own event is long over when they come after the player, so
  // one that waits for it would never start
  const page = read('index.html');
  const held = page.slice(
    page.indexOf('{% filter manager_scripts(player_first) %}'),
    page.indexOf('{% endfilter %}'),
  );
  const files = [...held.matchAll(/<script src="\{\{ url_for\('static', filename='([^']+)'/g)];

  it('are all inside the part that waits', () => {
    expect(files.length).toBeGreaterThan(25);
    const after = page.slice(page.indexOf('{% endfilter %}'));
    expect(after).not.toMatch(/<script[^>]* src=/);
    // nothing in there but our own files and lists: an inline one would run
    // ahead of them, and another server's holds everything up when it's down
    const lists = held.match(/<script type="application\/json"/g) ?? [];
    expect(held.match(/<script/g)).toHaveLength(files.length + lists.length);
    expect(page).not.toMatch(/<script[^>]* src="https?:/);
  });

  // on-demand.js only waits for it while the page is still being read
  const own = files.map((m) => m[1]).filter((file) => file !== 'on-demand.js');
  it.each(own)('%s starts with the page, not with the browser', (file) => {
    expect(read(`static/${file}`)).not.toMatch(/addEventListener\(\s*['"]DOMContentLoaded/);
  });
});
