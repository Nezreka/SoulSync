import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * On a phone the menu is a drawer that lies on top of every window. Service
 * Status (on all three sides) and Support SoulSync open a window from in
 * there, and it came up behind the menu: nothing seemed to happen.
 */

const INIT = readFileSync(resolve(process.cwd(), 'static/init.js'), 'utf8');

const menu = () => document.querySelector('.sidebar')!.classList.contains('mobile-open');
const tap = (css: string) => document.querySelector<HTMLElement>(css)!.click();
const opened = vi.fn();

beforeEach(() => {
  opened.mockClear();
  document.body.innerHTML = `
    <button id="hamburger-btn"></button><div id="mobile-overlay"></div>
    <aside class="sidebar">
      <button class="nav-button">Library</button>
      <button class="support-button">Support SoulSync</button>
      <div class="status-section" data-music-only>
        <h4 class="status-title">Service Status</h4>
        <div class="status-indicator"><span class="status-name">Plex</span><button class="status-test-btn"></button></div>
      </div>
      <div class="status-section" data-games-only>
        <div class="status-indicator" data-games-service="host">Game host</div>
      </div>
    </aside>`;
  // what the page's own rows do: open the window and keep the click to themselves
  document.querySelector('.status-indicator')!.addEventListener('click', (e) => {
    e.stopPropagation();
    opened();
  });
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(
    'restoreNavSections',
    'initSidebarCollapse',
    `${extractFunction('initializeMobileNavigation', INIT)}\ninitializeMobileNavigation();`,
  )(
    () => {},
    () => {},
  );
  tap('#hamburger-btn');
  expect(menu()).toBe(true);
});

describe('the phone menu makes way for a window opened from it', () => {
  it.each([
    ['a Service Status row', '.status-name'],
    ['the Service Status title', '.status-title'],
    ['a row on the games side', '[data-games-service]'],
    ['Support SoulSync', '.support-button'],
  ])('for %s', (_name, css) => {
    tap(css);
    expect(menu()).toBe(false);
    expect(document.body.classList.contains('mobile-nav-open')).toBe(false);
  });

  it('and the row still opens its window', () => {
    tap('.status-name');
    expect(opened).toHaveBeenCalledTimes(1);
  });

  it('but stays for the bolt, which only tests', () => {
    tap('.status-test-btn');
    expect(menu()).toBe(true);
  });
});
