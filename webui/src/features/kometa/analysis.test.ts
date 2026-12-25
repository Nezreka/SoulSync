import { strToU8, zipSync } from 'fflate';
import { File as NodeFile } from 'node:buffer';
import { it, expect } from 'vitest';

import { analyze } from './analysis';
import { readSources } from './files';
import { match, NONE } from './match';

const root = {
  path: 'config.yml',
  text: 'libraries:\n  Movies:\n    schedule: weekly(sunday)\n    collection_files:\n      - folder: config/local\n        schedule: yearly(12/25)\n      - default: missing\n      - pmm: charts\n      - url: https://example.com/private',
};
const local = {
  path: 'local/action.yml',
  text: 'collections:\n  Action: {plex_all: true}\n  Off: {schedule: never}\n  Custom: {template: {name: Base}, mystery: private}\ntemplates:\n  Base: {trakt_list: private, schedule: daily}',
};
const fixture = [
  root,
  local,
  { path: 'archive/x.yaml', text: 'collections: {Old: {}}' },
  { path: 'defaults/charts.yml', text: 'dynamic_collections: {Charts: {type: genre}}' },
];
it('inventories by source, inherits template keys, and keeps provider data local', () => {
  const report = analyze(fixture);
  expect(report.entries.map((e) => e.state)).toEqual([
    'Referenced',
    'Disabled',
    'Referenced',
    'Referenced',
    'Referenced',
    'Archived',
  ]);
  expect(report.entries[2].schedules).toEqual([
    'Library · weekly(sunday)',
    'File · yearly(12/25)',
    'Definition · daily',
  ]);
  expect(report.entries[2].unknown).toEqual(['mystery']);
  expect(report.entries[2].keys).toContain('trakt_list');
  // what a source needs is its own list now, not a warning
  expect(report.issues).toEqual([]);
  expect(report.sources.map((s) => s.status)).toEqual(['found', 'unknown', 'found', 'remote']);
  expect(JSON.stringify(report)).not.toContain('private');
  expect(analyze(fixture)).toEqual(report);
});
it('requires unambiguous section, title and server identity', () => {
  const [action, off, custom] = analyze(fixture).entries;
  const hit = { section: 'Movies', name: 'Action', server_id: '3', managed: false, count: 12 };
  expect(match(action, [hit])).toEqual({ status: 'Exact match', group: 'in', hit });
  expect(match(action, [hit, hit]).status).toBe('Ambiguous');
  expect(match(action, [hit], 'Other').status).toBe('No exact match');
  expect(match(action, [{ ...hit, managed: true }]).status).toBe('Already managed');
  expect(match(action, [{ ...hit, smart: true }]).status).toBe('Smart collection');
  expect(match(off, [hit]).status).toBe('Inventory only');
  // a library with no section, and one nobody compared, aren't "missing"
  expect(match(action, [hit], '')).toEqual({ status: 'Unmapped', group: 'unmapped' });
  expect(match(action, null)).toEqual({ status: 'Not compared' });
  // its title comes with a template behind it: found, and theirs to confirm
  const other = { ...hit, name: 'Custom', server_id: '4' };
  expect(match(custom, [hit, other])).toEqual({
    status: 'Possible match',
    group: 'check',
    hit: other,
  });
  expect(match(custom, [hit]).group).toBe('absent');
  expect(match(custom, [hit, other], 'Movies', '4').status).toBe('Confirmed match');
  expect(match(custom, [hit, other], 'Movies', '3').hit).toBe(hit);
  expect(match(custom, [hit, other], 'Movies', NONE).group).toBe('absent');
  // an answer for one that's gone since is no answer
  expect(match(custom, [hit, other], 'Movies', '99').status).toBe('Possible match');
});
it('rejects ambiguous roots and never exposes broken YAML excerpts', () => {
  expect(() => analyze([root, { ...root, path: 'config.yaml' }])).toThrow(/Multiple/);
  expect(() => analyze([{ ...root, text: 'libraries: {}\nlibraries: {}' }])).toThrow(/main/);
  const report = analyze([root, { ...local, text: 'collections: [private' }]);
  expect(report.entries).toHaveLength(0);
  expect(JSON.stringify(report)).not.toContain('private');
});
it('processes large collections and reports unreferenced sources', () => {
  const report = analyze([
    root,
    ...Array.from({ length: 134 }, (_, i) => ({ ...local, path: 'local/' + i + '.yml' })),
    { ...local, path: 'unused.yml' },
  ]);
  expect(report.entries.filter((e) => e.state === 'Unreferenced')).toHaveLength(4);
  expect(report.entries).toHaveLength(540);
});
function zip(entries: Record<string, Uint8Array>) {
  return new NodeFile([new Uint8Array(zipSync(entries))], 'config.zip') as unknown as File;
}
it('reads only YAML from a ZIP and rejects traversal, collisions and oversized entries', async () => {
  const bytes = strToU8(root.text);
  expect(await readSources([zip({ 'config.yml': bytes, 'art.jpg': bytes })])).toEqual([root]);
  await expect(readSources([zip({ '../bad.yaml': bytes })])).rejects.toThrow(/Unsafe/);
  await expect(readSources([zip({ 'a/b.yml': bytes, 'a\\b.yml': bytes })])).rejects.toThrow(
    /Duplicate/,
  );
  await expect(readSources([zip({ 'big.yml': new Uint8Array(2097153) })])).rejects.toThrow(/512/);
  await expect(readSources([zip({}), zip({})])).rejects.toThrow(/one ZIP/);
});
