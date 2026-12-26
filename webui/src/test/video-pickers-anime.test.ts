import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * The library pickers that search movies and shows by name. While an anime
 * library is usable, plain kind=shows leaves anime out and kind=anime lists
 * it, so a picker that only asked for movies and shows would lose every
 * anime title. Each one asks for anime as a third pass; the rows are still
 * shows. With no anime library the anime pass comes back empty.
 */

const POSTERS = readFileSync(resolve(process.cwd(), 'static/video/video-poster-modal.js'), 'utf8');
const OVERLAYS = readFileSync(
  resolve(process.cwd(), 'static/video/video-overlay-editor.js'),
  'utf8',
);

type Win = Window & Record<string, unknown>;
const win = window as unknown as Win;
let asked: string[];
let library: Record<string, Array<Record<string, unknown>>>;

function json(data: unknown) {
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(data) } as Response);
}

beforeEach(() => {
  document.body.innerHTML = '';
  asked = [];
  library = {
    movies: [{ id: 1, tmdb_id: 603, title: 'The Matrix', year: 1999, has_poster: 1 }],
    shows: [{ id: 2, tmdb_id: 95396, title: 'Severance', year: 2022, has_poster: 1 }],
    anime: [{ id: 3, tmdb_id: 209867, title: 'Frieren', year: 2023, has_poster: 1 }],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      const m = /^\/api\/video\/library\?kind=(\w+)&/.exec(url);
      if (m) {
        asked.push(m[1]);
        return json({ items: library[m[1]] || [] });
      }
      return json(null);
    }),
  );
  vi.stubGlobal('requestAnimationFrame', (cb: () => void) => setTimeout(cb, 0));
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(POSTERS)();
});

afterEach(() => {
  (win.VideoPoster as { close: () => void } | undefined)?.close();
  vi.unstubAllGlobals();
  delete win.VideoPoster;
});

async function search(q: string) {
  (win.VideoPoster as { openSearch: () => void }).openSearch();
  const input = document.querySelector('[data-vpm-search]') as HTMLInputElement;
  input.value = q;
  input.dispatchEvent(new Event('input'));
  await vi.waitFor(() => expect(document.querySelectorAll('[data-vpm-result]').length).toBe(3));
  return [...document.querySelectorAll('[data-vpm-result]')].map(
    (el) => JSON.parse(el.getAttribute('data-vpm-result') || '{}') as Record<string, unknown>,
  );
}

describe('the poster manager', () => {
  it('searches anime beside movies and shows', async () => {
    const rows = await search('re');
    expect(asked.sort()).toEqual(['anime', 'movies', 'shows']);
    expect(rows.map((r) => r.title)).toEqual(['Frieren', 'Severance', 'The Matrix']);
  });

  it('keeps an anime title a show, tagged Anime', async () => {
    await search('re');
    const frieren = [...document.querySelectorAll('[data-vpm-result]')].find((el) =>
      el.textContent?.includes('Frieren'),
    ) as HTMLElement;
    expect(JSON.parse(frieren.getAttribute('data-vpm-result') || '{}')).toMatchObject({
      kind: 'show',
      id: 3,
      tmdbId: 209867,
      anime: true,
    });
    expect(frieren.querySelector('.vpm-tag')?.textContent).toBe('Anime');
  });
});

describe('the overlay studio preview search', () => {
  it('asks for anime as a third pass and lists it as shows', () => {
    const search = OVERLAYS.slice(
      OVERLAYS.indexOf('function previewSearch('),
      OVERLAYS.indexOf('function loadRandomPreview('),
    );
    expect(search).toContain("Promise.all([one('movies'), one('shows'), one('anime')])");
    // still a show underneath, labelled anime
    expect(search).toContain("rows.push({ kind: 'show', anime: true,");
  });
});
