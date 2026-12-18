import { parseDocument } from 'yaml';

import type { Source } from './files';

import { ReviewError } from './errors';

type Fields = Map<string, unknown>;
const fields = (value: unknown): Fields => (value instanceof Map ? value : new Map());
const list = (value: unknown): unknown[] =>
  value == null ? [] : Array.isArray(value) ? value : [value];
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

export interface Entry {
  file: string;
  library: string;
  name: string;
  kind: Kind;
  matchable: boolean;
  state: 'Referenced' | 'Disabled' | 'Archived' | 'Unreferenced';
  schedules: string[];
  keys: string[];
  unknown: string[];
  notes: string[];
}
export interface Report {
  config: string;
  files: number;
  entries: Entry[];
  issues: { file: string; key: string; reason: string }[];
}
export interface PlexCollection {
  name: string;
  section: string;
  server_id: string;
  managed: boolean;
  smart?: boolean;
  count: number;
}

function safeLabel(value: string) {
  // Never serialize URLs, substitution expressions or credential-bearing labels.
  return /:\/\/|[?&=]|token|password|api[_-]?key|secret|<<|\$\{|\p{Cc}/iu.test(value)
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
function parse(text: string) {
  const doc = parseDocument(text, { prettyErrors: false, strict: true });
  if (doc.errors.length || doc.warnings.length) return null;
  const value: unknown = doc.toJS({ mapAsMap: true, maxAliasCount: 0 });
  return value instanceof Map ? fields(value) : null;
}

export function analyze(sources: Source[]): Report {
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
    issues: [],
  };
  let work = 0;
  function step() {
    if (++work > 30000)
      throw new ReviewError('Too many references or definitions. Select a smaller configuration.');
  }
  function issue(file: string, key: string, reason: string) {
    step();
    report.issues.push({ file: safeLabel(file), key: safeLabel(key), reason });
  }
  const docs = new Map<string, Fields>();
  for (const { path, text } of sources) {
    let data: Fields | null;
    try {
      data = parse(text);
    } catch {
      data = null;
    }
    if (data) docs.set(path, data);
    else
      issue(
        path,
        'YAML',
        'Could not read a unique mapping. Check syntax, duplicate keys, tags and aliases.',
      );
  }
  const main = docs.get(root.path);
  if (!main || !(main.get('libraries') instanceof Map || main.has('playlist_files'))) {
    throw new ReviewError(
      'Cannot read the main configuration. Check libraries, duplicate keys, tags and aliases.',
    );
  }
  const used = new Set<string>();
  const indexed = new Set<string>();
  function resolve(ref: Fields, file: string, key: string) {
    if (
      ['file', 'folder', 'default', 'pmm', 'url', 'git', 'repo'].filter((k) => ref.has(k)).length >
      1
    ) {
      issue(file, key, 'Multiple source types. Check the reference.');
      return [];
    }
    const folder = ref.has('folder');
    const bundled = ref.has('default') || ref.has('pmm');
    const raw = ref.get('file') ?? ref.get('folder') ?? ref.get('default') ?? ref.get('pmm');
    if (typeof raw !== 'string' || !raw.trim() || /[:\\]|(?:^|\/)\.\.(?:\/|$)|<<|\$\{/.test(raw)) {
      issue(file, key, 'External, variable or invalid source. No remote files were fetched.');
      return [];
    }
    let target = raw.replace(/^(?:\.\/|\/?config\/)/, '').replace(/\/$/, '');
    if (bundled) target = 'defaults/' + target.replace(/\.ya?ml$/i, '');
    if (!target || target.startsWith('/')) {
      issue(file, key, 'Map this absolute path into the selected folder.');
      return [];
    }
    const path = prefix + target;
    const files = [...docs.keys()].filter((p) =>
      folder
        ? p.startsWith(path + '/') && !p.slice(path.length + 1).includes('/')
        : p === path || p === path + '.yml' || p === path + '.yaml',
    );
    if (bundled && !files.length && !target.slice('defaults/'.length).includes('/')) {
      for (const name of docs.keys()) {
        if (
          name.startsWith(prefix + 'defaults/') &&
          name.replace(/\.ya?ml$/i, '').endsWith('/' + target.slice('defaults/'.length))
        )
          files.push(name);
      }
    }
    if (!files.length || (!folder && files.length !== 1)) {
      issue(
        file,
        key,
        (bundled ? 'Bundled default' : 'Local source') +
          ' missing or ambiguous · ' +
          safeLabel(target),
      );
      return [];
    }
    return files;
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
    const templates = [fields(data.get('templates'))];
    if (reference && data.has('external_templates')) {
      for (const ext of list(data.get('external_templates'))) {
        step();
        for (const path of resolve(fields(ext), file, 'external_templates')) {
          templates.push(fields(docs.get(path)?.get('templates')));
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
      const merged: Fields = new Map();
      const notes: string[] = [];
      if (!(body instanceof Map)) notes.push('Invalid or empty definition');
      for (const call of list(explicit.get('template'))) {
        step();
        const template = typeof call === 'string' ? call : fields(call).get('name');
        const found = templates.filter((t) => typeof template === 'string' && t.has(template));
        if (found.length !== 1) {
          notes.push('Missing or ambiguous template');
          continue;
        }
        const source = fields(found[0].get(String(template)));
        for (const [k, v] of source) {
          step();
          if (!merged.has(k)) merged.set(k, v);
        }
        notes.push('Template keys only · verify variables and conditions');
      }
      for (const [k, v] of explicit) {
        step();
        if (typeof k === 'string') merged.set(k, v);
        else notes.push('Invalid property name');
      }
      const title = merged.get('name') ?? name;
      const display = typeof title === 'string' ? safeLabel(title) : '[redacted]';
      const keys = [...merged.keys()].map(String);
      const unknown = keys.filter((k) => !known.has(k)).map(safeLabel);
      if (reference?.has('template_variables')) notes.push('File variables need review');
      if (merged.has('template') && merged.has('name')) notes.push('Verify the rendered title');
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
      if (kind === 'collections' && !activeKeys.some((k) => builders.has(k)))
        notes.push('No recognized builder');
      if (unknown.length) notes.push('Unrecognized settings');
      report.entries.push({
        file: safeLabel(file),
        library: safeLabel(library),
        name: display,
        matchable:
          !!display &&
          body instanceof Map &&
          !merged.has('template') &&
          !reference?.has('template_variables'),
        kind,
        state,
        schedules,
        keys: activeKeys,
        unknown,
        notes,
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
        for (const file of resolve(ref, root.path, label)) {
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
          'Review in Kometa. No settings or operations applied.',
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
    if (!kinds.some((k) => doc.has(k))) issue(file, 'YAML', 'No recognized definition sections.');
  }
  return report;
}
