import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * The video watchlist page (static/video/video-watchlist.js, run for real in
 * jsdom over its own markup from index.html). While an anime library is
 * usable the counts carry `anime` and Anime is a tab of its own beside Shows:
 * it lists kind=anime, keeps the show chips, the Most missing sort and the
 * sub-line, and its cards are shows. With no anime library the tab stays
 * hidden and the page asks for shows as it always did.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/video/video-watchlist.js'), 'utf8');
const HTML = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8');
const PAGE = HTML.slice(
  HTML.indexOf('<section class="video-subpage" data-video-subpage="video-watchlist"'),
);
const MARKUP = PAGE.slice(0, PAGE.indexOf('</section>') + '</section>'.length);

type Win = Window & Record<string, unknown>;
const win = window as unknown as Win;
let asked: URLSearchParams[];
let counts: Record<string, number>;

function json(data: unknown) {
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(data) } as Response);
}

const ITEMS: Record<string, unknown[]> = {
  show: [
    { kind: 'show', tmdb_id: 95396, title: 'Severance', library_id: 3, status: 'Returning Series' },
  ],
  anime: [
    { kind: 'show', tmdb_id: 209867, title: 'Frieren', library_id: 1, status: 'Returning Series' },
  ],
};

beforeEach(() => {
  document.body.innerHTML = MARKUP.replace(' hidden>', '>');
  asked = [];
  counts = { show: 1, person: 0, studio: 0, total: 1 };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url.startsWith('/api/video/watchlist?')) {
        const params = new URLSearchParams(url.split('?')[1]);
        asked.push(params);
        const items = ITEMS[params.get('kind') || ''] || [];
        return json({
          success: true,
          counts,
          items,
          facets: {
            all: items.length,
            missing: 0,
            complete: items.length,
            unowned: 0,
            missing_episodes: 0,
          },
          pagination: { page: 1, total_pages: 1, total_count: items.length },
        });
      }
      if (url === '/api/video/watchlist/counts') return json({ success: true, ...counts });
      if (url === '/api/video/youtube/channels') return json({ channels: [] });
      return json(null);
    }),
  );
  win.VideoWatchlist = {
    _watched: { show: {}, person: {}, studio: {} },
    btn: () => '',
    hydrate: vi.fn(),
  };
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(JS)();
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete win.VideoWatchlist;
});

const animeTab = () => document.querySelector('[data-vwlp-tab="anime"]') as HTMLButtonElement;
const lastKind = () => asked[asked.length - 1]?.get('kind');
const show = async () => {
  document.dispatchEvent(
    new CustomEvent('soulsync:video-page-shown', { detail: 'video-watchlist' }),
  );
  await vi.waitFor(() => expect(asked.length).toBeGreaterThan(0));
  await vi.waitFor(() => expect(document.querySelector('.vwlp-card')).not.toBeNull());
};

describe('with an anime library', () => {
  beforeEach(() => {
    counts = { show: 1, anime: 1, person: 0, studio: 0, total: 2 };
  });

  it('shows the Anime tab with its count, right after Shows', async () => {
    await show();
    expect(animeTab().hidden).toBe(false);
    expect(document.querySelector('[data-vwlp-count-anime]')?.textContent).toBe('1');
    const order = [...document.querySelectorAll('[data-vwlp-tab]')].map((b) =>
      b.getAttribute('data-vwlp-tab'),
    );
    expect(order.slice(0, 2)).toEqual(['show', 'anime']);
  });

  it('lists kind=anime with the show chips, the sort and an anime sub-line', async () => {
    await show();
    animeTab().click();
    await vi.waitFor(() => expect(lastKind()).toBe('anime'));
    await vi.waitFor(() =>
      expect(document.querySelector('.vwlp-card-title')?.textContent).toBe('Frieren'),
    );
    expect((document.querySelector('[data-vwlp-chips]') as HTMLElement).hidden).toBe(false);
    expect((document.querySelector('[data-vwlp-sort-shows]') as HTMLOptionElement).disabled).toBe(
      false,
    );
    expect(document.querySelector('[data-vwlp-sub]')?.textContent).toBe(
      '1 anime show · nothing aired is missing',
    );
    (document.querySelector('[data-vwlp-filter="unowned"]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(asked[asked.length - 1].get('filter')).toBe('unowned'));
    expect(lastKind()).toBe('anime');
  });

  it('opens an anime card as a show and seeds the show eye', async () => {
    await show();
    animeTab().click();
    await vi.waitFor(() =>
      expect(document.querySelector('.vwlp-card-title')?.textContent).toBe('Frieren'),
    );
    const card = document.querySelector('.vwlp-card') as HTMLAnchorElement;
    expect(card.getAttribute('data-vwlp-open')).toBe('show');
    expect(card.getAttribute('href')).toBe('/video-detail/library/show/1');
    expect(
      (win.VideoWatchlist as { _watched: { show: Record<number, boolean> } })._watched.show[209867],
    ).toBe(true);
  });
});

describe('with no anime library', () => {
  it('keeps the Anime tab hidden and asks for shows', async () => {
    await show();
    expect(animeTab().hidden).toBe(true);
    expect(lastKind()).toBe('show');
    animeTab().click();
    await vi.waitFor(() => expect(asked.length).toBeGreaterThan(1));
    expect(lastKind()).toBe('show');
  });
});
