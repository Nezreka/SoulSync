import type { Media } from './native';

import { fields, list, type Fields } from './template';

/** what the collection packs that Kometa ships make (its defaults/ folder,
 *  2.5.5), one by one, for the ones whose titles stand in the pack itself. the
 *  others go by what's in a library: every genre there is, every studio. */

export interface Made {
  /** the pack's own word for it, as in use_<key> */
  key: string;
  /** what it's called in Plex. can differ between movies and shows */
  titles: Record<Media, string>;
  /** its title can be told from here */
  known: boolean;
  /** made for one kind of library only */
  only?: Media;
  /** the configuration leaves it out */
  off: boolean;
  settings: Record<Media, Fields>;
}

const imdb = (id: string): [string, string] => ['imdb_list', `https://www.imdb.com/list/ls${id}/`];
const mdb = (path: string): [string, string] => [
  'mdblist_list',
  `https://mdblist.com/lists/${path}`,
];
const UNIVERSES: Record<string, [string, [string, string | number], Media?]> = {
  avp: ['Alien / Predator', imdb('543971628'), 'movie'],
  arrow: ['Arrowverse', imdb('566667558')],
  askew: ['View Askewniverse', mdb('k0meta/external/15362')],
  conjuring: ['Conjuring Universe', imdb('068768438'), 'movie'],
  dca: ['DC Animated Universe', mdb('johnfawkes/dca')],
  dceu: ['DC Extended Universe', mdb('fa11en82/dc-extended-universe')],
  dcu: ['DC Universe', ['tmdb_list', 8642250]],
  fast: ['Fast & Furious', imdb('4102351575'), 'movie'],
  marvel: ['In Association With Marvel', mdb('k0meta/external/15110')],
  mcu: ['Marvel Cinematic Universe', imdb('539646485')],
  middle: ['Middle Earth', mdb('k0meta/external/46550')],
  rocky: ['Rocky / Creed', mdb('k0meta/external/9248'), 'movie'],
  trek: ['Star Trek', imdb('547463722')],
  star: ['Star Wars Universe', imdb('501373412')],
  mummy: ['Mummy Universe', mdb('k0meta/external/9249'), 'movie'],
  wizard: ['Wizarding World', mdb('k0meta/external/23683'), 'movie'],
  xmen: ['X-Men Universe', imdb('567618635')],
};
/** shows that belong together: the first one, its title, the others */
const FRANCHISES: Record<string, [string, string]> = {
  121: ['Doctor Who', '57243 1057 424 203 64073 239770'],
  253: ['Star Trek', '655 580 1855 1992 314 103516 67198 82491 85948 85949 106393'],
  549: ['Law & Order', '2734 4601 3357 32632 72496 106158 7098'],
  951: ['Archie Comics', '25641 4489 24211 9829 605 69050 79242 87539'],
  1399: ['Game of Thrones', '94997'],
  1402: ['The Walking Dead', '62286 94305 194583 211684 206586'],
  1412: ['Arrowverse', '60735 62688 62643 71663 89247'],
  1431: ['CSI', '1620 2458 122194 61811'],
  4614: ['NCIS', '17610 124271 61387 4376 157950 243006 247732 319800'],
  4629: ['Stargate', '2290 5148 72925'],
  8514: [
    "RuPaul's Drag Race",
    '200870 212798 38409 200865 67482 124045 216276 77233 92611 98888 94038 127841 67564 122692 139203 203734 108934 204701 210689 155431 106475 152261 66769',
  ],
  6357: ['The Twilight Zone', '1918 83135 16399'],
  10222: [
    'The Real Housewives',
    '34268 32390 17380 18204 65300 31493 217065 14808 136105 61868 39283 62087 76474 70612 110381 70463 67480 196592 139703 126149 59556 113333 214463 131449 216849',
  ],
  31917: ['Pretty Little Liars', '46958 79863 110531'],
  44006: ['One Chicago', '58841 62650 67993'],
  54650: ['Power', '97890 124394 119845'],
  73586: ['Yellowstone', '157744 118357 157732'],
  75219: ['9-1-1', '89393'],
  79744: ['The Rookie', '201992'],
  80748: ['FBI', '94372 121658'],
  85536: [
    'Star Wars',
    '71412 3478 105971 92830 83867 60554 82856 115036 114461 202879 114478 79093 4194 203085',
  ],
  46296: ['Spartacus', '240459'],
  108978: ['Reacher', '273207'],
  60585: ['Bosch', '153657'],
  3476: ['Inspector Morse', '44264 2343'],
  61511: ['Father Brown (2013)', '157282'],
  41956: ['Death in Paradise (2011)', '205072 244978'],
};
/** name, then where Kometa makes it: a country, or a kind of library */
const STREAMING: Record<string, [string, string?]> = {
  channel4: ['Channel 4', 'GB'],
  appletv: ['Apple TV'],
  bet: ['BET+'],
  crave: ['Crave', 'CA'],
  crunchyroll: ['Crunchyroll', 'show'],
  discovery: ['discovery+', 'show'],
  disney: ['Disney+'],
  itvx: ['ITVX', 'GB'],
  hbomax: ['HBO Max', '!CA'],
  hayu: ['hayu', 'show'],
  hulu: ['Hulu'],
  movistar: ['Movistar Plus+', 'ES'],
  atresplayer: ['Atres Player', 'ES'],
  netflix: ['Netflix'],
  now: ['NOW', 'GB'],
  paramount: ['Paramount+'],
  peacock: ['Peacock'],
  amazon: ['Prime Video'],
  amc: ['AMC+'],
  filmin: ['Filmin', 'ES'],
  youtube: ['YouTube'],
  tubi: ['tubi'],
};
const SEASONS: Record<string, [string, string]> = {
  years: ["New Year's Day", '12/26-01/04'],
  valentine: ["Valentine's Day", '02/01-02/29'],
  patrick: ["St. Patrick's Day", '03/01-03/18'],
  easter: ['Easter', '03/20-04/30'],
  mother: ["Mother's Day", '05/05-05/10'],
  memorial: ['Memorial Day', '5/18-6/7'],
  father: ["Father's Day", '06/15-06/20'],
  independence: ['Independence Day', '06/23-07/11'],
  labor: ['Labor Day', '09/01-09/10'],
  halloween: ['Halloween', '10/01-10/31'],
  veteran: ["Veteran's Day", '11/01-11/30'],
  thanksgiving: ['Thanksgiving', '11/01-11/30'],
  christmas: ['Christmas', '12/01-12/31'],
  aapi: ['Asian American & Pacific Islander Heritage Month', '04/30-05/31'],
  disabilities: ['Day of Persons with Disabilities', '12/02-12/04'],
  black_history: ['Black History Month', '02/01-03/01'],
  lgbtq: ['LGBTQ+ Pride Month', '05/31-06/30'],
  latinx: ['Latinx Heritage Month', '09/15-10/15'],
  women: ["Women's History Month", '02/28-03/31'],
};
const BASED: Record<string, string> = {
  books: 'Book',
  comics: 'Comic',
  true_story: 'True Story',
  video_games: 'Video Game',
};

const text = (v: unknown) => (typeof v === 'string' || typeof v === 'number' ? String(v) : '');
const no = (v: unknown) => v === false || /^(?:false|no)$/i.test(text(v));
const words = (v: unknown) =>
  (typeof v === 'string' ? v.split(',') : list(v)).map((s) => text(s).trim()).filter(Boolean);
/** settings a pack passes on to each of its collections */
const PASSED = [
  'limit',
  'schedule',
  'ignore_ids',
  'ignore_imdb_ids',
  'collection_order',
  'radarr_add_missing',
  'sonarr_add_missing',
  'item_radarr_tag',
  'item_sonarr_tag',
];

type Item = {
  key: string;
  name: string;
  format?: string;
  only?: Media;
  off?: boolean;
  /** Kometa puts its title in the language it's set to */
  translated?: boolean;
  settings: (media: Media) => [string, unknown][];
};
/** one of a pack's, with what the configuration says about it. "use" and
 *  "exclude" are two ways of leaving one out, and a pack has one or both */
function make(item: Item, given: Fields, uses: boolean, chosen: boolean): Made {
  const { key, name } = item;
  const own = (setting: string) => given.get(`${setting}_${key}`) ?? given.get(setting);
  const use = given.get(`use_${key}`);
  const include = words(given.get('include'));
  const left =
    (uses && (use === undefined || use === null ? no(given.get('use_all')) : no(use))) ||
    (chosen &&
      (words(given.get('exclude')).some((x) => x === key || x === name) ||
        (include.length > 0 && !include.includes(key))));
  const called = text(given.get(`name_${key}`));
  const format =
    text(given.get('name_format')) ||
    text(given.get('title_format')) ||
    item.format ||
    '<<key_name>>';
  const language = text(given.get('language'));
  const titled = (media: Media) =>
    called ||
    text(own('emoji')) +
      format
        .replaceAll('<<key_name>>', name)
        .replaceAll('<<library_type>>', media)
        .replace(/<<library_(?:typeU|translationU)>>/g, media === 'movie' ? 'Movie' : 'Show');
  const titles = { movie: titled('movie'), show: titled('show') };
  const settings = (media: Media): Fields => {
    const out: Fields = new Map(item.settings(media));
    for (const setting of PASSED) if (own(setting) != null) out.set(setting, own(setting));
    return out;
  };
  return {
    key,
    titles,
    known:
      Boolean(called) ||
      (!titles.movie.includes('<<') &&
        !(item.translated && language && !/^(?:default|en)$/i.test(language)) &&
        !given.has('key_name_override') &&
        !given.has('title_override')),
    ...(item.only ? { only: item.only } : {}),
    off: Boolean(item.off || left),
    settings: { movie: settings('movie'), show: settings('show') },
  };
}

/** a pack's lists for one of its collections: the configuration's own ones
 *  stand in for the pack's */
function lists(key: string, given: Fields, usual?: [string, unknown]): [string, unknown][] {
  const own = ['imdb_list', 'mdblist_list', 'tmdb_list']
    .map((kind): [string, unknown] => [kind, given.get(`${kind}_${key}`)])
    .filter(([, v]) => v != null);
  return own.length ? own : usual ? [usual] : [];
}
/** with what the configuration takes out of a pack or adds to it */
function keys(own: Record<string, unknown>, given: Fields): [string, string | undefined][] {
  const out = words(given.get('remove_data'));
  const added = [...fields(given.get('append_data'))].map(([k, v]): [string, string] => [
    k,
    text(v),
  ]);
  return [
    ...Object.keys(own)
      .filter((k) => !out.includes(k) && !added.some(([a]) => a === k))
      .map((k): [string, undefined] => [k, undefined]),
    ...added.filter(([, v]) => v),
  ];
}
const LABELLED: [string, unknown][] = [['smart_label', 'title.asc']];

type Expand = (given: Fields) => Made[];
const EXPAND: Record<string, Expand> = {
  universe: (given) =>
    keys(UNIVERSES, given).map(([key, added]) => {
      const [name, usual, only] = UNIVERSES[key] ?? [added!];
      return make(
        {
          key,
          name: added ?? name,
          only,
          settings: () => [...lists(key, given, usual), ['collection_order', 'custom']],
        },
        given,
        true,
        true,
      );
    }),
  imdb: (given) =>
    [
      ['popular', 'IMDb Popular'],
      ['top', 'IMDb Top 250'],
      ['lowest', 'IMDb Lowest Rated'],
    ].map(([key, name]) =>
      make(
        {
          key,
          name,
          translated: true,
          only: key === 'lowest' ? 'movie' : undefined,
          settings: (media) => [
            ['imdb_chart', key === 'lowest' ? 'lowest_rated' : `${key}_${media}s`],
            ['collection_order', 'custom'],
          ],
        },
        given,
        true,
        false,
      ),
    ),
  tmdb: (given) =>
    (
      [
        ['popular', 'TMDb Popular', 'popular'],
        ['top', 'TMDb Top Rated', 'top_rated'],
        ['trending', 'TMDb Trending', 'trending_weekly'],
        ['airing', 'TMDb Airing Today', 'airing_today', 'show'],
        ['air', 'TMDb On The Air', 'on_the_air', 'show'],
      ] as [string, string, string, Media?][]
    ).map(([key, name, chart, only]) =>
      make(
        {
          key,
          name,
          only,
          translated: true,
          settings: () => [
            ['tmdb_' + chart, given.get(`limit_${key}`) ?? given.get('limit') ?? 100],
            ['collection_order', 'custom'],
          ],
        },
        given,
        true,
        false,
      ),
    ),
  basic: (given) =>
    (
      [
        ['released', 'Newly Released'],
        ['episodes', 'New Episodes', 'show'],
      ] as [string, string, Media?][]
    ).map(([key, name, only]) =>
      make(
        { key, name, only, translated: true, settings: () => [['smart_filter', new Map()]] },
        given,
        true,
        false,
      ),
    ),
  streaming: (given) => {
    const region = text(given.get('region')).toUpperCase() || 'US';
    return Object.entries(STREAMING).map(([key, [name, where = '']]) =>
      make(
        {
          key,
          name,
          format: '<<key_name>> <<library_typeU>>s',
          translated: true,
          only: where === 'show' ? 'show' : undefined,
          off: where === '!CA' ? region === 'CA' : /^[A-Z]{2}$/.test(where) && where !== region,
          settings: () => LABELLED,
        },
        given,
        true,
        true,
      ),
    );
  },
  seasonal: (given) =>
    keys(SEASONS, given).map(([key, added]) =>
      make(
        {
          key,
          name: added ?? SEASONS[key][0],
          format: '<<key_name>> <<library_typeU>>s',
          translated: true,
          only: 'movie',
          settings: () => [
            ...LABELLED,
            ...(added ? [] : [['schedule', `range(${SEASONS[key][1]})`] as [string, unknown]]),
          ],
        },
        given,
        true,
        true,
      ),
    ),
  based: (given) =>
    Object.entries(BASED).map(([key, name]) =>
      make(
        {
          key,
          name,
          format: 'Based on a <<key_name>>',
          translated: true,
          settings: () => LABELLED,
        },
        given,
        true,
        true,
      ),
    ),
  // for movies it's one for each franchise there is, and those have no list here
  franchise: (given) =>
    keys(FRANCHISES, given).map(([key, added]) => {
      const more = fields(given.get('append_addons')).get(key);
      const less = words(fields(given.get('remove_addons')).get(key));
      const ids = [key, ...words(FRANCHISES[key]?.[1].split(' ')), ...words(more)];
      return make(
        {
          key,
          name: added ?? FRANCHISES[key][0],
          only: 'show',
          off: no(given.get('build_collection')),
          settings: () => [['tmdb_show', [...new Set(ids)].filter((id) => !less.includes(id))]],
        },
        given,
        false,
        true,
      );
    }),
};

/** Plex filters of its own: it goes on filling them without anybody */
const SMART =
  'genre studio network decade year actor director producer writer resolution audio_language subtitle_language content_rating_us content_rating_uk content_rating_de content_rating_au content_rating_nz content_rating_cs content_rating_mal'.split(
    ' ',
  );
const bare = (ref: string) =>
  ref
    .replace(/\.ya?ml$/i, '')
    .split('/')
    .at(-1)!
    .toLowerCase();

/** the collections of one of Kometa's packs. none: they can't be told from here */
export function expand(ref: string, given: Fields): Made[] {
  const pack = bare(ref);
  if (!Object.hasOwn(EXPAND, pack) || /^movie\/franchise$/i.test(ref)) return [];
  // another set altogether: what's in it is read when it runs
  return given.has('data') ? [] : EXPAND[pack](given);
}

/** what becomes of a pack, in a sentence */
export function packNote(ref: string, overlay: boolean) {
  const pack = bare(ref);
  if (overlay || pack === 'playlist' || pack === 'templates') return undefined;
  if (pack === 'franchise')
    return 'For movies: one for each franchise in your library. SoulSync knows those by what’s in them, once it has compared with Plex.';
  if (Object.hasOwn(EXPAND, pack))
    return 'Its collections are listed one by one under “What’s in it”.';
  if (SMART.includes(pack))
    return 'Smart collections. Plex keeps filling them by itself, with Kometa or without.';
  return undefined;
}

/** which kind a library is, as far as its packs and its name say. only until
 *  it's compared: Plex knows */
export function kindOfLibrary(name: string, config: Fields): Media | undefined {
  const packs = list(config.get('collection_files')).map((f) => text(fields(f).get('default')));
  if (packs.some((p) => /^movie\/|^(?:seasonal|director|producer|writer)$/.test(p))) return 'movie';
  if (packs.some((p) => /^show\/|^network$/.test(p))) return 'show';
  if (config.has('radarr') !== config.has('sonarr')) return config.has('radarr') ? 'movie' : 'show';
  if (/\b(?:tv|shows?|series|anime|serien)\b/i.test(name)) return 'show';
  if (/\b(?:movies?|films?|filme|kino|cinema)\b/i.test(name)) return 'movie';
  return undefined;
}
