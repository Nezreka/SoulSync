import { LineCounter, parseDocument } from 'yaml';

import type { Source } from './files';

import { isBuiltin, similarPack } from './builtins';
import { ReviewError } from './errors';
import { Budget, fields, fill, list, type Fields, type Template } from './template';

const kinds = [
  'collections',
  'dynamic_collections',
  'playlists',
  'overlays',
  'metadata',
  'templates',
] as const;
type Kind = (typeof kinds)[number];
const sections: Record<string, Kind[]> = {
  collection_files: ['collections', 'dynamic_collections'],
  metadata_files: ['metadata'],
  metadata_path: ['collections', 'dynamic_collections', 'metadata'],
  overlay_files: ['overlays'],
  overlay_path: ['overlays'],
  playlist_files: ['playlists'],
};
const builders = new Set([
  'plex_all',
  'plex_search',
  'smart_filter',
  'smart_url',
  'tmdb_list',
  'tmdb_collection',
  'tmdb_discover',
  'tmdb_movie',
  'tmdb_show',
  'imdb_list',
  'imdb_search',
  'imdb_id',
  'trakt_list',
  'mdblist_list',
  'letterboxd_list',
  'plex_collection',
  'plex_pilots',
  'plex_watchlist',
  'tvdb_show',
  'anidb_id',
  'mal_list',
  'type',
]);
const known = new Set([
  ...builders,
  'name',
  'template',
  'schedule',
  'sync_mode',
  'sort_title',
  'summary',
  'minimum_items',
  'url_poster',
  'file_poster',
  'url_background',
  'file_background',
  'visible_home',
  'visible_library',
  'visible_shared',
  'collection_mode',
  'collection_order',
  'builder_level',
  'libraries',
  'sync_to_users',
  'limit',
  'filters',
  'enabled',
  'overlay',
  'variables',
  'default',
  'optional',
  'key_name_override',
  'include',
  'exclude',
  'addons',
  'data',
  'title_format',
]);

/** Kometa builders Collection Studio has a twin for (list_sources.py) */
const TWINS: Record<string, string> = {
  tmdb_collection: 'TMDB franchise',
  tmdb_list: 'TMDB list',
  imdb_list: 'IMDb list',
  trakt_list: 'Trakt list',
  mdblist_list: 'MDBList list',
};
/** settings a Studio collection has too. any other one would be lost */
const CARRIED = new Set(['name', 'summary', 'sync_mode', 'collection_order', 'url_poster']);
/** how a definition gets its settings. it isn't one of them */
const HOW = new Set(['template', 'variables']);

export interface Entry {
  file: string;
  library: string;
  name: string;
  kind: Kind;
  /** its title can be told from here */
  matchable: boolean;
  /** a template or a variable is behind it, so a match on its title is
   *  something to confirm */
  confirm: boolean;
  state: 'Referenced' | 'Disabled' | 'Archived' | 'Unreferenced';
  schedules: string[];
  keys: string[];
  unknown: string[];
  /** template settings it leaves alone: their variable is optional and not given */
  unused: string[];
  /** settings only a Kometa run decides */
  unsure: string[];
  notes: string[];
  /** what Collection Studio could make of it. ready: all of it. partly: the
   *  list, without the settings in `lost`. check: which lists it's made of
   *  can't be told from here. none: Kometa's to run */
  move: 'ready' | 'partly' | 'check' | 'none';
  twin?: string;
  lost: string[];
}
/** missing: give it. unreadable: it's here but its YAML is broken. ambiguous:
 *  two files fit. remote: on another site. builtin: Kometa ships it. unknown: asked for as built in,
 *  but Kometa doesn't ship one by that name. unsupported: only Kometa can tell */
export type SourceStatus =
  | 'found'
  | 'missing'
  | 'unreadable'
  | 'ambiguous'
  | 'remote'
  | 'builtin'
  | 'unknown'
  | 'unsupported';

/** one thing the configuration reads, asked for once however often it's used */
export interface SourceNeed {
  id: number;
  label: string;
  kind: 'file' | 'folder' | 'builtin' | 'link';
  status: SourceStatus;
  /** where it's asked for: "config.yml → TV Shows.collection_files[0]" */
  refs: string[];
  /** YAML files it brought in */
  files: number;
  /** the pack of ours closest to a built-in one */
  similar?: string;
}

/** what the screen needs to fill a source in, and the report never carries:
 *  its real path or address can name a private host */
export interface Wanted {
  id: number;
  /** where an upload goes for the references to find it */
  target: string;
  folder: boolean;
  /** an address with no key in it, safe to show and to fetch when asked */
  url?: string;
}

/** problem: something is wrong. review: fine, but this review doesn't act on it */
export interface Issue {
  level: 'problem' | 'review';
  file: string;
  key: string;
  reason: string;
}
export interface Report {
  config: string;
  files: number;
  entries: Entry[];
  sources: SourceNeed[];
  issues: Issue[];
}
export interface PlexCollection {
  name: string;
  section: string;
  server_id: string;
  managed: boolean;
  smart?: boolean;
  /** Kometa's own label is on it */
  kometa?: boolean;
  count: number;
}

function safeLabel(value: string) {
  // Never serialize URLs, substitution expressions or credential-bearing labels.
  // "&" and a closing "?" are ordinary in a title (War & Politics, What If...?):
  // what carries a key is the "=" of a query, or a "?" with something behind it
  return /:\/\/|=|\?[\p{L}\p{N}_[%]|token|password|api[_-]?key|secret|<<|\$\{|\p{Cc}/iu.test(value)
    ? '[redacted]'
    : value.length > 512
      ? '[redacted]'
      : value;
}
function schedule(value: unknown) {
  return list(value)
    .slice(0, 25)
    .map((s) =>
      typeof s === 'string' &&
      /^(?:(?:daily|never|hourly|weekly|monthly|yearly|range|all|non_existing|non_existing_or_changed|change|once|day|week|month|year)(?:\([a-z0-9, /:-]+\))?[\s,]*)$/i.test(
        s.slice(0, 200),
      )
        ? safeLabel(s.slice(0, 200))
        : 'Custom schedule (review YAML)',
    );
}
// the parser's own words quote the file. these don't
const YAML_ERRORS: Record<string, string> = {
  DUPLICATE_KEY: 'The same key appears twice',
  BAD_INDENT: 'The indentation is off',
  TAB_AS_INDENT: 'A tab is used for indentation. YAML needs spaces',
  MISSING_CHAR: 'A closing quote or bracket is missing',
  BLOCK_AS_IMPLICIT_KEY: 'A key is missing its colon or its line break',
  MULTILINE_IMPLICIT_KEY: 'A key runs over more than one line',
  MULTIPLE_DOCS: 'The file holds more than one document',
  TAG_RESOLVE_FAILED: 'It uses a tag this review can’t read',
};
function parse(text: string): Fields | string {
  const lineCounter = new LineCounter();
  const doc = parseDocument(text, { prettyErrors: false, strict: true, lineCounter });
  const bad = doc.errors[0] ?? doc.warnings[0];
  if (bad) {
    const { line, col } = lineCounter.linePos(bad.pos[0]);
    return `${YAML_ERRORS[bad.code] ?? 'The YAML doesn’t read here'} (line ${line}, column ${col}).`;
  }
  let value: unknown;
  try {
    value = doc.toJS({ mapAsMap: true, maxAliasCount: 0 });
  } catch {
    return 'It uses YAML aliases (*name), which this review doesn’t follow.';
  }
  return value instanceof Map ? fields(value) : 'It isn’t a set of named settings.';
}

/** the parts of a path that say where: "/config/x", "C:\\kometa\\x" and "../x"
 *  all get a place inside the review, so any of them can be filled in */
function placeFor(raw: string) {
  const parts = raw
    .replaceAll('\\', '/')
    .replace(/^[a-z]:/i, '')
    .replace(/^(?:\.\/|\/?config\/)/, '')
    .split('/')
    .filter((p) => p && p !== '.')
    .map((p) => (p === '..' ? '_outside' : p));
  return parts.join('/').normalize('NFC');
}
const COMMUNITY = 'https://raw.githubusercontent.com/Kometa-Team/Community-Configs/master/';
/** an address worth showing: https, and nothing in it that could be a key */
function openURL(raw: string) {
  try {
    const url = new URL(raw);
    const plain =
      url.protocol === 'https:' && !url.username && !url.password && !url.search && !url.hash;
    return { plain, place: ('remote/' + url.host + url.pathname).replace(/\/+$/, ''), url };
  } catch {
    return null;
  }
}

export function analyze(sources: Source[]): Report {
  return review(sources).report;
}

export function review(sources: Source[]): { report: Report; wanted: Wanted[] } {
  const candidates = sources.filter((s) => /(^|\/)config\.ya?ml$/i.test(s.path));
  if (!candidates.length)
    throw new ReviewError('Include config.yml or config.yaml and its referenced files.');
  const depth = Math.min(...candidates.map((s) => s.path.split('/').length));
  const roots = candidates.filter((s) => s.path.split('/').length === depth);
  if (roots.length !== 1)
    throw new ReviewError('Multiple main configurations. Select one configuration folder.');
  const root = roots[0];
  const prefix = root.path.slice(0, root.path.lastIndexOf('/') + 1);
  const report: Report = {
    config: safeLabel(root.path),
    files: sources.length,
    entries: [],
    sources: [],
    issues: [],
  };
  const wanted: Wanted[] = [];
  const budget = new Budget();
  const asked = new Map<string, SourceNeed>();
  let work = 0;
  function step() {
    if (++work > 30000)
      throw new ReviewError('Too many references or definitions. Select a smaller configuration.');
  }
  function issue(file: string, key: string, reason: string, level: Issue['level'] = 'problem') {
    step();
    report.issues.push({ level, file: safeLabel(file), key: safeLabel(key), reason });
  }
  /** the same file asked for in ten places is one line with ten references */
  function need(
    place: { kind: SourceNeed['kind']; key: string; label: string; status: SourceStatus },
    from: string,
    more: { files?: number; similar?: string; want?: Omit<Wanted, 'id'> } = {},
  ) {
    const key = place.kind + ':' + place.key;
    let source = asked.get(key);
    if (!source) {
      source = {
        id: report.sources.length,
        label: safeLabel(place.label),
        kind: place.kind,
        status: place.status,
        refs: [],
        files: more.files ?? 0,
        ...(more.similar ? { similar: more.similar } : {}),
      };
      asked.set(key, source);
      report.sources.push(source);
      if (more.want) wanted.push({ id: source.id, ...more.want });
    }
    if (!source.refs.includes(from)) source.refs.push(from);
  }
  const docs = new Map<string, Fields>();
  const broken = new Set<string>();
  for (const { path, text } of sources) {
    const data = parse(text);
    if (typeof data !== 'string') docs.set(path, data);
    else {
      broken.add(path);
      issue(path, 'YAML', data);
    }
  }
  const main = docs.get(root.path);
  if (!main || !(main.get('libraries') instanceof Map || main.has('playlist_files'))) {
    const why = report.issues.find((i) => broken.has(root.path) && i.file === report.config);
    throw new ReviewError(
      'Cannot read the main configuration. ' +
        (why?.reason ?? 'It needs a libraries or playlist_files section.'),
    );
  }
  const used = new Set<string>();
  const indexed = new Set<string>();
  function resolve(ref: Fields, file: string, key: string, overlay = false): string[] {
    const from = safeLabel(file) + ' → ' + safeLabel(key);
    const types = ['file', 'folder', 'default', 'pmm', 'url', 'git', 'repo'].filter((k) =>
      ref.has(k),
    );
    if (types.length > 1) {
      issue(file, key, 'It names more than one source. Kometa reads one per entry.');
      return [];
    }
    let type = types[0];
    let raw = ref.get(type);
    if (typeof raw !== 'string' || !raw.trim()) {
      issue(file, key, 'It doesn’t name a source.');
      return [];
    }
    raw = raw.trim();
    let name = raw as string;
    if (type === 'git' && name.startsWith('PMM/')) {
      type = 'default';
      name = name.slice(4);
    }
    if (/<<|\$\{/.test(name)) {
      need({ kind: 'file', key: name, label: name, status: 'unsupported' }, from);
      return [];
    }
    const bundled = type === 'default' || type === 'pmm';
    const folder = type === 'folder';
    const link = type === 'url' || type === 'git' || type === 'repo';
    let target: string;
    let url: string | undefined;
    if (link) {
      const address =
        type === 'url'
          ? name
          : type === 'git'
            ? COMMUNITY + name.replace(/\.ya?ml$/i, '') + '.yml'
            : '';
      const open = address ? openURL(address) : null;
      if (type === 'url' && !open) {
        issue(file, key, 'Its address isn’t a web address.');
        return [];
      }
      target = open?.place ?? 'remote/repo/' + placeFor(name);
      if (open?.plain) url = open.url.href;
    } else {
      target = placeFor(name);
      if (bundled) target = 'defaults/' + target.replace(/\.ya?ml$/i, '');
    }
    if (!target || target.length > 400) {
      issue(file, key, 'It doesn’t name a source.');
      return [];
    }
    const path = prefix + target;
    const here = (p: string) =>
      folder
        ? p.startsWith(path + '/') && !p.slice(path.length + 1).includes('/')
        : p === path || p === path + '.yml' || p === path + '.yaml';
    const files = [...docs.keys()].filter(here);
    const bare = target.slice('defaults/'.length);
    if (bundled && !files.length && !bare.includes('/')) {
      for (const own of docs.keys()) {
        if (
          own.startsWith(prefix + 'defaults/') &&
          own.replace(/\.ya?ml$/i, '').endsWith('/' + bare)
        )
          files.push(own);
      }
    }
    const one = folder || files.length === 1;
    const status: SourceStatus =
      files.length && one
        ? 'found'
        : files.length
          ? 'ambiguous'
          : [...broken].some(here)
            ? 'unreadable'
            : bundled
              ? isBuiltin(bare, overlay)
                ? 'builtin'
                : 'unknown'
              : link
                ? 'remote'
                : 'missing';
    // addresses stay out of the report: it gets shared. the screen reads Wanted.url
    const label = type === 'url' ? 'Web address' : bundled ? bare : name;
    need(
      {
        kind: bundled ? 'builtin' : link ? 'link' : folder ? 'folder' : 'file',
        key: (overlay && bundled ? 'overlay ' : '') + target,
        label,
        status,
      },
      from,
      {
        files: one ? files.length : 0,
        similar: bundled ? similarPack(bare, overlay) : undefined,
        want: bundled ? undefined : { target: path, folder, url },
      },
    );
    return status === 'found' ? files : [];
  }
  function inspect(
    file: string,
    library: string,
    kind: Kind,
    inherited: string[],
    reference?: Fields,
  ) {
    step();
    const data = docs.get(file)!;
    const block = data.get(kind);
    if (block === undefined) return;
    if (!(block instanceof Map)) {
      issue(file, kind, 'Expected a named mapping.');
      return;
    }
    const id = JSON.stringify([file, kind]);
    if (reference) used.add(id);
    // null: two of them share the name
    const templates = new Map<string, Template | null>();
    const offer = (from: unknown, given: Fields) => {
      for (const [name, body] of fields(from))
        templates.set(
          String(name),
          templates.has(String(name)) ? null : { body: fields(body), given },
        );
    };
    offer(data.get('templates'), new Map());
    if (reference && data.has('external_templates')) {
      for (const ext of list(data.get('external_templates'))) {
        step();
        for (const path of resolve(fields(ext), file, 'external_templates')) {
          offer(docs.get(path)?.get('templates'), fields(fields(ext).get('template_variables')));
          used.add(JSON.stringify([path, 'templates']));
        }
      }
    }
    for (const [key, body] of fields(block)) {
      step();
      if (typeof key !== 'string' && typeof key !== 'number') {
        issue(file, kind, 'Invalid definition key');
        continue;
      }
      const name = String(key);
      const record = JSON.stringify([file, library, kind, name]);
      if (indexed.has(record)) {
        issue(file, kind + '.' + name, 'Repeated reference. Check variables and execution order.');
        continue;
      }
      indexed.add(record);
      const explicit = fields(body);
      const notes: string[] = [];
      if (!(body instanceof Map)) notes.push('Invalid or empty definition');
      const own: Fields = new Map();
      for (const [k, v] of explicit) {
        step();
        if (typeof k === 'string') own.set(k, v);
        else notes.push('Invalid property name');
      }
      const variables = reference?.has('template_variables') ?? false;
      const filled = fill(name, own, templates, fields(reference?.get('template_variables')), {
        library,
        budget,
        loose: kind === 'dynamic_collections',
      });
      const merged: Fields = new Map([...filled.set, ...filled.unsure]);
      if (filled.missing) notes.push('Missing or ambiguous template');
      const templated = own.has('template');
      const named = merged.get('name') ?? name;
      const title = typeof named === 'string' ? named : typeof named === 'number' ? `${named}` : '';
      const literal = !filled.unsure.has('name') && title !== '' && !/<<|\$\{/.test(title);
      const display = safeLabel(literal ? title : name);
      if (!literal) notes.push('Kometa puts its title together when it runs');
      const keys = [...merged.keys()].map(String);
      const unknown = keys.filter((k) => !known.has(k)).map(safeLabel);
      const unsure = [...filled.unsure.keys()].map(safeLabel);
      if (variables && !templated) notes.push('File variables need review');
      if (unsure.length || filled.blind) notes.push('Some of it is only settled when Kometa runs');
      const disabled =
        inherited.some((s) => s.endsWith('· never')) ||
        merged.get('schedule') === 'never' ||
        [reference?.get('enabled'), merged.get('enabled')].some(
          (v) => v === false || v === 'false',
        );
      const archived = /(^|\/)(?:archived?|backups?)(\/|$)/i.test(file);
      if (disabled && !reference) notes.push('Disabled by configuration');
      const state =
        disabled && reference
          ? 'Disabled'
          : reference
            ? 'Referenced'
            : archived
              ? 'Archived'
              : 'Unreferenced';
      if (archived && reference) notes.push('Referenced from an archive folder');
      const schedules = [
        ...inherited,
        ...schedule(merged.get('schedule')).map((s) => 'Definition · ' + s),
      ];
      const activeKeys = keys.filter((k) => known.has(k));
      if (kind === 'collections' && !filled.blind && !activeKeys.some((k) => builders.has(k)))
        notes.push('No recognized builder');
      if (unknown.length) notes.push('Unrecognized settings');
      // the lists it's certainly made of, and the ones a run adds or doesn't
      const made = [...filled.set.keys()].filter((k) => builders.has(k));
      const maybe = [...filled.unsure.keys()].filter((k) => builders.has(k));
      const source = made[0] ?? maybe.find((k) => TWINS[k]);
      const twin = source ? TWINS[source] : undefined;
      const lost = twin
        ? keys.filter((k) => !builders.has(k) && !CARRIED.has(k) && !HOW.has(k)).map(safeLabel)
        : [];
      const open = maybe.length > 0 || filled.blind;
      // two lists, or one only Kometa has, are Kometa's whatever else is in it
      const movable =
        kind === 'collections' &&
        state === 'Referenced' &&
        made.length < 2 &&
        (made.length ? Boolean(twin) : open && (Boolean(twin) || filled.blind));
      const move = !movable
        ? 'none'
        : open
          ? 'check'
          : lost.length || unsure.length || (variables && !templated)
            ? 'partly'
            : 'ready';
      report.entries.push({
        file: safeLabel(file),
        library: safeLabel(library),
        name: display,
        matchable: literal && !!display && body instanceof Map,
        confirm: templated || variables,
        kind,
        state,
        schedules,
        keys: activeKeys,
        unknown,
        unused: filled.unused.map(safeLabel),
        unsure,
        notes,
        move,
        ...(movable && twin ? { twin } : {}),
        lost: movable ? lost : [],
      });
    }
  }
  function walk(config: Fields, library: string) {
    const base = schedule(config.get('enabled') === false ? 'never' : config.get('schedule')).map(
      (s) => 'Library · ' + s,
    );
    for (const [key, kindsForRef] of Object.entries(sections)) {
      for (const [i, item] of list(config.get(key)).entries()) {
        step();
        const ref = fields(item);
        const label = (library ? library + '.' : '') + key + '[' + i + ']';
        const inherited = [...base, ...schedule(ref.get('schedule')).map((s) => 'File · ' + s)];
        for (const file of resolve(ref, root.path, label, key.startsWith('overlay'))) {
          step();
          const data = docs.get(file)!;
          if (!kindsForRef.some((k) => data.has(k)))
            issue(file, label, 'No corresponding definitions found.');
          for (const kind of kindsForRef) inspect(file, library, kind, inherited, ref);
          if (data.has('templates')) used.add(JSON.stringify([file, 'templates']));
        }
      }
    }
    for (const key of [
      'operations',
      'settings',
      'report_path',
      'remove_overlays',
      'reset_overlays',
    ]) {
      if (config.has(key))
        issue(
          root.path,
          (library ? library + '.' : '') + key,
          'Kometa runs this itself. This review doesn’t read or apply it.',
          'review',
        );
    }
  }
  for (const [name, config] of fields(main.get('libraries'))) {
    if (typeof name !== 'string' || !(config instanceof Map))
      issue(root.path, 'libraries', 'Invalid library configuration.');
    else walk(config, name);
  }
  walk(main, '');
  for (const [file, doc] of docs) {
    if (file === root.path) continue;
    for (const kind of kinds) {
      const referenced = used.has(JSON.stringify([file, kind]));
      if (!referenced || kind === 'templates')
        inspect(file, '', kind, [], referenced ? new Map() : undefined);
    }
    if (!kinds.some((k) => doc.has(k)))
      issue(file, 'YAML', 'It holds no collections, playlists, overlays or templates.', 'review');
  }
  return { report, wanted };
}
