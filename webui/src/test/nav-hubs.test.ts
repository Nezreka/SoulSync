import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * the sidebar's hubs (static/nav-hubs.js): Wanted, Downloads and Maintenance
 * each stand for two or three pages, with tabs on the page between them. they
 * mirror the pages' own nav buttons, so this runs against index.html's.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8').replace(/\r\n/g, '\n');
const HTML = read('index.html');
const JS = read('static/nav-hubs.js');
const EN = JSON.parse(read('src/i18n/locales/en/nav.json')) as Record<string, unknown>;

/** the server's t(), for the nav's own strings */
function label(key: string): string {
  const found = key
    .split('.')
    .reduce<unknown>((at, part) => (at as Record<string, unknown> | undefined)?.[part], EN);
  return typeof found === 'string' ? found : key;
}

/** the three sidebars of index.html, scripts left out */
const NAVS = [...HTML.matchAll(/<nav class="sidebar-nav[^"]*"[^>]*>[\s\S]*?<\/nav>/g)]
  .map((m) => m[0])
  .join('\n')
  .replace(/<script[\s\S]*?<\/script>/g, '')
  .replace(/\{\{\s*t\('([^']+)'\)\s*\}\}/g, (_all, key: string) => label(key));

const settle = () => new Promise((done) => setTimeout(done, 0));
const hub = (name: string, nav = '.sidebar-nav:not(.video-nav):not(.games-nav)') =>
  document.querySelector<HTMLElement>(`${nav} [data-nav-hub="${name}"]`)!;
const page = (id: string) => document.querySelector<HTMLElement>(`.nav-button[data-page="${id}"]`)!;
const bar = () => document.getElementById('nav-hub-bar');
const tabs = () => [...(bar()?.querySelectorAll<HTMLAnchorElement>('a') ?? [])];

// the script listens on window for as long as the page lives; a test's copy
// has to go with its sidebar
let listeners: Array<[string, EventListenerOrEventListenerObject, unknown]> = [];
function boot() {
  const add = window.addEventListener.bind(window);
  const spy = vi
    .spyOn(window, 'addEventListener')
    .mockImplementation(
      (type: string, fn: EventListenerOrEventListenerObject, options?: unknown) => {
        listeners.push([type, fn, options]);
        add(type, fn, options as boolean);
      },
    );
  new Function(JS)();
  spy.mockRestore();
}

beforeEach(() => {
  document.body.dataset.side = 'music';
  document.body.innerHTML = `${NAVS}<div class="main-content"></div>`;
  // Requests starts hidden and the app shows it once there is someone to ask
  document
    .querySelectorAll<HTMLElement>('.nav-button:not(.nav-hub)')
    .forEach((el) => (el.style.display = ''));
});
afterEach(() => {
  for (const [type, fn, options] of listeners) {
    window.removeEventListener(type, fn, options as boolean);
  }
  listeners = [];
  document.body.innerHTML = '';
  delete document.body.dataset.side;
});

describe('the sidebar', () => {
  it('shows a hub in place of the pages it stands for, on every side', () => {
    boot();
    for (const nav of ['.sidebar-nav:not(.video-nav):not(.games-nav)', '.video-nav', '.games-nav'])
      for (const name of ['wanted', 'downloads', 'maintenance']) {
        const el = hub(name, nav);
        expect(el.style.display, `${nav} ${name}`).toBe('');
        const ids = el.dataset.hubPages!.split(' ');
        const members = [...el.closest('.sidebar-nav')!.querySelectorAll('.nav-in-hub')].map(
          (m) =>
            m.getAttribute('data-page') ??
            m.getAttribute('data-video-page') ??
            m.getAttribute('data-games-page'),
        );
        expect(ids.length).toBeGreaterThan(1);
        for (const id of ids) expect(members, `${nav} ${id}`).toContain(id);
      }
  });

  it('a page left alone shows as itself', async () => {
    page('import').style.display = 'none';
    boot();
    expect(hub('downloads').style.display).toBe('none');
    expect(page('active-downloads').classList.contains('nav-in-hub')).toBe(false);
    // and it folds again when the profile gets the page back
    page('import').style.display = '';
    await settle();
    expect(hub('downloads').style.display).toBe('');
    expect(page('active-downloads').classList.contains('nav-in-hub')).toBe(true);
  });

  it('counts a part switched off in Customize as gone', async () => {
    boot();
    page('automations').classList.add('nav-feature-hidden');
    page('tools').classList.add('nav-feature-hidden');
    await settle();
    expect(hub('maintenance').style.display).toBe('none');
    expect(page('issues').classList.contains('nav-in-hub')).toBe(false);
  });

  it('leads to the first page the profile may open', () => {
    page('wishlist').style.display = 'none';
    boot();
    expect(hub('wanted').getAttribute('href')).toBe('/watchlist');
  });

  it('lights up with any of its pages', async () => {
    boot();
    expect(hub('wanted').classList.contains('active')).toBe(false);
    page('requests').classList.add('active');
    await settle();
    expect(hub('wanted').classList.contains('active')).toBe(true);
    page('requests').classList.remove('active');
    await settle();
    expect(hub('wanted').classList.contains('active')).toBe(false);
  });

  it('shows one count: what waits on you before what is only there', async () => {
    boot();
    const count = () => hub('wanted').querySelector('[data-hub-badge]')?.textContent;
    const set = (id: string, text: string, urgent: boolean) => {
      const el = page(id).querySelector('.dl-nav-badge')!;
      el.textContent = text;
      el.classList.remove('hidden');
      el.classList.toggle('dl-nav-badge--attention', urgent);
    };
    expect(count()).toBeUndefined();
    set('wishlist', '12', false);
    await settle();
    expect(count()).toBe('12');
    set('requests', '3', true);
    await settle();
    expect(count()).toBe('3');
  });

  it('opens a page through its own nav button', () => {
    boot();
    const opened = vi.fn((e: Event) => e.preventDefault());
    page('wishlist').addEventListener('click', opened);
    const click = new MouseEvent('click', { bubbles: true, cancelable: true });
    hub('wanted').querySelector('.nav-text')!.dispatchEvent(click);
    expect(opened).toHaveBeenCalledTimes(1);
    expect(click.defaultPrevented).toBe(true);
  });

  it('leaves a ctrl-click to the browser', () => {
    boot();
    const opened = vi.fn();
    page('wishlist').addEventListener('click', opened);
    const stop = (e: Event) => e.preventDefault();
    document.addEventListener('click', stop);
    hub('wanted').dispatchEvent(
      new MouseEvent('click', { bubbles: true, cancelable: true, ctrlKey: true }),
    );
    document.removeEventListener('click', stop);
    expect(opened).not.toHaveBeenCalled();
  });
});

describe('a page that counts anime apart', () => {
  const wanted = () => hub('wanted', '.video-nav').querySelector<HTMLElement>('[data-hub-badge]');
  const set = (which: string, text: string, urgent = false) => {
    const el = document.querySelector<HTMLElement>(`.video-nav [data-video-${which}-badge]`)!;
    el.textContent = text;
    el.classList.toggle('hidden', !text);
    el.classList.toggle('dl-nav-badge--attention', urgent);
  };
  const counts = () =>
    tabs().map((a) => [...a.querySelectorAll('span')].map((el) => el.textContent));
  beforeEach(async () => {
    document.body.dataset.side = 'video';
    document
      .querySelector('.video-nav [data-video-page="video-wishlist"]')!
      .classList.add('active');
    boot();
    await settle();
  });

  it('shows both on its tab, and the two as one on the hub', async () => {
    set('wishlist', '13');
    set('wishlist-anime', '5');
    set('watchlist', '46');
    set('watchlist-anime', '5');
    await settle();
    expect(counts()).toEqual([['13', '5'], ['46', '5'], []]);
    expect(tabs()[0].querySelectorAll('.nav-hub-count--anime')).toHaveLength(1);
    expect(wanted()!.textContent).toBe('18');
    expect(wanted()!.title).toBe('18, 5 of them anime');
  });

  it('shows anime when there is nothing else, and keeps it last', async () => {
    set('wishlist-anime', '5');
    await settle();
    expect(counts()[0]).toEqual(['5']);
    expect(wanted()!.textContent).toBe('5');
    set('wishlist', '13');
    await settle();
    expect(counts()[0]).toEqual(['13', '5']);
  });

  it('an anime ask waiting on you comes before what is only there', async () => {
    set('wishlist', '13');
    set('requests-anime', '1', true);
    await settle();
    expect(wanted()!.textContent).toBe('1');
    expect(wanted()!.classList.contains('dl-nav-badge--attention')).toBe(true);
    expect(tabs()[2].querySelector('.nav-hub-count--anime')!.className).toContain(
      'nav-hub-count--attention',
    );
  });

  it('adds up counts the sidebar has shortened or grouped', async () => {
    set('wishlist', '120k');
    document.querySelector<HTMLElement>('.video-nav [data-video-wishlist-badge]')!.title =
      '120,400';
    set('wishlist-anime', '1,700');
    await settle();
    expect(wanted()!.textContent).toBe('122k');
    expect(wanted()!.title).toBe('122,100, 1,700 of them anime');
  });
});

describe("the page's tabs", () => {
  it('are only there on a page of a hub', async () => {
    boot();
    expect(bar()).toBeNull();
    page('watchlist').classList.add('active');
    await settle();
    expect(bar()!.hidden).toBe(false);
    expect(bar()!.getAttribute('aria-label')).toBe('Wanted');
    expect(tabs().map((a) => [a.textContent, a.getAttribute('href')])).toEqual([
      ['Wishlist', '/wishlist'],
      ['Watchlist', '/watchlist'],
      ['Requests', '/requests'],
    ]);
    expect(tabs().map((a) => a.getAttribute('aria-current'))).toEqual([null, 'page', null]);
    page('watchlist').classList.remove('active');
    page('library').classList.add('active');
    await settle();
    expect(bar()!.hidden).toBe(true);
  });

  it('leave out a page the profile may not open', async () => {
    boot();
    page('requests').style.display = 'none';
    page('watchlist').classList.add('active');
    await settle();
    expect(tabs().map((a) => a.textContent)).toEqual(['Wishlist', 'Watchlist']);
  });

  it('keep the same links while counts change, so focus stays put', async () => {
    boot();
    page('wishlist').classList.add('active');
    await settle();
    const first = tabs()[0];
    first.focus();
    const badge = page('requests').querySelector('.dl-nav-badge')!;
    badge.classList.remove('hidden');
    badge.textContent = '4';
    await settle();
    expect(document.activeElement).toBe(first);
    expect(tabs()[2].textContent).toBe('Requests4');
  });

  it('follow the side on screen', async () => {
    boot();
    page('watchlist').classList.add('active');
    document.querySelector('.video-nav [data-video-page="video-tools"]')!.classList.add('active');
    document.body.dataset.side = 'video';
    await settle();
    expect(bar()!.getAttribute('aria-label')).toBe('Maintenance');
    expect(tabs()[0].getAttribute('href')).toBe('/video-tools');
  });

  it('open a page through its nav button', async () => {
    boot();
    page('tools').classList.add('active');
    await settle();
    const opened = vi.fn((e: Event) => e.preventDefault());
    page('issues').addEventListener('click', opened);
    tabs()
      .find((a) => a.textContent === 'Issues')!
      .click();
    expect(opened).toHaveBeenCalledTimes(1);
  });
});
