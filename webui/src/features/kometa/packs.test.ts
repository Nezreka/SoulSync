import { describe, expect, it } from 'vitest';
import { parse } from 'yaml';

import type { PlexCollection } from './analysis';

import { analyze, review } from './analysis';
import { compareRows, moving } from './compare';
import { expand, kindOfLibrary, packNote } from './packs';
import { takeOut } from './take-out';
import { fields } from './template';

const vars = (yaml: string) => fields(parse(yaml || '{}', { mapAsMap: true }));
const names = (ref: string, yaml = '', media: 'movie' | 'show' = 'movie') =>
  expand(ref, vars(yaml))
    .filter((m) => !m.off && (!m.only || m.only === media))
    .map((m) => (m.known ? m.titles[media] : null));
const config = (text: string) => [{ path: 'config.yml', text }];

describe('what a pack makes', () => {
  it('names each one, by the kind of library', () => {
    expect(names('universe')).toHaveLength(17);
    expect(names('universe', '', 'show')).not.toContain('Fast & Furious');
    expect(names('both/streaming')).toContain('Netflix Movies');
    expect(names('streaming', '', 'show')).toContain('hayu Shows');
    // some services exist in one country only
    expect(names('streaming')).not.toContain('Channel 4 Movies');
    expect(names('streaming', 'region: GB')).toContain('Channel 4 Movies');
    expect(names('movie/seasonal')).toContain('Christmas Movies');
    expect(names('seasonal', '', 'show')).toEqual([]);
    expect(names('based')).toContain('Based on a True Story');
    expect(names('charts/tmdb', '', 'show')).toContain('TMDb On The Air');
    expect(names('chart/tmdb')).toEqual(['TMDb Popular', 'TMDb Top Rated', 'TMDb Trending']);
    expect(names('franchise', '', 'show')).toContain('Law & Order');
    // for movies there's one for each franchise in the library
    expect(names('franchise')).toEqual([]);
    expect(expand('movie/franchise', vars(''))).toEqual([]);
    expect(expand('genre', vars(''))).toEqual([]);
  });

  it('leaves out what the configuration leaves out, each way it can', () => {
    expect(names('universe', 'use_all: false')).toEqual([]);
    expect(names('universe', '{use_all: false, use_avp: true}')).toEqual(['Alien / Predator']);
    expect(names('universe', 'use_avp: false')).not.toContain('Alien / Predator');
    expect(names('universe', 'include: [avp, trek]')).toEqual(['Alien / Predator', 'Star Trek']);
    expect(names('universe', 'exclude: avp, Star Trek')).toHaveLength(15);
    expect(names('universe', 'remove_data: avp')).toHaveLength(16);
    expect(names('universe', 'append_data: {potter: Potter}')).toContain('Potter');
    // this pack only knows exclude
    expect(names('franchise', '{use_1399: false, exclude: [253]}', 'show')).toHaveLength(26);
    // a set of its own: nothing here can tell what's in it
    expect(expand('universe', vars('data: {a: b}'))).toEqual([]);
  });

  it('uses the titles the configuration gives, and says when it can’t tell', () => {
    expect(names('universe', 'name_avp: Aliens')).toContain('Aliens');
    expect(names('based', 'title_format: From a <<key_name>>')).toContain('From a Book');
    expect(names('seasonal', 'emoji_christmas: "🎅 "')).toContain('🎅 Christmas Movies');
    expect(names('seasonal', 'language: de').every((n) => n === null)).toBe(true);
    // these are no translations
    expect(names('universe', 'language: de')).toContain('Star Trek');
    expect(names('streaming', 'name_format: <<mystery>>')[0]).toBeNull();
  });
});

const YAML = `libraries:
  Movies:
    collection_files:
      - default: universe
        template_variables: {use_xmen: false, mdblist_list_avp: "https://mdblist.com/lists/me/avp", limit_fast: 5}
      - default: franchise
      - default: genre
      - default: streaming
      - file: films.yml
    operations: {delete_collections: {configured: false, managed: true}}
  Shows:
    collection_files: [{default: franchise}, {default: network}]
`;
const FILMS = `collections:
  Classics: {imdb_list: ls123}
  Odd: {tmdb_discover: {x: 1}}
  Own: {smart_filter: {all: {genre: War}}}`;
const sources = [...config(YAML), { path: 'films.yml', text: FILMS }];
const plex = (
  name: string,
  server_id: string,
  more: Partial<PlexCollection> = {},
): PlexCollection => ({
  name,
  server_id,
  section: 'Movies',
  media_type: 'movie',
  managed: false,
  kometa: true,
  count: 5,
  ...more,
});

it('lists a pack’s collections beside a person’s own, and what they’d follow', () => {
  const report = analyze(sources);
  const entry = (name: string) => report.entries.find((e) => e.name === name);
  expect(entry('Alien / Predator')).toMatchObject({
    move: 'ready',
    twin: 'MDBList list',
    library: 'Movies',
    file: 'Kometa · universe',
    state: 'Referenced',
  });
  expect(entry('Fast & Furious')).toMatchObject({ move: 'partly', lost: ['limit'] });
  expect(entry('X-Men Universe')).toMatchObject({ state: 'Disabled' });
  expect(entry('Netflix Movies')).toMatchObject({ move: 'none' });
  expect(entry('Netflix Movies')?.why).toMatch(/label that only Kometa/);
  // the lists someone follows are their own. a report is for passing on
  expect(JSON.stringify(report)).not.toContain('mdblist.com/lists/me');
  expect(report.deletes).toEqual(['Movies']);
  expect(report.packs.map((p) => p.pack)).toEqual([
    'universe',
    'franchise',
    'genre',
    'streaming',
    'franchise',
    'network',
  ]);
});

it('sorts what is in Plex by what can be done with it', () => {
  const data = review(sources);
  const there = [
    plex('Alien / Predator', '1'),
    plex('Classics', '2'),
    plex('Odd', '3', { kometa: false }),
    plex('Own', '4', { smart: true }),
    plex('Netflix Movies', '5', { smart: true }),
    plex('Star Trek', '6', { count: 0 }),
    // adopted: still a fixed list, and still Kometa's by its label
    plex('Rocky / Creed', '7', { managed: true, kometa: false, labels: ['Kometa'] }),
    plex('Wizarding World', '8', { managed: true, follows: true }),
    plex('Alien Collection', '9'),
    plex('My own', '10', { kometa: false }),
    plex('Star Trek', '11', { section: 'Shows', media_type: 'show' }),
    // the pack's title, on one that Kometa didn't make
    plex('Middle Earth', '12', { kometa: false }),
  ];
  const rows = compareRows(data, there, new Map(), new Map());
  const row = (name: string, library = 'Movies') =>
    rows.find((r) => r.name === name && r.library === library);
  expect(row('Alien / Predator')?.group).toBe('in');
  expect(row('Middle Earth')?.group).toBe('check');
  // shows only: nothing of it is asked for among the movies
  expect(row('Law & Order')).toBeUndefined();
  expect(row('Star Trek', 'Shows')).toMatchObject({ group: 'in', twin: '12 titles' });

  const all = moving(rows, there);
  const ids = (list: { server_id: string }[]) => list.map((c) => c.server_id);
  expect(ids(all.items)).toEqual(['1', '7', '2', '3', '11', '9']);
  expect(all.items[0]).toMatchObject({
    definition: { source: 'mdblist_list', url: 'https://mdblist.com/lists/me/avp' },
    ranked: true,
  });
  // nothing to go by: what's in it has to tell, and this is why
  expect(all.items[3]).toMatchObject({ why: 'SoulSync has nothing like tmdb_discover yet' });
  expect(all.items[3].definition).toBeUndefined();
  expect(all.items[5].from).toBeUndefined();
  expect(ids(all.smart)).toEqual(['4']);
  expect(ids(all.labelled)).toEqual(['5']);
  expect(ids(all.empty)).toEqual(['6']);
  expect(ids(all.done)).toEqual(['8']);
  expect(all.confirm.map((r) => r.name)).toEqual(['Middle Earth']);
  // a person's own collection is nobody's to move
  expect(JSON.stringify(all)).not.toContain('My own');
});

it('says what to change in Kometa’s files, in lines that can be pasted', () => {
  const from = (file: string, title: string, pack?: string, key?: string, library = 'Movies') => ({
    server_id: title,
    name: title,
    section: library,
    from: { library, file, title, pack, key },
  });
  const { files, yaml, rest } = takeOut(
    [
      from('films.yml', 'Classics'),
      from('films.yml', 'War'),
      from('Kometa · universe', 'Alien / Predator', 'universe', 'avp'),
      from('Kometa · franchise', 'Star Trek', 'franchise', '253', 'TV Shows'),
      // a set made this one: the pack it's from is known by what it follows
      {
        server_id: '9',
        name: 'Alien Collection',
        section: 'Movies',
        definition: { source: 'tmdb_collection', collection_id: 8091 },
      },
      { server_id: '10', name: 'Best of 1980s', section: 'Movies', definition: { match: 'all' } },
    ],
    analyze(sources).packs,
    (section) => section,
  );
  expect(files).toEqual([['films.yml', ['Classics', 'War']]]);
  expect(parse(yaml)).toEqual({
    libraries: {
      Movies: {
        collection_files: [
          { default: 'universe', template_variables: { use_avp: false } },
          { default: 'franchise', template_variables: { exclude: [8091] } },
        ],
      },
      'TV Shows': {
        collection_files: [{ default: 'franchise', template_variables: { exclude: [253] } }],
      },
    },
  });
  // nothing in the files says where this one is from
  expect(rest).toEqual(['Best of 1980s']);
  expect(takeOut([], [], () => undefined)).toEqual({ files: [], yaml: '', rest: [] });
});

it('knows a library’s kind by its packs before its name, and a pack’s fate in a line', () => {
  const kind = (name: string, yaml = '') => kindOfLibrary(name, vars(yaml));
  expect(kind('Stand-Up Shows', 'collection_files: [{default: seasonal}]')).toBe('movie');
  expect(kind('Everything', 'sonarr: {url: x}')).toBe('show');
  expect(kind('TV Shows')).toBe('show');
  expect(kind('4K Movies')).toBe('movie');
  expect(kind('Kids')).toBeUndefined();
  expect(packNote('genre', false)).toMatch(/Plex keeps filling/);
  expect(packNote('streaming', false)).toMatch(/one by one/);
  expect(packNote('streaming', true)).toBeUndefined();
  expect(packNote('oscars', false)).toBeUndefined();
});
