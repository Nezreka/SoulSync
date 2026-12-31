import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';

import { extractFunction, extractVar } from './vanilla-extract';

/**
 * Anime apart in video Search and Discover. The server marks each show row
 * `anime` while an anime library is usable (and leaves the key off when it
 * isn't). Search puts those shows in an Anime group right after TV Shows,
 * a group with no skeleton so an install without anime never sees it; their
 * cards, Discover's cards, hero and trailer strip say Anime instead of TV;
 * Discover's Top 10 today gets an Anime row after TV Shows; Overlay Studio's
 * sample-poster search labels anime 'Anime'. These run the REAL functions.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8');
const SEARCH = read('static/video/video-search.js');
const DISCOVER = read('static/video/video-discover.js');
const OVERLAY = read('static/video/video-overlay-editor.js');

afterEach(() => {
  document.body.innerHTML = '';
});

const esc = (s: unknown) => (typeof s === 'string' || typeof s === 'number' ? String(s) : '');
const $ = (s: string, r?: ParentNode) => (r || document).querySelector(s);

type Row = { kind: string; tmdb_id: number; title: string; anime?: boolean; year?: string };

function searchHarness() {
  document.body.innerHTML = '<div data-video-search-results></div>';
  const fns = ['slotHTML', 'fillGroup', 'fillMulti', 'titleCard']
    .map((n) => extractFunction(n, SEARCH))
    .join('\n');
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(
    '$',
    'esc',
    'checkEmpty',
    'personCard',
    'statusAttrs',
    `${extractVar('_ORDER', SEARCH)}
     var _META = {}; _ORDER.forEach(function (g) { _META[g.kind] = g; });
     ${fns}
     return { fillMulti: fillMulti, order: _ORDER, skel: function (doYt) {
       return _ORDER.filter(function (g) { return g.kind !== 'anime' && (g.kind !== 'youtube' || doYt); })
         .map(function (g) { return slotHTML(g, '<i class="skel"></i>', null, true); }).join('');
     } };`,
  )(
    $,
    esc,
    () => {},
    (it: Row) => `<a>${it.title}</a>`,
    () => '',
  ) as {
    fillMulti: (r: Row[]) => void;
    order: { kind: string; label: string }[];
    skel: (doYt: boolean) => string;
  };
}

const groups = () =>
  [...document.querySelectorAll('[data-group]')].map((g) => g.getAttribute('data-group'));
const names = (kind: string) =>
  [...document.querySelectorAll(`[data-group="${kind}"] .vsr-name`)].map((n) => n.textContent);

const ROWS: Row[] = [
  { kind: 'movie', tmdb_id: 1, title: 'Chainsaw Man - The Movie: Reze Arc', year: '2025' },
  { kind: 'show', tmdb_id: 2, title: 'Chainsaw Man', anime: true, year: '2022' },
  { kind: 'show', tmdb_id: 3, title: 'Leatherface', anime: false, year: '1990' },
  { kind: 'person', tmdb_id: 4, title: 'Kikunosuke Toya' },
];

describe('search', () => {
  it('puts anime in its own group right after TV Shows', () => {
    const h = searchHarness();
    expect(h.order.map((g) => g.kind).slice(0, 3)).toEqual(['movie', 'show', 'anime']);
    document.querySelector('[data-video-search-results]')!.innerHTML = h.skel(true);
    expect(groups()).not.toContain('anime'); // no skeleton for it
    h.fillMulti(ROWS);
    expect(groups().slice(0, 3)).toEqual(['movie', 'show', 'anime']);
    expect(names('show')).toEqual(['Leatherface']);
    expect(names('anime')).toEqual(['Chainsaw Man']);
    const sub = document.querySelector('[data-group="anime"] .vsr-sub')!.textContent;
    expect(sub).toBe('2022 · Anime');
    // the card still opens a show
    expect(document.querySelector('[data-group="anime"] a')!.getAttribute('data-vsr-open')).toBe(
      'show',
    );
  });

  it('with no anime library (no marks) nothing changes', () => {
    const h = searchHarness();
    document.querySelector('[data-video-search-results]')!.innerHTML = h.skel(false);
    h.fillMulti(ROWS.map(({ anime: _a, ...r }) => r));
    expect(groups()).not.toContain('anime');
    expect(names('show')).toEqual(['Chainsaw Man', 'Leatherface']);
    expect(document.querySelector('[data-group="show"] .vsr-sub')!.textContent).toBe('2022 · TV');
  });
});

describe('discover', () => {
  it('says Anime on an anime card and TV on the rest', () => {
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    const kindWord = new Function(
      `${extractFunction('kindWord', DISCOVER)}; return kindWord;`,
    )() as (it: Partial<Row>) => string;
    expect(kindWord({ kind: 'show', anime: true })).toBe('Anime');
    expect(kindWord({ kind: 'show', anime: false })).toBe('TV');
    expect(kindWord({ kind: 'show' })).toBe('TV');
    expect(kindWord({ kind: 'movie', anime: true })).toBe('Movie');
    // the card, the trailer strip and the hero all ask the same question
    expect(extractFunction('card', DISCOVER)).toContain('kindWord(it)');
    expect(DISCOVER).toContain('\'<span class="vdsc-trailer-meta">\' + kindWord(it)');
    expect(extractFunction('paintHeroBody', DISCOVER)).toContain("it.anime ? 'Anime series'");
  });

  it("Top 10 today has an Anime row after TV Shows, from the server's anime list", () => {
    expect(extractVar('TOP10_ANIME', DISCOVER)).toContain("q: 'key=trending_anime_today&lang=any'");
    expect(extractVar('TOP10_ANIME', DISCOVER)).toContain('ranked: true');
    expect(extractFunction('buildSections', DISCOVER)).toContain(
      'rails: [TOP10_MOVIES, TOP10_TV, TOP10_ANIME]',
    );
  });
});

describe('overlay studio', () => {
  it('labels an anime sample title Anime', () => {
    document.body.innerHTML = '<div data-box></div>';
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    const render = new Function(
      'esc',
      '_kindLabel',
      'setPreviewTitle',
      `${extractFunction('renderPreviewResults', OVERLAY)}; return renderPreviewResults;`,
    )(
      esc,
      (k: string) => (k === 'movie' ? 'Movie' : 'TV'),
      () => {},
    ) as (box: Element, rows: object[]) => void;
    render($('[data-box]')!, [
      { kind: 'movie', id: 1, title: 'Reze Arc', year: '2025' },
      { kind: 'show', anime: true, id: 2, title: 'Chainsaw Man', year: '2022' },
      { kind: 'show', id: 3, title: 'Severance', year: '2022' },
    ]);
    const meta = [...document.querySelectorAll('.voe-pop-result-m')].map((m) => m.textContent);
    expect(meta).toEqual(['Movie · 2025', 'Anime · 2022', 'TV · 2022']);
    expect(extractFunction('previewSearch', OVERLAY)).toContain("kind: 'show', anime: true");
  });
});
