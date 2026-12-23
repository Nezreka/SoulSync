import { fields, list, type Fields } from './template';

/** what a Kometa definition is in Collection Studio's own words (#2966). only
 *  what SoulSync builds the same way is taken over. the rest is Kometa's, or
 *  Plex's, and the reason is a sentence for a person. */

export type Media = 'movie' | 'show';
export interface Rule {
  kind: 'smart' | 'list';
  /** as the server takes it (convert.py clean_definition) */
  definition: Record<string, unknown>;
  label: string;
  /** settings that don't come along, by Kometa's names */
  lost: string[];
  /** Kometa keeps it in its list's own order */
  ranked?: true;
}
/** plex: it goes on by itself, with Kometa or without. wrong: made for the other
 *  kind of library. nothing: it doesn't say what it's made of */
export type Native = { rule: Rule } | { why: string; because?: 'plex' | 'wrong' | 'nothing' };

/** Kometa's word for where a collection comes from. the rest of its settings
 *  say what's done with it */
export function isBuilder(key: string) {
  if (/^(?:radarr|sonarr)_/.test(key)) return /_(?:all|taglist)$/.test(key);
  if (
    /_(?:summary|description|biography|poster|background|profile|person|person_offset|birthday|deathday|region)$/.test(
      key,
    )
  )
    return false;
  return /^(?:plex_(?:all|id|rating_key|watchlist|pilots|collectionless|search|collection)|smart_(?:filter|url|label)|text(?:_file)?|(?:tmdb|imdb|tvdb|trakt|mdblist|letterboxd|icheckmovies|anidb|anilist|mal|tautulli|tracearr|simkl|stevenlu|mojo|floppy|yamtrack|serializd|flicklist|wetrakr)_\w+)$/.test(
    key,
  );
}

/** on the collection in Plex already, where SoulSync doesn't touch it */
const STAYS =
  /^(?:name|summary|sort_title|content_rating|collection_(?:mode|order|filtering)|hub_priority|label(?:\.\w+)?|(?:url|file)_(?:poster|background|logo|square_art)|\w+_(?:summary|description|biography|poster|background|profile|person|person_offset))$/;
/** how a run of Kometa goes. a sync of SoulSync's has its own way */
const RUNS =
  /^(?:template|variables|sync_mode|minimum_items|delete_\w+|cache_builders|ignore_blank_results|save_report|show_\w+|missing_only_released|only_filter_missing|(?:create_)?asset_\w+|critical|test|run_again|run_definition|build_collection|blank_collection|validate_builders|allowed_library_types|name_mapping|key_name|translation_\w+|tmdb_region|changes_webhooks|server_preroll|default_percent)$/;
/** a setting of a collection that Kometa has, whatever becomes of it here */
export const isKnown = (key: string) =>
  isBuilder(key) ||
  STAYS.test(key) ||
  RUNS.test(key) ||
  /^(?:schedule|limit|filters|builder_level|(?:visible|radarr|sonarr|item|ignore)_\w+)$/.test(key);
const yes = (v: unknown) => v === true || /^(?:true|yes)$/i.test(String(v));
const none = (v: unknown) =>
  v == null ||
  v === '' ||
  v === 0 ||
  v === false ||
  (v instanceof Map && !v.size) ||
  (Array.isArray(v) && !v.length);

/** a setting that says something about the collection, and that SoulSync
 *  wouldn't go on doing */
export function loses(key: string, value: unknown) {
  if (STAYS.test(key) || RUNS.test(key)) return false;
  // shown on some days only
  if (/^visible_/.test(key))
    return !(typeof value === 'boolean' || /^(?:true|false)$/i.test(String(value)));
  // when it's looked at again is each one's own business. from when till when isn't
  if (key === 'schedule') return list(value).some((s) => /range\s*[([]/i.test(String(s)));
  if (/^(?:radarr|sonarr)_/.test(key))
    return (
      /_(?:add_missing|add_existing|upgrade_existing|monitor_existing)$/.test(key) && yes(value)
    );
  return !none(value);
}

const said = (value: unknown) =>
  ['string', 'number', 'boolean'].includes(typeof value) ? String(value).trim() : '';
/** the values of a setting: a list, or one line with commas. null: not plain ones */
function values(value: unknown) {
  const all = (typeof value === 'string' ? value.split(',') : list(value)).map(said);
  return all.length && all.every(Boolean) ? all : null;
}
/** TMDB and TVDB numbers. an address holds its number too */
function numbers(value: unknown) {
  const all = values(value)?.map((v) => Number(/\d+/.exec(v)?.[0] ?? NaN));
  return all?.every((n) => Number.isSafeInteger(n) && n > 0) ? [...new Set(all)] : null;
}
/** lists that have an order worth keeping */
const RANKED = /^(?:(?:imdb|trakt|mdblist|tmdb)_list|(?:imdb|tmdb)_chart)$/;
const count = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;

const SEVERAL = 'It puts several lists together, and a SoulSync collection follows one';
const NO_RULE = 'Its Plex search says more than SoulSync’s rules can';
const PLEX = 'A smart collection: Plex fills it by itself, with Kometa or without';
export const LABEL =
  'It follows a label that only Kometa puts on titles. It stays in Plex, but nothing new gets in without Kometa';
const wrong = (media: Media) =>
  media === 'movie'
    ? 'It’s made of shows, and this library has movies'
    : 'It’s made of movies, and this library has shows';

/** where a site has a list. put together again, so nothing else in the
 *  address (a key, say) comes along */
const LISTS: Record<string, { label: string; find: (address: string) => string | null }> = {
  imdb_list: {
    label: 'IMDb list',
    find: (a) => {
      const id = /\bls\d+/.exec(a)?.[0];
      return id ? `https://www.imdb.com/list/${id}/` : null;
    },
  },
  trakt_list: {
    label: 'Trakt list',
    find: (a) => {
      const at = /\/users\/([\w.-]+)\/lists\/([\w.-]+)/.exec(a);
      return at ? `https://trakt.tv/users/${at[1]}/lists/${at[2]}` : null;
    },
  },
  mdblist_list: {
    label: 'MDBList list',
    find: (a) => {
      const at = /\/lists\/(?!official\/)([\w.-]+\/(?:external\/\d+|(?!external\/)[\w.-]+))/.exec(
        a,
      );
      return at ? `https://mdblist.com/lists/${at[1]}` : null;
    },
  },
};
const IMDB_CHARTS: Record<string, [Media, string, string]> = {
  top_movies: ['movie', 'top', 'IMDb Top 250'],
  popular_movies: ['movie', 'popular', 'IMDb most popular movies'],
  top_shows: ['show', 'toptv', 'IMDb Top 250 shows'],
  popular_shows: ['show', 'tvmeter', 'IMDb most popular shows'],
};
/** a chart for each kind of library. none: Kometa has none either */
const TMDB_CHARTS: Record<string, [string, Partial<Record<Media, string>>]> = {
  tmdb_popular: ['TMDB popular', { movie: 'popular_movies', show: 'popular_shows' }],
  tmdb_top_rated: ['TMDB top rated', { movie: 'top_movies', show: 'top_shows' }],
  tmdb_trending_weekly: ['TMDB trending', { movie: 'trending_movies', show: 'trending_shows' }],
  tmdb_now_playing: ['TMDB in theaters', { movie: 'now_playing' }],
  tmdb_on_the_air: ['TMDB on the air', { show: 'on_the_air' }],
};
/** as long as a chart gets here (list_sources.py) */
const LONGEST = 300;

const NUMBER_OPS: Record<string, [string, number]> = {
  '': ['is', 0],
  '.is': ['is', 0],
  '.gte': ['gte', 0],
  '.lte': ['lte', 0],
  '.gt': ['gte', 1],
  '.lt': ['lte', -1],
};
/** Kometa's 12/31/1999, `shift` days on. null: not a day */
function day(v: string, shift: number) {
  const us = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(v);
  const iso = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(v);
  const [y, m, d] = us ? [us[3], us[1], us[2]] : (iso?.slice(1) ?? []);
  const at = new Date(Date.UTC(Number(y), Number(m) - 1, Number(d) + shift));
  return Number.isNaN(at.getTime()) ? null : at.toISOString().slice(0, 10);
}
const TAGS: Record<string, string> = { '': 'in', '.not': 'not_in' };
const WORDS: Record<string, string> = { '': 'contains', '.is': 'is', '.isnot': 'is_not' };
const MEASURES: Record<string, string> = {
  critic_rating: 'critic_rating',
  audience_rating: 'rating',
  duration: 'runtime',
};
/** a builder that's only for one kind of library */
const ONLY: Record<string, Media> = {
  tmdb_movie: 'movie',
  tmdb_collection: 'movie',
  tmdb_show: 'show',
  tvdb_show: 'show',
};
type Test = { field: string; op: string; value: unknown };
/** one condition of a Plex search as rules. null: SoulSync has none like it */
function condition(name: string, value: unknown, media: Media): Test[] | null {
  const [, attribute, how] = /^(\w+?)((?:\.\w+)?)$/.exec(name) ?? ['', '', ''];
  const all = values(value);
  if (!all) return null;
  const each = (field: string, op: string, v: (s: string) => unknown) => {
    const made = all.map((s) => ({ field, op, value: v(s) }));
    return made.every((t) => t.value !== null && !Number.isNaN(t.value)) ? made : null;
  };
  const has = TAGS[how];
  switch (attribute) {
    case 'genre':
    case 'content_rating':
      return has ? each(attribute, has, (s) => [s]) : null;
    case 'studio':
      return has && media === 'movie' ? each(attribute, has, (s) => [s]) : null;
    case 'network':
      return has && media === 'show' ? each(attribute, has, (s) => [s]) : null;
    case 'resolution':
      return how === '' ? each(attribute, 'in', (s) => [s.toLowerCase().replace(/p$/, '')]) : null;
    case 'director':
    case 'actor':
      // "tmdb" is whoever tmdb_person names
      return how === ''
        ? each(attribute, 'is', (s) => (/^(?:tmdb|all)$/i.test(s) ? null : s))
        : null;
    case 'decade':
      return how === ''
        ? each(attribute, 'in', (s) => (/^\d{4}s?$/.test(s) ? [parseInt(s, 10)] : null))
        : null;
    case 'year': {
      const op = NUMBER_OPS[how];
      return op ? each('year', op[0], (s) => (/^\d{4}$/.test(s) ? Number(s) + op[1] : null)) : null;
    }
    case 'critic_rating':
    case 'audience_rating':
    case 'duration': {
      // "more than 7" isn't "7 or more" for these: only what says the same is taken
      const field = MEASURES[attribute];
      if (!['.gte', '.lte'].includes(how) || (field === 'critic_rating' && media === 'show'))
        return null;
      return each(field, how.slice(1), (s) => (/^\d+(?:\.\d+)?$/.test(s) ? Number(s) : null));
    }
    case 'title':
      return WORDS[how] ? each('title', WORDS[how], (s) => s) : null;
    case 'added':
    case 'release': {
      const field = attribute === 'added' ? 'added' : 'released';
      if (how === '')
        return each(field, 'in_last_days', (s) => (/^\d+$/.test(s) ? Number(s) : null));
      if (how !== '.before' && how !== '.after') return null;
      // the day itself isn't in it for Plex. a release is kept without its time,
      // so here it would be
      const shift = field === 'added' ? 0 : how === '.before' ? -1 : 1;
      return each(field, how.slice(1), (s) => day(s, shift));
    }
    case 'unplayed':
      return media === 'movie' && how === '' && all.length === 1 && /^(?:true|false)$/i.test(all[0])
        ? [{ field: 'watched', op: 'is', value: !yes(all[0]) }]
        : null;
    default:
      return null;
  }
}

function search(value: unknown, media: Media): Rule | string {
  const asked = list(value);
  const body = fields(asked[0]);
  const parts = ['all', 'any'].filter((k) => body.has(k));
  if (asked.length !== 1 || parts.length !== 1) return NO_RULE;
  const whole = media + 's';
  const kind = said(body.get('type')) || whole;
  if (kind !== whole)
    return /^(?:movies|shows)$/.test(kind)
      ? wrong(media)
      : `It’s made of parts of shows, and SoulSync’s collections hold whole ones`;
  const rules: Test[] = [];
  for (const [name, v] of fields(body.get(parts[0]))) {
    const made = condition(name, v, media);
    // the name comes from the file, so only one that looks like a setting is repeated
    if (!made)
      return /^[\w.]{1,40}$/.test(name)
        ? `SoulSync’s rules have nothing like “${name}: ${/^[\w ,.-]{1,40}$/.test(said(v)) ? said(v) : '…'}”`
        : NO_RULE;
    rules.push(...made);
  }
  if (!rules.length) return 'Its Plex search is empty';
  return {
    kind: 'smart',
    definition: { match: parts[0], rules },
    label: 'Rules',
    lost: none(body.get('limit')) ? [] : ['limit'],
  };
}

/** one list it follows. a string: why not */
function follow(key: string, value: unknown, media: Media): Rule | string {
  const make = (
    source: string,
    label: string,
    more: Record<string, unknown>,
    lost: string[] = [],
  ): Rule => ({
    kind: 'list',
    definition: { source, ...more },
    label,
    lost,
  });
  if (key === 'plex_search') return search(value, media);
  if (key === 'tmdb_list') {
    const found = numbers(value);
    if (!found) return 'Its TMDB list can’t be read here';
    return found.length > 1 ? SEVERAL : make('tmdb_list', 'TMDB list', { list_id: found[0] });
  }
  if (LISTS[key]) {
    const all = typeof value === 'string' ? value.split(/,\s*(?=https?:)/) : list(value);
    if (all.length > 1) return SEVERAL;
    const one = fields(all[0]);
    const url = LISTS[key].find(
      said(all[0]) || said(one.get('url') ?? one.get('list_id') ?? one.get('list_url')),
    );
    if (!url) return `Its address isn’t that of a ${LISTS[key].label} SoulSync can read`;
    return make(key, LISTS[key].label, { url }, none(one.get('limit')) ? [] : ['limit']);
  }
  if (key === 'imdb_chart') {
    const names = values(value) ?? [];
    if (names.length > 1) return SEVERAL;
    const chart = IMDB_CHARTS[names[0]];
    if (!chart) return 'SoulSync doesn’t have that IMDb chart';
    return chart[0] === media ? make(key, chart[2], { chart: chart[1] }) : wrong(media);
  }
  const chart = TMDB_CHARTS[key];
  if (chart) {
    const name = chart[1][media];
    const long = Number(said(value));
    if (!name) return wrong(media);
    if (!Number.isInteger(long) || long < 1) return 'How long its chart is can’t be read here';
    return make(
      'tmdb_chart',
      chart[0],
      { chart: name, limit: Math.min(long, LONGEST) },
      long > LONGEST ? ['limit'] : [],
    );
  }
  if (key === 'plex_all')
    return 'It’s the whole library cut down by Kometa’s filters, which SoulSync can’t read yet';
  return `SoulSync has nothing like ${key} yet`;
}

/** what a definition's settings make it. the kind of library matters: a chart
 *  has one for movies and one for shows */
export function native(settings: Fields, media: Media): Native {
  const lost = new Set(
    [...settings].filter(([k, v]) => !isBuilder(k) && loses(k, v)).map(([k]) => k),
  );
  const level = said(settings.get('builder_level')).toLowerCase();
  if (settings.has('build_collection') && !yes(settings.get('build_collection')))
    return { why: 'It makes no collection. It only changes titles, or adds them somewhere' };
  if (yes(settings.get('blank_collection')))
    return { why: 'A heading between the others, empty on purpose', because: 'plex' };
  if (settings.has('smart_filter') || settings.has('smart_url'))
    return { why: PLEX, because: 'plex' };
  if (settings.has('smart_label')) return { why: LABEL };
  if (level === 'season' || level === 'episode')
    return { why: `It’s a collection of ${level}s, and SoulSync’s hold whole shows` };
  const follows: Rule[] = [];
  const franchises: number[] = [];
  const titles: Record<'tmdb_ids' | 'tvdb_ids' | 'imdb_ids', (number | string)[]> = {
    tmdb_ids: [],
    tvdb_ids: [],
    imdb_ids: [],
  };
  for (const [raw, value] of settings) {
    if (!isBuilder(raw)) continue;
    const key = raw.replace(/_details$/, '');
    if (ONLY[key] && ONLY[key] !== media) return { why: wrong(media), because: 'wrong' };
    if (ONLY[key]) {
      const found = numbers(value);
      if (!found) return { why: `What it names in ${raw} can’t be read here` };
      if (key === 'tmdb_collection') franchises.push(...found);
      else titles[key === 'tvdb_show' ? 'tvdb_ids' : 'tmdb_ids'].push(...found);
    } else if (key === 'imdb_id') {
      const found = values(value);
      if (!found?.every((v) => /^tt\d+$/.test(v)))
        return { why: 'What it names in imdb_id can’t be read here' };
      titles.imdb_ids.push(...found);
    } else {
      const one = follow(key, value, media);
      if (typeof one === 'string')
        return { why: one, ...(one === wrong(media) ? { because: 'wrong' as const } : {}) };
      follows.push(one);
    }
  }
  if (franchises.length)
    follows.push({
      kind: 'list',
      definition:
        franchises.length > 1
          ? { source: 'tmdb_union', collections: franchises }
          : { source: 'tmdb_collection', collection_id: franchises[0] },
      label: franchises.length > 1 ? count(franchises.length, 'TMDB franchise') : 'TMDB franchise',
      lost: [],
    });
  if (follows.length > 1) return { why: SEVERAL };
  const [rule] = follows;
  if (rule) {
    if (titles.tmdb_ids.length) rule.definition.include = titles.tmdb_ids;
    // what's added by hand here goes by TMDB's numbers
    if (titles.tvdb_ids.length) lost.add('tvdb_show');
    if (titles.imdb_ids.length) lost.add('imdb_id');
    // a chart is as long as it's asked to be, so it can stop where the collection does
    const most = Number(said(settings.get('limit')));
    if (lost.has('limit') && most > 0 && typeof rule.definition.limit === 'number') {
      rule.definition.limit = Math.min(rule.definition.limit, most);
      lost.delete('limit');
    }
    if (
      RANKED.test(String(rule.definition.source)) &&
      said(settings.get('collection_order')) === 'custom'
    )
      rule.ranked = true;
    return { rule: { ...rule, lost: [...new Set([...rule.lost, ...lost])] } };
  }
  const given = Object.entries(titles).filter(([, all]) => all.length);
  if (!given.length)
    return { why: 'What it’s made of isn’t in its definition', because: 'nothing' };
  return {
    rule: {
      kind: 'list',
      definition: { source: 'static', ...Object.fromEntries(given) },
      label: count(
        given.reduce((n, [, all]) => n + all.length, 0),
        'title',
      ),
      lost: [...lost],
    },
  };
}
