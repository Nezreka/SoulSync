import { describe, expect, it } from 'vitest';

import {
  NO_FILTERS,
  type ServerCollection,
  activeFilters,
  change,
  click,
  visibleRows,
  whatKinds,
} from './server-list';

const c = (id: string, over: Partial<ServerCollection> = {}): ServerCollection => ({
  server_id: id,
  name: id,
  count: 2,
  media_type: 'movie',
  ...over,
});
const ids = (rows: ServerCollection[]) => rows.map((r) => r.server_id).join('');
const BY_NAME = { key: 'name', desc: false } as const;

const all = [
  c('a'),
  c('b', { smart: true }),
  c('c', { kometa: true }),
  c('d', { managed: true, kometa: true }),
  c('e', { count: 1 }),
  c('f', { media_type: 'show', count: 9 }),
  c('g', { count: 0 }),
];

describe('filters', () => {
  it("combine: the issue's own example, plex's regular movie collections with two or more", () => {
    const f = {
      ...NO_FILTERS,
      media: 'movie',
      kind: 'regular',
      source: 'unmanaged',
      min: 2,
    } as const;
    expect(ids(visibleRows(all, f, BY_NAME))).toBe('a');
    expect(activeFilters(f)).toBe(4);
  });
  it("call one SoulSync's before Kometa's, and search titles whatever the case", () => {
    expect(ids(visibleRows(all, { ...NO_FILTERS, source: 'kometa' }, BY_NAME))).toBe('c');
    expect(ids(visibleRows(all, { ...NO_FILTERS, q: ' A ' }, BY_NAME))).toBe('a');
  });
  it('count both ends of a range, zero included', () => {
    expect(ids(visibleRows(all, { ...NO_FILTERS, max: 0 }, BY_NAME))).toBe('g');
    expect(ids(visibleRows(all, { ...NO_FILTERS, min: 1, max: 1 }, BY_NAME))).toBe('e');
    expect(activeFilters({ ...NO_FILTERS, min: 0 })).toBe(1);
  });
});

it('sorts numbers as numbers, and ties by title whichever way it runs', () => {
  const rows = [
    c('1', { name: 'Saw 10' }),
    c('2', { name: 'Saw 9' }),
    c('3', { name: 'Alien', count: 5 }),
  ];
  expect(ids(visibleRows(rows, NO_FILTERS, BY_NAME))).toBe('321');
  expect(ids(visibleRows(rows, NO_FILTERS, { key: 'count', desc: false }))).toBe('213');
  expect(ids(visibleRows(rows, NO_FILTERS, { key: 'count', desc: true }))).toBe('321');
});

describe('clicking', () => {
  const shown = ['a', 'b', 'c', 'd', 'e'];
  const s = (x: Set<string>) => [...x].sort().join('');
  it('takes the range between, in either direction, in the order on screen', () => {
    expect(s(click(new Set('b'), shown, 'd', 'b', true))).toBe('bcd');
    expect(s(click(new Set('d'), shown, 'b', 'd', true))).toBe('bcd');
    expect(s(click(new Set('c'), ['c', 'a', 'e'], 'e', 'c', true))).toBe('ace');
  });
  it('clears a range from a row that was selected', () => {
    expect(s(click(new Set('abcde'), shown, 'd', 'b', true))).toBe('ae');
  });
  it('never touches a hidden row, and is a plain click once the anchor is hidden', () => {
    expect(s(click(new Set('z'), ['a', 'c'], 'c', 'a', true))).toBe('acz');
    expect(s(click(new Set('z'), ['a', 'b', 'c'], 'c', 'z', true))).toBe('cz');
    expect(s(click(new Set('a'), shown, 'e', 'a', false))).toBe('ae');
  });
  it('selecting many keeps what was selected', () => {
    expect(s(change(new Set('z'), ['a', 'b'], true))).toBe('abz');
  });
});

it('says what is about to be deleted', () => {
  expect(whatKinds([c('a'), c('b', { media_type: 'show' })])).toBe(
    '1 movie collection and 1 show collection',
  );
  expect(whatKinds([c('a', { media_type: null }), c('b', { media_type: null })])).toBe(
    '2 collections',
  );
});
