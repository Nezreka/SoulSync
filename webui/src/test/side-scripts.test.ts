import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * the video side's scripts were 200 KB of every page's first load, for
 * somebody with that side switched off too (#2783). runs the real on-demand.js
 * with stand-ins for the browser's loading (jsdom loads nothing).
 */

const read = (file: string) => readFileSync(join(process.cwd(), file), 'utf8');
const page = read('index.html');
const flush = () => new Promise((done) => setTimeout(done, 5));

type Sides = {
  now: (side: string) => void;
  ready: (side: string, quiet?: boolean) => Promise<void>;
  off: (side: string) => boolean;
  here: (side: string) => boolean;
};
const sides = () => (window as unknown as { SoulSyncSides: Sides }).SoulSyncSides;
const toast = vi.fn();

let asked: HTMLScriptElement[] = [];
const come = (el: HTMLScriptElement) => el.onload?.(new Event('load'));
const fail = (el: HTMLScriptElement) =>
  (el.onerror as (e: Event) => void | null)?.(new Event('error'));
const send = (word: string, detail?: unknown) =>
  document.dispatchEvent(new CustomEvent(`soulsync:video-${word}`, { detail }));

beforeEach(() => {
  asked = [];
  toast.mockReset();
  Object.assign(window, { __t: (_k: string, d: string) => d, showToast: toast });
  document.body.innerHTML = `<script type="application/json" id="side-files">${JSON.stringify({
    video: ['a.js', 'b.js'],
  })}</script>`;
  const append = document.head.appendChild.bind(document.head);
  vi.spyOn(document.head, 'appendChild').mockImplementation(((node: Node) => {
    if (!(node instanceof HTMLScriptElement)) return append(node);
    asked.push(node);
    return node;
  }) as never);
  (0, eval)(read('static/on-demand.js'));
});

afterEach(async () => {
  // what still holds events must not leak into the next test
  void sides()
    .ready('video')
    .catch(() => {});
  asked.forEach(come);
  await flush();
  vi.restoreAllMocks();
});

describe("a side's scripts", () => {
  it('stay away until somebody goes there', async () => {
    await flush();
    expect(asked).toEqual([]);
    expect(sides().here('video')).toBe(false);
  });

  it('come once, in their order', async () => {
    const first = sides().ready('video');
    expect(sides().ready('video')).toBe(first);
    expect(asked.map((el) => el.getAttribute('src'))).toEqual(['a.js', 'b.js']);
    // in the order they were added, whichever comes first
    expect(asked.every((el) => el.async === false)).toBe(true);
    asked.forEach(come);
    await first;
    expect(sides().here('video')).toBe(true);
    await sides().ready('video');
    expect(asked).toHaveLength(2);
  });

  it('get what was sent before they were here, once and in order', async () => {
    const heard: unknown[] = [];
    const hear = (e: Event) => heard.push([e.type, (e as CustomEvent).detail]);
    document.addEventListener('soulsync:video-page-shown', hear);
    document.addEventListener('soulsync:video-open-detail', hear);
    send('page-shown', 'video-search');
    send('open-detail', { kind: 'movie', id: 7 });
    expect(heard).toEqual([]);
    asked.forEach(come);
    await flush();
    const both = [
      ['soulsync:video-page-shown', 'video-search'],
      ['soulsync:video-open-detail', { kind: 'movie', id: 7 }],
    ];
    expect(heard).toEqual(both);
    // from now on nothing is held
    send('page-shown', 'video-library');
    expect(heard).toEqual([...both, ['soulsync:video-page-shown', 'video-library']]);
    document.removeEventListener('soulsync:video-page-shown', hear);
    document.removeEventListener('soulsync:video-open-detail', hear);
  });

  it('one that hiccups is asked for again', async () => {
    const done = sides().ready('video');
    come(asked[0]);
    fail(asked[1]);
    await flush();
    expect(asked.map((el) => el.getAttribute('src'))).toEqual(['a.js', 'b.js', 'b.js']);
    come(asked[2]);
    await done;
    expect(toast).not.toHaveBeenCalled();
  });

  it('that can not be loaded say so, and only the missing one is tried later', async () => {
    const done = sides().ready('video');
    come(asked[0]);
    fail(asked[1]);
    await flush();
    fail(asked[2]);
    await expect(done).rejects.toThrow();
    expect(toast).toHaveBeenCalledTimes(1);
    const again = sides().ready('video');
    // a.js ran already: twice would be two of every listener
    expect(asked.slice(3).map((el) => el.getAttribute('src'))).toEqual(['b.js']);
    come(asked[3]);
    await again;
    expect(sides().here('video')).toBe(true);
  });

  it('that can not be loaded keep nobody else from hearing', async () => {
    const heard = vi.fn();
    document.addEventListener('soulsync:video-page-shown', heard);
    send('page-shown', 'video-library');
    asked.forEach(fail);
    await flush();
    asked.slice(2).forEach(fail);
    await flush();
    expect(heard).toHaveBeenCalledTimes(1);
    document.removeEventListener('soulsync:video-page-shown', heard);
  });

  it('never come for an event while the side is off, and the page still hears it', () => {
    sides().off = () => true;
    const heard = vi.fn();
    document.addEventListener('soulsync:video-wishlist-changed', heard);
    send('wishlist-changed');
    expect(heard).toHaveBeenCalledTimes(1);
    expect(asked).toEqual([]);
    document.removeEventListener('soulsync:video-wishlist-changed', heard);
  });

  it('are quiet about it when nobody waited', async () => {
    const done = sides().ready('video', true);
    come(asked[0]);
    fail(asked[1]);
    await flush();
    fail(asked[2]);
    await expect(done).rejects.toThrow();
    expect(toast).not.toHaveBeenCalled();
  });
});

describe("index.html's list for the video side", () => {
  const list = /id="side-files">([^]*?)<\/script>/.exec(page)![1];
  const files = (
    JSON.parse(
      list.replace(/\{\{ url_for\('static', filename='([^']+)', v=static_v\) \}\}/g, '$1'),
    ) as { video: string[] }
  ).video;
  const loader = read('static/on-demand.js');

  it('has every script of that side, and none of them stands in the page', () => {
    expect(files.length).toBeGreaterThan(20);
    for (const src of files) {
      expect(() => read(`static/${src}`)).not.toThrow();
      expect(page).not.toMatch(new RegExp(`<script[^>]*filename='${src}'`));
    }
    expect([...page.matchAll(/<script[^>]*filename='(video\/[^']+)'/g)].map((m) => m[1])).toEqual([
      'video/video-side.js',
    ]);
  });

  it('comes before the loader, and the loader before the side switch', () => {
    const at = (what: string) => page.indexOf(what);
    expect(at('id="side-files"')).toBeLessThan(at("filename='on-demand.js'"));
    expect(at("filename='on-demand.js'")).toBeLessThan(at("filename='video/video-side.js'"));
  });

  it('holds every word its scripts listen for', () => {
    const held = /video: \[([^\]]+)\]/.exec(loader)![1];
    const words = new Set<string>();
    for (const src of files) {
      const code = read(`static/${src}`);
      for (const m of code.matchAll(/document\.addEventListener\('soulsync:video-([\w-]+)'/g))
        words.add(m[1]);
    }
    // sent by the library tab that video-detail.js itself puts up
    words.delete('library-tab-ready');
    expect(words.size).toBeGreaterThan(8);
    for (const word of words) expect(held).toContain(`'${word}'`);
  });
});
