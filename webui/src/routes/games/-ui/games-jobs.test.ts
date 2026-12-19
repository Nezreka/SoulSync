import { describe, expect, it } from 'vitest';

import type { GamesJob, GamesPlatformFolder } from '../-games.api';

import {
  bulkEdits,
  folderMatches,
  formatDuration,
  isActiveJob,
  jobFraction,
  selectionTotals,
} from './games-jobs';

function folder(over: Partial<GamesPlatformFolder>): GamesPlatformFolder {
  return {
    folder: 'snes',
    path: '/roms/snes',
    system: 'snes',
    options: ['snes'],
    state: 'mapped',
    chosen: false,
    files: 10,
    bytes: 1000,
    meta_files: 0,
    content: 'games',
    errors: [],
    change: null,
    ...over,
  };
}

const FOLDERS = [
  folder({}),
  folder({ folder: 'sfc', path: '/roms/sfc', files: 5, bytes: 500 }),
  folder({
    folder: 'megadrive',
    system: 'genesis',
    options: ['genesis'],
    files: 0,
    bytes: 0,
    content: 'metadata',
    meta_files: 3,
  }),
  folder({
    folder: 'switch',
    system: null,
    options: [],
    state: 'unsupported',
    files: 4,
    bytes: 9,
    content: 'games',
  }),
  folder({ folder: 'mystuff', system: null, options: [], state: 'unknown', files: 2, bytes: 2 }),
  folder({
    folder: 'gba',
    system: null,
    options: ['gba'],
    state: 'skipped',
    chosen: true,
    files: 3,
    bytes: 3,
  }),
  folder({
    folder: 'nes',
    system: 'nes',
    options: ['nes'],
    files: 0,
    bytes: 0,
    content: 'empty',
    change: 'new',
  }),
  folder({
    folder: 'psx',
    system: 'psx',
    options: ['psx'],
    files: 0,
    bytes: 0,
    content: 'missing',
    change: 'missing',
  }),
];

const visible = (opts: Partial<Parameters<typeof folderMatches>[1]>) =>
  FOLDERS.filter((f) =>
    folderMatches(f, { query: '', filter: 'all', showEmpty: false, ...opts }),
  ).map((f) => f.folder);

describe('collection jobs helpers (#2766 #2770 #2771 #2773)', () => {
  it('formats durations and knows which jobs are still active', () => {
    expect(formatDuration(45)).toBe('45s');
    expect(formatDuration(725)).toBe('12m 05s');
    expect(formatDuration(7380)).toBe('2h 03m');
    expect(isActiveJob('paused') && isActiveJob('interrupted') && isActiveJob('running')).toBe(
      true,
    );
    expect(isActiveJob('cancelled') || isActiveJob('done') || isActiveJob('failed')).toBe(false);
  });

  it('measures a job by bytes once counted, by nothing before', () => {
    const job = (progress: GamesJob['progress']) => ({ progress }) as Pick<GamesJob, 'progress'>;
    expect(jobFraction(job({ systems: [], counted: false }))).toBeNull();
    expect(
      jobFraction(
        job({
          systems: [],
          counted: true,
          bytes_total: 200,
          bytes_done: 50,
          files_total: 2,
          files_done: 1,
        }),
      ),
    ).toBe(0.25);
    expect(jobFraction(job({ systems: [], counted: true, files_total: 4, files_done: 1 }))).toBe(
      0.25,
    );
  });

  it('hides empty and metadata-only folders until asked, never a new or gone one', () => {
    expect(visible({})).toEqual(['snes', 'sfc', 'switch', 'mystuff', 'gba', 'nes', 'psx']);
    expect(visible({ showEmpty: true })).toContain('megadrive');
    expect(visible({ query: 'SF' })).toEqual(['sfc']);
    expect(visible({ query: 'genesis', showEmpty: true })).toEqual(['megadrive']);
  });

  it('filters by mapped, unknown, unsupported, populated and changed', () => {
    expect(visible({ filter: 'selected' })).toEqual(['snes', 'sfc', 'nes', 'psx']);
    expect(visible({ filter: 'unknown' })).toEqual(['mystuff']);
    expect(visible({ filter: 'unsupported' })).toEqual(['switch']);
    expect(visible({ filter: 'populated' })).toEqual(['snes', 'sfc', 'switch', 'mystuff', 'gba']);
    expect(visible({ filter: 'changed' })).toEqual(['nes', 'psx']);
  });

  it('counts folders apart from distinct consoles (one catalog each)', () => {
    const totals = selectionTotals(FOLDERS);
    // snes + sfc are one console; the gone psx folder isn't counted
    expect(totals).toEqual({
      folders: 4,
      consoles: ['genesis', 'nes', 'snes'],
      files: 15,
      bytes: 1500,
    });
  });

  it('bulk select and skip touch only the supported visible rows', () => {
    expect(bulkEdits(FOLDERS, 'skip')).toEqual({ snes: '', sfc: '', megadrive: '', nes: '' });
    // a skipped preset folder comes back by dropping the skip; an unknown one needs a pick
    expect(bulkEdits(FOLDERS, 'select')).toEqual({ gba: null });
  });
});
