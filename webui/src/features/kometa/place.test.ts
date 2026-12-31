import { expect, it } from 'vitest';

import type { Source } from './files';

import { type Report, analyze } from './analysis';
import { isBuiltin } from './builtins';
import { type Extended, extend } from './place';

const file = (path: string, text = 'collections: {A: {tmdb_list: 1}}'): Source => ({ path, text });
const of = (r: Report) => Object.fromEntries(r.sources.map((s) => [s.label, s.status]));
const want = (x: Extended, label: string) =>
  x.wanted.find((w) => w.id === x.report.sources.find((s) => s.label === label)!.id)!;

// the issue's own case: config.yml by itself
const config = file(
  'config.yml',
  `libraries:
  TV Shows:
    collection_files:
      - folder: config/TV Shows
      - default: streaming
      - default: made_up
      - file: config/shared.yml
    overlay_files:
      - default: ratings
      - default: network
      - url: https://example.com/extra.yml
      - url: https://example.com/extra.yml?apikey=hush
    operations: {mass_genre_update: tmdb}
  Movies:
    collection_files:
      - file: /config/shared.yml
playlist_files:
  - file: config/JCPlaylist.yml
`,
);

it('config.yml alone says what each source is, where it is asked for, and once', () => {
  const { report, wanted } = extend([config], []);
  expect(of(report)).toEqual({
    'config/TV Shows': 'missing',
    streaming: 'builtin',
    made_up: 'unknown',
    'config/shared.yml': 'missing',
    ratings: 'builtin',
    network: 'builtin',
    'Web address': 'remote',
    'config/JCPlaylist.yml': 'missing',
  });
  const shared = report.sources.find((s) => s.label === 'config/shared.yml')!;
  expect(shared.refs).toEqual([
    'config.yml → TV Shows.collection_files[3]',
    'config.yml → Movies.collection_files[0]',
  ]);
  // an operation isn't a missing file, and a key in an address goes nowhere
  expect(report.issues).toEqual([
    expect.objectContaining({ level: 'review', key: 'TV Shows.operations' }),
  ]);
  expect(JSON.stringify(report)).not.toContain('example.com');
  expect(wanted.map((w) => w.url).filter(Boolean)).toEqual(['https://example.com/extra.yml']);
});

it('grows the same review: bulk files find their places, and bring their own needs', () => {
  const first = extend([config], []);
  const second = extend(first.sources, [
    file('JCPlaylist.yml', 'playlists: {Mine: {trakt_list: x}}'),
    file(
      'shared.yml',
      'external_templates: [{file: config/deep/base.yml}]\ncollections: {B: {imdb_list: x}}',
    ),
    file('holiday.yml'),
  ]);
  expect(second.extra).toEqual([{ name: 'holiday.yml', why: 'unused' }]);
  expect(of(second.report)).toMatchObject({
    'config/JCPlaylist.yml': 'found',
    'config/shared.yml': 'found',
    'config/deep/base.yml': 'missing',
  });
  // both at once: the nested one is only asked for after its parent is placed
  const together = extend(first.sources, [
    file('base.yml', 'templates: {T: {}}'),
    file(
      'shared.yml',
      'external_templates: [{file: config/deep/base.yml}]\ncollections: {B: {imdb_list: x}}',
    ),
  ]);
  expect(of(together.report)['config/deep/base.yml']).toBe('found');
  // and a file aimed at a folder goes in it, whatever it's called
  const third = extend(second.sources, [file('holiday.yml')], want(second, 'config/TV Shows'));
  expect(of(third.report)['config/TV Shows']).toBe('found');
  const own = third.report.entries.filter((e) => !e.builtin);
  expect(own.map((e) => e.name).sort()).toEqual(['A', 'B', 'B', 'Mine']);
});

it('files that read each other end, and each is asked for once', () => {
  const { report } = extend(
    [
      file('config.yml', 'libraries: {M: {collection_files: [{file: a.yml}]}}'),
      file('a.yml', 'external_templates: [{file: b.yml}]\ncollections: {A: {template: T}}'),
      file('b.yml', 'external_templates: [{file: a.yml}]\ntemplates: {T: {}}'),
    ],
    [],
  );
  expect(of(report)).toEqual({ 'a.yml': 'found', 'b.yml': 'found' });
});

it('two files by one name go by their folder, and say so when that is not enough', () => {
  const two = file(
    'config.yml',
    'libraries: {M: {collection_files: [{file: films/top.yml}, {file: shows/top.yml}]}}',
  );
  const placed = extend([two], [file('kometa/shows/top.yml'), file('kometa/films/top.yml')]);
  expect(Object.values(of(placed.report))).toEqual(['found', 'found']);
  const unsure = extend([two], [file('top.yml')]);
  expect(unsure.extra).toEqual([{ name: 'top.yml', why: 'unclear' }]);
  const chosen = extend(unsure.sources, [file('top.yml')], want(unsure, 'shows/top.yml'));
  expect(of(chosen.report)).toEqual({ 'films/top.yml': 'missing', 'shows/top.yml': 'found' });
});

it('a fixed file replaces the broken one, and the error says where it was', () => {
  const cfg = file('config.yml', 'libraries: {M: {collection_files: [{file: a.yml}]}}');
  const bad = extend(
    [cfg, file('a.yml', 'collections:\n  Private: {x: 1}\n  Private: {x: 2}')],
    [],
  );
  expect(of(bad.report)).toEqual({ 'a.yml': 'unreadable' });
  expect(bad.report.issues[0].reason).toBe('The same key appears twice (line 3, column 3).');
  const fixed = extend(bad.sources, [file('a.yml')]);
  expect(of(fixed.report)).toEqual({ 'a.yml': 'found' });
  expect(fixed.report.issues).toEqual([]);
});

it('knows what Kometa ships, overlays apart from collections', () => {
  for (const [name, overlay] of [
    ['streaming', false],
    ['overlays/ratings', true],
    ['movie/seasonal', false],
    ['audio_codec.yml', true],
    ['playlist', false],
  ] as const)
    expect(isBuiltin(name, overlay)).toBe(true);
  expect(isBuiltin('audio_codec')).toBe(false);
});

it('calls a definition ready only when nothing in it would be lost', () => {
  const { entries } = analyze([
    file('config.yml', 'libraries: {M: {collection_files: [{file: a.yml}]}}'),
    file(
      'a.yml',
      'collections:\n  All: {tmdb_collection: 1, summary: s, schedule: daily}\n  Some: {imdb_list: ls1, filters: {year: 1}, schedule: range(12/1-12/31)}\n  Rules: {plex_search: {all: {country: France}}}\n  Two: {imdb_list: ls1, tmdb_list: 2}\n  Own: {smart_filter: {all: {genre: War}}}',
    ),
  ]);
  expect(entries.map((e) => [e.name, e.move, e.lost.join()])).toEqual([
    ['All', 'ready', ''],
    ['Some', 'partly', 'filters,schedule'],
    ['Rules', 'none', ''],
    ['Two', 'none', ''],
    ['Own', 'plex', ''],
  ]);
  // and says why it's no more than that
  expect(entries[2].why).toBe('SoulSync’s rules have nothing like “country: France”');
  expect(entries[3].why).toMatch(/several lists/);
});
