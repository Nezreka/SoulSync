import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * the two video studios were 75 KB of every page's first load and are opened
 * once in a while. runs the real on-demand.js with stand-ins for the browser's
 * loading (jsdom loads nothing).
 */

const read = (file: string) => readFileSync(join(process.cwd(), file), 'utf8');
const page = read('index.html');
const flush = () => new Promise((done) => setTimeout(done, 5));

type Studio = { open: (...args: unknown[]) => unknown; close?: () => void };
const shell = window as unknown as {
  Studio?: Studio;
  showToast?: (text: string, kind: string) => void;
};

let asked: HTMLScriptElement[] = [];
const opened = vi.fn();

function arrive(script: HTMLScriptElement) {
  shell.Studio = { open: opened, close: () => {} };
  script.onload?.(new Event('load'));
}

beforeEach(() => {
  asked = [];
  opened.mockReset();
  (window as unknown as { __t: (k: string, d: string) => string }).__t = (_k, d) => d;
  document.head.innerHTML = '<link rel="on-demand" href="studio.css" data-for="Studio">';
  document.body.innerHTML = `<script type="application/json" id="on-demand-files">${JSON.stringify({
    Studio: { src: 'studio.js', calls: ['open'] },
  })}</script>`;
  const append = document.head.appendChild.bind(document.head);
  vi.spyOn(document.head, 'appendChild').mockImplementation(((node: Node) => {
    if (!(node instanceof HTMLScriptElement)) return append(node);
    asked.push(node);
    return node;
  }) as never);
  (0, eval)(read('static/on-demand.js'));
});

afterEach(() => {
  vi.restoreAllMocks();
  delete shell.Studio;
  delete shell.showToast;
});

describe('what comes when somebody uses it', () => {
  it('loads nothing until it is called', async () => {
    await flush();
    expect(asked).toEqual([]);
    expect(document.querySelector('link')!.rel).toBe('on-demand');
  });

  it('opens once its script and its looks are here, with what it was called with', async () => {
    shell.Studio!.open(7);
    expect(asked.map((s) => s.getAttribute('src'))).toEqual(['studio.js']);
    const link = document.querySelector('link')!;
    expect(link.rel).toBe('stylesheet');
    arrive(asked[0]);
    await flush();
    expect(opened).not.toHaveBeenCalled();
    link.dispatchEvent(new Event('load'));
    await flush();
    expect(opened).toHaveBeenCalledExactlyOnceWith(7);
  });

  it('opens once for two quick clicks, and again for a later one', async () => {
    const standIn = shell.Studio!;
    standIn.open();
    standIn.open();
    expect(asked).toHaveLength(1);
    document.querySelector('link')!.dispatchEvent(new Event('load'));
    arrive(asked[0]);
    await flush();
    expect(opened).toHaveBeenCalledTimes(1);
    standIn.open();
    expect(opened).toHaveBeenCalledTimes(2);
    expect(asked).toHaveLength(1);
  });

  it('says so when it does not come, and the next click asks again', async () => {
    shell.showToast = vi.fn();
    shell.Studio!.open();
    document.querySelector('link')!.dispatchEvent(new Event('load'));
    asked[0].onerror?.(new Event('error'));
    await flush();
    expect(shell.showToast).toHaveBeenCalledExactlyOnceWith(
      expect.stringContaining("didn't load"),
      'error',
    );
    shell.Studio!.open();
    expect(asked).toHaveLength(2);
    arrive(asked[1]);
    await flush();
    expect(opened).toHaveBeenCalledTimes(1);
  });
});

describe("index.html's list", () => {
  const list = /id="on-demand-files">([^]*?)<\/script>/.exec(page)![1];
  const files = JSON.parse(
    list.replace(/\{\{ url_for\('static', filename='([^']+)', v=static_v\) \}\}/g, '$1'),
  ) as Record<string, { src: string; calls: string[] }>;

  it.each(Object.entries(files))(
    '%s has the calls it is listed with, and loads nowhere else',
    (name, file) => {
      const source = read(`static/${file.src}`);
      const real = new RegExp(`^    window\\.${name} = \\{([^}]*)\\}`, 'm').exec(source)![1];
      for (const call of file.calls) expect(real).toMatch(new RegExp(`\\b${call}:`));
      expect(page).not.toMatch(new RegExp(`<script[^>]*filename='${file.src}'`));
    },
  );

  it.each(Object.entries(files))('its stylesheet waits too: %s', (name, file) => {
    const css = file.src.replace(/\.js$/, '.css');
    expect(page).toMatch(
      new RegExp(`<link rel="on-demand"[^>]*filename='${css}'[^>]*data-for="${name}">`),
    );
  });

  it('comes before the scripts that open one', () => {
    expect(page.indexOf('id="on-demand-files"')).toBeLessThan(
      page.indexOf("filename='on-demand.js'"),
    );
  });
});
