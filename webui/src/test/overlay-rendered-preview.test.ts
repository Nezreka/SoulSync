/**
 * #2494 + #2490 in the Overlay Studio editor: the rendered preview hides what
 * apply skips (a layer whose rule doesn't match, a badge with nothing to show),
 * the ghosted editing view stays the default, and a status rule matches the
 * provider's word whichever spelling either side uses. Real functions lifted
 * out of video-overlay-editor.js.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it } from 'vitest';

import { extractFunction } from './vanilla-extract';

const JS = readFileSync(
  resolve(process.cwd(), 'static/video/video-overlay-editor.js'),
  'utf8',
).replace(/\r\n/g, '\n');

type Layer = Record<string, unknown>;
type Api = {
  whenPasses: (l: Layer, sample: Record<string, unknown>) => boolean;
  markConditional: (node: Element, l: Layer) => void;
  setSample: (s: Record<string, unknown>) => void;
  setLayers: (l: Layer[]) => void;
};

function load(): Api {
  // the status formatter as the editor has it; two plain badge fields beside it
  const statusLine = /status: \{ label: 'Status'[\s\S]*?return up\(v\); \} \},/.exec(JS);
  if (!statusLine) throw new Error('status field not found');
  const body = [
    'var up = function (v) { return String(v).toUpperCase(); };',
    'var FIELDS = {',
    statusLine[0],
    "rt: { fmt: function (v) { return v == null ? null : v + '%'; } },",
    "imdb: { fmt: function (v) { return v == null ? null : 'IMDb ' + v; } },",
    '};',
    "var RATING_LOGO_PROVIDERS = ['rt', 'rt_critic', 'rt_audience', 'imdb', 'tmdb', 'metacritic', 'trakt', 'tvmaze', 'anilist'];",
    "function ratingProviderInfo() { return { defFmt: 'decimal', scale: 10 }; }",
    'var overlay = null;',
    'var ed = { sample: {}, layers: [] };',
    "var RENDERED_KEY = 'voe:rendered-preview';",
    ...[
      'templateNamesAiring',
      'whenPasses',
      'markConditional',
      'formatRatingBadgeScore',
      'ratingBadgeProvider',
      'ratingBadgeRaw',
      'layerEmpty',
      'renderedPreview',
    ].map((n) => extractFunction(n, JS)),
    'return { whenPasses: whenPasses, markConditional: markConditional, setSample: function (s) { ed.sample = s; }, setLayers: function (l) { ed.layers = l; } };',
  ].join('\n');
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(body)() as Api;
}

const returning: Layer = { type: 'text', when: { field: 'status', op: 'eq', value: 'returning' } };
const ended: Layer = { type: 'text', when: { field: 'status', op: 'eq', value: 'ended' } };
const rt: Layer = { type: 'text', binding: { field: 'rt' } };
const row: Layer = { type: 'row', fields: ['rt', 'imdb'] };

describe('rendered preview (#2494)', () => {
  let api: Api;
  beforeEach(() => {
    localStorage.clear();
    api = load();
  });

  const classes = (l: Layer) => {
    const node = document.createElement('div');
    api.markConditional(node, l);
    return [...node.classList].sort();
  };

  it('ghosts a non-matching layer while editing, and hides nothing else', () => {
    api.setSample({ status: 'Returning Series', rt: null });
    expect(classes(ended)).toEqual(['voe-layer--cond']);
    expect(classes(returning)).toEqual([]);
    expect(classes(rt)).toEqual([]);
  });

  it('hides what apply skips once rendered preview is on, and only that', () => {
    localStorage.setItem('voe:rendered-preview', '1');
    api.setSample({ status: 'Returning Series', rt: null, imdb: 7.9 });
    expect(classes(ended)).toEqual(['voe-layer--off']);
    expect(classes(returning)).toEqual([]);
    // no rotten tomatoes score for this title: no badge, as on the server
    expect(classes(rt)).toEqual(['voe-layer--off']);
    // a row shows while any of its fields has a value
    expect(classes(row)).toEqual([]);
    api.setSample({ status: 'Ended', rt: null, imdb: null });
    expect(classes(row)).toEqual(['voe-layer--off']);
    expect(classes(returning)).toEqual(['voe-layer--off']);
    expect(classes(ended)).toEqual([]);
  });
});

describe('rendered preview mirrors the compositor for rating and logo badges', () => {
  let api: Api;
  beforeEach(() => {
    localStorage.setItem('voe:rendered-preview', '1');
    api = load();
  });
  const off = (l: Layer) => {
    const node = document.createElement('div');
    api.markConditional(node, l);
    return node.classList.contains('voe-layer--off');
  };

  it('hides a rating badge with no score, reading rt under either name', () => {
    const rtBadge = { type: 'rating_badge', provider: 'rt' };
    api.setSample({ rt: null, rt_critic: null });
    expect(off(rtBadge)).toBe(true);
    api.setSample({ rt: null, rt_critic: 91 });
    expect(off(rtBadge)).toBe(false);
    api.setSample({ rt: 88 });
    expect(off({ type: 'rating_badge', provider: 'rt_critic' })).toBe(false);
    // a badge keyed by field when it has no provider
    api.setSample({ imdb: null, tmdb: 7.1 });
    expect(off({ type: 'rating_badge', field: 'tmdb' })).toBe(false);
    expect(off({ type: 'rating_badge' })).toBe(true);
  });

  it('hides a rating badge whose score the compositor would not draw, or with no logo', () => {
    for (const imdb of [0, -1, 'N/A']) {
      api.setSample({ imdb });
      expect(off({ type: 'rating_badge', provider: 'imdb' })).toBe(true);
    }
    api.setSample({ imdb: 7.9, letterboxd: 4.1 });
    expect(off({ type: 'rating_badge', provider: 'imdb' })).toBe(false);
    expect(off({ type: 'rating_badge', provider: 'letterboxd' })).toBe(true);
  });

  it('hides stars with no rating and a logo badge with no value', () => {
    api.setSample({ imdb: null, rt: 'x' });
    expect(off({ type: 'rating', field: 'imdb' })).toBe(true);
    expect(off({ type: 'rating', field: 'rt' })).toBe(true);
    api.setSample({ imdb: 8.1, status: null });
    expect(off({ type: 'rating', field: 'imdb' })).toBe(false);
    expect(off({ type: 'logobadge', field: 'status' })).toBe(true);
    api.setSample({ status: 'Ended' });
    expect(off({ type: 'logobadge', field: 'status' })).toBe(false);
  });
});

describe('a status rule in the editor (#2490)', () => {
  const api = load();
  it.each(['Returning Series', 'continuing', 'Returning'])('reads %s as returning', (stored) => {
    expect(api.whenPasses(returning, { status: stored })).toBe(true);
    expect(api.whenPasses(ended, { status: stored })).toBe(false);
    expect(
      api.whenPasses(
        { when: { field: 'status', op: 'eq', value: 'Returning Series' } },
        { status: stored },
      ),
    ).toBe(true);
  });

  it('#2493: a template from before airing keeps its returning banner on an airing show', () => {
    const api2 = load();
    api2.setLayers([returning]);
    expect(api2.whenPasses(returning, { status: 'Airing' })).toBe(true);
    const airing = { when: { field: 'status', op: 'eq', value: 'airing' } };
    api2.setLayers([returning, airing]);
    expect(api2.whenPasses(returning, { status: 'Airing' })).toBe(false);
  });

  it('contains reads the provider word and ours', () => {
    const series = { when: { field: 'status', op: 'contains', value: 'series' } };
    expect(api.whenPasses(series, { status: 'Returning', status_raw: 'Returning Series' })).toBe(
      true,
    );
    expect(
      api.whenPasses(
        { when: { field: 'status', op: 'contains', value: 'return' } },
        { status: 'Returning' },
      ),
    ).toBe(true);
  });

  it('knows airing', () => {
    const airing = { when: { field: 'status', op: 'eq', value: 'airing' } };
    api.setLayers([airing]);
    expect(api.whenPasses(airing, { status: 'Airing' })).toBe(true);
    expect(api.whenPasses(airing, { status: 'Returning' })).toBe(false);
  });
});
