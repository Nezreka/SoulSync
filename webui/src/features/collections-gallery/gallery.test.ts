import { expect, it } from 'vitest';

import {
  type Collection,
  type Shelf,
  ago,
  find,
  groupNames,
  grouped,
  sorted,
  upTo,
} from './gallery';

const SHELVES: Shelf[] = [
  { id: 'charts', title: 'Charts' },
  { id: 'studios', title: 'Studios' },
  { id: 'other', title: 'Everything else' },
];
let id = 0;
const col = (name: string, shelf: string, more: Partial<Collection> = {}): Collection => ({
  id: ++id,
  name,
  kind: 'smart',
  media_type: 'movie',
  enabled: 1,
  auto_shelf: shelf.toLowerCase(),
  shelf_title: shelf,
  ...more,
});
const names = (rows: readonly Collection[]) => rows.map((c) => c.name).join(' ');

const all = [
  col('Pixar', 'Studios', { server_place: 9, server_heading: 'Studio Collections' }),
  col('Top 250', 'Charts', { server_place: 2, server_heading: 'Charts', pinned: 1 }),
  col('A24', 'Studios', {
    server_place: 7,
    server_heading: 'Studio Collections',
    member_count: 40,
  }),
  col('Date night', 'Friday', { shelf: 'Friday' }),
  col('Alien', 'Everything else', { server_place: 0, server_section: '4K Movies' }),
  col('HBO', 'studios', { shelf: 'studios', media_type: 'show', wishlist_missing: 1 }),
];

it('finds by name, by group and by kind', () => {
  expect(names(find(all, 'all', ' stud'))).toBe('Pixar A24 HBO');
  expect(names(find(all, 'show', ''))).toBe('HBO');
  expect(names(find(all, 'movie', 'a2'))).toBe('A24');
});

it('sorts each way, and what is not on the server goes last there', () => {
  expect(names(sorted(all, 'smart'))).toBe('Top 250 HBO Pixar A24 Date night Alien');
  expect(names(sorted(all, 'name'))).toBe('A24 Alien Date night HBO Pixar Top 250');
  expect(names(sorted(all, 'server'))).toBe('Alien Top 250 A24 Pixar Date night HBO');
  expect(names(sorted(all, 'items')).split(' ')[0]).toBe('A24');
});

it('puts your own groups first, then the rest as they come, whatever the case', () => {
  const g = grouped(sorted(all, 'name'), 'shelf', SHELVES);
  expect(g.map((x) => [x.title, names(x.rows)])).toEqual([
    ['Friday', 'Date night'],
    ['Charts', 'Top 250'],
    ['Studios', 'A24 HBO Pixar'],
    ['Everything else', 'Alien'],
  ]);
});

it('stands as the server does under its headings', () => {
  const g = grouped(sorted(all, 'server'), 'heading', SHELVES);
  expect(g.map((x) => [x.title, names(x.rows)])).toEqual([
    ['Charts', 'Top 250'],
    ['Studio Collections', 'A24 Pixar'],
    ['Under no heading', 'Alien'],
    ['Not on the server yet', 'Date night HBO'],
  ]);
  expect(grouped(all, 'library', SHELVES).map((x) => x.title)).toEqual([
    '4K Movies',
    'Movies',
    'Shows',
  ]);
  expect(grouped([], 'none', SHELVES)).toEqual([]);
});

it('draws a part of a long page, and nothing of a closed group', () => {
  const g = grouped(sorted(all, 'name'), 'shelf', SHELVES);
  expect(upTo(g, new Set(['charts']), 3).map((x) => names(x.shown))).toEqual([
    'Date night',
    '',
    'A24 HBO',
    '',
  ]);
});

it('offers every group once', () => {
  expect(groupNames(all, SHELVES)).toEqual(['Friday', 'Charts', 'Studios', 'Everything else']);
});

it('says how long ago in words', () => {
  const now = Date.UTC(2026, 11, 22, 12);
  expect(ago('2026-12-22 11:59:30', now)).toBe('just now');
  expect(ago('2026-12-22 09:00:00', now)).toBe('3h ago');
  expect(ago(null, now)).toBeNull();
});
