import { expect, it } from 'vitest';

import type { PlexCollection } from './analysis';

import { analyze } from './analysis';
import { match } from './match';

const config = (ref = '{file: tv.yml}') => ({
  path: 'config.yml',
  text: `libraries: {TV Shows: {collection_files: [${ref}]}}`,
});
const tv = (text: string, ref?: string) =>
  analyze([config(ref), { path: 'tv.yml', text }]).entries.filter((e) => e.kind === 'collections');
const TRAKT = 'https://trakt.tv/users/me/lists/mine';
const plex = (name: string, more = {}): PlexCollection => ({
  section: 'TV Shows',
  name,
  server_id: name,
  managed: false,
  count: 9,
  ...more,
});

// #2943: a real setup's shape, 24 genres and 12 topics on two templates
const REAL = `
templates:
  Genre:
    default: {limit: 100}
    optional: [url_poster]
    smart_filter: {all: {genre: <<genre>>}, limit: <<limit>>}
    url_poster: <<url_poster>>
  Topic:
    optional: [tvdb_show, summary]
    imdb_list: <<list>>
    tvdb_show: <<tvdb_show>>
    summary: <<summary>>
    sync_mode: sync
collections:
  Action: {template: {name: Genre, genre: Action}}
  War & Politics: {template: {name: Genre, genre: War}}
  Heists: {template: {name: Topic, list: "https://www.imdb.com/list/ls1"}}
  Space: {template: {name: Topic, list: "https://www.imdb.com/list/ls2", tvdb_show: 7}}
`;

it('matches a template’s collections by their own titles, and says they need confirming', () => {
  const [action, war] = tv(REAL);
  expect([action.name, action.matchable, action.confirm]).toEqual(['Action', true, true]);
  expect(match(action, [plex('Action')])).toMatchObject({
    status: 'Possible match',
    group: 'check',
  });
  // an ampersand is a title, not a query string
  expect(war.name).toBe('War & Politics');
  expect(match(war, [plex('War & Politics')]).group).toBe('check');
});

it('leaves out the builders a template offers and nobody asked for', () => {
  const [action, , heists, space] = tv(REAL);
  expect([heists.move, heists.twin, heists.lost]).toEqual(['ready', 'IMDb list', []]);
  expect(heists.keys).toEqual(['template', 'imdb_list', 'sync_mode']);
  expect(heists.unused).toEqual(['tvdb_show', 'summary']);
  expect(heists.notes).toEqual([]);
  // given, it's a show on top of the list. it can't come along by that number
  expect([space.move, space.lost, space.unused]).toEqual(['partly', ['tvdb_show'], ['summary']]);
  // a filter of Plex's own needs nobody
  expect([action.move, action.unused]).toEqual(['plex', ['url_poster']]);
});

it('works a title out only when it can', () => {
  const text = (name: string, call = '') =>
    `templates: {T: {name: "${name}", tmdb_list: 1, default: {tail: Films}, optional: [no]}}\ncollections: {Key: {template: {name: T${call}}}}`;
  const name = (yaml: string, ref?: string) => {
    const [e] = tv(yaml, ref);
    return [e.name, e.matchable];
  };
  expect(name(text('<<genre>> <<tail>>', ', genre: Noir'))).toEqual(['Noir Films', true]);
  expect(name(text('<<mapping_name>> in <<library_name>>'))).toEqual(['Key in TV Shows', true]);
  // the config's own variables win over the call's
  expect(
    name(text('<<genre>>', ', genre: Noir'), '{file: tv.yml, template_variables: {genre: Crime}}'),
  ).toEqual(['Crime', true]);
  // no variable by that name, or only a run knows it: the definition's name, not compared
  for (const raw of ['<<genre>>', 'Best of <<current_year>>', '<<key_name>>']) {
    const [e] = tv(text(raw));
    expect([e.name, e.matchable]).toEqual(['Key', false]);
    expect(match(e, [plex('Key')])).toEqual({ status: 'Title not known', group: 'title' });
    expect(match(e, [plex('Key')], 'TV Shows', 'Key').group).toBe('in');
  }
  // an optional one takes the name with it, and its key is the title again
  expect(name(text('<<no>>'))).toEqual(['Key', true]);
});

it('asks for a look when only a run can tell what it is made of', () => {
  const one = (template: string, call = '', own = '') =>
    tv(`templates: {T: ${template}}\ncollections: {K: {template: {name: T${call}}${own}}}`)[0];
  // a condition decides the second list
  const maybe = one(
    `{conditionals: {more: {conditions: [{value: 1}]}}, trakt_list: ${TRAKT}, tvdb_show: <<more>>}`,
  );
  expect([maybe.move, maybe.twin, maybe.unsure]).toEqual(['check', 'Trakt list', ['tvdb_show']]);
  // a variable that's given beats its condition
  expect(
    one(
      '{conditionals: {more: {conditions: [{value: 1}]}}, trakt_list: <<more>>}',
      `, more: ${TRAKT}`,
    ).move,
  ).toBe('ready');
  // which list it is, is a variable
  expect(one('{<<site>>_list: ls123}').move).toBe('check');
  expect(one('{<<site>>_list: ls123}', ', site: imdb')).toMatchObject({
    move: 'ready',
    twin: 'IMDb list',
  });
  // the template isn't here at all
  const lost = tv('collections: {K: {template: {name: Gone}}}')[0];
  expect([lost.move, lost.twin, lost.notes[0]]).toEqual([
    'check',
    undefined,
    'Missing or ambiguous template',
  ]);
  // a list only Kometa has stays Kometa's, whatever else a run adds
  expect(one('{plex_search: {all: {}}, tvdb_show: <<more>>}').move).toBe('none');
  // what it would lose is still said
  expect(one(`{trakt_list: ${TRAKT}}`, '', ', filters: {year: 1}')).toMatchObject({
    move: 'partly',
    lost: ['filters'],
  });
});

it('takes the settings and variables from where Kometa does', () => {
  const x = TRAKT;
  const [a, b] = tv(
    `templates:
  One: {optional: [x], trakt_list: <<x>>, summary: first}
  Two: {trakt_list: <<x>>, summary: second, sync_mode: sync}
collections:
  A: {template: [{name: One}, {name: Two, x: y}], variables: {x: "${x}"}}
  B: {template: [{name: One, x: }, {name: Two, x: "${x}"}], summary: own}`,
  );
  // "variables" reach every template
  expect([a.move, a.unused]).toEqual(['ready', []]);
  // blank counts as not given, and the next template still brings its own
  expect([b.move, b.unused]).toEqual(['ready', []]);
});

it('keeps keys and addresses out of the report, and survives a template that feeds itself', () => {
  const text = `templates:
  T: {default: {a: "<<b>><<b>>", b: "<<a>><<a>>"}, summary: <<a>>, trakt_list: <<url>>}
collections:
  "https://host/x?token=1": {template: {name: T, url: "https://trakt.tv/u?key=hidden"}}
  "x?apikey=hidden": {tmdb_list: 1}
  "R&B": {tmdb_list: 1}
  "What If...?": {tmdb_list: 1}
  "a=hidden&b": {tmdb_list: 1}`;
  const entries = tv(text);
  expect(entries.map((e) => e.name)).toEqual([
    '[redacted]',
    '[redacted]',
    'R&B',
    'What If...?',
    '[redacted]',
  ]);
  expect(JSON.stringify(entries)).not.toContain('hidden');
  expect(entries[0].unsure).toEqual(['summary']);
});

it('reads hundreds of definitions on one big template', () => {
  const settings = Array.from({ length: 60 }, (_, i) => `  s${i}: "<<v>> ${i}"`).join('\n');
  const all = Array.from({ length: 1500 }, (_, i) => `  C${i}: {template: {name: T, v: ${i}}}`);
  const entries = tv(
    `templates:\n T:\n${settings}\n  tmdb_list: 1\ncollections:\n${all.join('\n')}`,
  );
  expect(entries).toHaveLength(1500);
  expect(entries.every((e) => e.move === 'partly')).toBe(true);
});
