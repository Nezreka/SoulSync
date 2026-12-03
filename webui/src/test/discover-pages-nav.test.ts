/**
 * /charts and /news live under Discover: its switcher up top, its permission,
 * its sidebar item. These run the real vanilla functions: the sidebar keeps
 * Discover lit on those pages, and the profile editor offers their switches
 * with discover's permission (the chooser half is in profile-features-2157).
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it } from 'vitest';

import { extractFunction } from './vanilla-extract';

const BRIDGE = readFileSync(resolve(process.cwd(), 'static/shell-bridge.js'), 'utf8');
const INIT = readFileSync(resolve(process.cwd(), 'static/init.js'), 'utf8');
const STYLE = readFileSync(resolve(process.cwd(), 'static/style.css'), 'utf8');

const chrome = new Function(
  `let currentPage = null;\nconst requestAnimationFrame = () => 0;\n${/^const DISCOVER_SUBPAGES = .*;/m.exec(BRIDGE)![0]}\n${extractFunction('setActivePageChrome', BRIDGE)}\nreturn { setActivePageChrome, page: () => currentPage };`,
)() as { setActivePageChrome: (p: string) => void; page: () => string };

function sidebar() {
  document.body.innerHTML = `
    <nav class="sidebar-nav">
      <a class="nav-button" data-page="search"></a>
      <a class="nav-button" data-page="discover"></a>
      <a class="nav-button" data-page="library"></a>
    </nav>`;
}
const btn = (page: string) => document.querySelector<HTMLElement>(`[data-page="${page}"]`)!;
const lit = () =>
  [...document.querySelectorAll('.nav-button.active')].map((b) => b.getAttribute('data-page'));

describe('the sidebar on charts, news and shows', () => {
  beforeEach(sidebar);

  for (const page of ['charts', 'news', 'shows']) {
    it(`keeps Discover lit on /${page} and says which one is open`, () => {
      chrome.setActivePageChrome(page);
      expect(lit()).toEqual(['discover']);
      expect(btn('discover').getAttribute('aria-current')).toBe('page');
      expect(btn('discover').getAttribute('data-active-page')).toBe(page);
      expect(chrome.page()).toBe(page);
    });
  }

  it("the hidden-page note's own data-page never steals the highlight", () => {
    // the note on a hidden /news is <div data-page="news">; it used to get
    // `active` and discover went dark, then the note took itself away
    const note = document.createElement('div');
    note.id = 'hidden-page-note';
    note.dataset.page = 'news';
    document.body.append(note);
    chrome.setActivePageChrome('news');
    expect(lit()).toEqual(['discover']);
    expect(note.classList.contains('active')).toBe(false);
  });

  it('lets go when you leave, and Discover itself carries no sub page', () => {
    chrome.setActivePageChrome('charts');
    chrome.setActivePageChrome('search');
    expect(lit()).toEqual(['search']);
    expect(btn('discover').hasAttribute('data-active-page')).toBe(false);
    expect(btn('discover').hasAttribute('aria-current')).toBe(false);
    chrome.setActivePageChrome('discover');
    expect(lit()).toEqual(['discover']);
    expect(btn('discover').hasAttribute('data-active-page')).toBe(false);
  });
});

const NAMES = ['profilePageSide', 'pfFeaturesOffered'];
const editor = new Function(
  `const PROFILE_PAGE_GROUPS = [{ side: 'music', pages: ['discover', 'search', 'chat'] }, { side: 'video', pages: ['video-dashboard'] }];\n${NAMES.map((n) => extractFunction(n, INIT)).join('\n')}\nreturn { ${NAMES.join(', ')} };`,
)() as { pfFeaturesOffered: (f: unknown[], sides: string, pages: string[] | null) => string[] };

const FEATURES = [
  { id: 'discover', label: 'Discover', desc: '', group: 'music', pages: ['discover'] },
  {
    id: 'charts',
    label: 'Charts',
    desc: '',
    group: 'music',
    pages: ['charts'],
    parent: 'discover',
  },
  { id: 'news', label: 'News', desc: '', group: 'music', pages: ['news'], parent: 'discover' },
  { id: 'chat', label: 'Chat & Arcade', desc: '', group: 'more', pages: ['chat'] },
];

describe('the profile editor offers charts and news with discover', () => {
  it('a profile given discover gets their switches, though no page list names them', () => {
    expect(editor.pfFeaturesOffered(FEATURES, 'music', ['search', 'discover'])).toEqual([
      'discover',
      'charts',
      'news',
    ]);
  });

  it('a profile without discover gets none of the three', () => {
    expect(editor.pfFeaturesOffered(FEATURES, 'both', ['search', 'chat'])).toEqual(['chat']);
    expect(editor.pfFeaturesOffered(FEATURES, 'video', null)).not.toContain('charts');
    expect(editor.pfFeaturesOffered(FEATURES, 'video', null)).not.toContain('news');
  });
});

describe('the hidden-page note on these pages', () => {
  it('drops under the switcher instead of covering it (measured in chromium)', () => {
    expect(STYLE).toMatch(
      /body:has\(\[data-discover-switcher\]\) \.hidden-page-note \{\s*top: 100px;/,
    );
    expect(STYLE).toMatch(
      /max-width: 768px\) \{\s*body:has\(\[data-discover-switcher\]\) \.hidden-page-note \{\s*top: 72px;/,
    );
  });
});
