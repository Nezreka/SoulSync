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
    'var overlay = null;',
    'var ed = { sample: {}, layers: [] };',
    "var RENDERED_KEY = 'voe:rendered-preview';",
    ...['whenPasses', 'markConditional', 'layerEmpty', 'renderedPreview'].map((n) =>
      extractFunction(n, JS),
    ),
    'return { whenPasses: whenPasses, markConditional: markConditional, setSample: function (s) { ed.sample = s; } };',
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

  it('knows airing', () => {
    const airing = { when: { field: 'status', op: 'eq', value: 'airing' } };
    expect(api.whenPasses(airing, { status: 'Airing' })).toBe(true);
    expect(api.whenPasses(airing, { status: 'Returning' })).toBe(false);
  });
});
