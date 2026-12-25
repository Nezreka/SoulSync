import { describe, expect, it } from 'vitest';
import { parse } from 'yaml';

import { isBuilder, loses, native, type Media } from './native';
import { fields } from './template';

const made = (yaml: string, media: Media = 'movie') =>
  native(fields(parse(yaml, { mapAsMap: true })), media);
const rule = (yaml: string, media?: Media) => {
  const out = made(yaml, media);
  return 'rule' in out ? { ...out.rule.definition, lost: out.rule.lost } : out.why;
};

describe('lists', () => {
  it('follows the same franchise, list or chart', () => {
    expect(rule('tmdb_collection: 10')).toEqual({
      source: 'tmdb_collection',
      collection_id: 10,
      lost: [],
    });
    expect(
      rule('tmdb_collection_details: https://www.themoviedb.org/collection/10-star-wars'),
    ).toMatchObject({
      collection_id: 10,
    });
    expect(rule('tmdb_collection: 121938, 119')).toMatchObject({
      source: 'tmdb_union',
      collections: [121938, 119],
    });
    expect(rule('tmdb_list: 8642250')).toMatchObject({ source: 'tmdb_list', list_id: 8642250 });
    expect(rule('imdb_chart: top_movies')).toMatchObject({ source: 'imdb_chart', chart: 'top' });
    expect(rule('imdb_chart: popular_shows', 'show')).toMatchObject({ chart: 'tvmeter' });
    expect(rule('tmdb_trending_weekly: 40')).toMatchObject({
      source: 'tmdb_chart',
      chart: 'trending_movies',
      limit: 40,
    });
    expect(rule('tmdb_popular: 40', 'show')).toMatchObject({ chart: 'popular_shows' });
  });

  it('keeps only the place of a list, never what else its address holds', () => {
    expect(rule('imdb_list: https://www.imdb.com/list/ls566667558/?sort=x')).toMatchObject({
      url: 'https://www.imdb.com/list/ls566667558/',
    });
    expect(rule('imdb_list: {list_id: ls566667558, limit: 20}')).toMatchObject({
      url: 'https://www.imdb.com/list/ls566667558/',
      lost: ['limit'],
    });
    expect(rule('trakt_list: https://trakt.tv/users/me/lists/best-of?token=secret')).toMatchObject({
      url: 'https://trakt.tv/users/me/lists/best-of',
    });
    expect(
      rule('mdblist_list: "https://mdblist.com/lists/k0meta/external/15110?apikey=secret"'),
    ).toMatchObject({
      url: 'https://mdblist.com/lists/k0meta/external/15110',
    });
    expect(rule('mdblist_list: [{url: https://mdblist.com/lists/a/b/}]')).toMatchObject({
      url: 'https://mdblist.com/lists/a/b',
    });
  });

  it('says why when it is a list SoulSync cannot read', () => {
    for (const yaml of [
      'imdb_list: https://www.imdb.com/user/ur1/watchlist',
      'trakt_list: https://trakt.tv/lists/official/x',
      'mdblist_list: https://mdblist.com/lists/official/movies/x',
      'imdb_chart: box_office',
      'tmdb_popular: lots',
      'letterboxd_list: https://letterboxd.com/a/list/b',
      'plex_all: true',
      'tmdb_collection: [ten]',
      'summary: only words',
    ])
      expect(typeof rule(yaml), yaml).toBe('string');
    // two lists together are neither of them
    expect(rule('imdb_list: [ls1111111, ls2222222]')).toMatch(/several lists/);
    expect(rule('tmdb_list: 5\nimdb_chart: top_movies')).toMatch(/several lists/);
    expect(rule('tmdb_collection: 10\nimdb_list: ls1111111')).toMatch(/several lists/);
    // its library decides: number 1399 is a show, and another movie
    expect(rule('tmdb_show: 1399', 'movie')).toMatch(/made of shows/);
    expect(rule('imdb_chart: top_shows', 'movie')).toMatch(/made of shows/);
    expect(rule('tmdb_collection: 10', 'show')).toMatch(/made of movies/);
  });

  it('puts named titles in a fixed list, or on top of the list they go with', () => {
    expect(rule('tmdb_show: [1412, 60735]\ntvdb_show: 78874', 'show')).toEqual({
      source: 'static',
      tmdb_ids: [1412, 60735],
      tvdb_ids: [78874],
      lost: [],
    });
    expect(rule('imdb_id: tt0120737, tt0167260')).toMatchObject({
      source: 'static',
      imdb_ids: ['tt0120737', 'tt0167260'],
    });
    expect(rule('tmdb_collection: 10\ntmdb_movie: [11, 12]')).toMatchObject({
      collection_id: 10,
      include: [11, 12],
    });
    expect(rule('tmdb_collection: 10\nimdb_id: tt0120737')).toMatchObject({
      collection_id: 10,
      lost: ['imdb_id'],
    });
  });
});

describe('searches', () => {
  it('turns a Plex search into rules that say the same', () => {
    expect(
      rule('plex_search: {all: {genre: [Horror, Comedy], year.gte: 1990, year.lt: 2000}}'),
    ).toEqual({
      match: 'all',
      rules: [
        // both, not either: "all" goes for the values too
        { field: 'genre', op: 'in', value: ['Horror'] },
        { field: 'genre', op: 'in', value: ['Comedy'] },
        { field: 'year', op: 'gte', value: 1990 },
        { field: 'year', op: 'lte', value: 1999 },
      ],
      lost: [],
    });
    expect(
      rule(
        'plex_search: {any: {director: Ridley Scott, studio.not: Pixar, decade: 1980, resolution: 1080p}}',
      ),
    ).toMatchObject({
      match: 'any',
      rules: [
        { field: 'director', op: 'is', value: 'Ridley Scott' },
        { field: 'studio', op: 'not_in', value: ['Pixar'] },
        { field: 'decade', op: 'in', value: [1980] },
        { field: 'resolution', op: 'in', value: ['1080'] },
      ],
    });
    // the day isn't in it for Plex
    expect(
      rule('plex_search: {all: {release.before: 01/01/2000, added: 30, unplayed: true}}'),
    ).toMatchObject({
      rules: [
        { field: 'released', op: 'before', value: '1999-12-31' },
        { field: 'added', op: 'in_last_days', value: 30 },
        { field: 'watched', op: 'is', value: false },
      ],
    });
    expect(rule('plex_search: {all: {genre: Horror}, limit: 10}')).toMatchObject({
      lost: ['limit'],
    });
  });

  it('takes none of it when one part has no match here', () => {
    for (const search of [
      '{all: {genre: Horror, country: France}}',
      '{all: {genre: Horror, any: {year: 1990}}}',
      '{all: {critic_rating.gt: 7}}',
      '{all: {year: current_year}}',
      '{all: {actor: tmdb}}',
      '{all: {network: HBO}}',
      '{all: {release.before: 13/45/2000x}}',
      '{all: {}}',
      '{genre: Horror}',
      '{all: {genre: Horror}, type: seasons}',
      '[{all: {genre: Horror}}, {all: {genre: War}}]',
    ])
      expect(typeof rule(`plex_search: ${search}`, 'movie'), search).toBe('string');
  });
});

describe('what stays where it is', () => {
  it('leaves Plex’s own and the headings alone', () => {
    for (const yaml of [
      'smart_filter: {all: {genre: War}}',
      'smart_url: http://x',
      'blank_collection: true',
    ])
      expect(made(yaml), yaml).toMatchObject({ because: 'plex' });
    // these need Kometa to go on: the label is its work
    expect(
      made('smart_label: release.desc\nmdblist_list: https://mdblist.com/lists/a/b'),
    ).not.toHaveProperty('because');
    for (const yaml of [
      'tmdb_show: 5\nbuilder_level: episode',
      'tmdb_show: 5\nbuild_collection: false',
    ])
      expect(typeof rule(yaml, 'show'), yaml).toBe('string');
  });

  it('counts as lost only what Kometa would have gone on doing', () => {
    const lost = (yaml: string) => (rule(`tmdb_list: 5\n${yaml}`) as { lost: string[] }).lost;
    // it's on the collection in Plex, or it's about how Kometa runs
    expect(
      lost(
        'name: A\nsummary: B\nsort_title: "!01"\nurl_poster: http://x\ntmdb_poster: 5\ncollection_mode: hide\nvisible_home: true\n' +
          'sync_mode: sync\nminimum_items: 2\nsave_report: true\nschedule: weekly(sunday)\nradarr_add_missing: false\nradarr_folder: /m',
      ),
    ).toEqual([]);
    expect(
      lost(
        'filters: {year.gte: 1990}\nlimit: 10\nradarr_add_missing: true\nitem_label: X\nvisible_home: weekly(monday)\n' +
          'schedule: range(12/01-12/31)\nignore_ids: 5\nmystery: 1',
      ),
    ).toEqual([
      'filters',
      'limit',
      'radarr_add_missing',
      'item_label',
      'visible_home',
      'schedule',
      'ignore_ids',
      'mystery',
    ]);
    expect(loses('ignore_ids', [])).toBe(false);
  });

  it('lets a chart stop where the collection does', () => {
    expect(rule('tmdb_popular: 100\nlimit: 25')).toMatchObject({ limit: 25, lost: [] });
    expect(rule('tmdb_popular: 500')).toMatchObject({ limit: 300, lost: ['limit'] });
  });
});

it('tells where a collection comes from apart from what is done with it', () => {
  for (const key of [
    'tmdb_discover',
    'imdb_search',
    'trakt_chart',
    'letterboxd_list',
    'plex_all',
    'radarr_all',
    'text_file',
  ])
    expect(isBuilder(key), key).toBe(true);
  for (const key of [
    'tmdb_summary',
    'tmdb_poster',
    'tmdb_person',
    'radarr_add_missing',
    'sort_title',
    'tvdb_description',
  ])
    expect(isBuilder(key), key).toBe(false);
});
