import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * The guides are 384 KB. Every page used to load them before it drew; now
 * docs.js gets them when somebody opens Help & Docs, the help sheet or its
 * search. runs the real docs.js, and the real guides through a stand-in for
 * the browser's script loading (jsdom runs none).
 */

const STATIC = join(process.cwd(), 'static');
const FILES = readdirSync(join(STATIC, 'docs-content'))
  .filter((x) => x.endsWith('.js'))
  .sort();
const read = (file: string) => readFileSync(join(STATIC, file), 'utf8');

let asked: string[] = [];
let broken: Set<string>;
const wait = (ms = 0) => new Promise((done) => setTimeout(done, ms));
const openPage = () =>
  (window as unknown as { initializeDocsPage: () => void }).initializeDocsPage();

beforeEach(() => {
  asked = [];
  broken = new Set();
  window.getCurrentProfileContext = () => ({ profileId: 1, isAdmin: true }) as never;
  document.body.innerHTML =
    '<div class="docs-layout"><aside><div class="docs-sidebar-header"><h3>Docs</h3></div>' +
    '<nav id="docs-nav"></nav></aside><main id="docs-content"></main></div>' +
    `<script type="application/json" id="docs-content-files">${JSON.stringify(FILES)}</script>`;
  const append = document.head.appendChild.bind(document.head);
  vi.spyOn(document.head, 'appendChild').mockImplementation(((node: Node) => {
    if (!(node instanceof HTMLScriptElement)) return append(node);
    const file = node.getAttribute('src')!;
    asked.push(file);
    setTimeout(() => {
      if (broken.has(file)) return node.onerror?.(new Event('error'));
      (0, eval)(read(`docs-content/${file}`));
      node.onload?.(new Event('load'));
    });
    return node;
  }) as never);
  (0, eval)(read('docs.js'));
});

afterEach(() => {
  vi.restoreAllMocks();
  delete window.SoulSyncDocs;
});

describe('the guides load when somebody reads one', () => {
  it('index.html lists every guide file and runs none of them', () => {
    const page = readFileSync(join(process.cwd(), 'index.html'), 'utf8');
    const list = /id="docs-content-files">([^]*?)<\/script>/.exec(page)![1];
    const named = [...list.matchAll(/filename='docs-content\/([^']+)', v=static_v\) \}\}"/g)].map(
      (m) => m[1],
    );
    expect(named).toEqual(FILES);
    expect(page).not.toMatch(/<script src="[^"]*docs-content/);
    // what the server makes of it is json
    expect(JSON.parse(list.replace(/\{\{[^}]+\}\}/g, 'x'))).toHaveLength(FILES.length);
  });

  it('nothing is asked for until then, and only once', async () => {
    expect(asked).toEqual([]);
    expect(window.SoulSyncDocs!.sections()).toEqual([]);
    await Promise.all([window.SoulSyncDocs!.ready!(), window.SoulSyncDocs!.ready!()]);
    expect(asked).toEqual(FILES);
    expect(window.SoulSyncDocs!.sections().length).toBeGreaterThan(10);
    await window.SoulSyncDocs!.ready!();
    expect(asked).toHaveLength(FILES.length);
  });

  it('the page says it is opening them, then shows the menu and the first guide', async () => {
    openPage();
    expect(document.getElementById('docs-content')!.textContent).toContain('Opening the guides');
    await wait(20);
    expect(document.getElementById('docs-nav')!.textContent).toContain('Overview');
    expect(document.getElementById('docs-content')!.textContent).not.toContain(
      'Opening the guides',
    );
  });

  it('a link to a guide opens that guide, the files not there yet', async () => {
    window.navigateToDocsSection!('gs-docker');
    await wait(150);
    expect(document.getElementById('docs-gs-docker')).not.toBeNull();
  });

  it('when they do not come it says so, and trying again gets only what is missing', async () => {
    broken = new Set(FILES);
    openPage();
    await wait(20);
    const content = document.getElementById('docs-content')!;
    expect(content.textContent).toContain('did not load');
    broken = new Set([FILES[3]]);
    content.querySelector('button')!.click();
    await wait(20);
    expect(document.getElementById('docs-nav')!.textContent).toContain('Overview');
    asked = [];
    broken.clear();
    await window.SoulSyncDocs!.ready!();
    expect(asked).toEqual([FILES[3]]);
  });
});
